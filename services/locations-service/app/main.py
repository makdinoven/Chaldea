import os
import math
import uuid
import logging
from datetime import date, datetime, timezone
from typing import Awaitable, Callable, List, Literal, NamedTuple, Optional, Set
from fastapi import FastAPI, Depends, HTTPException, APIRouter, Request, BackgroundTasks, Query, Header, Response
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
import asyncio
from sqlalchemy import select, delete
from pydantic import ValidationError
from sqlalchemy.orm import selectinload
from config import settings

import models
import httpx
import schemas
import crud
import econ_core
import econ_ledger
import reputation_core
import reputation_read
import faction_read
import sea_read
import visibility
import activity_lock
import quest_notify
import quest_stages
import quest_failure
import quest_courier
import quest_party
import quest_anchor
import quest_sources
import quest_assign
import quest_riddles
import quest_escort  # FEAT-253
import quest_world
import quest_leads  # FEAT-249
import quest_letters  # FEAT-249 stage 3
import quest_choices  # FEAT-257
import copies_limit  # FEAT-277
import quest_handover  # FEAT-259
import movement_feed  # FEAT-250
import movement_notify  # FEAT-250
import quest_pools  # FEAT-230
import quest_attention  # FEAT-231
import region_quests  # FEAT-231
import post_skills  # FEAT-238
import npc_capabilities  # FEAT-246
import npc_ai  # FEAT-246
import npc_ai_prompts  # FEAT-246
import npc_ai_state  # FEAT-246
import npc_offers  # FEAT-257
from npc_purposes import purpose_label  # FEAT-246
import account_links  # FEAT-239
import world_alerts  # FEAT-231
import npc_fates  # FEAT-252
import npc_knowledge  # FEAT-261
from database import get_db, async_session
from fastapi.middleware.cors import CORSMiddleware
from auth_http import (
    get_admin_user, get_strict_admin_user, get_current_user_via_http,
    require_permission, UserRead, OAUTH2_SCHEME,
)
from rabbitmq_publisher import publish_notification_sync
from sqlalchemy import text

logger = logging.getLogger(__name__)

OAUTH2_SCHEME_OPTIONAL = OAuth2PasswordBearer(tokenUrl="token", auto_error=False)


# --------------------------------------------------------------------
# Internal service-to-service auth (FEAT-162; hoisted here by FEAT-170 §3.5)
# --------------------------------------------------------------------
# This block must stay ABOVE every route that uses
# `Depends(verify_internal_token)`: a dependency inside a route decorator is
# resolved at import time, so a definition further down the module would raise
# NameError at container start. Keeping it in `main.py` (rather than a separate
# module) also keeps `main.INTERNAL_SERVICE_TOKEN` monkeypatchable, which the
# existing tests rely on.

INTERNAL_SERVICE_TOKEN = os.environ.get("INTERNAL_SERVICE_TOKEN", "")


def _internal_token_headers() -> dict:
    """Headers for outgoing internal service-to-service calls (FEAT-162 §3.4).

    Reads the module-level constant so tests can override it the same way they
    already do for `verify_internal_token`.
    """
    return {"X-Internal-Token": INTERNAL_SERVICE_TOKEN}


async def _get_character_profile(client, character_id: int):
    """GET the character's profile with the REAL location / activity lock (FEAT-212 Task 16).

    The public `/characters/{id}/profile` masks a caravan escort (frozen hire location), so
    location checks read the internal twin. Deploy skew: an old character-service has no twin
    (404) -> fall back to the public route (a missing character is 404 there as well).
    """
    resp = await client.get(
        f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/profile",
        headers=_internal_token_headers(),
    )
    if resp.status_code == 404:
        resp = await client.get(f"{settings.CHARACTER_SERVICE_URL}/characters/{character_id}/profile")
    return resp


def verify_internal_token(
    x_internal_token: Optional[str] = Header(None, alias="X-Internal-Token"),
) -> None:
    """Reject the request unless `X-Internal-Token` matches
    `INTERNAL_SERVICE_TOKEN` from env. Empty env -> always reject (we never
    want a missing config to silently disable auth on an internal endpoint).
    """
    if not INTERNAL_SERVICE_TOKEN:
        raise HTTPException(
            status_code=503,
            detail="Internal service token не настроен",
        )
    if not x_internal_token or x_internal_token != INTERNAL_SERVICE_TOKEN:
        raise HTTPException(
            status_code=401,
            detail="Недействительный internal token",
        )


async def _track_cumulative_stats(character_id: int, increments: dict, set_max: dict = None):
    """
    Fire-and-forget: increment cumulative stats for perk tracking.
    Non-fatal — errors are logged but do not affect the main operation.
    """
    payload = {"character_id": character_id, "increments": increments}
    if set_max:
        payload["set_max"] = set_max
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/cumulative_stats/increment"
            # FEAT-167 #17: internal-only endpoint — send the shared token.
            resp = await client.post(url, json=payload, headers=_internal_token_headers())
            if resp.status_code != 200:
                logger.warning(f"Cumulative stats tracking failed for char {character_id}: {resp.text}")
    except Exception as e:
        logger.warning(f"Cumulative stats tracking error for char {character_id}: {e}")


async def _auto_progress_quest(
    session: AsyncSession,
    character_id: int,
    event_type: str,
    increment: int = 1,
    target_id: int | None = None,
    meta: dict | None = None,
):
    """Fire-and-forget: update quest objectives matching the event.

    Runs in its OWN session. Callers hand over the request session, but as a background task it runs after
    `get_db` has closed that session: the reads re-opened a connection that nobody closed, leaving it `Sleep`
    with an open InnoDB transaction (metadata lock) whenever no quest progressed and nothing was committed.
    `session` is kept in the signature for the callers and is not used.
    """
    stage_transitions: list = []  # FEAT-220: «Новый этап»
    try:
        async with async_session() as own_session:
            updated = await crud.auto_progress_quests(
                own_session, character_id, event_type, increment, target_id, meta,
                transitions_out=stage_transitions,
            )
    except Exception as e:
        logger.warning(f"Quest auto-progress error for char {character_id}, event {event_type}: {e}")
        return
    # FEAT-219 §3.5: «Цель выполнена» / «можно сдать» after the commit (errors swallowed inside)
    if isinstance(updated, list):
        await quest_notify.notify_transitions(
            [u for u in updated if u.get("just_completed")] + stage_transitions)


async def _emit_quest_events(character_id: int, events: list, source_key: Optional[str] = None) -> None:
    """FEAT-219: in-process quest events (one batch, one transaction) — same contract as
    `_auto_progress_quest`: own session, errors swallowed, notifications after the commit.
    Every event: {event_type, increment?, target_id?, meta?, source_key?}; `character_id` is filled in."""
    transitions: list = []
    try:
        async with async_session() as own_session:
            await crud.process_quest_event_batch(
                own_session, source_key, [{"character_id": character_id, **e} for e in events], transitions)
    except Exception as e:
        logger.warning(f"Quest events error for char {character_id}: {e}")
        return
    await quest_notify.notify_transitions(transitions)


def _post_quest_events(location_id: int, char_count: int, gates: list, post_id: Optional[int] = None,
                       selected_objective_ids=None, reserved_chars: int = 0) -> list:
    """FEAT-218/219: quest events of one created RP post (`rp_post` with its intents, post counters).
    FEAT-237: only for the objectives selected in the post — `rp_post` (`rpq:{post}:{objective}`) and, stage 1b,
    the counters (`rpc:{post}:{objective}`); none without a selection. FEAT-238: `reserved_chars` = 300 per
    skill used in the post (not free characters for `write_chars*`)."""
    return crud.post_quest_events(location_id, char_count, gates, post_id, selected_objective_ids,
                                  reserved_chars)


async def _count_unique_locations(session: AsyncSession, character_id: int) -> int:
    """Count distinct locations where a character has posted."""
    try:
        result = await session.execute(
            text("SELECT COUNT(DISTINCT location_id) FROM posts WHERE character_id = :cid"),
            {"cid": character_id},
        )
        val = result.scalar()
        return int(val) if val else 0
    except Exception:
        return 0


async def _try_spawn_mob(location_id: int, character_id: int):
    """
    Fire-and-forget: call character-service to try spawning a mob at the location.
    Errors are caught and logged — never blocks or fails the calling endpoint.
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/try-spawn",
                json={"location_id": location_id, "character_id": character_id},
                # FEAT-162 §3.4: /characters/internal/try-spawn требует X-Internal-Token.
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("spawned"):
                    logger.info(
                        f"Моб заспавнен на локации {location_id}: {data.get('mob', {}).get('name', '?')}"
                    )
            else:
                logger.warning(f"try-spawn вернул статус {resp.status_code}: {resp.text}")
    except Exception as e:
        logger.warning(f"Ошибка при вызове try-spawn для локации {location_id}: {e}")

app = FastAPI()

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = APIRouter(prefix="/locations")


# FEAT-221 §3.3: background quest sweep (expiry / fail conditions on time for offline players). Kill switch
# QUEST_SWEEP_ENABLED, period QUEST_SWEEP_SECONDS; never under pytest. Correctness never depends on it.
@app.on_event("startup")
async def _start_quest_sweep():
    if quest_failure.sweep_enabled():
        app.state.quest_sweep_task = asyncio.create_task(quest_failure.sweep_loop())
    else:
        logger.info("Quest sweep disabled")


@app.on_event("shutdown")
async def _stop_quest_sweep():
    task = getattr(app.state, "quest_sweep_task", None)
    if task is not None:
        task.cancel()


async def _refresh_quests(session: AsyncSession, character_id: int) -> list:
    """FEAT-221 §3.2.1: the lazy pass of a player read / write path — overdue rows and rows with a met fail
    condition are failed (committed inside), then notified. Returns the failures."""
    failures = await quest_failure.refresh_character(session, character_id, crud._utcnow())
    if failures:
        await quest_notify.notify_failures(failures)
    await quest_escort.reconcile_character(session, character_id)  # FEAT-253: escorts he leads (never raises)
    return failures


def _own_failure(failures: list, character_id: int, quest_id: int) -> Optional[dict]:
    for f in failures or []:
        if int(f["character_id"]) == int(character_id) and int(f["quest_id"]) == int(quest_id):
            return f
    return None


async def verify_character_ownership(db: AsyncSession, character_id: int, user_id: int):
    """Check that the character belongs to the authenticated user."""
    result = await db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")


async def check_not_activity_locked(db: AsyncSession, character_id: int):
    """FEAT-175: 409 if the character is in a dungeon run or knocked out."""
    await activity_lock.check_not_activity_locked(db, character_id)


# FEAT-202 §3.5: outcomes of check_not_locked_for_post
POST_FREE = "free"                # no lock: the normal flow
POST_IN_PLACE = "in_place"        # jailed, posting where they are (no move)
POST_PRISON_MOVE = "prison_move"  # jailed in a country prison, moving inside its district subtree


def _is_missing_jail_district_column(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "jail_district_id" in msg and ("unknown column" in msg or "no such column" in msg)


async def _jail_position(db: AsyncSession, character_id: int):
    """FEAT-202: (current_location_id, jail_district_id) of a jailed character. Deploy skew
    (character-service 042 not applied yet) -> WARNING and district None (today's behaviour);
    any other error re-raises. Read outside the shared part of activity_lock.py on purpose."""
    try:
        row = (await db.execute(
            text("SELECT current_location_id, jail_district_id FROM characters WHERE id = :cid"),
            {"cid": character_id},
        )).fetchone()
    except Exception as e:
        if not _is_missing_jail_district_column(e):
            raise
        logger.warning("characters.jail_district_id ещё нет (миграция character-service 042 не применена) — "
                       "перемещение внутри тюрьмы страны недоступно")
        row = (await db.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": character_id},
        )).fetchone()
    if row is None:
        return None, None
    current = int(row[0]) if row[0] is not None else None
    district = int(row[1]) if len(row) > 1 and row[1] is not None else None
    return current, district


async def _is_prison_move(db: AsyncSession, current: Optional[int], district: Optional[int],
                          location_id: int) -> bool:
    """A move of a country prisoner to another location of their prison district subtree (snapshot)."""
    if district is None or (current is not None and current == int(location_id)):
        return False
    return int(location_id) in await crud.prison_location_ids(db, district)


def _raise_lock(lock: dict) -> None:
    message = activity_lock.lock_message(lock)
    if message:
        raise HTTPException(status_code=activity_lock.LOCK_STATUS_CODE, detail=message)


async def check_not_locked_for_post(db: AsyncSession, character_id: int, location_id: int, *,
                                    allow_prison_move: bool = False) -> str:
    """FEAT-198 §3.6 / FEAT-202 §3.5: like check_not_activity_locked, but a jailed character may
    still write posts in the location they are in (POST_IN_PLACE), and — with `allow_prison_move` —
    a country prisoner may move to another location of their prison district (POST_PRISON_MOVE;
    the caller must then call update_location, which re-validates under the row lock). Any other
    lock reason or destination gets the usual 409. No lock -> POST_FREE."""
    lock = await activity_lock.get_activity_lock(db, character_id)
    if lock.get("reason") == activity_lock.REASON_JAIL:
        current, district = await _jail_position(db, character_id)
        if current is not None and current == int(location_id):
            return POST_IN_PLACE
        if allow_prison_move and await _is_prison_move(db, current, district, location_id):
            return POST_PRISON_MOVE
    _raise_lock(lock)
    return POST_FREE


async def check_not_locked_for_move(db: AsyncSession, character_id: int, location_id: int) -> None:
    """FEAT-202 §3.5 (quick move): no lock, or a country prisoner moving inside their prison
    district subtree (to another location); anything else -> 409 with the lock message."""
    lock = await activity_lock.get_activity_lock(db, character_id)
    if lock.get("reason") == activity_lock.REASON_JAIL:
        current, district = await _jail_position(db, character_id)
        if await _is_prison_move(db, current, district, location_id):
            return
    _raise_lock(lock)


async def _prison_locations(db: AsyncSession, character_id: int) -> Set[int]:
    """FEAT-248: the locations of the prison a jailed character is held in — the country prison district subtree
    (snapshot `jail_district_id`), else the one location they sit in (a region guard station). Empty = unknown."""
    current, district = await _jail_position(db, character_id)
    if district is not None:
        return set(await crud.prison_location_ids(db, district))
    return {current} if current is not None else set()


async def check_not_locked_for_quest(db: AsyncSession, character_id: int,
                                     source_location: Callable[[], Awaitable[Optional[int]]]) -> bool:
    """FEAT-248: like check_not_activity_locked, but a prisoner may deal with a quest whose source (giver NPC,
    board, hand-in NPC / board, «находка») stands inside the prison they are held in. `source_location` is
    awaited only for a prisoner; None = no place (item / GM quests) -> the usual 409. Any other lock reason ->
    the usual 409. Returns True when the prisoner pass was used, False for a free character."""
    lock = await activity_lock.get_activity_lock(db, character_id)
    if lock.get("reason") == activity_lock.REASON_JAIL:
        prison = await _prison_locations(db, character_id)
        location_id = await source_location() if prison else None
        if location_id is not None and int(location_id) in prison:
            return True
    _raise_lock(lock)
    return False


async def _quest_origin_location(db: AsyncSession, quest) -> Optional[int]:
    """FEAT-248: where a quest is offered — its board's location (board quests) or the giver NPC's location
    (NPC quests); None for item / place / personal quests or a missing source."""
    if quest is None:
        return None
    source = quest.source_type or schemas.QUEST_SOURCE_NPC
    if source == schemas.QUEST_SOURCE_BOARD:
        board = await crud.get_board(db, int(quest.board_id)) if quest.board_id else None
        return int(board.location_id) if board is not None and board.location_id is not None else None
    if source == schemas.QUEST_SOURCE_NPC and quest.npc_id:
        return await crud.get_npc_location(db, int(quest.npc_id))
    return None


async def _const_location(location_id: int) -> Optional[int]:
    return int(location_id)


async def _quest_origin_location_by_id(db: AsyncSession, quest_id: int) -> Optional[int]:
    return await _quest_origin_location(db, await crud.get_quest_by_id(db, quest_id))


async def _quest_turn_in_location(db: AsyncSession, quest) -> Optional[int]:
    """FEAT-248: where a quest is handed in — the effective turn-in NPC / board location, or (journal turn-in)
    the place it was offered at."""
    if quest is None:
        return None
    turn_in = await crud.resolve_turn_in(db, quest)
    if turn_in["mode"] in (schemas.QUEST_TURN_IN_NPC, schemas.QUEST_TURN_IN_BOARD):
        return turn_in.get("location_id")
    return await _quest_origin_location(db, quest)


async def _quest_turn_in_location_by_id(db: AsyncSession, quest_id: int) -> Optional[int]:
    return await _quest_turn_in_location(db, await crud.get_quest_by_id(db, quest_id))


LOCATION_UPDATE_REFUSED = "Перемещение сейчас невозможно"


class LawArrival(NamedTuple):
    """What the guards did on arrival (update_location response): FEAT-198 encounter / FEAT-203 slipped past."""
    encounter: Optional[dict] = None
    slipped: bool = False


NO_LAW_ARRIVAL = LawArrival()


def _response_json(resp):
    try:
        return resp.json()
    except Exception:
        return None


def _law_encounter_from(resp) -> Optional[dict]:
    """FEAT-198: the guard encounter character-service created while moving the character
    (`law_encounter` in the update_location response), or None."""
    data = _response_json(resp)
    if isinstance(data, dict) and isinstance(data.get("law_encounter"), dict):
        return data["law_encounter"]
    return None


def _text_or_none(value) -> Optional[str]:
    """FEAT-250: an optional text column as a str (anything else — None)."""
    return value if isinstance(value, str) else None


def _law_slipped_from(resp) -> bool:
    """FEAT-203: the guards did not notice the character (`law_slipped: true`); an older
    character-service without the field -> False."""
    data = _response_json(resp)
    return isinstance(data, dict) and data.get("law_slipped") is True


async def _update_character_location(character_id: int, destination_location_id: int,
                                     source: str) -> LawArrival:
    """PUT /characters/internal/{id}/update_location (FEAT-162 §3.4: internal, X-Internal-Token).

    FEAT-198: passes `source` ("move" | "quick_move") so character-service can evaluate the guard
    encounter; a 409 (jailed / stopped by the guards) is returned to the player as 409 with its
    detail; any other failure stays a 500. Returns the `LawArrival` (FEAT-198 encounter, FEAT-203 slip)."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        update_url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/update_location"
        update_resp = await client.put(
            update_url,
            json={"new_location_id": destination_location_id, "source": source},
            headers=_internal_token_headers(),
        )
    if update_resp.status_code == 409:
        detail = None
        try:
            body = update_resp.json()
            detail = body.get("detail") if isinstance(body, dict) else None
        except Exception:
            detail = None
        raise HTTPException(status_code=409,
                            detail=detail if isinstance(detail, str) and detail else LOCATION_UPDATE_REFUSED)
    if update_resp.status_code != 200:
        raise HTTPException(status_code=500, detail="Не удалось обновить локацию персонажа")
    return LawArrival(_law_encounter_from(update_resp), _law_slipped_from(update_resp))


def _post_response(new_post, arrival: LawArrival = NO_LAW_ARRIVAL):
    """PostResponse of a move / quick move + the FEAT-198 guard encounter / FEAT-203 slip (additive fields)."""
    if arrival.encounter is None and not arrival.slipped:
        return new_post
    data = schemas.PostResponse.from_orm(new_post).dict()
    data["law_encounter"] = arrival.encounter
    data["law_slipped"] = True if arrival.slipped else None
    return data


async def _refuse_sea_zone_destination(db: AsyncSession, location_id: int) -> None:
    """FEAT-213 (G2): a sea zone is never the destination of a move (400)."""
    is_zone = (await db.execute(
        select(models.Location.is_sea_zone).where(models.Location.id == location_id)
    )).scalar()
    if is_zone is True:  # Boolean column -> real bool; anything else (missing row) is not a zone
        raise HTTPException(status_code=400, detail=sea_read.MSG_OPEN_SEA)


async def check_not_in_battle(db: AsyncSession, character_id: int, message: str = "Действие заблокировано во время боя"):
    """Raise 400 if character is in an active battle (shared DB query)."""
    result = await db.execute(
        text(
            "SELECT b.id FROM battles b "
            "JOIN battle_participants bp ON b.id = bp.battle_id "
            "WHERE bp.character_id = :cid AND b.status IN ('pending', 'in_progress') "
            "AND bp.dropped_out_at IS NULL "
            "LIMIT 1"
        ),
        {"cid": character_id},
    )
    if result.fetchone():
        raise HTTPException(status_code=400, detail=message)


async def check_not_gathering(db: AsyncSession, character_id: int, message: str = "Действие заблокировано во время добычи"):
    """Raise 400 if character has an active (non-overdue) gathering session (shared DB query).

    A session whose `complete_at` is already in the past is "finished but not yet finalized" —
    it is treated as NOT active for blocking purposes; the lazy-finalize path will close it
    on the next read.
    """
    result = await db.execute(
        text(
            "SELECT 1 FROM gathering_sessions "
            "WHERE character_id = :cid AND status = 'active' AND complete_at > NOW() "
            "LIMIT 1"
        ),
        {"cid": character_id},
    )
    if result.fetchone():
        raise HTTPException(status_code=400, detail=message)


def get_optional_user(token: Optional[str] = Depends(OAUTH2_SCHEME_OPTIONAL)) -> Optional[UserRead]:
    """Try to authenticate user, return None if no token or invalid token."""
    if not token:
        return None
    import requests as sync_requests
    headers = {"Authorization": f"Bearer {token}"}
    url = f"{os.environ.get('AUTH_SERVICE_URL', 'http://user-service:8000')}/users/me"
    try:
        resp = sync_requests.get(url, headers=headers, timeout=5)
        if resp.status_code == 200:
            return UserRead(**resp.json())
    except Exception:
        pass
    return None


# --------------------------------------------------------------------
# LOOKUP (короткие списки)
# --------------------------------------------------------------------
@router.get("/locations/lookup", response_model=List[schemas.LocationLookup])
async def locations_lookup(
    q: Optional[str] = Query(None),
    session: AsyncSession = Depends(get_db),
):
    data = await crud.get_locations_lookup(session, q=q)
    return data

SEARCH_QUERY_MIN = 2
SEARCH_QUERY_MAX = 50
SEARCH_QUERY_TOO_SHORT = "Введите хотя бы 2 символа"


def _search_query(q: str) -> str:
    """The trimmed header-search query; 422 when only whitespace pads it up to the minimum."""
    q = q.strip()
    if len(q) < SEARCH_QUERY_MIN:
        raise HTTPException(status_code=422, detail=SEARCH_QUERY_TOO_SHORT)
    return q


@router.get("/search", response_model=List[schemas.LocationSearchItem])
async def search_locations(
    q: str = Query(..., min_length=SEARCH_QUERY_MIN, max_length=SEARCH_QUERY_MAX),
    session: AsyncSession = Depends(get_db),
):
    """Public header search by location name: at most 8 visible locations, prefix matches first."""
    return await crud.search_public_locations(session, _search_query(q))

@router.get("/districts/lookup", response_model=List[schemas.DistrictLookup])
async def districts_lookup(session: AsyncSession = Depends(get_db)):
    data = await crud.get_districts_lookup(session)
    return data

@router.get("/regions/lookup", response_model=List[schemas.RegionLookup])
async def regions_lookup(session: AsyncSession = Depends(get_db)):
    """FEAT-219: all regions (id, name) — the region picker of the quest editor. Public, like districts."""
    return await crud.get_regions_lookup(session)

@router.get("/countries/lookup", response_model=List[schemas.CountryLookup])
async def countries_lookup(session: AsyncSession = Depends(get_db)):
    """
    Возвращает список всех стран (id, name).
    """
    data = await crud.get_countries_lookup(session)
    return data



# --------------------------------------------------------------------
# FEAT-249: quest leads («Зацепки») and the NPC markers «!» / «?»
# (declared before the `/{location_id}/…` routes so `/quest-leads` never matches a location pattern)
# --------------------------------------------------------------------
@router.get("/quest-leads", response_model=schemas.QuestLeadsResponse)
async def get_quest_leads(
    character_id: int,
    background_tasks: BackgroundTasks,
    view: Literal["active", "archive", "hidden"] = "active",
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249 §3.7: the character's notebook — region -> location -> entries with the derived status
    (ready / early / taken / missed) and the first-person text. Never the quest title. Owner only."""
    await verify_character_ownership(session, character_id, current_user.id)
    # FEAT-249 stage 3: the lazy letter check (reach_level, current region, completed quests); errors swallowed
    letters = await quest_letters.on_journal_open(session, character_id)
    if letters:
        background_tasks.add_task(quest_notify.publish_messages, letters)
    return await quest_leads.journal(session, character_id, view)


@router.patch("/quest-leads/{quest_id}", response_model=schemas.QuestLeadUpdateResponse)
async def update_quest_lead(
    quest_id: int,
    body: schemas.QuestLeadUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249 §3.7: pin / hide / restore a lead. 422 «Нечего менять» without a field; 404 «Зацепка не найдена»
    for a lead the character does not have."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    return await quest_leads.update_lead(session, body.character_id, quest_id,
                                         pinned=body.pinned, hidden=body.hidden)


@router.get("/quest-leads/unread", response_model=schemas.QuestLeadUnreadResponse)
async def get_quest_leads_unread(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249: the «Зацепки (N)» counter — records changed since the notebook was last read. Owner only."""
    await verify_character_ownership(session, character_id, current_user.id)
    return await quest_leads.unread_count(session, character_id)


@router.post("/quest-leads/read", response_model=schemas.QuestLeadReadResponse)
async def mark_quest_leads_read(
    body: schemas.QuestLeadReadRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249: everything in the notebook is read (opening the tab / «Отметить всё прочитанным»). Owner only."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    return await quest_leads.mark_read(session, body.character_id)


@router.get("/quest-letters", response_model=schemas.QuestLettersResponse)
async def get_quest_letters(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249 stage 3: the character's letters (the seal, sealed / opened) — the «Вскрыть письмо» picker of the
    post composer. Never the text. Owner only."""
    await verify_character_ownership(session, character_id, current_user.id)
    return {"character_id": character_id, "letters": await quest_letters.letters_of(session, character_id)}


@router.get("/quest-leads/{quest_id}/letter", response_model=schemas.QuestLetterView)
async def get_quest_letter(
    quest_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249 stage 3: one letter of the character. While sealed `text` is null (a letter is opened only by a
    post with «Вскрыть письмо»). 404 «Письмо не найдено» for a letter the character has not got. Owner only."""
    await verify_character_ownership(session, character_id, current_user.id)
    return await quest_letters.letter_view(session, character_id, quest_id)


@router.put("/admin/quests/lead-content", response_model=schemas.QuestLeadContentBulkResponse)
async def bulk_quest_lead_content(
    body: schemas.QuestLeadContentBulk,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """FEAT-249 stage 3: «намёк» / «письмо-зазывалка» + trigger / «после сдачи даёт зацепки» of up to 200 quests in
    one transaction (content runs). Per item: absent = unchanged, null / '' clears (as in the quest PUT). All or
    nothing: the first invalid item answers 404 / 422 «Задание #N: …». Staff only (as the quest editor)."""
    return await quest_letters.bulk_apply(session, [i.dict(exclude_unset=True) for i in body.items])


@router.get("/admin/quest-leads/{character_id}", response_model=schemas.AdminQuestLeadsResponse)
async def admin_get_quest_leads(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("quests:progress")),
):
    """FEAT-249: a character's leads in all three views, with quest titles (moderators' debugging)."""
    return await quest_leads.admin_journal(session, character_id)


@router.get("/{location_id}/npc-markers", response_model=schemas.NpcMarkersResponse)
async def get_npc_markers(
    location_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-249 §3.3: «!» / «?» of the NPCs in the location for this character. 404 «Локация не найдена»; a
    prisoner outside their prison gets no markers (FEAT-248). Owner only."""
    await verify_character_ownership(session, character_id, current_user.id)
    await quest_sources.location_name(session, location_id)  # 404 «Локация не найдена»
    prison = None
    lock = await activity_lock.get_activity_lock(session, character_id)
    if lock.get("reason") == activity_lock.REASON_JAIL:
        prison = await _prison_locations(session, character_id)
    markers = await quest_leads.npc_markers(session, character_id, location_id, prison)
    return {"location_id": location_id, "markers": markers}


async def _record_hint_leads(current_user: Optional[UserRead], character_id: int, **view) -> None:
    """FEAT-249 source 7: after a real view of quest cards — only the viewer's own character (staff looking at
    another's writes nothing); capped at LEAD_HOOK_TIMEOUT_S, own session, every error logged and swallowed. The
    pure pre-check returns at once when no card is locked by «задание «X»»."""
    if current_user is None:
        return
    try:
        await asyncio.wait_for(quest_leads.record_hints_viewed(current_user.id, character_id, **view),
                               timeout=quest_leads.LEAD_HOOK_TIMEOUT_S)
    except Exception as exc:
        logger.warning("Quest lead (hint) of character %s skipped: %s", character_id, type(exc).__name__)


async def _record_seen_lead(character_id: int, location_id: int) -> None:
    """FEAT-249 source 1: after the post's commits — capped at LEAD_HOOK_TIMEOUT_S, own session, every error
    (timeout included) logged and swallowed. A lead never fails or holds a post."""
    try:
        await asyncio.wait_for(quest_leads.record_seen(character_id, location_id),
                               timeout=quest_leads.LEAD_HOOK_TIMEOUT_S)
    except Exception as exc:
        logger.warning("Quest lead (seen) of character %s in location %s skipped: %s",
                       character_id, location_id, type(exc).__name__)


# --------------------------------------------------------------------
# COUNTRY
# --------------------------------------------------------------------
@router.post("/countries/create", response_model=schemas.CountryRead)
async def create_country_route(body: schemas.CountryCreate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:create"))):
    new_c = await crud.create_new_country(
        session,
        name=body.name,
        description=body.description,
        leader_id=body.leader_id,
        map_image_url=body.map_image_url,
        area_id=body.area_id,
        x=body.x,
        y=body.y,
        emblem_url=body.emblem_url,
        is_hidden=body.is_hidden,
    )
    return new_c

@router.put("/countries/{country_id}/update", response_model=schemas.CountryRead)
async def update_country_route(country_id: int, body: schemas.CountryUpdate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:update"))):
    db_obj = await crud.update_country(session, country_id, body)
    return db_obj

@router.delete("/countries/{country_id}/delete", response_model=dict)
async def delete_country_route(country_id: int, session: AsyncSession = Depends(get_db), current_user=Depends(require_permission("locations:delete"))):
    await crud.delete_country(session, country_id)
    return {"message": "Country deleted"}

@router.get("/countries/list")
async def get_countries_list_route(session: AsyncSession = Depends(get_db)):
    """Возвращает список стран"""
    return await crud.get_countries_list(session)

@router.get("/countries/{country_id}/districts", response_model=List[schemas.CountryDistrictRead])
async def get_country_districts_route(country_id: int, session: AsyncSession = Depends(get_db),
                                      current_user=Depends(require_permission("locations:update"))):
    """FEAT-202: the country's districts (nested included) for the prison select of the edit form."""
    data = await crud.get_country_districts(session, country_id)
    if data is None:
        raise HTTPException(status_code=404, detail="Страна не найдена")
    return data

@router.get("/countries/{country_id}/details")
async def get_country_details_route(country_id: int, session: AsyncSession = Depends(get_db)):
    """Возвращает детали страны с регионами"""
    data = await crud.get_country_details(session, country_id)
    if not data:
        raise HTTPException(status_code=404, detail="Country not found")
    return data


# --------------------------------------------------------------------
# REGION
# --------------------------------------------------------------------
@router.post("/regions/create", response_model=schemas.RegionCreateResponse)
async def create_region_route(body: schemas.RegionCreate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:create"))):
    new_r = await crud.create_new_region(session, body)
    return new_r

@router.put("/regions/{region_id}/update", response_model=schemas.RegionUpdateResponse)
async def update_region_route(region_id: int, body: schemas.RegionUpdate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:update"))):
    return await crud.update_region(session, region_id, body)

@router.get("/regions/{region_id}/details")
async def get_region_details_route(region_id: int, session: AsyncSession = Depends(get_db)):
    """Возвращает детали региона с районами и локациями"""
    data = await crud.get_region_full_details(session, region_id)
    if not data:
        raise HTTPException(status_code=404, detail="Region not found")
    return data

@router.put("/regions/{region_id}/sort-order")
async def update_region_sort_order(
    region_id: int,
    body: schemas.SortOrderUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Batch-update sort_order for districts and locations within a region."""
    await crud.update_items_sort_order(session, body.items)
    return {"status": "success"}


@router.delete("/regions/{region_id}/delete", response_model=dict)
async def delete_region_route(
    region_id: int,
    session: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:delete"))
):
    """
    Удаляет регион вместе со всеми его районами и локациями.
    """
    try:
        await crud.delete_region(session, region_id)
        await session.commit()
        return {"status": "success", "message": f"Region {region_id} has been deleted."}
    except HTTPException as e:
        raise e
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))
# --------------------------------------------------------------------
# DISTRICT
# --------------------------------------------------------------------
@router.post("/districts", response_model=schemas.DistrictRead)
async def create_district(
    district: schemas.DistrictCreate,
    session: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:create"))
):
    try:
        return await crud.create_district(session, district)
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=f"Не удалось создать район: {str(e)}"
        )

@router.put("/districts/{district_id}/update", response_model=schemas.DistrictRead)
async def update_district_route(district_id: int, body: schemas.DistrictUpdate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:update"))):
    return await crud.update_district(session, district_id, body)

@router.get("/districts/{district_id}/details", response_model=schemas.DistrictRead)
async def get_district_details(
    district_id: int,
    session: AsyncSession = Depends(get_db)
):
    """Получение детальной информации о районе"""
    try:
        stmt = select(models.District).where(models.District.id == district_id).options(
            selectinload(models.District.locations),
            selectinload(models.District.entrance_location_detail)
        )
        result = await session.execute(stmt)
        district = result.scalar_one_or_none()
        
        if not district:
            raise HTTPException(status_code=404, detail="District not found")
            
        return district
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/districts/{district_id}/locations", response_model=List[schemas.LocationRead])
async def get_district_locations(
    district_id: int,
    session: AsyncSession = Depends(get_db)
):
    """Получение всех локаций района"""
    try:
        stmt = select(models.Location).where(
            models.Location.district_id == district_id
        ).order_by(models.Location.name)
        
        result = await session.execute(stmt)
        locations = result.scalars().all()
        
        return locations
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/districts/{district_id}/delete", response_model=dict)
async def delete_district_route(
    district_id: int,
    session: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:delete"))
):
    """
    Удаляет район вместе со всеми его локациями.
    """
    try:
        await crud.delete_district(session, district_id)
        await session.commit()
        return {"status": "success", "message": f"District {district_id} has been deleted."}
    except HTTPException as e:
        raise e
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))
# --------------------------------------------------------------------
# POST DRAFTS (FEAT-156) — D1..D6
# --------------------------------------------------------------------
# Объявлены ДО маршрутов вида `/{location_id}/...`: иначе FastAPI сопоставит
# `/locations/drafts` с одностегментным параметром и черновики станут
# недоступны. Порядок объявления здесь — часть контракта, не стиль.
#
# Авторизация везде одинаковая: токен (`get_current_user_via_http`) плюс
# `verify_character_ownership`. Для маршрутов, адресованных строкой (D2, D6),
# сначала читаем строку и проверяем владельца по `row.character_id` —
# `character_id` из запроса на таких маршрутах не доверяем никогда.

@router.get("/drafts", response_model=List[schemas.PostDraftListItem])
async def list_post_drafts(
    character_id: int = Query(..., description="Персонаж, чьи черновики читаем"),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D1. История текстов персонажа: не более десяти строк, свежие сверху."""
    await verify_character_ownership(session, character_id, current_user.id)
    return await crud.list_drafts(session, character_id)


@router.get("/drafts/{draft_id}", response_model=schemas.PostDraftRead)
async def get_post_draft(
    draft_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D2. Один черновик целиком, вместе с текстом."""
    draft = await crud.get_draft_by_id(session, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    # Владелец проверяется по строке, а не по данным из запроса.
    await verify_character_ownership(session, draft.character_id, current_user.id)
    return draft


@router.delete("/drafts/{draft_id}", status_code=204)
async def delete_post_draft(
    draft_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D6. Удалить черновик из истории. Идемпотентно: 204 и когда строки нет."""
    draft = await crud.get_draft_by_id(session, draft_id)
    if draft is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    await verify_character_ownership(session, draft.character_id, current_user.id)
    await crud.delete_draft_by_id(session, draft_id)
    return None


@router.delete("/admin/drafts/by_character/{character_id}")
async def admin_delete_drafts_by_character(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:delete")),
):
    """D7. Служебная очистка черновиков удаляемого персонажа.

    Зовётся из character-service внутри `delete_character` — тем же
    graceful-паттерном, что и очистка инвентаря, навыков и характеристик.
    Владельца здесь проверить нельзя: строка персонажа уже уничтожается, и
    `verify_character_ownership` отдала бы 404. Поэтому доступ по RBAC —
    токен вызывающего пробрасывается character-service'ом, то есть чистить
    черновики может тот, кому позволено удалить персонажа.

    Удаляет только `post_drafts`. Посты персонажа остаются — они часть общего
    отыгрыша локации (раздел 3.12 FEAT-156).

    Идемпотентно: 200 и `count: 0`, когда чистить нечего.
    """
    count = await crud.delete_drafts_by_character(session, character_id)
    return {"detail": "All post drafts deleted", "count": count}


@router.get("/{location_id}/draft", response_model=Optional[schemas.PostDraftRead])
async def get_location_draft(
    location_id: int,
    character_id: int = Query(..., description="Персонаж, чей черновик читаем"),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D3. Живой черновик персонажа в локации либо `null`."""
    await verify_character_ownership(session, character_id, current_user.id)
    return await crud.get_active_draft(session, character_id, location_id)


@router.put("/{location_id}/draft", response_model=Optional[schemas.PostDraftRead])
async def save_location_draft(
    location_id: int,
    body: schemas.PostDraftSave,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D4. Автосохранение черновика. `null` в ответе — текст был пуст и живая
    строка удалена (пустые черновики не храним)."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    # Дубль проверки длины из `crud.upsert_draft` — сознательный: отсекаем
    # гигантское тело до похода в БД. Сообщение строится из той же константы,
    # чтобы две проверки не разъехались.
    if len(body.content or "") > crud.MAX_DRAFT_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Черновик слишком длинный — максимум {crud.MAX_DRAFT_LENGTH} символов",
        )
    return await crud.upsert_draft(session, body.character_id, location_id, body.content)


@router.delete("/{location_id}/draft", status_code=204)
async def delete_location_draft(
    location_id: int,
    character_id: int = Query(..., description="Персонаж, чей черновик чистим"),
    keep_in_history: bool = Query(
        False,
        description="Оставить текст в истории черновиков вместо удаления",
    ),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """D5. Освободить живой слот черновика локации.

    По умолчанию — кнопка «Очистить черновик»: строка удаляется насовсем.

    `keep_in_history=true` — кнопка «Отмена»: поле ввода очищается, но текст
    остаётся в истории (`active = NULL`, `sent_at` по-прежнему `NULL`).
    Живой слот в обоих случаях освобождается, поэтому следующий пост в этой
    локации заводит новую строку, а не перетирает сохранённую.

    Идемпотентно: 204 и когда чистить нечего.
    """
    await verify_character_ownership(session, character_id, current_user.id)
    if keep_in_history:
        await crud.archive_active_draft(session, character_id, location_id)
    else:
        await crud.delete_active_draft(session, character_id, location_id)
    return None


# --------------------------------------------------------------------
# LOCATION
# --------------------------------------------------------------------
@router.post("/", response_model=schemas.LocationCreateResponse)
async def create_location(location: schemas.LocationCreate, db: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:create"))):
    try:
        db_location = await crud.create_location(db, location)
        # Возвращаем только базовые поля без связанных данных
        return {
            "id": db_location.id,
            "name": db_location.name,
            "district_id": db_location.district_id,
            "region_id": db_location.region_id,
            "type": db_location.type,
            "image_url": db_location.image_url,
            "recommended_level": db_location.recommended_level,
            "quick_travel_marker": db_location.quick_travel_marker,
            "no_quick_move": getattr(db_location, 'no_quick_move', False),
            "is_port": bool(getattr(db_location, 'is_port', False)),
            "is_sea_zone": bool(getattr(db_location, 'is_sea_zone', False)),
            "port_sea_zone_id": getattr(db_location, 'port_sea_zone_id', None),
            "is_customs": bool(getattr(db_location, 'is_customs', False)),
            "is_pirate_haven": bool(getattr(db_location, 'is_pirate_haven', False)),
            "parent_id": db_location.parent_id,
            "description": db_location.description,
            "marker_type": db_location.marker_type,
            "map_icon_url": db_location.map_icon_url,
            "map_x": db_location.map_x,
            "map_y": db_location.map_y,
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/{location_id}/update", response_model=schemas.LocationRead)
async def update_location_route(location_id: int, body: schemas.LocationUpdate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:update"))):
    try:
        db_location = await crud.update_location(session, location_id, body)
        # Возвращаем только базовые поля без связанных данных
        return {
            "id": db_location.id,
            "name": db_location.name,
            "district_id": db_location.district_id,
            "type": db_location.type,
            "image_url": db_location.image_url or "",  # Преобразуем None в пустую строку
            "recommended_level": db_location.recommended_level,
            "quick_travel_marker": db_location.quick_travel_marker,
            "no_quick_move": getattr(db_location, 'no_quick_move', False),
            "is_port": bool(getattr(db_location, 'is_port', False)),
            "is_sea_zone": bool(getattr(db_location, 'is_sea_zone', False)),
            "port_sea_zone_id": getattr(db_location, 'port_sea_zone_id', None),
            "is_customs": bool(getattr(db_location, 'is_customs', False)),
            "is_pirate_haven": bool(getattr(db_location, 'is_pirate_haven', False)),
            "parent_id": db_location.parent_id,
            "description": db_location.description or "",
            "marker_type": db_location.marker_type,
            "map_icon_url": db_location.map_icon_url,
            "map_x": db_location.map_x,
            "map_y": db_location.map_y,
            "name_genitive": _text_or_none(getattr(db_location, 'name_genitive', None)),  # FEAT-250
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{location_id}/details")
async def get_location_details_route(location_id: int, session: AsyncSession = Depends(get_db)):
    data = await crud.get_location_details(session, location_id)
    if not data:
        raise HTTPException(status_code=404, detail="Location not found")
    return data

@router.get("/{location_id}/children", response_model=List[schemas.LocationBase])
async def get_location_children(location_id: int, db: AsyncSession = Depends(get_db)):
    """Получить список дочерних локаций"""
    try:
        children = await crud.get_location_children(db, location_id)
        return [
            {
                "id": child.id,
                "name": child.name,
                "type": child.type,
                "image_url": child.image_url
            }
            for child in children
        ]
    except Exception as e:
        print(f"Ошибка при получении дочерних локаций: {e}")
        return []

@router.delete("/{location_id}/delete", response_model=dict)
async def delete_location_route(
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:delete"))
):
    """
    Удаляет локацию вместе со всеми её дочерними локациями (рекурсивно)
    и со всеми соседними связями.
    """
    try:
        # FEAT-213: a ship's deck / a port on a ship's route can't be deleted here (409).
        await crud.check_location_deletable(session, location_id)
        await crud.delete_location_recursively(session, location_id)
        await session.commit()
        return {"status": "success", "message": f"Location {location_id} and its children have been deleted."}
    except HTTPException as e:
        raise e
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))
# --------------------------------------------------------------------
# NEIGHBORS
# --------------------------------------------------------------------
@router.post("/{location_id}/neighbors/", response_model=schemas.LocationNeighborResponse)
async def create_neighbor(location_id: int, neighbor_data: schemas.LocationNeighborCreate, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:update"))):
    loc = await crud.get_location_by_id(session, location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Локация не найдена")

    neighbor = await crud.get_location_by_id(session, neighbor_data.neighbor_id)
    if not neighbor:
        raise HTTPException(status_code=404, detail="Соседняя локация не найдена")

    # Validate path_data waypoints if provided
    if neighbor_data.path_data is not None:
        if len(neighbor_data.path_data) > 50:
            raise HTTPException(status_code=400, detail="Максимум 50 промежуточных точек на путь")
        for wp in neighbor_data.path_data:
            if not (0 <= wp.x <= 100) or not (0 <= wp.y <= 100):
                raise HTTPException(status_code=400, detail="Координаты точек должны быть в диапазоне 0-100")

    path_data_dicts = [{"x": wp.x, "y": wp.y} for wp in neighbor_data.path_data] if neighbor_data.path_data else None
    result = await crud.add_neighbor(session, location_id, neighbor_data.neighbor_id, neighbor_data.energy_cost, path_data=path_data_dicts)
    return {
        "neighbor_id": result["neighbor_id"],
        "energy_cost": result["energy_cost"],
        "path_data": result["path_data"]
    }

@router.put("/neighbors/{from_id}/{to_id}/path", response_model=schemas.NeighborEdgeResponse)
async def update_neighbor_path(
    from_id: int,
    to_id: int,
    body: schemas.PathDataUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update"))
):
    """Обновляет waypoints пути между двумя соседними локациями"""
    # Validate waypoints
    if len(body.path_data) > 50:
        raise HTTPException(status_code=400, detail="Максимум 50 промежуточных точек на путь")
    for wp in body.path_data:
        if not (0 <= wp.x <= 100) or not (0 <= wp.y <= 100):
            raise HTTPException(status_code=400, detail="Координаты точек должны быть в диапазоне 0-100")

    path_data_dicts = [{"x": wp.x, "y": wp.y} for wp in body.path_data]
    result = await crud.update_neighbor_path(session, from_id, to_id, path_data_dicts)
    if result is None:
        raise HTTPException(status_code=404, detail="Связь соседей не найдена")
    return result


@router.patch("/neighbors/{from_id}/{to_id}/cost", response_model=schemas.NeighborEdgeResponse)
async def update_neighbor_cost_route(
    from_id: int,
    to_id: int,
    body: schemas.NeighborCostUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update"))
):
    """
    Меняет стоимость перехода в обе стороны, не затрагивая нарисованный путь.

    Нужен отдельно от POST /{id}/neighbors/, который обнуляет path_data,
    если его не передать вместе со стоимостью.
    """
    result = await crud.update_neighbor_cost(session, from_id, to_id, body.energy_cost)
    if result is None:
        raise HTTPException(status_code=404, detail="Связь соседей не найдена")
    return result


@router.get("/{location_id}/neighbors/", response_model=List[schemas.LocationNeighborResponse])
async def get_location_neighbors(location_id: int, session: AsyncSession = Depends(get_db)):
    """Получить список соседей для локации"""
    loc = await crud.get_location_by_id(session, location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    
    result = await session.execute(
        select(models.LocationNeighbor).where(models.LocationNeighbor.location_id == location_id)
    )
    neighbors = result.scalars().all()
    
    return [
        {
            "neighbor_id": n.neighbor_id,
            "energy_cost": n.energy_cost
        }
        for n in neighbors
    ]

@router.delete("/{location_id}/neighbors/{neighbor_id}", response_model=dict)
async def delete_neighbor(location_id: int, neighbor_id: int, session: AsyncSession = Depends(get_db), current_user = Depends(require_permission("locations:delete"))):
    """Удаляет связь между локациями"""
    loc = await crud.get_location_by_id(session, location_id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")

    neighbor = await crud.get_location_by_id(session, neighbor_id)
    if not neighbor:
        raise HTTPException(status_code=404, detail="Neighbor location not found")

    # Проверяем, существует ли связь
    result = await session.execute(
        select(models.LocationNeighbor).where(
            models.LocationNeighbor.location_id == location_id,
            models.LocationNeighbor.neighbor_id == neighbor_id
        )
    )
    neighbor_relation = result.scalars().first()
    if not neighbor_relation:
        raise HTTPException(status_code=404, detail="Neighbor relation not found")

    # Удаляем прямую связь
    await session.execute(
        delete(models.LocationNeighbor).where(
            models.LocationNeighbor.location_id == location_id,
            models.LocationNeighbor.neighbor_id == neighbor_id
        )
    )

    # Удаляем обратную связь
    await session.execute(
        delete(models.LocationNeighbor).where(
            models.LocationNeighbor.location_id == neighbor_id,
            models.LocationNeighbor.neighbor_id == location_id
        )
    )

    await session.commit()
    return {"status": "success", "message": "Neighbor relation deleted"}

@router.post("/{location_id}/neighbors/update", response_model=List[schemas.LocationNeighborResponse])
async def update_location_neighbors(
    location_id: int,
    neighbors_data: schemas.LocationNeighborsUpdate,
    db: AsyncSession = Depends(get_db),
    current_user = Depends(require_permission("locations:update"))
):
    """Обновляет список соседей локации"""
    # Проверяем существование локации
    try:
        location = await crud.get_location_by_id(db, location_id)
        if not location:
            raise HTTPException(status_code=404, detail="Location not found")
        
        # Обновляем соседей
        updated_neighbors = await crud.update_location_neighbors(
            db, location_id, neighbors_data.neighbors
        )
        return updated_neighbors
    except HTTPException:
        # 404 / FEAT-213 409 (deck / sea zone links) reach the admin as they are.
        raise
    except Exception as e:
        print(f"Ошибка при обновлении соседей для локации {location_id}: {e}")
        # Возвращаем пустой список вместо ошибки
        return []

# --------------------------------------------------------------------
# POSTS
# --------------------------------------------------------------------
def _validate_intent_post(char_count: int, gate_list: list, quest_min_chars: int = 0, skill_count: int = 0,
                          quest_chips: Optional[list] = None, letter_open: bool = False,
                          choice: bool = False) -> None:
    """FEAT-145 v2: every gate needs at least one target, and the post must be
    long enough for the summed per-target cost (floored at the 300 minimum).

    The shape half lives in ``crud.validate_gate_shape`` so the edit path
    (FEAT-159) rejects a malformed gate with exactly the same wording.

    FEAT-237: the selected quest objectives' ``min_chars`` add to the budget
    (``crud.required_symbols_for_post``). FEAT-238: every skill used adds ``SKILL_GATE_SYMBOL_COST`` (an
    «action», same wording). FEAT-244: `quest_chips` (the selected rows) — a gate a chip requires is inside
    that chip's minimum (`crud.quest_gate_overlap`)."""
    crud.validate_gate_shape(gate_list)
    required = crud.required_symbols_for_post(
        gate_list, quest_min_chars + post_skills.SKILL_GATE_SYMBOL_COST * max(0, int(skill_count or 0))
        + (quest_letters.LETTER_OPEN_SYMBOL_COST if letter_open else 0)  # FEAT-249 stage 3 «Вскрыть письмо»
        + (quest_choices.QUEST_CHOICE_SYMBOL_COST if choice else 0),  # FEAT-257 «Решение»
        quest_chips)
    if char_count < required:
        if quest_min_chars:
            detail = f"Для выбранных действий и заданий нужно минимум {required} символов (сейчас: {char_count})"
        else:
            detail = f"Для выбранных действий нужно минимум {required} символов (сейчас: {char_count})"
        raise HTTPException(status_code=400, detail=detail)


async def _select_post_quests(session: AsyncSession, character_id: int, location_id: int,
                              objective_ids, gate_list: list) -> list:
    """FEAT-237 3.1.4 steps 1–2 (shape of the gates first — the intent check reads their targets)."""
    if not objective_ids:
        return []
    crud.validate_gate_shape(gate_list)
    return await crud.select_post_quest_objectives(session, character_id, location_id, objective_ids, gate_list)


def _quest_min_chars(selected: list) -> int:
    return sum(int(o["min_chars"]) for o in selected or [])


def _recorded_quests(selected: list, recorded: list) -> list:
    """FEAT-237: the eligible rows of the objectives really recorded for the post (their types and minimums
    drive the quest events — stage 1b counters split the free characters)."""
    ids = set(recorded or [])
    return [o for o in selected or [] if o["objective_id"] in ids]


def _with_quest_marks(response, selected: list, recorded: list):
    """FEAT-237: `quest_marks` of a just-created post (only the objectives really recorded)."""
    marks = [{"quest_title": o["quest_title"], "objective_id": o["objective_id"]}
             for o in selected or [] if o["objective_id"] in set(recorded or [])]
    if not marks:
        return response
    data = response if isinstance(response, dict) else schemas.PostResponse.from_orm(response).dict()
    data["quest_marks"] = marks
    return data


def _check_skill_uses_shape(skill_uses) -> None:
    """FEAT-238 §3.4 step 1: each skill at most once per post."""
    ids = [int(u.skill_id) for u in skill_uses or []]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail=post_skills.MSG_DUPLICATE)


async def _create_written_post(session: AsyncSession, post_in, plan, before_commit=None) -> "models.Post":
    """FEAT-238 §3.4 step 5: post + post counter + skill uses in ONE commit. If that commit fails after a cast,
    the spent mana / energy are refunded (heals on targets are not reverted — logged) and 500 is raised.
    FEAT-249 stage 3: `before_commit` (the «Вскрыть письмо» opener) runs inside that commit; its HTTP error (a
    letter opened concurrently) is answered as is, after the refund."""
    try:
        return await crud.create_post(session, post_in, count_as_written=True, skill_plan=plan,
                                      before_commit=before_commit)
    except Exception as exc:
        try:
            await session.rollback()
        except Exception:
            pass
        if plan is None or plan.empty or plan.cast_result is None:
            raise
        logger.error("post commit failed after a skill cast of %s: %s", plan.character_id, type(exc).__name__)
        await post_skills.refund(plan.character_id, plan.cost_mana, plan.cost_energy)
        if isinstance(exc, HTTPException):
            raise
        if plan.restores:
            logger.error("skill restores of %s were applied but the post was not created: %s",
                         plan.character_id, plan.restores)
        raise HTTPException(status_code=500, detail=post_skills.MSG_POST_FAILED)


async def _with_letter_marks(session: AsyncSession, response, letter_quest_id: Optional[int]):
    """FEAT-249 stage 3: `letter_marks` of a just-created post that opened a letter."""
    if letter_quest_id is None:
        return response
    post_id = response["id"] if isinstance(response, dict) else response.id
    try:
        marks = (await quest_letters.letter_marks_for_posts(session, [post_id])).get(int(post_id), [])
    except Exception as exc:  # the post is saved: a missing plate must not fail the request
        logger.warning("letter marks of post %s failed: %s", post_id, type(exc).__name__)
        marks = []
    if not marks:
        return response
    data = response if isinstance(response, dict) else schemas.PostResponse.from_orm(response).dict()
    data["letter_marks"] = marks
    return data


def _with_fields(response, fields: dict):
    """FEAT-257: extra fields of a just-created post's response (untouched without any)."""
    if not fields:
        return response
    data = response if isinstance(response, dict) else schemas.PostResponse.from_orm(response).dict()
    data.update(fields)
    return data


async def _recover_session(session: AsyncSession, post) -> None:
    """FEAT-257: after a failed best-effort step the session is usable again, and so is the saved post."""
    try:
        await session.rollback()
        await session.refresh(post)
    except Exception as exc:
        logger.warning("the session was not recovered after a post: %s", type(exc).__name__)


async def _refresh_quests_for_post(session: AsyncSession, character_id: int, quest_choice, gate_list: list) -> None:
    """FEAT-257: a post that decides something or addresses an NPC sees the quests as they are now (overdue /
    doomed ones failed first). A failure here never fails the post."""
    if quest_choice is None and not _npc_dialogue_targets(gate_list):
        return
    try:
        await _refresh_quests(session, character_id)
    except Exception as exc:
        logger.warning("quest refresh before a post of %s failed: %s", character_id, type(exc).__name__)
        try:
            await session.rollback()
        except Exception:
            pass


async def _check_quest_choice(session: AsyncSession, character_id: int, location_id: int, quest_choice,
                              gate_list: list) -> Optional[int]:
    """FEAT-257: the decision of a new post, before anything is spent (`quest_choices.check_for_post`; the prisoner
    rule of FEAT-248 first). Returns the id of the quest it decides, None without a decision."""
    if quest_choice is None:
        return None
    await check_not_locked_for_quest(
        session, character_id, lambda: crud.get_npc_location(session, int(quest_choice.npc_id)))
    found = await quest_choices.check_for_post(session, character_id, location_id, quest_choice,
                                               _npc_dialogue_targets(gate_list))
    return found.quest_id


async def _check_hand_overs(session: AsyncSession, character_id: int, location_id: int, progress_ids,
                            gate_list: list, decided_quest_id: Optional[int]) -> list:
    """FEAT-259: the «Передать» chips of a new post, before anything is spent. Returns the rows to hand over."""
    rows, shortages = await quest_handover.check_for_post(
        session, character_id, location_id, progress_ids or [], _npc_dialogue_targets(gate_list), decided_quest_id)
    if shortages:
        raise HTTPException(status_code=400, detail=await _shortage_message(session, shortages))
    return rows


async def _hand_over_for_post(character_id: int, rows: list, post_id: int) -> List[quest_handover.HandOver]:
    """FEAT-259: the hand-overs of a saved post, one by one in the order of the chips, each in an own session. Never
    raises: the post is final, a failed hand-over is a result. After an unconfirmed take (inventory-service is
    down) the rest is not tried — the request must not wait for every timeout."""
    results: List[quest_handover.HandOver] = []
    unreachable = False
    for row in rows:
        status, message = quest_handover.FAILED, quest_handover.MSG_FAILED
        if not unreachable:
            try:
                async with async_session() as own_session:
                    done = await _hand_over_to_npc(own_session, character_id, row["npc_id"], row["progress_id"],
                                                   take_timeout=quest_handover.TAKE_TIMEOUT_S)
                status, message = quest_handover.RECEIVED, done["message"]
            except DeliveryAlreadyDone as exc:
                status, message = quest_handover.ALREADY, str(exc.detail)
            except HTTPException as exc:
                unreachable = exc.status_code == 502
                message = quest_handover.MSG_UNCONFIRMED if unreachable else str(exc.detail)
            except Exception as exc:
                logger.error("hand-over %s of post %s failed: %s", row["progress_id"], post_id, type(exc).__name__)
        results.append(quest_handover.result(row, status, message))
    return results


async def _settle_hand_overs(session: AsyncSession, character_id: int, rows: list, post) -> tuple:
    """FEAT-259: (results, response fields) of the post's hand-overs. Ends the read snapshot of the request session, so
    that what follows sees the stages they moved."""
    if not rows:
        return [], {}
    results = await _hand_over_for_post(character_id, rows, int(post.id))
    try:
        await session.commit()
    except Exception as exc:
        logger.warning("the session was not refreshed after hand-overs: %s", type(exc).__name__)
        await _recover_session(session, post)
    return results, {"hand_overs": [h.as_dict() for h in results]}


async def _talks_for_post(session: AsyncSession, character_id: int, location_id: int, gate_list: list) -> list:
    """FEAT-257: the `talk_to` objectives this post will count, as they are before it. Never fails the post."""
    targets = _npc_dialogue_targets(gate_list)
    if not targets:
        return []
    try:
        return await quest_choices.talks_for_post(session, character_id, location_id, targets)
    except Exception as exc:
        logger.warning("talk_to of a post by %s not read: %s", character_id, type(exc).__name__)
        try:
            await session.rollback()
        except Exception:
            pass
        return []


async def _chips_for_post(session: AsyncSession, selected: list, gate_list: list) -> list:
    """FEAT-257: the quest chips of this post for the NPCs it addresses, as the quests stand before it (what they are
    told about the visit). Never fails the post."""
    if not selected:
        return []
    try:
        return await quest_choices.chips_for_post(session, selected, _npc_dialogue_targets(gate_list))
    except Exception as exc:
        logger.warning("quest chips of a post not read for the NPC: %s", type(exc).__name__)
        try:
            await session.rollback()
        except Exception:
            pass
        return []


async def _count_talks(character_id: int, location_id: int, talks: list) -> list:
    """FEAT-257: count the conversations in an own session (the receipts are shared by a post and the dialogue
    window). Errors are logged — opening the window still counts. Returns the counted ones."""
    if not talks:
        return []
    transitions: list = []
    counted: list = []
    try:
        async with async_session() as own_session:
            counted = await quest_choices.count_talks(own_session, character_id, location_id, talks, transitions)
    except Exception as exc:
        logger.warning("talk_to of character %s not counted: %s", character_id, type(exc).__name__)
    if transitions:
        await quest_notify.notify_transitions(transitions)
    return counted


async def _count_dialogue_talk(session: AsyncSession, character_id: int, npc_id: int, location_id: int) -> None:
    """FEAT-257: opening the dialogue window counts the `talk_to` objectives — once per gate, never fails the window."""
    try:
        talks = await quest_choices.open_talks(session, character_id, npc_id)
    except Exception as exc:
        logger.warning("talk_to of character %s not read: %s", character_id, type(exc).__name__)
        await session.rollback()
        return
    await _count_talks(character_id, location_id, talks)


async def _talk_fields(session: AsyncSession, counted: list, post) -> dict:
    """FEAT-257: `talk_progress` of the create response."""
    if not counted:
        return {}
    ai: dict = {}
    try:
        available = await npc_ai_state.feature_available(session)
        for npc_id in {t.npc_id for t in counted}:
            ai[npc_id] = available and await npc_capabilities._npc_ai_enabled(session, npc_id)
    except Exception as exc:
        logger.warning("ai flags of a post's NPCs not read: %s", type(exc).__name__)
        await _recover_session(session, post)
    return {"talk_progress": [{"npc_id": t.npc_id, "npc_name": t.npc_name, "quest_id": t.quest_id,
                               "quest_title": t.quest_title, "ai_replies": bool(ai.get(t.npc_id))} for t in counted]}


async def _settle_quest_choice(session: AsyncSession, applier, character_id: int, post) -> dict:
    """FEAT-257: after the commit of a decision post — the gift, the notifications, the response fields. The post and
    the decision are final by now, so nothing here may fail the request."""
    if applier is None or applier.effect is None:
        return {}
    effect, post_id = applier.effect, int(post.id)
    fields = {"choice_gift": (await quest_choices.deliver_gift(post_id)).as_choice_gift()}
    try:
        if effect.transitions:
            await quest_notify.notify_transitions(effect.transitions)
        if effect.failures:
            await quest_notify.notify_failures(effect.failures)
        fields["choice_mark"] = (await quest_choices.choice_marks_for_posts(session, [post_id])).get(post_id)
        fields["quest_update"] = await crud.option_effect_notice(session, character_id, effect)
    except Exception as exc:
        logger.warning("the response of decision post %s is incomplete: %s", post_id, type(exc).__name__)
        await _recover_session(session, post)
    return fields


def _with_skill_marks(response, plan):
    """FEAT-238: `skill_marks` of a just-created post."""
    marks = post_skills.marks_of_plan(plan)
    if not marks:
        return response
    data = response if isinstance(response, dict) else schemas.PostResponse.from_orm(response).dict()
    data["skill_marks"] = marks
    return data


MSG_NPC_PURPOSE_DUPLICATE = "Цель обращения к жителю указана дважды"
MSG_NPC_PURPOSE_NOT_TARGET = "Цель обращения указана для жителя, к которому пост не обращён"


def _npc_dialogue_targets(gate_list: list) -> List[int]:
    """FEAT-246: NPC ids addressed by this post's `npc_dialogue` gate(s), in target order, unique."""
    out: List[int] = []
    for g in gate_list or []:
        if g.get("action_type") == "npc_dialogue":
            for t in g.get("targets") or []:
                if int(t) not in out:
                    out.append(int(t))
    return out


def _check_npc_purposes(npc_purposes, gate_list: list) -> None:
    """FEAT-246 §3.4-A: each NPC at most once, and only NPCs this post addresses with `npc_dialogue`.
    Whether the NPC currently offers that purpose is NOT checked (advisory; the pipeline downgrades to chat)."""
    ids = [int(p.npc_id) for p in npc_purposes or []]
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=400, detail=MSG_NPC_PURPOSE_DUPLICATE)
    targets = set(_npc_dialogue_targets(gate_list))
    if any(i not in targets for i in ids):
        raise HTTPException(status_code=400, detail=MSG_NPC_PURPOSE_NOT_TARGET)


def _schedule_npc_ai(background_tasks: BackgroundTasks, *, post_id: int, character_id: int, user_id,
                     location_id: int, gate_list: list, npc_purposes, authorization: Optional[str],
                     quest_choice=None, talked: Optional[list] = None,
                     came_for: Optional[list] = None, handed: Optional[list] = None) -> None:
    """FEAT-246 §3.5: the AI-reply task, added LAST (after XP / quest tasks) and only for a post that addresses
    NPCs with `npc_dialogue` or (FEAT-257) makes a decision — then the chosen NPC reacts first. Everything else
    (AI-enabled filter, switch, fuse, the ready line) is decided inside the task."""
    targets = _npc_dialogue_targets(gate_list)
    extra: dict = {"talked": list(talked)} if talked else {}
    if came_for:
        extra["came_for"] = list(came_for)
    if handed:
        extra["handed"] = list(handed)  # FEAT-259: `quest_handover.HandOver` results
    if quest_choice is not None:
        chosen = int(quest_choice.npc_id)
        targets = [chosen] + [t for t in targets if t != chosen]
        extra["choice_post_id"] = int(post_id)
    if not targets:
        return
    background_tasks.add_task(
        npc_ai.handle_post, post_id=int(post_id), character_id=int(character_id),
        user_id=int(user_id) if user_id else None, location_id=int(location_id), npc_ids=targets,
        purposes={int(p.npc_id): p.purpose for p in npc_purposes or []}, authorization=authorization, **extra)


def _with_npc_purposes(response, npc_purposes):
    """FEAT-246: `npc_purposes` marks of a just-created post."""
    if not npc_purposes:
        return response
    data = response if isinstance(response, dict) else schemas.PostResponse.from_orm(response).dict()
    data["npc_purposes"] = [{"npc_id": int(p.npc_id), "purpose": p.purpose, "label": purpose_label(p.purpose)}
                            for p in npc_purposes]
    return data


OWN_CHOICES_MAX_POSTS = 100
MSG_NPC_GATE = "Нужен пост-намерение «Диалог с НПС» с этим персонажем"
MSG_NPC_DIALOGUE_GATE = "Нужен пост-намерение «Диалог с НПС» с этим персонажем, чтобы заговорить"


async def _quest_reward_location(session, quest, row_anchor_location_id: Optional[int] = None) -> Optional[int]:
    """Location whose treasury pays the quest gold: the giver NPC's location (FEAT-219, unchanged); FEAT-222 D5:
    a board quest — the board's location (`quest_anchor`, even for a switched-off board); FEAT-223 D15: an item /
    place quest — its `AnchorRef` (place location; item: turn-in NPC / board, else the row's accept-time
    location). None = the caller falls back to the character's location (orphaned board quest / unplaced NPC)."""
    ref = quest_anchor.anchor_ref(quest, row_anchor_location_id=row_anchor_location_id)
    if quest_anchor.is_sourceless_anchor(ref):
        return await quest_anchor.anchor_location(session, ref)
    if quest.npc_id:
        return await crud.get_npc_location(session, quest.npc_id)
    return await quest_anchor.anchor_location_id(session, None, getattr(quest, "board_id", None))


async def _require_npc_gate(session, character_id: int, npc_id: int, message: str = MSG_NPC_GATE) -> None:
    """FEAT-145: interacting with an NPC (dialogue / shop) needs an npc_dialogue
    post naming THAT NPC."""
    npc_row = (await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :id"), {"id": npc_id},
    )).fetchone()
    npc_loc = npc_row[0] if npc_row else None
    if npc_loc is not None and not await crud.check_action_gate(
        session, character_id, int(npc_loc), "npc_dialogue", npc_id
    ):
        raise HTTPException(status_code=403, detail=message)
    # FEAT-197 D8: the NPC's reputation tier gate (region of the NPC) — 403 «Нужна репутация: X»
    await reputation_read.require_npc_tier(session, character_id, npc_id)


MSG_BOARD_GATE = "Нужен пост-намерение «Изучить доску» в этой локации"
MSG_BOARD_NOT_HERE = "Вы не у этой доски"
MSG_TAKE_AT_BOARD = "Это задание берут на доске «{board}» ({location})"
MSG_TAKEN_FROM_NPC = "Это задание выдаёт житель"
MSG_TAKE_BY_ITEM = "Это задание можно взять, только прочитав записку"  # FEAT-223 D5
MSG_TAKE_BY_PLACE = "Это задание можно взять только на месте находки"
SOURCE_TAKE_VIA_ITEM = "item"
SOURCE_TAKE_VIA_PLACE = "place"
SOURCE_TAKE_VIA_GM = "gm"  # FEAT-224 D2: a GM assignment (offer accept / direct) — no source / place checks
MSG_TAKE_PERSONAL = "Это задание выдаёт только Летописец"
MSG_QUEST_NOT_FOUND_OR_INACTIVE = "Квест не найден или неактивен"


async def _require_board_gate(session, character_id: int, board) -> None:
    """FEAT-222 D8 (mirror of `_require_npc_gate`): the board is switched on (404 «Доска не найдена»), the
    character stands in its location (403 «Вы не у этой доски») and has an open targetless «Изучить доску» gate
    there (403). The gate is checked, never consumed. Access conditions are NOT checked here (the accept checks
    them; a turn-in never re-checks them)."""
    if board is None or not board.is_active:
        raise HTTPException(status_code=404, detail=crud.MSG_BOARD_NOT_FOUND)
    loc_row = (await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :id"), {"id": character_id},
    )).fetchone()
    if not loc_row or loc_row[0] is None or int(loc_row[0]) != int(board.location_id):
        raise HTTPException(status_code=403, detail=MSG_BOARD_NOT_HERE)
    if not await crud.board_gate_open(session, character_id, int(board.location_id)):
        raise HTTPException(status_code=403, detail=MSG_BOARD_GATE)


async def _require_source_take(session, quest, character_id: int, board_id: Optional[int],
                               via: Optional[str] = None) -> None:
    """FEAT-222 D9 + FEAT-223 D5: where a quest may be taken (checked for the caller only — the party leader).
    * npc   — `board_id` given -> 409 «Это задание выдаёт житель»; otherwise nothing (unchanged behaviour);
    * board — only at its own switched-on board (404 orphaned / switched off, 409 no / another board), standing
              there with the gate (D8) and passing the board access (403 «Нужно: …» / faction text / «Закрыто»);
    * item  — only by reading the note: the generic accept (`via` None) -> 409; the item route (`via='item'`)
              does its own checks (link, bag, ledger);
    * place — only on the spot: the generic accept -> 409; the discovery route (`via='place'`) checks the
              discovery predicate itself;
    * personal (FEAT-224 D2) — only from a GM: the generic accept (with or without `board_id`) -> 409.
    `via='gm'` (`quest_assign`: an offer accepted by its addressee / a direct GM assignment) returns at once for
    EVERY source — no board / note / place checks."""
    if quest is None:
        return  # `crud.accept_quest` answers 404 as before
    if via == SOURCE_TAKE_VIA_GM:
        return
    source = quest.source_type or schemas.QUEST_SOURCE_NPC
    if source == schemas.QUEST_SOURCE_PERSONAL:
        raise HTTPException(status_code=409, detail=MSG_TAKE_PERSONAL)
    if source == schemas.QUEST_SOURCE_ITEM:
        if via != SOURCE_TAKE_VIA_ITEM or board_id is not None:
            raise HTTPException(status_code=409, detail=MSG_TAKE_BY_ITEM)
        return
    if source == schemas.QUEST_SOURCE_PLACE:
        if via != SOURCE_TAKE_VIA_PLACE or board_id is not None:
            raise HTTPException(status_code=409, detail=MSG_TAKE_BY_PLACE)
        return
    if source == schemas.QUEST_SOURCE_NPC:
        if board_id is not None:
            raise HTTPException(status_code=409, detail=MSG_TAKEN_FROM_NPC)
        return
    board = await crud.get_active_board(session, int(quest.board_id)) if quest.board_id else None
    if not quest.is_active or board is None:
        raise HTTPException(status_code=404, detail=MSG_QUEST_NOT_FOUND_OR_INACTIVE)
    if board_id is None or int(board_id) != int(board.id):
        location_name = (await session.execute(
            text("SELECT name FROM Locations WHERE id = :id"), {"id": int(board.location_id)})).scalar()
        raise HTTPException(status_code=409, detail=MSG_TAKE_AT_BOARD.format(
            board=board.name, location=location_name or crud.TURN_IN_LOCATION_FALLBACK_NAME))
    await _require_board_gate(session, character_id, board)
    access = (await crud.board_access(session, character_id, [board]))[int(board.id)]
    if access.locked:
        raise HTTPException(status_code=403, detail=access.locked_reason)


@router.post("/posts/", response_model=schemas.PostResponse)
async def create_new_post(
    post_data: schemas.PostCreate,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
    authorization: Optional[str] = Header(None),  # FEAT-246: forwarded to the quartermaster probe
):
    await verify_character_ownership(session, post_data.character_id, current_user.id)
    # FEAT-198: a jailed character may post in the location they are in (the jail).
    # FEAT-202: no prison move here — posting elsewhere still requires being there.
    await check_not_locked_for_post(session, post_data.character_id, post_data.location_id,
                                    allow_prison_move=False)
    await check_not_in_battle(session, post_data.character_id, "Вы не можете писать посты во время боя")
    await check_not_gathering(session, post_data.character_id, "Вы не можете писать посты во время добычи")

    # Defense-in-depth: verify the character is physically in the target location.
    # Staff (admin/moderator) may post anywhere.
    if getattr(current_user, "role", None) not in ("admin", "moderator"):
        loc_row = await session.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": post_data.character_id},
        )
        row = loc_row.fetchone()
        current_location = row[0] if row else None
        if current_location is None or int(current_location) != int(post_data.location_id):
            raise HTTPException(status_code=403, detail="Вы не находитесь в этой локации")

    # Validate minimum post length (strip HTML before counting)
    plain_text = crud.strip_html_tags(post_data.content)
    char_count = len(plain_text)
    if char_count < crud.MIN_POST_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Минимальная длина поста — {crud.MIN_POST_LENGTH} символов (сейчас: {char_count})",
        )

    # FEAT-145 v2 intent-post validation (multi-gate).
    gate_list = crud.normalize_gates(
        getattr(post_data, "post_type", "regular"),
        getattr(post_data, "targets", []),
        getattr(post_data, "gates", []),
    )
    quest_choice = getattr(post_data, "quest_choice", None)  # FEAT-257
    await _refresh_quests_for_post(session, post_data.character_id, quest_choice, gate_list)
    # FEAT-237: quest objectives this post is written for (eligibility + required intents), then the budget.
    quest_selected = await _select_post_quests(
        session, post_data.character_id, post_data.location_id,
        getattr(post_data, "quest_objective_ids", None) or [], gate_list)
    skill_uses = getattr(post_data, "skill_uses", None) or []
    _check_skill_uses_shape(skill_uses)  # FEAT-238
    npc_purposes = getattr(post_data, "npc_purposes", None) or []
    _check_npc_purposes(npc_purposes, gate_list)  # FEAT-246
    # FEAT-249 stage 3: «Вскрыть письмо» — the character's own sealed letter (checked before anything is spent)
    letter_quest_id = await quest_letters.check_sealed(
        session, post_data.character_id, getattr(post_data, "open_letter_quest_id", None))
    decided_quest_id = await _check_quest_choice(
        session, post_data.character_id, post_data.location_id, quest_choice, gate_list)
    hand_over_rows = await _check_hand_overs(  # FEAT-259
        session, post_data.character_id, post_data.location_id,
        getattr(post_data, "deliver_progress_ids", None), gate_list, decided_quest_id)
    _validate_intent_post(char_count, gate_list, _quest_min_chars(quest_selected), len(skill_uses),
                          quest_selected, letter_open=letter_quest_id is not None,
                          choice=quest_choice is not None)
    # FEAT-211 3.12: caravan targets must stand in this location right now.
    await crud.validate_caravan_targets(session, gate_list, post_data.location_id)
    # FEAT-237 3.3.1: player / NPC interaction targets must stand on this location.
    await crud.validate_character_gate_targets(
        session, gate_list, post_data.location_id, post_data.character_id)
    # FEAT-238: plan the skills (ownership, cooldown, targets), then lock the post counter and cast.
    skill_plan = await post_skills.plan_skill_uses(
        session, post_data.character_id, post_data.location_id, skill_uses)
    # FEAT-257: the conversations this post counts — as the quests stand before it (and before its decision)
    talks = await _talks_for_post(session, post_data.character_id, post_data.location_id, gate_list)
    came_for = await _chips_for_post(session, quest_selected, gate_list)
    if quest_choice is not None:
        # FEAT-257: end the read-only transaction, so the hook re-checks the decision on a fresh MySQL snapshot. It
        # must happen BEFORE the cast: `execute_plan` holds the post-counter lock until the post commit.
        await session.commit()
    await post_skills.execute_plan(session, skill_plan)

    choice_applier = quest_choices.choice_applier(post_data.character_id, quest_choice)
    result = await _create_written_post(session, post_data, skill_plan, quest_choices.compose_hooks(
        quest_letters.opener(post_data.character_id, letter_quest_id), choice_applier))

    # Grant the action gates this intent post unlocks (FEAT-145).
    if gate_list:
        try:
            # FEAT-246: the purposes go into the same commit as the gates
            crud.add_post_npc_purposes(session, result.id, post_data.character_id, npc_purposes)
            await crud.create_action_gates(
                session, post_data.character_id, post_data.location_id,
                result.id, gate_list,
            )
        except Exception as e:
            logger.warning(f"create_action_gates failed for post: {type(e).__name__}")
            await _recover_session(session, result)
    # FEAT-237: record the claimed objectives (a failure keeps the post, but those objectives get no event)
    post_id = result.id
    quest_recorded = await crud.record_post_quest_objectives(
        session, post_id, post_data.character_id, quest_selected, post_obj=result)
    # FEAT-257: counted before the response — the AI task and the page's first refetch see the new stage
    talked = await _count_talks(post_data.character_id, post_data.location_id, talks)
    # FEAT-259: the items go before the response and before the AI answer; the gate of this post is open by now
    handed, hand_over_fields = await _settle_hand_overs(session, post_data.character_id, hand_over_rows, result)
    choice_fields = {**hand_over_fields, **await _talk_fields(session, talked, result),
                     **await _settle_quest_choice(session, choice_applier, post_data.character_id, result)}

    # Calculate XP and schedule background award + log
    char_count, xp = crud.calculate_post_xp(post_data.content)

    # Fetch location name for the log description
    loc_result = await session.execute(
        select(models.Location).where(models.Location.id == post_data.location_id)
    )
    loc = loc_result.scalars().first()
    location_name = loc.name if loc else f"локация #{post_data.location_id}"

    background_tasks.add_task(
        crud.award_post_xp_and_log,
        post_data.character_id,
        result.id,
        post_data.location_id,
        location_name,
        char_count,
        xp,
    )

    # Fire-and-forget: trigger mob spawn check
    background_tasks.add_task(
        _try_spawn_mob, post_data.location_id, post_data.character_id
    )

    # Track cumulative stats: total_posts
    background_tasks.add_task(
        _track_cumulative_stats, post_data.character_id, {"total_posts": 1}
    )

    # Quest auto-progress (FEAT-219 one in-process batch; FEAT-237: only the selected chips — rp_post + counters).
    # `char_count` here is the XP count of calculate_post_xp — the same plain-text length as above.
    background_tasks.add_task(
        _emit_quest_events, post_data.character_id,
        _post_quest_events(post_data.location_id, char_count, gate_list, post_id,
                           _recorded_quests(quest_selected, quest_recorded),
                           post_skills.SKILL_GATE_SYMBOL_COST * len(skill_uses)),
    )

    # FEAT-246: the AI-reply task — last
    _schedule_npc_ai(background_tasks, post_id=post_id, character_id=post_data.character_id,
                     user_id=current_user.id, location_id=post_data.location_id, gate_list=gate_list,
                     npc_purposes=npc_purposes, authorization=authorization, quest_choice=quest_choice,
                     talked=talked, handed=handed,
                     came_for=[c for c in came_for if c.objective_id in (quest_recorded or [])])

    # FEAT-249 source 1: inline (the frontend refetches the markers right after this response), capped, own session
    await _record_seen_lead(post_data.character_id, post_data.location_id)

    return _with_fields(_with_npc_purposes(await _with_letter_marks(session, _with_skill_marks(
        _with_quest_marks(result, quest_selected, quest_recorded), skill_plan), letter_quest_id), npc_purposes),
        choice_fields)

@router.get("/posts/latest", response_model=List[schemas.LatestPostResponse])
async def get_latest_posts(
    limit: int = 5,
    session: AsyncSession = Depends(get_db),
):
    """Latest roleplay posts across all locations for the homepage activity
    widget. Ordered newest-first, each enriched with its location so the client
    can render a location plate and link to it. Public read (no auth), same as
    the per-location posts endpoint below."""
    # Clamp to a sane range so the widget can't ask for an unbounded feed.
    limit = max(1, min(limit, 20))
    return await crud.get_latest_posts_details(session, limit)


@router.get("/posts/feed", response_model=schemas.PostsFeedResponse)
async def get_posts_feed(
    days: int = Query(crud.FEED_DAYS_MAX, ge=crud.FEED_DAYS_MIN, le=crud.FEED_DAYS_MAX),
    before_id: Optional[int] = Query(None, ge=1),
    limit: int = Query(20, ge=crud.FEED_LIMIT_MIN, le=crud.FEED_LIMIT_MAX),
    author: str = Query("all", regex="^(all|players|npc)$"),
    session: AsyncSession = Depends(get_db),
):
    """FEAT-266: the full «Живая лента» page — every post of the last ``days`` days (1–7), newest first,
    ``limit`` (1–20) per page, cursor ``before_id`` from the previous page's ``next_before_id``. Same
    visibility as ``/posts/latest``. ``author``: all | players | npc. Public read (no auth)."""
    return await crud.get_posts_feed(session, days=days, before_id=before_id, limit=limit, author=author)


@router.get("/{location_id}/posts/", response_model=List[schemas.PostResponse])
async def get_posts_in_location(location_id: int, session: AsyncSession = Depends(get_db)):
    return await crud.get_posts_by_location(session, location_id)


@router.get("/posts/quest-choices", response_model=List[schemas.OwnPostChoice])
async def get_own_quest_choices(
    character_id: int = Query(..., ge=1),
    post_ids: str = Query(..., max_length=1500, description="id постов через запятую"),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-257: the exact decisions of the character's own posts («Решение: …»). Owner / staff only — the public
    `choice_mark` of the feed names the NPC alone."""
    try:
        ids = [int(p) for p in post_ids.split(",") if p.strip()]
    except ValueError:
        raise HTTPException(status_code=422, detail="Неверный список постов")
    if len(ids) > OWN_CHOICES_MAX_POSTS:
        raise HTTPException(status_code=422, detail=f"Не больше {OWN_CHOICES_MAX_POSTS} постов за раз")
    await visibility.require_private_access(session, character_id, current_user)
    return await quest_choices.own_choices(session, character_id, ids)


@router.get("/posts/character-stats", response_model=schemas.CharacterPostStatsResponse)
async def get_character_post_stats(
    character_ids: str = "",
    session: AsyncSession = Depends(get_db),
):
    """Internal batch endpoint: return post count and last post date per character."""
    if not character_ids or not character_ids.strip():
        return {"stats": {}}

    # Parse comma-separated IDs, skip invalid values
    parsed_ids: list[int] = []
    for raw in character_ids.split(","):
        raw = raw.strip()
        if not raw:
            continue
        try:
            parsed_ids.append(int(raw))
        except ValueError:
            continue

    if not parsed_ids:
        return {"stats": {}}

    # Cap at 50 to prevent abuse
    if len(parsed_ids) > 50:
        parsed_ids = parsed_ids[:50]

    stats = await crud.get_character_post_stats(session, parsed_ids)
    return {"stats": stats}


@router.post("/posts/{post_id}/like", status_code=201)
async def like_post(
    post_id: int,
    body: schemas.PostLikeRequest,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Add a like to a post. Requires character ownership."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    like = await crud.like_post(session, post_id, body.character_id)
    return {"status": "liked", "post_id": post_id, "character_id": body.character_id}


@router.delete("/posts/{post_id}/like", status_code=200)
async def unlike_post(
    post_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Remove a like from a post. Requires character ownership."""
    await verify_character_ownership(session, character_id, current_user.id)
    await crud.unlike_post(session, post_id, character_id)
    return {"status": "unliked", "post_id": post_id, "character_id": character_id}


@router.put("/posts/{post_id}", response_model=schemas.PostEditResponse)
async def edit_post_route(
    post_id: int,
    body: schemas.PostEditRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Edit the text of a post (FEAT-159, Phase A).

    A non-admin author may edit their own post only while nobody has posted
    after it in that location and only within an hour of PUBLICATION (never of
    the last edit — otherwise the window renews itself forever). Role ``admin``
    bypasses both limits unconditionally — on their own posts as well as on
    other people's; **moderators do not** — this route deliberately does not use
    ``get_admin_user``, which admits them, and checks
    ``current_user.role == "admin"`` instead.

    Both limits are re-decided server-side at save time inside one transaction
    holding ``SELECT ... FOR UPDATE`` on the post row; the client-side check is
    a convenience only. The residual race (another player's post committing in
    the milliseconds around Save) is accepted and documented in
    ``crud.edit_post`` — locking the whole location would serialise all posting
    there to protect a check nothing else reads.

    XP is **not** recomputed: it was awarded at publication, and recomputing it
    would turn "keep appending text" into a farming route.

    **Gates (Phase B).** ``body.gates`` are gates to ADD, and they do not fire:
    the edit writes a ``post_gate_requests`` row and nothing else, so a gate the
    player forgot at publication unlocks its mechanic only once an admin
    approves the request. Gates the post already owns cannot be named, changed
    or removed here. The symbol budget is recomputed over ALL of them at once —
    existing ``action_gates`` rows of every status, the gates of any pending
    request, and the newly requested ones — so a post cannot buy a second set of
    gates with text it has already spent.

    **Quest chips (FEAT-243).** ``body.quest_objective_ids`` (optional) is the
    post's full chip set: recorded chips cannot be dropped; new ones are added
    by the author within an hour of publication, validated as at publication
    and credited in the same commit as the edit. The «задание выполнено» /
    stage notifications go out after the commit.
    """
    transitions: list = []
    result = await crud.edit_post(
        session,
        post_id=post_id,
        content=body.content,
        user_id=current_user.id,
        is_admin=getattr(current_user, "role", None) == "admin",
        gates=body.gates,
        quest_objective_ids=body.quest_objective_ids,
        transitions_out=transitions,
    )
    if transitions:
        background_tasks.add_task(quest_notify.notify_transitions, transitions)
    return result


@router.get("/posts/{post_id}/versions", response_model=schemas.PostVersionHistory)
async def get_post_versions_route(
    post_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("posts:history")),
):
    """Edit history of a post (FEAT-160) — who changed what, and when.

    Guarded by the ``posts:history`` permission, deliberately granted to **no
    role** (user-service migration 0029). Admins hold it implicitly through
    ``get_effective_permissions``; moderators do **not**, so neither
    ``get_admin_user`` (which admits them) nor the hard ``get_strict_admin_user``
    gate is used here — the permission can be delegated to one named person via
    ``user_permissions`` without a deploy.

    Versions come back ascending, the post's current text last
    (``is_current = true``). ``original_available = false`` means the post was
    edited before this feature shipped: the earliest wording is gone and
    version 1 carries ``created_at = null``.
    """
    return await crud.get_post_versions(session, post_id)


@router.get("/admin/data", response_model=schemas.AdminPanelData)
async def get_admin_panel_data_route(session: AsyncSession = Depends(get_db), current_user=Depends(require_permission("locations:read"))):
    """
    Возвращает все данные для админ панели одним запросом
    """
    return await crud.get_admin_panel_data(session)


@router.get("/{location_id}/client/details", response_model=schemas.LocationClientDetails)
async def get_location_client_details(
    location_id: int,
    character_id: Optional[int] = Query(
        None,
        description=(
            "Optional viewing-character id. When provided, that character's "
            "due gathering sessions are lazy-finalized before the response "
            "is built (FEAT-128 §3.5.2). When omitted, all overdue active "
            "sessions are finalized so the surface stays consistent."
        ),
    ),
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """
    Возвращает детальную информацию о локации для клиента.
    Помимо базовых данных локации, включает:
      - Список соседей
      - Список персонажей (игроков) в локации
      - Посты пользователей, обогащенные информацией о профиле автора, полученной из Character‑service
      - is_favorited (если пользователь авторизован)
      - gathering_nodes — ноды добычи на локации (FEAT-128)
    """
    # FEAT-128 task #11: lazy-finalize any due gathering sessions BEFORE we
    # build the response so the active-sessions list and current_bank values
    # reflect the latest state. Best-effort: failures inside the helper are
    # logged but never break the location load.
    try:
        await crud.finalize_due_sessions(session, character_id=character_id)
    except Exception as exc:
        logger.warning(
            "Lazy-finalize failed for location %s (character_id=%s): %s",
            location_id, character_id, exc,
        )
        try:
            await session.rollback()
        except Exception:
            pass

    user_id = current_user.id if current_user else None
    # FEAT-207: viewer-aware closed marks only for the viewer's own character (else public labels)
    viewer = await faction_read.owned_character(session, character_id, user_id)
    data = await crud.get_client_location_details(session, location_id, user_id=user_id,
                                                  viewer_character_id=viewer)
    if not data:
        raise HTTPException(status_code=404, detail="Location not found")
    return data


# --------------------------------------------------------------------
# FAVORITES
# --------------------------------------------------------------------
@router.post("/{location_id}/favorite")
async def add_favorite(
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Добавить локацию в избранное."""
    await crud.add_favorite(session, current_user.id, location_id)
    return {"detail": "Локация добавлена в избранное"}


@router.delete("/{location_id}/favorite")
async def remove_favorite(
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Удалить локацию из избранного."""
    await crud.remove_favorite(session, current_user.id, location_id)
    return {"detail": "Локация удалена из избранного"}


# --------------------------------------------------------------------
# PLAYER TAGGING
# --------------------------------------------------------------------
@router.post("/{location_id}/tag-player")
async def tag_player(
    location_id: int,
    body: schemas.TagPlayerRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Отправить уведомление другому игроку с приглашением на локацию.
    Отправитель должен владеть персонажем sender_character_id.
    """
    # Prevent self-tagging
    if current_user.id == body.target_user_id:
        raise HTTPException(status_code=400, detail="Нельзя отметить самого себя")

    # Verify character ownership
    await verify_character_ownership(session, body.sender_character_id, current_user.id)
    await check_not_activity_locked(session, body.sender_character_id)

    # Get sender character name from character-service
    async with httpx.AsyncClient(timeout=5.0) as client:
        profile_url = f"{settings.CHARACTER_SERVICE_URL}/characters/{body.sender_character_id}/profile"
        resp = await client.get(profile_url)
        if resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Профиль персонажа не найден")
        profile_data = resp.json()
    character_name = profile_data.get("character_name", "Неизвестный")

    # Get location name
    result = await session.execute(
        select(models.Location).where(models.Location.id == location_id)
    )
    loc = result.scalars().first()
    if not loc:
        raise HTTPException(status_code=404, detail="Локация не найдена")

    message = f"{character_name} зовёт вас на локацию «{loc.name}»"
    background_tasks.add_task(publish_notification_sync, body.target_user_id, message)

    return {"detail": "Уведомление отправлено"}


@router.post("/{destination_location_id}/move_and_post", response_model=schemas.PostResponse)
async def move_and_post(
        destination_location_id: int,
        movement: schemas.MovementPostRequest,
        background_tasks: BackgroundTasks,
        session: AsyncSession = Depends(get_db),
        current_user=Depends(get_current_user_via_http),
        authorization: Optional[str] = Header(None),  # FEAT-246: forwarded to the quartermaster probe
):
    """
    Эндпоинт для перемещения персонажа в новую локацию и одновременного создания поста.

    Логика:
      1. Получаем профиль персонажа через Character‑service, чтобы узнать его текущую локацию.
      2. Если current_location_id не указан (NULL), разрешаем переход в любую локацию.
         Иначе проверяем, является ли destination_location_id соседней локацией от текущей.
      3. Получаем стоимость перехода (energy_cost).
      4. Вызываем Attributes‑service для проверки наличия достаточной выносливости (current_stamina).
      5. Создаём пост для destination_location_id.
      6. Обновляем текущую локацию персонажа через Character‑service.
      7. Вызываем Attributes‑service для списания выносливости на стоимость перехода.
    """
    # 0. Проверяем, что персонаж принадлежит текущему пользователю
    await verify_character_ownership(session, movement.character_id, current_user.id)
    # FEAT-198: a jailed character may only post where they are (the jail); no move.
    # FEAT-202: a country prisoner may also move inside the prison district subtree.
    post_outcome = await check_not_locked_for_post(session, movement.character_id, destination_location_id,
                                                   allow_prison_move=True)
    await check_not_in_battle(session, movement.character_id, "Вы не можете покинуть локацию во время боя")
    await check_not_gathering(session, movement.character_id, "Вы не можете покинуть локацию во время добычи")

    # 1. Получаем профиль персонажа (чтобы узнать current_location_id)
    async with httpx.AsyncClient(timeout=5.0) as client:
        profile_resp = await _get_character_profile(client, movement.character_id)
        if profile_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Профиль персонажа не найден")
        profile_data = profile_resp.json()
    current_location = profile_data.get("current_location_id")  # может быть NULL

    # 1.5. Проверяем кулдаун перемещения (только если реально перемещаемся)
    actually_moving = (
        current_location is not None
        and int(current_location) != destination_location_id
    )
    if actually_moving:
        travel_cooldown_until = profile_data.get("travel_cooldown_until")
        if travel_cooldown_until:
            cooldown_dt = datetime.fromisoformat(
                travel_cooldown_until.replace("Z", "+00:00")
            )
            now = datetime.now(timezone.utc)
            if cooldown_dt.tzinfo is None:
                cooldown_dt = cooldown_dt.replace(tzinfo=timezone.utc)
            if cooldown_dt > now:
                remaining = int((cooldown_dt - now).total_seconds())
                minutes = remaining // 60
                seconds = remaining % 60
                raise HTTPException(
                    status_code=400,
                    detail=f"Перемещение будет доступно через {minutes} мин {seconds} сек",
                )

    # 2. Проверяем, можно ли переходить в целевую локацию
    # FEAT-213 (G2): nobody may stand in a sea zone.
    if current_location is None or int(current_location) != destination_location_id:
        await _refuse_sea_zone_destination(session, destination_location_id)
    if current_location is None:
        # персонаж ещё ни разу не «стоял» в локации – позволяем перемещаться куда угодно
        movement_cost = 0
    elif int(current_location) == destination_location_id:
        # остаётся в той же самой локации
        movement_cost = 0
    else:
        # проверяем, действительно ли dest — сосед current
        q = await session.execute(
            select(models.LocationNeighbor).where(
                models.LocationNeighbor.location_id == current_location,
                models.LocationNeighbor.neighbor_id == destination_location_id
            )
        )
        neighbor = q.scalars().first()
        if neighbor:
            movement_cost = neighbor.energy_cost
        else:
            # FEAT-213 §3.6: the port <-> deck passage of a docked ship (character-service re-checks
            # under the ship lock in update_location).
            sea_passage = await sea_read.passage(
                session, movement.character_id, int(current_location), destination_location_id)
            if sea_passage is None:
                raise HTTPException(
                    status_code=400,
                    detail="Целевая локация не является соседней"
                )
            if not sea_passage.allowed:
                raise HTTPException(status_code=sea_passage.status_code, detail=sea_passage.refusal)
            movement_cost = sea_read.PASSAGE_ENERGY_COST

    # FEAT-207: closed faction territory — refused BEFORE the post is created (character-service re-checks)
    if current_location is None or int(current_location) != destination_location_id:
        faction_refusal = await faction_read.location_access(session, movement.character_id, destination_location_id)
        if faction_refusal:
            raise HTTPException(status_code=403, detail=faction_refusal)

    # 3. Проверяем, достаточно ли выносливости (stamina)
    async with httpx.AsyncClient(timeout=5.0) as client:
        # FEAT-171 A1i: чтение атрибутов уходит во внутренний двойник.
        attr_url = (
            f"{settings.ATTRIBUTES_SERVICE_URL}"
            f"/attributes/internal/{movement.character_id}"
        )
        attr_resp = await client.get(attr_url, headers=_internal_token_headers())
        if attr_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Характеристики персонажа не найдены")
        attr_data = attr_resp.json()
        current_stamina = attr_data.get("current_stamina", 0)
        if current_stamina < movement_cost:
            raise HTTPException(status_code=400, detail="Недостаточно выносливости для перехода")

    # 4. Validate minimum post length (strip HTML before counting)
    plain_text = crud.strip_html_tags(movement.content)
    plain_char_count = len(plain_text)
    if plain_char_count < crud.MIN_POST_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Минимальная длина поста — {crud.MIN_POST_LENGTH} символов (сейчас: {plain_char_count})",
        )

    # FEAT-145 v2 intent-post validation (shared with /posts/).
    mp_gates = crud.normalize_gates(
        getattr(movement, "post_type", "regular"),
        getattr(movement, "targets", []),
        getattr(movement, "gates", []),
    )
    mp_choice = getattr(movement, "quest_choice", None)  # FEAT-257
    await _refresh_quests_for_post(session, movement.character_id, mp_choice, mp_gates)
    # FEAT-237 (Q3 default): quest objectives of the DESTINATION — the post is written there.
    mp_quests = await _select_post_quests(
        session, movement.character_id, destination_location_id,
        getattr(movement, "quest_objective_ids", None) or [], mp_gates)
    mp_skill_uses = getattr(movement, "skill_uses", None) or []
    _check_skill_uses_shape(mp_skill_uses)  # FEAT-238
    mp_npc_purposes = getattr(movement, "npc_purposes", None) or []
    _check_npc_purposes(mp_npc_purposes, mp_gates)  # FEAT-246
    # FEAT-249 stage 3: «Вскрыть письмо» (checked before anything is spent)
    mp_letter_quest_id = await quest_letters.check_sealed(
        session, movement.character_id, getattr(movement, "open_letter_quest_id", None))
    # FEAT-257: a decision needs the character next to the NPC already — it cannot be posted with a move (409)
    mp_decided_quest_id = await _check_quest_choice(
        session, movement.character_id, destination_location_id, mp_choice, mp_gates)
    mp_hand_over_rows = await _check_hand_overs(  # FEAT-259
        session, movement.character_id, destination_location_id,
        getattr(movement, "deliver_progress_ids", None), mp_gates, mp_decided_quest_id)
    _validate_intent_post(plain_char_count, mp_gates, _quest_min_chars(mp_quests), len(mp_skill_uses),
                          mp_quests, letter_open=mp_letter_quest_id is not None, choice=mp_choice is not None)
    # FEAT-211 3.12: a caravan target must stand in the destination location.
    await crud.validate_caravan_targets(session, mp_gates, destination_location_id)
    # FEAT-237 3.3.1: player / NPC interaction targets must stand in the destination location.
    await crud.validate_character_gate_targets(
        session, mp_gates, destination_location_id, movement.character_id)
    # FEAT-238: skills — targets must stand in the DESTINATION; cast right before the post insert.
    mp_skill_plan = await post_skills.plan_skill_uses(
        session, movement.character_id, destination_location_id, mp_skill_uses)
    # FEAT-257: the conversations this post counts — as the quests stand before it
    mp_talks = await _talks_for_post(session, movement.character_id, destination_location_id, mp_gates)
    mp_came_for = await _chips_for_post(session, mp_quests, mp_gates)
    if mp_choice is not None:
        await session.commit()  # FEAT-257: a fresh snapshot for the hook, before the counter lock (see /posts/)
    await post_skills.execute_plan(session, mp_skill_plan)

    # 5. Создаём пост для новой локации (destination_location_id)
    payload = {
        "character_id": movement.character_id,
        "location_id": destination_location_id,
        "content": movement.content,
        "post_type": "gated" if mp_gates else "regular",
    }
    post_in = schemas.PostCreate(**payload)
    mp_choice_applier = quest_choices.choice_applier(movement.character_id, mp_choice)
    new_post = await _create_written_post(session, post_in, mp_skill_plan, quest_choices.compose_hooks(
        quest_letters.opener(movement.character_id, mp_letter_quest_id), mp_choice_applier))

    # 5.1. Пост отправлен — живой черновик локации уходит в архив «дописанным»
    # (FEAT-156). `create_post` уже закоммитил строку, поэтому бухгалтерия
    # черновиков не имеет права уронить уже принятый базой пост: тот же
    # защитный паттерн, что и у `create_action_gates` ниже.
    try:
        await crud.archive_draft_on_post(
            session, movement.character_id, destination_location_id, movement.content,
        )
    except Exception as e:
        logger.warning(f"archive_draft_on_post failed for post: {type(e).__name__}")
        await _recover_session(session, new_post)

    # Grant the action gates this intent post unlocks (FEAT-145).
    if mp_gates:
        try:
            # FEAT-246: the purposes go into the same commit as the gates
            crud.add_post_npc_purposes(session, new_post.id, movement.character_id, mp_npc_purposes)
            await crud.create_action_gates(
                session, movement.character_id, destination_location_id,
                new_post.id, mp_gates,
            )
        except Exception as e:
            logger.warning(f"create_action_gates failed for post: {type(e).__name__}")
            await _recover_session(session, new_post)
    # FEAT-237: record the claimed objectives (a failure keeps the post, but those objectives get no event)
    new_post_id = new_post.id
    mp_quests_recorded = await crud.record_post_quest_objectives(
        session, new_post_id, movement.character_id, mp_quests, post_obj=new_post)

    # 6. Обновляем текущую локацию персонажа через Character‑service
    # FEAT-162 §3.4: internal-эндпоинт, требует X-Internal-Token.
    # FEAT-198: a post in the jail is not a move — character-service would refuse it (409, jailed),
    # so update_location is skipped; otherwise a guard encounter may come back with the move.
    # FEAT-202: a prison move is a real move — update_location is called (it re-checks the subtree).
    # FEAT-257: the same for any post written where the character already stands — nothing would change there, and
    # a failed call must not turn a saved post (and its decision) into an error.
    in_place = current_location is not None and int(current_location) == destination_location_id
    law_arrival = NO_LAW_ARRIVAL
    if post_outcome != POST_IN_PLACE and not in_place:
        law_arrival = await _update_character_location(
            movement.character_id, destination_location_id, "move",
        )

    # 6.5. Устанавливаем кулдаун перемещения (energy_cost минут)
    if movement_cost > 0:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{movement.character_id}/set_travel_cooldown",
                json={"minutes": movement_cost},
                headers=_internal_token_headers(),
            )

    # 7. Списываем выносливость (вызываем эндпоинт consume_stamina в Attributes‑service)
    if not in_place:  # FEAT-257: a post without a move costs nothing
        async with httpx.AsyncClient(timeout=5.0) as client:
            consume_url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/{movement.character_id}/consume_stamina"
            consume_resp = await client.post(
                consume_url,
                json={"amount": movement_cost},
                headers=_internal_token_headers(),
            )
            if consume_resp.status_code != 200:
                raise HTTPException(status_code=500, detail="Не удалось списать выносливость за переход")
    # FEAT-257: the conversations of this post, then what its decision brings
    mp_talked = await _count_talks(movement.character_id, destination_location_id, mp_talks)
    # FEAT-259: after the move and its price — a failed one has taken nothing from the bag
    mp_handed, mp_hand_over_fields = await _settle_hand_overs(
        session, movement.character_id, mp_hand_over_rows, new_post)
    mp_choice_fields = {**mp_hand_over_fields, **await _talk_fields(session, mp_talked, new_post), **await _settle_quest_choice(
        session, mp_choice_applier, movement.character_id, new_post)}

    # 7.5. Fire-and-forget: track location visit for battle pass
    if settings.BATTLEPASS_SERVICE_URL:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"{settings.BATTLEPASS_SERVICE_URL}/battle-pass/internal/track-event",
                    json={
                        "user_id": current_user.id,
                        "event_type": "location_visit",
                        "character_id": movement.character_id,
                        "metadata": {"location_id": destination_location_id}
                    },
                    headers=_internal_token_headers(),
                )
        except Exception:
            pass  # fire-and-forget, must not block movement

    # 7.6. Fire-and-forget: a pre-battle party is location-bound, so leaving the
    # location leaves the party (the leader leaving disbands it).
    if actually_moving:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"{settings.BATTLE_SERVICE_URL}/battles/internal/party/leave-on-move",
                    params={"character_id": movement.character_id},
                    headers=_internal_token_headers(),
                )
        except Exception:
            pass  # fire-and-forget, must not block movement

    # 8. Уведомляем пользователей, добавивших локацию в избранное
    dest_result = await session.execute(
        select(models.Location).where(models.Location.id == destination_location_id)
    )
    dest_loc = dest_result.scalars().first()
    location_name = dest_loc.name if dest_loc else f"локация #{destination_location_id}"
    if dest_loc:
        try:
            fav_user_ids = await crud.get_favorite_user_ids(session, destination_location_id)
        except Exception as e:  # the post is saved: a lost notification must not fail the request
            logger.warning(f"favourites of location {destination_location_id} not read: {type(e).__name__}")
            await _recover_session(session, new_post)
            fav_user_ids = []
        author_user_id = current_user.id
        for uid in fav_user_ids:
            if uid != author_user_id:
                msg = f"Новый пост на локации «{location_name}»"
                background_tasks.add_task(publish_notification_sync, uid, msg)

    # 9. Calculate XP and schedule background award + log
    char_count, xp = crud.calculate_post_xp(movement.content)
    background_tasks.add_task(
        crud.award_post_xp_and_log,
        movement.character_id,
        new_post.id,
        destination_location_id,
        location_name,
        char_count,
        xp,
    )

    # Fire-and-forget: trigger mob spawn check at destination location
    background_tasks.add_task(
        _try_spawn_mob, destination_location_id, movement.character_id
    )

    # Cumulative stats: track transitions only — moving is NOT a written post (FEAT-143)
    move_increments = {}
    move_set_max = {}
    if current_location is not None and int(current_location) != destination_location_id:
        move_increments["total_transitions"] = 1
        # Leaving a location expires the character's open action gates there (FEAT-145).
        try:
            await crud.expire_action_gates(session, movement.character_id, int(current_location))
        except Exception as e:
            logger.warning(f"expire_action_gates failed for {movement.character_id}: {e}")
        # ...and with them any gate request still awaiting moderation there
        # (FEAT-159, section 3.8): leaving the location is what kills gates,
        # so a pending request must not survive as a way to resurrect one.
        try:
            await crud.expire_gate_requests(session, movement.character_id, int(current_location))
        except Exception as e:
            logger.warning(f"expire_gate_requests failed for {movement.character_id}: {e}")
        # Count unique locations visited (by posts) and use set_max
        unique_count = await _count_unique_locations(session, movement.character_id)
        if unique_count > 0:
            move_set_max["locations_visited"] = unique_count
    background_tasks.add_task(
        _track_cumulative_stats, movement.character_id, move_increments,
        move_set_max if move_set_max else None,
    )

    # Quest auto-progress: only the objectives selected as chips (FEAT-237). FEAT-218 R10: `visit_location` is no longer
    # emitted here — character-service reports every location change once, after its commit.
    # Post-related quest progress
    plain_text = crud.strip_html_tags(movement.content)
    move_char_count = len(plain_text)
    # FEAT-219: one in-process batch; FEAT-237: only the quest chips selected in the post (rp_post + counters)
    background_tasks.add_task(
        _emit_quest_events, movement.character_id,
        _post_quest_events(destination_location_id, move_char_count, mp_gates, new_post_id,
                           _recorded_quests(mp_quests, mp_quests_recorded),
                           post_skills.SKILL_GATE_SYMBOL_COST * len(mp_skill_uses)),
    )

    # FEAT-246: the AI-reply task — last
    _schedule_npc_ai(background_tasks, post_id=new_post_id, character_id=movement.character_id,
                     user_id=current_user.id, location_id=destination_location_id, gate_list=mp_gates,
                     npc_purposes=mp_npc_purposes, authorization=authorization, quest_choice=mp_choice,
                     talked=mp_talked, handed=mp_handed,
                     came_for=[c for c in mp_came_for if c.objective_id in (mp_quests_recorded or [])])

    # FEAT-249 source 1: the location page writes every post through this route — same inline, capped hook
    await _record_seen_lead(movement.character_id, destination_location_id)

    return _with_fields(_with_npc_purposes(await _with_letter_marks(session, _with_skill_marks(
        _with_quest_marks(_post_response(new_post, law_arrival), mp_quests, mp_quests_recorded), mp_skill_plan),
        mp_letter_quest_id), mp_npc_purposes), mp_choice_fields)


@router.post("/{destination_location_id}/quick_move", response_model=schemas.QuickMoveResponse)
async def quick_move(
        destination_location_id: int,
        body: schemas.QuickMoveRequest,
        background_tasks: BackgroundTasks,
        session: AsyncSession = Depends(get_db),
        current_user=Depends(get_current_user_via_http),
):
    """
    Быстрое перемещение в соседнюю локацию без написания поста.
    Стоимость — 2× обычной стоимости перехода.
    FEAT-250: пост о прибытии больше не создаётся — уход и приход попадают в ленту перемещений
    (character-service сообщает о переходе после коммита), там же уходит уведомление избранного.
    """
    # 0. Проверяем владение персонажем и отсутствие боя
    await verify_character_ownership(session, body.character_id, current_user.id)
    # FEAT-202: a country prisoner may quick-move inside the prison district subtree.
    await check_not_locked_for_move(session, body.character_id, destination_location_id)
    await check_not_in_battle(session, body.character_id, "Вы не можете покинуть локацию во время боя")
    await check_not_gathering(session, body.character_id, "Вы не можете покинуть локацию во время добычи")

    # 1. Получаем профиль персонажа (текущая локация + имя)
    async with httpx.AsyncClient(timeout=5.0) as client:
        profile_resp = await _get_character_profile(client, body.character_id)
        if profile_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Профиль персонажа не найден")
        profile_data = profile_resp.json()
    current_location = profile_data.get("current_location_id")

    # 1.5. Проверяем кулдаун перемещения
    travel_cooldown_until = profile_data.get("travel_cooldown_until")
    if travel_cooldown_until:
        cooldown_dt = datetime.fromisoformat(
            travel_cooldown_until.replace("Z", "+00:00")
        )
        now = datetime.now(timezone.utc)
        # Ensure both datetimes are comparable (both aware or both naive)
        if cooldown_dt.tzinfo is None:
            cooldown_dt = cooldown_dt.replace(tzinfo=timezone.utc)
        if cooldown_dt > now:
            remaining = int((cooldown_dt - now).total_seconds())
            minutes = remaining // 60
            seconds = remaining % 60
            raise HTTPException(
                status_code=400,
                detail=f"Перемещение будет доступно через {minutes} мин {seconds} сек",
            )

    # 2. Нельзя быстро перемещаться в ту же локацию
    if current_location is not None and int(current_location) == destination_location_id:
        raise HTTPException(
            status_code=400,
            detail="Вы уже находитесь в этой локации",
        )

    # 2.1. Проверяем, разрешено ли быстрое перемещение в целевую локацию
    dest_loc_result = await session.execute(
        select(models.Location).where(models.Location.id == destination_location_id)
    )
    dest_location = dest_loc_result.scalars().first()
    if not dest_location:
        raise HTTPException(status_code=404, detail="Локация не найдена")
    if dest_location.no_quick_move:
        raise HTTPException(
            status_code=400,
            detail="Быстрое перемещение в эту локацию запрещено",
        )
    # FEAT-213 (G2): nobody may stand in a sea zone.
    if getattr(dest_location, 'is_sea_zone', False) is True:
        raise HTTPException(status_code=400, detail=sea_read.MSG_OPEN_SEA)

    # 3. Проверяем соседство и получаем стоимость перехода
    if current_location is None:
        # Персонаж ещё нигде не стоял — разрешаем, стоимость 0
        base_energy_cost = 0
        movement_cost = 0
    else:
        q = await session.execute(
            select(models.LocationNeighbor).where(
                models.LocationNeighbor.location_id == current_location,
                models.LocationNeighbor.neighbor_id == destination_location_id,
            )
        )
        neighbor = q.scalars().first()
        if not neighbor:
            # FEAT-213 §3.6: on board / ashore only by a post; a deck at sea has no way out.
            sea_passage = await sea_read.passage(
                session, body.character_id, int(current_location), destination_location_id)
            if sea_passage is not None:
                if sea_passage.kind is None:
                    raise HTTPException(status_code=sea_passage.status_code, detail=sea_passage.refusal)
                raise HTTPException(status_code=400, detail=sea_read.MSG_POST_ONLY)
            raise HTTPException(
                status_code=400,
                detail="Целевая локация не является соседней",
            )
        base_energy_cost = neighbor.energy_cost
        movement_cost = base_energy_cost * 2  # двойная стоимость

    # FEAT-207: closed faction territory — refused before the move (character-service re-checks)
    if current_location is None or int(current_location) != destination_location_id:
        faction_refusal = await faction_read.location_access(session, body.character_id, destination_location_id)
        if faction_refusal:
            raise HTTPException(status_code=403, detail=faction_refusal)

    # 4. Проверяем выносливость
    async with httpx.AsyncClient(timeout=5.0) as client:
        # FEAT-171 A1i: чтение атрибутов уходит во внутренний двойник.
        attr_url = (
            f"{settings.ATTRIBUTES_SERVICE_URL}"
            f"/attributes/internal/{body.character_id}"
        )
        attr_resp = await client.get(attr_url, headers=_internal_token_headers())
        if attr_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")
        attr_data = attr_resp.json()
        current_stamina = attr_data.get("current_stamina", 0)
        if current_stamina < movement_cost:
            raise HTTPException(status_code=400, detail="Недостаточно выносливости для быстрого перемещения")

    # 5. FEAT-250: no auto post any more — the move goes to the movement feed (character-service hook).

    # 6. Обновляем текущую локацию персонажа
    # FEAT-162 §3.4: internal-эндпоинт, требует X-Internal-Token.
    # FEAT-198: 409 (jailed / stopped by the guards) is passed through; a guard encounter may come back.
    law_arrival = await _update_character_location(
        body.character_id, destination_location_id, "quick_move",
    )

    # 6.1. Fire-and-forget: a pre-battle party is location-bound, so quick-moving
    # away leaves the party (the leader leaving disbands it).
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{settings.BATTLE_SERVICE_URL}/battles/internal/party/leave-on-move",
                params={"character_id": body.character_id},
                headers=_internal_token_headers(),
            )
    except Exception:
        pass  # fire-and-forget, must not block movement

    # 6.5. Устанавливаем кулдаун перемещения (base energy_cost, NOT doubled)
    if base_energy_cost > 0:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{body.character_id}/set_travel_cooldown",
                json={"minutes": base_energy_cost},
                headers=_internal_token_headers(),
            )

    # 7. Списываем удвоенную выносливость
    async with httpx.AsyncClient(timeout=5.0) as client:
        consume_url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/{body.character_id}/consume_stamina"
        consume_resp = await client.post(
            consume_url,
            json={"amount": movement_cost},
            headers=_internal_token_headers(),
        )
        if consume_resp.status_code != 200:
            raise HTTPException(status_code=500, detail="Не удалось списать выносливость")

    # 7.5. Fire-and-forget: battle pass tracking
    if settings.BATTLEPASS_SERVICE_URL:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"{settings.BATTLEPASS_SERVICE_URL}/battle-pass/internal/track-event",
                    json={
                        "user_id": current_user.id,
                        "event_type": "location_visit",
                        "character_id": body.character_id,
                        "metadata": {"location_id": destination_location_id},
                    },
                    headers=_internal_token_headers(),
                )
        except Exception:
            pass

    # 8. FEAT-250: the favourites «прибыл» notice is sent by the movement batch (movement_notify), not here.

    # 9. Fire-and-forget: mob spawn check
    background_tasks.add_task(
        _try_spawn_mob, destination_location_id, body.character_id
    )

    # Cumulative stats: track transitions only — moving is NOT a written post (FEAT-143)
    move_increments = {}
    move_set_max = {}
    if current_location is not None and int(current_location) != destination_location_id:
        move_increments["total_transitions"] = 1
        # Leaving a location expires the character's open action gates there (FEAT-145).
        try:
            await crud.expire_action_gates(session, body.character_id, int(current_location))
        except Exception as e:
            logger.warning(f"expire_action_gates failed for {body.character_id}: {e}")
        # ...and with them any gate request still awaiting moderation there
        # (FEAT-159, section 3.8): leaving the location is what kills gates,
        # so a pending request must not survive as a way to resurrect one.
        try:
            await crud.expire_gate_requests(session, body.character_id, int(current_location))
        except Exception as e:
            logger.warning(f"expire_gate_requests failed for {body.character_id}: {e}")
        unique_count = await _count_unique_locations(session, body.character_id)
        if unique_count > 0:
            move_set_max["locations_visited"] = unique_count
    background_tasks.add_task(
        _track_cumulative_stats, body.character_id, move_increments,
        move_set_max if move_set_max else None,
    )

    # 11. Quest auto-progress: FEAT-218 R10 — `visit_location` comes from character-service's
    # location-change hook (one event per real arrival), not from here (NOT write_posts either).

    return {
        "detail": "Перемещение выполнено",
        "character_id": body.character_id,
        "location_id": destination_location_id,
        "law_encounter": law_arrival.encounter,
        "law_slipped": True if law_arrival.slipped else None,
    }


@router.post("/posts/as-npc", response_model=schemas.PostResponse)
async def create_post_as_npc(
        body: schemas.NpcPostCreate,
        session: AsyncSession = Depends(get_db),
        admin_user=Depends(get_admin_user),
        token: str = Depends(OAUTH2_SCHEME),
):
    """
    Admin-only: создать пост от имени NPC на указанной локации.
    Не требует проверки перемещения/выносливости.
    """
    # 1. Проверяем, что NPC существует через character-service
    async with httpx.AsyncClient(timeout=5.0) as client:
        npc_url = f"{settings.CHARACTER_SERVICE_URL}/characters/admin/npcs/{body.npc_id}"
        resp = await client.get(npc_url, headers={"Authorization": f"Bearer {token}"})
        if resp.status_code != 200:
            raise HTTPException(status_code=404, detail="NPC не найден")

    # 2. Проверяем, что локация существует
    loc_result = await session.execute(
        select(models.Location).where(models.Location.id == body.location_id)
    )
    if not loc_result.scalars().first():
        raise HTTPException(status_code=404, detail="Локация не найдена")

    # 3. Создаём пост от имени NPC
    post_in = schemas.PostCreate(
        character_id=body.npc_id,
        location_id=body.location_id,
        content=body.content,
    )
    new_post = await crud.create_post(session, post_in)
    return new_post


# --------------------------------------------------------------------
# AREA
# --------------------------------------------------------------------
@router.get("/areas/list", response_model=List[schemas.AreaRead])
async def get_areas_list_route(session: AsyncSession = Depends(get_db)):
    """Returns all areas sorted by sort_order."""
    return await crud.get_areas_list(session)


@router.get("/areas/{area_id}/details")
async def get_area_details_route(area_id: int, session: AsyncSession = Depends(get_db)):
    """Returns area details with its countries."""
    data = await crud.get_area_details(session, area_id)
    if not data:
        raise HTTPException(status_code=404, detail="Area not found")
    return data


@router.post("/areas/create", response_model=schemas.AreaRead)
async def create_area_route(
    body: schemas.AreaCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:create")),
):
    return await crud.create_area(session, body)


@router.put("/areas/{area_id}/update", response_model=schemas.AreaRead)
async def update_area_route(
    area_id: int,
    body: schemas.AreaUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    return await crud.update_area(session, area_id, body)


@router.delete("/areas/{area_id}/delete", response_model=dict)
async def delete_area_route(
    area_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:delete")),
):
    try:
        await crud.delete_area(session, area_id)
        return {"status": "success", "message": f"Area {area_id} has been deleted."}
    except HTTPException as e:
        raise e
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# --------------------------------------------------------------------
# CLICKABLE ZONES
# --------------------------------------------------------------------
@router.get("/clickable-zones/{parent_type}/{parent_id}", response_model=List[schemas.ClickableZoneRead])
async def get_clickable_zones_route(
    parent_type: str,
    parent_id: int,
    session: AsyncSession = Depends(get_db),
):
    """Returns all clickable zones for a given parent (area or country)."""
    if parent_type not in ("area", "country"):
        raise HTTPException(status_code=400, detail="parent_type must be 'area' or 'country'")
    zones = await crud.get_clickable_zones_by_parent(session, parent_type, parent_id)
    levels = await crud.level_ranges_for_targets(session, {(z.target_type, z.target_id) for z in zones})
    for zone in zones:
        # Not a column: read by ClickableZoneRead for the map card
        zone.target_level = levels.get((zone.target_type, zone.target_id))
    return zones


@router.get("/recommended-level/{target_type}/{target_id}", response_model=schemas.RecommendedLevelInfo)
async def get_recommended_level_route(
    target_type: str,
    target_id: int,
    session: AsyncSession = Depends(get_db),
):
    """Computed and manual recommended level range of a country or region (admin forms)."""
    model = {"country": models.Country, "region": models.Region}.get(target_type)
    if model is None:
        raise HTTPException(status_code=400, detail="target_type должен быть 'country' или 'region'")
    manual = await crud.manual_level_ranges(session, target_type, [target_id])
    if target_id not in manual:
        raise HTTPException(status_code=404, detail="Не найдено")
    auto_min, auto_max = (await crud.auto_level_ranges(session, target_type, [target_id])).get(target_id, (None, None))
    manual_min, manual_max = manual[target_id]
    return {"auto_min": auto_min, "auto_max": auto_max, "manual_min": manual_min, "manual_max": manual_max}


@router.post("/clickable-zones/create", response_model=schemas.ClickableZoneRead)
async def create_clickable_zone_route(
    body: schemas.ClickableZoneCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:create")),
):
    return await crud.create_clickable_zone(session, body)


@router.put("/clickable-zones/{zone_id}/update", response_model=schemas.ClickableZoneRead)
async def update_clickable_zone_route(
    zone_id: int,
    body: schemas.ClickableZoneUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    return await crud.update_clickable_zone(session, zone_id, body)


@router.delete("/clickable-zones/{zone_id}/delete", response_model=dict)
async def delete_clickable_zone_route(
    zone_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:delete")),
):
    try:
        await crud.delete_clickable_zone(session, zone_id)
        return {"status": "success", "message": f"ClickableZone {zone_id} has been deleted."}
    except HTTPException as e:
        raise e
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))


# --------------------------------------------------------------------
# HIERARCHY TREE
# --------------------------------------------------------------------
@router.get("/hierarchy/tree", response_model=List[schemas.HierarchyNode])
async def get_hierarchy_tree_route(session: AsyncSession = Depends(get_db)):
    """Returns the full hierarchy tree for navigation."""
    return await crud.get_hierarchy_tree(session)


# --------------------------------------------------------------------
# WORLD GRAPH (standalone map screen at /map)
# --------------------------------------------------------------------
@router.get("/map/graph")
async def get_world_graph_route(
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_strict_admin_user),
):
    """
    Returns every visible location plus the neighbor graph between them.

    Admin-only: this payload exposes the whole world structure at once, so
    gating the /map route on the client is not enough — the data itself must be
    protected. Hidden countries are filtered out in crud.get_world_graph anyway.
    """
    return await crud.get_world_graph(session)


# --------------------------------------------------------------------
# RULES
# --------------------------------------------------------------------
rules_router = APIRouter(prefix="/rules")


@rules_router.get("/list", response_model=List[schemas.GameRuleRead])
async def get_rules_list(
    section: Optional[schemas.RuleSection] = None,
    session: AsyncSession = Depends(get_db),
):
    """Возвращает правила игры (публичный).

    Без `section` — все правила в прежнем порядке (обратная совместимость).
    """
    return await crud.get_all_rules(session, section)


@rules_router.get("/search", response_model=List[schemas.RuleSearchItem])
async def search_rules_route(
    q: str = Query(..., min_length=SEARCH_QUERY_MIN, max_length=SEARCH_QUERY_MAX),
    session: AsyncSession = Depends(get_db),
):
    """Public header search by guide article title (id, title, section only — no content)."""
    return await crud.search_rules(session, _search_query(q))


@rules_router.get("/{rule_id}", response_model=schemas.GameRuleRead)
async def get_rule(rule_id: int, session: AsyncSession = Depends(get_db)):
    """Возвращает правило по ID (публичный)."""
    rule = await crud.get_rule_by_id(session, rule_id)
    if not rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")
    return rule


@rules_router.post("/create", response_model=schemas.GameRuleRead)
async def create_rule(
    body: schemas.GameRuleCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("rules:create")),
):
    """Создаёт новое правило (только админ)."""
    return await crud.create_rule(session, body)


@rules_router.put("/reorder")
async def reorder_rules(
    body: schemas.GameRuleReorder,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("rules:update")),
):
    """Массовое обновление sort_order (только админ)."""
    await crud.reorder_rules(session, body.order)
    return {"status": "success"}


@rules_router.put("/{rule_id}/update", response_model=schemas.GameRuleRead)
async def update_rule(
    rule_id: int,
    body: schemas.GameRuleUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("rules:update")),
):
    """Обновляет правило (только админ, partial update)."""
    return await crud.update_rule(session, rule_id, body)


@rules_router.delete("/{rule_id}/delete")
async def delete_rule(
    rule_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("rules:delete")),
):
    """Удаляет правило (только админ)."""
    await crud.delete_rule(session, rule_id)
    return {"status": "success", "message": f"Rule {rule_id} has been deleted."}


# --------------------------------------------------------------------
# GAME TIME
# --------------------------------------------------------------------
from datetime import datetime


@router.get("/game-time", response_model=schemas.GameTimePublicResponse)
async def get_game_time_public(session: AsyncSession = Depends(get_db)):
    """Публичный эндпоинт: возвращает epoch + offset_days + server_time для расчёта на фронтенде."""
    config = await crud.get_game_time_config(session)
    now = datetime.utcnow()
    if config:
        epoch, offset_days = config.epoch, config.offset_days
    else:
        # Fallback to defaults if no row exists
        epoch, offset_days = datetime(2026, 3, 19, 0, 0, 0), 0
    return {
        "epoch": epoch,
        "offset_days": offset_days,
        "server_time": now,
        "computed": crud.compute_game_time(epoch, offset_days, now),
    }


@router.get("/game-time/admin", response_model=schemas.GameTimeAdminResponse)
async def get_game_time_admin(
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gametime:read")),
):
    """Админский эндпоинт: возвращает полную конфигурацию + вычисленное игровое время."""
    config = await crud.get_game_time_config(session)
    if not config:
        raise HTTPException(status_code=404, detail="Конфигурация игрового времени не найдена")
    now = datetime.utcnow()
    computed = crud.compute_game_time(config.epoch, config.offset_days, now)
    return {
        "id": config.id,
        "epoch": config.epoch,
        "offset_days": config.offset_days,
        "updated_at": config.updated_at,
        "computed": computed,
        "server_time": now,
    }


@router.put("/game-time/admin", response_model=schemas.GameTimeAdminResponse)
async def update_game_time_admin(
    body: schemas.GameTimeAdminUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gametime:update")),
):
    """
    Обновляет конфигурацию игрового времени.
    Два режима:
      - Direct: задать epoch и/или offset_days напрямую.
      - Set-date: задать target_year/target_segment/target_week — бэкенд вычислит offset_days.
    """
    now = datetime.utcnow()

    # Determine if set-date mode is used
    if body.target_year is not None:
        # Validate target_year
        if body.target_year < 1:
            raise HTTPException(status_code=400, detail="Год должен быть >= 1")

        # Validate target_segment
        if body.target_segment and body.target_segment not in crud.VALID_SEGMENT_NAMES:
            raise HTTPException(
                status_code=400,
                detail=f"Недопустимое имя сегмента: {body.target_segment}. "
                       f"Допустимые: {', '.join(crud.VALID_SEGMENT_NAMES)}",
            )

        target_segment = body.target_segment or "spring"

        # Find segment info
        segment_info = None
        for s in crud.YEAR_SEGMENTS:
            if s["name"] == target_segment:
                segment_info = s
                break

        # Validate week for seasons
        if segment_info and segment_info["type"] == "season":
            target_week = body.target_week or 1
            if target_week < 1 or target_week > 13:
                raise HTTPException(
                    status_code=400,
                    detail="Неделя должна быть от 1 до 13 для сезонов",
                )
        else:
            target_week = None

        # Compute target_day_in_year
        cumulative = 0
        for segment in crud.YEAR_SEGMENTS:
            if segment["name"] == target_segment:
                if segment["type"] == "season" and target_week:
                    target_day_in_year = cumulative + (target_week - 1) * crud.DAYS_PER_WEEK
                else:
                    target_day_in_year = cumulative
                break
            cumulative += segment["real_days"]

        target_total_days = (body.target_year - 1) * crud.DAYS_PER_YEAR + target_day_in_year

        # Determine the epoch to use
        epoch_to_use = body.epoch
        if epoch_to_use is None:
            config = await crud.get_game_time_config(session)
            epoch_to_use = config.epoch if config else datetime(2026, 3, 19, 0, 0, 0)

        import math
        elapsed_without_offset = math.floor((now - epoch_to_use).total_seconds() / 86400)
        computed_offset = target_total_days - elapsed_without_offset

        update_data = {"offset_days": computed_offset}
        if body.epoch is not None:
            update_data["epoch"] = body.epoch
    else:
        # Direct mode
        update_data = {}
        if body.epoch is not None:
            update_data["epoch"] = body.epoch
        if body.offset_days is not None:
            update_data["offset_days"] = body.offset_days

    config = await crud.update_game_time_config(session, update_data)
    now = datetime.utcnow()
    computed = crud.compute_game_time(config.epoch, config.offset_days, now)
    return {
        "id": config.id,
        "epoch": config.epoch,
        "offset_days": config.offset_days,
        "updated_at": config.updated_at,
        "computed": computed,
        "server_time": now,
    }


# --------------------------------------------------------------------
# LOOT — Drop & Pickup
# --------------------------------------------------------------------
@router.post("/{location_id}/loot/drop", response_model=schemas.LocationLootItem)
async def drop_loot(
    location_id: int,
    body: schemas.LocationLootDrop,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Выбросить предмет из инвентаря персонажа на землю в указанной локации.
    """
    # 1. Проверяем принадлежность персонажа
    await verify_character_ownership(session, body.character_id, current_user.id)
    await check_not_activity_locked(session, body.character_id)

    # 2. Проверяем, что персонаж находится в данной локации
    async with httpx.AsyncClient(timeout=5.0) as client:
        profile_resp = await _get_character_profile(client, body.character_id)
        if profile_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Профиль персонажа не найден")
        profile_data = profile_resp.json()

    current_location = profile_data.get("current_location_id")
    if current_location is None or int(current_location) != location_id:
        raise HTTPException(status_code=400, detail="Персонаж не находится в этой локации")

    # 3. Удаляем предмет из инвентаря через inventory-service
    auth_header = request.headers.get("authorization", "")
    async with httpx.AsyncClient(timeout=5.0) as client:
        remove_url = (
            f"{settings.INVENTORY_SERVICE_URL}/inventory/{body.character_id}"
            f"/items/{body.item_id}?quantity={body.quantity}"
            "&identified_only=true"  # FEAT-272: unidentified gear stays in the bag
        )
        remove_resp = await client.delete(
            remove_url,
            headers={"Authorization": auth_header},
        )
        if remove_resp.status_code != 200:
            detail = "Не удалось удалить предмет из инвентаря"
            try:
                detail = remove_resp.json().get("detail", detail)
            except Exception:
                pass
            raise HTTPException(status_code=remove_resp.status_code, detail=detail)

    # 4. Создаём запись лута в локации
    loot = await crud.create_location_loot(
        session, location_id, body.item_id, body.quantity, body.character_id
    )

    # 5. Получаем данные предмета для ответа
    loot_list = await crud.get_location_loot(session, location_id)
    for item in loot_list:
        if item["id"] == loot.id:
            return item

    # Fallback — вернуть без обогащения
    return {
        "id": loot.id,
        "location_id": loot.location_id,
        "item_id": loot.item_id,
        "quantity": loot.quantity,
        "dropped_by_character_id": loot.dropped_by_character_id,
        "dropped_at": loot.dropped_at,
    }


@router.post("/{location_id}/loot/{loot_id}/pickup", response_model=schemas.LocationLootItem)
async def pickup_loot(
    location_id: int,
    loot_id: int,
    body: schemas.LocationLootPickup,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Подобрать лут из локации и добавить в инвентарь персонажа.
    """
    # 1. Проверяем принадлежность персонажа
    await verify_character_ownership(session, body.character_id, current_user.id)
    await check_not_activity_locked(session, body.character_id)

    # 2. Проверяем, что персонаж находится в данной локации
    async with httpx.AsyncClient(timeout=5.0) as client:
        profile_resp = await _get_character_profile(client, body.character_id)
        if profile_resp.status_code != 200:
            raise HTTPException(status_code=404, detail="Профиль персонажа не найден")
        profile_data = profile_resp.json()

    current_location = profile_data.get("current_location_id")
    if current_location is None or int(current_location) != location_id:
        raise HTTPException(status_code=400, detail="Персонаж не находится в этой локации")

    # FEAT-239: another character of the dropper's account cannot pick the item up
    # (the dropper itself may; mob/NPC drops have no dropper). Checked before the row is taken.
    dropper = (await session.execute(
        select(models.LocationLoot.dropped_by_character_id).where(models.LocationLoot.id == loot_id)
    )).scalar()
    if dropper is not None and await account_links.characters_share_account(
            session, int(dropper), int(body.character_id)):
        raise HTTPException(status_code=403, detail=account_links.LOOT_PICKUP_MESSAGE)

    # 3. Забираем лут (SELECT FOR UPDATE + delete)
    loot_data = await crud.pickup_location_loot(session, loot_id)
    if not loot_data:
        raise HTTPException(status_code=404, detail="Лут не найден или уже подобран")

    # Проверяем, что лут принадлежит этой локации
    if loot_data["location_id"] != location_id:
        # Компенсация: вернуть лут обратно
        await crud.create_location_loot(
            session,
            loot_data["location_id"],
            loot_data["item_id"],
            loot_data["quantity"],
            loot_data["dropped_by_character_id"],
        )
        raise HTTPException(status_code=400, detail="Лут не принадлежит этой локации")

    # 4. Добавляем предмет в инвентарь через inventory-service.
    # FEAT-167: internal-only route + internal token (владение лутом уже
    # проверено выше, токен игрока сюда больше не пересылается).
    async with httpx.AsyncClient(timeout=5.0) as client:
        add_url = (
            f"{settings.INVENTORY_SERVICE_URL}"
            f"/inventory/internal/characters/{body.character_id}/items"
        )
        add_resp = await client.post(
            add_url,
            json={"item_id": loot_data["item_id"], "quantity": loot_data["quantity"]},
            headers=_internal_token_headers(),
        )
        if add_resp.status_code != 200:
            # Компенсация: вернуть лут обратно
            logger.error(
                f"Не удалось добавить предмет в инвентарь, возвращаем лут: {add_resp.text}"
            )
            await crud.create_location_loot(
                session,
                loot_data["location_id"],
                loot_data["item_id"],
                loot_data["quantity"],
                loot_data["dropped_by_character_id"],
            )
            raise HTTPException(
                status_code=500,
                detail="Не удалось добавить предмет в инвентарь",
            )

    # 5. Возвращаем данные подобранного лута
    return {
        "id": loot_data["id"],
        "location_id": loot_data["location_id"],
        "item_id": loot_data["item_id"],
        "quantity": loot_data["quantity"],
        "dropped_by_character_id": loot_data["dropped_by_character_id"],
        "dropped_at": loot_data["dropped_at"],
    }


# --------------------------------------------------------------------
# POST MODERATION — Player endpoints
# --------------------------------------------------------------------
@router.post("/posts/{post_id}/request-deletion", response_model=schemas.PostDeletionRequestRead)
async def request_post_deletion(
    post_id: int,
    body: schemas.PostDeletionRequestCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Игрок запрашивает удаление своего поста. Запрос отправляется модераторам."""
    req = await crud.create_deletion_request(session, post_id, current_user.id, body.reason)
    return {
        "id": req.id,
        "post_id": req.post_id,
        "user_id": req.user_id,
        "reason": req.reason,
        "status": req.status,
        "created_at": req.created_at,
        "reviewed_at": req.reviewed_at,
    }


@router.post("/posts/{post_id}/report", response_model=schemas.PostReportRead)
async def report_post(
    post_id: int,
    body: schemas.PostReportCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Игрок отправляет жалобу на пост. Одна жалоба от одного игрока на один пост."""
    report = await crud.create_report(session, post_id, current_user.id, body.reason)
    return {
        "id": report.id,
        "post_id": report.post_id,
        "user_id": report.user_id,
        "reason": report.reason,
        "status": report.status,
        "created_at": report.created_at,
        "reviewed_at": report.reviewed_at,
    }


# --------------------------------------------------------------------
# POST MODERATION — Admin endpoints
# --------------------------------------------------------------------
@router.get("/admin/moderation/count", response_model=schemas.PostModerationCount)
async def get_moderation_count(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:read")),
):
    """FEAT-232: сколько всего ждёт модерации (удаления, жалобы, намерения) — счётчик плитки админки."""
    return await crud.count_pending_moderation(session)


@router.get("/admin/moderation/deletion-requests", response_model=List[schemas.PostDeletionRequestRead])
async def get_deletion_requests(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:read")),
):
    """Список всех ожидающих запросов на удаление постов."""
    return await crud.get_pending_deletion_requests(session)


@router.get("/admin/moderation/reports", response_model=List[schemas.PostReportRead])
async def get_reports(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:read")),
):
    """Список всех ожидающих жалоб на посты."""
    return await crud.get_pending_reports(session)


@router.put("/admin/moderation/deletion-requests/{request_id}/review", response_model=schemas.PostDeletionRequestRead)
async def review_deletion_request(
    request_id: int,
    body: schemas.PostModerationReview,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:review")),
):
    """Модератор рассматривает запрос на удаление поста (approve/reject)."""
    req = await crud.review_deletion_request(session, request_id, body.action, current_user.id)
    return {
        "id": req.id,
        "post_id": req.post_id,
        "user_id": req.user_id,
        "reason": req.reason,
        "status": req.status,
        "created_at": req.created_at,
        "reviewed_at": req.reviewed_at,
    }


@router.put("/admin/moderation/reports/{report_id}/review", response_model=schemas.PostReportRead)
async def review_report(
    report_id: int,
    body: schemas.PostModerationReview,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:review")),
):
    """Модератор рассматривает жалобу на пост (resolve/dismiss)."""
    report = await crud.review_report(session, report_id, body.action, current_user.id)
    return {
        "id": report.id,
        "post_id": report.post_id,
        "user_id": report.user_id,
        "reason": report.reason,
        "status": report.status,
        "created_at": report.created_at,
        "reviewed_at": report.reviewed_at,
    }


# --------------------------------------------------------------------
# GATE REQUEST MODERATION — Admin endpoints (FEAT-159)
# --------------------------------------------------------------------
@router.get(
    "/admin/moderation/gate-requests",
    response_model=List[schemas.PostGateRequestRead],
)
async def get_gate_requests(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:read")),
):
    """Список заявок на намерения, добавленные при редактировании поста.

    Та же секция модерации и те же разрешения, что у запросов на удаление и
    жалоб (FEAT-158) — новых разрешений не заводим. Каждая заявка приходит с
    `targets_resolved`: имя и состояние каждой цели, чтобы админ мог оценить
    намерение. Это подсказка, а не проверка (FEAT-159, раздел 3.9) — сбой
    резолва не отклоняет заявку и не ломает список.
    """
    return await crud.get_pending_gate_requests(session)


@router.put(
    "/admin/moderation/gate-requests/{request_id}/review",
    response_model=schemas.PostGateRequestRead,
)
async def review_gate_request(
    request_id: int,
    body: schemas.PostModerationReview,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("moderation:review")),
):
    """Модератор рассматривает заявку на намерение (approve/reject).

    При одобрении заявка перепроверяется заново, по порядку: она всё ещё
    `pending` -> пост на месте -> персонаж всё ещё в локации -> общий бюджет
    символов по всем гейтам поста снова сходится. Только после этого гейты
    создаются. Отклонение не оставляет ничего — ни строк в `action_gates`, ни
    частичных прав (правило FEAT-158).
    """
    return await crud.review_gate_request(
        session, request_id, body.action, current_user.id
    )


# --------------------------------------------------------------------
# DIALOGUE TREES (Admin)
# --------------------------------------------------------------------
@router.post("/admin/dialogues", response_model=schemas.DialogueTreeRead)
async def create_dialogue_tree(
    body: schemas.DialogueTreeCreate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Create a dialogue tree with nodes and options (+ FEAT-220 option conditions / branch effects)."""
    tree = await crud.create_dialogue_tree(session, body.dict())
    return await crud.dialogue_tree_view(session, tree)


@router.get("/admin/dialogues", response_model=List[schemas.DialogueTreeListItem])
async def list_dialogue_trees(
    npc_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """List dialogue trees, optionally filtered by NPC id."""
    trees = await crud.list_dialogue_trees(session, npc_id=npc_id)
    return trees


@router.get("/admin/dialogues/{tree_id}", response_model=schemas.DialogueTreeRead)
async def get_dialogue_tree(
    tree_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Get a full dialogue tree with all nodes and options."""
    tree = await crud.get_dialogue_tree(session, tree_id)
    if not tree:
        raise HTTPException(status_code=404, detail="Дерево диалога не найдено")
    return await crud.dialogue_tree_view(session, tree)  # FEAT-220: + warnings


@router.put("/admin/dialogues/{tree_id}", response_model=schemas.DialogueTreeRead)
async def update_dialogue_tree(
    tree_id: int,
    body: schemas.DialogueTreeUpdate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Update a dialogue tree (replace all nodes/options if provided)."""
    data = body.dict(exclude_unset=True)
    if data.get("nodes") is not None:
        data["nodes"] = [node.dict() for node in body.nodes]  # FEAT-220: full option dicts (defaults included)
    tree = await crud.update_dialogue_tree(session, tree_id, data)
    if not tree:
        raise HTTPException(status_code=404, detail="Дерево диалога не найдено")
    return await crud.dialogue_tree_view(session, tree)  # FEAT-220: + warnings


@router.delete("/admin/dialogues/{tree_id}")
async def delete_dialogue_tree(
    tree_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Delete a dialogue tree and all its nodes/options."""
    deleted = await crud.delete_dialogue_tree(session, tree_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Дерево диалога не найдено")
    return {"detail": "Дерево диалога удалено"}


# --------------------------------------------------------------------
# DIALOGUE TREES (Player-facing)
# --------------------------------------------------------------------
@router.get("/npcs/{npc_id}/dialogue", response_model=schemas.DialogueNodeResponse)
async def get_npc_dialogue(
    npc_id: int,
    character_id: int = None,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Get the active dialogue root node for an NPC.

    FEAT-145: when a character_id is supplied, opening the dialogue requires an
    `npc_dialogue` intent post on the NPC's location (checked, not consumed — one
    post lets you talk to NPCs here until you leave).

    FEAT-171 review fix: the gate check answers "has this character posted an
    intent here?", so honouring someone else's `character_id` is a private read
    — owner / admin only. Without `character_id` the dialogue tree itself stays
    public."""
    node_data = await crud.get_active_dialogue_for_npc(session, npc_id)
    if not node_data:
        raise HTTPException(status_code=404, detail="У этого NPC нет активного диалога")

    if character_id is not None:
        await visibility.require_private_access(session, character_id, current_user)
        npc_row = (await session.execute(
            text("SELECT current_location_id FROM characters WHERE id = :id"),
            {"id": npc_id},
        )).fetchone()
        npc_loc = npc_row[0] if npc_row else None
        if npc_loc is not None and not await crud.check_action_gate(
            session, character_id, int(npc_loc), "npc_dialogue", npc_id
        ):
            raise HTTPException(
                status_code=403,
                detail="Нужен пост-намерение «Диалог с НПС» с этим персонажем, чтобы заговорить",
            )
        # FEAT-197 D8: the NPC's reputation tier gate
        await reputation_read.require_npc_tier(session, character_id, npc_id)
        # FEAT-218 R6: opening the dialogue counts for `talk_to` — only the owner's own read (an admin
        # looking at someone's dialogue must not progress their quest), after the gate and tier checks.
        if current_user is not None and await _owns_character(session, character_id, current_user.id):
            # FEAT-221: overdue / doomed quests fail before the talk counts and the options are filtered
            await _refresh_quests(session, character_id)
            # FEAT-257: once per dialogue gate — the post that opened it may have counted already. An NPC without a
            # location has no gate and keeps the plain event.
            if npc_loc is None:
                await _auto_progress_quest(session, character_id, "talk_to", 1, npc_id)
            else:
                await _count_dialogue_talk(session, character_id, npc_id, int(npc_loc))
            # FEAT-220: `talk_to` committed in its own session — end this read snapshot so the deliveries,
            # turn-ins and option conditions below see it (a stage it finished changes the options)
            await session.commit()
            # FEAT-218 R7: items this NPC is waiting for (own character only)
            node_data["deliveries"] = await crud.get_npc_deliveries(session, character_id, npc_id)
            # FEAT-219 §3.2: quests turned in at this NPC (own character only)
            node_data["turn_ins"] = await crud.get_npc_turn_in_offers(session, character_id, npc_id)
            # FEAT-257: «Продолжить разговор о решении» (GET …/dialogue/after-choice)
            decided = await quest_choices.after_choice(session, character_id, npc_id)
            if decided is not None:
                node_data["after_choice"] = {
                    "quest_title": await quest_choices.quest_title(session, decided.quest_id)}
    # FEAT-220 §3.3: options with conditions / a branch — per character (hidden or locked), none without one
    return await crud.filter_dialogue_options(session, node_data, character_id, npc_id)


async def _owns_character(session: AsyncSession, character_id: int, user_id: int) -> bool:
    row = (await session.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"), {"cid": character_id},
    )).first()
    return row is not None and row[0] == user_id


# ------------------------------------------------------------------------------- FEAT-246 B8: AI replies admin

NPC_AI_EXCERPT_MAX = 300
NPC_AI_PAGE_SIZE_MAX = 100
MSG_NPC_AI_UNKNOWN_MODEL = "Неизвестная модель"
MSG_NPC_AI_NO_MEMORY_TARGET = "Житель или персонаж не найден"


async def _npc_ai_settings_read(session: AsyncSession) -> dict:
    status = await npc_ai_state.get_status(session)
    cfg = status.settings
    return {
        "enabled": cfg.enabled, "monthly_limit_usd": cfg.monthly_limit_usd,
        "model": cfg.model, "models": list(npc_ai_prompts.NPC_AI_MODELS),
        "api_key_configured": status.api_key_configured,
        "keys": {"anthropic": npc_ai_state.anthropic_key_configured(),
                 "openrouter": npc_ai_state.openrouter_key_configured()},
        "month": status.month,
        "spent_usd": status.spent_usd, "calls": status.calls, "fuse_tripped": status.fuse_tripped,
        # FEAT-247: editable style
        "style_text": cfg.style_text or npc_ai_prompts.DEFAULT_STYLE_TEXT,
        "style_is_default": cfg.style_text is None,
        "default_style_text": npc_ai_prompts.DEFAULT_STYLE_TEXT,
        "reply_examples": cfg.reply_examples or "",
        "examples_is_default": cfg.reply_examples is None,
    }


def _npc_ai_custom_text(value: Optional[str], default: Optional[str] = None) -> Optional[str]:
    """FEAT-247: an admin-edited style text → what is stored. Already stripped by the schema; angle brackets
    neutralised (they cannot open/close a prompt block); empty or equal to the default → NULL (= default)."""
    value = npc_ai_prompts.neutralize(value).strip()
    if not value or (default is not None and value == default):
        return None
    return value


@router.get("/admin/npc-ai/settings", response_model=schemas.NpcAiSettingsRead)
async def admin_get_npc_ai_settings(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:read")),
):
    """FEAT-246: master switch, monthly fuse, model, this month's spend. The key itself is never returned."""
    return await _npc_ai_settings_read(session)


@router.put("/admin/npc-ai/settings", response_model=schemas.NpcAiSettingsRead)
async def admin_update_npc_ai_settings(
    body: schemas.NpcAiSettingsUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_strict_admin_user),
):
    """FEAT-246: admin only (§3.0-Q4). FEAT-247: + style rules / reference replies (``reset_*`` → NULL = default)."""
    if body.model is not None and body.model not in npc_ai_prompts.NPC_AI_MODELS:
        raise HTTPException(status_code=422, detail=MSG_NPC_AI_UNKNOWN_MODEL)
    row = await session.get(models.NpcAiSettings, npc_ai_state.SETTINGS_ID)
    if row is None:
        row = models.NpcAiSettings(id=npc_ai_state.SETTINGS_ID, enabled=npc_ai_state.DEFAULT_ENABLED,
                                   monthly_limit_usd=npc_ai_state.DEFAULT_MONTHLY_LIMIT_USD,
                                   model=npc_ai_state.DEFAULT_MODEL)
        session.add(row)
    if body.enabled is not None:
        row.enabled = bool(body.enabled)
    if body.monthly_limit_usd is not None:
        row.monthly_limit_usd = body.monthly_limit_usd
    if body.model is not None:
        row.model = body.model
    if body.reset_style:
        row.style_text = None
    elif body.style_text is not None:
        row.style_text = _npc_ai_custom_text(body.style_text, npc_ai_prompts.DEFAULT_STYLE_TEXT)
    if body.reset_examples:
        row.reply_examples = None
    elif body.reply_examples is not None:
        row.reply_examples = _npc_ai_custom_text(body.reply_examples)
    await session.commit()
    return await _npc_ai_settings_read(session)


def _excerpt(html: Optional[str]) -> Optional[str]:
    if html is None:
        return None
    return npc_ai_prompts.clip(crud.strip_html_tags(html), NPC_AI_EXCERPT_MAX)


@router.get("/admin/npc-ai/replies", response_model=schemas.NpcAiRepliesPage)
async def admin_list_npc_ai_replies(
    npc_id: Optional[int] = Query(None, ge=1),
    status: Optional[str] = Query(None, regex="^(pending|done|failed|skipped)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=NPC_AI_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:read")),
):
    """FEAT-246: the replies log, newest first, with excerpts of both posts (deleted post → null excerpt)."""
    await npc_ai.expire_stale_pending(session)   # rows a restart left «pending» forever → failed/stale
    where, params = [], {}
    if npc_id is not None:
        where.append("r.npc_id = :npc")
        params["npc"] = npc_id
    if status is not None:
        where.append("r.status = :st")
        params["st"] = status
    cond = ("WHERE " + " AND ".join(where)) if where else ""
    total = int((await session.execute(text(f"SELECT COUNT(*) FROM npc_ai_replies r {cond}"), params)).scalar() or 0)
    rows = (await session.execute(text(
        "SELECT r.id, r.created_at, r.npc_id, n.name AS npc_name, r.character_id, c.name AS character_name, "
        "r.purpose, r.status, r.reason, r.location_id, r.source_post_id, sp.content AS source_content, "
        "r.reply_post_id, rp.content AS reply_content, r.cost_usd, r.model, r.retried "
        "FROM npc_ai_replies r LEFT JOIN characters n ON n.id = r.npc_id "
        "LEFT JOIN characters c ON c.id = r.character_id "
        "LEFT JOIN posts sp ON sp.id = r.source_post_id LEFT JOIN posts rp ON rp.id = r.reply_post_id "
        f"{cond} ORDER BY r.id DESC LIMIT :lim OFFSET :off"),
        {**params, "lim": page_size, "off": (page - 1) * page_size})).mappings().all()
    items = []
    for r in rows:
        item = dict(r)
        item["source_excerpt"] = _excerpt(item.pop("source_content"))
        item["reply_excerpt"] = _excerpt(item.pop("reply_content"))
        items.append(item)
    return {"items": items, "total": total}


@router.get("/admin/npc-ai/memories", response_model=List[schemas.NpcAiMemoryRead])
async def admin_list_npc_ai_memories(
    npc_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:read")),
):
    """FEAT-246: the NPC's notes about characters (newest first)."""
    rows = (await session.execute(text(
        "SELECT m.character_id, c.name AS character_name, m.note, m.updated_at, m.updated_by_user_id "
        "FROM npc_ai_memories m LEFT JOIN characters c ON c.id = m.character_id "
        "WHERE m.npc_id = :npc ORDER BY m.updated_at DESC, m.id DESC"), {"npc": npc_id})).mappings().all()
    return [dict(r) for r in rows]


@router.put("/admin/npc-ai/memories/{npc_id}/{character_id}", response_model=schemas.NpcAiMemoryRead)
async def admin_put_npc_ai_memory(
    npc_id: int,
    character_id: int,
    body: schemas.NpcAiMemoryUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:update")),
):
    """FEAT-246: write / replace the note (≤1500); 404 unless npc_id is an NPC and character_id exists."""
    npc_ok = (await session.execute(text("SELECT 1 FROM characters WHERE id = :id AND is_npc = 1"),
                                    {"id": npc_id})).first()
    char_row = (await session.execute(text("SELECT name FROM characters WHERE id = :id"),
                                      {"id": character_id})).first()
    if not npc_ok or not char_row:
        raise HTTPException(status_code=404, detail=MSG_NPC_AI_NO_MEMORY_TARGET)
    await session.execute(text(
        "INSERT INTO npc_ai_memories (character_id, npc_id, note, updated_by_user_id) VALUES (:c, :n, :note, :u) "
        "ON DUPLICATE KEY UPDATE note = VALUES(note), updated_by_user_id = VALUES(updated_by_user_id), "
        "updated_at = NOW()"), {"c": character_id, "n": npc_id, "note": body.note, "u": current_user.id})
    await session.commit()
    row = (await session.execute(text(
        "SELECT character_id, note, updated_at, updated_by_user_id FROM npc_ai_memories "
        "WHERE character_id = :c AND npc_id = :n"), {"c": character_id, "n": npc_id})).mappings().first()
    return {**dict(row), "character_name": char_row[0]}


@router.delete("/admin/npc-ai/memories/{npc_id}/{character_id}", status_code=204)
async def admin_delete_npc_ai_memory(
    npc_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:update")),
):
    """FEAT-246: forget the note (idempotent)."""
    await session.execute(text("DELETE FROM npc_ai_memories WHERE npc_id = :n AND character_id = :c"),
                          {"n": npc_id, "c": character_id})
    await session.commit()
    return Response(status_code=204)


@router.get("/admin/npc-ai/pinned", response_model=List[schemas.NpcAiPinnedFactRead])
async def admin_list_npc_ai_pinned(
    npc_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:read")),
):
    """FEAT-252: the NPC's pinned memory lines about characters (quest fates and admin lines)."""
    return await npc_fates.list_pinned(session, npc_id)


@router.post("/admin/npc-ai/pinned", response_model=schemas.NpcAiPinnedFactRead, status_code=201)
async def admin_add_npc_ai_pinned(
    body: schemas.NpcAiPinnedFactCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:update")),
):
    """FEAT-252: pin a line (≤300) — 404 unknown NPC / character, 409 the same line already pinned. FEAT-261: the
    counterpart may be another resident (an acquaintance; 400 himself / a mob); ``mutual`` + ``mutual_fact`` pins the
    reverse line too (residents only)."""
    return await npc_fates.admin_pin(session, body.npc_id, body.character_id, body.fact, current_user.id,
                                     mutual=body.mutual, mutual_fact=body.mutual_fact)


@router.delete("/admin/npc-ai/pinned/{fact_id}", status_code=204)
async def admin_delete_npc_ai_pinned(
    fact_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npcs:update")),
):
    """FEAT-252: unpin a line (404 when it does not exist)."""
    await npc_fates.admin_unpin(session, fact_id)
    return Response(status_code=204)


# ------------------------------------------------------------------ FEAT-261: «Знания жителей» (knowledge cards)

@router.get("/admin/npc-knowledge/topics", response_model=List[schemas.NpcKnowledgeTopicRead])
async def admin_list_npc_knowledge_topics(
    kind: Optional[Literal["craft", "organization"]] = Query(None),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:read")),
):
    """FEAT-261: the craft / organisation directory with usage counts (NPCs tagged, cards)."""
    return await npc_knowledge.list_topics(session, kind)


@router.post("/admin/npc-knowledge/topics", response_model=schemas.NpcKnowledgeTopicRead, status_code=201)
async def admin_create_npc_knowledge_topic(
    body: schemas.NpcKnowledgeTopicCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: 409 when the same kind + name exists."""
    return await npc_knowledge.create_topic(session, body)


@router.put("/admin/npc-knowledge/topics/{topic_id}", response_model=schemas.NpcKnowledgeTopicRead)
async def admin_update_npc_knowledge_topic(
    topic_id: int,
    body: schemas.NpcKnowledgeTopicUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: rename / reorder (the kind is fixed); 404 / 409."""
    return await npc_knowledge.update_topic(session, topic_id, body)


@router.delete("/admin/npc-knowledge/topics/{topic_id}", status_code=204)
async def admin_delete_npc_knowledge_topic(
    topic_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: 409 while the topic has cards; its NPC tags go with it."""
    await npc_knowledge.delete_topic(session, topic_id)
    return Response(status_code=204)


@router.get("/admin/npc-knowledge/cards", response_model=schemas.NpcKnowledgeCardList)
async def admin_list_npc_knowledge_cards(
    layer: Optional[Literal["world", "country", "region", "craft", "organization"]] = Query(None),
    target_id: Optional[int] = Query(None, ge=0),
    approved: Optional[bool] = Query(None),
    q: Optional[str] = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(schemas.NPC_KNOWLEDGE_PAGE_SIZE, ge=1, le=200),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:read")),
):
    """FEAT-261: cards with their target name (``target_missing`` when the country / region / topic is gone)."""
    return await npc_knowledge.list_cards(session, layer=layer, target_id=target_id, approved=approved, q=q,
                                          page=page, page_size=page_size)


@router.post("/admin/npc-knowledge/cards", response_model=schemas.NpcKnowledgeCardRead, status_code=201)
async def admin_create_npc_knowledge_card(
    body: schemas.NpcKnowledgeCardCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: a new card is always a draft; 404 unknown target, 409 the same title at this target."""
    return await npc_knowledge.create_card(session, body, current_user.id)


@router.put("/admin/npc-knowledge/cards/{card_id}", response_model=schemas.NpcKnowledgeCardRead)
async def admin_update_npc_knowledge_card(
    card_id: int,
    body: schemas.NpcKnowledgeCardUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: a new text / layer / target sends the card back to draft."""
    return await npc_knowledge.update_card(session, card_id, body, current_user.id)


@router.put("/admin/npc-knowledge/cards/{card_id}/approve", response_model=schemas.NpcKnowledgeCardRead)
async def admin_approve_npc_knowledge_card(
    card_id: int,
    body: schemas.NpcKnowledgeCardApprove,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:approve")),
):
    """FEAT-261: approve (the AI gets the card) / back to draft — Admin only (owner decision 2026-12-22)."""
    return await npc_knowledge.approve_card(session, card_id, body.approved, current_user.id)


@router.delete("/admin/npc-knowledge/cards/{card_id}", status_code=204)
async def admin_delete_npc_knowledge_card(
    card_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    await npc_knowledge.delete_card(session, card_id)
    return Response(status_code=204)


@router.get("/admin/npc-knowledge/npcs/{npc_id}/tags", response_model=schemas.NpcKnowledgeTagsRead)
async def admin_get_npc_knowledge_tags(
    npc_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:read")),
):
    """FEAT-261: the NPC's craft and organisations."""
    return await npc_knowledge.get_tags(session, npc_id)


@router.put("/admin/npc-knowledge/npcs/{npc_id}/tags", response_model=schemas.NpcKnowledgeTagsRead)
async def admin_put_npc_knowledge_tags(
    npc_id: int,
    body: schemas.NpcKnowledgeTagsUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: replace the craft (≤1) and organisations (≤3); 404 not an NPC, 400 a mob / wrong kinds."""
    return await npc_knowledge.set_tags(session, npc_id, body)


@router.get("/admin/npc-knowledge/npcs/{npc_id}/preview", response_model=schemas.NpcKnowledgePreview)
async def admin_preview_npc_knowledge(
    npc_id: int,
    include_drafts: bool = Query(False),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:read")),
):
    """FEAT-261: «Что будет знать житель» — ``text`` is exactly what is appended to his prompt (built by the same
    loader as a reply, at his current location, without a post)."""
    return await npc_knowledge.preview(session, npc_id, include_drafts)


@router.post("/admin/npc-knowledge/bulk", response_model=schemas.NpcKnowledgeBulkResult)
async def admin_bulk_npc_knowledge(
    body: schemas.NpcKnowledgeBulkRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(require_permission("npc_knowledge:update")),
):
    """FEAT-261: upload topics / cards (always drafts) / NPC tags, ≤500 items; all-or-nothing; ``dry_run``."""
    return await npc_knowledge.bulk(session, body, current_user.id)


@router.get("/{location_id}/posts/last-id", response_model=schemas.LastPostIdResponse)
async def get_location_last_post_id(location_id: int, session: AsyncSession = Depends(get_db)):
    """FEAT-246 §3.7: id of the newest post on the location (public, like the feed) — the page polls it.
    FEAT-250: + the newest movement-feed row (`last_movement_id`), so the page sees quick moves too."""
    last = (await session.execute(text("SELECT MAX(id) FROM posts WHERE location_id = :id"),
                                  {"id": location_id})).scalar()
    return {"last_post_id": int(last) if last is not None else None,
            "last_movement_id": await movement_feed.last_movement_id(session, location_id)}


# ------------------------------------------------------------------------------------------- FEAT-250 movement feed

@router.get("/{location_id}/movements", response_model=schemas.MovementFeedResponse)
async def get_location_movements(
    location_id: int,
    limit: int = Query(movement_feed.FEED_LIMIT_DEFAULT, ge=1, le=movement_feed.FEED_LIMIT_MAX),
    session: AsyncSession = Depends(get_db),
):
    """FEAT-250 §3.4-B: who came and went in the last 24 h (public, like the posts feed), newest first, with the
    server-rendered sentence (`parts`). An unknown location → an empty list (the feed is decorative)."""
    return {"items": await movement_feed.read_feed(session, location_id, limit)}


@router.post(
    "/internal/movements/batch",
    response_model=schemas.MovementBatchResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def record_movements_batch_internal(
    body: schemas.MovementBatchRequest,
    session: AsyncSession = Depends(get_db),
):
    """FEAT-250 §3.4-A: character-service reports committed moves (1..500, `X-Internal-Token`, fire-and-forget,
    not idempotent). Writes the leave / arrive rows, then — best-effort — the favourites «прибыл» notices."""
    written, arrivals = await movement_feed.record_batch(session, body.moves)
    await movement_notify.notify_arrivals(session, arrivals)
    return {"written": written}


@router.get("/npcs/{npc_id}/capabilities", response_model=schemas.NpcCapabilitiesResponse)
async def get_npc_capabilities(
    npc_id: int,
    request: Request,
    character_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-246 §3.4-C: what this NPC offers this character — the gate purposes («цель обращения», 'chat'
    first), whether it answers posts by itself (`ai_replies`), `has_dialogue` and `quartermaster_state` for
    `NpcProfileModal`. Owner / admin only (the result depends on the character's quests). No gate needed —
    it is asked BEFORE the post. Read-only: no `talk_to`, no quest refresh. 404 unknown NPC."""
    await visibility.require_private_access(session, character_id, current_user)
    caps = await npc_capabilities.build(session, npc_id, character_id,
                                        authorization=request.headers.get("Authorization"))
    return schemas.NpcCapabilitiesResponse(
        npc_id=caps.npc_id, ai_replies=caps.ai_replies, purposes=caps.purpose_options(),
        has_dialogue=caps.has_dialogue, quartermaster_state=caps.quartermaster_state,
    )


async def _choices_blocked_reason(session: AsyncSession, npc_id: int, character_id: int) -> Optional[str]:
    """FEAT-257: why a decision cannot be posted to this NPC right now (Russian), None = it can."""
    try:
        await check_not_locked_for_quest(session, character_id, lambda: crud.get_npc_location(session, npc_id))
        await quest_choices.require_near_npc(session, character_id, npc_id)
        await reputation_read.require_npc_tier(session, character_id, npc_id)
    except HTTPException as exc:
        return str(exc.detail)
    return None


@router.get("/npcs/{npc_id}/talk-state", response_model=schemas.TalkStateResponse)
async def get_npc_talk_state(
    npc_id: int,
    character_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-257: the decisions this character can make by a post to this NPC (the buttons under an AI reply, the
    composer chip). Owner / staff only. No dialogue gate needed: the post itself may open it.
    `choices_blocked_reason` = why such a post would be refused now. That an answer fails the quest is not told."""
    await visibility.require_private_access(session, character_id, current_user)
    npc = await quest_choices.npc_state(session, npc_id)
    if npc is None:
        raise HTTPException(status_code=404, detail="Житель не найден")
    if await _owns_character(session, character_id, current_user.id):
        await _refresh_quests(session, character_id)
    walk = await quest_choices.walk_tree(session, npc_id, character_id)
    choices = walk.choices if walk is not None else []
    return {
        "npc_id": npc_id, "npc_name": npc["name"],
        "choices": [{"option_key": c.option_key, "quest_id": c.quest_id, "quest_title": c.quest_title,
                     "text": c.text} for c in choices],
        "choices_blocked_reason": await _choices_blocked_reason(session, npc_id, character_id) if choices else None,
        "offer": await npc_offers.offer_state(session, npc_id, character_id),
    }


@router.get("/npcs/{npc_id}/dialogue/after-choice", response_model=schemas.DialogueNodeResponse)
async def get_after_choice_dialogue(
    npc_id: int,
    character_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-257: the NPC's answer to the newest decision this character made by a post — its exact text, plain
    answers and action. Owner / staff only, with an open `npc_dialogue` gate. 404 «Продолжать нечего …»."""
    await visibility.require_private_access(session, character_id, current_user)
    await _require_npc_gate(session, character_id, npc_id, MSG_NPC_DIALOGUE_GATE)
    return await quest_choices.after_choice_node(session, character_id, npc_id)


@router.get("/npcs/{npc_id}/dialogue-quest-ids")
async def get_npc_dialogue_quest_ids(
    npc_id: int,
    session: AsyncSession = Depends(get_db),
):
    """Get quest IDs that are linked to dialogue nodes for this NPC."""
    return await crud.get_dialogue_quest_ids(session, npc_id)


@router.post("/npcs/{npc_id}/dialogue/{node_id}/choose", response_model=schemas.DialogueNodeResponse)
async def choose_dialogue_option(
    npc_id: int,
    node_id: int,
    body: schemas.DialogueChooseRequest,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Player selects a dialogue option. Returns the next node or conversation end.

    FEAT-169: authentication only, **deliberately no ownership check** — the
    request body carries no `character_id` and this handler is pure dialogue-tree
    navigation; it grants nothing (quests are accepted through the separate
    `POST /quests/{id}/accept`). Requiring a character id here would be a
    breaking contract change for no extra protection.

    FEAT-198: an optional `character_id` closes the activity-lock gap (jail, guard encounter,
    dungeon, ...) — when sent, ownership is verified and a locked character gets 409.

    FEAT-220: plain answers keep the behaviour above. An answer with conditions needs `character_id` (400
    «Выберите персонажа»), the `npc_dialogue` intent post + NPC reputation tier (403) and its conditions re-checked
    server-side (403 «Этот ответ сейчас недоступен»). The next node's options are filtered per character.

    FEAT-257: an answer that moves or fails a quest is a decision — it is made only by a post (`quest_choice` of
    the publishing routes). Here it is always 409 and nothing is applied.
    """
    if body.character_id is not None:
        await verify_character_ownership(session, body.character_id, current_user.id)
        # FEAT-248: a prisoner may talk to an NPC inside their prison (quest options / stage choices there)
        await check_not_locked_for_quest(session, body.character_id, lambda: crud.get_npc_location(session, npc_id))
        await _refresh_quests(session, body.character_id)  # FEAT-221
    # Verify the option belongs to this node; FEAT-218: the node belongs to an active tree of THIS NPC
    node = await crud.get_dialogue_node(session, node_id, npc_id=npc_id)
    if not node:
        raise HTTPException(status_code=404, detail="Узел диалога не найден")

    # Find the selected option
    selected = None
    for opt in node.options:
        if opt.id == body.option_id:
            selected = opt
            break

    if not selected:
        raise HTTPException(status_code=400, detail="Вариант ответа не найден в этом узле")

    next_node_id = selected.next_node_id
    logic = crud.option_logic(selected)
    if logic is not None and logic["effect"] is not None:
        raise HTTPException(status_code=409, detail=MSG_CHOICE_BY_POST)
    if next_node_id is not None and not await crud.get_dialogue_node(session, next_node_id, npc_id=npc_id):
        raise HTTPException(status_code=404, detail="Следующий узел диалога не найден")

    if logic is not None:
        if body.character_id is None:
            raise HTTPException(status_code=400, detail=crud.MSG_CHOOSE_NEED_CHARACTER)
        await _require_npc_gate(session, body.character_id, npc_id)
        await crud.check_option_conditions(session, body.character_id, npc_id, logic)

    # If next_node_id is None, conversation ends
    if next_node_id is None:
        return {
            "id": node_id,
            "npc_text": "Диалог завершён.",
            "action_type": None,
            "action_data": None,
            "options": [],
            "is_end": True,
            "quest_update": None,  # an effect never happens here any more; the key stays for the clients
        }

    next_node = await crud.get_dialogue_node(session, next_node_id, npc_id=npc_id)
    if not next_node:
        raise HTTPException(status_code=404, detail="Следующий узел диалога не найден")

    data = await crud.filter_dialogue_options(
        session, crud._build_node_response(next_node, with_logic=True), body.character_id, npc_id)
    data["quest_update"] = None
    return data


# --------------------------------------------------------------------
# DIALOGUE ACTIONS & DELIVERIES (FEAT-218 R7 / R14)
# --------------------------------------------------------------------
DIALOGUE_ACTION_TIMEOUT = 10.0
MSG_NODE_NOT_FOUND = "Узел диалога не найден"
MSG_NODE_UNREACHABLE = "Разговор изменился — начните его заново"  # FEAT-257
MSG_CHOICE_BY_POST = "Это решение принимают в посте: выберите вариант ещё раз, и он появится в редакторе поста"
MSG_ACTION_MISCONFIGURED = "Действие реплики настроено неверно — сообщите администрации"
MSG_ACTION_RETRY = "Не удалось выполнить действие, попробуйте ещё раз"
MSG_ITEM_GIFT_RETRY = "Не удалось выдать предмет, попробуйте ещё раз"


def _downstream_refusal(resp, fallback: str) -> HTTPException:
    """A refusal of another service reaches the player as is (its detail is Russian); 404 = the action
    points at something gone (400); anything else = 502 with `fallback` (retryable)."""
    detail = None
    try:
        body = resp.json()
        detail = body.get("detail") if isinstance(body, dict) else None
    except Exception:
        detail = None
    if resp.status_code in (400, 403, 409) and isinstance(detail, str):
        return HTTPException(status_code=resp.status_code, detail=detail)
    if resp.status_code == 404:
        return HTTPException(status_code=400, detail=detail if isinstance(detail, str) else MSG_ACTION_MISCONFIGURED)
    logger.warning("Dialogue action downstream failure: status %s", resp.status_code)
    return HTTPException(status_code=502, detail=fallback)


async def _internal_post(url: str, payload: dict, fallback: str):
    """POST to another service's internal route; a network error -> 502 `fallback`."""
    try:
        async with httpx.AsyncClient(timeout=DIALOGUE_ACTION_TIMEOUT) as client:
            return await client.post(url, json=payload, headers=_internal_token_headers())
    except httpx.HTTPError as exc:
        logger.warning("Dialogue action call failed (%s): %s", url.split("/", 3)[-1], type(exc).__name__)
        raise HTTPException(status_code=502, detail=fallback)


async def _action_give_quest(session, character_id: int, npc_id: int, data: dict) -> dict:
    quest_id = data["quest_id"]
    if (await session.execute(text("SELECT id FROM quests WHERE id = :q AND npc_id = :n"),
                              {"q": quest_id, "n": npc_id})).first() is None:
        raise HTTPException(status_code=400, detail=MSG_ACTION_MISCONFIGURED)
    await _require_in_pool(session, quest_id, character_id)  # FEAT-230: a rotated-out quest is not given today
    await npc_offers.require_offered(session, npc_id, character_id, quest_id)  # FEAT-257: one offer at a time
    cq = await crud.accept_quest(session, quest_id, character_id)
    # FEAT-229: items issued at accept
    issued = quest_courier.issued_message(await quest_courier.deliver_issue(session, character_id, cq.id))
    return {"message": f"Квест принят. {issued}" if issued else "Квест принят", "quest_id": quest_id}


async def _action_teleport(session, character_id: int, npc_id: int, data: dict) -> dict:
    await session.rollback()   # no transaction held across the HTTP call
    resp = await _internal_post(
        f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/npc-teleport",
        {"location_id": data["location_id"], "npc_id": npc_id}, "Не удалось выполнить телепорт, попробуйте ещё раз")
    if resp.status_code != 200:
        raise _downstream_refusal(resp, "Не удалось выполнить телепорт, попробуйте ещё раз")
    body = resp.json()
    name = body.get("location_name")
    return {"message": f"Вы прибыли в локацию «{name}»" if name else "Вы прибыли на место",
            "location_id": int(body.get("location_id") or data["location_id"])}


async def _action_train_skill(session, character_id: int, data: dict) -> dict:
    skill_id = data["skill_id"]
    skill = (await session.execute(text("SELECT name FROM skills WHERE id = :s"), {"s": skill_id})).first()
    if skill is None:
        raise HTTPException(status_code=400, detail=MSG_ACTION_MISCONFIGURED)
    if (await session.execute(
            text("SELECT id FROM character_skills WHERE character_id = :c AND skill_id = :s LIMIT 1"),
            {"c": character_id, "s": skill_id})).first() is not None:
        raise HTTPException(status_code=409, detail="Вы уже владеете этим навыком")
    await session.rollback()
    resp = await _internal_post(
        f"{settings.SKILLS_SERVICE_URL}/skills/internal/assign_multiple",
        {"character_id": character_id, "skills": [{"skill_id": skill_id}]}, MSG_ACTION_RETRY)
    if resp.status_code != 200:
        raise _downstream_refusal(resp, MSG_ACTION_RETRY)
    return {"message": f"Вы изучили навык «{skill[0]}»", "skill_id": skill_id}


def _gift_meta(npc_id: int, node_id: int, claim_key: str) -> dict:
    return {"npc_id": npc_id, "node_id": node_id, "claim_key": claim_key}


async def _action_give_item(session, character_id: int, node_id: int, claim_key: str, data: dict) -> dict:
    """Claim `pending` (commit) -> inventory add keyed `dialogue_gift:{character}:{claim_key}` -> claim `done`. A failure
    leaves the claim pending: the next click retries the SAME grant (the key makes it exactly-once)."""
    item_id, quantity = data["item_id"], data["quantity"]
    claim_id, _status = await crud.take_gift_claim(session, character_id, claim_key, node_id, "give_item")
    await session.commit()
    resp = await _internal_post(
        f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{character_id}/items",
        {"item_id": item_id, "quantity": quantity,
         "operation_key": crud.dialogue_gift_key(character_id, claim_key), "check_copies": True},
        MSG_ITEM_GIFT_RETRY)
    if resp.status_code == 404:
        raise HTTPException(status_code=400, detail="Этот предмет больше не существует")
    exhausted = copies_limit.exhausted_info(resp)
    if exhausted is not None:
        # FEAT-277: the gift is gone from the world — marks instead (the claim is done: never paid twice)
        message = await copies_limit.compensate(
            session, character_id, exhausted, quantity, op_type=econ_core.OP_NPC_DIALOGUE_GIFT,
            location_id=await crud.get_character_location(session, character_id),
            idempotency_key=crud.dialogue_gift_key(character_id, claim_key), metadata={"node_id": node_id})
        await crud.finish_gift_claim(session, claim_id)
        await session.commit()
        return {"message": message, "item": None}
    if resp.status_code != 200:
        logger.warning("Dialogue item gift (claim %s) failed: status %s", claim_id, resp.status_code)
        raise HTTPException(status_code=502, detail=MSG_ITEM_GIFT_RETRY)
    await crud.finish_gift_claim(session, claim_id)
    await session.commit()
    name = (await crud.get_item_infos(session, [item_id])).get(item_id, (None, None))[0]
    label = name or f"предмет #{item_id}"
    return {"message": f"Вы получили: {label}" + (f" ×{quantity}" if quantity > 1 else ""),
            "item": {"item_id": item_id, "item_name": name, "quantity": quantity}}


async def _action_give_gold(session, character_id: int, npc_id: int, npc_loc, node_id: int, claim_key: str,
                            data: dict) -> dict:
    """Claim + ledger payment from the NPC's region treasury in ONE commit (key `dialogue_gift:{character}:{claim_key}`)."""
    amount = data["amount"]
    claim_id, _status = await crud.take_gift_claim(session, character_id, claim_key, node_id, "give_gold")
    try:
        new_balance = await crud.pay_character(
            session, character_id, amount, op_type=econ_core.OP_NPC_DIALOGUE_GIFT, location_id=npc_loc,
            metadata=_gift_meta(npc_id, node_id, claim_key),
            idempotency_key=crud.dialogue_gift_key(character_id, claim_key),
        )
    except econ_ledger.DuplicateOperation:
        await session.rollback()
        raise HTTPException(status_code=409, detail=crud.MSG_GIFT_ALREADY_TAKEN)
    await session.commit()
    return {"message": f"Вы получили {await crud.format_gold(session, amount)}", "gold": amount,
            "new_balance": new_balance}


async def _action_give_xp(session, character_id: int, node_id: int, claim_key: str, data: dict) -> dict:
    """Claim + experience in one commit (`add_experience` commits). No XP-book multiplier."""
    amount = data["amount"]
    await crud.take_gift_claim(session, character_id, claim_key, node_id, "give_xp")
    awarded = await crud.add_experience(session, character_id, amount)
    return {"message": f"Вы получили {awarded} опыта", "xp": awarded}


async def _settle_regen_for_heal(character_id: int) -> None:
    """character-attributes settles regeneration up to now (internal). A failure -> 502, nothing charged."""
    try:
        async with httpx.AsyncClient(timeout=DIALOGUE_ACTION_TIMEOUT) as client:
            resp = await client.post(
                f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/settle-regen",
                json={"character_ids": [character_id]}, headers=_internal_token_headers(),
            )
    except httpx.HTTPError as exc:
        logger.warning("Regen settle before heal failed for %s: %s", character_id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Не удалось вылечить, попробуйте ещё раз")
    if resp.status_code != 200:
        logger.warning("Regen settle before heal failed for %s: status %s", character_id, resp.status_code)
        raise HTTPException(status_code=502, detail="Не удалось вылечить, попробуйте ещё раз")


async def _action_heal(session, character_id: int, npc_id: int, npc_loc, data: dict) -> dict:
    """Heal (character-attributes recover), then — if the node has a price — charge `npc_heal` into the
    NPC's region treasury. Heal-then-charge is deliberate (there is no refund op): the worst race is one
    free heal, logged as a warning."""
    price, amount = data["price"], data["amount"]
    # Stored current_health lags behind the lazy regeneration: settle it first, so a character that has
    # regenerated to full is not healed (and charged) for nothing.
    await _settle_regen_for_heal(character_id)
    health = await crud.character_health(session, character_id)
    if health is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    current, maximum = health
    if current >= maximum:
        raise HTTPException(status_code=400, detail="Вы полностью здоровы")
    if price > 0:
        balance = await crud.character_balance(session, character_id)
        if balance is None or balance < price:
            raise HTTPException(status_code=400, detail=await crud.not_enough_gold_message(session))
    restore = amount if amount is not None else maximum
    healed = min(restore, maximum - current)
    await session.rollback()
    try:
        async with httpx.AsyncClient(timeout=DIALOGUE_ACTION_TIMEOUT) as client:
            resp = await client.post(
                f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/{character_id}/recover",
                json={"health_recovery": restore}, headers=_internal_token_headers(),
            )
    except httpx.HTTPError as exc:
        logger.warning("Dialogue heal of character %s failed: %s", character_id, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Не удалось вылечить, попробуйте ещё раз")
    if resp.status_code != 200:
        logger.warning("Dialogue heal of character %s failed: status %s", character_id, resp.status_code)
        raise HTTPException(status_code=502, detail="Не удалось вылечить, попробуйте ещё раз")
    price_paid, new_balance = 0, None
    if price > 0:
        new_balance = await crud.charge_character(
            session, character_id, price, op_type=econ_core.OP_NPC_HEAL, location_id=npc_loc,
            metadata={"npc_id": npc_id, "healed": healed}, idempotency_key=f"npc_heal:{uuid.uuid4()}",
        )
        if new_balance is None:
            await session.rollback()
            logger.warning("NPC %s healed character %s for free: the gold was gone at charge time",
                           npc_id, character_id)
        else:
            await session.commit()
            price_paid = price
    message = f"Вы исцелены (+{healed} HP)"
    if price_paid:
        message += f" за {await crud.format_gold(session, price_paid)}"
    return {"message": message, "healed": healed, "price_paid": price_paid, "new_balance": new_balance}


async def _action_start_battle(session, character_id: int, npc_loc, node_id: int, claim_key: str,
                               data: dict) -> dict:
    """One live summoned mob per (character, node): a live one is re-used (a lost fight may be retried), a
    dead / gone one is replaced. Spawn = character-service, fight = battle-service; no transaction is held
    across either call. A mob left alive stays an ordinary mob of the location."""
    if npc_loc is None:
        raise HTTPException(status_code=400, detail="НПС сейчас не находится в локации")
    char_loc = await crud.get_character_location(session, character_id)
    if char_loc is None or int(char_loc) != int(npc_loc):
        raise HTTPException(status_code=400, detail="Вы должны находиться рядом с НПС, чтобы начать бой")
    claim_id, ref, _updated = await crud.battle_claim(session, character_id, claim_key, node_id)
    mob_id = None
    seen = ref if ref not in (None, crud.CLAIM_SPAWNING_REF) else None
    state = await crud.summoned_mob_state(session, seen)
    if state is not None and state[0] == "alive" and state[1] == int(npc_loc):
        mob_id = seen
    elif state is not None and state[0] == "in_battle":
        raise HTTPException(status_code=409, detail="Вызванный противник уже сражается — дождитесь окончания боя")
    if mob_id is None:
        if not await crud.lock_battle_spawn(session, claim_id, seen):
            raise HTTPException(status_code=409, detail="Противник уже призывается — подождите немного")
        resp = None
        try:
            resp = await _internal_post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/mobs/spawn",
                {"mob_template_id": data["mob_template_id"], "location_id": int(npc_loc), "spawn_type": "dialogue"},
                MSG_ACTION_RETRY)
        finally:
            if resp is None or resp.status_code not in (200, 201):
                await crud.set_battle_claim_ref(session, claim_id, None)
        if resp.status_code not in (200, 201):
            raise _downstream_refusal(resp, MSG_ACTION_RETRY)
        mob_id = int(resp.json()["mob_character_id"])
        await crud.set_battle_claim_ref(session, claim_id, mob_id)
    await session.rollback()
    resp = await _internal_post(
        f"{settings.BATTLE_SERVICE_URL}/battles/internal/dialogue-battle",
        {"character_id": character_id, "mob_character_id": mob_id, "location_id": int(npc_loc)},
        "Не удалось начать бой, попробуйте ещё раз")
    if resp.status_code not in (200, 201):
        raise _downstream_refusal(resp, "Не удалось начать бой, попробуйте ещё раз")
    return {"message": "Бой начался!", "battle_id": int(resp.json()["battle_id"]), "location_id": int(npc_loc)}


async def _after_choice_gift(row: "quest_choices.ChoiceRow") -> dict:
    """FEAT-257: the gift button of the answer to a decision — the same exactly-once delivery as after the post."""
    gift = await quest_choices.deliver_gift(row.post_id)
    if gift.given:
        return {"message": gift.message, **gift.extra}
    if gift.state == quest_choices.ACTION_PENDING:
        raise HTTPException(status_code=502, detail=MSG_ITEM_GIFT_RETRY)
    if gift.state == quest_choices.ACTION_FAILED:
        raise HTTPException(status_code=400, detail=gift.message or quest_choices.MSG_GIFT_FAILED)
    raise HTTPException(status_code=409, detail=crud.MSG_GIFT_ALREADY_TAKEN)


async def _once_after_choice(session: AsyncSession, row: "quest_choices.ChoiceRow", run) -> dict:
    """FEAT-257: a teleport / heal after a decision works once; a failed call gives the attempt back."""
    if not await quest_choices.claim_manual(session, row.post_id):
        raise HTTPException(status_code=409, detail=crud.MSG_GIFT_ALREADY_TAKEN)
    try:
        return await run()
    except Exception:
        await session.rollback()
        await quest_choices.release_manual(session, row.post_id)
        raise


@router.post("/npcs/{npc_id}/dialogue/{node_id}/action", response_model=schemas.DialogueActionResponse)
async def run_dialogue_action(
    npc_id: int,
    node_id: int,
    body: schemas.DialogueActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-218 R14: execute the action of a dialogue node on the server.

    Checks, in order: JWT -> ownership (403) -> activity lock (409) -> the node belongs to an ACTIVE tree
    of this NPC (404) -> it has a valid action (400) -> `npc_dialogue` gate + NPC reputation tier (403) ->
    not in a battle (409). One-off gifts (item / gold / xp) are claimed once per character per node
    (`dialogue_node_claims`, keyed by the node's `claim_key`, which survives tree re-saves).
    `open_shop` has no server effect (the shop routes keep their own checks).

    FEAT-257: the character must be able to stand at the node — in the conversation from the root, or in the one that
    continues their newest decision (409 «Разговор изменился …»). At the answer node of that decision a gift goes
    through `quest_choices.deliver_gift` (a prisoner gets it too: it is part of the decision), a teleport / heal
    works once, a fight only while the quest is active."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    # FEAT-248: a prisoner may only take a quest (`give_quest`) from an NPC inside their prison
    prisoner = await check_not_locked_for_quest(session, character_id,
                                                lambda: crud.get_npc_location(session, npc_id))
    node = await crud.get_dialogue_node(session, node_id, npc_id=npc_id)
    if not node:
        raise HTTPException(status_code=404, detail=MSG_NODE_NOT_FOUND)
    if not node.action_type:
        raise HTTPException(status_code=400, detail="У этой реплики нет действия")
    try:
        action, data = schemas.normalize_dialogue_action(node.action_type, node.action_data)
    except ValueError:
        raise HTTPException(status_code=400, detail=MSG_ACTION_MISCONFIGURED)
    claim_key = str(node.claim_key)
    await _require_npc_gate(session, character_id, npc_id, MSG_NPC_DIALOGUE_GATE)
    reachable, decision = await quest_choices.reachable_node(session, character_id, npc_id, node_id)
    if not reachable or (decision is not None and decision.action_type != action):
        raise HTTPException(status_code=409, detail=MSG_NODE_UNREACHABLE)
    owed_gift = decision is not None and action in quest_choices.GIFT_ACTIONS
    if prisoner and action != "give_quest" and not owed_gift:
        await check_not_activity_locked(session, character_id)
    try:
        await check_not_in_battle(session, character_id, "Действие недоступно во время боя")
    except HTTPException as exc:
        raise HTTPException(status_code=409, detail=exc.detail)
    npc_loc = await crud.get_npc_location(session, npc_id)
    if decision is not None and action == "start_battle" \
            and not await quest_choices.quest_is_active(session, decision.character_quest_id):
        raise HTTPException(status_code=409, detail=MSG_NODE_UNREACHABLE)

    if owed_gift:
        await session.commit()  # the delivery works in its own session
        result = await _after_choice_gift(decision)
    elif decision is not None and action == "teleport":
        result = await _once_after_choice(
            session, decision, lambda: _action_teleport(session, character_id, npc_id, data))
    elif decision is not None and action == "heal":
        result = await _once_after_choice(
            session, decision, lambda: _action_heal(session, character_id, npc_id, npc_loc, data))
    elif action == "open_shop":
        result = {"message": "Откройте магазин НПС"}
    elif action == "give_quest":
        result = await _action_give_quest(session, character_id, npc_id, data)
    elif action == "teleport":
        result = await _action_teleport(session, character_id, npc_id, data)
    elif action == "train_skill":
        result = await _action_train_skill(session, character_id, data)
    elif action == "give_item":
        result = await _action_give_item(session, character_id, node_id, claim_key, data)
    elif action == "give_gold":
        result = await _action_give_gold(session, character_id, npc_id, npc_loc, node_id, claim_key, data)
    elif action == "give_xp":
        result = await _action_give_xp(session, character_id, node_id, claim_key, data)
    elif action == "heal":
        result = await _action_heal(session, character_id, npc_id, npc_loc, data)
    else:  # start_battle
        result = await _action_start_battle(session, character_id, npc_loc, node_id, claim_key, data)
    return {"action_type": action, "success": True, **result}


MSG_DELIVERY_DONE = crud.MSG_DELIVERY_DONE
MSG_DELIVERY_BUSY = "Другой участник отряда уже передаёт этот предмет, попробуйте чуть позже"
MSG_DELIVERY_REFUNDED = "Другой участник отряда уже передал этот предмет — ваши предметы возвращены"
MSG_DELIVERY_REFUND_PENDING = ("Другой участник отряда уже передал этот предмет — ваши предметы будут возвращены, "
                               "повторите выдачу в журнале заданий")


class DeliveryAlreadyDone(HTTPException):
    """The objective is closed already: by another tab, an earlier request or another party member."""

    def __init__(self, detail: str):
        super().__init__(status_code=409, detail=detail)


async def _hand_over_to_npc(session: AsyncSession, character_id: int, npc_id: int, progress_id: int, *,
                            take_timeout: Optional[float] = None) -> dict:
    """The hand-over of a `deliver` objective after the ownership check: the button of the dialogue window and
    (FEAT-259) the chip of a post. Checks and errors — see `deliver_to_npc`."""
    # FEAT-248: a prisoner may hand quest items to an NPC inside their prison
    await check_not_locked_for_quest(session, character_id, lambda: crud.get_npc_location(session, npc_id))
    await _require_npc_gate(session, character_id, npc_id, MSG_NPC_DIALOGUE_GATE)
    try:
        await check_not_in_battle(session, character_id, "Действие недоступно во время боя")
    except HTTPException as exc:
        raise HTTPException(status_code=409, detail=exc.detail)
    await _refresh_quests(session, character_id)  # FEAT-221: an overdue / failed quest takes no delivery
    delivery = await crud.get_delivery(session, character_id, npc_id, progress_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail="Задание на доставку этому НПС не найдено")
    if delivery["is_completed"]:
        raise DeliveryAlreadyDone(MSG_DELIVERY_DONE)
    # FEAT-221 (QA #7): a party objective is handed in by one participant at a time — claim it before the take
    claim_key = None
    if delivery.get("party_run_id") is not None:
        claim_key = await crud.claim_party_delivery(session, delivery["party_run_id"], delivery["objective_id"])
        if claim_key is None:
            raise HTTPException(status_code=409, detail=MSG_DELIVERY_BUSY)
    try:
        if claim_key is not None:  # fresh re-check under the claim: another participant may have finished it
            delivery = await crud.get_delivery(session, character_id, npc_id, progress_id)
            if delivery is None:
                raise HTTPException(status_code=404, detail="Задание на доставку этому НПС не найдено")
            if delivery["is_completed"]:
                raise DeliveryAlreadyDone(MSG_DELIVERY_DONE)
        await session.rollback()
        take_key = crud.deliver_take_key(character_id, progress_id, delivery["accepted_at"])
        # FEAT-259: committed before the take — if the answer is lost, the row is offered as ready to repeat
        await crud.mark_collect_take_started(session, take_key)
        try:
            replayed = await _take_items_from_bag(
                session, character_id, take_key,
                [{"item_id": delivery["item_id"], "quantity": delivery["target_count"]}], timeout=take_timeout)
        except HTTPException as exc:
            if exc.status_code == 400:  # a shortage: inventory-service has no receipt, nothing was taken
                await crud.clear_take_started(session, take_key)
            raise
        stage_transitions: list = []  # FEAT-220: the stage advance runs inside the delivery commit
        if not await crud.complete_delivery(session, progress_id, delivery["target_count"], stage_transitions):
            if claim_key is not None and not replayed:
                # a mirror completed the run's objective while our items were being taken (a write path that
                # takes no claim): the items must not be lost — give them back (retryable from the journal)
                raise DeliveryAlreadyDone(await _refund_delivery(session, character_id, delivery))
            raise DeliveryAlreadyDone(MSG_DELIVERY_DONE)
    finally:
        if claim_key is not None:
            try:
                await crud.release_party_delivery(session, claim_key)
            except Exception as exc:  # the hand-in is already decided: a failed cleanup must not turn it into an error
                logger.warning("hand-in claim of quest %s not released: %s", delivery and delivery["quest_id"],
                               type(exc).__name__)
    # FEAT-219 §3.5: the hand-over completed the objective — notify after its commit (errors swallowed)
    await quest_notify.notify_transitions([{
        "character_id": character_id, "quest_id": delivery["quest_id"], "objective_id": delivery["objective_id"]},
        *stage_transitions])
    return {"objective_id": delivery["objective_id"], "quest_id": delivery["quest_id"],
            "current_count": delivery["target_count"], "target_count": delivery["target_count"],
            "is_completed": True, "message": "Предмет передан"}


@router.post("/npcs/{npc_id}/deliver", response_model=schemas.DeliverResponse)
async def deliver_to_npc(
    npc_id: int,
    body: schemas.DeliverRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-218 R7: hand the items of a `deliver` objective to this NPC.

    Ownership (403) -> activity lock (409) -> `npc_dialogue` gate + tier (403) -> the progress row is an
    open `deliver` objective of the caller's ACTIVE quest whose recipient is this NPC (404; already done
    -> 409). Items are taken all-or-nothing by inventory-service with a stable key (`crud.deliver_take_key`; a
    replay takes nothing again; short -> 400 with the item name), then the objective is completed.

    FEAT-221 party row: the run's hand-in claim of the objective is taken before the take (another participant
    handing it in -> 409, nothing taken) and the objective is re-read under it; if a mirror still completed it
    while the items were being taken, the items go back as a reward grant (409 with the refund text)."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    return await _hand_over_to_npc(session, body.character_id, npc_id, body.progress_id)


# --------------------------------------------------------------------
# NPC SHOP — Admin endpoints
# --------------------------------------------------------------------
# FEAT-211: stolen bales are bought only by a fence, never listed in a shop.
SHOP_STOLEN_ROW_MESSAGE = "Краденое нельзя продавать в магазине"

@router.post("/admin/npc-shop/{npc_id}/items", response_model=schemas.NpcShopItemAdminRead)
async def add_npc_shop_item(
    npc_id: int,
    body: schemas.NpcShopItemCreate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Add an item to NPC's shop (FEAT-183: bounds in the schema, 404 unknown NPC / item,
    409 when the NPC already has this item)."""
    if not await crud.npc_exists(session, npc_id):
        raise HTTPException(status_code=404, detail="НПС не найден")
    if not await crud.item_exists(session, body.item_id):
        raise HTTPException(status_code=404, detail="Предмет не найден")
    if await crud.stolen_item_ids(session, [body.item_id]):
        raise HTTPException(status_code=400, detail=SHOP_STOLEN_ROW_MESSAGE)
    try:
        shop_item = await crud.create_npc_shop_item(session, npc_id, body.dict())
    except crud.ShopItemDuplicate:
        raise HTTPException(status_code=409, detail="Этот предмет уже есть в магазине")
    rows = await crud.get_npc_shop_items_admin(session, npc_id, shop_item_id=shop_item.id)
    return rows[0]


@router.get("/admin/npc-shop/{npc_id}/items", response_model=List[schemas.NpcShopItemAdminRead])
async def list_npc_shop_items(
    npc_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """List all shop items for an NPC (admin view, includes inactive and bought-from-players rows)
    with restock target, origin, goods group and the current ask / bid."""
    return await crud.get_npc_shop_items_admin(session, npc_id)


@router.get("/admin/npc-shop/{npc_id}/market", response_model=schemas.MerchantMarketRead)
async def get_npc_shop_market(
    npc_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """FEAT-183: does this merchant trade in the regional economy (living) or the old way (reason),
    his region, tax rate, cash and the goods groups he buys from players."""
    market = await crud.get_merchant_market_admin(session, npc_id)
    if market is None:
        raise HTTPException(status_code=404, detail="НПС не найден")
    return market


@router.put("/admin/npc-shop/items/{shop_item_id}", response_model=schemas.NpcShopItemAdminRead)
async def update_npc_shop_item(
    shop_item_id: int,
    body: schemas.NpcShopItemUpdate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Update prices, stock, restock target or active status of a shop item (a row bought from
    players becomes an admin row). FEAT-211: a row of a stolen item can only be deleted."""
    existing = await crud.get_shop_item_by_id(session, shop_item_id)
    if existing is not None and await crud.stolen_item_ids(session, [existing.item_id]):
        raise HTTPException(status_code=400, detail=SHOP_STOLEN_ROW_MESSAGE)
    updated = await crud.update_npc_shop_item(session, shop_item_id, body.dict(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Товар в магазине не найден")
    rows = await crud.get_npc_shop_items_admin(session, updated.npc_id, shop_item_id=updated.id)
    return rows[0]


@router.delete("/admin/npc-shop/items/{shop_item_id}")
async def delete_npc_shop_item(
    shop_item_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Remove an item from NPC's shop."""
    deleted = await crud.delete_npc_shop_item(session, shop_item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Товар в магазине не найден")
    return {"detail": "Товар удалён из магазина"}


# --------------------------------------------------------------------
# NPC SHOP — Player-facing endpoints
# --------------------------------------------------------------------

# --------------------------------------------------------------------
# FEAT-183: a merchant is "living" (own cash, region prices, finite stock) or
# "legacy" (fixed prices, the treasury of his place pays / receives) — see
# crud.merchant_market. Prices come only from econ_core (Decimal maths).
# --------------------------------------------------------------------

SHOP_NO_CASH_MESSAGE = "У меня сейчас нет на это денег"
SHOP_NOT_BUYING_MESSAGE = "Этот NPC не покупает данный предмет"
SHOP_NO_STOCK_MESSAGE = "Недостаточно товара на складе"
SHOP_SELL_FAILED_MESSAGE = "Не удалось завершить продажу"
SHOP_CLOSED_MESSAGE = "Торговец мёртв — лавка закрыта"


def _require_shop_open(market) -> None:
    """A dead merchant's shop is closed: no buying, no selling (409)."""
    if market.reason == econ_core.MERCHANT_REASON_DEAD:
        raise HTTPException(status_code=409, detail=SHOP_CLOSED_MESSAGE)


async def _return_sold_item(character_id: int, item_id: int, quantity: int) -> bool:
    """Give a sold item back after a failed credit (FEAT-183 3.6 sell step 4).

    Internal route + service token, like every item grant of this service. True on success; the
    caller logs a failure (the item is then lost — residual risk in docs/ISSUES.md).
    """
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{character_id}/items",
                json={"item_id": item_id, "quantity": quantity},
                headers=_internal_token_headers(),
            )
        return resp.status_code == 200
    except httpx.HTTPError:
        return False


# Keep the grant helper above apart from the player-token DELETE below: the
# internal-headers test scans a window after every internal grant URL.


async def _fetch_charisma(character_id: int) -> Optional[int]:
    """Fetch charisma value from character-attributes-service.
    Returns None if the service is unreachable (graceful degradation).
    """
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            # FEAT-171 A1i: чтение атрибутов уходит во внутренний двойник.
            url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/{character_id}"
            resp = await client.get(url, headers=_internal_token_headers())
            if resp.status_code == 200:
                data = resp.json()
                return data.get("charisma", 0)
            else:
                logger.warning(
                    "Не удалось получить атрибуты персонажа %s через %s: статус %s",
                    character_id, url, resp.status_code,
                )
                return None
    except Exception as exc:
        logger.warning(
            "Сервис атрибутов недоступен для персонажа %s: %s",
            character_id, exc,
        )
        return None


def _compute_charisma_discount(charisma: Optional[int]) -> float:
    """Return discount percentage (0..50) based on charisma value (econ_core.charisma_discount_pct)."""
    return float(econ_core.charisma_discount_pct(charisma))


def _shop_item_fields(item) -> dict:
    """Normalise one shop row (dict from `crud`, or an ORM/mock object) into the
    plain field dict both shop views are built from."""
    if isinstance(item, dict):
        return {
            key: item.get(key)
            for key in schemas.NpcShopItemPublicRead.__fields__
        }
    fields = {
        key: getattr(item, key, None)
        for key in schemas.NpcShopItemPublicRead.__fields__
    }
    # The subclass keys are newer than the object-shaped rows (test doubles): an attribute
    # that was never set is not a subclass.
    for key in _SHOP_SUBCLASS_KEYS:
        if not isinstance(fields.get(key), str):
            fields[key] = None
    return fields


_SHOP_SUBCLASS_KEYS = ("armor_subclass", "weapon_subclass", "primary_damage_type",  # FEAT-273
                      "recipe_result_image", "recipe_result_name")  # FEAT-280


@router.get("/npcs/{npc_id}/shop", response_model=None)
async def get_npc_shop(
    npc_id: int,
    character_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Get NPC's shop items (active only, with item details). Still a list, so
    `NpcProfileModal` keeps deciding on the «Магазин» button by non-emptiness.

    FEAT-183: `buy_price` / `sell_price` are the CURRENT prices (region multiplier
    for a living merchant), plus `base_buy_price`, `base_sell_price`, `stock`
    (effective), `in_stock`, `market`, `price_level`, `living`. Rows bought from
    players are hidden while their stock is 0; admin rows stay (in_stock=false).

    Guest / any viewer without `character_id`: the public shop window. The
    `discounted_buy_price` key is **absent** (not `null`): the two views are two
    explicitly-built schemas, `NpcShopItemPublicRead` and `NpcShopItemRead`.

    With `character_id`: the personal price list. `discounted_buy_price` is
    derived from the current price and that character's `charisma`, so it is a
    *private* number — the FEAT-171 review inverted `20 → 19` back into
    `charisma = 30` as a guest. The viewer must therefore pass the same gate as
    every other private read (owner, or admin/moderator with `characters:read`;
    NPCs have no private layer). 404 for a character that does not exist, 403
    for a stranger.
    """
    if character_id is not None:
        await visibility.require_private_access(session, character_id, current_user)
        # FEAT-200 (fix 3): the personal price list sits behind the NPC's reputation gate, like buy / sell (403)
        await reputation_read.require_npc_tier(session, character_id, npc_id)

    items = await crud.get_npc_shop_items_player(session, npc_id)

    if character_id is not None:
        # FEAT-197: reputation of the merchant's region — 409 for a refused tier (Вне закона), else a
        # discount / markup on top of charisma (econ_core.reputation_ask) with the reasons.
        terms = reputation_read.NEUTRAL_TERMS
        if items:
            market = await crud.merchant_market(session, npc_id)
            terms = await reputation_read.trade_terms(session, character_id, market.region_id)
            reputation_read.require_trade(terms)
        charisma = await _fetch_charisma(character_id)
        discount_pct = econ_core.charisma_discount_pct(charisma)
        reasons, _net = reputation_read.ask_reasons(discount_pct, terms)
        result = []
        for item in items:
            fields = _shop_item_fields(item)
            discounted = econ_core.reputation_ask(fields["buy_price"], discount_pct, terms.price_pct)
            result.append(
                schemas.NpcShopItemRead(**fields, discounted_buy_price=discounted, price_reasons=reasons)
            )
        return result

    return [schemas.NpcShopItemPublicRead(**_shop_item_fields(item)) for item in items]


SHOP_ROW_NOT_FOUND_MESSAGE = "Товар в магазине не найден"
SHOP_PREVIEW_ITEM_MISSING_MESSAGE = "Предмет не найден"
SHOP_PREVIEW_UNAVAILABLE_MESSAGE = "Не удалось загрузить характеристики предмета"
SHOP_PREVIEW_TIMEOUT_SECONDS = 5.0


class ShopPreviewUnavailable(Exception):
    """inventory-service did not give the item template (down, 5xx, bad body)."""


async def _fetch_item_template(item_id: int) -> Optional[dict]:
    """Full item template from inventory-service's internal twin (FEAT-171 I3i).

    None when the item does not exist (404); ShopPreviewUnavailable on any other failure.
    """
    url = f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/items/{item_id}"
    try:
        async with httpx.AsyncClient(timeout=SHOP_PREVIEW_TIMEOUT_SECONDS) as client:
            resp = await client.get(url, headers=_internal_token_headers())
    except httpx.HTTPError as exc:
        logger.warning("item template lookup failed for item %s: %s", item_id, exc)
        raise ShopPreviewUnavailable() from exc
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        logger.warning("item template lookup for item %s answered %s", item_id, resp.status_code)
        raise ShopPreviewUnavailable()
    try:
        data = resp.json()
    except ValueError as exc:
        raise ShopPreviewUnavailable() from exc
    if not isinstance(data, dict):
        raise ShopPreviewUnavailable()
    return data


@router.get(
    "/npcs/{npc_id}/shop/{shop_item_id}/item",
    response_model=schemas.NpcShopItemPreview,
)
async def get_npc_shop_item_preview(
    npc_id: int,
    shop_item_id: int,
    session: AsyncSession = Depends(get_db),
):
    """Catalogue stats of a good on sale (public, like the shop window).

    The public item card hides stats (FEAT-171: other players' worn gear); a good openly
    on sale may show its TEMPLATE. 404 unless the row exists, belongs to this NPC and is
    active; 502 when inventory-service cannot give the template. No character data.
    """
    row = await crud.get_shop_item_by_id(session, shop_item_id)
    if row is None or row.npc_id != npc_id or not row.is_active:
        raise HTTPException(status_code=404, detail=SHOP_ROW_NOT_FOUND_MESSAGE)
    try:
        template = await _fetch_item_template(row.item_id)
    except ShopPreviewUnavailable:
        raise HTTPException(status_code=502, detail=SHOP_PREVIEW_UNAVAILABLE_MESSAGE)
    if template is None:
        raise HTTPException(status_code=404, detail=SHOP_PREVIEW_ITEM_MISSING_MESSAGE)
    fields = {key: value for key, value in template.items() if key not in ("id", "npc_id", "shop_item_id")}
    try:
        return schemas.NpcShopItemPreview(
            **fields, shop_item_id=row.id, npc_id=row.npc_id, item_id=row.item_id,
        )
    except ValidationError:
        logger.warning("item template of item %s does not fit the shop preview", row.item_id)
        raise HTTPException(status_code=502, detail=SHOP_PREVIEW_UNAVAILABLE_MESSAGE)


@router.get("/npcs/{npc_id}/shop/sell-offers", response_model=List[schemas.ShopSellOfferRead])
async def get_npc_shop_sell_offers(
    npc_id: int,
    character_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-183: what of the character's bag this merchant buys now and at what
    price — `[{item_id, item_name, item_image, unit_price, max_quantity}]`.

    Living merchant: his assortment rows with a buy price + on-market items of
    the goods groups he trades; legacy merchant: only his rows with a buy price.
    The merchant's cash is not disclosed: a broke merchant refuses on the sell
    itself (409). Auth required + the private-data gate (owner / admin with
    `characters:read`).
    """
    await visibility.require_private_access(session, character_id, current_user)
    if not await crud.npc_exists(session, npc_id):
        raise HTTPException(status_code=404, detail="NPC не найден")
    # FEAT-197: NPC tier gate (403); the outlaw refusal (409) and the bid cut live in crud.get_sell_offers
    await reputation_read.require_npc_tier(session, character_id, npc_id)
    return await crud.get_sell_offers(session, npc_id, character_id, schemas.SHOP_MAX_QUANTITY)


@router.post("/npcs/{npc_id}/shop/buy", response_model=schemas.ShopTransactionResponse)
async def buy_from_npc(
    npc_id: int,
    body: schemas.ShopBuyRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Buy an item from NPC's shop.
    Flow:
    0. FEAT-145: require an npc_dialogue post naming this NPC
    1. Verify character ownership
    2. Verify character is at NPC's location
    3. Current price (region multiplier for a living merchant, charisma discount)
    4. ONE transaction: conditional stock take (finite stock; refused -> nothing
       paid) + payment (living: player -> NPC + NPC -> region trade_tax; legacy:
       player -> treasury of the NPC's place), committed before the HTTP call
    5. Add item to inventory via inventory-service; on failure compensate:
       stock back + reverse the payment (treasury fallback if the NPC's cash is
       gone)
    """
    # 1. Verify ownership
    await verify_character_ownership(session, body.character_id, current_user.id)
    await check_not_activity_locked(session, body.character_id)

    # 0/FEAT-145: gate NPC trading behind an npc_dialogue post naming this NPC
    await _require_npc_gate(session, body.character_id, npc_id)

    # 2. Verify character is at NPC's location
    char_location = await crud.get_character_location(session, body.character_id)
    npc_location = await crud.get_npc_location(session, npc_id)
    if npc_location is None:
        raise HTTPException(status_code=404, detail="NPC не найден")
    if char_location is None or char_location != npc_location:
        raise HTTPException(status_code=400, detail="Персонаж не находится в локации этого NPC")

    # 3. Get shop item and validate
    shop_item = await crud.get_shop_item_by_id(session, body.shop_item_id)
    if not shop_item or shop_item.npc_id != npc_id or not shop_item.is_active:
        raise HTTPException(status_code=404, detail="Товар не найден в магазине этого NPC")

    # The schema bounds quantity to 1..999; re-checked here because a negative
    # quantity would turn the conditional stock take into a stock ADD.
    quantity = int(body.quantity)
    if quantity < 1 or quantity > schemas.SHOP_MAX_QUANTITY:
        raise HTTPException(status_code=400, detail="Количество должно быть от 1 до 999")

    market = await crud.merchant_market(session, npc_id)
    _require_shop_open(market)
    # FEAT-197: reputation in the merchant's region (plain reads, before the money transaction)
    terms = await reputation_read.trade_terms(session, body.character_id, market.region_id)
    reputation_read.require_trade(terms)
    item_markets = await crud.get_item_markets(session, [shop_item.item_id])
    prices = crud.price_shop_row(market, item_markets.get(shop_item.item_id),
                                 shop_item.buy_price, shop_item.sell_price)
    stock = crud.effective_stock(market, shop_item.stock)
    finite = stock is not None
    if finite and stock < quantity:
        raise HTTPException(status_code=400, detail=SHOP_NO_STOCK_MESSAGE)

    charisma = await _fetch_charisma(body.character_id)
    discount = econ_core.charisma_discount_pct(charisma)
    price_reasons, discount_pct = reputation_read.ask_reasons(discount, terms)
    unit_price = econ_core.reputation_ask(prices["ask"], discount, terms.price_pct)
    total_price = unit_price * quantity
    tax = econ_core.trade_tax(total_price, market.tax_rate or 0) if market.living else 0

    buy_meta = {"npc_id": npc_id, "shop_item_id": body.shop_item_id,
                "item_id": shop_item.item_id, "quantity": quantity,
                "unit_price": unit_price, "discount_pct": discount_pct,
                "ask": prices["ask"], "living": market.living}
    if market.living:
        buy_meta["trade_tax"] = tax
    if terms.tier is not None and terms.price_pct != 0:
        buy_meta["reputation_tier"] = terms.tier.code
        buy_meta["reputation_pct"] = float(terms.price_pct)

    # 4. One transaction: the stock is taken BEFORE the payment (lock order 3.5:
    # shop row -> characters -> accounts), so two buyers of the last unit cannot
    # both pay; it is committed before the HTTP call.
    if finite and not await crud.take_shop_stock(session, shop_item.id, quantity):
        await session.rollback()
        raise HTTPException(status_code=400, detail=SHOP_NO_STOCK_MESSAGE)
    if market.living:
        charged = await crud.charge_player_to_merchant(
            session, body.character_id, npc_id, total_price, tax=tax,
            region_id=market.region_id, location_id=npc_location, metadata=buy_meta,
        )
    else:
        charged = await crud.charge_character_op(
            session, body.character_id, total_price,
            op_type="npc_shop_buy", location_id=npc_location, metadata=buy_meta,
        )
    if charged is None:
        await session.rollback()
        raise HTTPException(status_code=400, detail=await crud.not_enough_gold_message(session, "Недостаточно"))
    new_balance, buy_operation_id = charged
    await session.commit()

    async def _refund(reason: str) -> None:
        """Compensation: the stock goes back and npc_shop_buy_refund mirrors every
        leg of the purchase, so every account ends exactly as before. If the
        merchant has spent the money meanwhile (the 6 h tick), the treasury of his
        place refunds the player instead (metadata.fallback = true)."""
        meta = {**buy_meta, "reason": reason}
        try:
            if finite:
                await crud.add_shop_stock(session, shop_item.id, quantity)
            if buy_operation_id is not None:
                await crud.reverse_operation(
                    session, buy_operation_id, op_type="npc_shop_buy_refund", metadata=meta,
                )
            await session.commit()
            return
        except econ_core.InsufficientFunds:
            await session.rollback()
        except Exception:
            await session.rollback()
            logger.exception("NPC shop refund failed for character %s (npc %s, op %s, %s)",
                             body.character_id, npc_id, buy_operation_id, total_price)
            return
        try:
            if finite:
                await crud.add_shop_stock(session, shop_item.id, quantity)
            await crud.pay_character(
                session, body.character_id, total_price, op_type="npc_shop_buy_refund",
                location_id=npc_location, region_id=market.region_id,
                metadata={**meta, "fallback": True, "reverses_operation_id": buy_operation_id},
            )
            await session.commit()
            logger.warning("NPC shop refund paid by the treasury: npc %s had no cash (op %s, character %s)",
                           npc_id, buy_operation_id, body.character_id)
        except Exception:
            await session.rollback()
            logger.exception("NPC shop fallback refund failed for character %s (npc %s, op %s, %s)",
                             body.character_id, npc_id, buy_operation_id, total_price)

    # 5. Add item to inventory via inventory-service.
    # FEAT-167: internal-only route + internal token (оплата уже списана выше).
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            add_url = (
                f"{settings.INVENTORY_SERVICE_URL}"
                f"/inventory/internal/characters/{body.character_id}/items"
            )
            add_resp = await client.post(
                add_url,
                # FEAT-277: a purchase is a new copy — a limited item at its limit is refused (money back)
                json={"item_id": shop_item.item_id, "quantity": quantity, "check_copies": True},
                headers=_internal_token_headers(),
            )
            if copies_limit.exhausted_info(add_resp) is not None:
                await _refund("copies exhausted")
                raise HTTPException(status_code=409, detail=copies_limit.MSG_COPIES_GONE)
            if add_resp.status_code != 200:
                # Compensate: stock + currency back
                await _refund("inventory add failed")
                detail = "Не удалось добавить предмет в инвентарь"
                try:
                    detail = add_resp.json().get("detail", detail)
                except Exception:
                    pass
                raise HTTPException(status_code=500, detail=detail)
    except httpx.HTTPError:
        # Compensate: stock + currency back
        await _refund("inventory service unavailable")
        raise HTTPException(status_code=503, detail="Сервис инвентаря недоступен")

    item_name = await crud.get_item_name(session, shop_item.item_id)

    # Track cumulative stats: items_bought + gold_spent
    await _track_cumulative_stats(body.character_id, {
        "items_bought": quantity,
        "total_gold_spent": total_price,
    })

    return {
        "success": True,
        "message": "Покупка совершена",
        "new_balance": new_balance,
        "item_name": item_name,
        "quantity": quantity,
        "total_price": total_price,
        "discount_percent": discount_pct,
        "price_reasons": price_reasons,
    }


@router.post("/npcs/{npc_id}/shop/sell", response_model=schemas.ShopTransactionResponse)
async def sell_to_npc(
    npc_id: int,
    body: schemas.ShopSellRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Sell an item to NPC.
    Flow:
    1. Verify character ownership
    2. Verify character is at NPC's location
    3. Merchant's bid (crud.quote_bids: own rows with a buy price; a living
       merchant also buys on-market items of his goods groups); living: his cash
       must cover the total -> else 409, nothing removed
    4. Remove item from inventory via inventory-service (player's JWT)
    5. One transaction: living — the item goes to his stock (row stock += q, or a
       new origin='player' row) and NPC -> player; legacy — treasury -> player
       (the item is destroyed). Any failure: rollback and the item is returned.
    """
    # 1. Verify ownership
    await verify_character_ownership(session, body.character_id, current_user.id)
    await check_not_activity_locked(session, body.character_id)

    # 0/FEAT-145: gate NPC trading behind an npc_dialogue post naming this NPC
    await _require_npc_gate(session, body.character_id, npc_id)

    # 2. Verify character is at NPC's location
    char_location = await crud.get_character_location(session, body.character_id)
    npc_location = await crud.get_npc_location(session, npc_id)
    if npc_location is None:
        raise HTTPException(status_code=404, detail="NPC не найден")
    if char_location is None or char_location != npc_location:
        raise HTTPException(status_code=400, detail="Персонаж не находится в локации этого NPC")

    quantity = int(body.quantity)
    if quantity < 1 or quantity > schemas.SHOP_MAX_QUANTITY:
        raise HTTPException(status_code=400, detail="Количество должно быть от 1 до 999")

    # 3. The merchant's bid and (living) his cash, plain reads
    market = await crud.merchant_market(session, npc_id)
    _require_shop_open(market)
    # FEAT-197 A1: an outlaw is refused (409); a low tier gets a lower bid (0 = «does not buy»)
    terms = await reputation_read.trade_terms(session, body.character_id, market.region_id)
    reputation_read.require_trade(terms)
    quote = (await crud.quote_bids(session, market, [body.item_id], terms.sell_pct)).get(body.item_id)
    if quote is None:
        raise HTTPException(status_code=400, detail=SHOP_NOT_BUYING_MESSAGE)
    total_price = quote.unit_price * quantity
    if market.living and await crud.merchant_cash(session, npc_id) < total_price:
        raise HTTPException(status_code=409, detail=SHOP_NO_CASH_MESSAGE)
    # End the read snapshot: nothing is held across the HTTP call, and the
    # locking reads of step 5 start fresh.
    await session.commit()

    # 4. Remove item from inventory via inventory-service
    auth_header = request.headers.get("authorization", "")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            remove_url = (
                f"{settings.INVENTORY_SERVICE_URL}/inventory/{body.character_id}"
                f"/items/{body.item_id}?quantity={quantity}"
                "&identified_only=true"  # FEAT-272: a merchant does not buy unidentified gear
            )
            remove_resp = await client.delete(
                remove_url,
                headers={"Authorization": auth_header},
            )
            if remove_resp.status_code != 200:
                detail = "Не удалось удалить предмет из инвентаря"
                try:
                    detail = remove_resp.json().get("detail", detail)
                except Exception:
                    pass
                raise HTTPException(status_code=remove_resp.status_code, detail=detail)
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Сервис инвентаря недоступен")

    # 5. Credit (FEAT-183): lock order 3.5 — shop row first, then characters / accounts.
    sell_meta = {"npc_id": npc_id, "item_id": body.item_id, "quantity": quantity,
                 "sell_price": quote.unit_price, "living": market.living}
    if quote.base_unit_price is not None and terms.tier is not None:
        sell_meta["base_sell_price"] = quote.base_unit_price
        sell_meta["reputation_tier"] = terms.tier.code
        sell_meta["reputation_sell_pct"] = float(terms.sell_pct)
    try:
        if market.living:
            row_id = await crud.store_item_bought_from_player(session, npc_id, body.item_id, quantity, quote)
            sell_meta["shop_item_id"] = row_id
            new_balance = await crud.pay_player_from_merchant(
                session, npc_id, body.character_id, total_price,
                region_id=market.region_id, location_id=npc_location, metadata=sell_meta,
            )
        else:
            new_balance = await crud.pay_character(
                session, body.character_id, total_price,
                op_type="npc_shop_sell", location_id=npc_location, metadata=sell_meta,
            )
        await session.commit()
    except Exception as exc:
        await session.rollback()
        no_cash = isinstance(exc, econ_core.InsufficientFunds)
        if not no_cash:
            logger.exception("NPC shop sell credit failed: character %s, npc %s, item %s x%s",
                             body.character_id, npc_id, body.item_id, quantity)
        if not await _return_sold_item(body.character_id, body.item_id, quantity):
            logger.error("NPC shop sell: item %s x%s NOT returned to character %s (npc %s) after a failed credit",
                         body.item_id, quantity, body.character_id, npc_id)
        if no_cash:
            raise HTTPException(status_code=409, detail=SHOP_NO_CASH_MESSAGE)
        raise HTTPException(status_code=500, detail=SHOP_SELL_FAILED_MESSAGE)

    item_name = await crud.get_item_name(session, body.item_id)

    # Track cumulative stats: items_sold + gold_earned
    await _track_cumulative_stats(body.character_id, {
        "items_sold": quantity,
        "total_gold_earned": total_price,
    })

    return {
        "success": True,
        "message": "Продажа совершена",
        "new_balance": new_balance,
        "item_name": item_name,
        "quantity": quantity,
        "total_price": total_price,
        "price_reasons": reputation_read.bid_reasons(terms) if quote.base_unit_price is not None else [],
    }


# --------------------------------------------------------------------
# FENCE («Скупщик», FEAT-211 3.11) — selling stolen bales
# --------------------------------------------------------------------
FENCE_NOT_FOUND_MESSAGE = "Скупщик не найден"
FENCE_NOT_BUYING_MESSAGE = "Скупщик это не берёт"
FENCE_NO_CASH_MESSAGE = "У скупщика сейчас нет денег"


async def _require_fence_access(session, character_id: int, npc_id: int, current_user) -> "crud.FenceTerms":
    """Shared A13/A14 checks: owner, not activity-locked, an active alive fence (404), the
    npc_dialogue post + NPC tier gate (403), the same location (400). No outlaw refusal."""
    await verify_character_ownership(session, character_id, current_user.id)
    await check_not_activity_locked(session, character_id)
    terms = await crud.fence_terms(session, npc_id)
    if terms is None:
        raise HTTPException(status_code=404, detail=FENCE_NOT_FOUND_MESSAGE)
    await _require_npc_gate(session, character_id, npc_id)
    char_location = await crud.get_character_location(session, character_id)
    if char_location is None or int(char_location) != terms.location_id:
        raise HTTPException(status_code=400, detail="Персонаж не находится в локации этого NPC")
    return terms


@router.get("/npcs/{npc_id}/fence/offers", response_model=List[schemas.FenceOfferRead])
async def get_fence_offers(
    npc_id: int,
    character_id: int = Query(..., ge=1),
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-211 A13: the stolen bales of the character's bag this fence buys now and at what price
    (floor(items.price x region price_mult x price_pct / 100)). The fence's cash is not disclosed."""
    terms = await _require_fence_access(session, character_id, npc_id, current_user)
    return await crud.get_fence_offers(session, terms, character_id, schemas.SHOP_MAX_QUANTITY)


@router.post("/npcs/{npc_id}/fence/sell", response_model=schemas.ShopTransactionResponse)
async def sell_to_fence(
    npc_id: int,
    body: schemas.ShopSellRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-211 A14: sell stolen bales to a fence. Same flow as `sell_to_npc`, but the price comes
    from `crud.fence_quotes`, the money from the fence's own cash (op npc_shop_sell, metadata
    fence: true) and the bought bales are destroyed (nothing is stocked). A failed credit returns
    the item to the player."""
    terms = await _require_fence_access(session, body.character_id, npc_id, current_user)
    quantity = int(body.quantity)
    quote = (await crud.fence_quotes(session, terms, [body.item_id])).get(body.item_id)
    if quote is None:
        raise HTTPException(status_code=400, detail=FENCE_NOT_BUYING_MESSAGE)
    total_price = quote.unit_price * quantity
    if await crud.merchant_cash(session, npc_id) < total_price:
        raise HTTPException(status_code=409, detail=FENCE_NO_CASH_MESSAGE)
    # End the read snapshot: nothing is held across the HTTP call.
    await session.commit()

    # Remove the bales from the bag via inventory-service (player's JWT), like sell_to_npc step 4.
    auth_header = request.headers.get("authorization", "")
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            remove_resp = await client.delete(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/{body.character_id}"
                f"/items/{body.item_id}?quantity={quantity}&identified_only=true",
                headers={"Authorization": auth_header},
            )
            if remove_resp.status_code != 200:
                detail = "Не удалось удалить предмет из инвентаря"
                try:
                    detail = remove_resp.json().get("detail", detail)
                except Exception:
                    pass
                raise HTTPException(status_code=remove_resp.status_code, detail=detail)
    except httpx.HTTPError:
        raise HTTPException(status_code=503, detail="Сервис инвентаря недоступен")

    sell_meta = {"npc_id": npc_id, "item_id": body.item_id, "quantity": quantity,
                 "sell_price": quote.unit_price, "fence": True, "group_code": quote.group_code,
                 "price_pct": terms.price_pct}
    try:
        new_balance = await crud.pay_player_from_merchant(
            session, npc_id, body.character_id, total_price,
            region_id=terms.region_id, location_id=terms.location_id, metadata=sell_meta,
        )
        await session.commit()
    except Exception as exc:
        await session.rollback()
        no_cash = isinstance(exc, econ_core.InsufficientFunds)
        if not no_cash:
            logger.exception("Fence sell credit failed: character %s, npc %s, item %s x%s",
                             body.character_id, npc_id, body.item_id, quantity)
        if not await _return_sold_item(body.character_id, body.item_id, quantity):
            logger.error("Fence sell: item %s x%s NOT returned to character %s (npc %s) after a failed credit",
                         body.item_id, quantity, body.character_id, npc_id)
        if no_cash:
            raise HTTPException(status_code=409, detail=FENCE_NO_CASH_MESSAGE)
        raise HTTPException(status_code=500, detail=SHOP_SELL_FAILED_MESSAGE)

    await _track_cumulative_stats(body.character_id, {
        "items_sold": quantity,
        "total_gold_earned": total_price,
    })

    return {
        "success": True,
        "message": "Продажа совершена",
        "new_balance": new_balance,
        "item_name": quote.item_name,
        "quantity": quantity,
        "total_price": total_price,
    }


# --------------------------------------------------------------------
# QUESTS — Admin endpoints
# --------------------------------------------------------------------
@router.post("/admin/quests", response_model=schemas.QuestRead)
async def create_quest(
    body: schemas.QuestCreate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Create a new quest with objectives."""
    data = body.dict()
    # Convert objectives from Pydantic models to dicts
    data["objectives"] = [obj.dict() for obj in body.objectives]
    quest = await crud.create_quest(session, data)
    return await crud.quest_admin_view(session, quest)


@router.get("/admin/quests", response_model=List[schemas.QuestListItem])
async def list_quests_admin(
    npc_id: Optional[int] = None,
    quest_type: Optional[str] = None,
    board_id: Optional[int] = None,
    source: Optional[str] = Query(None, pattern="^(npc|board|item|place|personal|none)$"),
    item_id: Optional[int] = None,
    place_location_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """List all quests with optional filters (+ FEAT-219 admin `warnings`). FEAT-222: `board_id`, `source` =
    npc | board | none (board quests whose board was deleted). FEAT-223: `source` item | place; `none` also =
    an item quest without links / a place quest without a location; `item_id` (quests linked to the item),
    `place_location_id`."""
    quests = await crud.get_quests_admin(session, npc_id=npc_id, quest_type=quest_type,
                                         board_id=board_id, source=source, item_id=item_id,
                                         place_location_id=place_location_id)
    return await crud.quest_admin_list_view(session, quests)


@router.get("/admin/quests/{quest_id}", response_model=schemas.QuestRead)
async def get_quest_admin(
    quest_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Get quest details with objectives (+ FEAT-219 prerequisites, reward options, warnings)."""
    quest = await crud.get_quest_by_id(session, quest_id)
    if not quest:
        raise HTTPException(status_code=404, detail="Квест не найден")
    return await crud.quest_admin_view(session, quest)


@router.get("/admin/quests/{quest_id}/progress", response_model=schemas.AdminQuestProgressPage)
async def get_quest_progress_admin(
    quest_id: int,
    search: Optional[str] = Query(None, max_length=100),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=crud.ADMIN_PROGRESS_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:progress")),
):
    """FEAT-218 R8: characters holding the quest (active) with their objectives — for ticking «Особое»."""
    if await crud.get_quest_by_id(session, quest_id) is None:
        raise HTTPException(status_code=404, detail="Квест не найден")
    return await crud.get_quest_progress_holders(session, quest_id, search, page, page_size)


@router.post("/admin/quests/progress/{progress_id}", response_model=schemas.AdminProgressObjectiveRead)
async def set_quest_custom_progress_admin(
    progress_id: int,
    body: schemas.AdminProgressToggleRequest,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:progress")),
):
    """FEAT-218 R8: mark a `custom` objective of an active quest done / not done (moderator decision)."""
    stage_transitions: list = []  # FEAT-220
    result = await crud.set_custom_objective_progress(
        session, progress_id, body.completed, transitions_out=stage_transitions)
    logger.info("Quest custom objective progress %s set to %s by user %s",
                progress_id, body.completed, admin.id)
    if isinstance(result, dict) and (result.get("just_completed") or stage_transitions):
        # FEAT-219: after the commit, errors swallowed (FEAT-220: + «Новый этап»)
        await quest_notify.notify_transitions(([result] if result.get("just_completed") else []) + stage_transitions)
    return result


@router.put("/admin/quests/progress/cq/{character_quest_id}/stage", response_model=schemas.AdminStageMoveResponse)
async def move_quest_holder_stage_admin(
    character_quest_id: int,
    body: schemas.AdminStageMoveRequest,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:progress")),
):
    """FEAT-220: move a holder of a staged quest to a stage (e.g. stuck on a fork without a dialogue)."""
    result, transitions = await crud.admin_move_to_stage(session, character_quest_id, body.stage_id)
    logger.info("Quest holder %s moved to stage %s by user %s", character_quest_id, body.stage_id, admin.id)
    if transitions:
        await quest_notify.notify_transitions(transitions)
    await quest_escort.reconcile_quest_rows(session, [character_quest_id])  # FEAT-253: the NPC goes home
    return result


@router.post("/admin/quests/progress/cq/{character_quest_id}/fail", response_model=schemas.AdminQuestFailResponse)
async def fail_quest_holder_admin(
    character_quest_id: int,
    body: schemas.AdminQuestFailRequest,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:progress")),
):
    """FEAT-221 §3.2.3: fail a holder's active quest by hand (reason shown to the player, «Провалено
    администрацией» by default); scope 'party' fails the whole party run. 404 when not active."""
    failures = await crud.admin_fail_character_quest(session, character_quest_id, body.reason, body.scope)
    logger.info("Quest holder %s failed by user %s (scope %s)", character_quest_id, admin.id, body.scope)
    await quest_notify.notify_failures(failures)
    # FEAT-253: an escort of the failed rows ends, the NPC goes home
    await quest_escort.reconcile_quest_rows(session, [f["character_quest_id"] for f in failures])
    return {"failed_character_quest_ids": [f["character_quest_id"] for f in failures]}


# --------------------------------------------------------------------
# FEAT-224: GM assignments of quests (`quests:assign`)
# --------------------------------------------------------------------
@router.post("/admin/quests/{quest_id}/assign", response_model=schemas.QuestAssignResponse)
async def assign_quest_admin(
    quest_id: int,
    body: schemas.QuestAssignRequest,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:assign")),
):
    """FEAT-224 D5: give the quest to 1..50 characters — `mode` offer (default) | direct, `ignore_requirements`,
    optional `message` (≤500, signed «Летописец» for the player). Per-character results (one failure never stops
    the others); a party quest goes to the character's party leader (`delivered_to`). 404 unknown quest, 400
    switched off, 422 validation."""
    return await quest_assign.assign(session, quest_id, body, admin.id, _accept_and_notify,
                                     quest_notify.notify_assignment)


@router.get("/admin/quest-assignments", response_model=schemas.QuestAssignmentPage)
async def list_quest_assignments_admin(
    quest_id: Optional[int] = Query(None, ge=1),
    character_id: Optional[int] = Query(None, ge=1),
    status: Optional[str] = Query(None, pattern="^(offered|accepted|declined|revoked|failed_to_assign)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:assign")),
):
    """FEAT-224 D7: the assignment journal (audit), newest first — kому / когда / кем / режим / статус."""
    return await quest_assign.admin_list(session, quest_id=quest_id, character_id=character_id, status=status,
                                         page=page, page_size=page_size)


@router.post("/admin/quest-assignments/{assignment_id}/revoke", response_model=schemas.QuestAssignmentRead)
async def revoke_quest_assignment_admin(
    assignment_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:assign")),
):
    """FEAT-224 D7: revoke an open offer (404 «Выдача не найдена», 409 when not `offered`)."""
    return await quest_assign.revoke(session, assignment_id, admin.id)


@router.get("/admin/quest-assign/characters", response_model=List[schemas.AssignCharacterOption])
async def search_assign_characters_admin(
    q: Optional[str] = Query(None, max_length=100),
    ids: Optional[str] = Query(None, max_length=1100),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:assign")),
):
    """FEAT-224 D8: player characters for the picker — `q` (id or part of the name, ≤20 results) or `ids`
    (comma list ≤100, name lookup of picked ids)."""
    id_list: List[int] = []
    if ids:
        try:
            id_list = [int(part) for part in ids.split(",") if part.strip()]
        except ValueError:
            raise HTTPException(status_code=422, detail="ids: список чисел через запятую")
        if len(id_list) > schemas.QUEST_ASSIGN_SEARCH_MAX_IDS or any(i < 1 for i in id_list):
            raise HTTPException(status_code=422, detail="ids: не больше 100 положительных чисел")
    return await quest_assign.search_characters(session, q, id_list)


@router.put("/admin/quests/{quest_id}", response_model=schemas.QuestRead)
async def update_quest_admin(
    quest_id: int,
    body: schemas.QuestUpdate,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Update a quest. Objectives (when provided) are diffed by id — player progress is kept (FEAT-218 R4)."""
    data = body.dict(exclude_unset=True)
    if "objectives" in data and data["objectives"] is not None:
        data["objectives"] = [obj.dict() for obj in body.objectives]
    if "stages" in data and data["stages"] is not None:
        data["stages"] = [stage.dict() for stage in body.stages]  # FEAT-220
    transitions: list = []
    updated = await crud.update_quest(session, quest_id, data, transitions_out=transitions)
    if not updated:
        raise HTTPException(status_code=404, detail="Квест не найден")
    if transitions:
        await quest_notify.notify_transitions(transitions)  # FEAT-220: holders moved by the edit
    return await crud.quest_admin_view(session, updated)


@router.delete("/admin/quests/{quest_id}")
async def delete_quest_admin(
    quest_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Delete a quest."""
    deleted = await crud.delete_quest(session, quest_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Квест не найден")
    return {"detail": "Квест удалён"}


# --------------------------------------------------------------------
# FEAT-227: the world — world quests (state, reset) and the chronicle
# --------------------------------------------------------------------
@router.get("/admin/world/quests", response_model=schemas.WorldQuestAdminPage)
async def list_world_quests_admin(
    status: str = Query("all", pattern="^(open|closed|all)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(quest_world.ADMIN_PAGE_SIZE_DEFAULT, ge=1, le=quest_world.ADMIN_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """FEAT-227: world quests with their state — open (incl. a turn-in in flight) / closed (by whom, when, which
    ending, the winning party) / all; `active_holders` = characters racing for it now."""
    return await quest_world.admin_world_quests(session, status, page, page_size)


@router.post("/admin/world/quests/{quest_id}/reset", response_model=schemas.WorldQuestResetResponse)
async def reset_world_quest_admin(
    quest_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission("quests:progress")),
):
    """FEAT-227: open a closed world quest again (tests / events) + chronicle `world_quest_reset`. 404 «Это не
    мировое задание», 409 «Мировое задание уже открыто». Rows failed by the close stay failed (history)."""
    result = await quest_world.admin_reset_quest(session, quest_id, admin.id)
    logger.info("World quest %s reset by user %s", quest_id, admin.id)
    return result


@router.get("/admin/world/events", response_model=schemas.WorldEventPage)
async def list_world_events_admin(
    type: Optional[str] = Query(
        None, pattern="^(world_quest_closed|world_quest_reset|unique_mob_killed|unique_mob_reset)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(quest_world.ADMIN_PAGE_SIZE_DEFAULT, ge=1, le=quest_world.ADMIN_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """FEAT-227: the world chronicle (future newspaper), newest first."""
    return await quest_world.admin_events(session, type, page, page_size)


@router.get("/world/chronicle", response_model=schemas.WorldChronicleResponse)
async def world_chronicle_public(
    limit: int = Query(quest_world.PUBLIC_CHRONICLE_DEFAULT, ge=1, le=quest_world.PUBLIC_CHRONICLE_MAX),
    session: AsyncSession = Depends(get_db),
):
    """FEAT-262: public world chronicle for the home page — closed world quests and killed unique mobs,
    newest first. No auth, no staff-only fields."""
    return await quest_world.public_chronicle(session, limit)


# --------------------------------------------------------------------
# FEAT-231: «Квесты краёв» — the region quest map, «Требует внимания», admin notes (`quests:monitor`)
# --------------------------------------------------------------------
QUEST_MONITOR = "quests:monitor"


@router.get("/admin/region-quests/regions", response_model=schemas.RegionTreeRead)
async def region_quests_regions_admin(
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: countries -> regions with their quest counts and NEW attention items, plus «Без края»."""
    snap, regions_of, items = await quest_attention.world_view(session)
    tree = region_quests.regions_tree(snap, regions_of, quest_attention.new_by_region(items))
    totals = quest_attention.counts(items)
    return {**tree, "attention_new": totals[quest_attention.STATE_NEW],
            "attention_in_progress": totals[quest_attention.STATE_IN_PROGRESS]}


@router.get("/admin/region-quests", response_model=schemas.RegionQuestPage)
async def region_quests_admin(
    region: str = Query(region_quests.REGION_ALL, pattern=region_quests.REGION_PATTERN),
    group: Optional[str] = Query(None, pattern="^(world|one_time|routine|courier|inactive)$"),
    state: Optional[str] = Query(None, pattern="^(open|closed|waiting|off|gone)$"),
    closed_within_days: Optional[int] = Query(None, ge=1, le=region_quests.CLOSED_WITHIN_MAX_DAYS),
    q: Optional[str] = Query(None, max_length=region_quests.SEARCH_MAX),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: the quests of a region (`region` = id | none («Без края») | all), grouped, with state, holders /
    completed / failed / last completion, world result, pool view, editor ref, admin note and attention count."""
    snap = await region_quests.load_snapshot(session)
    regions_of = region_quests.quest_regions(snap)
    items = await quest_attention.compute(session, snap, regions_of)
    items = await quest_attention.annotate(session, snap, items, await quest_attention.load_acks(session))
    return await region_quests.region_page(
        session, snap, region=region, group=group, state=state, closed_within_days=closed_within_days, search=q,
        attention_by_quest=quest_attention.per_quest(items))


@router.get("/admin/region-quests/attention", response_model=schemas.AttentionPage)
async def region_quests_attention_admin(
    region: str = Query(region_quests.REGION_ALL, pattern=region_quests.REGION_PATTERN),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: «Требует внимания» of a region / «Без края» / all, red -> orange -> yellow, with the marks."""
    _snap, _regions, items = await quest_attention.world_view(session)
    picked = quest_attention.filter_region(items, region)
    totals = quest_attention.counts(picked)
    return {"items": picked, "new": totals[quest_attention.STATE_NEW],
            "in_progress": totals[quest_attention.STATE_IN_PROGRESS],
            "accepted": totals[quest_attention.STATE_ACCEPTED]}


@router.get("/admin/region-quests/attention/count", response_model=schemas.AttentionCount)
async def region_quests_attention_count_admin(
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: the admin tile badge — new and in-progress items of the whole world."""
    _snap, _regions, items = await quest_attention.world_view(session)
    totals = quest_attention.counts(items)
    return {"new": totals[quest_attention.STATE_NEW], "in_progress": totals[quest_attention.STATE_IN_PROGRESS]}


@router.post("/admin/region-quests/attention/ack", response_model=schemas.AttentionAckRead)
async def region_quests_attention_ack_admin(
    body: schemas.AttentionAckWrite,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: «Принято» / «В работе» / reopen (`open`) an item, with a note."""
    result = await quest_attention.save_ack(session, body.key, body.status, body.note, body.region_id, admin.id)
    logger.info("Attention item %s marked %s by user %s", body.key, body.status, admin.id)
    return result


# --------------------------------------------------------------------
# FEAT-252: «Судьбы жителей» — the confirmation queue (view: `quests:monitor`, decide: `npcs:update`)
# --------------------------------------------------------------------
NPC_FATE_DECIDE = "npcs:update"


@router.get("/admin/npc-fates")
async def npc_fates_list_admin(
    status: str = Query("pending", pattern="^(pending|failed|done|all)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-252: fired fates, newest first — pending (waits for the admin), failed (+ queued / applying),
    done (applied / rejected) or all; each row with the NPC, the preview lines, the state and the error."""
    return await npc_fates.list_events(session, status, page, page_size)


@router.get("/admin/npc-fates/count")
async def npc_fates_count_admin(
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-252: {pending, failed} for the tab badge."""
    return await npc_fates.counts(session)


@router.post("/admin/npc-fates/{fate_id}/approve")
async def npc_fate_approve_admin(
    fate_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(NPC_FATE_DECIDE)),
):
    """FEAT-252: «Применить» — pending / failed -> queued, then applied at once (best effort; the sweep retries).
    404 unknown id, 409 already applied / rejected / in progress."""
    result = await npc_fates.approve(session, fate_id, admin.id)
    logger.info("NPC fate %s approved by user %s -> %s", fate_id, admin.id, result.get("status"))
    return result


@router.post("/admin/npc-fates/{fate_id}/reject")
async def npc_fate_reject_admin(
    fate_id: int,
    body: Optional[schemas.NpcFateRejectRequest] = None,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(NPC_FATE_DECIDE)),
):
    """FEAT-252: «Отклонить» (with an optional note) — pending / failed -> rejected."""
    result = await npc_fates.reject(session, fate_id, admin.id, body.note if body else None)
    logger.info("NPC fate %s rejected by user %s", fate_id, admin.id)
    return result


@router.post("/admin/npcs/{npc_id}/deactivate-content")
async def npc_deactivate_content_admin(
    npc_id: int,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(NPC_FATE_DECIDE)),
):
    """FEAT-252: «Снять повторяемые задания и деревья» — the NPC's daily / weekly / repeatable quests and his
    dialogue trees are switched off (one-off quests kept). Returns {quests, trees}."""
    if npc_id < 1:
        raise HTTPException(status_code=404, detail="НПС не найден")
    result = await npc_fates.deactivate_npc_content(session, npc_id)
    await session.commit()
    logger.info("NPC %s content switched off by user %s: %s", npc_id, admin.id, result)
    return result


@router.put("/admin/region-quests/quests/{quest_id}/note", response_model=schemas.QuestAdminNoteRead)
async def region_quests_note_admin(
    quest_id: int,
    body: schemas.QuestAdminNoteWrite,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(require_permission(QUEST_MONITOR)),
):
    """FEAT-231: the admin note of a quest (empty = delete). 404 «Квест не найден»."""
    return await region_quests.save_note(session, quest_id, body.note, admin.id)


# --------------------------------------------------------------------
# FEAT-222: QUEST BOARDS — Admin endpoints (a board is a location object: `locations:read` / `locations:update`)
# --------------------------------------------------------------------
@router.get("/admin/locations/{location_id}/boards", response_model=List[schemas.QuestBoardAdmin])
async def admin_list_quest_boards(
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:read")),
):
    """Every board of the location (switched-off ones included) with quest counts."""
    return await crud.list_location_boards_admin(session, location_id)


@router.post("/admin/locations/{location_id}/boards", response_model=schemas.QuestBoardAdmin)
async def admin_create_quest_board(
    location_id: int,
    body: schemas.QuestBoardWrite,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Create a board in the location (404 unknown location; 422 faction / condition references)."""
    board = await crud.create_board(session, location_id, body.dict())
    return await crud.board_admin_view(session, board)


@router.put("/admin/boards/{board_id}", response_model=schemas.QuestBoardAdmin)
async def admin_update_quest_board(
    board_id: int,
    body: schemas.QuestBoardUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Partial update of a board (absent = unchanged)."""
    board = await crud.update_board(session, board_id, body.dict(exclude_unset=True))
    return await crud.board_admin_view(session, board)


@router.delete("/admin/boards/{board_id}")
async def admin_delete_quest_board(
    board_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Delete a board. Its quests stay «без источника» (`board_id` NULL); taken ones turn in from the journal."""
    detached = await crud.delete_board(session, board_id)
    return {"detail": "Доска удалена", "detached_quests": detached}


# --------------------------------------------------------------------
# FEAT-230: QUEST POOLS of a board / an NPC — Admin (quest settings: `get_admin_user`, like the quest admin)
# --------------------------------------------------------------------
@router.get("/admin/quest-pools/{source_kind}/{source_id}", response_model=schemas.QuestPoolView)
async def admin_get_quest_pool(
    source_kind: str,
    source_id: int,
    on: Optional[date] = None,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """The pool of a board (`board`) / an NPC (`npc`) + the preview «сегодня / завтра» (`on` = another quest day,
    YYYY-MM-DD). 404 unknown source, 422 unknown kind."""
    return await quest_pools.admin_view(session, source_kind, source_id, on, crud._utcnow())


@router.put("/admin/quest-pools/{source_kind}/{source_id}", response_model=schemas.QuestPoolView)
async def admin_put_quest_pool(
    source_kind: str,
    source_id: int,
    body: schemas.QuestPoolWrite,
    session: AsyncSession = Depends(get_db),
    admin: UserRead = Depends(get_admin_user),
):
    """Set N of the rotating daily / weekly quests (0 / null = no pool). 422 out of 0..50."""
    now = crud._utcnow()
    await quest_pools.save(session, source_kind, source_id, body.daily_size, body.weekly_size, now)
    return await quest_pools.admin_view(session, source_kind, source_id, None, now)


# --------------------------------------------------------------------
# QUESTS — Player-facing endpoints
# --------------------------------------------------------------------
@router.get("/npcs/{npc_id}/quests")
async def get_npc_quests(
    npc_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Get all quests from an NPC with player_status for a specific character.

    FEAT-171 review fix: `player_status` is that character's quest progression
    — private. Owner / admin only (NPCs have no private layer); 404 for an
    unknown character, 403 for a stranger.
    """
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)  # FEAT-221: overdue / doomed rows fail first
    cards = await crud.get_available_quests_for_npc(session, npc_id, character_id)
    # FEAT-257: a resident who answers by AI shows only the quests taken and the one he offers
    cards = npc_offers.filter_cards(cards, await npc_offers.offer_state(session, npc_id, character_id, cards))
    await _record_hint_leads(current_user, character_id, npc_id=npc_id, cards=cards)  # FEAT-249 source 7
    return cards


@router.post("/quests/{quest_id}/accept")
async def accept_quest(
    quest_id: int,
    body: schemas.QuestAcceptRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Accept a quest. FEAT-221: + 400 retake cooldown / final failure; a timed quest gets its deadline.
    A party quest (§3.4.2): only the party leader takes it (403 «Групповое задание берёт лидер отряда»); every
    eligible member gets it too, the others are skipped with a reason; < 2 participants -> 400. `party` =
    {run_id, participants: [{character_id, name}], skipped: [{character_id, name, reason}]} (None for solo).
    FEAT-222 D9: a board quest needs `board_id` = its board (409), the caller at that board with the «Изучить
    доску» gate (403) and the board's access (403); an orphaned / switched-off board -> 404; `board_id` on an
    NPC quest -> 409 «Это задание выдаёт житель»."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    # FEAT-248: a prisoner takes only quests offered inside their prison
    await check_not_locked_for_quest(session, body.character_id,
                                     lambda: _quest_origin_location_by_id(session, quest_id))
    # FEAT-222 D9: a board quest is taken only at its board (place + gate + board access, for the caller =
    # the party leader); an NPC quest without `board_id` is untouched. FEAT-223 D5: item / place quests are
    # never taken here (409) — only by reading the note / on the spot of the «находка».
    if body.board_id is not None or (await crud.quest_source(session, quest_id)) not in (
            None, schemas.QUEST_SOURCE_NPC):
        await _require_source_take(session, await crud.get_quest_by_id(session, quest_id), body.character_id,
                                   body.board_id)
    await _require_in_pool(session, quest_id, body.character_id)  # FEAT-230
    quest = await crud.get_quest_by_id(session, quest_id)
    if quest is not None and quest.npc_id is not None \
            and (quest.source_type or schemas.QUEST_SOURCE_NPC) == schemas.QUEST_SOURCE_NPC:
        await npc_offers.require_offered(session, quest.npc_id, body.character_id, quest_id)  # FEAT-257
    return await _accept_and_notify(session, quest_id, body.character_id)


async def _require_in_pool(session: AsyncSession, quest_id: int, character_id: int) -> None:
    """FEAT-230: 409 «Сегодня этого задания нет …» / «На этой неделе …» for a take of a quest rotated out of its
    board / NPC pool now (a holder of an active row passes — the accept answers «Квест уже принят»). An unknown
    quest passes (the accept answers 404)."""
    quest = await crud.get_quest_by_id(session, quest_id)
    if quest is None:
        return
    block = await quest_pools.take_block(session, quest, character_id, crud._utcnow())
    if block is not None:
        raise block


async def _accept_and_notify(session: AsyncSession, quest_id: int, character_id: int,
                             source_item_id: Optional[int] = None, *, bypass_requirements: bool = False,
                             assignment_id: Optional[int] = None) -> dict:
    """The common tail of every take (FEAT-223 D5): `crud.accept_quest` (refresh failures notified whatever
    happens), the party push. Response {detail, character_quest_id, party}. FEAT-224 D3: `bypass_requirements`
    / `assignment_id` only from `quest_assign` (default off = unchanged)."""
    failures: list = []
    party: dict = {}
    try:
        cq = await crud.accept_quest(session, quest_id, character_id, failures_out=failures, party_out=party,
                                     source_item_id=source_item_id, bypass_requirements=bypass_requirements,
                                     assignment_id=assignment_id)
    finally:
        await quest_notify.notify_failures(failures)  # committed by the refresh inside, whatever happens next
    if party:
        names = {p["character_id"]: p["name"] for p in party["participants"]}
        quest = await crud.get_quest_by_id(session, quest_id)
        await quest_notify.notify_party_accepted(
            names.get(int(character_id)) or "", quest_id, quest.title if quest else "",
            [cid for cid in names if cid != int(character_id)])
    # FEAT-229: items issued at accept (pending grants of this commit) go to the bag now — exactly once per row;
    # a failed delivery stays in the journal banner «Награды не выданы»
    issue = await quest_courier.deliver_issue(session, character_id, cq.id)
    return {"detail": "Квест принят", "character_quest_id": cq.id, "party": party or None, **issue}


# --------------------------------------------------------------------
# FEAT-223: quests from items («записка») and places («находка»)
# --------------------------------------------------------------------
async def _give_item_to_bag(character_id: int, item_id: int, quantity: int, operation_key: str) -> None:
    """FEAT-223 D7: give an item back through inventory-service (exactly once per `operation_key`). Raises on any
    failure (the ledger records it and retries later)."""
    async with httpx.AsyncClient(timeout=QUEST_GRANT_TIMEOUT) as client:
        resp = await client.post(
            f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{character_id}/items",
            json={"item_id": int(item_id), "quantity": int(quantity), "operation_key": operation_key},
            headers=_internal_token_headers(),
        )
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code}")


async def _retry_item_refunds(session: AsyncSession, character_id: int) -> None:
    """D7: settle the character's unfinished note takes (never raises)."""
    await quest_sources.retry_item_refunds(session, character_id, _take_items_from_bag, _give_item_to_bag)


@router.get("/quests/readable-items", response_model=schemas.ReadableItemsRead)
async def get_readable_items(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-223 §3.3: ids of the items in the character's bag that open an active quest (the inventory shows
    «Прочитать» for them, OR-ed with the item's own `has_read_text`). Private — owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    await _retry_item_refunds(session, character_id)
    return {"item_ids": await quest_sources.readable_item_ids(session, character_id)}


@router.get("/quests/items/{item_id}/read", response_model=schemas.ItemReadView)
async def read_quest_item(
    item_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-223 D4: read an item of the bag — {item_id, item_name, item_image, pages, text_is_description,
    consume_item, bag_hint, quest, active_riddles} (`quest` = the card of the linked quest + source_type 'item', or
    null; FEAT-225: `pages` = the book, `active_riddles` = open riddles of the character's row of that quest).
    Anywhere, no post, no busy check. 404 «Предмет не найден в сумке» (same answer for linked / unlinked items).
    Private — owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    await _retry_item_refunds(session, character_id)
    await _refresh_quests(session, character_id)
    return await quest_sources.read_item(session, character_id, item_id)


@router.post("/quests/{character_quest_id}/objectives/{objective_id}/answer",
             response_model=schemas.RiddleAnswerResponse)
async def answer_quest_riddle(
    character_quest_id: int,
    objective_id: int,
    body: schemas.RiddleAnswerRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-225 D10: answer a riddle objective of the character's journal entry (`character_quest_id` = the
    journal `id`). 403 not the owner; 404 «Загадка не найдена» (foreign / inactive / overdue entry, another stage,
    not a riddle — one answer); 409 «Загадка уже разгадана» / «Попытки закончились»; 429 «Следующая попытка —
    после …» (cooldown / 5 s gap — no attempt spent). Correct -> the objective is done for the whole party run
    (+ stage advance); the last wrong answer of a `fail_on_exhaust` riddle fails the run («Загадка не
    разгадана»). The answer is never logged nor echoed."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    await _refresh_quests(session, character_id)
    failures: list = []
    try:
        result, transitions, _failures = await quest_riddles.answer_riddle(
            session, character_id, character_quest_id, objective_id, body.answer, failures_out=failures)
    finally:
        await quest_notify.notify_failures(failures)  # committed inside (party sync / fail on exhaust)
    if transitions:
        await quest_notify.notify_transitions(transitions)  # after the commit, errors swallowed inside
    return result


@router.post("/quests/escort/start", response_model=schemas.EscortStartResponse)
async def start_quest_escort(
    body: schemas.EscortStartRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-253 «Взять с собой»: the NPC of an `escort_npc` objective of the character's journal entry
    (`character_quest_id` = the journal `id`) starts following the character; the attempt's time limit starts.
    The character must stand with the NPC. 403 not the owner / not the party leader («Вести жителя может только
    лидер отряда»); 404 «Задача сопровождения не найдена» (foreign / inactive entry, another stage, not an
    escort); 409 «Житель уже доставлен» / «Житель уже в пути с другим» / character-service refusals («Житель
    погиб», «Житель в другой локации», «Житель сейчас в бою», activity locks); 502 character-service unreachable.
    The same leader again -> 200 (idempotent)."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    await check_not_activity_locked(session, character_id)
    await _refresh_quests(session, character_id)
    return await quest_escort.start(session, character_id, body.character_quest_id, body.objective_id)


@router.post("/quests/items/{item_id}/take")
async def take_item_quest(
    item_id: int,
    body: schemas.ItemQuestTakeRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-223 D6 / D7: take the quest a note opens (party quest: the leader; the leader's note is consumed
    once). Response = the accept response {detail, character_quest_id, party}. 404 «Эта записка не открывает
    задания» (held, opens nothing) / «Предмет не найден в сумке» (not held — checked first, the same answer for
    linked and unlinked items); every accept error unchanged; 400 «Не хватает предметов: …» (the bag
    changed); 502 when inventory-service is unreachable. A failed accept after the note was taken gives it
    back (ledger `quest_item_takes`)."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    await check_not_activity_locked(session, character_id)
    await _retry_item_refunds(session, character_id)
    # The bag first: a non-holder gets one answer whatever the item opens (no oracle over item ids); the holder
    # may learn the link — reading the note tells them anyway.
    if await quest_sources.bag_quantity(session, character_id, item_id) < quest_sources.TAKE_QUANTITY:
        raise HTTPException(status_code=404, detail=quest_sources.MSG_ITEM_NOT_IN_BAG)
    quest = await quest_sources.quest_for_item(session, item_id)
    if quest is None:
        raise HTTPException(status_code=404, detail=quest_sources.MSG_ITEM_NO_QUEST)
    await _require_source_take(session, quest, character_id, None, via=SOURCE_TAKE_VIA_ITEM)
    await _refresh_quests(session, character_id)
    quest_id = int(quest.id)
    consume = bool(quest.consume_source_item)
    await crud.accept_preflight(session, quest_id, character_id)  # the common refusals never touch the note
    entry = None
    if consume:
        entry = await quest_sources.start_item_take(session, character_id, quest_id, item_id)
        try:
            await _take_items_from_bag(session, character_id, quest_sources.take_key(entry["op_key"]),
                                       [{"item_id": int(item_id), "quantity": quest_sources.TAKE_QUANTITY}])
        except HTTPException as exc:
            if exc.status_code == 400:  # shortage: nothing was taken
                await quest_sources.mark_item_take(session, entry["id"], quest_sources.TAKE_NOT_TAKEN,
                                                   error=str(exc.detail))
            raise  # 502: outcome unknown — the ledger row stays `taking`, settled by the retry
    try:
        result = await _accept_and_notify(session, quest_id, character_id, source_item_id=int(item_id))
    except Exception:
        if entry is not None:
            try:
                await session.rollback()
            except Exception:
                pass
            await quest_sources.refund_item_take(session, entry, _give_item_to_bag)
        raise
    if entry is not None:
        await quest_sources.mark_item_take(session, entry["id"], quest_sources.TAKE_ACCEPTED,
                                           character_quest_id=result["character_quest_id"])
    return result


@router.get("/{location_id}/discoveries")
async def get_location_discoveries(
    location_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-223 D9 / D11: the «Вы замечаете…» block — {location_id, location_name, discoveries: [{quest,
    discovery_text}]} (`quest` = the quest card + source_type 'place'). [] when the character is elsewhere.
    404 «Локация не найдена». Private — owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    return await quest_sources.get_discoveries(session, character_id, location_id)


@router.post("/{location_id}/discoveries/{quest_id}/take")
async def take_location_discovery(
    location_id: int,
    quest_id: int,
    body: schemas.DiscoveryActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-223 D9: take a «находка» standing in its location (party quest: the leader there, members anywhere).
    No post needed. 404 «Находка не найдена» (not here / hidden / no such quest — one answer); every accept error
    unchanged. Response = the accept response."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    await check_not_locked_for_quest(session, character_id, lambda: _const_location(location_id))  # FEAT-248
    await _refresh_quests(session, character_id)
    entries = await quest_sources.visible_discoveries(session, character_id, location_id, include_dismissed=True,
                                                      quest_ids=[quest_id])
    if not entries:
        raise HTTPException(status_code=404, detail=quest_sources.MSG_DISCOVERY_NOT_FOUND)
    await _require_source_take(session, entries[0]["quest"], character_id, None, via=SOURCE_TAKE_VIA_PLACE)
    return await _accept_and_notify(session, quest_id, character_id)


@router.post("/{location_id}/discoveries/{quest_id}/dismiss")
async def dismiss_location_discovery(
    location_id: int,
    quest_id: int,
    body: schemas.DiscoveryActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-223 D10: «Пройти мимо» — hidden until the next arrival in the location. 200 {"detail": "Вы прошли
    мимо"} (idempotent); 404 «Находка не найдена» unless it is a discovery the character sees here now — the
    same answer as the take for «not here» / «hidden» / «no such quest» (D9 predicate). No busy check."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    await _refresh_quests(session, body.character_id)
    return await quest_sources.dismiss_discovery(session, body.character_id, location_id, quest_id)


# --------------------------------------------------------------------
# FEAT-224: GM offers — player side
# --------------------------------------------------------------------
@router.get("/quests/offers", response_model=schemas.QuestOffersView)
async def get_quest_offers(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-224 D6: the character's open GM offers (newest first) with the quest card, the GM's message and the
    signature «Летописец». Private — owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    return await quest_assign.list_offers(session, character_id)


@router.post("/quests/offers/{assignment_id}/accept")
async def accept_quest_offer(
    assignment_id: int,
    body: schemas.QuestOfferActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-224 D6: accept an own open offer — the normal accept (busy checks, party leader, requirements unless
    the GM chose to ignore them) without any board / note / place check. Response = the accept response
    {detail, character_quest_id, party}. 404 «Предложение не найдено» (foreign / unknown / closed — one text);
    409 «Задание больше недоступно»; accept errors unchanged (the offer stays open)."""
    character_id = body.character_id
    await verify_character_ownership(session, character_id, current_user.id)
    await check_not_activity_locked(session, character_id)
    offer = await quest_assign.open_offer(session, assignment_id, character_id)
    await _require_source_take(session, await crud.get_quest_by_id(session, offer["quest_id"]), character_id, None,
                               via=SOURCE_TAKE_VIA_GM)
    result = await _accept_and_notify(session, offer["quest_id"], character_id,
                                      bypass_requirements=offer["ignore_requirements"],
                                      assignment_id=offer["id"])
    await quest_assign.mark_accepted(session, offer["id"], result["character_quest_id"])
    return result


@router.post("/quests/offers/{assignment_id}/decline")
async def decline_quest_offer(
    assignment_id: int,
    body: schemas.QuestOfferActionRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-224 D6: «Отказаться» (also clears an unavailable offer). 404 «Предложение не найдено». No busy check."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    return await quest_assign.decline_offer(session, assignment_id, body.character_id)


@router.get("/quests/active", response_model=List[schemas.ActiveQuestRead])
async def get_active_quests(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Get player's active quests with progress.

    FEAT-171 review fix: quest log + objective progress is private — owner /
    admin only.
    """
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)  # FEAT-221: a timed-out quest moves to «Проваленные»
    await _retry_item_refunds(session, character_id)  # FEAT-223 D7: a note lost to a failed take comes back
    return await crud.get_active_quests(session, character_id)


@router.get("/quests/completed", response_model=schemas.CompletedQuestPage)
async def get_completed_quests(
    character_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(crud.HISTORY_PAGE_SIZE_DEFAULT, ge=1, le=crud.HISTORY_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-219 §3.5: completed quests history (newest first, one entry per completion) with the rewards
    really received (`reward_snapshot`). Private — owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    return await crud.get_completed_quests(session, character_id, page, page_size)


@router.get("/quests/failed", response_model=schemas.FailedQuestPage)
async def get_failed_quests(
    character_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(crud.HISTORY_PAGE_SIZE_DEFAULT, ge=1, le=crud.HISTORY_PAGE_SIZE_MAX),
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-221 «Проваленные»: failed quests (newest first) with the reason and the retake rule. Private —
    owner / staff."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    return await crud.get_failed_quests(session, character_id, page, page_size)


@router.get("/{location_id}/boards")
async def get_location_quest_boards(
    location_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-222 §3.3: the switched-on boards of the location for this character — {location_id, gate_open,
    boards: [{id, name, description, sort_order, locked, locked_reason, requirements, notes_count,
    ready_turn_ins}]}. Private (owner / staff), like `/npcs/{id}/quests`. 404 «Локация не найдена»."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    result = await crud.get_location_boards(session, location_id, character_id)
    await _record_hint_leads(current_user, character_id, location_id=location_id,
                             boards=result.get("boards") or [])  # FEAT-249 source 7: locked boards' conditions
    return result


@router.get("/boards/{board_id}/quests")
async def get_board_quests(
    board_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-222 §3.3: one board with its notes — {board, location_id, location_name, gate_open, quests}. Each
    quest = the NPC quest card + source_type / board_id / customer / notice (+ turn-in board / location).
    `quests` = [] without the «Изучить доску» gate or on a locked board. 404 «Доска не найдена»."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    result = await crud.get_board_quests(session, board_id, character_id)
    # FEAT-249 source 7: the shown notes + a locked board's own conditions (the «Нужно: …» the player read)
    await _record_hint_leads(current_user, character_id, location_id=result.get("location_id"),
                             cards=result.get("quests") or [], boards=[result.get("board") or {}])
    return result


@router.get("/boards/{board_id}/turn-ins", response_model=List[schemas.TurnInOffer])
async def get_board_turn_ins(
    board_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-222 §3.3: the character's active quests turned in at this board (ready or what is missing). No gate
    check here — `POST /quests/{id}/complete` with `board_id` checks it. 404 «Доска не найдена»."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)
    if await crud.get_active_board(session, board_id) is None:
        raise HTTPException(status_code=404, detail=crud.MSG_BOARD_NOT_FOUND)
    return (await crud.get_board_turn_in_offers(session, character_id, [board_id])).get(int(board_id), [])


@router.get("/npcs/{npc_id}/turn-ins", response_model=List[schemas.TurnInOffer])
async def get_npc_turn_ins(
    npc_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-219 §3.2: the character's active quests turned in at this NPC (ready or what is missing).
    No gate check here — the turn-in itself (`POST /quests/{id}/complete` with `npc_id`) checks it."""
    await visibility.require_private_access(session, character_id, current_user)
    await _refresh_quests(session, character_id)  # FEAT-221
    return await crud.get_npc_turn_in_offers(session, character_id, npc_id)


QUEST_REPUTATION_ATTEMPTS = 2       # FEAT-197 §3.4: one retry


async def _apply_quest_reputation(character_id: int, region_id: int, character_quest_id: int,
                                  delta: Optional[int]) -> bool:
    """FEAT-197 §3.4: POST /characters/internal/reputation/apply for a completed quest.

    Called AFTER the completion commit (no transaction across HTTP). The idempotency key
    `quest_reward:cq:{id}` makes the retry (and any later manual replay) safe. `delta` None = the
    action's default points. Network errors / 5xx are retried once; a failure is logged and never
    fails the completion. True when character-service answered 200.
    """
    payload = {
        "character_id": int(character_id),
        "region_id": int(region_id),
        "action": reputation_core.ACTION_QUEST,
        "idempotency_key": f"quest_reward:cq:{character_quest_id}",
    }
    if delta is not None:
        payload["delta"] = int(delta)
    for attempt in range(1, QUEST_REPUTATION_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/reputation/apply",
                    json=payload,
                    headers=_internal_token_headers(),
                )
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest reputation refused for character %s (cq %s, region %s): status %s",
                             character_id, character_quest_id, region_id, resp.status_code)
                return False
            logger.warning("Quest reputation attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest reputation attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # FEAT-200 (fix 9): the quest is already committed — never turn this into a 500
            logger.exception("Quest reputation failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest reputation NOT applied for character %s (cq %s, region %s) after %s attempts",
                 character_id, character_quest_id, region_id, QUEST_REPUTATION_ATTEMPTS)
    return False


QUEST_FAME_ATTEMPTS = 2             # FEAT-199 §3.7: one retry
QUEST_FAME_SOURCE = "quest"


async def _apply_quest_fame(character_id: int, character_quest_id: int, points: Optional[int]) -> bool:
    """FEAT-199 §3.7: POST /characters/internal/fame/apply for a completed quest.

    Called AFTER the completion commit, independent of the quest giver's region. The idempotency key
    `fame:quest:cq:{id}` makes the retry (and any later replay) safe. `points` None = character-service's
    default (`fame_quest_default`). Network errors / 5xx are retried once; a failure is logged and never
    fails the completion. True when character-service answered 200.
    """
    payload = {
        "character_id": int(character_id),
        "source": QUEST_FAME_SOURCE,
        "idempotency_key": f"fame:quest:cq:{character_quest_id}",
        "points": int(points) if points is not None else None,
        "ref_id": int(character_quest_id),
    }
    for attempt in range(1, QUEST_FAME_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/fame/apply",
                    json=payload,
                    headers=_internal_token_headers(),
                )
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest fame refused for character %s (cq %s): status %s",
                             character_id, character_quest_id, resp.status_code)
                return False
            logger.warning("Quest fame attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest fame attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # FEAT-200 (fix 9): the quest is already committed — never turn this into a 500
            logger.exception("Quest fame failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest fame NOT applied for character %s (cq %s) after %s attempts",
                 character_id, character_quest_id, QUEST_FAME_ATTEMPTS)
    return False


QUEST_SHADOW_ATTEMPTS = 2           # FEAT-228: one retry (same policy as fame)


async def _apply_quest_shadow(character_id: int, character_quest_id: int, points: int) -> bool:
    """FEAT-228: POST /characters/internal/infamy/apply — «тень» (`character_renown.infamy`) for a completed quest.

    Called AFTER the completion commit, independent of the quest giver's region (the shadow is one scale per
    character). The idempotency key `infamy:quest:cq:{id}` makes the retry (and any later replay) safe. `points`
    > 0 only (the caller skips 0). Network errors / 5xx are retried once; a failure is logged and never fails the
    completion. True when character-service answered 200.
    """
    payload = {
        "character_id": int(character_id),
        "points": int(points),
        "idempotency_key": f"infamy:quest:cq:{character_quest_id}",
        "ref_id": int(character_quest_id),
    }
    for attempt in range(1, QUEST_SHADOW_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/infamy/apply",
                    json=payload,
                    headers=_internal_token_headers(),
                )
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest shadow refused for character %s (cq %s): status %s",
                             character_id, character_quest_id, resp.status_code)
                return False
            logger.warning("Quest shadow attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest shadow attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # the quest is already committed — never turn this into a 500
            logger.exception("Quest shadow failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest shadow NOT applied for character %s (cq %s) after %s attempts",
                 character_id, character_quest_id, QUEST_SHADOW_ATTEMPTS)
    return False


QUEST_WANTED_ATTEMPTS = 2           # FEAT-271: one retry (same policy as fame / shadow)
QUEST_WANTED_PATH = "/characters/internal/law/quest-crime"


async def _apply_quest_wanted(character_id: int, character_quest_id: int, spec: dict) -> bool:
    """FEAT-271: POST /characters/internal/law/quest-crime — «розыск за концовку» for a completed quest.

    Called AFTER the completion commit with the reached ending's spec (``crud.ending_wanted``). The event key
    ``crime:quest:cq:{id}`` (+ the region in character-service) makes the retry and any replay a no-op. Network
    errors / 5xx are retried once; a failure is logged and never fails the completion. True on 200.
    """
    payload = {
        "character_id": int(character_id),
        "points": int(spec["points"]),
        "event_key": f"crime:quest:cq:{character_quest_id}",
    }
    if spec.get("region_id"):
        payload["region_id"] = int(spec["region_id"])
    else:
        payload["country_id"] = int(spec["country_id"])
    for attempt in range(1, QUEST_WANTED_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(f"{settings.CHARACTER_SERVICE_URL}{QUEST_WANTED_PATH}", json=payload,
                                         headers=_internal_token_headers())
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest wanted refused for character %s (cq %s): status %s",
                             character_id, character_quest_id, resp.status_code)
                return False
            logger.warning("Quest wanted attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest wanted attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # the quest is already committed — never turn this into a 500
            logger.exception("Quest wanted failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest wanted NOT applied for character %s (cq %s) after %s attempts",
                 character_id, character_quest_id, QUEST_WANTED_ATTEMPTS)
    return False


QUEST_TITLE_ATTEMPTS = 2            # FEAT-233: one retry (same policy as fame / shadow)
QUEST_TITLE_GRANT_PATH = "/characters/internal/titles/grant"


async def _apply_quest_title(character_id: int, character_quest_id: int, title_id: int) -> bool:
    """FEAT-233: POST /characters/internal/titles/grant — a title for a completed quest / the reached ending.

    Called AFTER the completion commit, once per title. character-service grants idempotently (a character who
    already holds the title — a retry, a replay, the same title from another quest — answers 200 «already had»),
    so the retry is safe. Network errors / 5xx are retried once; 4xx (title deleted since the save, unknown
    character) and any failure are logged and never fail the completion nor block the other rewards. True when
    character-service answered 200.
    """
    payload = {"character_id": int(character_id), "title_id": int(title_id)}
    for attempt in range(1, QUEST_TITLE_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{settings.CHARACTER_SERVICE_URL}{QUEST_TITLE_GRANT_PATH}",
                    json=payload,
                    headers=_internal_token_headers(),
                )
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest title %s refused for character %s (cq %s): status %s",
                             title_id, character_id, character_quest_id, resp.status_code)
                return False
            logger.warning("Quest title attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest title attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # the quest is already committed — never turn this into a 500
            logger.exception("Quest title failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest title %s NOT granted to character %s (cq %s) after %s attempts",
                 title_id, character_id, character_quest_id, QUEST_TITLE_ATTEMPTS)
    return False


QUEST_FACTION_ATTEMPTS = 2          # FEAT-205 §3.10: one retry


async def _apply_quest_faction(character_id: int, quest_id: int, character_quest_id: int,
                               rewards: Optional[list]) -> bool:
    """FEAT-205 §3.10: POST /characters/internal/factions/quest-completed for a completed quest.

    Called AFTER the completion commit, when the quest gives faction points or the character is in some
    faction (quest-condition ranks are re-checked even without points). character-service is idempotent by
    `faction:quest:cq:{cq_id}`, so the retry is safe. Network errors / 5xx are retried once; a failure is
    logged and never fails the completion. True when character-service answered 200.
    """
    payload = {
        "character_id": int(character_id),
        "quest_id": int(quest_id),
        "cq_id": int(character_quest_id),
        "rewards": [
            {"faction_id": int(r["faction_id"]), "points": int(r["points"])}
            for r in rewards or [] if isinstance(r, dict) and r.get("faction_id") and r.get("points")
        ],
    }
    for attempt in range(1, QUEST_FACTION_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.post(
                    f"{settings.CHARACTER_SERVICE_URL}/characters/internal/factions/quest-completed",
                    json=payload,
                    headers=_internal_token_headers(),
                )
            if resp.status_code == 200:
                return True
            if resp.status_code < 500:
                logger.error("Quest faction call refused for character %s (cq %s): status %s",
                             character_id, character_quest_id, resp.status_code)
                return False
            logger.warning("Quest faction attempt %s failed for cq %s: status %s",
                           attempt, character_quest_id, resp.status_code)
        except httpx.HTTPError as exc:
            logger.warning("Quest faction attempt %s failed for cq %s: %s", attempt, character_quest_id, exc)
        except Exception:  # the quest is already committed — never turn this into a 500
            logger.exception("Quest faction call failed unexpectedly for cq %s", character_quest_id)
            return False
    logger.error("Quest faction points NOT applied for character %s (cq %s) after %s attempts",
                 character_id, character_quest_id, QUEST_FACTION_ATTEMPTS)
    return False


QUEST_TAKE_TIMEOUT = 10.0
QUEST_GRANT_TIMEOUT = 5.0
MSG_REWARDS_PARTIAL = "Квест выполнен, но часть наград не выдана — повторите выдачу в журнале"


async def _shortage_message(session: AsyncSession, shortages: list) -> str:
    """«Не хватает предметов: Шкура волка (2 из 5), …» with item names from the shared table."""
    infos = await crud.get_item_infos(session, [s.get("item_id") for s in shortages])
    parts = []
    for s in shortages:
        item_id = int(s.get("item_id") or 0)
        name = infos.get(item_id, (None, None))[0] or f"предмет #{item_id}"
        parts.append(f"{name} ({int(s.get('held') or 0)} из {int(s.get('required') or 0)})")
    return "Не хватает предметов: " + ", ".join(parts)


async def _take_items_from_bag(session: AsyncSession, character_id: int, operation_key: str,
                               items: list, *, timeout: Optional[float] = None) -> bool:
    """FEAT-218: all-or-nothing take through inventory-service (exactly once per `operation_key` — a
    replay after a crash takes nothing again). Shortage -> 400 with the item names; any other failure
    -> 502 (nothing changed on our side, the player may simply retry). Returns True when inventory-service
    answered with a replay (the items were taken by an earlier call with this key)."""
    try:
        async with httpx.AsyncClient(timeout=timeout or QUEST_TAKE_TIMEOUT) as client:
            resp = await client.post(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{character_id}/items/take",
                json={"operation_key": operation_key, "items": items},
                headers=_internal_token_headers(),
            )
    except httpx.HTTPError as exc:
        logger.warning("Quest item take failed for character %s (%s): %s",
                       character_id, operation_key, type(exc).__name__)
        raise HTTPException(status_code=502, detail="Не удалось забрать предметы, попробуйте ещё раз")
    if resp.status_code == 200:
        try:
            return bool(resp.json().get("replayed"))
        except Exception:
            return False
    shortages = None
    if resp.status_code == 409:
        try:
            shortages = resp.json().get("shortages")
        except Exception:
            shortages = None
    if shortages:
        raise HTTPException(status_code=400, detail=await _shortage_message(session, shortages))
    logger.warning("Quest item take refused for character %s (%s): status %s",
                   character_id, operation_key, resp.status_code)
    raise HTTPException(status_code=502, detail="Не удалось забрать предметы, попробуйте ещё раз")


async def _refund_delivery(session: AsyncSession, character_id: int, delivery: dict) -> str:
    """FEAT-221 (QA #7): give back the items of a party hand-in whose objective another participant already
    completed. A `pending` reward-grant row of the deliverer's quest (own UUID operation key — exactly once),
    sent right away; a failed send stays retryable from the journal. Returns the 409 text."""
    await crud.create_reward_grants(session, delivery["character_quest_id"], character_id, delivery["quest_id"],
                                    [{"item_id": delivery["item_id"], "quantity": delivery["target_count"]}])
    await session.commit()
    grants = await crud.list_reward_grants(session, character_id, crud.REWARD_GRANT_RETRYABLE_STATUSES,
                                           character_quest_id=delivery["character_quest_id"])
    granted = await _deliver_reward_grants(session, character_id, grants)
    if grants and len(granted) == len(grants):
        return MSG_DELIVERY_REFUNDED
    return MSG_DELIVERY_REFUND_PENDING


async def _deliver_reward_grants(session: AsyncSession, character_id: int, grants: list) -> List[int]:
    """FEAT-218 R13: hand each grant row to inventory-service with `operation_key =
    "quest_reward:grant:{grant_key}"` (UUID of the row; exactly once even if we lose the answer or two
    retries race), then record
    the outcome: granted / failed (retryable) / failed_permanent (the item no longer exists). Commits.
    Returns the ids that are granted now. Never raises for a downstream failure."""
    granted: List[int] = []
    if not grants:
        return granted
    notices: List[str] = []
    async with httpx.AsyncClient(timeout=QUEST_GRANT_TIMEOUT) as client:
        for grant in grants:
            grant_id = int(grant["grant_id"])
            status, error = crud.REWARD_GRANT_FAILED, None
            # FEAT-277: a reward is a NEW copy (issued props / stolen parcels are not limited)
            is_reward = (grant.get("kind") or quest_courier.KIND_REWARD) == quest_courier.KIND_REWARD
            try:
                resp = await client.post(
                    f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{character_id}/items",
                    json={"item_id": int(grant["item_id"]), "quantity": int(grant["quantity"]),
                          "operation_key": crud.reward_grant_op_key(grant["grant_key"]),
                          "check_copies": is_reward},
                    headers=_internal_token_headers(),
                )
                exhausted = copies_limit.exhausted_info(resp) if is_reward else None
                if resp.status_code == 200:
                    status = crud.REWARD_GRANT_GRANTED
                elif exhausted is not None:
                    try:
                        async with copies_limit.savepoint(session):
                            notices.append(await _compensate_reward_grant(session, character_id, grant, exhausted))
                        status = copies_limit.REWARD_GRANT_COMPENSATED
                    except Exception as exc:  # noqa: BLE001 — stays retryable (same keys: never paid twice)
                        error = f"compensation: {type(exc).__name__}"
                elif resp.status_code == 404:
                    status, error = crud.REWARD_GRANT_FAILED_PERMANENT, "Предмет больше не существует"
                else:
                    error = f"HTTP {resp.status_code}"
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            if status in (crud.REWARD_GRANT_GRANTED, copies_limit.REWARD_GRANT_COMPENSATED):
                granted.append(grant_id)
            else:
                logger.warning("Quest reward grant %s for character %s failed: %s", grant_id, character_id, error)
            await crud.mark_reward_grant(session, grant_id, status, error)
    await session.commit()
    for notice in notices:
        await copies_limit.notify(session, character_id, notice)
    return granted


async def _compensate_reward_grant(session: AsyncSession, character_id: int, grant: dict, info: dict) -> str:
    """FEAT-277: the reward item is gone from the world — marks instead (the player's region treasury, op
    `quest_reward`, key per grant: a retry never pays twice). No commit — the caller commits with the status."""
    return await copies_limit.compensate(
        session, character_id, info, int(grant["quantity"]), op_type="quest_reward",
        location_id=await crud.get_character_location(session, character_id),
        idempotency_key=crud.reward_grant_op_key(grant["grant_key"]),
        metadata={"quest_id": grant.get("quest_id"), "grant_id": int(grant["grant_id"])})


@router.post("/quests/{quest_id}/complete", response_model=schemas.QuestCompleteResponse)
async def complete_quest(
    quest_id: int,
    body: schemas.QuestCompleteRequest,
    request: Request,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """
    Attempt to complete a quest. Checks all objectives are done (collect: live, from the bag).

    FEAT-218 flow: completable check -> XP multiplier -> collect items taken (all-or-nothing, key
    `crud.collect_take_key`) -> conditional completion + gold + XP + `pending` reward grants in one commit
    -> each grant delivered with its own operation key (failures stay retryable from the journal).

    FEAT-219: before the take — turn-in place (NPC mode: `npc_id` must be the resolved NPC, 409, + its
    npc_dialogue gate / tier, 403) and the reward choice (400 «Выберите награду» / stale id); the chosen
    option is added to the base gold / XP / items of the same commit, with `reward_snapshot`.
    """
    await verify_character_ownership(session, body.character_id, current_user.id)
    # FEAT-248: a prisoner hands in only quests whose hand-in place (or, journal turn-in, origin) is in their prison
    await check_not_locked_for_quest(session, body.character_id, lambda: _quest_turn_in_location_by_id(
        session, quest_id))

    # FEAT-221 §3.2.1: expiry + fail conditions first — a quest that fails now -> 409 with the reason
    own_failure = _own_failure(await _refresh_quests(session, body.character_id), body.character_id, quest_id)
    if own_failure is not None:
        raise HTTPException(status_code=409, detail=quest_failure.failure_detail(own_failure))

    # Check if quest is completable
    check = await crud.check_quest_completable(session, body.character_id, quest_id)
    if not check:
        failed = await crud.latest_quest_failure(session, body.character_id, quest_id)
        if failed is not None:  # FEAT-221: failed meanwhile (e.g. by the sweep) -> say why
            raise HTTPException(status_code=409, detail=quest_failure.failure_detail(failed))
        raise HTTPException(status_code=404, detail="Активный квест не найден")
    # FEAT-220 §3.2.3: a staged quest is turned in only on an ending stage (its objectives only)
    if not check.get("at_ending", True):
        stage_title = (check.get("stage") or {}).get("title") or crud.STAGE_FALLBACK_TITLE
        raise HTTPException(status_code=400, detail=crud.MSG_NOT_AT_ENDING.format(stage=stage_title))
    if not check.get("stored_completed", check["all_completed"]):
        raise HTTPException(status_code=400, detail="Не все задачи выполнены")
    ending_stage = check.get("stage")  # None = stageless
    expected_stage_id = check.get("stage_id") if check.get("has_stages") else None
    # The local bag pre-check is only a fast path while no take has been sent: after a take that was not
    # followed by a completion (crash / error after it) the bag is empty, and the replayable take decides.
    take_key = crud.collect_take_key(body.character_id, check["character_quest_id"], check.get("accepted_at"),
                                     expected_stage_id)
    if check.get("shortages") and not await crud.collect_take_started(session, take_key):
        raise HTTPException(status_code=400, detail=await _shortage_message(session, check["shortages"]))

    # Get quest for rewards
    quest = await crud.get_quest_by_id(session, quest_id)
    if not quest:
        raise HTTPException(status_code=404, detail="Квест не найден")

    cq_id = check["character_quest_id"]

    # FEAT-219 §3.2: NPC-mode quests are turned in only at their NPC (with an npc_dialogue intent there —
    # the gate also proves presence) — checked BEFORE the collect take, so a refused turn-in changes nothing.
    # An unavailable NPC (deleted / dead / not placed) falls back to the journal.
    turn_in = await crud.resolve_turn_in(session, quest)
    if turn_in["mode"] == schemas.QUEST_TURN_IN_NPC:
        if body.npc_id is None or int(body.npc_id) != int(turn_in["npc_id"]):
            raise HTTPException(status_code=409, detail=crud.turn_in_wrong_place_message(turn_in))
        await _require_npc_gate(session, body.character_id, int(turn_in["npc_id"]))
    elif turn_in["mode"] == schemas.QUEST_TURN_IN_BOARD:
        # FEAT-222 D8: at the quest's own (switched-on) board, standing there with the «Изучить доску» gate;
        # the board access is NOT re-checked (a taken quest never gets stuck). A switched-off / deleted board
        # resolves to the journal above.
        if body.board_id is None or int(body.board_id) != int(turn_in["board_id"]):
            raise HTTPException(status_code=409, detail=crud.turn_in_wrong_place_message(turn_in))
        await _require_board_gate(session, body.character_id, await crud.get_board(session, int(turn_in["board_id"])))
    # FEAT-219 §3.3: reward choice (0 or 2..6 variants, exactly one picked) — also before the take
    quest_options = (await crud.reward_options_by_quest(session, [quest_id])).get(int(quest_id), [])
    chosen_option = crud.pick_reward_option(quest_options, body.reward_option_id)
    total_currency = int(quest.reward_currency or 0) + int((chosen_option or {}).get("reward_currency") or 0)
    total_exp = int(quest.reward_exp or 0) + int((chosen_option or {}).get("reward_exp") or 0)
    reward_item_list = crud.merged_reward_items(quest.reward_items, chosen_option)
    # FEAT-220 §3.1: the ending bonus joins the same totals (one ledger op, one XP grant, same grants)
    ending = crud.ending_ref(ending_stage)
    if ending is not None:
        total_currency += int(ending_stage["reward_currency"] or 0)
        total_exp += int(ending_stage["reward_exp"] or 0)
        reward_item_list += crud.ending_bonus_items(ending_stage)

    # FEAT-168 #6: книга «опыт за задания» может увеличить награду — игроку
    # показываем фактически начисленный опыт, а не базовый. Множитель спрашиваем
    # ДО того, как заберём строку квеста под блокировку (FEAT-181): между
    # отметкой о сдаче и коммитом HTTP-запросов нет. Спрашиваем только у квестов,
    # которые вообще дают опыт (ревью #3).
    #
    # ОСОЗНАННЫЙ РАЗМЕН (ревью #4): выше уже были SELECT-ы (проверка владения,
    # проверка квеста), поэтому соединение БД удерживается на время этого запроса,
    # до 5 с. «Починить» это откатом сессии НЕЛЬЗЯ: откат протухает уже
    # загруженный квест, и обработчик падает с MissingGreenlet на чтении своих же
    # полей (см. запись про battle-pass в docs/ISSUES.md).
    xp_multiplier = None
    if total_exp > 0:
        xp_multiplier = await crud.get_character_xp_multiplier(
            body.character_id, crud.XP_SOURCE_QUEST,
        )

    # FEAT-221 §3.4.5: a party quest — membership sync, the leader rule, the other participants' refresh and
    # their XP multipliers, all before the reservation / take / claims (no HTTP inside the payout transaction)
    party = None
    run_id = check.get("party_run_id")
    if run_id is not None:
        party = await _prepare_party_turn_in(session, body.character_id, quest_id, cq_id, run_id, total_exp,
                                             xp_multiplier)

    # FEAT-227 §3.3: a world quest is reserved for this turn-in BEFORE the timed reservation and any item take
    # (a loser never loses his collected items); closed -> 409 «Вас опередили» (own rows fail), another turn-in
    # in flight -> 409. Every refusal after it gives the reservation back (a crash: the 120 s TTL).
    world = quest_world.is_world(quest)
    quest_title = getattr(quest, "title", None)
    if world:
        await quest_world.reserve_or_refuse(session, quest_id, cq_id, quest_notify.notify_failures)
    try:
        # FEAT-221 §3.1.1: a timed quest reserves its turn-in BEFORE any item take — started before the deadline,
        # it always finishes (the expiry skips a reserved row, the completion claim ignores the deadline); after
        # the deadline -> 409, nothing taken
        if check.get("deadline_at") is not None and not await crud.reserve_turn_in(session, cq_id):
            await session.rollback()
            await _refresh_quests(session, body.character_id)
            failed = await crud.latest_quest_failure(session, body.character_id, quest_id)
            if failed is not None:
                raise HTTPException(status_code=409, detail=quest_failure.failure_detail(failed))
            raise HTTPException(status_code=404, detail="Активный квест не найден")

        # FEAT-218 R5: the collected items are taken BEFORE the completion. Keyed per character quest: a
        # concurrent / repeated turn-in replays the same take (nothing taken twice), a shortage changes nothing.
        if check.get("collect_items"):
            await crud.mark_collect_take_started(session, take_key)
            # FEAT-220 review: the marker commit ended the read snapshot — re-check the stage on a fresh read
            # so a branch switch since the completable check takes nothing (the race window shrinks to the take)
            if expected_stage_id is not None:
                state = await crud.character_quest_state(session, cq_id)
                if state is None or state[0] != crud.QUEST_STATUS_ACTIVE:
                    await session.rollback()
                    raise HTTPException(status_code=404, detail="Активный квест не найден")
                if state[1] is None or int(state[1]) != int(expected_stage_id):
                    await session.rollback()
                    raise HTTPException(status_code=409, detail=crud.MSG_QUEST_CHANGED)
            await _take_items_from_bag(session, body.character_id, take_key, check["collect_items"])

        if party is not None:
            return await _finish_party_turn_in(
                session, body.character_id, quest, quest_id, cq_id, expected_stage_id, party,
                total_currency, total_exp, reward_item_list, chosen_option, ending, ending_stage)

        # FEAT-181: conditional completion FIRST (status 'active' -> 'completed'); a
        # concurrent second completion finds no active row and gets nothing. The gold
        # posting (idempotency key per character quest) and the XP go into the same
        # transaction and are committed together.
        # FEAT-220: the claim also pins the stage — a branch switch racing the turn-in -> 409, nothing paid
        if not await crud.complete_quest_record(session, cq_id, expected_stage_id):
            await session.rollback()
            state = await crud.character_quest_state(session, cq_id) if expected_stage_id is not None else None
            await session.rollback()
            if expected_stage_id is not None and state is not None and state[0] == crud.QUEST_STATUS_ACTIVE:
                raise HTTPException(status_code=409, detail=crud.MSG_QUEST_CHANGED)
            raise HTTPException(status_code=404, detail="Активный квест не найден")
        if expected_stage_id is not None:
            await quest_stages.close_path(session, cq_id)
        # FEAT-227: THE world claim — in the payout transaction; somebody closed it first -> nothing paid
        if world and not await quest_world.close_turn_in(
                session, quest_id=quest_id, quest_title=quest_title, character_id=body.character_id, cq_id=cq_id,
                run_id=None, ending=ending, participant_ids=[body.character_id]):
            await _lost_world_race(session, cq_id)

        # Award currency: treasury of the quest giver's region (else the player's) -> character
        # (FEAT-219: base + chosen option in ONE ledger operation under the same key)
        new_balance = None
        if total_currency > 0:
            reward_location = await _quest_reward_location(
                session, quest, await crud.row_anchor_location(session, cq_id, quest))  # FEAT-223 D15
            if reward_location is None:
                reward_location = await crud.get_character_location(session, body.character_id)
            try:
                new_balance = await crud.pay_character(
                    session, body.character_id, total_currency,
                    op_type="quest_reward", location_id=reward_location,
                    metadata={"quest_id": quest_id, "character_quest_id": cq_id},
                    idempotency_key=f"quest_reward:cq:{cq_id}",
                )
            except econ_ledger.DuplicateOperation:
                await session.rollback()
                raise HTTPException(status_code=409, detail="Награда за этот квест уже получена")

        # FEAT-197: region of the quest giver for the reputation (resolved like the gold, plain reads here;
        # the HTTP call itself happens after the commit)
        rep_region_id = None
        rep_delta = crud.ending_reputation(quest, ending_stage)  # FEAT-227: the ending's value replaces the quest's
        fame_points = crud.ending_fame(quest, ending_stage)
        shadow_points = crud.ending_shadow(quest, ending_stage)  # FEAT-228 (same override rule)
        # FEAT-233: the quest's title + the reached ending's (in addition), names as of now for the snapshot
        titles = await crud.reward_titles(session, crud.ending_title_ids(quest, ending_stage))
        wanted_spec = crud.ending_wanted(ending_stage)  # FEAT-271: «розыск за концовку»
        wanted_view = await crud.wanted_read(session, wanted_spec)
        if rep_delta != 0:
            rep_region_id = await reputation_read.quest_reward_region(
                session, quest.npc_id, body.character_id, board_id=getattr(quest, "board_id", None),
                anchor=quest_anchor.anchor_ref(
                    quest, row_anchor_location_id=await crud.row_anchor_location(session, cq_id, quest)))  # FEAT-223

        # FEAT-218 R13: reward items (base + chosen option) are recorded as `pending` grants in the same commit
        has_reward_items = bool(reward_item_list)
        if has_reward_items:
            await crud.create_reward_grants(session, cq_id, body.character_id, quest_id, reward_item_list)
        # FEAT-219 §3.3: the choice + what was really given, same commit (the history reads the snapshot)
        awarded_exp = crud.multiply_xp(total_exp, xp_multiplier) if total_exp > 0 else total_exp
        await crud.save_reward_choice(
            session, cq_id, int(chosen_option["id"]) if chosen_option else None,
            crud.build_reward_snapshot(total_currency, awarded_exp, reward_item_list, chosen_option, ending,
                                       shadow=shadow_points, titles=titles, wanted=wanted_view))
        # FEAT-252: «судьба жителя» — once per world, same commit (SAVEPOINT: never breaks the turn-in)
        fate_keys = await npc_fates.record(session, quest, ending_stage, cq_id, body.character_id)
        # Award experience (add_experience commits — together with the completion, the gold, the grants and
        # the snapshot; the XP-book multiplier applies to base + option)
        if total_exp > 0:
            awarded_exp = await crud.add_experience(
                session, body.character_id, total_exp,
                xp_multiplier=xp_multiplier,
            )
        await session.commit()

        if world:  # FEAT-227: everybody else still holding it — «Вас опередили»; open GM offers revoked
            await _after_world_close(session, quest_id)
        await npc_fates.after_turn_in(session, fate_keys)  # FEAT-252: auto fates applied, staff alerted
        pending_rewards = await _after_quest_completion(
            session, body.character_id, quest, quest_id, cq_id, total_currency, has_reward_items, rep_region_id,
            reputation_delta=rep_delta, fame_points=fame_points, shadow_points=shadow_points,
            title_ids=[t["id"] for t in titles], wanted_spec=wanted_spec)

        return {
            "success": True,
            "message": MSG_REWARDS_PARTIAL if pending_rewards else "Квест выполнен! Награды получены.",
            "reward_currency": total_currency,
            "reward_exp": awarded_exp,
            "reward_items": await crud.enrich_reward_items(session, reward_item_list) if reward_item_list else None,
            "new_balance": new_balance,
            "pending_rewards": pending_rewards,
            "chosen_option": chosen_option,
            "ending": ending,  # FEAT-220
            "reward_shadow": shadow_points,  # FEAT-228
            "reward_titles": titles,  # FEAT-233
            "reward_wanted": wanted_view,  # FEAT-271
        }

    except HTTPException:
        if world:
            await quest_world.release(session, quest_id, cq_id)
        raise


async def _lost_world_race(session: AsyncSession, cq_id: int) -> None:
    """FEAT-227: the world claim failed inside the payout transaction — nothing is paid (rollback); the caller's
    row (party: the run) fails with «Вас опередили» (committed, notified). Always raises 409."""
    await session.rollback()
    failures = await quest_world.fail_own_rows(session, cq_id)
    await session.commit()
    await quest_notify.notify_failures(failures)
    raise HTTPException(status_code=409, detail=quest_world.MSG_BEATEN)


async def _after_world_close(session: AsyncSession, quest_id: int) -> None:
    """FEAT-227: after the winner's commit — the other holders fail «Вас опередили», open offers revoked. Never
    fails the turn-in (the sweep's safety net finishes the job)."""
    try:
        failures = await quest_world.after_close(session, quest_id)
    except Exception:
        logger.exception("World quest %s: the other holders could not be failed now (the sweep will)", quest_id)
        try:
            await session.rollback()
        except Exception:
            pass
        return
    await quest_notify.notify_failures(failures)
    await world_alerts.notify_after(session)  # FEAT-231: admins / moderators learn about the closure


_FROM_QUEST = object()  # FEAT-227: «take the value from the quest» (an ending value may be None = default)


async def _after_quest_completion(session: AsyncSession, character_id: int, quest, quest_id: int, cq_id: int,
                                  total_currency: int, has_reward_items: bool,
                                  rep_region_id: Optional[int], *, reputation_delta=_FROM_QUEST,
                                  fame_points=_FROM_QUEST, shadow_points=_FROM_QUEST,
                                  title_ids=_FROM_QUEST, wanted_spec: Optional[dict] = None) -> list:
    """Everything a completed quest does AFTER its commit (no transaction across HTTP; nothing here fails the
    completion): reward items, reputation, fame, faction points, cumulative stats, `complete_quest` progress,
    «Доступно новое задание». Returns the reward grants still open (retry from the journal)."""
    # Award items via inventory-service (after the commit: no transaction across HTTP), exactly once
    # per grant; a failure stays pending/failed and is retried from the journal
    pending_rewards = []
    if has_reward_items:
        open_grants = await crud.list_reward_grants(
            session, character_id, crud.REWARD_GRANT_RETRYABLE_STATUSES, character_quest_id=cq_id)
        await _deliver_reward_grants(session, character_id, open_grants)
        pending_rewards = await crud.list_reward_grants(
            session, character_id, crud.REWARD_GRANT_OPEN_STATUSES, character_quest_id=cq_id)

    # FEAT-227 §3.7: the ending's reputation / fame replace the quest's (resolved by the caller)
    if reputation_delta is _FROM_QUEST:
        reputation_delta = quest.reputation_reward
    if fame_points is _FROM_QUEST:
        fame_points = quest.fame_reward
    if shadow_points is _FROM_QUEST:  # FEAT-228
        shadow_points = crud.ending_shadow(quest, None)
    if title_ids is _FROM_QUEST:  # FEAT-233
        title_ids = crud.ending_title_ids(quest, None)
    # FEAT-197: reputation in the quest giver's region (after the commit; never fails the completion)
    if rep_region_id:
        await _apply_quest_reputation(character_id, rep_region_id, cq_id, reputation_delta)

    # FEAT-199: fame for the quest (after the commit, any region; 0 = none, NULL = the default)
    if fame_points != 0:
        await _apply_quest_fame(character_id, cq_id, fame_points)

    # FEAT-228: «тень» for the quest / the reached ending (after the commit, any region; 0 / NULL = none)
    if shadow_points:
        await _apply_quest_shadow(character_id, cq_id, int(shadow_points))

    # FEAT-233: titles for the quest / the reached ending (after the commit; idempotent in character-service; a
    # failure is logged and never blocks the rewards below)
    for title_id in title_ids or []:
        await _apply_quest_title(character_id, cq_id, int(title_id))

    # FEAT-271: «розыск за концовку» (after the commit; idempotent per character quest in character-service)
    if wanted_spec:
        await _apply_quest_wanted(character_id, cq_id, wanted_spec)

    # FEAT-205: faction points + rank re-check (after the commit; never fails the completion)
    try:
        faction_call = bool(quest.faction_points_rewards) or await faction_read.in_any_faction(
            session, character_id)
    except Exception:  # pragma: no cover - in_any_faction already swallows SQL errors
        logger.exception("Faction membership read failed for cq %s", cq_id)
        faction_call = True
    if faction_call:
        await _apply_quest_faction(character_id, quest_id, cq_id, quest.faction_points_rewards)

    # Track cumulative stats: quests_completed + gold earned from quest
    quest_increments = {"quests_completed": 1}
    if total_currency > 0:
        quest_increments["total_gold_earned"] = total_currency
    await _track_cumulative_stats(character_id, quest_increments)

    # Quest auto-progress: complete_quest (for quest chain objectives)
    await _auto_progress_quest(session, character_id, "complete_quest", 1, quest_id)
    # FEAT-219 §3.5: «Доступно новое задание» for quests this (first) completion unlocked (errors swallowed)
    await quest_notify.notify_unlocks(character_id, quest_id)
    return pending_rewards


MSG_PARTY_TURN_IN_NOT_LEADER = "Групповое задание сдаёт лидер отряда"
MSG_PARTY_ALREADY_TURNED_IN = "Задание уже сдано"


async def _active_run_participants(session: AsyncSession, run_id: int) -> List[tuple]:
    """[(cq_id, character_id)] of the run's active rows, ascending."""
    rows = (await session.execute(
        text("SELECT id, character_id FROM character_quests WHERE party_run_id = :run AND status = 'active' "
             "ORDER BY id"), {"run": int(run_id)})).fetchall()
    return [(int(r[0]), int(r[1])) for r in rows]


async def _prepare_party_turn_in(session: AsyncSession, character_id: int, quest_id: int, cq_id: int,
                                 run_id: int, total_exp: int, own_multiplier: Optional[float]) -> dict:
    """FEAT-221 §3.4.5 checks of a party turn-in (before any claim): the run is synced with the party (a caller
    who left -> 409 with the reason), the caller must be the party's current leader — or any active participant
    when the current leader is not one (decision 14) — else 403; the other participants are refreshed (expiry /
    fail conditions: who fails now simply drops out) and their XP-book multipliers are fetched (no HTTP inside
    the payout transaction). Returns {run_id, multipliers}."""
    now = crud._utcnow()
    failures = await quest_party.sync_run(session, run_id, now)
    if failures:
        await session.commit()
        await quest_notify.notify_failures(failures)
        own = _own_failure(failures, character_id, quest_id)
        if own is not None:
            raise HTTPException(status_code=409, detail=quest_failure.failure_detail(own))
    run = await quest_party.run_info(session, run_id)
    if run is None or run["status"] != quest_party.RUN_ACTIVE:
        raise HTTPException(status_code=409, detail=MSG_PARTY_ALREADY_TURNED_IN)
    participants = await _active_run_participants(session, run_id)
    active_ids = [c for _cq, c in participants]
    holder = await quest_party.turn_in_holder(session, run, active_ids)
    if not quest_party.may_turn_in(holder, character_id, active_ids):
        raise HTTPException(status_code=403, detail=MSG_PARTY_TURN_IN_NOT_LEADER)
    for other in active_ids:
        if other != int(character_id):
            await _refresh_quests(session, other)
    multipliers = {int(character_id): own_multiplier}
    if total_exp > 0:
        for _cq, other in await _active_run_participants(session, run_id):
            if other not in multipliers:
                multipliers[other] = await crud.get_character_xp_multiplier(other, crud.XP_SOURCE_QUEST)
    return {"run_id": int(run_id), "multipliers": multipliers}


async def _finish_party_turn_in(session: AsyncSession, character_id: int, quest, quest_id: int, cq_id: int,
                                expected_stage_id, party: dict, total_currency: int, total_exp: int,
                                reward_item_list: list, chosen_option, ending, ending_stage=None) -> dict:
    """FEAT-221 §3.4.5: the payout of a party run — ONE claim of the run (`active -> completed`; a concurrent
    turn-in by another participant -> 409 «Задание уже сдано»), the caller's completion claim (+ the stage pin),
    then every other still active participant row; each completed participant gets the FULL reward (decision
    17): gold (ledger key `quest_reward:cq:{his cq}`), XP (his own XP-book multiplier, no commit), reward grants,
    `reward_snapshot` — all in ONE commit. After it: grants / reputation / fame / faction / stats / chain
    progress per participant, «Отряд сдал задание» to the others."""
    run_id = party["run_id"]
    now = crud._utcnow()
    claim = await session.execute(
        text("UPDATE quest_party_runs SET status = :done, closed_at = :now WHERE id = :run AND status = :active"),
        {"done": quest_party.RUN_COMPLETED, "now": now, "run": run_id, "active": quest_party.RUN_ACTIVE})
    if not claim.rowcount:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_PARTY_ALREADY_TURNED_IN)
    if not await crud.complete_quest_record(session, cq_id, expected_stage_id):
        await session.rollback()
        state = await crud.character_quest_state(session, cq_id) if expected_stage_id is not None else None
        await session.rollback()
        if expected_stage_id is not None and state is not None and state[0] == crud.QUEST_STATUS_ACTIVE:
            raise HTTPException(status_code=409, detail=crud.MSG_QUEST_CHANGED)
        raise HTTPException(status_code=404, detail="Активный квест не найден")
    completed = [(int(cq_id), int(character_id))]
    for other_cq, other_char in await _active_run_participants(session, run_id):
        if other_cq != int(cq_id) and await crud.complete_quest_record(session, other_cq, expected_stage_id):
            completed.append((other_cq, other_char))
    # FEAT-227: THE world claim for the whole run (winner = the run), in the payout transaction
    world = quest_world.is_world(quest)
    if world and not await quest_world.close_turn_in(
            session, quest_id=quest_id, quest_title=getattr(quest, "title", None), character_id=character_id, cq_id=cq_id,
            run_id=run_id, ending=ending, participant_ids=[c for _cq, c in completed]):
        await _lost_world_race(session, cq_id)
    rep_delta = crud.ending_reputation(quest, ending_stage)  # FEAT-227: the ending's value replaces the quest's
    fame_points = crud.ending_fame(quest, ending_stage)
    shadow_points = crud.ending_shadow(quest, ending_stage)  # FEAT-228
    titles = await crud.reward_titles(session, crud.ending_title_ids(quest, ending_stage))  # FEAT-233 (everyone)
    wanted_spec = crud.ending_wanted(ending_stage)  # FEAT-271 (everyone)
    wanted_view = await crud.wanted_read(session, wanted_spec)

    row_anchor = await crud.row_anchor_location(session, cq_id, quest)  # FEAT-223 D15 (the leader's, on every row)
    reward_location = await _quest_reward_location(session, quest, row_anchor)
    payouts = []
    for p_cq, p_char in completed:
        if expected_stage_id is not None:
            await quest_stages.close_path(session, p_cq)
        new_balance = None
        if total_currency > 0:
            location = reward_location if reward_location is not None else \
                await crud.get_character_location(session, p_char)
            try:
                new_balance = await crud.pay_character(
                    session, p_char, total_currency, op_type="quest_reward", location_id=location,
                    metadata={"quest_id": quest_id, "character_quest_id": p_cq, "party_run_id": run_id},
                    idempotency_key=f"quest_reward:cq:{p_cq}",
                )
            except econ_ledger.DuplicateOperation:
                await session.rollback()
                raise HTTPException(status_code=409, detail="Награда за этот квест уже получена")
        rep_region_id = None
        if rep_delta != 0:
            rep_region_id = await reputation_read.quest_reward_region(
                session, quest.npc_id, p_char, board_id=getattr(quest, "board_id", None),
                anchor=quest_anchor.anchor_ref(quest, row_anchor_location_id=row_anchor))
        if reward_item_list:
            await crud.create_reward_grants(session, p_cq, p_char, quest_id, reward_item_list)
        multiplier = party["multipliers"].get(p_char)
        awarded_exp = crud.multiply_xp(total_exp, multiplier) if total_exp > 0 else total_exp
        await crud.save_reward_choice(
            session, p_cq, int(chosen_option["id"]) if chosen_option else None,
            crud.build_reward_snapshot(total_currency, awarded_exp, reward_item_list, chosen_option, ending,
                                       shadow=shadow_points, titles=titles, wanted=wanted_view))
        if total_exp > 0:
            awarded_exp = await crud.add_experience(session, p_char, total_exp, xp_multiplier=multiplier,
                                                    commit=False)
        payouts.append({"cq_id": p_cq, "character_id": p_char, "new_balance": new_balance,
                        "rep_region_id": rep_region_id, "reward_exp": awarded_exp})
    # FEAT-252: «судьба жителя» — once per world, the leader as the winner (SAVEPOINT: never breaks the turn-in)
    fate_keys = await npc_fates.record(session, quest, ending_stage, cq_id, character_id,
                                       participant_ids=[p["character_id"] for p in payouts])
    await session.commit()

    if world:  # FEAT-227: the other holders lost the race
        await _after_world_close(session, quest_id)
    await npc_fates.after_turn_in(session, fate_keys)  # FEAT-252
    names = await crud._character_names(session, [p["character_id"] for p in payouts])
    own_pending: list = []
    for p in payouts:
        pending = await _after_quest_completion(
            session, p["character_id"], quest, quest_id, p["cq_id"], total_currency, bool(reward_item_list),
            p["rep_region_id"], reputation_delta=rep_delta, fame_points=fame_points, shadow_points=shadow_points,
            title_ids=[t["id"] for t in titles], wanted_spec=wanted_spec)
        if p["character_id"] == int(character_id):
            own_pending = pending
    party_rewards = [{"character_id": p["character_id"], "name": names.get(p["character_id"]),
                      "reward_currency": total_currency, "reward_exp": p["reward_exp"]} for p in payouts]
    await quest_notify.notify_party_completed(
        quest_id, quest.title, [r for r in party_rewards if r["character_id"] != int(character_id)])
    own = next(p for p in payouts if p["character_id"] == int(character_id))
    return {
        "success": True,
        "message": MSG_REWARDS_PARTIAL if own_pending else "Квест выполнен! Награды получены.",
        "reward_currency": total_currency,
        "reward_exp": own["reward_exp"],
        "reward_items": await crud.enrich_reward_items(session, reward_item_list) if reward_item_list else None,
        "new_balance": own["new_balance"],
        "pending_rewards": own_pending,
        "chosen_option": chosen_option,
        "ending": ending,
        "party_rewards": party_rewards,
        "reward_shadow": shadow_points,  # FEAT-228
        "reward_titles": titles,  # FEAT-233
        "reward_wanted": wanted_view,  # FEAT-271
    }


@router.get("/quests/rewards/pending", response_model=List[schemas.RewardGrantRead])
async def get_pending_quest_rewards(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-218 R13: quest reward items not delivered yet (pending / failed / failed_permanent). Private."""
    await visibility.require_private_access(session, character_id, current_user)
    return await crud.list_reward_grants(session, character_id)


@router.post("/quests/rewards/retry", response_model=schemas.RewardRetryResponse)
async def retry_quest_rewards(
    body: schemas.RewardRetryRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-218 R13: re-send every pending / failed reward item. The same operation key per grant ->
    no duplicates, even with concurrent retries; items that no longer exist stay `failed_permanent`."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    await check_not_activity_locked(session, body.character_id)
    grants = await crud.list_reward_grants(session, body.character_id, crud.REWARD_GRANT_RETRYABLE_STATUSES)
    granted = await _deliver_reward_grants(session, body.character_id, grants)
    return {"granted": granted, "still_pending": await crud.list_reward_grants(session, body.character_id)}


@router.post("/quests/rewards/{grant_id}/dismiss", response_model=schemas.RewardDismissResponse)
async def dismiss_quest_reward(
    grant_id: int,
    body: schemas.RewardRetryRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """FEAT-218: hide a reward that can never be delivered (`failed_permanent` — the item no longer exists)
    from the journal banner. Owner only; a still deliverable grant (pending / failed) -> 409."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    await crud.dismiss_reward_grant(session, body.character_id, grant_id)
    return {"grant_id": grant_id, "status": crud.REWARD_GRANT_DISMISSED}


MSG_PARTY_QUEST_LEFT = "Вы вышли из группового задания"


@router.post("/quests/{quest_id}/abandon")
async def abandon_quest(
    quest_id: int,
    body: schemas.QuestAbandonRequest,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Abandon an active quest.

    FEAT-221 decision 8: a quest with a time limit / cooldown / final failure / fail conditions is FAILED
    instead (reason 'abandoned', the cooldown applies) -> `failed: true`; other quests are abandoned as before.
    A quest that already failed (deadline passed) -> `failed: true` with that reason."""
    await verify_character_ownership(session, body.character_id, current_user.id)
    own_failure = _own_failure(await _refresh_quests(session, body.character_id), body.character_id, quest_id)
    if own_failure is not None:  # FEAT-242: a quiet expiry is not a failure
        return {"detail": quest_failure.failure_detail(own_failure),
                "failed": own_failure.get("reason") != quest_failure.REASON_EXPIRED}
    outcome: dict = {}
    abandoned = await crud.abandon_quest(session, body.character_id, quest_id, outcome)
    if not abandoned:
        raise HTTPException(status_code=404, detail="Активный квест не найден")
    await quest_escort.reconcile_character(session, body.character_id)  # FEAT-253: the NPC goes home
    if outcome.get("party"):  # FEAT-221 decision 18: only this participant leaves the run, no cooldown
        return {"detail": MSG_PARTY_QUEST_LEFT, "failed": True}
    if outcome.get("failed"):
        # FEAT-229: abandoning a courier quest = theft — the claimed penalty / stolen parcels are settled now
        failures = outcome.get("failures") or []
        await quest_courier.settle_failures(failures)
        detail = quest_failure.MSG_ABANDON_FAILED
        sentence = next((quest_courier.failure_sentence(f.get("penalty")) for f in failures if f.get("penalty")), None)
        if sentence:
            detail = f"{detail}. {sentence}"
        return {"detail": detail, "failed": True}
    return {"detail": "Квест отменён", "failed": False}


# NOTE (FEAT-169): `POST /quests/progress/update` moved to
# `POST /quests/internal/progress/update` and is now gated by
# `verify_internal_token`. The handler lives next to that dependency further
# down this file (the dependency is defined below this point).


# --------------------------------------------------------------------
# Internal: quest completion check (for perk evaluator)
# --------------------------------------------------------------------
@router.get(
    "/quests/internal/check-completed",
    dependencies=[Depends(verify_internal_token)],
)
async def check_quest_completed_internal(
    character_id: int,
    quest_id: int,
    session: AsyncSession = Depends(get_db),
):
    """
    Internal endpoint (service-to-service, FEAT-170: `X-Internal-Token`).
    Returns whether a character has completed a specific quest.

    Caller: character-attributes-service `perk_evaluator._fetch_quest_completed`.
    """
    result = await session.execute(
        text(
            "SELECT id FROM character_quests "
            "WHERE character_id = :cid AND quest_id = :qid AND status = 'completed' "
            "LIMIT 1"
        ),
        {"cid": character_id, "qid": quest_id},
    )
    row = result.fetchone()
    return {"completed": row is not None}


@router.get(
    "/quests/internal/completed-count",
    dependencies=[Depends(verify_internal_token)],
)
async def get_completed_quest_count_internal(
    character_id: int,
    session: AsyncSession = Depends(get_db),
):
    """
    Internal endpoint (service-to-service, FEAT-170: `X-Internal-Token`).
    Returns the count of completed quests for a character.

    No caller today — gated, not deleted (FEAT-170 §3.9).
    """
    result = await session.execute(
        text(
            "SELECT COUNT(*) FROM character_quests "
            "WHERE character_id = :cid AND status = 'completed'"
        ),
        {"cid": character_id},
    )
    count = result.scalar() or 0
    return {"count": count}


# --------------------------------------------------------------------
# Internal: auto-progress quest objectives (service-to-service)
# --------------------------------------------------------------------
@router.post(
    "/quests/internal/auto-progress",
    dependencies=[Depends(verify_internal_token)],
)
async def auto_progress_quests_internal(
    body: schemas.QuestAutoProgressRequest,
    session: AsyncSession = Depends(get_db),
):
    """
    Internal endpoint (FEAT-170: `X-Internal-Token`). Called by other services
    when game events happen. Automatically finds and updates matching quest
    objectives for the character; completing an objective pays the reward.

    Single-event route, kept for compatibility; battle-service and character-service use the batch
    route below. `collect` / `deliver` / `custom` events are ignored (FEAT-218).
    """
    transitions: list = []  # FEAT-221: failures of a party sync inside the engine (kind 'failed')
    updated = await crud.auto_progress_quests(
        session,
        character_id=body.character_id,
        event_type=body.event_type,
        increment=body.increment,
        target_id=body.target_id,
        meta=body.meta,
        transitions_out=transitions,
    )
    failures = [t for t in transitions if t.get("kind") == crud.TRANSITION_KIND_FAILED]
    if failures:
        await quest_notify.notify_failures(failures)
    return {"updated_objectives": updated}


@router.post(
    "/quests/internal/auto-progress/batch",
    response_model=schemas.QuestProgressBatchResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def auto_progress_quests_batch_internal(
    body: schemas.QuestProgressBatchRequest,
    background_tasks: BackgroundTasks,
    session: AsyncSession = Depends(get_db),
):
    """FEAT-218: many quest events (1..500) in one transaction (`X-Internal-Token`).

    Callers: battle-service (`source_key = "battle:{id}"` — a replayed battle end counts nothing twice),
    character-service location hook (`visit_location`, no key) and caravan / cargo events, inventory-service
    (`craft_item`), dungeon-service (`complete_dungeon`). A repeated batch `source_key` -> `duplicate: true`;
    FEAT-219: an event with its own `source_key` seen before is skipped (`skipped` counts them).
    Quest notifications go out after the commit (background task).
    """
    transitions: list = []
    arrivals: list = []  # FEAT-223 D10 / D11: (character_id, location_id) of visit_location events
    result = await crud.process_quest_event_batch(session, body.source_key, body.events, transitions, arrivals)
    if arrivals:  # FEAT-253: a leader reached the escort destination with the NPC (committed inside)
        try:
            transitions.extend(await quest_escort.on_arrivals(session, arrivals))
        except Exception:
            logger.exception("FEAT-253: escort arrival check failed (the sweep retries)")
            await session.rollback()
    if transitions:
        background_tasks.add_task(quest_notify.notify_transitions, transitions)
    if arrivals:
        background_tasks.add_task(quest_notify.notify_discoveries, arrivals)
    return result


@router.post(
    "/quests/internal/world/unique-mob-sync",
    response_model=schemas.UniqueMobSyncResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def unique_mob_sync_internal(
    body: schemas.UniqueMobSyncRequest,
    session: AsyncSession = Depends(get_db),
):
    """FEAT-227: character-service nudge after a unique mob died / was reset (`X-Internal-Token`). Only the death
    id travels — the row is read from the shared DB (truth). Idempotent: `processed` False = already handled
    (or no such row). A fresh death fails the non-killers standing before that kill («Цель уничтожена
    другими») and closes the open world quests nobody can finish any more; the failures are notified."""
    processed, failures = await quest_world.sync_unique_death(session, body.death_id)
    await quest_notify.notify_failures(failures)
    if processed:
        await world_alerts.notify_after(session)  # FEAT-231: the death (and a target_gone closure) to the staff
    return {"ok": True, "processed": processed}


# --------------------------------------------------------------------
# ARCHIVE (Lore Wiki)
# --------------------------------------------------------------------
archive_router = APIRouter(prefix="/archive")


@archive_router.get("/articles", response_model=schemas.ArchiveSearchResult)
async def list_articles(
    category_slug: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
    session: AsyncSession = Depends(get_db),
):
    """List articles with optional category/search filters and pagination."""
    articles, total = await crud.get_articles(session, category_slug=category_slug, search=search, page=page, per_page=per_page)
    return {"articles": articles, "total": total}


@archive_router.get("/articles/preview/{slug}", response_model=schemas.ArchiveArticlePreview)
async def get_article_preview(slug: str, session: AsyncSession = Depends(get_db)):
    """Get minimal article data for hover preview tooltip."""
    return await crud.get_article_preview(session, slug)


@archive_router.get("/articles/{slug}", response_model=schemas.ArchiveArticleRead)
async def get_article_by_slug(slug: str, session: AsyncSession = Depends(get_db)):
    """Get full article by slug."""
    return await crud.get_article_by_slug(session, slug)


@archive_router.get("/categories", response_model=List[schemas.ArchiveCategoryWithCount])
async def list_categories(session: AsyncSession = Depends(get_db)):
    """List all categories with article counts."""
    return await crud.get_all_categories(session)


@archive_router.get("/featured", response_model=List[schemas.ArchiveArticleListItem])
async def get_featured_articles(session: AsyncSession = Depends(get_db)):
    """Get featured articles."""
    return await crud.get_featured_articles(session)


@archive_router.post("/articles/create", response_model=schemas.ArchiveArticleRead)
async def create_article(
    body: schemas.ArchiveArticleCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:create")),
):
    """Create a new archive article."""
    return await crud.create_article(session, body, user_id=current_user.id)


@archive_router.put("/articles/{id}/update", response_model=schemas.ArchiveArticleRead)
async def update_article(
    id: int,
    body: schemas.ArchiveArticleUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:update")),
):
    """Update an existing archive article."""
    return await crud.update_article(session, id, body)


@archive_router.delete("/articles/{id}/delete")
async def delete_article(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:delete")),
):
    """Delete an archive article."""
    await crud.delete_article(session, id)
    return {"status": "success"}


@archive_router.post("/categories/create", response_model=schemas.ArchiveCategoryRead)
async def create_category(
    body: schemas.ArchiveCategoryCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:create")),
):
    """Create a new archive category."""
    return await crud.create_category(session, body)


@archive_router.put("/categories/{id}/update", response_model=schemas.ArchiveCategoryRead)
async def update_category(
    id: int,
    body: schemas.ArchiveCategoryUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:update")),
):
    """Update an existing archive category."""
    return await crud.update_category(session, id, body)


@archive_router.delete("/categories/{id}/delete")
async def delete_category(
    id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:delete")),
):
    """Delete an archive category."""
    await crud.delete_category(session, id)
    return {"status": "success"}


@archive_router.put("/categories/reorder")
async def reorder_categories(
    items: List[dict],
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("archive:update")),
):
    """Reorder categories by providing list of {id, sort_order} dicts."""
    await crud.reorder_categories(session, items)
    return {"status": "success"}


# --------------------------------------------------------------------
# TRANSITION ARROWS (Admin)
# --------------------------------------------------------------------
@router.post("/arrows/create", response_model=schemas.TransitionArrowCreateResponse, status_code=201)
async def create_transition_arrow(
    body: schemas.TransitionArrowCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:create")),
):
    """Create a transition arrow between two regions. Auto-creates paired arrow."""
    # Validate label length
    if body.label and len(body.label) > 255:
        raise HTTPException(status_code=400, detail="label must be at most 255 characters")
    result = await crud.create_transition_arrow(session, body)
    return result


@router.put("/arrows/{arrow_id}/update", response_model=schemas.TransitionArrowRead)
async def update_transition_arrow(
    arrow_id: int,
    body: schemas.TransitionArrowUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Update arrow position and/or label."""
    if body.label and len(body.label) > 255:
        raise HTTPException(status_code=400, detail="label must be at most 255 characters")
    result = await crud.update_transition_arrow(session, arrow_id, body)
    return result


@router.delete("/arrows/{arrow_id}/delete")
async def delete_transition_arrow(
    arrow_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:delete")),
):
    """Delete a transition arrow and its paired arrow."""
    result = await crud.delete_transition_arrow(session, arrow_id)
    return result


@router.post("/arrows/{arrow_id}/neighbors/", response_model=schemas.ArrowNeighborRead, status_code=201)
async def create_arrow_neighbor(
    arrow_id: int,
    body: schemas.ArrowNeighborCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Create or update a path between a location and an arrow."""
    # Validate path_data waypoints
    if body.path_data:
        if len(body.path_data) > 50:
            raise HTTPException(status_code=400, detail="path_data exceeds maximum of 50 waypoints")
        for wp in body.path_data:
            if not (0 <= wp.x <= 100) or not (0 <= wp.y <= 100):
                raise HTTPException(status_code=400, detail="path_data waypoint x and y must be between 0 and 100")
    result = await crud.create_arrow_neighbor(session, arrow_id, body)
    return result


@router.put("/arrows/neighbors/{location_id}/{arrow_id}/path")
async def update_arrow_neighbor_path(
    location_id: int,
    arrow_id: int,
    body: schemas.PathDataUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:update")),
):
    """Update path_data on an existing arrow neighbor."""
    path_data_raw = [{"x": p.x, "y": p.y} for p in body.path_data] if body.path_data else None
    result = await crud.update_arrow_neighbor_path(session, location_id, arrow_id, path_data_raw)
    return result


@router.delete("/arrows/neighbors/{location_id}/{arrow_id}")
async def delete_arrow_neighbor(
    location_id: int,
    arrow_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:delete")),
):
    """Delete an arrow neighbor path."""
    result = await crud.delete_arrow_neighbor(session, location_id, arrow_id)
    return result


# --------------------------------------------------------------------
# FLOATING STRUCTURES (FEAT-123)
# --------------------------------------------------------------------
from datetime import datetime as _dt

floating_router = APIRouter(prefix="/locations")


def _serialize_floating(obj) -> dict:
    return {
        "id": obj.id,
        "name": obj.name,
        "description": obj.description,
        "icon_url": obj.icon_url,
        "route_json": obj.route_json or [],
        "speed": float(obj.speed) if obj.speed is not None else 0.0,
        "started_at": obj.started_at,
        "internal_district_id": obj.internal_district_id,
        "area_id": obj.area_id,
        "created_at": getattr(obj, "created_at", None),
        "updated_at": getattr(obj, "updated_at", None),
    }


@floating_router.get("/map/floating-structures")
async def list_floating_structures_public(
    area_id: Optional[int] = Query(None),
    session: AsyncSession = Depends(get_db),
):
    """
    Публичный список плавающих структур (Цитадель и т.п.).
    Возвращает route_json + started_at + speed + server_now,
    клиент сам интерполирует позицию.
    """
    items = await crud.list_floating_structures(session, area_id=area_id)
    server_now = _dt.utcnow()
    return [
        {
            **_serialize_floating(it),
            "server_now": server_now,
        }
        for it in items
    ]


@floating_router.get("/admin/floating-structures", response_model=List[schemas.FloatingStructureRead])
async def admin_list_floating_structures(
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_admin_user),
):
    items = await crud.list_floating_structures(session)
    return [_serialize_floating(it) for it in items]


@floating_router.post(
    "/admin/floating-structures",
    response_model=schemas.FloatingStructureRead,
    status_code=201,
)
async def admin_create_floating_structure(
    body: schemas.FloatingStructureCreate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_admin_user),
):
    obj = await crud.create_floating_structure(session, body)
    return _serialize_floating(obj)


@floating_router.get(
    "/admin/floating-structures/{structure_id}",
    response_model=schemas.FloatingStructureRead,
)
async def admin_get_floating_structure(
    structure_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_admin_user),
):
    obj = await crud.get_floating_structure(session, structure_id)
    if obj is None:
        raise HTTPException(status_code=404, detail="Плавающая структура не найдена")
    return _serialize_floating(obj)


@floating_router.patch(
    "/admin/floating-structures/{structure_id}",
    response_model=schemas.FloatingStructureRead,
)
async def admin_update_floating_structure(
    structure_id: int,
    body: schemas.FloatingStructureUpdate,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_admin_user),
):
    obj = await crud.update_floating_structure(session, structure_id, body)
    return _serialize_floating(obj)


@floating_router.delete(
    "/admin/floating-structures/{structure_id}",
    status_code=204,
)
async def admin_delete_floating_structure(
    structure_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: UserRead = Depends(get_admin_user),
):
    await crud.delete_floating_structure(session, structure_id)
    return None


# --------------------------------------------------------------------
# SEA GEOGRAPHY (FEAT-213)
# --------------------------------------------------------------------
# Ports and sea zones are edited as locations (locations:* permissions, no new
# permission). Ships, stops and passes are character-service's; it reads
# Locations.is_port / is_sea_zone / port_sea_zone_id by raw SQL.
sea_router = APIRouter(prefix="/locations")


@sea_router.get("/admin/sea-ports", response_model=List[schemas.SeaPortRead])
async def admin_list_sea_ports(
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:read")),
):
    return await crud.list_sea_ports(session)


@sea_router.get("/admin/sea-zones", response_model=List[schemas.SeaZoneRead])
async def admin_list_sea_zones(
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("locations:read")),
):
    return await crud.list_sea_zones(session)


@sea_router.post("/internal/ship-decks", response_model=schemas.ShipDeckOut, status_code=201)
async def internal_create_ship_deck(
    body: schemas.ShipDeckCreate,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-217 §3.8 L1: a deck for a player's ship — a new location in the player-deck region, or an orphan
    deck (``location_id``) renamed and re-imaged. Called by character-service before its purchase transaction."""
    deck = await crud.create_or_rename_ship_deck(
        session, body.region_id, body.name, body.image_url, body.location_id)
    return {"location_id": int(deck.id), "name": deck.name}


# --------------------------------------------------------------------
# GATHERING NODES — ADMIN CRUD (FEAT-128, task #10)
# --------------------------------------------------------------------
# All routes require RBAC permission `gathering:<action>`.
# `gathering:read` -> list; `gathering:create` -> create;
# `gathering:update` -> update + restore; `gathering:delete` -> delete.
# location_id is validated for existence (404) on every route.
# Active sessions on a node are unaffected by edits — `effective_*` snapshot
# fields on `gathering_sessions` ensure mid-flight calculations stay stable.

@router.get(
    "/admin/locations/{location_id}/gathering-nodes",
    response_model=List[schemas.GatheringNodeAdmin],
)
async def admin_list_gathering_nodes(
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gathering:read")),
):
    """List all gathering nodes for a location (includes disabled)."""
    return await crud.list_gathering_nodes_admin(session, location_id)


@router.post(
    "/admin/locations/{location_id}/gathering-nodes",
    response_model=schemas.GatheringNodeAdmin,
)
async def admin_create_gathering_node(
    location_id: int,
    body: schemas.GatheringNodeAdminCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gathering:create")),
):
    """Create a new gathering node on a location.

    Validates that `result_item_id` exists in the shared `items` table; returns
    422 with detail "Предмет не найден" if not. Initializes `current_bank` to
    `daily_bank_max` and leaves `depleted_at`/`restore_at` null.
    """
    return await crud.create_gathering_node_admin(session, location_id, body)


@router.put(
    "/admin/gathering-nodes/{node_id}",
    response_model=schemas.GatheringNodeAdmin,
)
async def admin_update_gathering_node(
    node_id: int,
    body: schemas.GatheringNodeAdminUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gathering:update")),
):
    """Partial update of a gathering node.

    Active sessions are unaffected (snapshots on `gathering_sessions`).
    If `daily_bank_max` is lowered below `current_bank`, `current_bank` is
    clamped down. Admins use `/restore` to top up the bank.
    """
    return await crud.update_gathering_node_admin(session, node_id, body)


@router.delete(
    "/admin/gathering-nodes/{node_id}",
    status_code=204,
)
async def admin_delete_gathering_node(
    node_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gathering:delete")),
):
    """Delete a gathering node. FK ON DELETE CASCADE removes its sessions."""
    await crud.delete_gathering_node_admin(session, node_id)
    return None


@router.post(
    "/admin/gathering-nodes/{node_id}/restore",
    response_model=schemas.GatheringNodeAdmin,
)
async def admin_restore_gathering_node(
    node_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("gathering:update")),
):
    """Manual full-restore: current_bank=daily_bank_max, clear depleted/restore timestamps."""
    return await crud.restore_gathering_node_admin(session, node_id)


# --------------------------------------------------------------------
# GATHERING — PLAYER-FACING START (FEAT-128 task #14)
# --------------------------------------------------------------------
# Player-facing endpoint to start a gathering session on a node.
# Auth: authenticated user, owner-only on the character.
# Rate limit: handled at the api-gateway layer (see docker/api-gateway/nginx.conf
# zone `gathering_limit`, 10r/m + burst=5).
#
# The heavy lifting (FOR UPDATE on the node row, all cross-service validation,
# stamina consume, session insert, auto-post) lives in `crud.start_gathering`.
# This route is a thin dispatcher that handles auth and shapes the response.

@router.post(
    "/{location_id}/gathering-nodes/{node_id}/start",
    response_model=schemas.StartGatheringResponse,
    status_code=201,
)
async def start_gathering_route(
    location_id: int,
    node_id: int,
    body: schemas.StartGatheringRequest,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Начать сессию добычи на ноде.

    Полный pipeline валидации описан в FEAT-128 §3.5.1:
      * проверка владения персонажем + текущей локации,
      * lazy-finalize устаревших сессий персонажа,
      * запреты на бой / уже идущую добычу,
      * SELECT FOR UPDATE на ноду + проверки is_enabled / current_bank /
        restore_at и concurrency-guard,
      * валидация инструмента (категория / прочность / владение),
      * расчёт effective_seconds / effective_stamina_paid /
        effective_double_chance_pct по §3.6,
      * pre-flight проверка стамины и свободного слота инвентаря,
      * списание стамины через character-attributes-service,
      * INSERT в gathering_sessions с снапшотом эффективных бонусов,
      * авто-пост о начале добычи (best-effort).
    """
    # GATE (FEAT-145 v2): gathering needs a "gathering" post naming THIS node.
    if not await crud.check_action_gate(session, body.character_id, location_id, "gathering", node_id):
        raise HTTPException(status_code=403, detail="Нужен пост-намерение «Сбор» с этим узлом, чтобы начать добычу")

    payload = await crud.start_gathering(
        session,
        location_id=location_id,
        node_id=node_id,
        character_id=body.character_id,
        tool_inventory_item_id=body.tool_inventory_item_id,
        current_user_id=current_user.id,
    )
    await crud.consume_action_gate(session, body.character_id, location_id, "gathering", node_id)
    return schemas.StartGatheringResponse(**payload)


@router.post(
    "/internal/gathering-status",
    response_model=schemas.GatheringStatusResponse,
    dependencies=[Depends(verify_internal_token)],
)
async def gathering_status_internal(
    body: schemas.GatheringStatusRequest,
    session: AsyncSession = Depends(get_db),
):
    """Internal (service-to-service, FEAT-170: `X-Internal-Token`): which of the
    given characters are actively gathering — battle-service keeps them out of a
    group mob fight (FEAT-144 Ф3)."""
    busy = await crud.active_gatherers_among(session, body.character_ids)
    return schemas.GatheringStatusResponse(gathering_character_ids=busy)


@router.get(
    "/internal/action-gate",
    dependencies=[Depends(verify_internal_token)],
)
async def check_action_gate_internal(
    character_id: int,
    location_id: int,
    action_type: str,
    target_ref: int = None,
    session: AsyncSession = Depends(get_db),
):
    """Internal (FEAT-145; FEAT-170: `X-Internal-Token`): does the character hold
    an open gate for this action? Callers (FEAT-237 stage 3): inventory-service
    trade propose (`trade`), party-service squad invite (`party_invite`) — checked,
    not consumed. The player-facing twin is `GET /locations/action-gate/status`. Gated, not deleted (FEAT-170 §3.9)."""
    ok = await crud.check_action_gate(session, character_id, location_id, action_type, target_ref)
    return {"open": ok}


@router.post(
    "/internal/action-gate/consume",
    dependencies=[Depends(verify_internal_token)],
)
async def consume_action_gate_internal(
    body: schemas.ActionGateConsume,
    session: AsyncSession = Depends(get_db),
):
    """Internal (FEAT-145; FEAT-170: `X-Internal-Token`): consume one matching
    open gate before the action fires.

    Callers fail CLOSED — battle-service combat/pvp gates and dungeon entry all
    return False when this call errors, so a caller without the header refuses
    attacks, PvP and dungeon entry. All three send the header (FEAT-170 W1)."""
    consumed = await crud.consume_action_gate(
        session, body.character_id, body.location_id, body.action_type, body.target_ref,
    )
    return {"consumed": consumed}


@router.get("/action-gate/status")
async def action_gate_status(
    character_id: int,
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Open gates as {action_type: [target_ref, ...]} — the client uses the
    per-target lists to show attack buttons only on named mobs, make only named
    NPC cards clickable, etc.

    FEAT-171 review fix: this used to be anonymous ("Public (FEAT-145 v2)"), but
    it describes what *one named character* may currently do — the intentions
    they posted. Owner / admin only now; the location page always asks for its
    own character."""
    await visibility.require_private_access(session, character_id, current_user)
    return await crud.open_gates_detail(session, character_id, location_id)


@router.get("/{location_id}/post-quest-options", response_model=schemas.PostQuestOptionsResponse)
async def post_quest_options(
    location_id: int,
    character_id: int,
    post_id: Optional[int] = None,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-237 3.1.3: the composer's «Задания» chips — the character's `rp_post` objectives a post in this
    location can count for (active quest, current stage, not overdue, this location or none). Owner / admin
    only, like the gate status (it describes one character's quests).
    FEAT-243: with `post_id` (the edit modal) — the chips that post may still add: without the ones it holds and
    without quests taken after it (404 for a post of another character / location).
    FEAT-259: `deliveries` — the «Передать» chips for the NPCs standing here ([] while editing)."""
    await visibility.require_private_access(session, character_id, current_user)
    if post_id is not None:
        return {"options": await crud.post_quest_options_for_edit(session, character_id, location_id, post_id)}
    return {"options": await crud.post_quest_options(session, character_id, location_id),
            "deliveries": await quest_handover.options_here(session, character_id, location_id)}


@router.get("/{location_id}/post-skill-options", response_model=schemas.PostSkillOptionsResponse)
async def post_skill_options(
    location_id: int,
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-238 §3.8: the composer's «Навыки» section — the character's skills (costs, cooldown in posts,
    why unavailable, targeting) and the possible targets on this location. Owner / admin only."""
    await visibility.require_private_access(session, character_id, current_user)
    return await post_skills.post_skill_options(session, character_id, location_id)


# --------------------------------------------------------------------
# FEAT-128 task #15 — cancel gathering (player-facing manual + internal)
# --------------------------------------------------------------------
# Player-facing: owner-only on the character; same-location guard; refund =
# ceil(stamina_paid * 0.5) per FEAT-128 §3.6.
# Internal: verified via INTERNAL_SERVICE_TOKEN env var compared against the
# X-Internal-Token request header. Idempotent — second call with no active
# session returns `cancelled: false`.

# FEAT-170 §3.5: `INTERNAL_SERVICE_TOKEN`, `_internal_token_headers` and
# `verify_internal_token` used to be defined right here. They were hoisted to
# the top of this module because `Depends(verify_internal_token)` inside a
# route decorator is evaluated at import time, and several internal routes live
# above this point — defining the guard here made them un-gateable (NameError
# at container start). Do not move the block back down.


@router.post(
    "/quests/internal/progress/update",
    dependencies=[Depends(verify_internal_token)],
)
async def update_quest_progress(
    body: schemas.QuestProgressUpdateRequest,
    session: AsyncSession = Depends(get_db),
):
    """Update objective progress (FEAT-169: internal only, `X-Internal-Token`).

    Called by game systems when the player kills a mob, collects an item, etc.
    Declared here, below `verify_internal_token`, because the dependency must
    already exist when the decorator runs.
    """
    failures: list = []  # FEAT-221: a participant who left the party drops out first (membership sync)
    result = await crud.update_quest_progress(
        session, body.character_id, body.quest_id, body.objective_id, body.increment, failures_out=failures
    )
    await quest_notify.notify_failures(failures)
    if not result:
        raise HTTPException(status_code=404, detail="Прогресс квеста не найден")
    return result


@router.post(
    "/{location_id}/gathering-nodes/{node_id}/cancel",
    response_model=schemas.CancelGatheringResponse,
)
async def cancel_gathering_route(
    location_id: int,
    node_id: int,
    body: schemas.CancelGatheringRequest,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Отменить активную сессию добычи (player manual cancel).

    Возвращает 50%-возврат стамины (округление вверх — игроку дружелюбное
    округление по FEAT-128 §3.6). Если активной сессии нет — 400.
    """
    payload = await crud.cancel_gathering_manual(
        session,
        location_id=location_id,
        node_id=node_id,
        character_id=body.character_id,
        current_user_id=current_user.id,
    )
    return schemas.CancelGatheringResponse(**payload)


@router.post(
    "/internal/cancel-gathering",
    response_model=schemas.CancelGatheringResponse,
)
async def cancel_gathering_internal_route(
    body: schemas.CancelGatheringInternalRequest,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Internal cancel — used by battle-service when a PvP battle starts.

    Идемпотентен: если активной сессии нет, возвращает
    `{cancelled: false, reason: "no_active_session"}` без ошибки.
    Статус сессии при успехе — `interrupted_by_battle`.
    """
    payload = await crud.cancel_gathering_internal(
        session,
        character_id=body.character_id,
        reason=body.reason,
    )
    return schemas.CancelGatheringResponse(**payload)


# --------------------------------------------------------------------
# FEAT-162 task #4 — shared "a character left a location" cleanup
# --------------------------------------------------------------------
# Single code path for everything that must happen when a character stops
# being in a location, wherever the move came from: the normal move, the
# admin teleport (task 5) and the in-game Teleport Master (task 6).
#
# Ordering mirrors the normal move path: gates first (a DB failure there is
# fatal — the caller aborts the move on a 500), then the party prune, which is
# fire-and-forget there and therefore best-effort here.


@router.post(
    "/internal/character-left-location",
    response_model=schemas.CharacterLeftLocationResponse,
)
async def character_left_location_route(
    body: schemas.CharacterLeftLocationRequest,
    session: AsyncSession = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Погасить всё, что персонаж оставил за собой в покидаемой локации.

    Порядок:
      1. `expire_action_gates`  — открытые «намерения» в старой локации;
      2. `expire_gate_requests` — заявки на намерения, ожидающие рассмотрения;
      3. роспуск/выход из формирующейся группы в battle-service — best-effort.

    Оба шага 1-2 пропускаются, если `from_location_id` не передан: гасить
    нечего. Шаг 3 никогда не валит запрос — ровно как в обычном перемещении.

    Идемпотентен: повторный вызов вернёт нули, ошибки не будет.
    """
    gates_expired = 0
    gate_requests_expired = 0

    if body.from_location_id is not None:
        try:
            gates_expired = await crud.expire_action_gates(
                session, body.character_id, int(body.from_location_id),
            )
            gate_requests_expired = await crud.expire_gate_requests(
                session, body.character_id, int(body.from_location_id),
            )
        except Exception as e:
            logger.error(
                "character-left-location cleanup failed for char %s at loc %s: %s",
                body.character_id, body.from_location_id, e,
            )
            raise HTTPException(
                status_code=500,
                detail="Не удалось погасить намерения персонажа в покидаемой локации",
            )

    # Best-effort: a pre-battle party is location-bound, so leaving the
    # location leaves the party (the leader leaving disbands it). A failure
    # here must never block a move that has already been decided.
    party_pruned = False
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                f"{settings.BATTLE_SERVICE_URL}/battles/internal/party/leave-on-move",
                params={"character_id": body.character_id},
                headers=_internal_token_headers(),
            )
        party_pruned = resp.status_code < 400
        if not party_pruned:
            logger.warning(
                "party leave-on-move for char %s returned %s",
                body.character_id, resp.status_code,
            )
    except Exception as e:
        logger.warning(
            "party leave-on-move failed for char %s: %s", body.character_id, e,
        )

    return schemas.CharacterLeftLocationResponse(
        ok=True,
        gates_expired=gates_expired,
        gate_requests_expired=gate_requests_expired,
        party_pruned=party_pruned,
    )


# --------------------------------------------------------------------
# FEAT-128 task #16 — poll active gathering for a character
# --------------------------------------------------------------------
# Owner-only. Lazy-finalizes any due sessions before responding; the first
# response after finalize includes a one-shot `last_finished_session` block
# (toast trigger). Subsequent polls return `last_finished_session: null`.

@router.get(
    "/characters/{character_id}/active_gathering",
    response_model=schemas.ActiveGatheringResponse,
)
async def get_active_gathering_route(
    character_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Polled by the frontend (~10s) while gathering is active.

    Запускает `finalize_due_sessions` для этого персонажа перед формированием
    ответа: если в этом самом запросе была завершена сессия, в ответе будет
    `last_finished_session` (одноразовый toast). На последующих опросах поле
    вернётся `null`.
    """
    # Owner-only guard.
    await verify_character_ownership(session, character_id, current_user.id)

    payload = await crud.get_active_gathering_for_character(
        session, character_id=character_id,
    )
    return schemas.ActiveGatheringResponse(**payload)


# --------------------------------------------------------------------
# FEAT-154 — СТАРТОВЫЕ ТОЧКИ И СПРАВОЧНИК ПРОИСХОЖДЕНИЯ
# --------------------------------------------------------------------
# Отдельный роутер с тем же префиксом /locations, подключается ПЕРВЫМ:
# так литеральные пути /starting-points и /origins гарантированно
# выигрывают у параметрических маршрутов основного роутера.
registration_router = APIRouter(prefix="/locations", tags=["registration"])


@registration_router.get(
    "/starting-points", response_model=List[schemas.StartingPointRead]
)
async def list_starting_points_route(
    origin_id: Optional[int] = Query(
        None,
        description=(
            "FEAT-155: пометить точки, рекомендованные этому происхождению, "
            "и поднять их наверх. Список остаётся полным — это подсказка, "
            "а не фильтр."
        ),
    ),
    session: AsyncSession = Depends(get_db),
):
    """Публично. Курируемый список стартовых точек (rule 19).

    Без ``origin_id`` поведение ровно прежнее (FEAT-154): весь список,
    ``is_recommended`` везде false. С ``origin_id`` — тот же список,
    но рекомендованные точки идут первыми и помечены.
    """
    return await crud.get_starting_points(session, origin_id=origin_id)


@registration_router.get(
    "/starting-points/{location_id}", response_model=schemas.StartingPointRead
)
async def get_starting_point_route(
    location_id: int, session: AsyncSession = Depends(get_db)
):
    """Публично. Проверочный запрос character-service при подаче и одобрении заявки.

    404 — если локации нет ИЛИ она не помечена как стартовая.
    """
    data = await crud.get_starting_point(session, location_id)
    if not data:
        raise HTTPException(
            status_code=404,
            detail="Выбранная точка не входит в список стартовых.",
        )
    return data


@registration_router.get("/origins", response_model=List[schemas.OriginCountryRead])
async def list_origins_route(session: AsyncSession = Depends(get_db)):
    """Публично. Справочник происхождения без скрытых записей (rules 8-10)."""
    return await crud.get_origin_countries(session, include_inactive=False)


@registration_router.get(
    "/admin/origins", response_model=List[schemas.OriginCountryAdminRead]
)
async def admin_list_origins_route(
    include_inactive: bool = Query(True),
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:read")),
):
    """Админский список: по умолчанию включает мягко удалённые записи."""
    return await crud.get_origin_countries(session, include_inactive=include_inactive)


@registration_router.post(
    "/admin/origins", response_model=schemas.OriginCountryAdminRead, status_code=201
)
async def admin_create_origin_route(
    body: schemas.OriginCountryCreate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:create")),
):
    return await crud.create_origin_country(session, body)


@registration_router.put(
    "/admin/origins/{origin_id}", response_model=schemas.OriginCountryAdminRead
)
async def admin_update_origin_route(
    origin_id: int,
    body: schemas.OriginCountryUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:update")),
):
    return await crud.update_origin_country(session, origin_id, body)


@registration_router.delete("/admin/origins/{origin_id}", response_model=dict)
async def admin_delete_origin_route(
    origin_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:delete")),
):
    """Мягкое удаление: запись скрывается (is_active = 0), но не стирается.

    На origin_id ссылаются characters/character_requests в другом сервисе,
    поэтому физическое удаление проверить на ссылки невозможно.
    """
    origin = await crud.deactivate_origin_country(session, origin_id)
    return {"id": origin.id, "is_active": origin.is_active}


# --------------------------------------------------------------------
# FEAT-155 — РЕКОМЕНДОВАННЫЕ СТАРТОВЫЕ ТОЧКИ ПРОИСХОЖДЕНИЯ
# --------------------------------------------------------------------


@registration_router.get(
    "/admin/location-search", response_model=List[schemas.LocationSearchResult]
)
async def admin_location_search_route(
    q: str = Query(..., min_length=1, max_length=255),
    limit: int = Query(20, ge=1, le=50),
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:update")),
):
    """Поиск локации по названию (rule 6) — без хождения по дереву.

    Отдаёт хлебные крошки (район / регион / страна), иначе десяток
    одноимённых «Ворот» неразличим. Числовой запрос ищет ещё и по id.
    """
    return await crud.search_locations_with_breadcrumbs(session, q=q, limit=limit)


@registration_router.get(
    "/admin/origins/{origin_id}/starting-points",
    response_model=List[schemas.StartingPointRead],
)
async def admin_list_origin_starting_points_route(
    origin_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:read")),
):
    """Набор рекомендованных точек происхождения — для экрана /admin/origins."""
    return await crud.get_origin_starting_points(session, origin_id)


@registration_router.put(
    "/admin/origins/{origin_id}/starting-points",
    response_model=List[schemas.StartingPointRead],
)
async def admin_set_origin_starting_points_route(
    origin_id: int,
    body: schemas.OriginStartingPointsUpdate,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:update")),
):
    """Полная замена набора (порядок в ``location_ids`` сохраняется).

    Rule 7: локации, ещё не помеченные как стартовые, становятся ими
    этим же действием.
    """
    return await crud.set_origin_starting_points(
        session, origin_id, body.location_ids
    )


@registration_router.post(
    "/admin/origins/{origin_id}/starting-points/{location_id}",
    response_model=List[schemas.StartingPointRead],
)
async def admin_add_origin_starting_point_route(
    origin_id: int,
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:update")),
):
    """Добавить одну точку в набор. Повторный вызов не ошибка (rule 7)."""
    return await crud.add_origin_starting_point(session, origin_id, location_id)


@registration_router.delete(
    "/admin/origins/{origin_id}/starting-points/{location_id}",
    response_model=List[schemas.StartingPointRead],
)
async def admin_remove_origin_starting_point_route(
    origin_id: int,
    location_id: int,
    session: AsyncSession = Depends(get_db),
    current_user=Depends(require_permission("origins:update")),
):
    """Убрать точку из набора. Флаг ``is_starting`` у локации сохраняется
    (rule 8) — она могла быть стартовой и сама по себе."""
    return await crud.remove_origin_starting_point(session, origin_id, location_id)


# --------------------------------------------------------------------
# Подключаем маршруты
# --------------------------------------------------------------------
# FEAT-179: before `router`, whose `/locations/{location_id}` would swallow `/locations/episodes`.
import episodes  # noqa: E402
import houses  # noqa: E402
import consultant  # noqa: E402  FEAT-267
app.include_router(consultant.router)
app.include_router(episodes.router)
app.include_router(houses.router)
app.include_router(registration_router)
app.include_router(sea_router)
app.include_router(router)
app.include_router(rules_router)
app.include_router(archive_router)
app.include_router(floating_router)

