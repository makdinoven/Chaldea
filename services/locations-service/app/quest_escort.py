"""FEAT-253 — «Сопроводить жителя» (``escort_npc`` objectives).

* An ``escort_npc`` objective names the NPC (``quest_objectives.target_npc_id``), the destination
  (``target_id``, a location) and ``params = {time_limit_minutes, on_success: stay | return}``.
* «Взять с собой» (:func:`start`) — the player stands with the NPC; a ``quest_escorts`` row (``starting``) is
  committed first (its unique keys stop double starts and a second leader for the NPC), then character-service sets
  the follow pointer (``POST /characters/internal/npc-escort/start``) and the row becomes ``active`` with the
  deadline. From then on character-service moves the NPC together with the leader on every move (except jail).
* Arrival (:func:`on_arrivals`, called by the ``visit_location`` batch route; the sweep catches a lost event):
  the leader and the NPC are at the destination -> the objective is done for the whole party run (+ stage advance,
  the usual notices), the row ``arrived``, the NPC stays or goes home (``on_success``).
* Every other end is SOFT (owner, 20.12): time out, the leader jailed, the quest row closed / abandoned, the
  stage moved on, the party leader changed -> the attempt ends, the NPC goes home, the quest stays active and the
  objective may be started again (the time limit restarts). An admin / fate move of the NPC ends the attempt
  without moving him back. Only the NPC's DEATH (or deletion) fails the quest (reason ``escort``).
* Reconciliation (:func:`reconcile`) — the same rules for the sweep (every 60 s), for the player's own read paths
  and right after an abandon / admin fail / admin stage move. The character-service ``stop`` call is owed while
  ``stop_pending = 1`` and is retried by the sweep; follow pointers without a live row are cleared.

The pointer column (``characters.npc_follow_character_id``, character-service 061) is read skew-tolerantly: while
it is missing the pointer checks are skipped (never «the NPC wandered off»).
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from config import settings
import quest_failure
import quest_party
import quest_stages
import schemas

logger = logging.getLogger(__name__)

STATUS_STARTING = "starting"
STATUS_ACTIVE = "active"
STATUS_ARRIVED = "arrived"
STATUS_FAILED = "failed"      # ended by a failure rule (time, jail, death, start failure)
STATUS_RELEASED = "released"  # ended because the quest / stage / leader moved on
LIVE_STATUSES = (STATUS_STARTING, STATUS_ACTIVE)

END_ARRIVED = "arrived"
END_TIMEOUT = "timeout"
END_JAILED = "jailed"
END_NPC_DEAD = "npc_dead"
END_NPC_GONE = "npc_gone"            # the NPC row was deleted
END_NPC_MOVED = "npc_moved"          # an admin / a fate moved the NPC (the pointer was cleared)
END_QUEST_CLOSED = "quest_closed"    # the quest row is no longer active (abandon, failure, completion)
END_STAGE_CHANGED = "stage_changed"  # the objective is not on the current stage any more
END_LEADER_CHANGED = "leader_changed"
END_START_FAILED = "start_failed"

# soft ends the player is told about (journal «last attempt» line + notice); value = Russian reason
SOFT_END_TEXTS = {
    END_TIMEOUT: "время сопровождения вышло",
    END_JAILED: "вы попали в тюрьму",
    END_LEADER_CHANGED: "сменился лидер отряда",
    END_NPC_MOVED: "житель ушёл",
    END_START_FAILED: "не удалось взять жителя с собой",
}
RETURNS_HOME = frozenset({END_TIMEOUT, END_JAILED, END_LEADER_CHANGED, END_QUEST_CLOSED, END_STAGE_CHANGED,
                          END_START_FAILED})

STARTING_STALE = timedelta(minutes=2)
SWEEP_LIMIT = 200
HTTP_TIMEOUT_SECONDS = 10.0

GUARD_ROLE = "guard"
MOB_ROLE = "mob"
# roles whose services travel with the NPC (editor warning)
FUNCTIONAL_ROLES = {
    "merchant": "торговец", "banker": "банкир", "minter": "монетный двор", "guild": "гильдия",
    "fence": "скупщик", "caravaneer": "караванщик", "captain": "капитан", "customs": "таможня",
    "port_owner": "хозяин порта", "teleport_master": "телепортист", "auctioneer": "аукционист",
    "quartermaster": "интендант", "innkeeper": "трактирщик",
}

MSG_NOT_FOUND = "Задача сопровождения не найдена"
MSG_DONE = "Житель уже доставлен"
MSG_NOT_LEADER = "Вести жителя может только лидер отряда"
MSG_BUSY = "Житель уже в пути с другим"
MSG_ALREADY_YOURS = "Житель уже идёт с вами"
MSG_STARTED = "«{npc}» идёт с вами"
MSG_NETWORK = "Не удалось взять жителя с собой — попробуйте позже"
MSG_NPC_DEAD = "Житель погиб"
MSG_NPC_UNPLACED = "Житель сейчас не в мире"
MSG_WAITS_AT = "«{npc}» ждёт в «{location}»"
MSG_DEAD_FAIL = "Житель «{npc}» погиб"
MSG_GONE_FAIL = "Житель «{npc}» пропал"
MSG_LAST_ATTEMPT = "Прошлая попытка: {reason} — «{npc}» вернулся домой"
MSG_LAST_ATTEMPT_MOVED = "Прошлая попытка: {reason}"
MSG_NOTICE = "Сопровождение «{npc}» прервано: {reason}. Задание «{title}» не провалено — можно начать снова"
NOTICE_KIND = "escort"

WARN_DEAD = "Сопровождение: житель «{npc}» мёртв — взять его с собой нельзя"
WARN_UNPLACED = "Сопровождение: житель «{npc}» не стоит ни в одной локации — взять его с собой нельзя"
WARN_AT_DESTINATION = "Сопровождение: житель «{npc}» уже стоит в месте назначения"
WARN_ROLE = "Сопровождение: «{npc}» — {role}; пока житель в пути, его услуги будут в другой локации"
WARN_PERSONAL = ("Сопровождение: житель «{npc}» один на весь мир — пока его ведёт один игрок, другие ждут "
                 "(не дольше лимита времени)")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(prefix: str, ids) -> Tuple[str, dict]:
    ids = list(ids)
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


def _as_dt(value) -> Optional[datetime]:
    import crud  # lazy: crud imports this module
    return crud._as_datetime(value)


def _params(raw) -> dict:
    import crud
    parsed = crud._parse_json(raw)
    return parsed if isinstance(parsed, dict) else {}


def _limit_minutes(params: dict) -> int:
    try:
        value = int(params.get("time_limit_minutes") or 0)
    except (TypeError, ValueError):
        value = 0
    return min(max(value, schemas.ESCORT_TIME_MIN), schemas.ESCORT_TIME_MAX) if value else schemas.ESCORT_TIME_MIN


def _on_success(params: dict) -> str:
    value = params.get("on_success")
    return value if value in schemas.ESCORT_ON_SUCCESS else schemas.ESCORT_ON_SUCCESS_STAY


# =====================================================================================================================
# shared reads
# =====================================================================================================================

async def npc_states(session: AsyncSession, npc_ids: Iterable[int]) -> Tuple[Dict[int, dict], bool]:
    """({npc_id: {name, avatar, location_id, status, role, follow}}, pointer_known). Deploy skew: without
    ``characters.npc_follow_character_id`` (character-service 061) ``follow`` is None and pointer_known False."""
    ids = sorted({int(i) for i in npc_ids if i})
    if not ids:
        return {}, True
    ph, params = _in("ns", ids)
    pointer_known = True
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(
                f"SELECT id, name, avatar, current_location_id, npc_status, npc_role, npc_follow_character_id "
                f"FROM characters WHERE id IN ({ph}) AND is_npc = 1"), params)).fetchall()
    except Exception:
        pointer_known = False
        try:
            async with session.begin_nested():
                rows = [tuple(r) + (None,) for r in (await session.execute(text(
                    f"SELECT id, name, avatar, current_location_id, npc_status, npc_role "
                    f"FROM characters WHERE id IN ({ph}) AND is_npc = 1"), params)).fetchall()]
        except Exception:
            logger.warning("FEAT-253: NPC states not readable", exc_info=True)
            rows = []
    return ({int(r[0]): {"name": r[1], "avatar": r[2], "location_id": int(r[3]) if r[3] is not None else None,
                         "status": r[4], "role": r[5], "follow": int(r[6]) if r[6] is not None else None}
             for r in rows}, pointer_known)


async def escorted_npc_ids(session: AsyncSession, npc_ids: Iterable[int]) -> set:
    """NPCs (among `npc_ids`) that are escorted right now — a live ``quest_escorts`` row (the pointer column is
    character-service's; the LS row is enough and never missing in this service)."""
    ids = sorted({int(i) for i in npc_ids if i})
    if not ids:
        return set()
    ph, params = _in("en", ids)
    sp, sparams = _in("es", LIVE_STATUSES)
    try:  # a plain read (no SAVEPOINT: that would open a write-capable transaction on every gate check)
        rows = (await session.execute(text(
            f"SELECT DISTINCT npc_id FROM quest_escorts WHERE npc_id IN ({ph}) AND status IN ({sp})"),
            {**params, **sparams})).fetchall()
    except Exception:
        return set()
    return {int(r[0]) for r in rows}


async def _current_party_leader(session: AsyncSession, run_id: int) -> Optional[int]:
    """The party's CURRENT leader (party-service table), else the one who took the run; None = no run."""
    try:
        async with session.begin_nested():
            row = (await session.execute(text(
                "SELECT r.leader_character_id, p.leader_character_id FROM quest_party_runs r "
                "LEFT JOIN parties p ON p.id = r.party_id WHERE r.id = :r"), {"r": int(run_id)})).first()
    except Exception:
        row = (await session.execute(text(
            "SELECT leader_character_id, NULL FROM quest_party_runs WHERE id = :r"), {"r": int(run_id)})).first()
    if row is None:
        return None
    return int(row[1]) if row[1] is not None else int(row[0])


async def _character_names(session: AsyncSession, ids: Iterable[int]) -> Dict[int, str]:
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    ph, params = _in("cn", ids)
    return {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, name FROM characters WHERE id IN ({ph})"), params)).fetchall()}


# =====================================================================================================================
# admin side: save validation and warnings
# =====================================================================================================================

async def validate_objective(session: AsyncSession, idx: int, obj: dict, objectives: List[dict]) -> None:
    """422 for an escort objective: the NPC exists, is an NPC, is neither a guard nor a mob; one escort per
    stage (stageless quest: one per quest)."""
    import crud
    npc_id = obj.get("target_npc_id")
    row = (await session.execute(text("SELECT id, is_npc, npc_role FROM characters WHERE id = :id"),
                                 {"id": npc_id})).first() if npc_id is not None else None
    if row is None or not bool(row[1]):
        raise crud._objective_422(idx, "target_npc_id", "Житель не найден")
    if (row[2] or "") in (GUARD_ROLE, MOB_ROLE):
        raise crud._objective_422(idx, "target_npc_id", "Стражника или моба сопровождать нельзя")
    stage = obj.get("stage_index")
    earlier = [o for o in objectives[:idx]
               if o.get("objective_type") == schemas.QUEST_OBJECTIVE_ESCORT and o.get("stage_index") == stage]
    if earlier:
        raise crud._objective_422(idx, "objective_type", "На одном этапе — не больше одной задачи сопровождения")


async def admin_warnings(session: AsyncSession, quest_ids: Iterable[int]) -> Dict[int, List[str]]:
    """{quest_id: [hint]} — escorted NPC dead / not placed / already at the destination / a functional role;
    a non-world quest: one NPC for every player."""
    ids = sorted({int(q) for q in quest_ids if q})
    if not ids:
        return {}
    ph, params = _in("aw", ids)
    rows = (await session.execute(text(
        f"SELECT qo.quest_id, qo.target_id, qo.target_npc_id, q.is_world "
        f"FROM quest_objectives qo JOIN quests q ON q.id = qo.quest_id "
        f"WHERE qo.quest_id IN ({ph}) AND qo.objective_type = :t ORDER BY qo.quest_id, qo.id"),
        {**params, "t": schemas.QUEST_OBJECTIVE_ESCORT})).fetchall()
    if not rows:
        return {}
    npcs, _known = await npc_states(session, [r[2] for r in rows])
    out: Dict[int, List[str]] = {}
    for qid, target, npc_id, is_world in rows:
        state = npcs.get(int(npc_id)) if npc_id is not None else None
        name, status, role, location = (state["name"], state["status"], state["role"], state["location_id"]) \
            if state else (None, None, None, None)
        hints = out.setdefault(int(qid), [])
        npc = name or "?"
        if status == "dead":
            hints.append(WARN_DEAD.format(npc=npc))
        elif location is None:
            hints.append(WARN_UNPLACED.format(npc=npc))
        elif target is not None and int(location) == int(target):
            hints.append(WARN_AT_DESTINATION.format(npc=npc))
        if (role or "") in FUNCTIONAL_ROLES:
            hints.append(WARN_ROLE.format(npc=npc, role=FUNCTIONAL_ROLES[role]))
        if not is_world:
            hints.append(WARN_PERSONAL.format(npc=npc))
    return {k: v for k, v in out.items() if v}


# =====================================================================================================================
# journal block
# =====================================================================================================================

async def _latest_escorts(session: AsyncSession, keys: List[Tuple[int, Optional[int], int]]) -> Dict[tuple, dict]:
    """{key: newest escort row} for keys (cq_id, run_id, objective_id); a party key is (run, objective)."""
    if not keys:
        return {}
    cq_ids = sorted({k[0] for k in keys})
    run_ids = sorted({k[1] for k in keys if k[1] is not None})
    obj_ids = sorted({k[2] for k in keys})
    cph, cparams = _in("lc", cq_ids)
    oph, oparams = _in("lo", obj_ids)
    where = f"character_quest_id IN ({cph})"
    params = {**cparams, **oparams}
    if run_ids:
        rph, rparams = _in("lr", run_ids)
        where = f"({where} OR party_run_id IN ({rph}))"
        params.update(rparams)
    rows = (await session.execute(text(
        f"SELECT id, character_quest_id, party_run_id, objective_id, npc_id, leader_character_id, home_location_id, "
        f"destination_location_id, status, end_reason, started_at, deadline_at, ended_at "
        f"FROM quest_escorts WHERE {where} AND objective_id IN ({oph}) ORDER BY id DESC"), params)).fetchall()
    out: Dict[tuple, dict] = {}
    for r in rows:
        row = {"id": int(r[0]), "character_quest_id": int(r[1]),
               "party_run_id": int(r[2]) if r[2] is not None else None, "objective_id": int(r[3]),
               "npc_id": int(r[4]), "leader_character_id": int(r[5]),
               "home_location_id": int(r[6]) if r[6] is not None else None,
               "destination_location_id": int(r[7]), "status": r[8], "end_reason": r[9],
               "started_at": _as_dt(r[10]), "deadline_at": _as_dt(r[11]), "ended_at": _as_dt(r[12])}
        key = ("r", row["party_run_id"], row["objective_id"]) if row["party_run_id"] is not None \
            else ("c", row["character_quest_id"], row["objective_id"])
        out.setdefault(key, row)
    return out


def _key(cq_id: int, run_id: Optional[int], objective_id: int) -> tuple:
    return ("r", int(run_id), int(objective_id)) if run_id is not None else ("c", int(cq_id), int(objective_id))


async def build_blocks(session: AsyncSession, character_id: int,
                       entries: List[Tuple[int, Optional[int], dict]]) -> None:
    """Set ``objective["escort"]`` for every (cq_id, run_id, objective state dict) of an escort objective."""
    import crud
    entries = [e for e in entries if e[2].get("objective_type") == schemas.QUEST_OBJECTIVE_ESCORT
               and e[2].get("target_npc_id")]
    if not entries:
        return
    npcs, pointer_known = await npc_states(session, [e[2]["target_npc_id"] for e in entries])
    latest = await _latest_escorts(
        session, [(int(cq), int(run) if run is not None else None, int(o["objective_id"])) for cq, run, o in entries])
    me = (await session.execute(text("SELECT current_location_id FROM characters WHERE id = :c"),
                                {"c": int(character_id)})).first()
    my_location = int(me[0]) if me is not None and me[0] is not None else None
    leaders: Dict[int, Optional[int]] = {}
    for _cq, run, _o in entries:
        if run is not None and int(run) not in leaders:
            leaders[int(run)] = await _current_party_leader(session, int(run))
    names = await crud.location_names(session, [n["location_id"] for n in npcs.values()]
                                      + [e[2].get("target_id") for e in entries])
    leader_names = await _character_names(session, [r["leader_character_id"] for r in latest.values()])
    for cq_id, run_id, obj in entries:
        npc_id = int(obj["target_npc_id"])
        npc = npcs.get(npc_id) or {}
        params = _params(obj.get("params"))
        escort = latest.get(_key(cq_id, run_id, obj["objective_id"]))
        live = escort is not None and escort["status"] in LIVE_STATUSES
        state = "arrived" if obj.get("is_completed") else ("active" if live else "waiting")
        npc_name = npc.get("name") or "житель"
        can_start, hint = False, None
        if state == "waiting":
            if not npc:
                hint = MSG_NPC_UNPLACED
            elif npc.get("status") == "dead":
                hint = MSG_NPC_DEAD
            elif npc.get("location_id") is None:
                hint = MSG_NPC_UNPLACED
            elif pointer_known and npc.get("follow") is not None and int(npc["follow"]) != int(character_id):
                hint = MSG_BUSY
            elif run_id is not None and leaders.get(int(run_id)) != int(character_id):
                hint = MSG_NOT_LEADER
            elif my_location is None or my_location != npc.get("location_id"):
                hint = MSG_WAITS_AT.format(npc=npc_name, location=names.get(npc["location_id"]) or "?")
            else:
                can_start = True
        last_text = None
        if escort is not None and not live and state == "waiting" and escort["end_reason"] in SOFT_END_TEXTS:
            template = MSG_LAST_ATTEMPT_MOVED if escort["end_reason"] == END_NPC_MOVED else MSG_LAST_ATTEMPT
            last_text = template.format(reason=SOFT_END_TEXTS[escort["end_reason"]], npc=npc_name)
        target = obj.get("target_id")
        obj["escort"] = {
            "state": state, "npc_id": npc_id, "npc_name": npc.get("name"), "npc_avatar": npc.get("avatar"),
            "npc_location_id": npc.get("location_id"), "npc_location_name": names.get(npc.get("location_id")),
            "destination_location_id": int(target) if target is not None else None,
            "destination_location_name": names.get(int(target)) if target is not None else None,
            "time_limit_minutes": _limit_minutes(params), "on_success": _on_success(params),
            "escort_id": escort["id"] if live else None,
            "leader_character_id": escort["leader_character_id"] if live else None,
            "leader_name": leader_names.get(escort["leader_character_id"]) if live else None,
            "started_at": quest_failure.as_utc(escort["started_at"]) if live else None,
            "deadline_at": quest_failure.as_utc(escort["deadline_at"]) if live and escort["deadline_at"] else None,
            "can_start": can_start, "start_hint": hint, "last_attempt_text": last_text,
        }


async def journal_blocks(session: AsyncSession, character_id: int, rows, by_cq: Dict[int, List[dict]]) -> None:
    """``crud.get_active_quests`` hook: `rows` are its quest rows (cq id at 0, party_run_id at 18)."""
    runs = {int(r[0]): (int(r[18]) if r[18] is not None else None) for r in rows}
    entries = [(int(cq), runs.get(int(cq)), o) for cq, objs in by_cq.items() for o in objs
               if o.get("objective_type") == schemas.QUEST_OBJECTIVE_ESCORT]
    if not entries:
        return
    try:
        await build_blocks(session, character_id, entries)
    except Exception:
        logger.exception("FEAT-253: escort journal blocks of character %s failed", character_id)


# =====================================================================================================================
# character-service calls
# =====================================================================================================================

async def call_character_service(path: str, body: dict) -> Tuple[int, Optional[dict]]:
    """(status, json) of ``POST /characters/internal/npc-escort/{path}``; network failure -> (0, None).
    A seam for tests."""
    import crud
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
            resp = await client.post(f"{settings.CHARACTER_SERVICE_URL}/characters/internal/npc-escort/{path}",
                                     json=body, headers=crud._internal_token_headers())
    except httpx.HTTPError as exc:
        logger.warning("FEAT-253: escort %s NPC %s — character-service unreachable: %s",
                       path, body.get("npc_id"), exc)
        return 0, None
    try:
        data = resp.json()
    except ValueError:
        data = None
    return resp.status_code, data


async def settle_stops(session: AsyncSession, escort_ids: Optional[Iterable[int]] = None,
                       limit: int = SWEEP_LIMIT) -> int:
    """Send the owed stop calls (``stop_pending = 1``): the given rows, or the oldest ones (sweep). A 200 clears
    the flag (and records whether the NPC went home); 409 (the NPC fights) / errors keep it for the next pass.
    Commits per row. Returns how many were settled."""
    if escort_ids is not None:
        ids = sorted({int(i) for i in escort_ids})
        if not ids:
            return 0
        ph, params = _in("sp", ids)
        where, params = f"id IN ({ph}) AND stop_pending = 1", params
    else:
        where, params = "stop_pending = 1", {}
    rows = (await session.execute(text(
        f"SELECT id, npc_id, leader_character_id, home_location_id, end_reason, objective_id "
        f"FROM quest_escorts WHERE {where} ORDER BY id LIMIT {int(limit)}"), params)).fetchall()
    settled = 0
    for escort_id, npc_id, leader_id, home, reason, objective_id in rows:
        return_home = reason in RETURNS_HOME
        if reason == END_ARRIVED:
            obj = (await session.execute(text("SELECT params FROM quest_objectives WHERE id = :o"),
                                         {"o": int(objective_id)})).first()
            return_home = obj is not None and _on_success(_params(obj[0])) == schemas.ESCORT_ON_SUCCESS_RETURN
        status, data = await call_character_service("stop", {
            "npc_id": int(npc_id), "character_id": int(leader_id),
            "return_location_id": int(home) if return_home and home else None})
        if status != 200:
            logger.info("FEAT-253: escort %s stop answered %s — retried later", escort_id, status)
            continue
        returned = bool((data or {}).get("returned"))
        await session.execute(text(
            "UPDATE quest_escorts SET stop_pending = 0, returned_home = :r WHERE id = :id"),
            {"r": 1 if returned else 0, "id": int(escort_id)})
        await session.commit()
        settled += 1
    return settled


# =====================================================================================================================
# start
# =====================================================================================================================

async def _supersede_owed_stops(session: AsyncSession, npc_id: int, character_id: int, escort_id: int,
                                home: Optional[int]) -> Optional[int]:
    """A restart while an earlier attempt of the same player still owes its stop (the pointer survived a CS 409):
    the NPC keeps walking with him, so the owed stop is dropped (it would send the NPC to the old home and clear
    the pointer under the new attempt) and the new attempt inherits the real home. No commit."""
    rows = (await session.execute(text(
        "SELECT id, home_location_id FROM quest_escorts WHERE npc_id = :n AND leader_character_id = :c "
        "AND stop_pending = 1 AND id <> :id ORDER BY id"),
        {"n": int(npc_id), "c": int(character_id), "id": int(escort_id)})).fetchall()
    if not rows:
        return home
    ph, params = _in("so", [int(r[0]) for r in rows])
    await session.execute(text(f"UPDATE quest_escorts SET stop_pending = 0 WHERE id IN ({ph}) AND stop_pending = 1"),
                          params)
    old_home = next((int(r[1]) for r in rows if r[1] is not None), None)
    logger.info("FEAT-253: owed stop(s) %s of NPC %s superseded by escort %s", [int(r[0]) for r in rows],
                npc_id, escort_id)
    return old_home if old_home is not None else home


async def start(session: AsyncSession, character_id: int, cq_id: int, objective_id: int) -> dict:
    """«Взять с собой». Returns {detail, escort block}. 404 / 403 / 409 / 502 (Russian details)."""
    now = _utcnow().replace(microsecond=0)
    row = (await session.execute(text(f"""
        SELECT cq.id, cq.quest_id, cq.party_run_id, qo.target_id, qo.target_npc_id, qo.params, cqp.is_completed,
               qo.id, qo.description, qo.objective_type, qo.target_count, cqp.current_count
        FROM character_quests cq
        JOIN quest_objectives qo ON qo.quest_id = cq.quest_id
        LEFT JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id AND cqp.objective_id = qo.id
        WHERE cq.id = :cq AND cq.character_id = :cid AND cq.status = 'active' AND qo.id = :oid
          AND qo.objective_type = :escort AND {quest_stages.STAGE_SCOPE_SQL} AND {quest_stages.NOT_OVERDUE_SQL}
    """), {"cq": int(cq_id), "cid": int(character_id), "oid": int(objective_id),
           "escort": schemas.QUEST_OBJECTIVE_ESCORT, quest_stages.DEADLINE_NOW_PARAM: now})).first()
    if row is None or row[4] is None or row[3] is None:
        raise HTTPException(status_code=404, detail=MSG_NOT_FOUND)
    if bool(row[6]):
        raise HTTPException(status_code=409, detail=MSG_DONE)
    quest_id, run_id, destination, npc_id = int(row[1]), (int(row[2]) if row[2] is not None else None), \
        int(row[3]), int(row[4])
    params = _params(row[5])
    if run_id is not None and await _current_party_leader(session, run_id) != int(character_id):
        raise HTTPException(status_code=403, detail=MSG_NOT_LEADER)

    existing = await _latest_escorts(session, [(int(cq_id), run_id, int(objective_id))])
    current = existing.get(_key(cq_id, run_id, objective_id))
    obj_state = {"objective_id": int(row[7]), "description": row[8], "objective_type": row[9],
                 "target_id": destination, "target_npc_id": npc_id, "target_count": int(row[10] or 1),
                 "current_count": int(row[11] or 0), "is_completed": False, "params": params}
    if current is not None and current["status"] in LIVE_STATUSES:
        if current["leader_character_id"] == int(character_id) and current["status"] == STATUS_ACTIVE:
            await build_blocks(session, character_id, [(int(cq_id), run_id, obj_state)])
            return {"detail": MSG_ALREADY_YOURS, "escort": obj_state["escort"]}
        raise HTTPException(status_code=409, detail=MSG_BUSY)

    # the claim: unique (npc, live) and (cq, objective, live) — a race or another leader -> 409
    try:
        result = await session.execute(text(
            "INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, party_run_id, npc_id, "
            "leader_character_id, home_location_id, destination_location_id, status, started_at, returned_home, "
            "stop_pending) VALUES (:cq, :o, :q, :run, :npc, :leader, NULL, :dest, :st, :now, 0, 0)"),
            {"cq": int(cq_id), "o": int(objective_id), "q": quest_id, "run": run_id, "npc": npc_id,
             "leader": int(character_id), "dest": destination, "st": STATUS_STARTING, "now": now})
        escort_id = int(result.lastrowid)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_BUSY)

    status, data = await call_character_service("start", {"npc_id": npc_id, "character_id": int(character_id)})
    if status == 200:
        home = (data or {}).get("home_location_id")
        if (data or {}).get("already"):
            home = await _supersede_owed_stops(session, npc_id, int(character_id), escort_id, home)
        deadline = now + timedelta(minutes=_limit_minutes(params))
        await session.execute(text(
            "UPDATE quest_escorts SET status = :active, home_location_id = :home, started_at = :now, "
            "deadline_at = :deadline WHERE id = :id AND status = :starting"),
            {"active": STATUS_ACTIVE, "home": int(home) if home else None, "now": now, "deadline": deadline,
             "id": escort_id, "starting": STATUS_STARTING})
        await session.commit()
        await build_blocks(session, character_id, [(int(cq_id), run_id, obj_state)])
        npc_name = (data or {}).get("npc_name") or "Житель"
        logger.info("FEAT-253: escort %s started — NPC %s follows character %s (cq %s)",
                    escort_id, npc_id, character_id, cq_id)
        return {"detail": MSG_STARTED.format(npc=npc_name), "escort": obj_state["escort"]}
    if status in (404, 409):  # a refusal: the pointer was not set — the claim goes away
        await session.execute(text("DELETE FROM quest_escorts WHERE id = :id AND status = :starting"),
                              {"id": escort_id, "starting": STATUS_STARTING})
        await session.commit()
        detail = data.get("detail") if isinstance(data, dict) else None
        raise HTTPException(status_code=status, detail=detail if isinstance(detail, str) else MSG_NETWORK)
    # network / 5xx: the pointer may or may not be set — end the attempt, owe a stop (no move)
    await session.execute(text(
        "UPDATE quest_escorts SET status = :failed, end_reason = :reason, ended_at = :now, stop_pending = 1 "
        "WHERE id = :id AND status = :starting"),
        {"failed": STATUS_FAILED, "reason": END_START_FAILED, "now": now, "id": escort_id,
         "starting": STATUS_STARTING})
    await session.commit()
    raise HTTPException(status_code=502, detail=MSG_NETWORK)


# =====================================================================================================================
# ending an attempt
# =====================================================================================================================

async def _end(session: AsyncSession, escort_id: int, status: str, reason: str, now: datetime) -> bool:
    """The end claim (no commit): a live row -> `status` / `reason`, stop owed. False = someone else ended it."""
    sp, sparams = _in("ee", LIVE_STATUSES)
    result = await session.execute(text(
        f"UPDATE quest_escorts SET status = :st, end_reason = :reason, ended_at = :now, stop_pending = 1 "
        f"WHERE id = :id AND status IN ({sp})"),
        {**sparams, "st": status, "reason": reason, "now": now, "id": int(escort_id)})
    return bool(result.rowcount)


async def _complete(session: AsyncSession, escort: dict, now: datetime) -> List[dict]:
    """Arrival (no commit): the objective done for the run (+ stage advance), the row `arrived`. Returns the
    transitions for the notices; [] when the attempt was ended meanwhile."""
    import crud
    if not await _end(session, escort["id"], STATUS_ARRIVED, END_ARRIVED, now):
        return []
    pid = (await session.execute(text(
        "SELECT id FROM character_quest_progress WHERE character_quest_id = :cq AND objective_id = :o"),
        {"cq": escort["character_quest_id"], "o": escort["objective_id"]})).first()
    transitions: List[dict] = []
    if pid is None:
        return transitions
    targets = await quest_party.progress_mirror_rows(session, int(pid[0]), now)
    opened = []
    for t_cq, t_char, t_pid, _t_count, t_done in targets:
        if t_done:
            continue
        result = await session.execute(crud.SQL_ADVANCE_PROGRESS, {"inc": 1, "target": 1, "pid": t_pid})
        if result.rowcount:
            opened.append({"character_quest_id": t_cq, "just_completed": True})
            transitions.append(await crud._progress_transition(session, t_pid, t_cq, t_char))
    if opened:
        transitions.extend(await crud._advance_stages_of(session, opened))
    logger.info("FEAT-253: escort %s arrived (NPC %s, cq %s)", escort["id"], escort["npc_id"],
                escort["character_quest_id"])
    return transitions


async def on_arrivals(session: AsyncSession, arrivals: Iterable) -> List[dict]:
    """``visit_location`` hook: a leader of an active escort reached its destination with the NPC -> arrival.
    Commits; stop calls sent; returns the transitions (the caller notifies)."""
    by_char: Dict[int, set] = {}
    for item in arrivals or []:
        try:
            cid, loc = int(item[0]), int(item[1])
        except (TypeError, ValueError, IndexError):
            continue
        by_char.setdefault(cid, set()).add(loc)
    if not by_char:
        return []
    ph, params = _in("oa", sorted(by_char))
    try:  # a plain read (no SAVEPOINT), see `reconcile`
        rows = (await session.execute(text(
            f"SELECT id, character_quest_id, party_run_id, objective_id, npc_id, leader_character_id, "
            f"destination_location_id FROM quest_escorts WHERE leader_character_id IN ({ph}) "
            f"AND status = :active"), {**params, "active": STATUS_ACTIVE})).fetchall()
    except Exception:
        return []  # no table yet (deploy skew)
    rows = [r for r in rows if int(r[6]) in by_char.get(int(r[5]), set())]
    if not rows:
        return []
    npcs, pointer_known = await npc_states(session, [r[4] for r in rows])
    now = _utcnow().replace(microsecond=0)
    transitions: List[dict] = []
    done_ids = []
    for r in rows:
        npc = npcs.get(int(r[4]))
        if npc is None or npc["status"] != "alive" or npc["location_id"] != int(r[6]):
            continue  # the sweep sorts it out
        if pointer_known and npc["follow"] != int(r[5]):
            continue
        escort = {"id": int(r[0]), "character_quest_id": int(r[1]), "objective_id": int(r[3]),
                  "npc_id": int(r[4])}
        transitions += await _complete(session, escort, now)
        done_ids.append(int(r[0]))
    if done_ids:
        await session.commit()
        await settle_stops(session, done_ids)
    return transitions


# =====================================================================================================================
# reconciliation (sweep + lazy paths)
# =====================================================================================================================

async def _active_rows(session: AsyncSession, where: str, params: dict, limit: int) -> list:
    return (await session.execute(text(f"""
        SELECT e.id, e.character_quest_id, e.party_run_id, e.objective_id, e.npc_id, e.leader_character_id,
               e.home_location_id, e.destination_location_id, e.deadline_at, e.quest_id,
               cq.status, cq.current_stage_id, cq.character_id, qo.stage_id, qo.objective_type,
               cqp.is_completed, lc.current_location_id, lc.jailed_until, q.title, cq.deadline_at
        FROM quest_escorts e
        LEFT JOIN character_quests cq ON cq.id = e.character_quest_id
        LEFT JOIN quest_objectives qo ON qo.id = e.objective_id
        LEFT JOIN character_quest_progress cqp ON cqp.character_quest_id = e.character_quest_id
             AND cqp.objective_id = e.objective_id
        LEFT JOIN characters lc ON lc.id = e.leader_character_id
        LEFT JOIN quests q ON q.id = e.quest_id
        WHERE e.status = :active AND {where}
        ORDER BY e.id LIMIT {int(limit)}
    """), {**params, "active": STATUS_ACTIVE})).fetchall()


async def reconcile(session: AsyncSession, now: Optional[datetime] = None, leader_id: Optional[int] = None,
                    limit: int = SWEEP_LIMIT) -> Tuple[List[dict], List[dict], List[dict]]:
    """Apply the end rules to active escorts (all, or those led by `leader_id`). Commits when something changed,
    then sends the stop calls. Returns (failures, transitions, notices) for the after-commit notifications."""
    now = (now or _utcnow()).replace(microsecond=0)
    where, params = ("e.leader_character_id = :leader", {"leader": int(leader_id)}) if leader_id is not None \
        else ("1 = 1", {})
    try:  # a plain read — no SAVEPOINT on the hot path of every player request (keeps it lock-free)
        rows = await _active_rows(session, where, params, limit)
    except Exception:
        logger.debug("FEAT-253: quest_escorts not readable (deploy skew?)", exc_info=True)
        return [], [], []
    if not rows:
        return [], [], []
    npcs, pointer_known = await npc_states(session, [r[4] for r in rows])
    leaders: Dict[int, Optional[int]] = {}
    failures: List[dict] = []
    transitions: List[dict] = []
    notices: List[dict] = []
    ended: List[int] = []
    for r in rows:
        escort = {"id": int(r[0]), "character_quest_id": int(r[1]), "party_run_id": r[2],
                  "objective_id": int(r[3]), "npc_id": int(r[4]), "leader_character_id": int(r[5]),
                  "destination_location_id": int(r[7]), "quest_id": int(r[9])}
        npc = npcs.get(escort["npc_id"])
        deadline = _as_dt(r[8])
        cq_deadline = _as_dt(r[19])
        jailed_until = _as_dt(r[17])
        title = r[18] or ""
        npc_name = (npc or {}).get("name") or "житель"
        row_active = r[10] == "active" and (cq_deadline is None or cq_deadline > now)
        on_stage = r[14] == schemas.QUEST_OBJECTIVE_ESCORT and (r[13] is None or r[13] == r[11])

        # 1. the NPC is dead / deleted — the quest fails (the only hard failure)
        if npc is None and (await session.execute(
                text("SELECT 1 FROM characters WHERE id = :n"), {"n": escort["npc_id"]})).first() is not None:
            continue  # the row exists but was not readable — never fail a quest on a read problem
        if npc is None or npc["status"] == "dead":
            if await _end(session, escort["id"], STATUS_FAILED, END_NPC_GONE if npc is None else END_NPC_DEAD, now):
                ended.append(escort["id"])
                if row_active:
                    run = await quest_party.run_rows(session, escort["character_quest_id"])
                    text_ = (MSG_GONE_FAIL if npc is None else MSG_DEAD_FAIL).format(npc=npc_name)
                    failures += await quest_failure.fail_rows(
                        session, set(run) | {escort["character_quest_id"]}, quest_failure.REASON_ESCORT,
                        text_, now=now)
            continue
        # 2. the quest row / stage / objective moved on — home, quietly
        if not row_active or not on_stage or bool(r[15]):
            reason = END_QUEST_CLOSED if not row_active or bool(r[15]) else END_STAGE_CHANGED
            if await _end(session, escort["id"], STATUS_RELEASED, reason, now):
                ended.append(escort["id"])
            continue
        # 3. an admin / a fate moved the NPC (pointer cleared) — the attempt ends where he is
        if pointer_known and npc["follow"] != escort["leader_character_id"]:
            if await _end(session, escort["id"], STATUS_FAILED, END_NPC_MOVED, now):
                ended.append(escort["id"])
                notices.append({**escort, "reason": END_NPC_MOVED, "npc_name": npc_name, "title": title})
            continue
        # 4. the party leader changed
        if escort["party_run_id"] is not None:
            run_id = int(escort["party_run_id"])
            if run_id not in leaders:
                leaders[run_id] = await _current_party_leader(session, run_id)
            if leaders[run_id] is not None and leaders[run_id] != escort["leader_character_id"]:
                if await _end(session, escort["id"], STATUS_RELEASED, END_LEADER_CHANGED, now):
                    ended.append(escort["id"])
                    notices.append({**escort, "reason": END_LEADER_CHANGED, "npc_name": npc_name, "title": title})
                continue
        # 5. the leader is in jail
        if jailed_until is not None and jailed_until > now:
            if await _end(session, escort["id"], STATUS_FAILED, END_JAILED, now):
                ended.append(escort["id"])
                notices.append({**escort, "reason": END_JAILED, "npc_name": npc_name, "title": title})
            continue
        # 6. a lost arrival: the leader and the NPC both stand at the destination
        leader_loc = int(r[16]) if r[16] is not None else None
        if leader_loc == escort["destination_location_id"] and npc["location_id"] == leader_loc:
            done = await _complete(session, escort, now)
            transitions += done
            ended.append(escort["id"])
            continue
        # 7. time is up
        if deadline is not None and deadline <= now:
            if await _end(session, escort["id"], STATUS_FAILED, END_TIMEOUT, now):
                ended.append(escort["id"])
                notices.append({**escort, "reason": END_TIMEOUT, "npc_name": npc_name, "title": title})
            continue
    if ended:
        await session.commit()
        await settle_stops(session, ended)
    return failures, transitions, notices


async def reconcile_character(session: AsyncSession, character_id: int) -> None:
    """The lazy pass of the player's own paths (and right after abandon / admin fail / admin stage move):
    reconcile the escorts he leads, then notify. Never raises."""
    try:
        failures, transitions, notices = await reconcile(session, leader_id=int(character_id))
    except Exception:
        logger.exception("FEAT-253: escort reconcile of character %s failed", character_id)
        try:
            await session.rollback()
        except Exception:
            pass
        return
    await _notify(failures, transitions, notices)


async def reconcile_quest_rows(session: AsyncSession, cq_ids: Iterable[int]) -> None:
    """After a quest row changed hands (abandon / admin fail / admin stage move): reconcile the escorts of the
    rows' leaders. Never raises."""
    ids = sorted({int(i) for i in cq_ids if i})
    if not ids:
        return
    try:
        ph, params = _in("rq", ids)
        rows = (await session.execute(text(
            f"SELECT DISTINCT e.leader_character_id FROM quest_escorts e "
            f"LEFT JOIN character_quests cq ON cq.id = e.character_quest_id "
            f"WHERE e.status = :active AND (e.character_quest_id IN ({ph}) OR e.party_run_id IN "
            f"(SELECT party_run_id FROM character_quests WHERE id IN ({ph}) AND party_run_id IS NOT NULL))"),
            {**params, "active": STATUS_ACTIVE})).fetchall()
    except Exception:
        logger.debug("FEAT-253: quest_escorts not readable", exc_info=True)
        return
    for (leader,) in rows:
        await reconcile_character(session, int(leader))


async def _notify(failures: List[dict], transitions: List[dict], notices: List[dict]) -> None:
    import quest_notify  # lazy: quest_notify -> crud -> this module
    if failures:
        await quest_notify.notify_failures(failures)
    if transitions:
        await quest_notify.notify_transitions(transitions)
    if not notices:
        return
    try:
        from database import async_session
        async with async_session() as session:
            users = await quest_notify._user_ids(session, [n["leader_character_id"] for n in notices])
        for n in notices:
            user_id = users.get(int(n["leader_character_id"]))
            if user_id is None:
                continue
            message = MSG_NOTICE.format(npc=n["npc_name"], reason=SOFT_END_TEXTS.get(n["reason"], n["reason"]),
                                        title=n["title"])
            await quest_notify._publish(user_id, message, n["leader_character_id"], n["quest_id"], NOTICE_KIND)
    except Exception as exc:
        logger.warning("FEAT-253: escort notices failed: %s", exc)


async def _expire_starting(session: AsyncSession, now: datetime) -> int:
    """`starting` rows older than STARTING_STALE (a crash between the claim and the answer) -> failed, stop owed."""
    result = await session.execute(text(
        "UPDATE quest_escorts SET status = :failed, end_reason = :reason, ended_at = :now, stop_pending = 1 "
        "WHERE status = :starting AND started_at < :stale"),
        {"failed": STATUS_FAILED, "reason": END_START_FAILED, "now": now, "starting": STATUS_STARTING,
         "stale": now - STARTING_STALE})
    await session.commit()
    return int(result.rowcount or 0)


async def _orphan_pointers(session: AsyncSession) -> int:
    """Follow pointers without a live escort row (a lost stop, a crash) -> stop without a move (the home is
    unknown; logged). A pointer whose stop is still owed (``stop_pending = 1``, e.g. a CS 409 while the NPC
    fights) is not an orphan: `settle_stops` pays it later and sends the NPC home. Skipped while the column is
    missing."""
    sp, sparams = _in("op", LIVE_STATUSES)
    try:
        async with session.begin_nested():
            rows = (await session.execute(text(
                f"SELECT c.id, c.npc_follow_character_id FROM characters c "
                f"WHERE c.npc_follow_character_id IS NOT NULL AND c.is_npc = 1 AND NOT EXISTS ("
                f"SELECT 1 FROM quest_escorts e WHERE e.npc_id = c.id AND (e.status IN ({sp}) "
                f"OR e.stop_pending = 1)) LIMIT 50"),
                sparams)).fetchall()
    except Exception:
        return 0
    cleared = 0
    for npc_id, leader in rows:
        status, _data = await call_character_service(
            "stop", {"npc_id": int(npc_id), "character_id": int(leader), "return_location_id": None})
        if status == 200:
            cleared += 1
            logger.warning("FEAT-253: orphan follow pointer of NPC %s (-> %s) cleared", npc_id, leader)
    return cleared


async def sweep_step(session_factory, now: Optional[datetime] = None) -> None:
    """Quest sweep step: end rules of the active escorts, stale starts, owed stops, orphan pointers. Own
    sessions; never raises."""
    now = (now or _utcnow()).replace(microsecond=0)
    for name, step in (
        ("reconcile", lambda s: reconcile(s, now=now)),
        ("stale starts", lambda s: _expire_starting(s, now)),
        ("owed stops", lambda s: settle_stops(s)),
        ("orphan pointers", _orphan_pointers),
    ):
        try:
            async with session_factory() as session:
                result = await step(session)
            if name == "reconcile":
                await _notify(*result)
        except Exception:
            logger.exception("FEAT-253: escort sweep step '%s' failed", name)
