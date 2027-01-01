import asyncio
import json
import logging
import random
import re
import math
import time
import uuid
import httpx
from dataclasses import dataclass, field
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from typing import List, NamedTuple, Optional, Dict, Tuple
from sqlalchemy.orm import selectinload
from sqlalchemy import text, delete, and_, or_, func as sa_func, bindparam
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
import os
from config import settings
import econ_core
import account_links
import econ_ledger
import reputation_read
import fame_read
import faction_read
import sea_read
import quest_requirements
import quest_stages
import quest_failure
import quest_anchor
import quest_courier
import npc_fates  # FEAT-252
import quest_escort  # FEAT-253
import quest_party
import quest_world
import quest_pools  # FEAT-230
import party_read
import post_skills  # FEAT-238
from npc_purposes import purpose_label  # FEAT-246
from econ_ledger import AccountRef, InsufficientFunds, Leg


# FEAT-162 §3.4: shared secret for service-to-service calls into character-service's
# /characters/internal/ routes. Read from env, never logged.
INTERNAL_SERVICE_TOKEN = os.environ.get("INTERNAL_SERVICE_TOKEN", "")


def _internal_token_headers() -> dict:
    """Headers for outgoing internal service-to-service calls (FEAT-162 §3.4)."""
    return {"X-Internal-Token": INTERNAL_SERVICE_TOKEN}

logger = logging.getLogger(__name__)

MIN_POST_LENGTH = 300  # characters after stripping HTML (general minimum)
GATED_POST_TYPES = {
    "combat", "pvp", "gathering", "dungeon", "npc_dialogue", "caravan", "board",
    # FEAT-237 stage 3: interactions with players / NPCs go through a post too.
    "trade", "duel", "party_invite", "npc_attack",
}
# FEAT-237 stage 3: gate types whose target is another PLAYER character on the post's location.
PLAYER_TARGET_GATE_TYPES = {"trade", "duel", "pvp", "party_invite"}
# FEAT-237 stage 3: gate types whose target is a non-mob NPC on the post's location.
NPC_TARGET_GATE_TYPES = {"npc_attack"}
# FEAT-222 D7: intents without a target — one gate (`target_ref` NULL) covers the whole location
# («Изучить доску» opens every quest board there). Targets sent for them are dropped.
TARGETLESS_GATE_TYPES = {"board"}
# Symbol cost per gate TARGET (FEAT-145 v2): combat is cheap (1 mob / 200 chars);
# other intents cost 500 per target. A post's required length is the sum across
# all its gate targets, floored at the general 300-char minimum.
GATE_SYMBOL_COST = {
    "combat": 200, "gathering": 500, "dungeon": 500, "npc_dialogue": 500,
    # FEAT-237 stage 3 (owner values): attacking a player is the heaviest action.
    "pvp": 1000, "trade": 400, "duel": 500, "party_invite": 400, "npc_attack": 1000,
    # FEAT-211: a raid on a physical caravan is a heavy action, priced like PvP.
    "caravan": 500,
    # FEAT-222: «Изучить доску» — targetless, priced like a dialogue with one NPC.
    "board": 500,
}

# --- Черновики ролевых постов (FEAT-156) ---
# Сколько текстов (черновиков + отправленных) храним на персонажа.
MAX_DRAFTS_PER_CHARACTER = 10
# Потолок длины черновика. MEDIUMTEXT вмещает больше, но 100 000 символов —
# заведомо выше любого реального поста и защищает от мусорной записи.
MAX_DRAFT_LENGTH = 100_000
# Длина превью в списке «Черновики».
DRAFT_PREVIEW_LENGTH = 180


def normalize_gates(post_type, targets, gates) -> list:
    """Build a list of {"action_type", "targets"} from either the multi-gate
    `gates` payload (v2) or the legacy single post_type/targets pair."""
    out = []
    if gates:
        for g in gates:
            at = g.get("action_type") if isinstance(g, dict) else getattr(g, "action_type", None)
            tg = g.get("targets") if isinstance(g, dict) else getattr(g, "targets", [])
            if at in GATED_POST_TYPES:
                out.append({"action_type": at, "targets": gate_targets(at, tg)})
        return out
    if post_type and post_type != "regular" and post_type in GATED_POST_TYPES:
        out.append({"action_type": post_type, "targets": gate_targets(post_type, targets)})
    return out


def gate_targets(action_type, targets) -> list:
    """Canonical target list of one gate: ints; FEAT-222 D7 — always [] for a targetless intent (any
    targets the client sent are dropped, the gate is stored as one row with `target_ref` NULL)."""
    if action_type in TARGETLESS_GATE_TYPES:
        return []
    return [int(t) for t in (targets or [])]


def merge_gate_lists(*gate_lists) -> list:
    """Merge several gate lists into one canonical set: group by ``action_type``,
    union the targets (FEAT-159, section 3.6).

    Pure on purpose: this is the single point where a post's symbol budget is
    assembled, so it must be unit-testable on its own rather than only through
    an endpoint. ``required_symbols_for_gates`` charges
    ``cost * max(1, len(targets))`` per entry, so two entries of the same
    ``action_type`` would double-charge a target named in both — merging with a
    union makes the sum exact.

    A ``None`` target (a gate created with no targets at all) is kept as a
    distinct member so such a gate still costs its one target's worth.

    Phase A passes a single list — the gates the post already owns. Phase B (T8)
    passes the pending-request and newly-requested lists alongside it; nothing
    else has to change.
    """
    merged: Dict[str, list] = {}
    for gate_list in gate_lists:
        for g in (gate_list or []):
            if isinstance(g, dict):
                at = g.get("action_type")
                tg = g.get("targets")
            else:
                at = getattr(g, "action_type", None)
                tg = getattr(g, "targets", None)
            if at is None:
                continue
            bucket = merged.setdefault(at, [])
            for t in (tg or []):
                tv = None if t is None else int(t)
                if tv not in bucket:
                    bucket.append(tv)
    return [{"action_type": at, "targets": targets} for at, targets in merged.items()]


def required_symbols_for_gates(gate_list) -> int:
    """Required post length for a set of gates (FEAT-145 v2). Sum of per-target
    costs, floored at the general minimum."""
    total = 0
    for g in gate_list:
        cost = GATE_SYMBOL_COST.get(g["action_type"], 500)
        total += cost * max(1, len(g["targets"]))
    return max(MIN_POST_LENGTH, total)


def gate_symbol_total(gate_list) -> int:
    """Summed per-target cost of a post's gates, NOT floored (FEAT-237 stage 1b: the char-counter share)."""
    total = 0
    for g in gate_list or []:
        cost = GATE_SYMBOL_COST.get(g["action_type"], 500)
        total += cost * max(1, len(g.get("targets") or []))
    return total


def _chip_field(chip, name, default=None):
    return chip.get(name, default) if isinstance(chip, dict) else getattr(chip, name, default)


def quest_gate_overlap(gate_list, quest_chips) -> int:
    """FEAT-244: characters a quest chip and the gate it REQUIRES share — subtracted once from «Σ gates + Σ chips».

    A selected ``rp_post`` chip with an ``intent`` requires one gate unit of the post: ``(intent, intent_target_id)``
    (one target's worth, ``GATE_SYMBOL_COST[intent]``), or ``(intent, any)`` for a targetless intent / a chip with
    no target. The chip's text IS the text of that action, so the pair costs ``max(chip min_chars, unit cost)``
    instead of their sum. Chips requiring the SAME unit form a group; the unit is covered once, by the group's
    largest minimum: group cost = ``max(unit cost, max min_chars) + the other chips' minimums``. Hence the overlap
    is ``Σ over groups min(unit cost, max min_chars of the group)``.

    Units nobody requires (gates the player chose independently, other targets of the same intent), counter chips,
    skills and the ``write_chars*`` reserves are untouched — still additive. A chip whose required unit is not
    among the gates (should not pass validation) covers nothing. An ``(intent, any)`` group of a targeted intent
    whose every target is already required by specific-target chips joins the first of those groups (by target id)
    — it cannot claim a unit that is not there. Pure; mirrored by the frontend ``questGateOverlap``."""
    gates: Dict[str, list] = {}
    for g in merge_gate_lists(gate_list or []):
        gates[g["action_type"]] = [t for t in g["targets"]]
    groups: Dict[tuple, int] = {}  # (intent, target | None) -> the largest min_chars requiring it
    for chip in quest_chips or []:
        if (_chip_field(chip, "objective_type") or "rp_post") != "rp_post":
            continue
        intent = _chip_field(chip, "intent")
        if not intent or intent not in gates:
            continue
        target = _chip_field(chip, "intent_target_id")
        if intent in TARGETLESS_GATE_TYPES or target is None:
            key = (intent, None)
        elif int(target) in {int(t) for t in gates[intent] if t is not None}:
            key = (intent, int(target))
        else:
            continue
        need = max(0, int(_chip_field(chip, "min_chars") or 0))
        groups[key] = max(groups.get(key, 0), need)
    for (intent, target) in [k for k in groups if k[1] is None and k[0] not in TARGETLESS_GATE_TYPES]:
        specific = sorted(t for (i, t) in groups if i == intent and t is not None)
        if specific and len(specific) >= max(1, len(gates[intent])):
            into = (intent, specific[0])
            groups[into] = max(groups[into], groups.pop((intent, None)))
    return sum(min(GATE_SYMBOL_COST.get(intent, 500), need) for (intent, _t), need in groups.items())


def required_symbols_for_post(gate_list, quest_min_chars: int = 0, quest_chips=None) -> int:
    """FEAT-237 3.1.4: required length of a NEW post = its gates' summed per-target cost plus the summed
    ``min_chars`` of the quest objectives selected in it, floored at the general minimum. Pure (mirrored by the
    frontend ``requiredSymbolsForPost``); ``required_symbols_for_gates`` keeps its own contract (edit path).
    Stage 1b: a selected post-counter chip carries ``min_chars`` = POST_COUNTER_RESERVE_CHARS (300), so
    ``max(300, Σgates + Σrp_min_chars + 300 × counter chips)``.
    FEAT-244: ``quest_chips`` (the selected chip rows, with ``intent`` / ``intent_target_id``) — a gate a chip
    requires is included in that chip's minimum, not added on top (``quest_gate_overlap`` is subtracted)."""
    return max(MIN_POST_LENGTH, gate_symbol_total(gate_list) + max(0, int(quest_min_chars or 0))
               - quest_gate_overlap(gate_list, quest_chips))


# Russian names of the intent types, used in the "choose a target" error. Lives
# here so the create path (`main._validate_intent_post`) and the edit path
# (`edit_post`) share one wording instead of drifting apart.
GATE_LABELS = {
    "combat": "нападения на мобов", "npc_dialogue": "диалога с НПС",
    "gathering": "сбора", "dungeon": "входа в подземелье", "pvp": "нападения на игрока",
    "caravan": "налёта на караван",
    "board": "изучения доски",
    "trade": "обмена", "duel": "вызова на бой", "party_invite": "приглашения в отряд",
    "npc_attack": "нападения на НПС",
}
# FEAT-237: nominative names (as in the composer), for «отметьте в посте действие «…»».
GATE_LABELS_NOMINATIVE = {
    "combat": "Нападение на мобов", "npc_dialogue": "Диалог с НПС",
    "gathering": "Сбор ресурсов", "dungeon": "Вход в подземелье", "pvp": "Нападение на игрока",
    "caravan": "Налёт на караван",
    "board": "Изучить доску",
    "trade": "Обмен", "duel": "Вызов на бой", "party_invite": "Пригласить в отряд",
    "npc_attack": "Нападение на НПС",
}


def validate_gate_shape(gate_list) -> None:
    """FEAT-145 v2: every gate must name a known action type and at least one
    target (FEAT-222 D7: except a targetless intent, ``TARGETLESS_GATE_TYPES``).
    Raises 400 with the wording both post paths use.

    Shape only — the symbol budget is checked separately, because the create
    path charges for the post's own gates while the edit path charges for the
    merged set of all of them (FEAT-159, section 3.6).
    """
    for g in gate_list:
        if g["action_type"] not in GATED_POST_TYPES:
            raise HTTPException(status_code=400, detail="Неизвестный тип гейта")
        if g["action_type"] in TARGETLESS_GATE_TYPES:
            continue
        if not g["targets"]:
            raise HTTPException(
                status_code=400,
                detail=f"Для {GATE_LABELS.get(g['action_type'], g['action_type'])} выберите цель в посте",
            )


CARAVAN_NOT_HERE_MESSAGE = "Каравана нет в этой локации"
PLAYER_NOT_HERE_MESSAGE = "Игрок не находится на этой локации"
GATE_SELF_TARGET_MESSAGE = "Нельзя выбрать себя"
NPC_NOT_HERE_MESSAGE = "НПС нет на этой локации"
ESCORTED_NPC_MESSAGE = "Житель сейчас в пути под охраной"  # FEAT-253 (same text as battle-service)


async def validate_character_gate_targets(
    session: AsyncSession, gate_list, location_id, author_character_id,
) -> None:
    """FEAT-237 3.3.1: targets of player-interaction gates (trade / duel / pvp / party_invite) must be
    PLAYER characters standing on the post's location, not the author; targets of ``npc_attack`` must be
    non-mob NPCs on that location. One query for all targets (+ the FEAT-253 escort lookup when there are
    ``npc_attack`` targets); no query when the list has none."""
    player_ids, npc_ids = set(), set()
    for g in (gate_list or []):
        at = g.get("action_type")
        for t in (g.get("targets") or []):
            if t is None:
                continue
            if at in PLAYER_TARGET_GATE_TYPES:
                player_ids.add(int(t))
            elif at in NPC_TARGET_GATE_TYPES:
                npc_ids.add(int(t))
    if not player_ids and not npc_ids:
        return
    if author_character_id is not None and int(author_character_id) in player_ids:
        raise HTTPException(status_code=400, detail=GATE_SELF_TARGET_MESSAGE)
    if location_id is None:
        raise HTTPException(
            status_code=400, detail=PLAYER_NOT_HERE_MESSAGE if player_ids else NPC_NOT_HERE_MESSAGE,
        )
    from sqlalchemy import bindparam
    ids = sorted(player_ids | npc_ids | ({int(author_character_id)} if author_character_id is not None else set()))
    rows = (await session.execute(
        text(
            "SELECT id, is_npc, npc_role, current_location_id, user_id FROM characters WHERE id IN :ids"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    info = {int(r[0]): r for r in rows}
    loc = int(location_id)
    for cid in player_ids:
        r = info.get(cid)
        if (r is None or bool(r[1]) or r[3] is None or int(r[3]) != loc):
            raise HTTPException(status_code=400, detail=PLAYER_NOT_HERE_MESSAGE)
    # FEAT-239: a player-interaction gate can never target another character of the author's account.
    author = info.get(int(author_character_id)) if author_character_id is not None else None
    author_key = account_links.account_key(author[4], author[1]) if author is not None else None
    if author_key is not None:
        for cid in player_ids:
            r = info[cid]
            if account_links.account_key(r[4], r[1]) == author_key:
                raise HTTPException(status_code=403, detail=account_links.GATE_TARGET_MESSAGE)
    for cid in npc_ids:
        r = info.get(cid)
        if (r is None or not bool(r[1]) or (r[2] or "") == "mob"
                or r[3] is None or int(r[3]) != loc):
            raise HTTPException(status_code=400, detail=NPC_NOT_HERE_MESSAGE)
    # FEAT-253: an NPC on a quest escort cannot be attacked
    if npc_ids and await quest_escort.escorted_npc_ids(session, npc_ids):
        raise HTTPException(status_code=409, detail=ESCORTED_NPC_MESSAGE)


async def validate_caravan_targets(session: AsyncSession, gate_list, location_id) -> None:
    """FEAT-211 3.12: every target of a ``caravan`` gate must be a physical caravan
    still on the road and standing in the post's location right now
    (``econ_caravans`` — a character-service table read from the shared DB).
    Raises 400 «Каравана нет в этой локации» otherwise. Gates of other types are
    not looked at; no query at all when the list has no caravan gate."""
    ids = sorted({
        int(t)
        for g in (gate_list or []) if g.get("action_type") == "caravan"
        for t in (g.get("targets") or []) if t is not None
    })
    if not ids:
        return
    if location_id is None:
        raise HTTPException(status_code=400, detail=CARAVAN_NOT_HERE_MESSAGE)
    from sqlalchemy import bindparam
    rows = (await session.execute(
        text(
            "SELECT id FROM econ_caravans WHERE id IN :ids AND is_physical = 1 "
            "AND status = 'in_transit' AND arrived_at IS NULL AND current_location_id = :loc"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids, "loc": int(location_id)},
    )).fetchall()
    if {int(r[0]) for r in rows} != set(ids):
        raise HTTPException(status_code=400, detail=CARAVAN_NOT_HERE_MESSAGE)


def strip_html_tags(html: str) -> str:
    """Remove HTML tags, returning plain text."""
    return re.sub(r'<[^>]*>', '', html).strip()


def calculate_post_xp(content: str) -> Tuple[int, int]:
    """
    Calculate XP from post content.
    Returns (char_count, xp_earned).
    char_count is the number of characters after HTML stripping.
    xp_earned = round(char_count / 100) using standard math rounding.
    """
    plain_text = strip_html_tags(content)
    char_count = len(plain_text)
    if char_count < MIN_POST_LENGTH:
        return (char_count, 0)
    # Standard rounding: 340/100=3.4 -> 3, 350/100=3.5 -> 4
    xp = math.floor(char_count / 100 + 0.5)
    return (char_count, xp)


# ---------------------------------------------------------------------------
# FEAT-168 #6: XP books — character-XP multiplier from inventory-service
# ---------------------------------------------------------------------------
# Roleplay posts and quest rewards are two of the character-XP sources an admin
# can accelerate with a book. The buff rows live in inventory-service, so both
# write points ask it for the multiplier of their own source.

XP_SOURCE_POST = "character_xp_post_bonus"
XP_SOURCE_QUEST = "character_xp_quest_bonus"
CHARACTER_XP_SOURCES = frozenset({XP_SOURCE_POST, XP_SOURCE_QUEST})
XP_MULTIPLIER_TIMEOUT_SECONDS = 5.0


class XpMultiplierLookup(NamedTuple):
    """Результат запроса множителя книги опыта.

    `multiplier` всегда пригоден для умножения (fail-open: 1.0 при любой беде).
    `ok` отличает «книги нет» от «спросить не получилось» — без этого флага
    молчаливая деградация неотличима от штатной работы (ревью #5, #36).
    """
    multiplier: float
    ok: bool
    reason: Optional[str] = None
    elapsed_ms: int = 0


async def lookup_character_xp_multiplier(character_id: int, xp_source: str) -> XpMultiplierLookup:
    """Запрос множителя с признаком успеха. Fail-open: при любой беде 1.0.

    Провал логируется уровнем `error` — бонус игрока молча пропал, и это должно
    быть видно в логах, а не тонуть среди предупреждений.
    """
    if xp_source not in CHARACTER_XP_SOURCES:
        logger.warning("Неизвестный источник опыта %s, множитель 1.0", xp_source)
        return XpMultiplierLookup(1.0, False, "unknown_source", 0)

    url = (
        f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/"
        f"{character_id}/xp-multiplier"
    )
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=XP_MULTIPLIER_TIMEOUT_SECONDS) as client:
            response = await client.get(
                url,
                params={"buff_type": xp_source},
                headers=_internal_token_headers(),
            )
            response.raise_for_status()
            multiplier = float(response.json().get("multiplier", 1.0))
    except Exception as exc:
        elapsed_ms = int((time.monotonic() - started) * 1000)
        logger.error(
            "Не удалось получить множитель опыта (%s) для персонажа %s за %s мс: %s — "
            "начисляю базовый опыт, бонус книги потерян",
            xp_source, character_id, elapsed_ms, exc,
        )
        return XpMultiplierLookup(1.0, False, "request_failed", elapsed_ms)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    # NaN/inf проходят и через float(), и через сравнение `< 1.0` (NaN ложно во
    # всех сравнениях), а int(xp * nan) уронил бы начисление — опыт важнее бонуса.
    if not math.isfinite(multiplier) or multiplier < 1.0:
        logger.error(
            "Некорректный множитель опыта %s для персонажа %s (%s мс), использую 1.0",
            multiplier, character_id, elapsed_ms,
        )
        return XpMultiplierLookup(1.0, False, "out_of_range", elapsed_ms)
    return XpMultiplierLookup(multiplier, True, None, elapsed_ms)


async def get_character_xp_multiplier(character_id: int, xp_source: str) -> float:
    """Множитель опыта персонажа для одного источника (1.0, если баффа нет).

    Fail-open: недоступный inventory-service не должен стоить игроку опыта —
    начисляем базовую величину и пишем ошибку в лог. Кому нужно отличить
    «книги нет» от «спросить не вышло» — `lookup_character_xp_multiplier`.
    """
    return (await lookup_character_xp_multiplier(character_id, xp_source)).multiplier


def multiply_xp(xp: int, xp_multiplier: Optional[float]) -> int:
    """Опыт с учётом книги. Округление вниз — то же правило, что у опыта профессии."""
    if xp <= 0 or xp_multiplier is None:
        return xp
    return int(xp * xp_multiplier)


async def apply_character_xp_buff(character_id: int, xp: int, xp_source: str) -> int:
    """Опыт с учётом книги опыта, вместе с запросом множителя.

    Годится только там, где сессии БД нет вовсе (путь постов — фоновая задача на
    одних HTTP-вызовах). Где есть сессия, множитель берут заранее на входе
    запроса и передают параметром.
    """
    if xp <= 0:
        return xp
    return multiply_xp(xp, await get_character_xp_multiplier(character_id, xp_source))


async def award_post_xp_and_log(
    character_id: int,
    post_id: int,
    location_id: int,
    location_name: str,
    char_count: int,
    xp: int,
):
    """Fire-and-forget: award passive XP and create a character log entry."""
    # FEAT-168 #6: книга «опыт за отыгрыш» ускоряет только сам пост.
    # Бонус группы считается от базового опыта, чтобы книга не усиливала ещё и его.
    awarded_xp = await apply_character_xp_buff(character_id, xp, XP_SOURCE_POST)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if awarded_xp > 0:
                await client.put(
                    f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/{character_id}/passive_experience",
                    json={"amount": awarded_xp},
                    headers=_internal_token_headers(),
                )
                # Party self-bonus (FEAT-144 Ф2): posts grant the poster +10% when
                # a squadmate is co-located. Posts do NOT trickle to others.
                try:
                    await client.post(
                        f"{settings.PARTY_SERVICE_URL}/party/internal/xp-bonus",
                        json={
                            "character_id": character_id,
                            "base_xp": xp,
                            "source": "post",
                            "location_id": location_id,
                            "participant_character_ids": [character_id],
                        },
                        headers=_internal_token_headers(),
                    )
                except Exception as e:
                    logger.warning(f"party xp-bonus (post) failed for {character_id}: {e}")
            description = f"Написал пост в {location_name}, получил {awarded_xp} XP"
            await client.post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/logs",
                headers=_internal_token_headers(),
                json={
                    "event_type": "rp_post",
                    "description": description,
                    "metadata": {
                        "post_id": post_id,
                        "location_id": location_id,
                        "xp_earned": awarded_xp,
                        "char_count": char_count,
                    },
                },
            )
    except Exception as e:
        logger.error(f"Failed to award XP/log for post {post_id}: {e}")
import models
import schemas
from models import (
    Country, Region, District, Location, LocationNeighbor, Post, PostLike, GameRule,
    Area, ClickableZone, GameTimeConfig, LocationLoot, LocationFavorite,
    PostDeletionRequest, PostReport, DialogueTree, DialogueNode, DialogueOption,
    NpcShopItem, Quest, QuestObjective, CharacterQuest, CharacterQuestProgress,
    ArchiveCategory, ArchiveArticle, ArchiveArticleCategory,
    RegionTransitionArrow, ArrowNeighbor, FloatingStructure,
    GatheringNode, GatheringSession, OriginCountry, OriginStartingPoint,
    PostDraft, PostGateRequest,
)
from schemas import (
    DistrictCreate, LocationCreate, PostCreate, LocationNeighborCreate,
    GameRuleCreate, GameRuleUpdate, GameRuleReorderItem,
    AreaCreate, AreaUpdate, ClickableZoneCreate, ClickableZoneUpdate,
    ArchiveCategoryCreate, ArchiveCategoryUpdate,
    ArchiveArticleCreate, ArchiveArticleUpdate,
    TransitionArrowCreate, TransitionArrowUpdate, ArrowNeighborCreate,
    GatheringNodeAdminCreate, GatheringNodeAdminUpdate,
    OriginCountryCreate, OriginCountryUpdate,
)

# -------------------------------
#   Рекурсивный сбор вложенных локаций
# -------------------------------
async def get_location_tree(session: AsyncSession, location: Location) -> dict:
    """
    Рекурсивно собирает дерево локаций (все уровни "children").
    """
    try:
        # Получаем все дочерние локации за один запрос
        stmt = select(Location).where(Location.parent_id == location.id)
        result = await session.execute(stmt)
        children_db = result.scalars().all()
        
        # Создаем список для хранения дочерних локаций
        children_list = []
        
        # Обрабатываем каждую дочернюю локацию
        for child in children_db:
            # Рекурсивно получаем дерево для дочерней локации
            child_tree = await get_location_tree(session, child)
            children_list.append(child_tree)

        # Возвращаем информацию о текущей локации и ее дочерних элементах
        return {
            "id": location.id,
            "name": location.name,
            "type": location.type,
            "image_url": location.image_url,
            "recommended_level": location.recommended_level,
            "quick_travel_marker": location.quick_travel_marker,
            "no_quick_move": getattr(location, 'no_quick_move', False),
            "is_port": bool(getattr(location, 'is_port', False)),
            "is_sea_zone": bool(getattr(location, 'is_sea_zone', False)),
            "port_sea_zone_id": getattr(location, 'port_sea_zone_id', None),
            "is_customs": bool(getattr(location, 'is_customs', False)),
            "is_pirate_haven": bool(getattr(location, 'is_pirate_haven', False)),
            "description": location.description,
            "parent_id": location.parent_id,
            "children": children_list
        }
    except Exception as e:
        print(f"Ошибка при получении дерева локаций: {e}")
        return {
            "id": location.id,
            "name": location.name,
            "type": location.type,
            "image_url": location.image_url,
            "recommended_level": location.recommended_level,
            "quick_travel_marker": location.quick_travel_marker,
            "no_quick_move": getattr(location, 'no_quick_move', False),
            "is_port": bool(getattr(location, 'is_port', False)),
            "is_sea_zone": bool(getattr(location, 'is_sea_zone', False)),
            "port_sea_zone_id": getattr(location, 'port_sea_zone_id', None),
            "is_customs": bool(getattr(location, 'is_customs', False)),
            "is_pirate_haven": bool(getattr(location, 'is_pirate_haven', False)),
            "description": location.description,
            "parent_id": location.parent_id,
            "children": []
        }

# -------------------------------
#   LOOKUP
# -------------------------------
async def get_locations_lookup(session: AsyncSession, q: Optional[str] = None) -> List[dict]:
    from sqlalchemy import or_
    stmt = select(Location)
    if q is not None:
        q_stripped = q.strip()
        if q_stripped:
            if q_stripped.isdigit():
                stmt = stmt.where(
                    or_(
                        Location.id == int(q_stripped),
                        sa_func.lower(Location.name).like(f"%{q_stripped.lower()}%"),
                    )
                )
            else:
                stmt = stmt.where(
                    sa_func.lower(Location.name).like(f"%{q_stripped.lower()}%")
                )
    result = await session.execute(stmt)
    db_locs = result.scalars().all()
    return [{"id": loc.id, "name": loc.name} for loc in db_locs]

# --------------------------------------------------------------------
# Site-wide header search (public, light): locations and guide articles
# --------------------------------------------------------------------
SEARCH_RESULT_LIMIT = 8
SEARCH_LIKE_ESCAPE = "!"


def search_like_patterns(q: str) -> Tuple[str, str]:
    """(prefix, contains) LIKE patterns for `q` with `%`, `_` and the escape char itself escaped."""
    esc = SEARCH_LIKE_ESCAPE
    safe = q.replace(esc, esc + esc).replace("%", esc + "%").replace("_", esc + "_")
    return f"{safe}%", f"%{safe}%"


async def search_public_locations(session: AsyncSession, q: str, limit: int = SEARCH_RESULT_LIMIT) -> List[dict]:
    """Locations whose name contains `q` (prefix matches first), only those a player can see on the world pages:
    the country above the location (via its district or region, or its parent's) must exist and not be hidden
    (the hidden «Моря» country holds sea zones and ship decks), and sea zones never show."""
    from sqlalchemy.orm import aliased
    prefix, contains = search_like_patterns(q)
    parent = aliased(Location)
    own_district = aliased(District)
    parent_district = aliased(District)
    region_id = sa_func.coalesce(
        Location.region_id, own_district.region_id, parent.region_id, parent_district.region_id,
    )
    stmt = (
        select(Location.id, Location.name, Location.image_url, Region.name, Country.name)
        .select_from(Location)
        .outerjoin(own_district, own_district.id == Location.district_id)
        .outerjoin(parent, parent.id == Location.parent_id)
        .outerjoin(parent_district, parent_district.id == parent.district_id)
        .join(Region, Region.id == region_id)
        .join(Country, Country.id == Region.country_id)
        .where(Country.is_hidden.is_(False))
        .where(Location.is_sea_zone.is_(False))
        .where(Location.name.ilike(contains, escape=SEARCH_LIKE_ESCAPE))
        .order_by(
            sa_func.lower(Location.name).like(prefix.lower(), escape=SEARCH_LIKE_ESCAPE).desc(),
            Location.name.asc(),
            Location.id.asc(),
        )
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [
        {"id": int(i), "name": n, "image_url": img, "region_name": r, "country_name": c}
        for i, n, img, r, c in rows
    ]


async def search_rules(session: AsyncSession, q: str, limit: int = SEARCH_RESULT_LIMIT) -> List[dict]:
    """Guide articles (all public sections) whose title contains `q`, without the heavy `content`."""
    prefix, contains = search_like_patterns(q)
    stmt = (
        select(GameRule.id, GameRule.title, GameRule.section)
        .where(GameRule.title.ilike(contains, escape=SEARCH_LIKE_ESCAPE))
        .order_by(
            sa_func.lower(GameRule.title).like(prefix.lower(), escape=SEARCH_LIKE_ESCAPE).desc(),
            GameRule.sort_order.asc(),
            GameRule.id.asc(),
        )
        .limit(limit)
    )
    rows = (await session.execute(stmt)).all()
    return [{"id": int(i), "title": t, "section": s} for i, t, s in rows]


async def get_districts_lookup(session: AsyncSession) -> List[dict]:
    result = await session.execute(select(District))
    db_districts = result.scalars().all()
    return [{"id": d.id, "name": d.name} for d in db_districts]


# -------------------------------
#   COUNTRY
# -------------------------------
async def create_new_country(session: AsyncSession, name: str, description: str,
                       leader_id: Optional[int], map_image_url: Optional[str],
                       area_id: Optional[int] = None,
                       x: Optional[float] = None,
                       y: Optional[float] = None,
                       emblem_url: Optional[str] = None,
                       is_hidden: bool = False) -> Country:
    new_country = Country(
        name=name,
        description=description,
        leader_id=leader_id,
        map_image_url=map_image_url,
        emblem_url=emblem_url,
        area_id=area_id,
        x=x,
        y=y,
        is_hidden=is_hidden,
    )
    session.add(new_country)
    await session.commit()
    await session.refresh(new_country)
    return new_country

# FEAT-202 §3.3/§3.5: the locations of a prison district = the district + its nested sub-districts
# (over parent_district_id) + locations hanging off them via Locations.parent_id, ordered by
# (district depth, sort_order, id). Valid on MySQL 8 and SQLite. Both recursive branches carry a depth
# guard (a cyclic parent chain cannot loop); GROUP BY removes the duplicates a cycle or a double path
# would produce. KEEP THIS TEXT IDENTICAL to character-service law_facility.SQL_PRISON_LOCATIONS.
SQL_PRISON_LOCATIONS = (
    "WITH RECURSIVE dtree(id, depth) AS ("
    " SELECT id, 0 FROM Districts WHERE id = :d"
    " UNION ALL"
    " SELECT c.id, t.depth + 1 FROM Districts c JOIN dtree t ON c.parent_district_id = t.id WHERE t.depth < 10"
    "), ltree(id, depth, sort_order, hops) AS ("
    " SELECT l.id, t.depth, COALESCE(l.sort_order, 0), 0 FROM Locations l JOIN dtree t ON l.district_id = t.id"
    " UNION ALL"
    " SELECT l.id, t.depth, COALESCE(l.sort_order, 0), t.hops + 1 FROM Locations l JOIN ltree t"
    " ON l.parent_id = t.id WHERE t.hops < 10"
    ") SELECT id, MIN(depth) AS min_depth, MIN(sort_order) AS min_sort FROM ltree GROUP BY id"
    " ORDER BY min_depth, min_sort, id"
)

COUNTRY_PRISON_DISTRICT_NOT_FOUND = "Район тюрьмы не найден"
COUNTRY_PRISON_WRONG_COUNTRY = "Район тюрьмы должен находиться в одном из краёв этой страны"
COUNTRY_PRISON_EMPTY = "В районе тюрьмы нет ни одной локации"


async def prison_location_ids(session: AsyncSession, district_id: int) -> List[int]:
    """FEAT-202: the ordered locations of a prison district subtree; [] for an unknown district."""
    rows = (await session.execute(text(SQL_PRISON_LOCATIONS), {"d": int(district_id)})).fetchall()
    return [int(r[0]) for r in rows]


async def validate_country_prison_district(session: AsyncSession, country_id: int, district_id: int) -> None:
    """FEAT-202 §3.5: 400 unless the district exists, its region belongs to `country_id` and its
    subtree holds at least one location."""
    row = (await session.execute(
        text("SELECT r.country_id FROM Districts d JOIN Regions r ON r.id = d.region_id WHERE d.id = :d"),
        {"d": int(district_id)},
    )).fetchone()
    if row is None:
        raise HTTPException(status_code=400, detail=COUNTRY_PRISON_DISTRICT_NOT_FOUND)
    if row[0] is None or int(row[0]) != int(country_id):
        raise HTTPException(status_code=400, detail=COUNTRY_PRISON_WRONG_COUNTRY)
    if not await prison_location_ids(session, district_id):
        raise HTTPException(status_code=400, detail=COUNTRY_PRISON_EMPTY)


async def update_country(session: AsyncSession, country_id: int, data) -> Country:
    result = await session.execute(select(Country).where(Country.id == country_id))
    db_country = result.scalars().first()
    if not db_country:
        raise HTTPException(status_code=404, detail="Country not found")

    changes = data.dict(exclude_unset=True)
    # FEAT-202: the prison must be a non-empty district of THIS country (null = the country has no prison)
    if changes.get("prison_district_id") is not None:
        await validate_country_prison_district(session, country_id, changes["prison_district_id"])
    for field, value in changes.items():
        setattr(db_country, field, value)

    await session.commit()
    await session.refresh(db_country)
    return db_country


async def get_country_details(session: AsyncSession, country_id: int) -> Optional[dict]:
    """Возвращает детали страны с регионами"""
    result = await session.execute(
        select(Country)
        .options(selectinload(Country.regions))
        .where(Country.id == country_id)
    )
    country = result.scalars().first()
    if not country:
        return None

    return {
        "id": country.id,
        "name": country.name,
        "description": country.description,
        "leader_id": country.leader_id,
        "map_image_url": country.map_image_url,
        "emblem_url": country.emblem_url,
        "prison_district_id": country.prison_district_id,
        "regions": [
            {
                "id": reg.id,
                "country_id":country.id,
                "name": reg.name,
                "image_url": reg.image_url,
                "x": reg.x,
                "y": reg.y,
                "description":reg.description
            } for reg in country.regions
        ]
    }


async def get_countries_lookup(session: AsyncSession) -> List[dict]:
    """
    Возвращает список {id, name} для всех стран.
    """
    result = await session.execute(select(Country))
    db_countries = result.scalars().all()
    return [{"id": c.id, "name": c.name} for c in db_countries]


async def get_country_districts(session: AsyncSession, country_id: int) -> Optional[List[dict]]:
    """FEAT-202 §3.5: every district of every region of the country (nested included) for the prison
    select — ordered by region name, then parent-first, then sort_order, id. `location_count` is the
    subtree count (the same as the prison resolution). None when the country does not exist."""
    exists = (await session.execute(
        text("SELECT id FROM Countries WHERE id = :c"), {"c": int(country_id)},
    )).fetchone()
    if exists is None:
        return None
    rows = (await session.execute(text(
        "SELECT d.id, d.name, d.region_id, r.name, d.parent_district_id, d.entrance_location_id, d.sort_order "
        "FROM Districts d JOIN Regions r ON r.id = d.region_id "
        "WHERE r.country_id = :c"
    ), {"c": int(country_id)})).fetchall()
    by_parent: Dict[Optional[int], list] = {}
    ids = {int(r[0]) for r in rows}
    for r in rows:
        parent = int(r[4]) if r[4] is not None and int(r[4]) in ids else None
        by_parent.setdefault(parent, []).append(r)

    def _key(r):
        return (r[6] or 0, int(r[0]))

    ordered: list = []
    seen: set = set()

    def _walk(r):
        if int(r[0]) in seen:
            return
        seen.add(int(r[0]))
        ordered.append(r)
        for child in sorted(by_parent.get(int(r[0]), []), key=_key):
            _walk(child)

    for root in sorted(by_parent.get(None, []), key=lambda r: ((r[3] or "").lower(),) + _key(r)):
        _walk(root)
    # districts caught in a parent cycle (no root) are still listed, after the rest
    for r in sorted(rows, key=_key):
        _walk(r)

    out = []
    for r in ordered:
        out.append({
            "id": int(r[0]),
            "name": r[1],
            "region_id": int(r[2]),
            "region_name": r[3],
            "parent_district_id": int(r[4]) if r[4] is not None else None,
            "location_count": len(await prison_location_ids(session, int(r[0]))),
            "entrance_location_id": int(r[5]) if r[5] is not None else None,
        })
    return out


# -------------------------------
#   REGION
# -------------------------------
async def create_new_region(session: AsyncSession, data) -> Region:
    new_region = Region(
        country_id=data.country_id,
        name=data.name,
        description=data.description,
        image_url=data.image_url,
        map_image_url=data.map_image_url,
        entrance_location_id=data.entrance_location_id,
        leader_id=data.leader_id,
        x=data.x,
        y=data.y
    )
    session.add(new_region)
    await session.commit()
    await session.refresh(new_region)
    return new_region

REGION_JAIL_WRONG_REGION = "Локация тюрьмы должна находиться в этом крае"


async def validate_region_jail_location(session: AsyncSession, region_id: int, location_id: int) -> None:
    """FEAT-198 §3.6: 400 unless the location exists and resolves (district -> region, parents
    included) to `region_id` — the same resolution the economy and reputation use."""
    resolved_region, _country = await econ_ledger.resolve_location(session, int(location_id))
    if resolved_region is None or int(resolved_region) != int(region_id):
        raise HTTPException(status_code=400, detail=REGION_JAIL_WRONG_REGION)


async def update_region(session: AsyncSession, region_id: int, data) -> Region:
    result = await session.execute(
        select(Region).where(Region.id == region_id)
    )
    db_region = result.scalars().first()
    if not db_region:
        raise HTTPException(status_code=404, detail="Регион не найден")
    changes = data.dict(exclude_unset=True)
    # FEAT-198: the jail must be a location of THIS region (null = the region has no jail)
    if changes.get("jail_location_id") is not None:
        await validate_region_jail_location(session, region_id, changes["jail_location_id"])
    # Обновляем только те поля, которые пришли в запросе
    for field, value in changes.items():
        setattr(db_region, field, value)

    try:
        await session.commit()
        await session.refresh(db_region)
        return db_region
    except Exception as e:
        await session.rollback()
        raise HTTPException(status_code=400, detail=str(e))


async def get_region_full_details(session: AsyncSession, region_id: int) -> Optional[dict]:
    """Возвращает детали региона с районами и локациями"""
    result = await session.execute(
        select(Region)
        .options(
            selectinload(Region.districts)
        )
        .where(Region.id == region_id)
    )
    region = result.scalars().first()
    if not region:
        return None

    # Получаем все локации для региона одним запросом (district-based + standalone)
    district_ids = [d.id for d in region.districts]
    from sqlalchemy import or_
    location_filter = []
    if district_ids:
        location_filter.append(Location.district_id.in_(district_ids))
    location_filter.append(
        (Location.region_id == region_id) & (Location.district_id.is_(None))
    )
    locations_result = await session.execute(
        select(Location).where(or_(*location_filter))
    )
    all_locations = locations_result.scalars().all()

    # Создаем словарь для быстрого доступа к локациям
    locations_by_id = {loc.id: {
        "id": loc.id,
        "name": loc.name,
        "type": loc.type,
        "image_url": loc.image_url,
        "recommended_level": loc.recommended_level,
        "quick_travel_marker": loc.quick_travel_marker,
        "no_quick_move": getattr(loc, 'no_quick_move', False),
        "is_port": bool(getattr(loc, 'is_port', False)),
        "is_sea_zone": bool(getattr(loc, 'is_sea_zone', False)),
        "port_sea_zone_id": getattr(loc, 'port_sea_zone_id', None),
        "is_customs": bool(getattr(loc, 'is_customs', False)),
        "is_pirate_haven": bool(getattr(loc, 'is_pirate_haven', False)),
        "description": loc.description,
        "parent_id": loc.parent_id,
        "marker_type": loc.marker_type,
        "map_icon_url": loc.map_icon_url,
        "map_x": loc.map_x,
        "map_y": loc.map_y,
        "sort_order": loc.sort_order,
        "children": []
    } for loc in all_locations}

    # Строим дерево локаций
    root_locations = []
    for loc in all_locations:
        if loc.parent_id is None:
            root_locations.append(locations_by_id[loc.id])
        else:
            parent = locations_by_id.get(loc.parent_id)
            if parent:
                parent["children"].append(locations_by_id[loc.id])

    # Получаем данные для entrance_location, если он задан
    entrance_location = None
    if region.entrance_location_id is not None:
        entrance_location = locations_by_id.get(region.entrance_location_id)
        # Если нужно вернуть только id и name, можно использовать:
        # entrance_location = {"id": entrance_location["id"], "name": entrance_location["name"]} if entrance_location else None

    # Формируем данные по районам
    districts_data = []
    for district in sorted(region.districts, key=lambda d: d.sort_order):
        district_root_locations = sorted(
            [
                loc for loc in root_locations
                if loc["id"] in [l.id for l in all_locations if l.district_id == district.id]
            ],
            key=lambda loc: loc["sort_order"],
        )
        entrance_location = None
        if district.entrance_location_id:
            entrance_location = locations_by_id.get(district.entrance_location_id)

        districts_data.append({
            "id": district.id,
            "name": district.name,
            "description": district.description,
            "parent_district_id": district.parent_district_id,
            "entrance_location": entrance_location,
            "recommended_level": district.recommended_level,
            "marker_type": district.marker_type,
            "x": district.x,
            "y": district.y,
            "image_url": district.image_url,
            "map_icon_url": district.map_icon_url,
            "map_image_url": district.map_image_url,
            "sort_order": district.sort_order,
            "locations": district_root_locations
        })

    # Build unified map_items list combining ALL locations and districts
    # (including those without coordinates — the frontend handles placed/unplaced separation)
    map_items = []
    # FEAT-207: public closed marks (no viewer: «Закрыто: X» / «Закрыто» for a secret faction); tolerant
    closed = await faction_read.access_marks(session, faction_read.ACCESS_LOCATION, [loc.id for loc in all_locations])
    for loc in all_locations:
        map_items.append({
            "access_label": closed[loc.id].label if loc.id in closed else None,
            "id": loc.id,
            "name": loc.name,
            "type": "location",
            "map_icon_url": loc.map_icon_url,
            "map_x": loc.map_x,
            "map_y": loc.map_y,
            "marker_type": loc.marker_type,
            "image_url": loc.image_url,
            "district_id": loc.district_id,
            "sort_order": loc.sort_order,
            "recommended_level": loc.recommended_level,
        })
    for district in sorted(region.districts, key=lambda d: d.sort_order):
        map_items.append({
            "id": district.id,
            "name": district.name,
            "type": "district",
            "map_icon_url": district.map_icon_url,
            "map_x": district.x,
            "map_y": district.y,
            "marker_type": district.marker_type,
            "image_url": district.image_url,
            "map_image_url": district.map_image_url,
            "parent_district_id": district.parent_district_id,
            "sort_order": district.sort_order,
            "recommended_level": district.recommended_level,
        })

    # Получаем neighbor_edges для всех локаций региона
    all_location_ids = [loc.id for loc in all_locations]
    neighbor_edges = []
    if all_location_ids:
        neighbors_result = await session.execute(
            select(LocationNeighbor).where(
                LocationNeighbor.location_id.in_(all_location_ids),
                LocationNeighbor.neighbor_id.in_(all_location_ids)
            )
        )
        all_neighbors = neighbors_result.scalars().all()
        # Both rows of a link store the same waypoints in (min_id -> max_id)
        # order: the path editor canonicalizes the draw direction and
        # add_neighbor / update_neighbor_path write one list to both rows.
        # So the waypoints are never reversed here; the (min, max) row is
        # preferred, the other one is only a fallback for a one-way link.
        edges_by_pair: Dict[Tuple[int, int], dict] = {}
        for n in all_neighbors:
            edge = (min(n.location_id, n.neighbor_id), max(n.location_id, n.neighbor_id))
            canonical = n.location_id < n.neighbor_id
            current = edges_by_pair.get(edge)
            if current is None or (canonical and not current["_canonical"]):
                edges_by_pair[edge] = {
                    "from_id": edge[0],
                    "to_id": edge[1],
                    "energy_cost": n.energy_cost,
                    "path_data": n.path_data,
                    "_canonical": canonical,
                }
        for item in edges_by_pair.values():
            item.pop("_canonical")
            neighbor_edges.append(item)

    # Получаем стрелки переходов для региона
    arrows_result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.region_id == region_id)
    )
    arrows = arrows_result.scalars().all()

    # Получаем имена целевых регионов для стрелок
    target_region_ids = [a.target_region_id for a in arrows]
    target_region_names = {}
    if target_region_ids:
        target_regions_result = await session.execute(
            select(Region.id, Region.name).where(Region.id.in_(target_region_ids))
        )
        for row in target_regions_result:
            target_region_names[row[0]] = row[1]

    # Batch-query paired arrow neighbors for cross-region highlighting
    paired_arrow_ids = [a.paired_arrow_id for a in arrows if a.paired_arrow_id]
    paired_arrow_location_map: Dict[int, list] = {}  # paired_arrow_id -> [location_id, ...]
    if paired_arrow_ids:
        paired_an_result = await session.execute(
            select(ArrowNeighbor).where(ArrowNeighbor.arrow_id.in_(paired_arrow_ids))
        )
        for pan in paired_an_result.scalars().all():
            paired_arrow_location_map.setdefault(pan.arrow_id, []).append(pan.location_id)

    # Добавляем стрелки в map_items
    arrow_ids = []
    for arrow in arrows:
        target_name = target_region_names.get(arrow.target_region_id, "")
        display_name = arrow.label if arrow.label else f"\u2192 {target_name}"
        paired_location_ids = paired_arrow_location_map.get(arrow.paired_arrow_id, []) if arrow.paired_arrow_id else []
        map_items.append({
            "id": arrow.id,
            "name": display_name,
            "type": "arrow",
            "map_icon_url": None,
            "map_x": arrow.x,
            "map_y": arrow.y,
            "marker_type": None,
            "image_url": None,
            "target_region_id": arrow.target_region_id,
            "target_region_name": target_name,
            "paired_arrow_id": arrow.paired_arrow_id,
            "paired_location_ids": paired_location_ids,
            "rotation": arrow.rotation,
        })
        arrow_ids.append(arrow.id)

    # Получаем arrow_edges
    arrow_edges = []
    if arrow_ids:
        arrow_neighbors_result = await session.execute(
            select(ArrowNeighbor).where(ArrowNeighbor.arrow_id.in_(arrow_ids))
        )
        for an in arrow_neighbors_result.scalars().all():
            arrow_edges.append({
                "location_id": an.location_id,
                "arrow_id": an.arrow_id,
                "energy_cost": an.energy_cost,
                "path_data": an.path_data,
            })

    return {
        "id": region.id,
        "country_id": region.country_id,
        "name": region.name,
        "description": region.description,
        "image_url": region.image_url,
        "map_image_url": region.map_image_url,
        # Возвращаем объект локации вместо простого id
        "entrance_location": entrance_location,
        "jail_location_id": getattr(region, "jail_location_id", None),  # FEAT-198
        "leader_id": region.leader_id,
        "x": region.x,
        "y": region.y,
        "districts": districts_data,
        "map_items": map_items,
        "neighbor_edges": neighbor_edges,
        "arrow_edges": arrow_edges,
    }


# -------------------------------
#   DISTRICT
# -------------------------------
async def create_district(session: AsyncSession, district: DistrictCreate) -> District:
    """Создает новый район"""
    db_district = District(
        name=district.name,
        description=district.description,
        region_id=district.region_id,
        entrance_location_id=district.entrance_location_id,
        recommended_level=district.recommended_level,
        marker_type=district.marker_type or "safe",
        x=district.x,
        y=district.y,
        image_url=district.image_url or "",  # Используем пустую строку вместо None
        map_icon_url=district.map_icon_url,
        parent_district_id=district.parent_district_id,
    )
    
    session.add(db_district)
    await session.commit()
    await session.refresh(db_district)
    
    # Получаем район со всеми связанными данными
    stmt = select(District).where(District.id == db_district.id).options(
        selectinload(District.locations)
    )
    result = await session.execute(stmt)
    district_with_relations = result.scalar_one_or_none()
    
    return district_with_relations

async def update_district(session: AsyncSession, district_id: int, data) -> District:
    result = await session.execute(
        select(District)
        .options(
            selectinload(District.entrance_location_detail),
            selectinload(District.locations)  # добавляем eager‑loading для locations
        )
        .where(District.id == district_id)
    )
    db_district = result.scalars().first()
    if not db_district:
        raise HTTPException(status_code=404, detail="District not found")
    
    # Обновление полей — используем exclude_unset чтобы отличить "не передано" от "передано как null"
    update_fields = data.dict(exclude_unset=True) if hasattr(data, 'dict') else {}
    for field in ('name', 'description', 'image_url', 'recommended_level',
                  'entrance_location_id', 'x', 'y', 'map_icon_url',
                  'parent_district_id', 'marker_type', 'map_image_url'):
        if field in update_fields:
            setattr(db_district, field, update_fields[field])

    await session.commit()
    await session.refresh(db_district)
    return db_district

# -------------------------------
#   LOCATION
# -------------------------------
async def create_location(session: AsyncSession, location_data: LocationCreate) -> Location:
    try:
        print("=== Начало создания локации ===")
        print(f"Входные данные: {location_data}")

        # Validate: must have either district_id or region_id
        if not location_data.district_id and not location_data.region_id:
            raise HTTPException(
                status_code=400,
                detail="Необходимо указать district_id или region_id"
            )

        # Создаем словарь с данными локации
        location_dict = location_data.dict()
        print(f"Преобразованные данные: {location_dict}")

        # Устанавливаем значения по умолчанию
        location_dict['type'] = 'location'
        location_dict['image_url'] = location_dict.get('image_url', '')
        location_dict['description'] = location_dict.get('description', '')
        location_dict['recommended_level'] = location_dict.get('recommended_level', 1)
        location_dict['quick_travel_marker'] = location_dict.get('quick_travel_marker', False)
        location_dict['no_quick_move'] = location_dict.get('no_quick_move', False)
        # is_port / is_sea_zone are NOT NULL — null on create means "no".
        location_dict['is_port'] = bool(location_dict.get('is_port'))
        location_dict['is_sea_zone'] = bool(location_dict.get('is_sea_zone'))
        location_dict['port_sea_zone_id'] = location_dict.get('port_sea_zone_id') or None
        # FEAT-216: is_customs is NOT NULL as well — null on create means "not a post".
        location_dict['is_customs'] = bool(location_dict.get('is_customs'))
        # FEAT-217: is_pirate_haven is NOT NULL as well — null on create means "not a haven".
        location_dict['is_pirate_haven'] = bool(location_dict.get('is_pirate_haven'))
        await validate_sea_fields(session, None, location_dict)
        await validate_customs_flag(session, None, location_dict)
        validate_pirate_haven_flag(None, location_dict)
        print(f"Данные после установки значений по умолчанию: {location_dict}")

        # Создаем новую локацию
        print("Создание объекта Location...")
        new_location = Location(**location_dict)
        print(f"Объект Location создан: {new_location.__dict__}")
        
        print("Добавление в сессию...")
        session.add(new_location)
        
        print("Выполнение commit...")
        await session.commit()
        
        print("Обновление объекта...")
        await session.refresh(new_location)
        print(f"Локация создана с ID: {new_location.id}")

        # Если есть parent_id, обновляем тип родительской локации
        if new_location.parent_id:
            print(f"Обновление типа родительской локации (ID: {new_location.parent_id})")
            parent = await get_location_by_id(session, new_location.parent_id)
            if parent:
                print("Родительская локация найдена, обновляем тип на subdistrict")
                parent.type = 'subdistrict'
                await session.commit()
                await session.refresh(parent)
                print("Тип родительской локации обновлен")

        print("=== Создание локации завершено успешно ===")
        return new_location
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        print(f"=== ОШИБКА при создании локации ===")
        print(f"Тип ошибки: {type(e)}")
        print(f"Текст ошибки: {str(e)}")
        print(f"Traceback:")
        import traceback
        traceback.print_exc()
        await session.rollback()
        raise HTTPException(status_code=500, detail=str(e))

async def update_location(session: AsyncSession, location_id: int, location_data) -> Location:
    """Обновляет локацию"""
    try:
        # Получаем локацию
        result = await session.execute(select(Location).where(Location.id == location_id))
        location = result.scalars().first()
        if not location:
            raise HTTPException(status_code=404, detail="Location not found")
        
        # Обновляем только те поля, которые пришли в запросе
        update_data = location_data.dict(exclude_unset=True)
        
        # Устанавливаем значения по умолчанию для обязательных полей
        if 'image_url' in update_data and update_data['image_url'] is None:
            update_data['image_url'] = ""
        if 'description' in update_data and update_data['description'] is None:
            update_data['description'] = ""
        # is_starting is NOT NULL — an explicit null in the body means "leave as is".
        if 'is_starting' in update_data and update_data['is_starting'] is None:
            update_data.pop('is_starting')
        # FEAT-213: is_port / is_sea_zone are NOT NULL too — an explicit null means "leave as is";
        # port_sea_zone_id: null = leave as is, 0 = clear. Then the §3.12 sea rules (409).
        for flag in ('is_port', 'is_sea_zone', 'port_sea_zone_id', 'is_customs', 'is_pirate_haven'):
            if flag in update_data and update_data[flag] is None:
                update_data.pop(flag)
        if update_data.get('port_sea_zone_id') == 0:
            update_data['port_sea_zone_id'] = None
        # FEAT-250: a rename without a new genitive clears the old one (the auto / case-free form takes over)
        if ('name_genitive' not in update_data and update_data.get('name') is not None
                and update_data['name'] != location.name):
            update_data['name_genitive'] = None
        await validate_sea_fields(session, location, update_data)
        await validate_customs_flag(session, location, update_data)
        validate_pirate_haven_flag(location, update_data)

        for field, value in update_data.items():
            setattr(location, field, value)
        
        await session.commit()
        await session.refresh(location)
        return location
    except HTTPException:
        await session.rollback()
        raise
    except Exception as e:
        await session.rollback()
        print(f"Ошибка при обновлении локации: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

async def get_location_by_id(session: AsyncSession, location_id: int) -> Optional[Location]:
    result = await session.execute(select(Location).where(Location.id == location_id))
    return result.scalars().first()


# -------------------------------
#   NEIGHBORS
# -------------------------------
async def add_neighbor(session: AsyncSession, location_id: int, neighbor_id: int, energy_cost: int, path_data=None) -> dict:
    """Добавляет соседа к локации"""
    # FEAT-213 (G4): no transitions for a deck, sea zones link only to zones (409).
    await check_neighbor_links(session, location_id, [neighbor_id])
    # Сериализуем path_data в формат для JSON-колонки
    path_data_json = [{"x": wp["x"], "y": wp["y"]} for wp in path_data] if path_data else None

    # Проверяем, существует ли уже такая связь
    forward_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == location_id,
            LocationNeighbor.neighbor_id == neighbor_id
        )
    )
    existing_forward = forward_result.scalars().first()

    if existing_forward:
        # Если связь уже существует, обновляем energy_cost и path_data
        existing_forward.energy_cost = energy_cost
        existing_forward.path_data = path_data_json
    else:
        # Иначе создаем новую связь
        forward = LocationNeighbor(
            location_id=location_id,
            neighbor_id=neighbor_id,
            energy_cost=energy_cost,
            path_data=path_data_json
        )
        session.add(forward)

    # То же самое для обратной связи
    reverse_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == neighbor_id,
            LocationNeighbor.neighbor_id == location_id
        )
    )
    existing_reverse = reverse_result.scalars().first()

    if existing_reverse:
        existing_reverse.energy_cost = energy_cost
        existing_reverse.path_data = path_data_json
    else:
        reverse = LocationNeighbor(
            location_id=neighbor_id,
            neighbor_id=location_id,
            energy_cost=energy_cost,
            path_data=path_data_json
        )
        session.add(reverse)

    # Сохраняем изменения
    await session.commit()

    # Возвращаем информацию о созданной связи
    return {
        "location_id": location_id,
        "neighbor_id": neighbor_id,
        "energy_cost": energy_cost,
        "path_data": path_data_json
    }


async def update_neighbor_cost(
    session: AsyncSession, from_id: int, to_id: int, energy_cost: int
) -> Optional[dict]:
    """
    Обновляет energy_cost на обоих направлениях связи, сохраняя path_data.

    Отличается от add_neighbor тем, что не трогает нарисованные waypoints:
    add_neighbor записывает path_data безусловно и обнуляет его, если он не
    передан. Возвращает None, если связи не существует.
    """
    forward_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == from_id,
            LocationNeighbor.neighbor_id == to_id
        )
    )
    forward = forward_result.scalars().first()

    reverse_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == to_id,
            LocationNeighbor.neighbor_id == from_id
        )
    )
    reverse = reverse_result.scalars().first()

    if not forward and not reverse:
        return None

    if forward:
        forward.energy_cost = energy_cost
    if reverse:
        reverse.energy_cost = energy_cost

    await session.commit()

    return {
        "from_id": from_id,
        "to_id": to_id,
        "energy_cost": energy_cost,
        "path_data": (forward.path_data if forward else reverse.path_data),
    }


async def update_neighbor_path(session: AsyncSession, from_id: int, to_id: int, path_data: list) -> Optional[dict]:
    """Обновляет path_data на обоих направлениях связи соседей"""
    # FEAT-213 (G4): no transitions for a deck, sea zones link only to zones (409).
    await check_neighbor_links(session, from_id, [to_id])
    path_data_json = [{"x": wp["x"], "y": wp["y"]} for wp in path_data] if path_data is not None else None

    # Ищем прямую связь
    forward_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == from_id,
            LocationNeighbor.neighbor_id == to_id
        )
    )
    forward = forward_result.scalars().first()

    # Ищем обратную связь
    reverse_result = await session.execute(
        select(LocationNeighbor).where(
            LocationNeighbor.location_id == to_id,
            LocationNeighbor.neighbor_id == from_id
        )
    )
    reverse = reverse_result.scalars().first()

    # Если нет ни одной связи — соседства не существует
    if not forward and not reverse:
        return None

    # Обновляем path_data на обоих направлениях
    if forward:
        forward.path_data = path_data_json
    if reverse:
        reverse.path_data = path_data_json

    await session.commit()

    energy_cost = forward.energy_cost if forward else reverse.energy_cost
    return {
        "from_id": from_id,
        "to_id": to_id,
        "energy_cost": energy_cost,
        "path_data": path_data_json,
    }


async def get_location_details(session: AsyncSession, location_id: int) -> Optional[dict]:
    result = await session.execute(select(Location).where(Location.id == location_id))
    loc = result.scalars().first()
    if not loc:
        return None

    # Получаем соседей
    neighbors_result = await session.execute(
        select(LocationNeighbor).where(LocationNeighbor.location_id == location_id)
    )
    neighbors = neighbors_result.scalars().all()

    # Получаем дочерние локации
    children_result = await session.execute(
        select(Location).where(Location.parent_id == location_id)
    )
    children = children_result.scalars().all()

    # Формируем и возвращаем результат
    return {
        "id": loc.id,
        "name": loc.name,
        "type": loc.type,
        "parent_id": loc.parent_id,
        "description": loc.description,
        "image_url": loc.image_url,
        "recommended_level": loc.recommended_level,
        "quick_travel_marker": loc.quick_travel_marker,
        "no_quick_move": getattr(loc, 'no_quick_move', False),
        "is_port": bool(getattr(loc, 'is_port', False)),
        "is_sea_zone": bool(getattr(loc, 'is_sea_zone', False)),
        "port_sea_zone_id": getattr(loc, 'port_sea_zone_id', None),
        "is_customs": bool(getattr(loc, 'is_customs', False)),
        "is_pirate_haven": bool(getattr(loc, 'is_pirate_haven', False)),
        "district_id": loc.district_id,
        "region_id": loc.region_id,
        "marker_type": loc.marker_type,
        "map_icon_url": loc.map_icon_url,
        "is_starting": bool(getattr(loc, 'is_starting', False)),
        "starting_blurb": getattr(loc, 'starting_blurb', None),
        "name_genitive": getattr(loc, 'name_genitive', None),  # FEAT-250
        # is_auto_arrow lets the admin editor show arrow transitions read-only
        # instead of re-saving them as manual links (that created duplicates).
        "neighbors": [
            {
                "neighbor_id": n.neighbor_id,
                "energy_cost": n.energy_cost,
                "is_auto_arrow": bool(n.is_auto_arrow),
            }
            for n in neighbors
        ],
        "children": [
            {
                "id": c.id,
                "name": c.name,
                "type": c.type,
                "image_url": c.image_url
            }
            for c in children
        ]
    }

# -------------------------------
#   POSTS
# -------------------------------
async def create_post(session: AsyncSession, post_data: PostCreate, *, count_as_written: bool = False,
                      skill_plan=None, before_commit=None) -> Post:
    """Insert a post (one commit). FEAT-238: ``count_as_written`` — a post WRITTEN by the player (location
    composer), bumps the author's ``character_post_counters.post_seq`` in the same commit and adds the
    ``post_skill_uses`` rows of ``skill_plan`` (``post_skills.SkillPlan``). Auto-posts (gathering start,
    quick move, NPC posts) keep the defaults and do not count."""
    new_post = Post(
        character_id=post_data.character_id,
        location_id=post_data.location_id,
        content=post_data.content,
        post_type=getattr(post_data, "post_type", "regular") or "regular",
    )
    session.add(new_post)
    if count_as_written:
        await session.flush()
        post_seq = await post_skills.bump_post_counter(session, post_data.character_id)
        if skill_plan is not None and not skill_plan.empty:
            session.add_all(post_skills.use_models(skill_plan, new_post.id, post_seq))
    if before_commit is not None:
        # FEAT-249 stage 3: an action that must succeed or fail with the post («Вскрыть письмо»)
        await session.flush()
        await before_commit(session, new_post.id)
    await session.commit()
    await session.refresh(new_post)
    return new_post

async def create_action_gates(
    session: AsyncSession, character_id: int, location_id: int,
    post_id: int, gate_list: list,
) -> int:
    """Create open action gates for an intent post (FEAT-145 v2). One gate per
    (action_type, target). Returns the number of gates created."""
    from models import ActionGate
    gates = []
    for g in gate_list:
        at = g["action_type"]
        if at not in GATED_POST_TYPES:
            continue
        for tref in (g["targets"] or [None]):
            gates.append(ActionGate(
                character_id=character_id, location_id=location_id, post_id=post_id,
                action_type=at, target_ref=tref, status="open",
            ))
    for g in gates:
        session.add(g)
    if gates:
        await session.commit()
    return len(gates)


async def open_gates_detail(session, character_id: int, location_id: int) -> dict:
    """Open gates grouped as {action_type: [target_ref, ...]} for a character on a
    location (FEAT-145 v2) — drives per-target UI (attackable mobs, talkable NPCs)."""
    res = await session.execute(
        text(
            "SELECT action_type, target_ref FROM action_gates "
            "WHERE character_id = :c AND location_id = :l AND status = 'open'"
        ),
        {"c": character_id, "l": location_id},
    )
    out: dict = {}
    for at, tref in res.fetchall():
        out.setdefault(at, []).append(tref)
    return out


def _gate_match_clause(character_id, location_id, action_type, target_ref):
    from models import ActionGate
    q = select(ActionGate).where(
        ActionGate.character_id == character_id,
        ActionGate.location_id == location_id,
        ActionGate.action_type == action_type,
        ActionGate.status == "open",
    )
    if target_ref is not None:
        q = q.where(
            (ActionGate.target_ref == target_ref) | (ActionGate.target_ref.is_(None))
        )
    return q


async def check_action_gate(session, character_id, location_id, action_type, target_ref=None) -> bool:
    """Is there an open gate for this action (and target)? (FEAT-145)"""
    res = await session.execute(
        _gate_match_clause(character_id, location_id, action_type, target_ref).limit(1)
    )
    return res.scalars().first() is not None


async def consume_action_gate(session, character_id, location_id, action_type, target_ref=None) -> bool:
    """Consume one matching open gate. Returns True if one was consumed.

    FEAT-237 stage 3 review: the row is read with ``FOR UPDATE`` so two concurrent consumes
    (two quick «Напасть» clicks, two tabs) cannot both spend the same gate — the second one
    waits for the first commit and then sees the gate as consumed. (No-op on SQLite tests.)"""
    res = await session.execute(
        _gate_match_clause(character_id, location_id, action_type, target_ref)
        .limit(1).with_for_update()
    )
    gate = res.scalars().first()
    if not gate:
        return False
    gate.status = "consumed"
    gate.consumed_at = datetime.utcnow()
    await session.commit()
    return True


async def open_gate_types(session, character_id: int, location_id: int) -> list:
    """Action types the character currently has an open gate for on a location
    (FEAT-145) — the frontend uses this to enable gated actions."""
    res = await session.execute(
        text(
            "SELECT DISTINCT action_type FROM action_gates "
            "WHERE character_id = :c AND location_id = :l AND status = 'open'"
        ),
        {"c": character_id, "l": location_id},
    )
    return [r[0] for r in res.fetchall()]


async def gates_for_posts(session, post_ids: list) -> dict:
    """{post_id: {action_type: count}} for a set of posts (FEAT-145 item 7) — used
    to show the intent-gate marks under each post."""
    if not post_ids:
        return {}
    from sqlalchemy import bindparam
    res = await session.execute(
        text(
            "SELECT post_id, action_type, COUNT(*) AS c FROM action_gates "
            "WHERE post_id IN :ids GROUP BY post_id, action_type"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": list(post_ids)},
    )
    out: dict = {}
    for pid, at, c in res.fetchall():
        if pid is not None:
            out.setdefault(int(pid), {})[at] = int(c)
    return out


async def expire_action_gates(session, character_id: int, location_id: int) -> int:
    """Expire a character's open gates on a location when they leave it (FEAT-145).

    Returns how many gates THIS call expired — naturally 0 on a repeat, which
    is what makes the shared cleanup endpoint (FEAT-162 §3.8) idempotent.
    Only `open` gates are touched; `consumed` and `expired` ones are history.
    """
    res = await session.execute(
        text(
            "UPDATE action_gates SET status='expired' "
            "WHERE character_id = :c AND location_id = :l AND status = 'open'"
        ),
        {"c": character_id, "l": location_id},
    )
    await session.commit()
    return int(res.rowcount or 0)


async def expire_gate_requests(session, character_id: int, location_id: int) -> int:
    """Expire a character's **pending** gate requests on a location when they
    leave it (FEAT-159, section 3.8).

    Leaving the location is the event that kills gates
    (``expire_action_gates``), so a request that outlived it must not become a
    way to resurrect one. This is the proactive half of that rule — it also
    keeps the moderation queue free of dead work; the defensive half is the
    "character is still in the location" re-check inside
    ``review_gate_request``.
    """
    res = await session.execute(
        text(
            "UPDATE post_gate_requests SET status='expired', reviewed_at=NOW() "
            "WHERE character_id = :c AND location_id = :l AND status = 'pending'"
        ),
        {"c": character_id, "l": location_id},
    )
    await session.commit()
    return int(res.rowcount or 0)


async def gate_list_for_post(session, post_id: int) -> list:
    """The gates a post has ALREADY bought, as a gate list of
    ``{"action_type", "targets"}`` ready for ``required_symbols_for_gates``.

    **Every status counts — ``open``, ``consumed`` and ``expired``.** Gates
    expire when their character leaves the location
    (``expire_action_gates``), so counting only ``open`` rows would mean: buy
    five gates, step next door and back, and the text that paid for them is
    suddenly free again. The post bought those gates; the budget stays spent.
    """
    rows = (await session.execute(
        text("SELECT action_type, target_ref FROM action_gates WHERE post_id = :pid"),
        {"pid": post_id},
    )).fetchall()
    return merge_gate_lists([
        {"action_type": at, "targets": [tref]} for at, tref in rows
    ])


def _decode_gates_json(raw) -> list:
    """``post_gate_requests.gates`` as a gate list, whatever the driver handed
    back (MySQL JSON arrives as a decoded list through the ORM but as a string
    through ``text()``). Never raises: a malformed payload degrades to an empty
    list, which only ever makes a budget check *stricter* than reality if it
    hides gates, and cannot grant anything on its own."""
    if raw is None:
        return []
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            logger.warning("post_gate_requests.gates is not valid JSON: %r", raw[:200])
            return []
    if not isinstance(raw, list):
        return []
    out = []
    for g in raw:
        if not isinstance(g, dict):
            continue
        at = g.get("action_type")
        if at is None:
            continue
        targets = []
        for t in (g.get("targets") or []):
            try:
                targets.append(None if t is None else int(t))
            except (TypeError, ValueError):
                continue
        out.append({"action_type": at, "targets": targets})
    return out


async def pending_gate_requests_for_post(session, post_id: int) -> list:
    """``[(request_id, gate_list), ...]`` of the post's **pending** gate
    requests (FEAT-159, section 3.6 rule 2).

    They count toward the symbol budget even though no ``action_gates`` row
    exists yet: otherwise two edits in a row, each filing a request and each
    validated against an unchanged ``action_gates``, would double the budget
    through the request queue instead of through the gate table.
    """
    rows = (await session.execute(
        text(
            "SELECT id, gates FROM post_gate_requests "
            "WHERE post_id = :pid AND status = 'pending'"
        ),
        {"pid": post_id},
    )).fetchall()
    return [(int(rid), _decode_gates_json(raw)) for rid, raw in rows]


async def pending_gates_for_posts(session, post_ids: list) -> dict:
    """``{post_id: {action_type: count}}`` of gates awaiting moderation
    (FEAT-159, T10) — the counterpart of ``gates_for_posts`` for requests that
    have not been approved yet, so the client can mark a post «на рассмотрении».

    One batch query for the whole feed, like ``gates_for_posts``; a per-post
    query here would put N round-trips on every location page. Only ``pending``
    rows are surfaced: approved requests already show up through
    ``action_gates``, and rejected / expired ones grant nothing.

    The count is the number of *targets* per action type, matching how
    ``gates_for_posts`` counts one ``action_gates`` row per target.
    """
    if not post_ids:
        return {}
    from sqlalchemy import bindparam
    rows = (await session.execute(
        text(
            "SELECT post_id, gates FROM post_gate_requests "
            "WHERE post_id IN :ids AND status = 'pending'"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": list(post_ids)},
    )).fetchall()
    out: dict = {}
    for pid, raw in rows:
        if pid is None:
            continue
        bucket = out.setdefault(int(pid), {})
        for g in _decode_gates_json(raw):
            at = g["action_type"]
            bucket[at] = bucket.get(at, 0) + max(1, len(g["targets"]))
    return out


async def expire_action_gates_for_post(session, post_id: int) -> None:
    """Revoke rights granted by a post that is being removed (FEAT-158).

    Only `open` gates are expired: `consumed` rows stay as the audit trail of an
    action that already fired. Intentionally does NOT commit — the caller deletes
    the post in the same transaction, so revocation and deletion are atomic.
    """
    await session.execute(
        text(
            "UPDATE action_gates SET status='expired' "
            "WHERE post_id = :p AND status = 'open'"
        ),
        {"p": post_id},
    )


# FEAT-159: how long after PUBLICATION a post stays editable by its author.
POST_EDIT_WINDOW_HOURS = 1
# FEAT-243: how long after PUBLICATION a forgotten quest chip may still be added by an edit. A rule of the
# quests, not of editing: it binds admins too (they bypass the edit window, not this one).
POST_QUEST_CHIP_ADD_WINDOW_HOURS = 1
MSG_POST_QUEST_ADD_WINDOW = "Добавить задание в пост можно только в течение часа после публикации"
MSG_POST_QUEST_REMOVE = "Задания, уже выбранные в посте, нельзя снять или заменить"
MSG_POST_QUEST_NOT_OWNER = "Добавить задание в пост может только его автор"
MSG_POST_QUEST_TAKEN_AFTER = "Задание «{title}» взято после публикации поста — в этот пост его не засчитать"
MSG_POST_QUEST_ALREADY = "Это задание уже засчитано в этот пост"
# FEAT-243 review (PM decision 2): the free characters of a post are credited to `write_chars*` chips ONCE —
# at publication, or by the first edit that adds such chips (several added together split evenly). A post that
# already holds a `write_chars*` chip takes no more of them: its characters are counted already, a later chip
# would credit them twice (receipts do not store the amounts, so «the remainder» is not known — refuse).
MSG_POST_QUEST_CHARS_TWICE = ("Символы этого поста уже засчитаны в задание на символы — задание «{title}» "
                              "в этот пост не добавить")


async def edit_post(
    session: AsyncSession,
    post_id: int,
    content: str,
    user_id: int,
    is_admin: bool,
    gates: Optional[list] = None,
    quest_objective_ids: Optional[list] = None,
    transitions_out: Optional[list] = None,
) -> dict:
    """Edit a post's text (FEAT-159). Returns the PostEditResponse dict.

    **FEAT-243 — quest chips added by an edit.** ``quest_objective_ids`` is the
    post's FULL chip set as the client wants it (``None`` = untouched, old
    clients): it must contain every chip already recorded (400 otherwise —
    add-only), the rest are new. New chips: the author only, within
    ``POST_QUEST_CHIP_ADD_WINDOW_HOURS`` of publication (admins too), eligible
    exactly as at publication (``select_post_quest_objectives`` over the post's
    location and its granted gates) and taken no later than the post. They are
    recorded and credited (the same events as at publication, the same
    ``rpq:`` / ``rpc:`` receipts) in the SAME commit as the edit; quest
    transitions go to ``transitions_out`` for the caller to notify after it.
    The symbol budget of every edit is the publication one
    (``required_symbols_for_post``): all gates + all chips + 300 per skill.

    Authorisation and the two limits (see FEAT-159 sections 3.3 / 3.4):

    * role ``admin`` (moderators explicitly excluded — the caller must not use
      ``get_admin_user``) bypasses both limits **unconditionally**: on their own
      posts as well as on other people's. This branch is therefore evaluated
      *before* the ownership branch;
    * the post's author, when not an admin, may edit it **only** while nobody
      has posted after it in that location and **only** within
      ``POST_EDIT_WINDOW_HOURS`` of publication;
    * anybody else gets 403.

    The minimum-length check applies to everyone, admins included — the bypass
    covers the two editing limits, not content validation.

    ``edited_by_admin`` in the response is ``not is_owner``: an admin editing
    their **own** post is the author, so the post is marked plainly «изменено»,
    not «изменено администратором». ``get_post_details`` derives the same flag
    the same way (editor vs author).

    Both limits are re-checked here, server-side, at save time, inside the same
    transaction as the UPDATE — the client-side check is a convenience, not the
    rule. Two details are load-bearing:

    * "nobody posted after it" uses ``id >``, not ``created_at >``. ``posts.id``
      is a monotonic autoincrement and orders the feed exactly
      (``get_posts_by_location`` sorts by ``id DESC``), so two posts sharing a
      one-second ``TIMESTAMP`` cannot slip through.
    * the hour is evaluated **by MySQL against NOW()**, never in Python.
      ``posts.created_at`` is a naive MySQL ``TIMESTAMP``; comparing it to
      ``datetime.now(timezone.utc)`` is the classic naive/aware bug and would
      silently shift the window by the container's UTC offset. The window is
      measured from ``created_at`` and never consults ``edited_at``, so repeated
      edits cannot extend it.

    **Accepted residual race.** The ``FOR UPDATE`` lock is taken on the post row
    only, not on the location. Locking the location would serialise all posting
    there to protect a check that only this endpoint reads. The remaining window
    is one player pressing Save in the milliseconds while another player's post
    commits: the edit can land a moment after a reply appears. The consequence
    is cosmetic and this is a deliberate trade, not an oversight.

    XP is **not** recomputed and no XP background task is scheduled — XP was
    awarded at publication, and recomputing it would make "keep appending text"
    a farming route.

    The symbol budget is re-checked here over the post's ENTIRE gate set
    (section 3.6): every ``action_gates`` row of **every** status, plus the
    gates inside any **pending** ``post_gate_requests`` row, plus the gates
    being requested now — merged by ``action_type`` with a union of targets.
    Validating only the newly requested gates is the single most exploitable
    path in this feature: a 1000-character post that already spent its budget on
    five gates could otherwise "add" five more for free.

    **FEAT-160 — history.** Immediately before the ``UPDATE``, and inside the
    same transaction, the text being replaced is snapshotted into
    ``post_versions``. A failure rolls both back together: no edit without its
    record, no record without its edit. Submitting byte-identical content is a
    no-op — no version row, no ``edited_at`` move, still 200 — so that opening
    and saving the editor cannot manufacture a fake «изменено». A gate request
    is not part of that short circuit and is still filed.

    **Phase B — retro-added gates never fire here.** ``gates`` are *requested*,
    not granted: this function writes a ``post_gate_requests`` row and
    deliberately never calls ``create_action_gates``. The mechanic unlocks only
    when an admin approves the request. Gates the post already owns cannot be
    named, changed or removed through this path at all.
    """
    post_row = (await session.execute(
        text(
            # FEAT-160: `content`, `edited_at` and `edited_by_user_id` are read by
            # the SAME query that already locks the row — the history write below
            # needs them, and fetching them here costs no extra query and no
            # extra lock.
            "SELECT id, character_id, location_id, created_at, content, "
            "       edited_at, edited_by_user_id, "
            "       (created_at > NOW() - INTERVAL :hours HOUR) AS within_window, "
            "       (created_at > NOW() - INTERVAL :qhours HOUR) AS quest_window "
            "FROM posts WHERE id = :pid FOR UPDATE"
        ),
        {"pid": post_id, "hours": POST_EDIT_WINDOW_HOURS, "qhours": POST_QUEST_CHIP_ADD_WINDOW_HOURS},
    )).fetchone()
    if not post_row:
        raise HTTPException(status_code=404, detail="Пост не найден")

    author_row = (await session.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": post_row.character_id},
    )).fetchone()
    author_user_id = author_row[0] if author_row else None

    is_owner = author_user_id is not None and int(author_user_id) == int(user_id)

    # The admin branch is tested FIRST, on purpose: role ``admin`` bypasses both
    # limits unconditionally — on their own posts as well as on other people's.
    # Testing ownership first would leave an admin subject to both limits on
    # their own post, which is not what the rules say.
    if is_admin:
        pass
    elif is_owner:
        # Limit 1 — nobody posted after it in this location.
        later = (await session.execute(
            text(
                "SELECT 1 FROM posts "
                "WHERE location_id = :loc AND id > :pid LIMIT 1"
            ),
            {"loc": post_row.location_id, "pid": post_id},
        )).fetchone()
        if later:
            raise HTTPException(
                status_code=403,
                detail="После этого поста уже написали — редактирование недоступно",
            )
        # Limit 2 — within an hour of publication (evaluated by MySQL).
        if not post_row.within_window:
            raise HTTPException(
                status_code=403,
                detail="Редактировать пост можно в течение часа после публикации",
            )
    else:
        raise HTTPException(
            status_code=403,
            detail="Вы можете редактировать только свои посты",
        )

    char_count = len(strip_html_tags(content))
    if char_count < MIN_POST_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Минимальная длина поста — {MIN_POST_LENGTH} символов (сейчас: {char_count})",
        )

    # ------------------------------------------------------------------
    #  Retro-added gates (FEAT-159, section 3.7) — validated, then requested.
    # ------------------------------------------------------------------
    requested_gates: list = []
    for g in (gates or []):
        if isinstance(g, dict):
            at, tg = g.get("action_type"), g.get("targets")
        else:
            at, tg = getattr(g, "action_type", None), getattr(g, "targets", None)
        requested_gates.append(
            {"action_type": at, "targets": gate_targets(at, tg)}
        )
    # Unknown action type / no target — the same wording the create path uses.
    validate_gate_shape(requested_gates)

    existing_gates = await gate_list_for_post(session, post_id)
    pending_requests = await pending_gate_requests_for_post(session, post_id)
    pending_gates = merge_gate_lists(*[gl for _, gl in pending_requests])

    if requested_gates:
        # One pending request per post. No unique index enforces this (MySQL has
        # no partial unique index and UNIQUE(post_id, status) would forbid a
        # second *rejected* row), so the guard is code-level. It is only a
        # convenience: a duplicate that slipped through still could not buy
        # anything, because pending requests count toward the budget below.
        if pending_requests:
            raise HTTPException(
                status_code=409,
                detail="Заявка на намерение по этому посту уже на рассмотрении",
            )
        # A gate is granted to the post's character on the post's location, so
        # asking for one after walking away is asking to resurrect a right that
        # leaving the location destroys.
        char_loc = (await session.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": post_row.character_id},
        )).fetchone()
        if not char_loc or char_loc[0] is None or int(char_loc[0]) != int(post_row.location_id):
            raise HTTPException(
                status_code=403,
                detail="Чтобы добавить намерение, нужно находиться в этой локации",
            )
        # Existing gates can neither be changed nor removed through this
        # endpoint, and naming one again is either a client bug or an attempt to
        # re-buy a consumed gate. Reject it loudly rather than merging silently.
        already: Dict[str, set] = {
            g["action_type"]: set(g["targets"])
            for g in merge_gate_lists(existing_gates, pending_gates)
        }
        for g in requested_gates:
            # FEAT-222 D7: a targetless intent the post already holds (or has requested) is a re-buy too
            if g["action_type"] in TARGETLESS_GATE_TYPES and g["action_type"] in already:
                raise HTTPException(
                    status_code=400,
                    detail="Гейт на эту цель уже есть в посте",
                )
            seen = set()
            for t in g["targets"]:
                if t in seen:
                    raise HTTPException(
                        status_code=400,
                        detail="Цель указана дважды в одном намерении",
                    )
                seen.add(t)
                if t in already.get(g["action_type"], set()):
                    raise HTTPException(
                        status_code=400,
                        detail="Гейт на эту цель уже есть в посте",
                    )
        # FEAT-211 3.12: a caravan target must be standing in the post's location now.
        await validate_caravan_targets(session, requested_gates, post_row.location_id)
        # FEAT-237 3.3.1: player / NPC interaction targets must stand on the post's location.
        await validate_character_gate_targets(
            session, requested_gates, post_row.location_id, post_row.character_id,
        )

    # The symbol budget (FEAT-159, section 3.6). Gates are bought with text
    # length, so an edit may neither strip the text that paid for the gates the
    # post already holds — otherwise a 1000-character post buys five combat
    # gates and is then cut back to 307 — nor buy new ones the existing text has
    # already been spent on. The three sources are merged by ``action_type``
    # with a UNION of targets, so nothing is double-charged and nothing is free:
    #
    #   1. every ``action_gates`` row of the post, of EVERY status — `expired`
    #      included, so leaving and re-entering the location cannot refund it;
    #   2. the gates inside any pending ``post_gate_requests`` row — otherwise
    #      the budget doubles through the request queue instead of the gate
    #      table;
    #   3. the gates being requested right now.
    #
    # Read from the database, never from a request payload, which makes it
    # immune to which path created the post. It applies to admins too: the
    # 2026-09-13 ruling lets an admin bypass the hour and the "someone posted
    # after" limits, not content validation — exactly like the minimum-length
    # check just above.
    merged_gates = merge_gate_lists(existing_gates, pending_gates, requested_gates)

    # FEAT-243: quest chips — the recorded ones stay, new ones are validated as at publication.
    recorded_quests = await post_recorded_quest_objectives(session, post_id)
    new_quests = await select_added_post_quest_objectives(
        session, post_row, recorded_quests, quest_objective_ids, existing_gates,
        is_owner=is_owner)
    all_quests = recorded_quests + new_quests
    skill_count = await post_skill_use_count(session, post_id)
    skill_reserve = post_skills.SKILL_GATE_SYMBOL_COST * skill_count

    # FEAT-243: the publication budget (`required_symbols_for_post`) over the whole post — every gate above,
    # every quest chip (recorded + new) and 300 per skill used; gates only = the old FEAT-159 figure.
    if merged_gates or all_quests or skill_count:
        required = required_symbols_for_post(
            merged_gates, sum(int(o["min_chars"]) for o in all_quests) + skill_reserve, all_quests)
        if char_count < required:
            what = "действий и заданий" if all_quests else "действий"
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Для всех {what} этого поста нужно минимум {required} "
                    f"символов (сейчас: {char_count})"
                ),
            )

    # ------------------------------------------------------------------
    #  FEAT-160 — snapshot the text this edit is about to destroy, then write.
    # ------------------------------------------------------------------
    # No-op short circuit (FEAT-160, 3.7): submitting byte-identical content is
    # not an edit. Writing anything here would manufacture a fake «изменено» on
    # a post nobody changed and an empty version row next to it, so the post
    # table and the history are both left exactly as they were. The response is
    # still 200 with the post as it stands. Gate requests are NOT part of this
    # short circuit — asking for a gate is a real request even when the text is
    # untouched, and it is handled below on its own terms.
    content_changed = content != post_row.content
    if content_changed:
        # Serialised by the SELECT ... FOR UPDATE above: every writer for this
        # post goes through that lock, so the read-modify-write of version_no is
        # race-free by construction. uq_post_versions_post_version is the backstop.
        next_version = (await session.execute(
            text(
                "SELECT COALESCE(MAX(version_no), 0) + 1 "
                "FROM post_versions WHERE post_id = :pid"
            ),
            {"pid": post_id},
        )).scalar()
        # The row holds the text as it was BEFORE this edit, together with who
        # replaced it. `is_original` is meaningful only on version_no = 1 and
        # records, at write time, whether the snapshotted text really is the
        # post's first wording: a post edited before FEAT-160 shipped has
        # edited_at set and an unrecoverable original, and the API must be able
        # to say so instead of implying nothing was ever edited away.
        await session.execute(
            text(
                "INSERT INTO post_versions "
                "(post_id, version_no, content, edited_by_user_id, is_original) "
                "VALUES (:pid, :vn, :old, :uid, :orig)"
            ),
            {
                "pid": post_id,
                "vn": int(next_version or 1),
                "old": post_row.content,
                "uid": user_id,
                "orig": 1 if post_row.edited_at is None else 0,
            },
        )

        # Written in the SAME transaction as the snapshot above — and after it,
        # so the text is recorded before it is overwritten. A failure rolls both
        # back together: there can be no edit without its record, and no record
        # without its edit.
        await session.execute(
            text(
                "UPDATE posts SET content = :content, edited_at = NOW(), "
                "edited_by_user_id = :uid WHERE id = :pid"
            ),
            {"content": content, "uid": user_id, "pid": post_id},
        )

    # The request row, written in the SAME transaction as the text it is about:
    # an edit that files a request but whose text fails to save would leave the
    # admin approving gates for content that was never published.
    #
    # NOTE: no ``create_action_gates`` call here, on purpose. A retro-added gate
    # grants nothing until an admin approves the request (section 3.7).
    gate_request_id = None
    if requested_gates:
        gate_request = PostGateRequest(
            post_id=post_id,
            character_id=post_row.character_id,
            location_id=post_row.location_id,
            user_id=user_id,
            gates=requested_gates,
            status="pending",
        )
        session.add(gate_request)
        await session.flush()
        # Read the id BEFORE the commit: with expire_on_commit the attribute
        # would need a lazy refresh afterwards, which async SQLAlchemy forbids.
        gate_request_id = int(gate_request.id)

    # FEAT-243: the new chips are recorded and credited in THIS transaction — the edit, the
    # `post_quest_objectives` rows and the quest progress commit together (or not at all).
    if new_quests:
        for o in new_quests:
            session.add(models.PostQuestObjective(
                post_id=int(post_id), character_id=int(post_row.character_id),
                character_quest_id=int(o["character_quest_id"]), objective_id=int(o["objective_id"]),
            ))
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            raise HTTPException(status_code=409, detail=MSG_POST_QUEST_ALREADY)
        events = edit_added_quest_events(
            post_row.location_id, char_count, existing_gates, merged_gates, post_id, all_quests,
            new_quests, skill_reserve)
        await process_quest_event_batch(
            session, None, [{"character_id": int(post_row.character_id), **e} for e in events],
            transitions_out)  # commits
    else:
        await session.commit()

    saved = (await session.execute(
        text("SELECT content, created_at, edited_at FROM posts WHERE id = :pid"),
        {"pid": post_id},
    )).fetchone()
    if not saved:
        # Deleted by moderation between the UPDATE and the re-read.
        raise HTTPException(status_code=404, detail="Пост не найден")

    return {
        "id": post_id,
        "content": saved.content,
        # Plain length, the same figure the server validates against (post XP,
        # minimum length, gate budgets all go through `strip_html_tags`). Counting
        # the raw HTML here inflated it by ~30% on a formatted post.
        "length": len(strip_html_tags(saved.content)),
        "created_at": saved.created_at,
        "edited_at": saved.edited_at,
        "edited_by_admin": not is_owner,
        # Present only when the edit asked for new gates; always "pending" on
        # creation — approval happens on the moderation side.
        "gate_request_id": gate_request_id,
        "gate_request_status": "pending" if gate_request_id is not None else None,
        "quest_objectives_added": [int(o["objective_id"]) for o in new_quests],
    }


async def get_post_versions(session: AsyncSession, post_id: int) -> dict:
    """Build the admin-facing edit history of a post (FEAT-160, section 3.6).

    This is the ONE place the off-by-one of the storage model is resolved, so
    the client never has to reason about it and QA can test the mapping
    directly. A ``post_versions`` row stores the text an edit **destroyed**,
    together with who destroyed it and when — so the editor and timestamp of
    row *k* belong to the entry that comes *after* it:

    ======================  ==================  ======================  ==========================
    entry                   content             created_at              author_user_id
    ======================  ==================  ======================  ==========================
    version 1               row 1 content       ``posts.created_at``    ``None`` (the post's author)
                                                (``None`` when the
                                                original is not
                                                available)
    version k (1 < k <= N)  row k content       row k-1 created_at      row k-1 edited_by_user_id
    version N+1 (current)   ``posts.content``   ``posts.edited_at``     row N edited_by_user_id
    ======================  ==================  ======================  ==========================

    With zero rows the answer is a single ``is_current`` entry — the post as it
    stands. Its ``created_at`` is ``posts.edited_at`` when the post was edited
    before history existed, and ``posts.created_at`` for a post that was simply
    never edited (there was no edit that produced the current text; publication
    produced it).

    ``original_available`` is the ``is_original`` flag recorded on row 1 at
    write time — see ``models.PostVersion``. It is ``True`` for a post with no
    rows and no ``edited_at`` (an untouched post is missing nothing) and
    ``False`` for a post whose ``edited_at`` predates this feature: its earliest
    wording is genuinely gone and the UI must say so rather than imply the post
    was never touched.

    Usernames come from the existing ``_fetch_username_map`` (one call per
    distinct editor id, degrading to ``None`` on failure — a deleted account or
    an unreachable user-service must not turn an admin's dispute lookup into a
    500).
    """
    post = (await session.execute(
        text(
            "SELECT id, content, created_at, edited_at "
            "FROM posts WHERE id = :pid"
        ),
        {"pid": post_id},
    )).fetchone()
    if not post:
        raise HTTPException(status_code=404, detail="Пост не найден")

    rows = (await session.execute(
        text(
            "SELECT version_no, content, edited_by_user_id, is_original, created_at "
            "FROM post_versions WHERE post_id = :pid ORDER BY version_no ASC"
        ),
        {"pid": post_id},
    )).fetchall()

    if rows:
        original_available = bool(rows[0].is_original)
    else:
        original_available = post.edited_at is None

    entries: List[dict] = []
    for idx, row in enumerate(rows):
        if idx == 0:
            created_at = post.created_at if original_available else None
            author_user_id = None
        else:
            prev = rows[idx - 1]
            created_at = prev.created_at
            author_user_id = prev.edited_by_user_id
        entries.append({
            "version_no": idx + 1,
            "content": row.content,
            "created_at": created_at,
            "author_user_id": author_user_id,
            "author_username": None,
            "is_current": False,
        })

    entries.append({
        "version_no": len(rows) + 1,
        "content": post.content,
        # For a post that was never edited there is no edit that produced the
        # current text — publication did.
        "created_at": post.edited_at if post.edited_at is not None else post.created_at,
        "author_user_id": rows[-1].edited_by_user_id if rows else None,
        "author_username": None,
        "is_current": True,
    })

    username_map = await _fetch_username_map(
        [e["author_user_id"] for e in entries if e["author_user_id"] is not None]
    )
    for e in entries:
        uid = e["author_user_id"]
        if uid is not None:
            e["author_username"] = username_map.get(int(uid))

    return {
        "post_id": int(post.id),
        "post_edited_at": post.edited_at,
        "original_available": original_available,
        "versions": entries,
    }


async def get_posts_by_location(session: AsyncSession, location_id: int) -> list:
    result = await session.execute(select(Post).where(Post.location_id == location_id).order_by(Post.id.desc()))
    return result.scalars().all()


def _public_posts_query():
    """The ONE visibility rule of the public post feeds (homepage widget ``/posts/latest`` and the full
    ``/posts/feed`` page, FEAT-266): location posts joined to their location, ``(Post, location_name)`` rows.

    House posts (``house_posts``) and episode posts (``episode_posts``) live in their own tables, and deleted
    posts are hard-deleted, so neither can surface here. Every location is public today; when hidden /
    password-protected locations are introduced, add the visibility filter HERE (e.g.
    ``.where(Location.is_hidden.is_(False))``) and both feeds pick it up."""
    return select(Post, Location.name).join(Location, Post.location_id == Location.id)


async def _enrich_public_post_rows(session: AsyncSession, rows) -> List[dict]:
    """``(Post, location_name)`` rows -> ``LatestPostResponse`` dicts, order preserved. Author profiles are
    fetched concurrently (one Character-service call per post — there is no batch endpoint), which is fine for
    the small page sizes the feeds allow (<= 50)."""
    if not rows:
        return []

    posts = [row[0] for row in rows]
    location_names = {row[0].id: row[1] for row in rows}

    # Enrich author profiles concurrently (bounded by the page size).
    detailed_posts = list(await asyncio.gather(*(get_post_details(p) for p in posts)))

    # Batch-fetch likes for all surfaced posts.
    post_ids = [d["post_id"] for d in detailed_posts]
    likes_map = await get_likes_for_posts(session, post_ids)
    pending_gates_map = await pending_gates_for_posts(session, post_ids)
    quest_marks_map = await quest_marks_for_posts(session, post_ids)  # FEAT-237
    skill_marks_map = await post_skills.skill_marks_for_posts(session, post_ids)  # FEAT-238
    import quest_letters  # FEAT-249 stage 3 (local: quest_letters imports crud)
    letter_marks_map = await quest_letters.letter_marks_for_posts(session, post_ids)
    import quest_choices  # FEAT-257 (local: quest_choices imports crud)
    choice_marks_map = await quest_choices.choice_marks_for_posts(session, post_ids)
    npc_purposes_map = await npc_purpose_marks_for_posts(session, post_ids)  # FEAT-246
    ai_reply_map = await ai_reply_marks_for_posts(session, post_ids)  # FEAT-246

    for detailed, post in zip(detailed_posts, posts):
        detailed["location_id"] = post.location_id
        detailed["location_name"] = location_names.get(post.id, "")
        detailed["likes_count"] = likes_map.get(post.id, {}).get("likes_count", 0)
        detailed["liked_by"] = likes_map.get(post.id, {}).get("liked_by", [])
        detailed["pending_gates"] = pending_gates_map.get(post.id, {})
        detailed["quest_marks"] = quest_marks_map.get(post.id, [])
        detailed["skill_marks"] = skill_marks_map.get(post.id, [])
        detailed["letter_marks"] = letter_marks_map.get(post.id, [])
        detailed["choice_mark"] = choice_marks_map.get(post.id)
        detailed["npc_purposes"] = npc_purposes_map.get(post.id, [])
        detailed["ai_reply"] = ai_reply_map.get(post.id)

    return detailed_posts


async def get_latest_posts_details(session: AsyncSession, limit: int = 5) -> List[dict]:
    """Return the N most recent roleplay posts across ALL locations, newest
    first, enriched for the homepage activity widget.

    Each entry is a ClientPost dict plus ``location_id`` / ``location_name``.
    Visibility: :func:`_public_posts_query` (shared with the ``/posts/feed`` page).
    """
    if limit < 1:
        return []

    result = await session.execute(
        _public_posts_query()
        .order_by(Post.created_at.desc(), Post.id.desc())
        .limit(limit)
    )
    return await _enrich_public_post_rows(session, result.all())


# FEAT-266: the full «Живая лента» page.
FEED_DAYS_MIN, FEED_DAYS_MAX = 1, 7
FEED_LIMIT_MIN, FEED_LIMIT_MAX = 1, 20  # each post fans out to character-service, keep public pages small
FEED_AUTHORS = ("all", "players", "npc")
# NPCs (and mobs) are rows of character-service ``characters`` with is_npc = 1 (shared DB, read directly).
_NPC_AUTHOR_SQL = "posts.character_id IN (SELECT id FROM characters WHERE is_npc = 1)"


async def get_posts_feed(
    session: AsyncSession,
    *,
    days: int = FEED_DAYS_MAX,
    before_id: Optional[int] = None,
    limit: int = 20,
    author: str = "all",
    now: Optional[datetime] = None,
) -> dict:
    """FEAT-266: one page of the public post feed — posts of the last ``days`` days, newest first.

    Keyset pagination on ``posts.id`` (``id < before_id``, ``ORDER BY id DESC``): ids are auto-increment and
    ``created_at`` is the server's NOW() at insert, so id order IS time order, and a post published between two
    page loads lands above the cursor — it never shifts the next page (no duplicates, no gaps). One extra row
    is read to know whether another page exists. ``author``: all | players | npc (``characters.is_npc``).
    Returns ``{"items": [...], "next_before_id": int | None, "has_more": bool}``."""
    cutoff = (now or datetime.utcnow()) - timedelta(days=days)
    query = _public_posts_query().where(Post.created_at >= cutoff)
    if before_id is not None:
        query = query.where(Post.id < before_id)
    if author == "npc":
        query = query.where(text(_NPC_AUTHOR_SQL))
    elif author == "players":
        query = query.where(text(f"NOT ({_NPC_AUTHOR_SQL})"))
    rows = (await session.execute(query.order_by(Post.id.desc()).limit(limit + 1))).all()
    has_more = len(rows) > limit
    rows = rows[:limit]
    items = await _enrich_public_post_rows(session, rows)
    return {
        "items": items,
        "has_more": has_more,
        "next_before_id": int(rows[-1][0].id) if has_more and rows else None,
    }


async def get_character_post_stats(session: AsyncSession, character_ids: List[int]) -> Dict[str, dict]:
    """Batch-fetch post count and last post date per character_id."""
    if not character_ids:
        return {}
    result = await session.execute(
        select(
            Post.character_id,
            sa_func.count().label("count"),
            sa_func.max(Post.created_at).label("last_date"),
        )
        .where(Post.character_id.in_(character_ids))
        .group_by(Post.character_id)
    )
    rows = result.all()
    stats: Dict[str, dict] = {}
    for row in rows:
        stats[str(row.character_id)] = {
            "count": row.count,
            "last_date": row.last_date,
        }
    return stats


async def like_post(session: AsyncSession, post_id: int, character_id: int) -> PostLike:
    """Add a like to a post. Raises 404 if post not found, 409 if already liked."""
    # Verify the post exists
    result = await session.execute(select(Post).where(Post.id == post_id))
    if not result.scalars().first():
        raise HTTPException(status_code=404, detail="Post not found")

    new_like = PostLike(post_id=post_id, character_id=character_id)
    session.add(new_like)
    try:
        await session.commit()
        await session.refresh(new_like)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Post already liked by this character")
    return new_like


async def unlike_post(session: AsyncSession, post_id: int, character_id: int) -> None:
    """Remove a like from a post. Raises 404 if like not found."""
    result = await session.execute(
        select(PostLike).where(
            PostLike.post_id == post_id,
            PostLike.character_id == character_id
        )
    )
    like = result.scalars().first()
    if not like:
        raise HTTPException(status_code=404, detail="Like not found")
    await session.delete(like)
    await session.commit()


async def get_likes_for_posts(session: AsyncSession, post_ids: List[int]) -> Dict[int, dict]:
    """Batch-fetch likes for a list of post IDs.
    Returns: {post_id: {"likes_count": int, "liked_by": [character_id, ...]}}
    """
    if not post_ids:
        return {}

    result = await session.execute(
        select(PostLike).where(PostLike.post_id.in_(post_ids))
    )
    likes = result.scalars().all()

    likes_map: Dict[int, dict] = {pid: {"likes_count": 0, "liked_by": []} for pid in post_ids}
    for like in likes:
        if like.post_id in likes_map:
            likes_map[like.post_id]["likes_count"] += 1
            likes_map[like.post_id]["liked_by"].append(like.character_id)

    return likes_map


async def get_admin_panel_data(session: AsyncSession) -> dict:
    """
    Получает все данные для админ панели одним запросом
    """
    # Получаем все области
    areas_result = await session.execute(
        select(Area).order_by(Area.sort_order.asc(), Area.id.asc())
    )
    areas = areas_result.scalars().all()

    # Получаем все страны
    countries_result = await session.execute(select(Country))
    countries = countries_result.scalars().all()

    # Получаем все регионы с их районами
    regions_result = await session.execute(
        select(Region).options(
            selectinload(Region.districts)
        )
    )
    regions = regions_result.scalars().all()

    # Подготавливаем список регионов
    regions_data = []
    for region in regions:
        districts_data = []
        for district in region.districts:
            # Получаем локации для района
            locations_result = await session.execute(
                select(Location).where(Location.district_id == district.id)
            )
            locations = locations_result.scalars().all()

            districts_data.append({
                "id": district.id,
                "name": district.name,
                "region_id": district.region_id,
                "description": district.description,
                "entrance_location_id": district.entrance_location_id,
                "x": district.x,
                "y": district.y,
                "image_url": district.image_url,
                "map_icon_url": district.map_icon_url,
                "locations": [
                    {
                        "id": loc.id,
                        "name": loc.name,
                        "type": loc.type,
                        "description": loc.description,
                        "marker_type": loc.marker_type,
                        "image_url": loc.image_url,
                        "map_icon_url": loc.map_icon_url,
                        "map_x": loc.map_x,
                        "map_y": loc.map_y,
                    } for loc in locations
                ]
            })

        regions_data.append({
            "id": region.id,
            "name": region.name,
            "description": region.description,
            "country_id": region.country_id,
            "entrance_location_id": region.entrance_location_id,
            "jail_location_id": getattr(region, "jail_location_id", None),  # FEAT-198
            "leader_id": region.leader_id,
            "x": region.x,
            "y": region.y,
            "map_image_url": region.map_image_url,
            "image_url": region.image_url,
            "districts": districts_data
        })

    return {
        "areas": [
            {
                "id": area.id,
                "name": area.name,
                "description": area.description,
                "map_image_url": area.map_image_url,
                "sort_order": area.sort_order,
            } for area in areas
        ],
        "countries": [
            {
                "id": country.id,
                "name": country.name,
                "description": country.description,
                "leader_id": country.leader_id,
                "map_image_url": country.map_image_url,
                "emblem_url": country.emblem_url,
                "area_id": country.area_id,
                "x": country.x,
                "y": country.y,
                "is_hidden": country.is_hidden,
            } for country in countries
        ],
        "regions": regions_data
    }

async def get_countries_list(session: AsyncSession) -> List[dict]:
    """Получает базовый список стран"""
    result = await session.execute(select(Country))
    countries = result.scalars().all()
    return [
        {
            "id": country.id,
            "name": country.name,
            "description": country.description,
            "map_image_url": country.map_image_url,
            "emblem_url": country.emblem_url,
            "area_id": country.area_id,
            "x": country.x,
            "y": country.y,
            "is_hidden": country.is_hidden,
            "prison_district_id": country.prison_district_id,
        } for country in countries
    ]

async def get_locations_by_district(session: AsyncSession, district_id: int):
    """Получает список всех локаций в районе"""
    query = select(Location).where(Location.district_id == district_id)
    result = await session.execute(query)
    locations = result.scalars().all()
    return [
        {
            "id": loc.id,
            "name": loc.name,
            "type": loc.type,
            "recommended_level": loc.recommended_level
        }
        for loc in locations
    ]

async def get_location_children(db: AsyncSession, location_id: int):
    """
    Получает список дочерних локаций для указанной локации.
    """
    try:
        stmt = select(Location).where(Location.parent_id == location_id)
        result = await db.execute(stmt)
        children = result.scalars().all()
        return children
    except Exception as e:
        print(f"Ошибка при получении дочерних локаций: {e}")
        return []


async def update_location_neighbors(
        db: AsyncSession,
        location_id: int,
        neighbors: List[LocationNeighborCreate]
) -> List[dict]:
    """
    Приводит ручные связи локации location_id к переданному списку.

    Связи, которые уже есть, обновляются на месте: меняется только цена,
    нарисованный путь (path_data) остаётся. Раньше все связи удалялись и
    создавались заново без path_data, и после любого «Сохранить» в окне
    локации кривые дорожки на карте региона становились прямыми.
    Удаляются только связи, которых нет в списке. Переходы через стрелки
    (is_auto_arrow) не трогаются и не копируются.

    FEAT-213: палуба корабля не получает переходов, морская зона соединяется
    только с морскими зонами — иначе 409 (до записи, ничего не меняется).
    """
    await check_neighbor_links(db, location_id, [n.neighbor_id for n in neighbors])
    try:
        # Pairs already linked through a transition arrow. The arrow owns them:
        # re-creating them as manual rows duplicated the transition.
        auto_result = await db.execute(
            select(LocationNeighbor.neighbor_id).where(
                LocationNeighbor.location_id == location_id,
                LocationNeighbor.is_auto_arrow == True,
            )
        )
        auto_neighbor_ids = {row[0] for row in auto_result.all()}

        # One link per neighbor; the last entry wins on a repeated id.
        wanted = {}
        for neighbor in neighbors:
            if neighbor.neighbor_id == location_id or neighbor.neighbor_id in auto_neighbor_ids:
                continue
            wanted[neighbor.neighbor_id] = neighbor

        if wanted:
            existing_ids = await db.execute(
                select(Location.id).where(Location.id.in_(list(wanted)))
            )
            known = {row[0] for row in existing_ids.all()}
            wanted = {nid: n for nid, n in wanted.items() if nid in known}

        # Current manual rows of this location, both directions, by the other side.
        rows_result = await db.execute(
            select(LocationNeighbor).where(
                ((LocationNeighbor.location_id == location_id)
                 | (LocationNeighbor.neighbor_id == location_id))
                & (LocationNeighbor.is_auto_arrow == False)
            )
        )
        forward_rows: Dict[int, LocationNeighbor] = {}
        reverse_rows: Dict[int, LocationNeighbor] = {}
        for row in rows_result.scalars().all():
            if row.location_id == location_id:
                forward_rows[row.neighbor_id] = row
            else:
                reverse_rows[row.location_id] = row

        # 1) Links that are no longer listed go away (both directions).
        for other_id in set(forward_rows) | set(reverse_rows):
            if other_id not in wanted:
                for row in (forward_rows.get(other_id), reverse_rows.get(other_id)):
                    if row is not None:
                        await db.delete(row)

        # 2) Listed links: update the cost in place, create missing directions.
        new_neighbors = []
        for other_id, neighbor in wanted.items():
            forward = forward_rows.get(other_id)
            reverse = reverse_rows.get(other_id)
            if neighbor.path_data is not None:
                path = [{"x": wp.x, "y": wp.y} for wp in neighbor.path_data]
            else:
                # Keep the drawn road; a missing direction borrows it from its twin.
                path = (forward.path_data if forward is not None else None) or                        (reverse.path_data if reverse is not None else None)

            if forward is None:
                db.add(LocationNeighbor(
                    location_id=location_id, neighbor_id=other_id,
                    energy_cost=neighbor.energy_cost, path_data=path,
                ))
            else:
                forward.energy_cost = neighbor.energy_cost
                if neighbor.path_data is not None or forward.path_data is None:
                    forward.path_data = path

            if reverse is None:
                db.add(LocationNeighbor(
                    location_id=other_id, neighbor_id=location_id,
                    energy_cost=neighbor.energy_cost, path_data=path,
                ))
            else:
                reverse.energy_cost = neighbor.energy_cost
                if neighbor.path_data is not None or reverse.path_data is None:
                    reverse.path_data = path

            new_neighbors.append({
                "neighbor_id": other_id,
                "energy_cost": neighbor.energy_cost
            })

        await db.commit()
        return new_neighbors
    except Exception as e:
        await db.rollback()
        print(f"Ошибка при обновлении соседей: {e}")
        # Возвращаем пустой список вместо выброса ошибки,
        # чтобы не ронять сервис (по аналогии с вашим кодом).
        return []

async def get_district_locations(session: AsyncSession, district_id: int):
    """Получает все локации района"""
    stmt = select(Location).where(Location.district_id == district_id)
    result = await session.execute(stmt)
    return result.scalars().all()

async def delete_location_recursively(
    session: AsyncSession,
    location_id: int,
    commit: bool = False
):
    """
    Рекурсивно удаляет локацию вместе с её дочерними локациями
    и всеми записями в LocationNeighbor.
    Если commit=False, то коммит не выполняется внутри этой функции
    (это удобно при массовых удалениях).
    """
    # Сначала получаем саму локацию
    loc = await get_location_by_id(session, location_id)
    if not loc:
        # Локация уже не существует — просто возвращаем
        return

    # 1) Удаляем все связи с соседями (в обе стороны)
    await session.execute(
        delete(LocationNeighbor).where(
            (LocationNeighbor.location_id == location_id) |
            (LocationNeighbor.neighbor_id == location_id)
        )
    )

    # 2) Получаем всех дочерних локаций
    children_result = await session.execute(
        select(Location).where(Location.parent_id == location_id)
    )
    children = children_result.scalars().all()

    # Рекурсивно удаляем каждого потомка
    for child in children:
        await delete_location_recursively(session, child.id, commit=False)

    # 3) Удаляем саму локацию
    await session.execute(
        delete(Location).where(Location.id == location_id)
    )

    if commit:
        await session.commit()


async def delete_district(
    session: AsyncSession,
    district_id: int,
    commit: bool = True
):
    """
    Удаляет район вместе со всеми его локациями.
    Если commit=False, то коммит не выполняется,
    что может быть нужно для транзакций на более высоком уровне (напр. удаление региона).
    """
    # Проверяем существование района
    district_result = await session.execute(
        select(District).where(District.id == district_id)
    )
    district = district_result.scalars().first()
    if not district:
        raise HTTPException(status_code=404, detail="District not found")

    # Получаем все локации этого района
    locations_result = await session.execute(
        select(Location).where(Location.district_id == district_id)
    )
    locations = locations_result.scalars().all()

    # Удаляем все локации (рекурсивно)
    for loc in locations:
        await delete_location_recursively(session, loc.id, commit=False)

    # Удаляем сам район
    await session.execute(
        delete(District).where(District.id == district_id)
    )

    if commit:
        await session.commit()

async def update_items_sort_order(session: AsyncSession, items: list):
    """Batch-update sort_order for districts and locations."""
    import logging
    logger = logging.getLogger(__name__)
    updated = 0
    for item in items:
        if item.type == "district":
            result = await session.execute(
                select(District).where(District.id == item.id)
            )
            obj = result.scalars().first()
            if obj:
                obj.sort_order = item.sort_order
                updated += 1
            else:
                logger.warning(f"District {item.id} not found for sort_order update")
        elif item.type == "location":
            result = await session.execute(
                select(Location).where(Location.id == item.id)
            )
            obj = result.scalars().first()
            if obj:
                obj.sort_order = item.sort_order
                updated += 1
            else:
                logger.warning(f"Location {item.id} not found for sort_order update")
    await session.commit()
    logger.info(f"sort_order: updated {updated}/{len(items)} items")


async def delete_region(session: AsyncSession, region_id: int, commit: bool = True):
    """
    Удаляет регион вместе со всеми его районами и локациями.
    """
    region_result = await session.execute(
        select(Region).where(Region.id == region_id)
    )
    region = region_result.scalars().first()
    if not region:
        raise HTTPException(status_code=404, detail="Region not found")

    districts_result = await session.execute(
        select(District).where(District.region_id == region_id)
    )
    districts = districts_result.scalars().all()

    # FEAT-182: the population purse goes to the country first (untaxed: tax only applies to
    # inflows into a region treasury). A region without a purse is a no-op.
    await _close_treasury(session, AccountRef.purse(region_id), AccountRef.country(region.country_id),
                          {"region_id": region_id, "country_id": region.country_id, "account": "population_purse"})
    # FEAT-181: the region treasury is closed into its country's treasury in this same transaction.
    await _close_treasury(session, AccountRef.region(region_id), AccountRef.country(region.country_id),
                          {"region_id": region_id, "country_id": region.country_id})

    for d in districts:
        await delete_district(session, d.id, commit=False)

    # Удаляем standalone-локации региона
    await session.execute(
        delete(Location).where(Location.region_id == region_id, Location.district_id.is_(None))
    )

    await session.execute(
        delete(Region).where(Region.id == region_id)
    )

    if commit:
        await session.commit()


async def delete_country(session: AsyncSession, country_id: int):
    """Удаляет страну вместе со всеми регионами, районами и локациями."""
    country_result = await session.execute(
        select(Country).where(Country.id == country_id)
    )
    country = country_result.scalars().first()
    if not country:
        raise HTTPException(status_code=404, detail="Country not found")

    # Удаляем все регионы страны
    regions_result = await session.execute(
        select(Region).where(Region.country_id == country_id)
    )
    regions = regions_result.scalars().all()
    for r in regions:
        await delete_region(session, r.id, commit=False)

    # FEAT-181: regions were closed into this country above; the country treasury goes to the world.
    await _close_treasury(session, AccountRef.country(country_id), AccountRef.world(),
                          {"country_id": country_id})

    # Удаляем страну
    await session.execute(
        delete(Country).where(Country.id == country_id)
    )
    await session.commit()


logger = logging.getLogger("location-service.crud")
async def get_client_location_details(session: AsyncSession, location_id: int, user_id: Optional[int] = None,
                                      viewer_character_id: Optional[int] = None) -> Optional[dict]:
    """
    Собирает детальную информацию о локации для клиентской части:
      - Извлекает базовые данные локации (без children)
      - Собирает список соседей из БД
      - Вызывает Character‑service для получения списка персонажей, находящихся в локации
      - Получает посты локации и для каждого поста дополняет данные профиля персонажа через Character‑service
    """
    # 1. Получаем базовые данные локации
    result = await session.execute(select(Location).where(Location.id == location_id))
    loc = result.scalars().first()
    if not loc:
        return None

    # 1b. (FEAT-152) Resolve breadcrumb names: District -> Region -> Country.
    #     Standalone locations (district_id NULL, region_id set) resolve
    #     Region -> Country only. Missing hierarchy rows leave fields None.
    #     Nested districts: only the direct district name is used (no
    #     parent-district chain walking) per FEAT-152 section 3.1.
    country_id = None
    country_name = None
    region_name = None
    district_name = None
    breadcrumb_region_id = None
    if loc.district_id is not None:
        district_row = (await session.execute(
            select(District.name, District.region_id).where(District.id == loc.district_id)
        )).first()
        if district_row:
            district_name = district_row.name
            breadcrumb_region_id = district_row.region_id
    elif loc.region_id is not None:
        breadcrumb_region_id = loc.region_id
    if breadcrumb_region_id is not None:
        region_row = (await session.execute(
            select(Region.name, Region.country_id).where(Region.id == breadcrumb_region_id)
        )).first()
        if region_row:
            region_name = region_row.name
            country_row = (await session.execute(
                select(Country.id, Country.name).where(Country.id == region_row.country_id)
            )).first()
            if country_row:
                country_id = country_row.id
                country_name = country_row.name

    # 2. Извлекаем соседей
    neighbors_result = await session.execute(
        select(LocationNeighbor).where(LocationNeighbor.location_id == location_id)
    )
    neighbors = neighbors_result.scalars().all()
    detailed_neighbors = []
    for n in neighbors:
        neighbor_res = await session.execute(select(Location).where(Location.id == n.neighbor_id))
        neighbor_loc = neighbor_res.scalars().first()
        if neighbor_loc:
            detailed_neighbors.append({
                "id": neighbor_loc.id,
                "name": neighbor_loc.name,
                "recommended_level": neighbor_loc.recommended_level,
                "image_url": neighbor_loc.image_url,
                "energy_cost": n.energy_cost
            })

    # 2a. FEAT-213: port <-> deck passages of docked ships (tolerant raw reads of the CS sea tables).
    #     «Сойти на берег» is public on a docked deck; «Подняться на борт» only for an entitled viewer.
    sea = await sea_read.passages_for(
        session, location_id, viewer_character_id,
        port_sea_zone_id=getattr(loc, 'port_sea_zone_id', None) if getattr(loc, 'is_port', False) else None)
    detailed_neighbors.extend(sea.disembark)

    # 2b. FEAT-207: closed faction territories among the neighbours (one batched read; tolerant)
    marks = await faction_read.access_marks(
        session, faction_read.ACCESS_LOCATION, [d["id"] for d in detailed_neighbors], viewer_character_id)
    for d in detailed_neighbors:
        mark = marks.get(int(d["id"]))
        d["access_label"] = mark.label if mark is not None else None
        d["access_allowed"] = mark.allowed if mark is not None else None
    detailed_neighbors.extend(sea.board)

    # 3. Получаем список персонажей для локации через новый эндпоинт Character‑service
    players = await get_players_in_location(location_id)

    # 3b. Получаем список NPC для локации
    npcs = await get_npcs_in_location(location_id)

    # 4. Получаем посты для локации
    posts_db = await get_posts_by_location(session, location_id)
    detailed_posts = []
    for post in posts_db:
        detailed_post = await get_post_details(post)
        detailed_posts.append(detailed_post)

    # 5. Batch-fetch likes for all posts
    post_ids = [p["post_id"] for p in detailed_posts]
    likes_map = await get_likes_for_posts(session, post_ids)
    gates_map = await gates_for_posts(session, post_ids)
    # FEAT-159 (T10): gates still awaiting moderation, fetched in ONE batch
    # alongside the granted ones — a per-post query here would put N round-trips
    # on every location page.
    pending_gates_map = await pending_gates_for_posts(session, post_ids)
    quest_marks_map = await quest_marks_for_posts(session, post_ids)  # FEAT-237: one batch too
    skill_marks_map = await post_skills.skill_marks_for_posts(session, post_ids)  # FEAT-238: one batch too
    import quest_letters  # FEAT-249 stage 3 (local: quest_letters imports crud)
    letter_marks_map = await quest_letters.letter_marks_for_posts(session, post_ids)
    import quest_choices  # FEAT-257 (local: quest_choices imports crud)
    choice_marks_map = await quest_choices.choice_marks_for_posts(session, post_ids)
    npc_purposes_map = await npc_purpose_marks_for_posts(session, post_ids)  # FEAT-246: one batch
    ai_reply_map = await ai_reply_marks_for_posts(session, post_ids)  # FEAT-246: one batch
    for post_dict in detailed_posts:
        pid = post_dict["post_id"]
        post_dict["likes_count"] = likes_map.get(pid, {}).get("likes_count", 0)
        post_dict["liked_by"] = likes_map.get(pid, {}).get("liked_by", [])
        post_dict["gates"] = gates_map.get(pid, {})
        post_dict["pending_gates"] = pending_gates_map.get(pid, {})
        post_dict["quest_marks"] = quest_marks_map.get(pid, [])
        post_dict["skill_marks"] = skill_marks_map.get(pid, [])
        post_dict["letter_marks"] = letter_marks_map.get(pid, [])
        post_dict["choice_mark"] = choice_marks_map.get(pid)
        post_dict["npc_purposes"] = npc_purposes_map.get(pid, [])
        post_dict["ai_reply"] = ai_reply_map.get(pid)

    # 6. Получаем лут в локации
    loot_items = await get_location_loot(session, location_id)

    # 7. Проверяем, добавлена ли локация в избранное
    favorited = False
    if user_id is not None:
        favorited = await is_favorited(session, user_id, location_id)

    # 8. (FEAT-128 task #11) Lazy-restore depleted gathering nodes whose
    #    24h cooldown has elapsed, then build the surfaced gathering_nodes
    #    payload. The lazy-finalize step happens in the route handler before
    #    this function is invoked so the active-sessions list reflects the
    #    just-finalized state.
    try:
        await lazy_restore_depleted_nodes(session, location_id)
        gathering_nodes = await fetch_gathering_nodes_with_active_sessions(
            session, location_id, players_at_location=players,
        )
        # Commit the lazy-restore mutations (UPDATE only — idempotent and
        # safe to commit independently from the rest of the read).
        await session.commit()
    except Exception as exc:
        logger.warning(
            "Failed to surface gathering_nodes for location %s: %s",
            location_id, exc,
        )
        try:
            await session.rollback()
        except Exception:
            pass
        gathering_nodes = []

    # FEAT-222: switched-on quest boards (public — no character context; drives the «Доска» tab)
    boards = await client_location_boards(session, location_id)

    return {
        "id": loc.id,
        "name": loc.name,
        "type": loc.type,
        "parent_id": loc.parent_id,
        "description": loc.description,
        "image_url": loc.image_url,
        "recommended_level": loc.recommended_level,
        "quick_travel_marker": loc.quick_travel_marker,
        "no_quick_move": getattr(loc, 'no_quick_move', False),
        "is_port": bool(getattr(loc, 'is_port', False)),
        "is_sea_zone": bool(getattr(loc, 'is_sea_zone', False)),
        "port_sea_zone_id": getattr(loc, 'port_sea_zone_id', None),
        "is_customs": bool(getattr(loc, 'is_customs', False)),
        "is_pirate_haven": bool(getattr(loc, 'is_pirate_haven', False)),
        "marker_type": loc.marker_type,
        "district_id": loc.district_id,
        # FEAT-153: return the RESOLVED region id, not Location.region_id.
        # Location.region_id is only populated for standalone (region-nested)
        # locations and is NULL for every district-nested location, which made
        # the breadcrumb ship `region_name` with `region_id: null` and forced
        # the frontend to render the region as plain text. `breadcrumb_region_id`
        # (see 1b above) already covers both shapes: it is the district's
        # region_id when the location hangs off a district, and loc.region_id
        # otherwise. Deliberately NOT falling back to loc.region_id — that would
        # reintroduce an id/name mismatch (or a stale, wrong link) whenever the
        # district row is missing or its region_id is NULL.
        "region_id": breadcrumb_region_id,
        "country_id": country_id,
        "country_name": country_name,
        "region_name": region_name,
        "district_name": district_name,
        "is_favorited": favorited,
        "ship_id": sea.ship_id,
        "docked_ships": sea.docked_ships,
        "sea_unrest": sea.sea_unrest,
        "neighbors": detailed_neighbors,
        "players": players,
        "npcs": npcs,
        "posts": detailed_posts,
        "loot": loot_items,
        "gathering_nodes": gathering_nodes,
        "boards": boards,
    }


async def client_location_boards(session: AsyncSession, location_id: int) -> List[dict]:
    """FEAT-222: [{id, name, description}] of the location's switched-on boards, ordered (sort_order, id).
    Best effort: a read failure gives [] (the page must not break over the board tab)."""
    try:
        rows = (await session.execute(
            text("SELECT id, name, description FROM quest_boards WHERE location_id = :l AND is_active = 1 "
                 "ORDER BY sort_order, id"), {"l": location_id})).fetchall()
        return [{"id": int(r[0]), "name": r[1], "description": r[2]} for r in rows]
    except Exception as exc:
        logger.warning("Failed to read quest boards of location %s: %s", location_id, exc)
        return []

async def get_post_details(post: Post) -> dict:
    """
    Дополняет данные поста, получая профиль автора (персонажа) через Character‑service.
    Ожидается, что по эндпоинту:
      GET {settings.CHARACTER_SERVICE_URL}/characters/{character_id}/profile
    возвращается JSON с ключами:
      - character_photo
      - character_title
      - user_id
      - user_nickname
    Если вызов завершится ошибкой, используются пустые значения.
    """
    profile_url = f"{settings.CHARACTER_SERVICE_URL}/characters/{post.character_id}/profile"
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            resp = await client.get(profile_url)
            resp.raise_for_status()
            profile_data = resp.json()
        except Exception as e:
            logger.error(f"Ошибка при получении профиля персонажа {post.character_id}: {e}")
            profile_data = {
                "character_photo": "",
                "character_title": "",
                "user_id": None,
                "user_nickname": "",
                "character_name": ""
            }
    # FEAT-159: «изменено». `edited_by_admin` is derived rather than stored —
    # the author's user_id is already in the profile payload above. If the
    # profile call failed, profile_data["user_id"] is None and the flag is
    # False, so the UI falls back to a plain «изменено» and never falsely
    # accuses an admin.
    edited_by_user_id = getattr(post, "edited_by_user_id", None)
    author_user_id = profile_data.get("user_id")
    edited_by_admin = bool(
        getattr(post, "edited_at", None) is not None
        and edited_by_user_id is not None
        and author_user_id is not None
        and edited_by_user_id != author_user_id
    )

    return {
        "post_id": post.id,
        "character_id": post.character_id,
        "character_photo": profile_data.get("character_photo", ""),
        "character_title": profile_data.get("character_title", ""),
        "character_title_rarity": profile_data.get("character_title_rarity"),
        "character_level": profile_data.get("character_level"),
        "user_id": profile_data.get("user_id"),
        "user_nickname": profile_data.get("user_nickname", ""),
        "character_name": profile_data.get("character_name", ""),
        "content": post.content,
        # Plain length, the same figure the server validates against (post XP,
        # minimum length, gate budgets all go through `strip_html_tags`). Counting
        # the raw HTML here inflated it by ~30% on a formatted post.
        "length": len(strip_html_tags(post.content)),
        "created_at": post.created_at,
        "edited_at": getattr(post, "edited_at", None),
        "edited_by_admin": edited_by_admin,
    }

async def get_players_in_location(location_id: int) -> List[dict]:
    """
    Получает список персонажей (игроков), находящихся в заданной локации, через Character‑service.
    Используется новый эндпоинт:
      GET {settings.CHARACTER_SERVICE_URL}/characters/by_location?location_id={location_id}
    Ожидается, что сервис вернет список объектов с полями:
      - character_name
      - character_title
      - character_photo
    """
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/by_location?location_id={location_id}"
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(url)
            response.raise_for_status()
            players_data = response.json()
            return players_data
        except Exception as e:
            logger.error(f"Ошибка при получении персонажей для локации {location_id}: {e}")
            return []


async def get_npcs_in_location(location_id: int) -> List[dict]:
    """
    Получает список NPC, находящихся в заданной локации, через Character-service.
    GET {settings.CHARACTER_SERVICE_URL}/characters/npcs/by_location?location_id={location_id}
    """
    url = f"{settings.CHARACTER_SERVICE_URL}/characters/npcs/by_location?location_id={location_id}"
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            response = await client.get(url)
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Ошибка при получении NPC для локации {location_id}: {e}")
            return []


# -------------------------------
#   AREA
# -------------------------------
async def create_area(session: AsyncSession, data: AreaCreate) -> Area:
    new_area = Area(
        name=data.name,
        description=data.description,
        sort_order=data.sort_order,
    )
    session.add(new_area)
    await session.commit()
    await session.refresh(new_area)
    return new_area


async def update_area(session: AsyncSession, area_id: int, data: AreaUpdate) -> Area:
    result = await session.execute(select(Area).where(Area.id == area_id))
    db_area = result.scalars().first()
    if not db_area:
        raise HTTPException(status_code=404, detail="Area not found")

    for field, value in data.dict(exclude_unset=True).items():
        setattr(db_area, field, value)

    await session.commit()
    await session.refresh(db_area)
    return db_area


async def get_area_details(session: AsyncSession, area_id: int) -> Optional[dict]:
    """Returns area details with its countries."""
    result = await session.execute(
        select(Area)
        .options(selectinload(Area.countries))
        .where(Area.id == area_id)
    )
    area = result.scalars().first()
    if not area:
        return None

    return {
        "id": area.id,
        "name": area.name,
        "description": area.description,
        "map_image_url": area.map_image_url,
        "sort_order": area.sort_order,
        "countries": [
            {
                "id": c.id,
                "name": c.name,
                "description": c.description,
                "leader_id": c.leader_id,
                "map_image_url": c.map_image_url,
                "emblem_url": c.emblem_url,
                "area_id": c.area_id,
                "x": c.x,
                "y": c.y,
            }
            for c in area.countries
            if not c.is_hidden
        ],
    }


async def get_areas_list(session: AsyncSession) -> List[Area]:
    result = await session.execute(
        select(Area).order_by(Area.sort_order.asc(), Area.id.asc())
    )
    return result.scalars().all()


async def delete_area(session: AsyncSession, area_id: int) -> None:
    result = await session.execute(select(Area).where(Area.id == area_id))
    db_area = result.scalars().first()
    if not db_area:
        raise HTTPException(status_code=404, detail="Area not found")

    await session.execute(delete(Area).where(Area.id == area_id))
    await session.commit()


# -------------------------------
#   CLICKABLE ZONES
# -------------------------------
async def create_clickable_zone(session: AsyncSession, data: ClickableZoneCreate) -> ClickableZone:
    zone_data_dicts = [point.dict() for point in data.zone_data]
    new_zone = ClickableZone(
        parent_type=data.parent_type,
        parent_id=data.parent_id,
        target_type=data.target_type,
        target_id=data.target_id,
        zone_data=zone_data_dicts,
        label=data.label,
        stroke_color=data.stroke_color,
    )
    session.add(new_zone)
    await session.commit()
    await session.refresh(new_zone)
    return new_zone


async def update_clickable_zone(session: AsyncSession, zone_id: int, data: ClickableZoneUpdate) -> ClickableZone:
    result = await session.execute(select(ClickableZone).where(ClickableZone.id == zone_id))
    db_zone = result.scalars().first()
    if not db_zone:
        raise HTTPException(status_code=404, detail="ClickableZone not found")

    update_data = data.dict(exclude_unset=True)
    if "zone_data" in update_data and update_data["zone_data"] is not None:
        update_data["zone_data"] = [point.dict() for point in data.zone_data]
        # The exact outline was cut from the old shape; photo-service recomputes it
        db_zone.precise_path = None

    for field, value in update_data.items():
        setattr(db_zone, field, value)

    await session.commit()
    await session.refresh(db_zone)
    return db_zone


async def delete_clickable_zone(session: AsyncSession, zone_id: int) -> None:
    result = await session.execute(select(ClickableZone).where(ClickableZone.id == zone_id))
    db_zone = result.scalars().first()
    if not db_zone:
        raise HTTPException(status_code=404, detail="ClickableZone not found")

    await session.execute(delete(ClickableZone).where(ClickableZone.id == zone_id))
    await session.commit()


async def get_clickable_zones_by_parent(session: AsyncSession, parent_type: str, parent_id: int) -> List[ClickableZone]:
    result = await session.execute(
        select(ClickableZone).where(
            ClickableZone.parent_type == parent_type,
            ClickableZone.parent_id == parent_id,
        )
    )
    return result.scalars().all()


# -------------------------------
#   RECOMMENDED LEVEL RANGES (map cards)
# -------------------------------

LEVEL_TARGET_TYPES = ("area", "country", "region")
# Level 1 is the default for locations nobody has set a level for: it means "not set"
UNSET_RECOMMENDED_LEVEL = 1


async def auto_level_ranges(
    session: AsyncSession, target_type: str, target_ids: List[int],
) -> Dict[int, Tuple[Optional[int], Optional[int]]]:
    """min/max recommended_level of all locations inside each target.

    A location belongs to a region directly (region_id) or through its district.
    Locations at UNSET_RECOMMENDED_LEVEL are ignored.
    """
    if not target_ids or target_type not in LEVEL_TARGET_TYPES:
        return {}
    Location, District, Region, Country = models.Location, models.District, models.Region, models.Country
    region_of_location = sa_func.coalesce(Location.region_id, District.region_id)

    query = select().select_from(Location).outerjoin(District, Location.district_id == District.id)
    if target_type == "region":
        key = region_of_location
    else:
        query = query.join(Region, Region.id == region_of_location)
        if target_type == "country":
            key = Region.country_id
        else:
            query = query.join(Country, Country.id == Region.country_id)
            key = Country.area_id

    query = (
        query.add_columns(key, sa_func.min(Location.recommended_level), sa_func.max(Location.recommended_level))
        .where(key.in_(target_ids), Location.recommended_level > UNSET_RECOMMENDED_LEVEL)
        .group_by(key)
    )
    rows = (await session.execute(query)).all()
    return {row[0]: (row[1], row[2]) for row in rows}


async def manual_level_ranges(
    session: AsyncSession, target_type: str, target_ids: List[int],
) -> Dict[int, Tuple[Optional[int], Optional[int]]]:
    model = {"country": models.Country, "region": models.Region}.get(target_type)
    if model is None or not target_ids:
        return {}
    rows = (await session.execute(
        select(model.id, model.recommended_level_min, model.recommended_level_max).where(model.id.in_(target_ids))
    )).all()
    return {row[0]: (row[1], row[2]) for row in rows}


async def level_ranges_for_targets(session: AsyncSession, targets) -> Dict[Tuple[str, int], Optional[dict]]:
    """Effective range per (target_type, target_id): a manual bound wins over the computed one."""
    by_type: Dict[str, List[int]] = {}
    for target_type, target_id in targets:
        by_type.setdefault(target_type, []).append(target_id)

    result: Dict[Tuple[str, int], Optional[dict]] = {}
    for target_type, ids in by_type.items():
        ids = sorted(set(ids))
        auto = await auto_level_ranges(session, target_type, ids)
        manual = await manual_level_ranges(session, target_type, ids)
        for target_id in ids:
            auto_min, auto_max = auto.get(target_id, (None, None))
            manual_min, manual_max = manual.get(target_id, (None, None))
            low = manual_min if manual_min is not None else auto_min
            high = manual_max if manual_max is not None else auto_max
            result[(target_type, target_id)] = None if low is None and high is None else {
                "min": low,
                "max": high,
                "is_manual": manual_min is not None or manual_max is not None,
            }
    return result


# -------------------------------
#   HIERARCHY TREE
# -------------------------------
async def get_hierarchy_tree(session: AsyncSession) -> List[dict]:
    """
    Returns the full hierarchy tree: Area -> Country -> Region -> District -> Location.
    Countries without an area_id are included at the root level as type='country' nodes.
    Uses eager loading to avoid N+1 queries.
    """
    # Load all data in bulk to avoid N+1
    areas_result = await session.execute(
        select(Area).order_by(Area.sort_order.asc(), Area.id.asc())
    )
    areas = areas_result.scalars().all()

    countries_result = await session.execute(
        select(Country).where(Country.is_hidden == False)  # noqa: E712
    )
    countries = countries_result.scalars().all()

    regions_result = await session.execute(select(Region))
    regions = regions_result.scalars().all()

    districts_result = await session.execute(select(District))
    districts = districts_result.scalars().all()

    locations_result = await session.execute(select(Location))
    locations = locations_result.scalars().all()

    # Build location tree (handle parent_id hierarchy)
    locations_by_id = {}
    for loc in locations:
        locations_by_id[loc.id] = {
            "id": loc.id,
            "name": loc.name,
            "type": "location",
            "marker_type": loc.marker_type if loc.marker_type else "safe",
            "children": [],
        }

    # Assign child locations to parents
    root_locations_by_district = {}  # district_id -> list of root locations
    root_locations_by_region = {}    # region_id -> list of standalone root locations
    for loc in locations:
        if loc.parent_id and loc.parent_id in locations_by_id:
            locations_by_id[loc.parent_id]["children"].append(locations_by_id[loc.id])
        elif loc.district_id:
            root_locations_by_district.setdefault(loc.district_id, []).append(
                locations_by_id[loc.id]
            )
        elif loc.region_id:
            root_locations_by_region.setdefault(loc.region_id, []).append(
                locations_by_id[loc.id]
            )

    # Build district nodes
    districts_by_region = {}
    for district in districts:
        district_node = {
            "id": district.id,
            "name": district.name,
            "type": "district",
            "children": root_locations_by_district.get(district.id, []),
        }
        districts_by_region.setdefault(district.region_id, []).append(district_node)

    # Build region nodes (districts + standalone locations)
    regions_by_country = {}
    for region in regions:
        region_children = districts_by_region.get(region.id, []) + root_locations_by_region.get(region.id, [])
        region_node = {
            "id": region.id,
            "name": region.name,
            "type": "region",
            "children": region_children,
        }
        regions_by_country.setdefault(region.country_id, []).append(region_node)

    # Build country nodes
    countries_by_area = {}
    orphan_countries = []  # countries without area_id
    for country in countries:
        country_node = {
            "id": country.id,
            "name": country.name,
            "type": "country",
            "children": regions_by_country.get(country.id, []),
        }
        if country.area_id:
            countries_by_area.setdefault(country.area_id, []).append(country_node)
        else:
            orphan_countries.append(country_node)

    # Build area nodes
    tree = []
    for area in areas:
        area_node = {
            "id": area.id,
            "name": area.name,
            "type": "area",
            "children": countries_by_area.get(area.id, []),
        }
        tree.append(area_node)

    # Add orphan countries at root level
    tree.extend(orphan_countries)

    return tree


# -------------------------------
#   WORLD GRAPH (map screen)
# -------------------------------
async def get_world_graph(session: AsyncSession) -> dict:
    """
    Returns the whole world as a flat graph for the standalone map screen.

    Nodes are locations, resolved up to their region/country/area so the client
    can cluster them. Edges come from LocationNeighbors, deduplicated into one
    entry per unordered pair while preserving direction: `cost_ab` is always
    present, `cost_ba` is None when the reverse row is missing. The table has no
    unique constraint and the codebase writes pairs by convention only, so
    one-way and duplicated edges do occur and the navigator must respect them.

    Hidden countries (and everything beneath them) are excluded — this endpoint
    is public and must not leak unreleased content.
    """
    areas = (await session.execute(
        select(Area).order_by(Area.sort_order.asc(), Area.id.asc())
    )).scalars().all()

    countries = (await session.execute(
        select(Country).where(Country.is_hidden == False)  # noqa: E712
    )).scalars().all()
    visible_country_ids = {c.id for c in countries}

    regions = (await session.execute(select(Region))).scalars().all()
    regions = [r for r in regions if r.country_id in visible_country_ids]
    region_to_country = {r.id: r.country_id for r in regions}

    districts = (await session.execute(select(District))).scalars().all()
    districts = [d for d in districts if d.region_id in region_to_country]
    district_to_region = {d.id: d.region_id for d in districts}

    locations = (await session.execute(select(Location))).scalars().all()

    location_nodes = []
    visible_location_ids = set()
    for loc in locations:
        # A location hangs off either a district or, for standalone ones, a
        # region directly. District.region_id is NOT NULL even for nested
        # districts, so a single lookup resolves the region in both cases.
        region_id = district_to_region.get(loc.district_id) if loc.district_id else loc.region_id
        if region_id not in region_to_country:
            continue  # belongs to a hidden country, or dangling FK
        if getattr(loc, 'is_sea_zone', False) is True:
            continue  # FEAT-213: sea zones are never on the land map (defence; their country is hidden)
        visible_location_ids.add(loc.id)
        location_nodes.append({
            "id": loc.id,
            "name": loc.name,
            "region_id": region_id,
            "country_id": region_to_country[region_id],
            "district_id": loc.district_id,
            "marker_type": loc.marker_type or "safe",
            "recommended_level": loc.recommended_level,
            "no_quick_move": bool(loc.no_quick_move),
            "is_port": bool(getattr(loc, 'is_port', False)),
            "is_sea_zone": False,  # zones are dropped above
            "port_sea_zone_id": getattr(loc, 'port_sea_zone_id', None),
            "is_customs": bool(getattr(loc, 'is_customs', False)),
            "is_pirate_haven": bool(getattr(loc, 'is_pirate_haven', False)),
            "quick_travel_marker": bool(loc.quick_travel_marker),
        })

    neighbor_rows = (await session.execute(select(LocationNeighbor))).scalars().all()

    # Collapse the directed rows into one record per unordered pair.
    pairs: Dict[Tuple[int, int], dict] = {}
    duplicate_rows = 0
    for row in neighbor_rows:
        if row.location_id not in visible_location_ids or row.neighbor_id not in visible_location_ids:
            continue
        if row.location_id == row.neighbor_id:
            continue  # self-loop: meaningless for routing
        a, b = sorted((row.location_id, row.neighbor_id))
        forward = row.location_id == a
        entry = pairs.get((a, b))
        if entry is None:
            entry = {"a": a, "b": b, "cost_ab": None, "cost_ba": None, "auto": False}
            pairs[(a, b)] = entry
        key = "cost_ab" if forward else "cost_ba"
        if entry[key] is not None:
            duplicate_rows += 1
            entry[key] = min(entry[key], row.energy_cost)
        else:
            entry[key] = row.energy_cost
        if row.is_auto_arrow:
            entry["auto"] = True

    edges = list(pairs.values())
    one_way = sum(1 for e in edges if e["cost_ab"] is None or e["cost_ba"] is None)
    connected_ids = {e["a"] for e in edges} | {e["b"] for e in edges}

    return {
        "areas": [
            {"id": a.id, "name": a.name, "sort_order": a.sort_order} for a in areas
        ],
        "countries": [
            {"id": c.id, "name": c.name, "area_id": c.area_id} for c in countries
        ],
        "regions": [
            {"id": r.id, "name": r.name, "country_id": r.country_id} for r in regions
        ],
        "districts": [
            {"id": d.id, "name": d.name, "region_id": d.region_id} for d in districts
        ],
        "locations": location_nodes,
        "edges": edges,
        "stats": {
            "locations": len(location_nodes),
            "edges": len(edges),
            "isolated": len(visible_location_ids - connected_ids),
            "one_way_edges": one_way,
            "duplicate_rows": duplicate_rows,
        },
    }


# -------------------------------
#   GAME RULES
# -------------------------------
async def get_all_rules(
    session: AsyncSession, section: Optional[str] = None
) -> List[GameRule]:
    """Возвращает правила, отсортированные по sort_order ASC, id ASC.

    Без `section` возвращает ВСЕ правила — так же, как до FEAT-173
    (обратная совместимость при выкатке: старый бандл не шлёт параметр).
    """
    query = select(GameRule)
    if section is not None:
        query = query.where(GameRule.section == section)
    result = await session.execute(
        query.order_by(GameRule.sort_order.asc(), GameRule.id.asc())
    )
    return result.scalars().all()


async def get_rule_by_id(session: AsyncSession, rule_id: int) -> Optional[GameRule]:
    """Возвращает правило по ID или None."""
    result = await session.execute(
        select(GameRule).where(GameRule.id == rule_id)
    )
    return result.scalars().first()


async def create_rule(session: AsyncSession, data: GameRuleCreate) -> GameRule:
    """Создаёт новое правило."""
    # Модель собирается по полям: незаявленное поле молча теряется
    # (так уже теряется image_url — его пишет photo-service отдельно).
    new_rule = GameRule(
        title=data.title,
        section=data.section,
        content=data.content,
        sort_order=data.sort_order,
    )
    session.add(new_rule)
    await session.commit()
    await session.refresh(new_rule)
    return new_rule


async def update_rule(session: AsyncSession, rule_id: int, data: GameRuleUpdate) -> GameRule:
    """Частично обновляет правило (exclude_unset)."""
    result = await session.execute(
        select(GameRule).where(GameRule.id == rule_id)
    )
    db_rule = result.scalars().first()
    if not db_rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")

    for field, value in data.dict(exclude_unset=True).items():
        setattr(db_rule, field, value)

    await session.commit()
    await session.refresh(db_rule)
    return db_rule


async def delete_rule(session: AsyncSession, rule_id: int) -> None:
    """Удаляет правило по ID."""
    result = await session.execute(
        select(GameRule).where(GameRule.id == rule_id)
    )
    db_rule = result.scalars().first()
    if not db_rule:
        raise HTTPException(status_code=404, detail="Правило не найдено")

    await session.execute(
        delete(GameRule).where(GameRule.id == rule_id)
    )
    await session.commit()


async def reorder_rules(session: AsyncSession, order_items: List[GameRuleReorderItem]) -> None:
    """Массово обновляет sort_order для списка правил."""
    for item in order_items:
        result = await session.execute(
            select(GameRule).where(GameRule.id == item.id)
        )
        db_rule = result.scalars().first()
        if db_rule:
            db_rule.sort_order = item.sort_order
    await session.commit()


# -------------------------------
#   GAME TIME
# -------------------------------
import math
from datetime import datetime

YEAR_SEGMENTS = [
    {"name": "spring",    "type": "season",     "real_days": 39},
    {"name": "beltane",   "type": "transition",  "real_days": 10},
    {"name": "summer",    "type": "season",     "real_days": 39},
    {"name": "lughnasad", "type": "transition",  "real_days": 10},
    {"name": "autumn",    "type": "season",     "real_days": 39},
    {"name": "samhain",   "type": "transition",  "real_days": 10},
    {"name": "winter",    "type": "season",     "real_days": 39},
    {"name": "imbolc",    "type": "transition",  "real_days": 10},
]
DAYS_PER_YEAR = 196
DAYS_PER_WEEK = 3

VALID_SEGMENT_NAMES = [s["name"] for s in YEAR_SEGMENTS]


def compute_game_time(epoch: datetime, offset_days: int, now: datetime) -> dict:
    """
    Pure function: computes the current in-game time based on epoch, offset, and real time.
    Returns dict with year, segment_name, segment_type, week, is_transition.
    """
    elapsed_seconds = (now - epoch).total_seconds()
    elapsed_real_days = math.floor(elapsed_seconds / 86400) + offset_days

    if elapsed_real_days < 0:
        elapsed_real_days = 0

    year = elapsed_real_days // DAYS_PER_YEAR + 1
    day_in_year = elapsed_real_days % DAYS_PER_YEAR

    current_segment = YEAR_SEGMENTS[0]
    day_in_segment = day_in_year
    cumulative = 0
    for segment in YEAR_SEGMENTS:
        if day_in_year < cumulative + segment["real_days"]:
            current_segment = segment
            day_in_segment = day_in_year - cumulative
            break
        cumulative += segment["real_days"]

    if current_segment["type"] == "season":
        week = day_in_segment // DAYS_PER_WEEK + 1
        is_transition = False
    else:
        week = None
        is_transition = True

    return {
        "year": year,
        "segment_name": current_segment["name"],
        "segment_type": current_segment["type"],
        "week": week,
        "is_transition": is_transition,
    }


async def get_game_time_config(session: AsyncSession) -> Optional[GameTimeConfig]:
    """Returns the singleton game time config row, or None if not found."""
    result = await session.execute(select(GameTimeConfig))
    return result.scalars().first()


async def update_game_time_config(
    session: AsyncSession, data: dict
) -> GameTimeConfig:
    """
    Updates the singleton game time config row.
    Creates a default row if none exists.
    data keys: epoch (datetime), offset_days (int)
    """
    result = await session.execute(select(GameTimeConfig))
    config = result.scalars().first()

    if not config:
        config = GameTimeConfig()
        session.add(config)
        await session.flush()

    if "epoch" in data and data["epoch"] is not None:
        config.epoch = data["epoch"]
    if "offset_days" in data and data["offset_days"] is not None:
        config.offset_days = data["offset_days"]

    await session.commit()
    await session.refresh(config)
    return config


# -------------------------------
#   LOCATION LOOT
# -------------------------------
async def get_location_loot(session: AsyncSession, location_id: int) -> List[dict]:
    """
    Получает список лута в локации, обогащая данными из таблицы items (shared DB).
    """
    query = text("""
        SELECT ll.id, ll.location_id, ll.item_id, ll.quantity,
               ll.dropped_by_character_id, ll.dropped_at,
               i.name AS item_name, i.image AS item_image,
               i.item_rarity, i.item_type
        FROM location_loot ll
        LEFT JOIN items i ON ll.item_id = i.id
        WHERE ll.location_id = :location_id
        ORDER BY ll.dropped_at DESC
    """)
    result = await session.execute(query, {"location_id": location_id})
    rows = result.fetchall()
    return [
        {
            "id": row[0],
            "location_id": row[1],
            "item_id": row[2],
            "quantity": row[3],
            "dropped_by_character_id": row[4],
            "dropped_at": row[5],
            "item_name": row[6],
            "item_image": row[7],
            "item_rarity": row[8],
            "item_type": row[9],
        }
        for row in rows
    ]


async def create_location_loot(
    session: AsyncSession,
    location_id: int,
    item_id: int,
    quantity: int,
    character_id: Optional[int] = None,
) -> LocationLoot:
    """Создаёт запись лута в локации."""
    loot = LocationLoot(
        location_id=location_id,
        item_id=item_id,
        quantity=quantity,
        dropped_by_character_id=character_id,
    )
    session.add(loot)
    await session.commit()
    await session.refresh(loot)
    return loot


async def pickup_location_loot(session: AsyncSession, loot_id: int) -> Optional[dict]:
    """
    Забирает лут: SELECT FOR UPDATE + удаление.
    Возвращает данные лута или None, если не найден.
    """
    stmt = select(LocationLoot).where(LocationLoot.id == loot_id).with_for_update()
    result = await session.execute(stmt)
    loot = result.scalars().first()
    if not loot:
        return None

    loot_data = {
        "id": loot.id,
        "location_id": loot.location_id,
        "item_id": loot.item_id,
        "quantity": loot.quantity,
        "dropped_by_character_id": loot.dropped_by_character_id,
        "dropped_at": loot.dropped_at,
    }

    await session.delete(loot)
    await session.commit()
    return loot_data


# -------------------------------
#   LOCATION FAVORITES
# -------------------------------
async def add_favorite(session: AsyncSession, user_id: int, location_id: int) -> LocationFavorite:
    """Add a location to user's favorites. Raises 409 if already favorited."""
    fav = LocationFavorite(user_id=user_id, location_id=location_id)
    session.add(fav)
    try:
        await session.commit()
        await session.refresh(fav)
        return fav
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Локация уже в избранном")


async def remove_favorite(session: AsyncSession, user_id: int, location_id: int) -> None:
    """Remove a location from user's favorites. Raises 404 if not found."""
    result = await session.execute(
        select(LocationFavorite).where(
            LocationFavorite.user_id == user_id,
            LocationFavorite.location_id == location_id,
        )
    )
    fav = result.scalars().first()
    if not fav:
        raise HTTPException(status_code=404, detail="Локация не найдена в избранном")
    await session.delete(fav)
    await session.commit()


async def get_favorite_user_ids(session: AsyncSession, location_id: int) -> List[int]:
    """Returns list of user_ids who favorited the given location."""
    result = await session.execute(
        select(LocationFavorite.user_id).where(LocationFavorite.location_id == location_id)
    )
    return [row[0] for row in result.fetchall()]


async def is_favorited(session: AsyncSession, user_id: int, location_id: int) -> bool:
    """Check if a user has favorited a location."""
    result = await session.execute(
        select(LocationFavorite.id).where(
            LocationFavorite.user_id == user_id,
            LocationFavorite.location_id == location_id,
        )
    )
    return result.scalars().first() is not None


# -------------------------------
#   POST MODERATION
# -------------------------------
async def create_deletion_request(
    session: AsyncSession, post_id: int, user_id: int, reason: Optional[str] = None
) -> PostDeletionRequest:
    """Create a deletion request for a post. User must own the post. No duplicate pending requests."""
    # Verify post exists
    result = await session.execute(select(Post).where(Post.id == post_id))
    post = result.scalars().first()
    if not post:
        raise HTTPException(status_code=404, detail="Пост не найден")

    # Verify user owns the post (check via character ownership — post has character_id,
    # we need to check that the character belongs to the user)
    char_result = await session.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": post.character_id},
    )
    char_row = char_result.fetchone()
    if not char_row or char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете запрашивать удаление только своих постов")

    # Check no duplicate pending request
    existing = await session.execute(
        select(PostDeletionRequest).where(
            PostDeletionRequest.post_id == post_id,
            PostDeletionRequest.user_id == user_id,
            PostDeletionRequest.status == "pending",
        )
    )
    if existing.scalars().first():
        raise HTTPException(status_code=409, detail="Запрос на удаление этого поста уже существует")

    req = PostDeletionRequest(
        post_id=post_id,
        user_id=user_id,
        reason=reason,
        status="pending",
    )
    session.add(req)
    await session.commit()
    await session.refresh(req)
    return req


async def create_report(
    session: AsyncSession, post_id: int, user_id: int, reason: Optional[str] = None
) -> PostReport:
    """Create a report for a post. One report per user per post (unique constraint)."""
    # Verify post exists
    result = await session.execute(select(Post).where(Post.id == post_id))
    if not result.scalars().first():
        raise HTTPException(status_code=404, detail="Пост не найден")

    report = PostReport(
        post_id=post_id,
        user_id=user_id,
        reason=reason,
        status="pending",
    )
    session.add(report)
    try:
        await session.commit()
        await session.refresh(report)
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail="Вы уже отправляли жалобу на этот пост")
    return report


async def _enrich_moderation_items(items: List[dict]) -> List[dict]:
    """Resolve post-author and requester names for a moderation queue page.

    Runs **after** the SQL query, once per request on deduped id sets, so the
    outbound call count equals the number of distinct ids — not the row count —
    and a slow downstream service never holds a DB session open. Every lookup
    degrades to `None` (the UI renders «Персонаж #id» / «Пользователь #id»);
    it must never turn a queue listing into a 500.
    """
    if not items:
        return items

    character_ids = [
        it["post_character_id"] for it in items if it.get("post_character_id")
    ]
    user_ids = [it["user_id"] for it in items if it.get("user_id")]

    try:
        char_map = await _fetch_character_brief_map(character_ids)
    except Exception as exc:
        logger.warning("moderation character enrichment failed: %s", exc)
        char_map = {}
    try:
        user_map = await _fetch_username_map(user_ids)
    except Exception as exc:
        logger.warning("moderation username enrichment failed: %s", exc)
        user_map = {}

    for it in items:
        cid = it.get("post_character_id")
        brief = char_map.get(cid) if cid else None
        # An empty name from character-service means "not resolved" -> None.
        it["post_character_name"] = (brief or {}).get("name") or None
        it["requester_username"] = user_map.get(it.get("user_id")) or None
    return items


async def count_pending_moderation(session: AsyncSession) -> dict:
    """FEAT-232: how many items wait in each post-moderation queue — the admin tile counter.

    Plain COUNTs over the same three queues the moderation page lists (status ``pending``),
    without the post joins and the name enrichment of the list endpoints.
    """
    counts = {}
    for key, model in (
        ("deletion_requests", PostDeletionRequest),
        ("reports", PostReport),
        ("gate_requests", PostGateRequest),
    ):
        result = await session.execute(
            select(sa_func.count(model.id)).where(model.status == "pending")
        )
        counts[key] = int(result.scalar() or 0)
    counts["total"] = sum(counts.values())
    return counts


async def get_pending_deletion_requests(session: AsyncSession) -> List[dict]:
    """List all pending deletion requests with post content."""
    result = await session.execute(
        select(PostDeletionRequest, Post)
        .outerjoin(Post, PostDeletionRequest.post_id == Post.id)
        .where(PostDeletionRequest.status == "pending")
        .order_by(PostDeletionRequest.created_at.desc())
    )
    rows = result.all()
    items = []
    for req, post in rows:
        items.append({
            "id": req.id,
            "post_id": req.post_id,
            "user_id": req.user_id,
            "reason": req.reason,
            "status": req.status,
            "created_at": req.created_at,
            "reviewed_at": req.reviewed_at,
            "post_content": post.content if post else None,
            "post_character_id": post.character_id if post else None,
            "post_location_id": post.location_id if post else None,
            "post_created_at": post.created_at if post else None,
        })
    return await _enrich_moderation_items(items)


async def get_pending_reports(session: AsyncSession) -> List[dict]:
    """List all pending reports with post content."""
    result = await session.execute(
        select(PostReport, Post)
        .outerjoin(Post, PostReport.post_id == Post.id)
        .where(PostReport.status == "pending")
        .order_by(PostReport.created_at.desc())
    )
    rows = result.all()
    items = []
    for report, post in rows:
        items.append({
            "id": report.id,
            "post_id": report.post_id,
            "user_id": report.user_id,
            "reason": report.reason,
            "status": report.status,
            "created_at": report.created_at,
            "reviewed_at": report.reviewed_at,
            "post_content": post.content if post else None,
            "post_character_id": post.character_id if post else None,
            "post_location_id": post.location_id if post else None,
            "post_created_at": post.created_at if post else None,
        })
    await _attach_ai_sources(session, items)  # FEAT-246 §3.4-F
    return await _enrich_moderation_items(items)


async def _attach_ai_sources(session: AsyncSession, items: List[dict]) -> None:
    """FEAT-246: a reported AI NPC reply carries the player's post it answered (`ai_source`). Two batch reads."""
    post_ids = sorted({int(i["post_id"]) for i in items if i.get("post_id")})
    if not post_ids:
        return
    links = (await session.execute(
        text("SELECT reply_post_id, source_post_id FROM npc_ai_replies "
             "WHERE status = 'done' AND reply_post_id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": post_ids})).fetchall()
    if not links:
        return
    by_reply = {int(r[0]): int(r[1]) for r in links}
    sources = {int(r[0]): (r[1], r[2]) for r in (await session.execute(
        text("SELECT p.id, p.content, c.name FROM posts p LEFT JOIN characters c ON c.id = p.character_id "
             "WHERE p.id IN :ids").bindparams(bindparam("ids", expanding=True)),
        {"ids": sorted(set(by_reply.values()))})).fetchall()}
    for item in items:
        src_id = by_reply.get(int(item["post_id"])) if item.get("post_id") else None
        if src_id is not None:
            content, name = sources.get(src_id, (None, None))
            item["ai_source"] = {"post_id": src_id, "character_name": name, "content": content}


async def _close_sibling_moderation_rows(
    session: AsyncSession,
    post_id: int,
    skip_request_id: Optional[int],
    skip_report_id: Optional[int],
    admin_user_id: int,
) -> None:
    """Close the other pending moderation rows about a post that was just deleted.

    Two players can report the same post. Under the old `ON DELETE CASCADE` the
    siblings were silently destroyed; under `SET NULL` (migration 037) they
    would survive as `pending` rows pointing at nothing — dead work in the
    queue. The outcome they asked for (the post is gone) has in fact been
    achieved by a real moderator decision, so we record it as such and attribute
    it to that moderator. Runs in the caller's transaction — no commit here.
    """
    await session.execute(
        text(
            "UPDATE post_deletion_requests "
            "SET status='approved', reviewed_by_user_id=:u, reviewed_at=NOW() "
            "WHERE post_id = :p AND status = 'pending' AND (:skip IS NULL OR id <> :skip)"
        ),
        {"p": post_id, "u": admin_user_id, "skip": skip_request_id},
    )
    await session.execute(
        text(
            "UPDATE post_reports "
            "SET status='resolved', reviewed_by_user_id=:u, reviewed_at=NOW() "
            "WHERE post_id = :p AND status = 'pending' AND (:skip IS NULL OR id <> :skip)"
        ),
        {"p": post_id, "u": admin_user_id, "skip": skip_report_id},
    )
    # FEAT-159: a pending gate request about a post that no longer exists can
    # only ever be rejected — approving it would call `create_action_gates`
    # with a dangling `post_id`, handing out rights the text that paid for them
    # no longer backs. FEAT-158's rule stands: a post removed by moderation
    # leaves no rights behind.
    await session.execute(
        text(
            "UPDATE post_gate_requests "
            "SET status='rejected', reviewed_by_user_id=:u, reviewed_at=NOW() "
            "WHERE post_id = :p AND status = 'pending'"
        ),
        {"p": post_id, "u": admin_user_id},
    )


async def review_deletion_request(
    session: AsyncSession, request_id: int, action: str, admin_user_id: int
) -> PostDeletionRequest:
    """Review a deletion request. If approved, delete the post."""
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Действие должно быть 'approve' или 'reject'")

    result = await session.execute(
        select(PostDeletionRequest).where(PostDeletionRequest.id == request_id)
    )
    req = result.scalars().first()
    if not req:
        raise HTTPException(status_code=404, detail="Запрос на удаление не найден")
    if req.status != "pending":
        raise HTTPException(status_code=400, detail="Запрос уже рассмотрен")

    # Capture the post id before the delete: afterwards the FK sets the column
    # to NULL (migration 037) and the in-session attribute goes stale.
    post_id = req.post_id

    if action == "approve":
        if post_id is not None:
            # Revoke the rights the post granted, then delete it (same transaction)
            await expire_action_gates_for_post(session, post_id)
            # Siblings must be closed BEFORE the delete: afterwards the FK has
            # already nulled their post_id and they can no longer be found.
            await _close_sibling_moderation_rows(session, post_id, req.id, None, admin_user_id)
            await session.execute(delete(Post).where(Post.id == post_id))
        req.status = "approved"
    else:
        req.status = "rejected"

    req.reviewed_by_user_id = admin_user_id
    req.reviewed_at = sa_func.now()
    await session.commit()
    await session.refresh(req)
    return req


async def review_report(
    session: AsyncSession, report_id: int, action: str, admin_user_id: int
) -> PostReport:
    """Review a report. If resolved, optionally delete the post."""
    if action not in ("resolve", "dismiss"):
        raise HTTPException(status_code=400, detail="Действие должно быть 'resolve' или 'dismiss'")

    result = await session.execute(
        select(PostReport).where(PostReport.id == report_id)
    )
    report = result.scalars().first()
    if not report:
        raise HTTPException(status_code=404, detail="Жалоба не найдена")
    if report.status != "pending":
        raise HTTPException(status_code=400, detail="Жалоба уже рассмотрена")

    # See review_deletion_request: read post_id before the delete nulls it.
    post_id = report.post_id

    if action == "resolve":
        if post_id is not None:
            # Revoke the rights the post granted, then delete it (same transaction)
            await expire_action_gates_for_post(session, post_id)
            # Close siblings before the delete — see review_deletion_request.
            await _close_sibling_moderation_rows(session, post_id, None, report.id, admin_user_id)
            await session.execute(delete(Post).where(Post.id == post_id))
        report.status = "resolved"
    else:
        report.status = "dismissed"

    report.reviewed_by_user_id = admin_user_id
    report.reviewed_at = sa_func.now()
    await session.commit()
    await session.refresh(report)
    return report


# -------------------------------
#   GATE REQUEST MODERATION (FEAT-159, T9)
# -------------------------------

# Which kind of entity a gate target id points at. combat / pvp / npc_dialogue
# all name a row in `characters` (mobs and NPCs are characters with is_npc=1 —
# see battle-service `_validate_location_mob`); gathering names a local
# `gathering_nodes` row; dungeon names a `dungeons` row owned by
# dungeon-service in the same database.
_GATE_TARGET_KIND = {
    "combat": "character",
    "pvp": "character",
    "npc_dialogue": "character",
    "gathering": "gathering_node",
    "dungeon": "dungeon",
    "caravan": "caravan",   # FEAT-211: an econ_caravans row (character-service table)
    # FEAT-237 stage 3: player / NPC interactions — all name a `characters` row.
    "trade": "character",
    "duel": "character",
    "party_invite": "character",
    "npc_attack": "character",
    "board": None,          # FEAT-222 D7: targetless — the whole location's quest boards
}
GATE_TARGETLESS_NAME = "Все доски объявлений локации"
GATE_TARGETLESS_STATE = "без цели — вся локация"


async def _resolve_gate_targets(session: AsyncSession, items: List[dict]) -> List[dict]:
    """Fill ``targets_resolved`` on a gate-request queue page (FEAT-159, 3.9).

    ``{action_type: [{"id", "name", "state"}]}`` — the admin sees each target's
    real name and current state so a human can judge whether the retro-added
    intent is honest. Section 3.9 ruled that we **show, not block**: there is no
    reliable way to know when a target entered a location, so a human decides.

    Therefore it must never reject a request and never 500. Every lookup is
    wrapped; on failure the target degrades to a bare id with an unknown state,
    exactly the way ``_enrich_moderation_items`` degrades to «Персонаж #id». A
    mob legitimately killed between the request and the review must not
    auto-deny an otherwise valid request.
    """
    if not items:
        return items

    char_ids, node_ids, dungeon_ids, caravan_ids = set(), set(), set(), set()
    for it in items:
        for g in (it.get("gates") or []):
            kind = _GATE_TARGET_KIND.get(g.get("action_type"))
            for t in (g.get("targets") or []):
                if t is None:
                    continue
                if kind == "character":
                    char_ids.add(int(t))
                elif kind == "gathering_node":
                    node_ids.add(int(t))
                elif kind == "dungeon":
                    dungeon_ids.add(int(t))
                elif kind == "caravan":
                    caravan_ids.add(int(t))

    async def _rows(sql: str, ids: set):
        """One best-effort batch read. A failure (missing table, driver error)
        rolls the read-only transaction back so the next lookup still works."""
        if not ids:
            return []
        from sqlalchemy import bindparam
        try:
            res = await session.execute(
                text(sql).bindparams(bindparam("ids", expanding=True)),
                {"ids": list(ids)},
            )
            return res.fetchall()
        except Exception as exc:
            logger.warning("gate target resolution failed (%s...): %s", sql[:40], exc)
            try:
                await session.rollback()
            except Exception:
                pass
            return []

    chars = {}
    for r in await _rows(
        "SELECT id, name, is_npc, npc_status, current_location_id "
        "FROM characters WHERE id IN :ids",
        char_ids,
    ):
        chars[int(r[0])] = {
            "name": r[1], "is_npc": bool(r[2]),
            "npc_status": r[3], "location_id": r[4],
        }
    # Mob liveness lives in active_mobs, not in characters.npc_status.
    mobs = {}
    for r in await _rows(
        "SELECT character_id, status FROM active_mobs WHERE character_id IN :ids",
        char_ids,
    ):
        mobs[int(r[0])] = r[1]

    nodes = {}
    for r in await _rows(
        "SELECT id, node_name, location_id, is_enabled FROM gathering_nodes WHERE id IN :ids",
        node_ids,
    ):
        nodes[int(r[0])] = {"name": r[1], "location_id": r[2], "enabled": bool(r[3])}

    dungeons = {}
    for r in await _rows(
        "SELECT id, name, location_id, is_active FROM dungeons WHERE id IN :ids",
        dungeon_ids,
    ):
        dungeons[int(r[0])] = {"name": r[1], "location_id": r[2], "active": bool(r[3])}

    caravans = {}
    for r in await _rows(
        "SELECT c.id, g.name, c.current_location_id, c.status, c.is_physical, c.arrived_at "
        "FROM econ_caravans c LEFT JOIN econ_goods_groups g ON g.code = c.group_code "
        "WHERE c.id IN :ids",
        caravan_ids,
    ):
        caravans[int(r[0])] = {
            "name": f"Караван: {r[1]}" if r[1] else f"Караван #{int(r[0])}",
            "location_id": r[2],
            "on_road": r[3] == "in_transit" and bool(r[4]) and r[5] is None,
        }

    def _where(entity_location_id, loc_id) -> str:
        if entity_location_id is None or loc_id is None:
            return ", локация неизвестна"
        return (
            ", в этой локации"
            if int(entity_location_id) == int(loc_id)
            else ", в другой локации"
        )

    for it in items:
        loc_id = it.get("location_id")
        resolved = {}
        for g in (it.get("gates") or []):
            at = g.get("action_type")
            kind = _GATE_TARGET_KIND.get(at)
            bucket = resolved.setdefault(at, [])
            if at in TARGETLESS_GATE_TYPES:  # FEAT-222 D7: nothing to look up
                if not bucket:
                    bucket.append({"id": None, "name": GATE_TARGETLESS_NAME,
                                   "state": GATE_TARGETLESS_STATE})
                continue
            for t in (g.get("targets") or []):
                if t is None:
                    bucket.append({"id": None, "name": None, "state": "цель не указана"})
                    continue
                tid = int(t)
                name, state = None, "цель не найдена"
                if kind == "character":
                    info = chars.get(tid)
                    if info:
                        name = info["name"]
                        if tid in mobs:
                            state = {
                                "alive": "моб, жив",
                                "in_battle": "моб, в бою",
                                "dead": "моб, мёртв",
                            }.get(mobs[tid], "моб")
                        elif info["is_npc"]:
                            state = "НПС, мёртв" if info["npc_status"] == "dead" else "НПС"
                        else:
                            state = "игрок"
                        state += _where(info["location_id"], loc_id)
                elif kind == "gathering_node":
                    info = nodes.get(tid)
                    if info:
                        name = info["name"]
                        state = "узел сбора" if info["enabled"] else "узел сбора, отключён"
                        state += _where(info["location_id"], loc_id)
                elif kind == "dungeon":
                    info = dungeons.get(tid)
                    if info:
                        name = info["name"]
                        state = "подземелье" if info["active"] else "подземелье, отключено"
                        state += _where(info["location_id"], loc_id)
                elif kind == "caravan":
                    info = caravans.get(tid)
                    if info:
                        name = info["name"]
                        state = "караван в пути" if info["on_road"] else "караван уже не в пути"
                        state += _where(info["location_id"], loc_id)
                else:
                    state = "неизвестный тип намерения"
                bucket.append({"id": tid, "name": name, "state": state})
        it["targets_resolved"] = resolved
    return items


async def get_pending_gate_requests(session: AsyncSession) -> List[dict]:
    """List pending retro-gate requests for the moderation queue (FEAT-159).

    Same shape and the same enrichment helper as the deletion-request and report
    queues (``_enrich_moderation_items``), plus the gate payload and
    ``targets_resolved``.
    """
    result = await session.execute(
        select(PostGateRequest, Post, Location)
        .outerjoin(Post, PostGateRequest.post_id == Post.id)
        .outerjoin(Location, PostGateRequest.location_id == Location.id)
        .where(PostGateRequest.status == "pending")
        .order_by(PostGateRequest.created_at.desc())
    )
    items = []
    for req, post, location in result.all():
        items.append({
            "id": req.id,
            "post_id": req.post_id,
            "user_id": req.user_id,
            "character_id": req.character_id,
            "location_id": req.location_id,
            "gates": _decode_gates_json(req.gates),
            "status": req.status,
            "created_at": req.created_at,
            "reviewed_at": req.reviewed_at,
            "post_content": post.content if post else None,
            # `post_character_id` is what `_enrich_moderation_items` resolves;
            # it falls back to the request's own character because an admin may
            # have filed the request while editing somebody else's post.
            "post_character_id": post.character_id if post else req.character_id,
            "post_location_id": post.location_id if post else req.location_id,
            "post_created_at": post.created_at if post else None,
            "post_edited_at": post.edited_at if post else None,
            "post_location_name": location.name if location else None,
        })
    items = await _enrich_moderation_items(items)
    return await _resolve_gate_targets(session, items)


async def review_gate_request(
    session: AsyncSession, request_id: int, action: str, admin_user_id: int
) -> dict:
    """Approve or reject a retro-gate request (FEAT-159, sections 3.7 / 3.8).

    **Approval re-checks everything, in this order, and refuses rather than
    grants if any step fails:**

    1. the request is still ``pending`` — a second reviewer must not grant twice;
    2. the post still exists (``post_id`` survives deletion as NULL, migration
       037) — gates for a deleted post would be rights nothing backs;
    3. the character is still in the request's location — leaving a location is
       what kills gates (``expire_gate_requests``), and an approval must not
       resurrect one;
    4. **the full merged symbol budget again**, over the post's *current* text.
       The post can have been edited and shortened between the request and the
       review, and approving then would hand out gates the text no longer pays
       for. Assembled by the same ``merge_gate_lists`` +
       ``required_symbols_for_gates`` pair as ``edit_post`` — deliberately not a
       second, drifting summation.

    Only then are the gates created. **Rejection leaves nothing behind** — the
    status, the reviewer and the timestamp, and no ``action_gates`` row at all
    (FEAT-158's rule: a rejected decision grants no rights).

    The status UPDATE is issued *before* ``create_action_gates`` so that the
    commit inside that function makes both writes atomic: there is no window in
    which gates exist against a request still marked ``pending``.
    """
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="Действие должно быть 'approve' или 'reject'")

    row = (await session.execute(
        text(
            "SELECT id, post_id, character_id, location_id, user_id, gates, status "
            "FROM post_gate_requests WHERE id = :rid FOR UPDATE"
        ),
        {"rid": request_id},
    )).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    # 1. still pending
    if row.status != "pending":
        raise HTTPException(status_code=400, detail="Заявка уже рассмотрена")

    post_id = row.post_id
    requested_gates = _decode_gates_json(row.gates)

    if action == "approve":
        # 2. the post still exists
        if post_id is None:
            raise HTTPException(
                status_code=409, detail="Пост удалён — заявку можно только отклонить"
            )
        post = (await session.execute(
            text("SELECT id, content FROM posts WHERE id = :pid FOR UPDATE"),
            {"pid": post_id},
        )).fetchone()
        if not post:
            raise HTTPException(
                status_code=409, detail="Пост удалён — заявку можно только отклонить"
            )

        # 3. the character is still in the location the gate would be granted on
        char_loc = (await session.execute(
            text("SELECT current_location_id FROM characters WHERE id = :cid"),
            {"cid": row.character_id},
        )).fetchone()
        if (
            not char_loc
            or char_loc[0] is None
            or int(char_loc[0]) != int(row.location_id)
        ):
            raise HTTPException(
                status_code=409,
                detail="Персонаж покинул локацию — заявка больше не действительна",
            )

        # 4. the full merged budget, against the post's CURRENT text
        existing_gates = await gate_list_for_post(session, post_id)
        other_pending = [
            gl for rid, gl in await pending_gate_requests_for_post(session, post_id)
            if int(rid) != int(request_id)
        ]
        merged_gates = merge_gate_lists(existing_gates, *other_pending, requested_gates)
        char_count = len(strip_html_tags(post.content or ""))
        required = required_symbols_for_gates(merged_gates)
        if char_count < required:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Текст поста больше не оплачивает эти действия: нужно минимум "
                    f"{required} символов (сейчас: {char_count})"
                ),
            )

        await session.execute(
            text(
                "UPDATE post_gate_requests SET status='approved', "
                "reviewed_by_user_id=:u, reviewed_at=NOW() WHERE id = :rid"
            ),
            {"u": admin_user_id, "rid": request_id},
        )
        # The only place approval differs from a normal post: the existing
        # function, unchanged. Its commit commits the status update too.
        await create_action_gates(
            session, row.character_id, row.location_id, post_id, requested_gates
        )
    else:
        # Rejection: status, reviewer, timestamp — and nothing else.
        await session.execute(
            text(
                "UPDATE post_gate_requests SET status='rejected', "
                "reviewed_by_user_id=:u, reviewed_at=NOW() WHERE id = :rid"
            ),
            {"u": admin_user_id, "rid": request_id},
        )

    await session.commit()

    saved = (await session.execute(
        text(
            "SELECT id, post_id, character_id, location_id, user_id, gates, status, "
            "       created_at, reviewed_at FROM post_gate_requests WHERE id = :rid"
        ),
        {"rid": request_id},
    )).fetchone()
    return {
        "id": int(saved.id),
        "post_id": saved.post_id,
        "user_id": saved.user_id,
        "character_id": saved.character_id,
        "location_id": saved.location_id,
        "gates": _decode_gates_json(saved.gates),
        "status": saved.status,
        "created_at": saved.created_at,
        "reviewed_at": saved.reviewed_at,
    }


# -------------------------------
#   DIALOGUE TREE CRUD
# -------------------------------
MSG_SECOND_ACTIVE_TREE = ("У этого НПС уже есть активное дерево диалога (id {tree_id}). "
                          "Выключите его или добавьте варианты в него.")


async def ensure_single_active_tree(session: AsyncSession, npc_id: int, exclude_tree_id: Optional[int] = None) -> None:
    """FEAT-234: an NPC has at most ONE active dialogue tree (the player sees only one). 409 with the id of the active
    tree already there. App-level check (no DB constraint: a partial unique on `is_active` is awkward in MySQL)."""
    query = select(DialogueTree.id).where(DialogueTree.npc_id == npc_id, DialogueTree.is_active == True)  # noqa: E712
    if exclude_tree_id is not None:
        query = query.where(DialogueTree.id != exclude_tree_id)
    existing = (await session.execute(query.order_by(DialogueTree.id).limit(1))).scalars().first()
    if existing is not None:
        raise HTTPException(status_code=409, detail=MSG_SECOND_ACTIVE_TREE.format(tree_id=int(existing)))


async def create_dialogue_tree(session: AsyncSession, data: dict) -> DialogueTree:
    """Create a dialogue tree with nodes and options, resolving index-based links."""
    nodes_data = data.get("nodes", [])
    if data.get("is_active", True):  # FEAT-234: one active tree per NPC
        await ensure_single_active_tree(session, data["npc_id"])
    await validate_dialogue_action_targets(session, data["npc_id"], nodes_data)
    tree = DialogueTree(
        npc_id=data["npc_id"],
        title=data["title"],
        is_active=data.get("is_active", True),
    )
    session.add(tree)
    await session.flush()  # get tree.id

    db_nodes = []
    for node_data in nodes_data:
        node = DialogueNode(
            tree_id=tree.id,
            npc_text=node_data["npc_text"],
            is_root=node_data.get("is_root", False),
            sort_order=node_data.get("sort_order", 0),
            action_type=node_data.get("action_type"),
            action_data=node_data.get("action_data"),
            claim_key=new_claim_key(),
        )
        session.add(node)
        db_nodes.append(node)

    await session.flush()  # get all node ids

    # Now create options with resolved next_node_id
    for i, node_data in enumerate(nodes_data):
        for opt_data in node_data.get("options", []):
            next_node_id = None
            next_node_index = opt_data.get("next_node_index")
            if next_node_index is not None and 0 <= next_node_index < len(db_nodes):
                next_node_id = db_nodes[next_node_index].id

            option = DialogueOption(
                node_id=db_nodes[i].id,
                text=opt_data["text"],
                next_node_id=next_node_id,
                sort_order=opt_data.get("sort_order", 0),
                condition=opt_data.get("condition"),
                **_option_logic_fields(opt_data),
            )
            session.add(option)

    await session.commit()

    # Reload with relationships
    return await get_dialogue_tree(session, tree.id)


def _option_logic_fields(opt_data: dict) -> dict:
    """FEAT-220: the conditions / show-locked / branch effect of an option as stored (already normalised by
    the schema). Empty JSON is left out, so the column stays SQL NULL."""
    fields = {"show_locked": bool(opt_data.get("show_locked"))}
    if opt_data.get("conditions"):
        fields["conditions"] = list(opt_data["conditions"])
    if opt_data.get("quest_effect"):
        fields["quest_effect"] = dict(opt_data["quest_effect"])
    return fields


async def dialogue_tree_view(session: AsyncSession, tree: DialogueTree) -> dict:
    """FEAT-220: DialogueTreeRead-shaped dict — the tree + `warnings` about dangling option references."""
    return {
        "id": tree.id, "npc_id": tree.npc_id, "title": tree.title, "is_active": tree.is_active,
        "created_at": tree.created_at, "nodes": list(tree.nodes),
        "warnings": await dialogue_option_warnings(session, tree.nodes),
    }


async def get_dialogue_tree(session: AsyncSession, tree_id: int) -> Optional[DialogueTree]:
    """Get a single dialogue tree with all nodes and options."""
    result = await session.execute(
        select(DialogueTree)
        .options(
            selectinload(DialogueTree.nodes).selectinload(DialogueNode.options)
        )
        .where(DialogueTree.id == tree_id)
    )
    return result.scalars().first()


async def list_dialogue_trees(session: AsyncSession, npc_id: Optional[int] = None) -> List[DialogueTree]:
    """List dialogue trees, optionally filtered by npc_id."""
    stmt = select(DialogueTree)
    if npc_id is not None:
        stmt = stmt.where(DialogueTree.npc_id == npc_id)
    stmt = stmt.order_by(DialogueTree.id.desc())
    result = await session.execute(stmt)
    return result.scalars().all()


async def update_dialogue_tree(session: AsyncSession, tree_id: int, data: dict) -> Optional[DialogueTree]:
    """Update a dialogue tree. If nodes are provided, replace all nodes and options."""
    result = await session.execute(
        select(DialogueTree).where(DialogueTree.id == tree_id)
    )
    tree = result.scalars().first()
    if not tree:
        return None

    if data.get("title") is not None:
        tree.title = data["title"]
    if data.get("is_active") is not None:
        # FEAT-234: switching a tree ON while the NPC already has another active one -> 409 (re-saving an already
        # active tree is not a switch and is never refused)
        if data["is_active"] and not tree.is_active:
            await ensure_single_active_tree(session, tree.npc_id, exclude_tree_id=tree.id)
        tree.is_active = data["is_active"]

    if data.get("nodes") is not None:
        nodes_data = data["nodes"]
        await validate_dialogue_action_targets(session, tree.npc_id, nodes_data)
        # FEAT-218 R14: the nodes are re-created below, so their ids change; the `claim_key` of a node the
        # editor sent back by `id` (only ids of THIS tree, each used once) moves to its new row — a one-off
        # gift already taken stays taken after the admin edits the tree.
        old_keys = dict((await session.execute(
            text("SELECT id, claim_key FROM dialogue_nodes WHERE tree_id = :t"), {"t": tree_id},
        )).fetchall())
        # Delete existing nodes (cascade deletes options too)
        await session.execute(
            delete(DialogueNode).where(DialogueNode.tree_id == tree_id)
        )
        await session.flush()

        db_nodes = []
        for node_data in nodes_data:
            kept = old_keys.pop(node_data.get("id"), None) if node_data.get("id") is not None else None
            node = DialogueNode(
                tree_id=tree.id,
                npc_text=node_data["npc_text"],
                is_root=node_data.get("is_root", False),
                sort_order=node_data.get("sort_order", 0),
                action_type=node_data.get("action_type"),
                action_data=node_data.get("action_data"),
                claim_key=kept or new_claim_key(),
            )
            session.add(node)
            db_nodes.append(node)

        await session.flush()

        for i, node_data in enumerate(nodes_data):
            for opt_data in node_data.get("options", []):
                next_node_id = None
                next_node_index = opt_data.get("next_node_index")
                if next_node_index is not None and 0 <= next_node_index < len(db_nodes):
                    next_node_id = db_nodes[next_node_index].id

                option = DialogueOption(
                    node_id=db_nodes[i].id,
                    text=opt_data["text"],
                    next_node_id=next_node_id,
                    sort_order=opt_data.get("sort_order", 0),
                    condition=opt_data.get("condition"),
                    **_option_logic_fields(opt_data),
                )
                session.add(option)

    await session.commit()
    return await get_dialogue_tree(session, tree_id)


async def delete_dialogue_tree(session: AsyncSession, tree_id: int) -> bool:
    """Delete a dialogue tree by id. Returns True if deleted."""
    result = await session.execute(
        select(DialogueTree).where(DialogueTree.id == tree_id)
    )
    tree = result.scalars().first()
    if not tree:
        return False
    await session.delete(tree)
    await session.commit()
    return True


async def get_dialogue_quest_ids(session: AsyncSession, npc_id: int) -> List[int]:
    """Get all quest IDs referenced in dialogue nodes of active trees for an NPC."""
    result = await session.execute(
        select(DialogueTree)
        .options(selectinload(DialogueTree.nodes))
        .where(DialogueTree.npc_id == npc_id, DialogueTree.is_active == True)
    )
    trees = result.scalars().all()
    quest_ids = []
    for tree in trees:
        for node in tree.nodes:
            if node.action_type == 'give_quest' and node.action_data:
                qid = node.action_data.get('quest_id') if isinstance(node.action_data, dict) else None
                if qid:
                    quest_ids.append(int(qid))
    return quest_ids


async def get_active_dialogue_for_npc(session: AsyncSession, npc_id: int) -> Optional[dict]:
    """Get the active dialogue tree root node for a given NPC (player-facing)."""
    result = await session.execute(
        select(DialogueTree)
        .options(
            selectinload(DialogueTree.nodes).selectinload(DialogueNode.options)
        )
        .where(DialogueTree.npc_id == npc_id, DialogueTree.is_active == True)
        .order_by(DialogueTree.id)  # FEAT-234: deterministic (the oldest) even if legacy data has two active trees
        .limit(1)
    )
    tree = result.scalars().first()
    if not tree:
        return None

    # Find root node
    root = None
    for node in tree.nodes:
        if node.is_root:
            root = node
            break

    if not root:
        # Fallback: use the first node by sort_order
        sorted_nodes = sorted(tree.nodes, key=lambda n: n.sort_order)
        root = sorted_nodes[0] if sorted_nodes else None

    if not root:
        return None

    # FEAT-220: with the option logic — the route filters it per character (`filter_dialogue_options`)
    return _build_node_response(root, with_logic=True)


async def get_dialogue_node(
    session: AsyncSession, node_id: int, npc_id: Optional[int] = None,
) -> Optional[DialogueNode]:
    """Get a single dialogue node with its options.

    FEAT-218 R14: with `npc_id` the node must belong to an ACTIVE tree of that NPC (else None) — a player
    route never walks / triggers a node of another NPC or of a switched-off tree."""
    stmt = (
        select(DialogueNode)
        .options(selectinload(DialogueNode.options))
        .where(DialogueNode.id == node_id)
    )
    if npc_id is not None:
        stmt = stmt.join(DialogueTree, DialogueTree.id == DialogueNode.tree_id).where(
            DialogueTree.npc_id == npc_id, DialogueTree.is_active == True)  # noqa: E712
    result = await session.execute(stmt)
    return result.scalars().first()


def _build_node_response(node: DialogueNode, with_logic: bool = False) -> dict:
    """Build player-facing node response dict.

    FEAT-220: options with conditions / a branch effect are left out (the public, character-less view);
    `with_logic=True` keeps them with their logic under the private key `_logic` — `filter_dialogue_options`
    then decides per character and strips the key. Player routes always go through it."""
    sorted_options = sorted(node.options, key=lambda o: o.sort_order)
    options = []
    for opt in sorted_options:
        logic = option_logic(opt)
        if logic is not None and not with_logic:
            continue
        entry = {"id": opt.id, "text": opt.text, "next_node_id": opt.next_node_id}
        if with_logic:
            entry[OPTION_LOGIC_KEY] = logic
        options.append(entry)
    return {
        "id": node.id,
        "npc_text": node.npc_text,
        "action_type": node.action_type,
        "action_data": node.action_data,
        "options": options,
        "is_end": _is_end(options),
    }


def _is_end(options: List[dict]) -> bool:
    return len(options) == 0 or all(o["next_node_id"] is None for o in options)


# -------------------------------
#   DIALOGUE CONDITIONS / BRANCHES (FEAT-220 §3.3 / §3.4, player side)
# -------------------------------
OPTION_LOGIC_KEY = "_logic"
MSG_CHOOSE_NEED_CHARACTER = "Выберите персонажа"
MSG_OPTION_UNAVAILABLE = "Этот ответ сейчас недоступен"
MSG_OPTION_UNAVAILABLE_REASON = "Этот ответ сейчас недоступен — {reason}"
MSG_CHOICE_QUEST_NOT_TAKEN = "Задание не взято"
MSG_CHOICE_ALREADY_MADE = "Выбор уже сделан"
MSG_CHOICE_CHANGED = ("Этот вариант изменился или больше недоступен. Выберите решение заново — "
                      "текст поста сохранён")  # FEAT-257
MSG_QUEST_UPDATE_STAGE = "Задание «{title}»: новый этап — «{stage}»"
MSG_QUEST_UPDATE_FAILED = "Задание «{title}» провалено: {reason}"  # FEAT-221 §3.2.2
MSG_DIALOGUE_FAIL_DEFAULT = "Провалено в разговоре с «{npc}»"


def option_logic(opt) -> Optional[dict]:
    """{conditions: [..], effect: {..} | None, show_locked} of a dialogue option, None for a plain answer."""
    conditions = _parse_json(opt.conditions)
    effect = _parse_json(opt.quest_effect)
    conditions = [c for c in conditions if isinstance(c, dict)] if isinstance(conditions, list) else []
    # FEAT-220 `quest_set_stage` / FEAT-221 `quest_fail`
    if not (isinstance(effect, dict) and effect.get("type") in schemas.DIALOGUE_EFFECT_TYPES):
        effect = None
    if not conditions and effect is None:
        return None
    return {"conditions": conditions, "effect": effect, "show_locked": bool(opt.show_locked)}


def _condition_requirements(conditions: List[dict], npc_id: Optional[int]) -> List["quest_requirements.Requirement"]:
    """Stored condition records -> requirements (unknown kinds dropped); a reputation condition without its
    own region uses the region of the dialogue NPC."""
    requirements = []
    for raw in conditions:
        requirement = quest_requirements.requirement_from_dict(raw, quest_requirements.DIALOGUE_CONDITION_KINDS)
        if requirement is None:
            continue
        if requirement.kind == quest_requirements.REQ_REPUTATION_TIER and not requirement.params.get("region_id"):
            requirement = quest_requirements.Requirement(requirement.kind, {**requirement.params, "npc_id": npc_id})
        requirements.append(requirement)
    return requirements


def _is_fail_effect(effect: Optional[dict]) -> bool:
    return isinstance(effect, dict) and effect.get("type") == schemas.DIALOGUE_EFFECT_FAIL


def _effect_ids(effect: dict) -> Tuple[Optional[int], Optional[int], List[int]]:
    froms = [_int_or_none(s) for s in effect.get("from_stage_ids") or []]
    return _int_or_none(effect.get("quest_id")), _int_or_none(effect.get("to_stage_id")), [s for s in froms if s]


async def _effect_applicable(ctx: "quest_requirements.RequirementContext", effect: dict) -> bool:
    """§3.4 implicit conditions of a branch: the quest is active, its current stage is one of `from_stage_ids`
    (when given) and is not the target already, the target is still a stage of that quest. A made choice
    therefore disappears from the dialogue.

    FEAT-221 `quest_fail`: the quest is active (and not overdue) and — with `from_stage_ids` — on one of those
    stages; a failed quest is no longer active, so the answer disappears too."""
    quest_id, to_id, froms = _effect_ids(effect)
    if _is_fail_effect(effect):
        if quest_id is None:
            return False
        active = (await ctx.active_quests()).get(quest_id)
        return active is not None and (not froms or active[1] in froms)
    if quest_id is None or to_id is None:
        return False
    active = (await ctx.active_quests()).get(quest_id)
    if active is None or active[1] is None or active[1] == to_id:
        return False
    if froms and active[1] not in froms:
        return False
    stage = (await ctx.stages([to_id]))[to_id]
    return stage is not None and stage[0] == quest_id


async def effect_target_missing(ctx: "quest_requirements.RequirementContext", effect: dict) -> bool:
    """FEAT-257: a `quest_set_stage` whose target is no stage of that quest (deleted, or the quest has no stages any
    more) — the tree is out of date, the player has not chosen anything."""
    quest_id, to_id, _froms = _effect_ids(effect)
    if _is_fail_effect(effect):
        return False
    stage = (await ctx.stages([to_id]))[to_id] if to_id is not None else None
    return stage is None or stage[0] != quest_id


async def filter_dialogue_options(
    session: AsyncSession, node_data: dict, character_id: Optional[int], npc_id: Optional[int],
) -> dict:
    """FEAT-220 §3.3: per-character visibility of a node's options (in place; returns `node_data`).
    Plain answers: as before. Options with conditions / an effect: without a character -> omitted; conditions
    unmet -> omitted, or (`show_locked`) shown with `locked: true` and `locked_reason` «Нужно: …»; an effect that
    cannot apply -> omitted. `is_end` is recomputed over the visible options. One query per kind of read for
    the whole node.
    FEAT-257: an answer with an effect is a decision — `by_post` + its `option_key`, `next_node_id` hidden."""
    import quest_choices  # lazy: quest_choices imports this module
    options = node_data.get("options")
    if not options:
        return node_data
    logical = [o for o in options if o.get(OPTION_LOGIC_KEY)]
    ctx = None
    if logical and character_id is not None:
        ctx = quest_requirements.RequirementContext(session, int(character_id))
        all_requirements, stage_ids = [], []
        for o in logical:
            logic = o[OPTION_LOGIC_KEY]
            all_requirements += _condition_requirements(logic["conditions"], npc_id)
            if logic["effect"] is not None and _effect_ids(logic["effect"])[1] is not None:
                stage_ids.append(_effect_ids(logic["effect"])[1])
        await quest_requirements.prefetch(ctx, all_requirements)
        if stage_ids:
            await ctx.stages(stage_ids)
    visible = []
    for o in options:
        logic = o.pop(OPTION_LOGIC_KEY, None)
        entry = {**o, "locked": False, "locked_reason": None}
        if logic and logic["effect"] is not None:
            entry["by_post"] = True
            entry["option_key"] = quest_choices.option_key(logic["effect"], o["text"])
            entry["quest_id"] = _effect_ids(logic["effect"])[0]
        if not logic:
            visible.append(entry)
            continue
        if ctx is None:
            continue
        if logic["effect"] is not None and not await _effect_applicable(ctx, logic["effect"]):
            continue
        reason = None
        if logic["conditions"]:
            results = await quest_requirements.evaluate(
                ctx, _condition_requirements(logic["conditions"], npc_id), dialogue=True,
                source_hints=False)  # FEAT-245: an option shows only the «Нужно: …» string
            reason = quest_requirements.locked_reason(results)
        if reason is None:
            visible.append(entry)
        elif logic["show_locked"]:
            visible.append({**entry, "locked": True, "locked_reason": reason})
    node_data["options"] = visible
    node_data["is_end"] = _is_end(visible)
    for entry in visible:
        if entry.get("by_post"):
            entry["next_node_id"] = None  # FEAT-257: the answer node of a decision is never given to the client
            entry["quest_title"] = (await ctx.quest_infos([entry["quest_id"]]))[entry["quest_id"]][0] or ""
    return node_data


@dataclass
class EffectResult:
    """FEAT-257: what a branch effect did (nothing is committed yet)."""
    quest_id: int
    cq_id: int
    from_stage_id: Optional[int]
    to_stage_id: Optional[int] = None
    transitions: List[dict] = field(default_factory=list)
    failures: List[dict] = field(default_factory=list)


async def check_option_conditions(session: AsyncSession, character_id: int, npc_id: int, logic: dict,
                                  ctx: Optional["quest_requirements.RequirementContext"] = None) -> None:
    """The conditions of a dialogue answer, re-checked on the server: 403 «Этот ответ сейчас недоступен» (with
    «Нужно: …» only for `show_locked`). Read only."""
    if not logic.get("conditions"):
        return
    ctx = ctx or quest_requirements.RequirementContext(session, int(character_id), _utcnow())
    results = await quest_requirements.evaluate(
        ctx, _condition_requirements(logic["conditions"], npc_id), dialogue=True,
        source_hints=False)  # FEAT-245: a 403 carries only the «Нужно: …» string
    reason = quest_requirements.locked_reason(results)
    if reason is not None:
        raise HTTPException(status_code=403, detail=(
            MSG_OPTION_UNAVAILABLE_REASON.format(reason=reason) if logic.get("show_locked")
            else MSG_OPTION_UNAVAILABLE))


async def apply_option_effect(
    session: AsyncSession, character_id: int, npc_id: int, option_text: str, effect: dict,
    ctx: Optional["quest_requirements.RequirementContext"] = None,
) -> EffectResult:
    """FEAT-257: the branch effect of a dialogue answer, inside the caller's transaction — never commits, never
    rolls back. The caller has checked the conditions, and rolls everything back on an exception.

    `quest_set_stage`: claim `current -> to` for the character's row and the rest of its party run (ascending ids),
    then `advance_stages`. `quest_fail`: the fail claim of the same rows. Every «nothing happened» outcome is a 409:
    the quest is not active, the stage is not among `from_stage_ids`, already on the target, any claim lost."""
    ctx = ctx or quest_requirements.RequirementContext(session, int(character_id), _utcnow())
    quest_id, to_id, froms = _effect_ids(effect)
    active = (await ctx.active_quests()).get(quest_id) if quest_id is not None else None
    if active is None:
        raise HTTPException(status_code=409, detail=MSG_CHOICE_QUEST_NOT_TAKEN)
    cq_id, current = active
    if froms and current not in froms:
        raise HTTPException(status_code=409, detail=MSG_CHOICE_ALREADY_MADE)
    result = EffectResult(quest_id=quest_id, cq_id=cq_id, from_stage_id=current)
    if _is_fail_effect(effect):
        fail_text = (effect.get("fail_text") or "").strip()
        if not fail_text:
            npc_name = (await session.execute(
                text("SELECT name FROM characters WHERE id = :id"), {"id": int(npc_id)})).scalar()
            fail_text = MSG_DIALOGUE_FAIL_DEFAULT.format(npc=npc_name or DIALOGUE_NPC_FALLBACK_NAME)
        ids = sorted({int(cq_id), *await quest_party.run_rows(session, cq_id)})
        result.failures = await quest_failure.fail_rows(
            session, ids, quest_failure.REASON_DIALOGUE, fail_text, now=_utcnow())
        if {f["character_quest_id"] for f in result.failures} != set(ids):
            raise HTTPException(status_code=409, detail=MSG_CHOICE_QUEST_NOT_TAKEN)
        return result
    if current is None or current == to_id:
        raise HTTPException(status_code=409, detail=MSG_CHOICE_ALREADY_MADE)
    graph = await quest_stages.stage_graph(session, quest_id)
    target = graph.by_id.get(to_id) if graph is not None and to_id is not None else None
    if target is None:
        raise HTTPException(status_code=409, detail=MSG_CHOICE_CHANGED)
    # FEAT-221 decision 19: a party row moves the whole run (ascending ids — of two concurrent choices the first
    # claim wins everything, the other gets 409)
    moved = await quest_party.stage_mirror_rows(session, cq_id, current)
    for row_id, _row_char in moved:
        if not await quest_stages.enter_stage(session, row_id, current, to_id, quest_stages.VIA_DIALOGUE,
                                              choice_text=option_text, npc_id=npc_id, stage_title=target.title):
            raise HTTPException(status_code=409, detail=MSG_CHOICE_ALREADY_MADE)
    result.to_stage_id = to_id
    result.transitions = [quest_stages.stage_transition(row_char, row_id, quest_id, target, quest_stages.VIA_DIALOGUE)
                          for row_id, row_char in moved]
    result.transitions += await quest_stages.advance_stages(session, [r[0] for r in moved], {int(quest_id): graph})
    return result


async def option_effect_notice(session: AsyncSession, character_id: int, result: EffectResult) -> dict:
    """The `QuestUpdateNotice` of an applied effect (after the commit; read only)."""
    title = (await session.execute(
        text("SELECT title FROM quests WHERE id = :q"), {"q": result.quest_id})).scalar() or ""
    notice = {"quest_id": result.quest_id, "quest_title": title, "stage_id": None, "stage_title": "", "ready": False}
    if result.failures:
        own = next(f for f in result.failures if f["character_quest_id"] == int(result.cq_id))
        return {**notice, "failed": True, "message": MSG_QUEST_UPDATE_FAILED.format(
            title=title, reason=quest_failure.reason_text(own["fail_text"]))}
    last = [t for t in result.transitions if int(t["character_quest_id"]) == int(result.cq_id)][-1]
    state = await check_quest_completable(session, int(character_id), result.quest_id)
    return {**notice, "stage_id": last["stage_id"], "stage_title": last["stage_title"],
            "ready": bool(state and state.get("all_completed")),
            "message": MSG_QUEST_UPDATE_STAGE.format(title=title, stage=last["stage_title"])}


def new_claim_key() -> str:
    """FEAT-218: stable identity of a dialogue node (survives tree re-saves)."""
    return str(uuid.uuid4())


def _node_422(index: int, message: str) -> HTTPException:
    """A 422 shaped like Pydantic's, so the dialogue editor can say which node is wrong."""
    return HTTPException(status_code=422, detail=[{
        "loc": ["body", "nodes", index, "action_data"], "msg": message, "type": "value_error",
    }])


async def validate_dialogue_action_targets(session: AsyncSession, npc_id: int, nodes: List[dict]) -> None:
    """FEAT-218 R14: the targets of every node action exist (shape is checked by the schema). 422."""
    for idx, node in enumerate(nodes or []):
        action, data = node.get("action_type"), node.get("action_data") or {}
        if action == "give_quest":
            if not await _row_exists(session, "SELECT id FROM quests WHERE id = :id AND npc_id = :npc",
                                     {"id": data["quest_id"], "npc": npc_id}):
                raise _node_422(idx, "Квест не найден у этого НПС")
        elif action == "teleport":
            if not await _row_exists(session, "SELECT id FROM Locations WHERE id = :id", {"id": data["location_id"]}):
                raise _node_422(idx, "Локация не найдена")
        elif action == "start_battle":
            if not await _row_exists(session, "SELECT id FROM mob_templates WHERE id = :id",
                                     {"id": data["mob_template_id"]}):
                raise _node_422(idx, "Шаблон моба не найден")
        elif action == "train_skill":
            if not await _row_exists(session, "SELECT id FROM skills WHERE id = :id", {"id": data["skill_id"]}):
                raise _node_422(idx, "Навык не найден")
        elif action == "give_item":
            if not await _row_exists(session, "SELECT id FROM items WHERE id = :id", {"id": data["item_id"]}):
                raise _node_422(idx, "Предмет не найден")
        for opt_idx, opt in enumerate(node.get("options") or []):
            await _validate_option_logic(session, idx, opt_idx, opt)


def _option_422(node_idx: int, opt_idx: int, tail: list, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=[{
        "loc": ["body", "nodes", node_idx, "options", opt_idx] + tail, "msg": message, "type": "value_error",
    }])


async def _stage_row(session: AsyncSession, stage_id) -> Optional[tuple]:
    """(quest_id, is_ending, title) of a stage or None."""
    row = (await session.execute(
        text("SELECT quest_id, is_ending, title FROM quest_stages WHERE id = :id"), {"id": stage_id})).first()
    return (int(row[0]), bool(row[1]), row[2]) if row is not None else None


MSG_COND_QUEST_NOT_FOUND = "Задание не найдено"
MSG_COND_STAGE_NOT_OF_QUEST = "Этап не относится к этому заданию"
MSG_COND_STAGE_NOT_ENDING = "Этап «{stage}» — не концовка"
MSG_COND_ITEM_NOT_FOUND = "Предмет не найден"
MSG_COND_REGION_NOT_FOUND = "Регион не найден"
MSG_COND_MOB_NOT_FOUND = "Моб не найден"  # FEAT-227
# FEAT-251: character identity / title conditions
MSG_COND_CLASS_NOT_FOUND = "Класс не найден"
MSG_COND_RACE_NOT_FOUND = "Раса не найдена"
MSG_COND_SUBRACE_NOT_FOUND = "Подраса не найдена"
MSG_COND_TITLE_NOT_FOUND = "Титул не найден"
# (record key, existence query, message) — the ids are bound parameters, the SQL is constant
_CHARACTER_COND_REFS = (
    ("class_ids", "SELECT id_class FROM classes WHERE id_class = :id", MSG_COND_CLASS_NOT_FOUND),
    ("race_ids", "SELECT id_race FROM races WHERE id_race = :id", MSG_COND_RACE_NOT_FOUND),
    ("subrace_ids", "SELECT id_subrace FROM subraces WHERE id_subrace = :id", MSG_COND_SUBRACE_NOT_FOUND),
    ("title_id", "SELECT id_title FROM titles WHERE id_title = :id", MSG_COND_TITLE_NOT_FOUND),
)


async def _character_condition_ref_error(session: AsyncSession, cond: dict) -> Optional[str]:
    """FEAT-251: the message for the first class / race / subrace / title id of a condition that does not exist
    (None when all exist). Shape is checked by the schema."""
    for key, sql, message in _CHARACTER_COND_REFS:
        value = cond.get(key)
        ids = value if isinstance(value, list) else ([] if value is None else [value])
        for ref_id in ids:
            if not await _row_exists(session, sql, {"id": ref_id}):
                return message
    return None
MSG_QUEST_IN_TAKE_CONDITIONS = "Квест используется в условиях взятия задания «{quest}»"  # FEAT-227
MSG_STAGE_IN_TAKE_CONDITIONS = "Этап «{stage}» используется в условиях взятия задания «{quest}»"
MSG_EFFECT_TO_NOT_OF_QUEST = "Этап, на который переводит ответ, не относится к этому заданию"
MSG_EFFECT_FROM_NOT_OF_QUEST = "Этап «с» не относится к этому заданию"


async def _validate_option_logic(session: AsyncSession, node_idx: int, opt_idx: int, opt: dict) -> None:
    """FEAT-220 §3.3: the quests / stages / items / regions an option's conditions and branch effect name
    exist (shape is checked by the schema). 422 with `loc` down to the condition."""
    for k, cond in enumerate(opt.get("conditions") or []):
        tail = ["conditions", k]
        if cond.get("quest_id") is not None and not await _row_exists(
                session, "SELECT id FROM quests WHERE id = :id", {"id": cond["quest_id"]}):
            raise _option_422(node_idx, opt_idx, tail, MSG_COND_QUEST_NOT_FOUND)
        if cond.get("stage_id") is not None:
            stage = await _stage_row(session, cond["stage_id"])
            if stage is None or stage[0] != int(cond["quest_id"]):
                raise _option_422(node_idx, opt_idx, tail, MSG_COND_STAGE_NOT_OF_QUEST)
            if cond["kind"] in ("quest_ending", "world_quest_ending") and not stage[1]:
                raise _option_422(node_idx, opt_idx, tail, MSG_COND_STAGE_NOT_ENDING.format(stage=stage[2]))
        if cond.get("item_id") is not None and not await _row_exists(
                session, "SELECT id FROM items WHERE id = :id", {"id": cond["item_id"]}):
            raise _option_422(node_idx, opt_idx, tail, MSG_COND_ITEM_NOT_FOUND)
        if cond.get("region_id") is not None and not await _row_exists(
                session, "SELECT id FROM Regions WHERE id = :id", {"id": cond["region_id"]}):
            raise _option_422(node_idx, opt_idx, tail, MSG_COND_REGION_NOT_FOUND)
        if cond.get("mob_template_id") is not None and not await _row_exists(  # FEAT-227
                session, "SELECT id FROM mob_templates WHERE id = :id", {"id": cond["mob_template_id"]}):
            raise _option_422(node_idx, opt_idx, tail, MSG_COND_MOB_NOT_FOUND)
        character_error = await _character_condition_ref_error(session, cond)  # FEAT-251
        if character_error:
            raise _option_422(node_idx, opt_idx, tail, character_error)
    effect = opt.get("quest_effect")
    if effect:
        tail = ["quest_effect"]
        if not await _row_exists(session, "SELECT id FROM quests WHERE id = :id", {"id": effect["quest_id"]}):
            raise _option_422(node_idx, opt_idx, tail, MSG_COND_QUEST_NOT_FOUND)
        if effect.get("to_stage_id") is not None:  # FEAT-221: `quest_fail` has no target stage
            stage = await _stage_row(session, effect["to_stage_id"])
            if stage is None or stage[0] != int(effect["quest_id"]):
                raise _option_422(node_idx, opt_idx, tail, MSG_EFFECT_TO_NOT_OF_QUEST)
        for sid in effect.get("from_stage_ids") or []:
            stage = await _stage_row(session, sid)
            if stage is None or stage[0] != int(effect["quest_id"]):
                raise _option_422(node_idx, opt_idx, tail, MSG_EFFECT_FROM_NOT_OF_QUEST)


WARN_OPTION_QUEST_GONE = "Ответ «{option}»: задание удалено"
WARN_OPTION_STAGE_GONE = "Ответ «{option}»: этап удалён или относится к другому заданию"
WARN_OPTION_NOT_ENDING = "Ответ «{option}»: этап «{stage}» больше не концовка"
WARN_OPTION_ITEM_GONE = "Ответ «{option}»: предмет удалён"


async def dialogue_option_warnings(session: AsyncSession, nodes) -> List[str]:
    """FEAT-220: hints for the dialogue editor — option conditions / effects that point at a deleted quest,
    stage or item, or at an ending that is no longer one (such conditions count as unmet in the game).
    Nothing is queried for a tree without conditions / effects."""
    options = [o for n in nodes or [] for o in n.options or []]
    entries = []
    for o in options:
        conditions = _parse_json(o.conditions)
        effect = _parse_json(o.quest_effect)
        conditions = [c for c in conditions if isinstance(c, dict)] if isinstance(conditions, list) else []
        effect = effect if isinstance(effect, dict) and effect.get("quest_id") is not None else None
        if conditions or effect:
            entries.append((o.text, conditions, effect))
    if not entries:
        return []
    quest_ids, stage_ids, item_ids = set(), set(), set()
    for _text, conditions, effect in entries:
        for c in conditions:
            quest_ids.add(_int_or_none(c.get("quest_id")))
            stage_ids.add(_int_or_none(c.get("stage_id")))
            item_ids.add(_int_or_none(c.get("item_id")))
        if effect:
            quest_ids.add(_int_or_none(effect.get("quest_id")))
            stage_ids.add(_int_or_none(effect.get("to_stage_id")))
            stage_ids.update(_int_or_none(s) for s in effect.get("from_stage_ids") or [])
    for ids in (quest_ids, stage_ids, item_ids):
        ids.discard(None)

    async def _found(sql: str, ids: set, prefix: str) -> dict:
        if not ids:
            return {}
        placeholders, params = _in_params(prefix, sorted(ids))
        return {int(r[0]): r for r in (await session.execute(text(sql.format(ph=placeholders)), params)).fetchall()}

    quests_found = await _found("SELECT id FROM quests WHERE id IN ({ph})", quest_ids, "wq")
    stages_found = await _found("SELECT id, quest_id, is_ending, title FROM quest_stages WHERE id IN ({ph})",
                                stage_ids, "ws")
    items_found = await _found("SELECT id FROM items WHERE id IN ({ph})", item_ids, "wi")
    warnings: List[str] = []
    for option_text, conditions, effect in entries:
        refs = [(c.get("kind"), c.get("quest_id"), c.get("stage_id"), c.get("item_id")) for c in conditions]
        if effect:
            refs.append(("effect", effect.get("quest_id"), effect.get("to_stage_id"), None))
            refs += [("effect", effect.get("quest_id"), s, None) for s in effect.get("from_stage_ids") or []]
        for kind, qid, sid, iid in refs:
            qid, sid, iid = _int_or_none(qid), _int_or_none(sid), _int_or_none(iid)
            if qid is not None and qid not in quests_found:
                warnings.append(WARN_OPTION_QUEST_GONE.format(option=option_text))
            elif sid is not None:
                stage = stages_found.get(sid)
                if stage is None or int(stage[1]) != qid:
                    warnings.append(WARN_OPTION_STAGE_GONE.format(option=option_text))
                elif kind == "quest_ending" and not stage[2]:
                    warnings.append(WARN_OPTION_NOT_ENDING.format(option=option_text, stage=stage[3]))
            if iid is not None and iid not in items_found:
                warnings.append(WARN_OPTION_ITEM_GONE.format(option=option_text))
    return list(dict.fromkeys(warnings))


# -------------------------------
#   DIALOGUE ACTIONS / DELIVERIES (FEAT-218 R7 / R14)
# -------------------------------
CLAIM_PENDING = "pending"
CLAIM_DONE = "done"
CLAIM_ACTIVE = "active"            # start_battle: `ref_id` = the summoned mob's character id
CLAIM_SPAWNING_REF = 0             # start_battle: a spawn is in flight (compare-and-swap marker)
CLAIM_SPAWN_STALE_SECONDS = 60     # a marker older than this (crashed request) may be taken over
MSG_GIFT_ALREADY_TAKEN = "Вы уже получили это"


async def get_dialogue_claim(session: AsyncSession, character_id: int, claim_key: str, lock: bool = False):
    stmt = select(models.DialogueNodeClaim).where(
        models.DialogueNodeClaim.character_id == character_id,
        models.DialogueNodeClaim.claim_key == claim_key,
    )
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalars().first()


async def take_gift_claim(session: AsyncSession, character_id: int, claim_key: str, node_id: int,
                          action_type: str) -> Tuple[int, str]:
    """A one-off gift claim of (character, node). Returns (claim_id, status) — status `pending` only for a
    `give_item` claim whose grant did not finish (the caller retries it with the same operation key).
    New claims: `pending` for give_item, `done` for gold / xp (posted in the same commit by the caller).
    Already taken -> 409 «Вы уже получили это». No commit (flushes)."""
    status = CLAIM_PENDING if action_type == "give_item" else CLAIM_DONE
    claim = await get_dialogue_claim(session, character_id, claim_key, lock=True)
    if claim is None:
        claim = models.DialogueNodeClaim(character_id=character_id, claim_key=claim_key, node_id=node_id,
                                         action_type=action_type, status=status, updated_at=_utcnow())
        session.add(claim)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()   # a concurrent click took it first
            raise HTTPException(status_code=409, detail=MSG_GIFT_ALREADY_TAKEN)
        return int(claim.id), status
    if claim.action_type == "start_battle":
        # the admin turned a fight node into a gift: the row was only a mob reference, the gift is new
        claim.action_type, claim.status, claim.node_id, claim.updated_at = action_type, status, node_id, _utcnow()
        await session.flush()
        return int(claim.id), status
    if claim.status == CLAIM_PENDING and claim.action_type == "give_item" and action_type == "give_item":
        return int(claim.id), CLAIM_PENDING
    raise HTTPException(status_code=409, detail=MSG_GIFT_ALREADY_TAKEN)


async def finish_gift_claim(session: AsyncSession, claim_id: int) -> None:
    """give_item delivered: pending -> done. No commit."""
    await session.execute(
        text("UPDATE dialogue_node_claims SET status = :done, updated_at = :now WHERE id = :id"),
        {"done": CLAIM_DONE, "now": _utcnow(), "id": claim_id},
    )


async def battle_claim(session: AsyncSession, character_id: int, claim_key: str, node_id: int):
    """The claim row of a start_battle node (created on first use, status `active`). Commits a new row.
    Returns (claim_id, ref_id, updated_at)."""
    claim = await get_dialogue_claim(session, character_id, claim_key)
    if claim is None:
        session.add(models.DialogueNodeClaim(character_id=character_id, claim_key=claim_key, node_id=node_id,
                                             action_type="start_battle", status=CLAIM_ACTIVE))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
        claim = await get_dialogue_claim(session, character_id, claim_key)
    return int(claim.id), (None if claim.ref_id is None else int(claim.ref_id)), claim.updated_at


async def summoned_mob_state(session: AsyncSession, mob_character_id: Optional[int]) -> Optional[Tuple[str, int]]:
    """(status, location_id) of the newest `active_mobs` row of a summoned mob, None when gone."""
    if not mob_character_id:
        return None
    row = (await session.execute(
        text("SELECT status, location_id FROM active_mobs WHERE character_id = :c ORDER BY id DESC LIMIT 1"),
        {"c": mob_character_id},
    )).first()
    return None if row is None else (str(row[0]), int(row[1]) if row[1] is not None else None)


async def lock_battle_spawn(session: AsyncSession, claim_id: int, seen_ref: Optional[int]) -> bool:
    """Compare-and-swap the claim's `ref_id` from what we saw (NULL / a dead mob / a stale marker) to the
    «spawning» marker. True = this request spawns; False = another one is spawning right now. Commits."""
    now = _utcnow()
    result = await session.execute(
        text("UPDATE dialogue_node_claims SET ref_id = :marker, updated_at = :now "
             "WHERE id = :id AND (ref_id IS NULL OR ref_id = :seen "
             "OR (ref_id = :marker AND (updated_at IS NULL OR updated_at < :stale)))"),
        {"marker": CLAIM_SPAWNING_REF, "now": now, "id": claim_id,
         "seen": -1 if seen_ref is None else seen_ref,
         "stale": now - timedelta(seconds=CLAIM_SPAWN_STALE_SECONDS)},
    )
    await session.commit()
    return result.rowcount == 1


async def set_battle_claim_ref(session: AsyncSession, claim_id: int, mob_character_id: Optional[int]) -> None:
    """Store the summoned mob (or clear the marker after a failed spawn). Commits."""
    await session.execute(
        text("UPDATE dialogue_node_claims SET ref_id = :ref, updated_at = :now WHERE id = :id"),
        {"ref": mob_character_id, "now": _utcnow(), "id": claim_id},
    )
    await session.commit()


async def character_health(session: AsyncSession, character_id: int) -> Optional[Tuple[int, int]]:
    row = (await session.execute(
        text("SELECT current_health, max_health FROM character_attributes WHERE character_id = :c"),
        {"c": character_id},
    )).first()
    return None if row is None else (int(row[0] or 0), int(row[1] or 0))


async def character_balance(session: AsyncSession, character_id: int) -> Optional[int]:
    return await _character_balance(session, character_id)


MSG_DELIVERY_DONE = "Предмет уже передан"

# every `deliver` objective of the character's current stages; the recipient = `target_npc_id`, NULL = the quest giver
_DELIVERY_RECIPIENT_SQL = "COALESCE(qo.target_npc_id, q.npc_id)"
_DELIVERY_COMMON_SQL = """
    SELECT cqp.id, qo.id, q.id, q.title, qo.description, qo.target_id, qo.target_count, cqp.is_completed,
           cq.accepted_at, cq.id, cq.party_run_id, """ + _DELIVERY_RECIPIENT_SQL + """, qo.stage_id
    FROM character_quests cq
    JOIN quests q ON q.id = cq.quest_id
    JOIN quest_objectives qo ON qo.quest_id = cq.quest_id
    JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id AND cqp.objective_id = qo.id
    WHERE cq.character_id = :cid AND cq.status = 'active' AND qo.objective_type = 'deliver'
      AND """ + quest_stages.STAGE_SCOPE_SQL + """
      AND """ + quest_stages.NOT_OVERDUE_SQL + """
"""
_DELIVERY_SQL = _DELIVERY_COMMON_SQL + f" AND {_DELIVERY_RECIPIENT_SQL} = :npc"
_DELIVERY_OPEN_SQL = " AND cqp.is_completed = 0 ORDER BY q.id, qo.sort_order, qo.id"
_DELIVERY_HERE_SQL = (_DELIVERY_COMMON_SQL + f" AND {_DELIVERY_RECIPIENT_SQL} IN (SELECT n.id FROM characters n "
                      "WHERE n.is_npc = 1 AND n.current_location_id = :loc AND COALESCE(n.npc_status, 'alive') = 'alive' "
                      "AND (n.unconscious_until IS NULL OR n.unconscious_until <= :now_npc))" + _DELIVERY_OPEN_SQL)


async def get_npc_deliveries(session: AsyncSession, character_id: int, npc_id: int) -> List[dict]:
    """FEAT-218 R7: the character's open `deliver` objectives this NPC takes (the recipient is
    `target_npc_id`, NULL = the quest giver), with the item name / image and how many are in the bag."""
    rows = (await session.execute(
        text(_DELIVERY_SQL + _DELIVERY_OPEN_SQL),
        {"cid": character_id, "npc": npc_id, quest_stages.DEADLINE_NOW_PARAM: _utcnow()},
    )).fetchall()
    return await _delivery_offers(session, character_id, rows)


async def get_deliveries_at(session: AsyncSession, character_id: int, location_id: int) -> List[dict]:
    """FEAT-259: `get_npc_deliveries` of every NPC standing at this location, alive and conscious (+ `npc_name`)."""
    now = _utcnow()
    rows = (await session.execute(text(_DELIVERY_HERE_SQL), {
        "cid": character_id, "loc": location_id, "now_npc": now, quest_stages.DEADLINE_NOW_PARAM: now})).fetchall()
    offers = await _delivery_offers(session, character_id, rows)
    if offers:
        placeholders, params = _in_params("dn", sorted({o["npc_id"] for o in offers}))
        names = {int(r[0]): r[1] for r in (await session.execute(
            text(f"SELECT id, name FROM characters WHERE id IN ({placeholders})"), params)).fetchall()}
        for o in offers:
            o["npc_name"] = names.get(o["npc_id"]) or DIALOGUE_NPC_FALLBACK_NAME
    return offers


async def _delivery_offers(session: AsyncSession, character_id: int, rows) -> List[dict]:
    """`DeliveryOffer` dicts (+ `npc_id`). FEAT-259 `resume`: the take of this row was sent, but the objective stayed
    open (a crash, a lost answer) — the items may be gone from the bag already, so the row is offered as ready and the
    next attempt replays the take with the same key."""
    rows = [r for r in rows if r[5] is not None]
    if not rows:
        return []
    keys = {int(r[0]): deliver_take_key(character_id, int(r[0]), r[8]) for r in rows}
    placeholders, params = _in_params("tk", sorted(keys.values()))
    started = {r[0] for r in (await session.execute(
        text(f"SELECT source_key FROM quest_event_receipts WHERE source_key IN ({placeholders})"), params)).fetchall()}
    item_ids = [int(r[5]) for r in rows]
    held = await held_item_counts(session, character_id, item_ids)
    infos = await get_item_infos(session, item_ids)
    resumed = {pid for pid, key in keys.items() if key in started}
    return [{
        "progress_id": int(r[0]), "objective_id": int(r[1]), "quest_id": int(r[2]), "quest_title": r[3],
        "description": r[4], "item_id": int(r[5]),
        "item_name": infos.get(int(r[5]), (None, None))[0], "item_image": infos.get(int(r[5]), (None, None))[1],
        "held": max(held.get(int(r[5]), 0), int(r[6]) if int(r[0]) in resumed else 0), "required": int(r[6]),
        "resume": int(r[0]) in resumed, "npc_id": int(r[11]),
        "stage_id": int(r[12]) if r[12] is not None else None,
    } for r in rows]


async def get_delivery(session: AsyncSession, character_id: int, npc_id: int, progress_id: int) -> Optional[dict]:
    """One `deliver` objective of the character's ACTIVE quest that this NPC takes (done or not)."""
    row = (await session.execute(
        text(_DELIVERY_SQL + " AND cqp.id = :pid"),
        {"cid": character_id, "npc": npc_id, "pid": progress_id, quest_stages.DEADLINE_NOW_PARAM: _utcnow()},
    )).first()
    if row is None or row[5] is None:
        return None
    return {"progress_id": int(row[0]), "objective_id": int(row[1]), "quest_id": int(row[2]),
            "item_id": int(row[5]), "target_count": int(row[6]), "is_completed": bool(row[7]),
            "accepted_at": row[8], "character_quest_id": int(row[9]),
            "party_run_id": int(row[10]) if row[10] is not None else None}


async def complete_delivery(session: AsyncSession, progress_id: int, target_count: int,
                            transitions_out: Optional[list] = None) -> bool:
    """Conditional `deliver` completion (a concurrent second one finds it done). Commits.

    FEAT-220: the stage advance (§3.2.1) runs in the same transaction; its stage transitions are appended
    to `transitions_out` (for `quest_notify` after the commit)."""
    # FEAT-221 §3.4.3: the run's other rows are read BEFORE the write (their progress row of the same objective)
    mirrors = [t for t in await quest_party.progress_mirror_rows(session, progress_id) if t[2] != int(progress_id)]
    result = await session.execute(
        text("UPDATE character_quest_progress SET is_completed = 1, current_count = :target "
             "WHERE id = :pid AND is_completed = 0"),
        {"pid": progress_id, "target": target_count},
    )
    done = result.rowcount == 1
    if done:
        cq_id = (await session.execute(
            text("SELECT character_quest_id FROM character_quest_progress WHERE id = :pid"),
            {"pid": progress_id})).scalar()
        cq_ids = [cq_id] if cq_id is not None else []
        # FEAT-221: a delivery by any participant counts for the whole run (decision 15)
        for t_cq, t_char, t_pid, _t_count, t_done in mirrors:
            if t_done:
                continue
            mirrored = await session.execute(
                text("UPDATE character_quest_progress SET is_completed = 1, current_count = :target "
                     "WHERE id = :pid AND is_completed = 0"),
                {"pid": t_pid, "target": target_count})
            if mirrored.rowcount == 1:
                cq_ids.append(t_cq)
                if transitions_out is not None:
                    transitions_out.append(await _progress_transition(session, t_pid, t_cq, t_char))
        if cq_ids:
            stage_transitions = await quest_stages.advance_stages(session, cq_ids)
            if transitions_out is not None:
                transitions_out.extend(stage_transitions)
    await session.commit()
    return done


async def _progress_transition(session: AsyncSession, progress_id: int, cq_id: int, character_id: int) -> dict:
    """FEAT-221: a notification row (objective done) for a mirrored progress write of another participant."""
    row = (await session.execute(
        text("SELECT qo.id, qo.description, cq.quest_id FROM character_quest_progress cqp "
             "JOIN quest_objectives qo ON qo.id = cqp.objective_id "
             "JOIN character_quests cq ON cq.id = cqp.character_quest_id WHERE cqp.id = :pid"),
        {"pid": int(progress_id)})).first()
    return {"character_id": int(character_id), "character_quest_id": int(cq_id),
            "quest_id": int(row[2]) if row else None, "objective_id": int(row[0]) if row else None,
            "description": row[1] if row else None, "just_completed": True}


# -------------------------------
#   NPC SHOP
# -------------------------------
class MerchantMarket(NamedTuple):
    """How a merchant trades right now (FEAT-183 3.6), computed on every request.

    living: trades in the regional economy (own cash, region prices, finite stock); else `reason`
    (econ_core.MERCHANT_REASON_*) and the shop works the legacy way (fixed prices, treasury pays).
    region_id / tax_rate are filled whenever the NPC's place resolves to a region (also for legacy
    merchants, e.g. not_simulated); mults / group_base / bid_share are loaded for living merchants only.
    """
    npc_id: int
    living: bool
    reason: Optional[str]
    location_id: Optional[int]
    region_id: Optional[int]
    tax_rate: Optional[Decimal]       # econ_regions.tax_rate of the region; None without an econ row
    mults: Dict[str, Decimal]         # {group: price_mult} of the region (living only)
    group_base: Dict[str, int]        # {group: base_price} (living only)
    bid_share: Decimal                # econ_sim_settings.params.merchant_bid_share (living only)


async def merchant_market(session: AsyncSession, npc_id: int) -> MerchantMarket:
    """Living / legacy status of the merchant + the region's market (econ_core SQL + merchant_status).

    Plain reads, no locks (player flows price from the last tick's snapshot, lock order 3.5).
    """
    npc_row = (await session.execute(text(econ_core.SQL_NPC_PLACE), {"id": npc_id})).first()
    location_id = int(npc_row[3]) if npc_row is not None and npc_row[3] else None
    region_id = None
    region_row = None
    if npc_row is not None and npc_row[1] and location_id:
        region_id, _country_id = await econ_ledger.resolve_location(session, location_id)
        if region_id:
            region_row = (await session.execute(
                text(econ_core.SQL_REGION_ECON), {"region_id": region_id})).first()
    living, reason = econ_core.merchant_status(npc_row, region_row)
    tax_rate = None
    if region_row is not None and region_row[3] is not None:
        tax_rate = Decimal(str(region_row[3]))
    mults: Dict[str, Decimal] = {}
    group_base: Dict[str, int] = {}
    bid_share = econ_core.DEFAULT_MERCHANT_BID_SHARE
    if living:
        rows = (await session.execute(text(econ_core.SQL_REGION_MARKET), {"region_id": region_id})).fetchall()
        mults, group_base = econ_core.region_goods_from_rows(rows)
        params_row = (await session.execute(text(econ_core.SQL_SIM_PARAMS))).first()
        bid_share = econ_core.merchant_bid_share(params_row[0] if params_row is not None else None)
    return MerchantMarket(
        npc_id=npc_id, living=living, reason=reason, location_id=location_id, region_id=region_id,
        tax_rate=tax_rate, mults=mults, group_base=group_base, bid_share=bid_share,
    )


async def get_item_markets(session: AsyncSession, item_ids) -> Dict[int, econ_core.ItemMarket]:
    """{item_id: ItemMarket} (effective goods group, items.price, name, image); unknown ids are absent."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    placeholders, params = econ_core.in_params("i", ids)
    rows = (await session.execute(text(econ_core.sql_item_market(placeholders)), params)).fetchall()
    return {m.item_id: m for m in (econ_core.item_market_from_row(r) for r in rows)}


def price_shop_row(market: MerchantMarket, item: Optional[econ_core.ItemMarket],
                   buy_price: int, sell_price: int) -> dict:
    """Current prices of one shop row (3.1 #4): region mult for a living merchant and an on-market item,
    1 otherwise; the bid is capped by the cheapest possible ask (applies to legacy merchants too).

    -> {group, off_market, market, mult, ask, bid, price_level}; bid 0 = «does not buy».
    FEAT-193: the maths lives in econ_core.shop_row_prices (shared with the guild price cap).
    """
    return econ_core.shop_row_prices(market.living, item, buy_price, sell_price, market.mults)


async def merchant_buy_groups(session: AsyncSession, market: MerchantMarket) -> List[str]:
    """Goods groups a LIVING merchant buys from players outside his assortment (3.1 #7): effective
    groups of his active, on-market, admin-origin rows. [] for a legacy merchant (he buys only the
    rows of his list with sell_price > 0)."""
    if not market.living:
        return []
    placeholders, params = econ_core.in_params("n", [market.npc_id])
    rows = (await session.execute(
        text(econ_core.sql_lock_shop_rows(placeholders, for_update=False)), params)).fetchall()
    # SHOP_ROW_COLUMNS: id, npc_id, item_id, buy_price, sell_price, stock, restock_target, origin, is_active
    item_ids = [r[2] for r in rows if r[8] and r[7] == econ_core.SHOP_ORIGIN_ADMIN]
    items = await get_item_markets(session, item_ids)
    return _buys_groups(rows, items)


async def npc_exists(session: AsyncSession, npc_id: int) -> bool:
    row = (await session.execute(
        text("SELECT 1 FROM characters WHERE id = :id AND is_npc = 1"), {"id": npc_id})).first()
    return row is not None


async def item_exists(session: AsyncSession, item_id: int) -> bool:
    row = (await session.execute(text("SELECT 1 FROM items WHERE id = :id"), {"id": item_id})).first()
    return row is not None


async def stolen_item_ids(session: AsyncSession, item_ids) -> set:
    """FEAT-211: which of these items are stolen goods (``items.is_stolen = 1``, inventory-service
    migration 037). Only a fence buys them; ordinary merchants never trade them."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return set()
    placeholders, params = econ_core.in_params("st", ids)
    rows = (await session.execute(
        text(f"SELECT id FROM items WHERE is_stolen = 1 AND id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]) for r in rows}


async def get_shop_row_by_item(session: AsyncSession, npc_id: int, item_id: int) -> Optional[NpcShopItem]:
    result = await session.execute(
        select(NpcShopItem).where(NpcShopItem.npc_id == npc_id, NpcShopItem.item_id == item_id)
    )
    return result.scalars().first()


class ShopItemDuplicate(Exception):
    """The NPC already has a row for this item (UNIQUE npc_id, item_id)."""


async def create_npc_shop_item(session: AsyncSession, npc_id: int, data: dict) -> NpcShopItem:
    """Add an item to NPC's shop (origin='admin'). Raises ShopItemDuplicate when the NPC already
    has a row for it (pre-check + the unique key for a concurrent insert). Existence of the NPC /
    item is checked by the route."""
    if await get_shop_row_by_item(session, npc_id, data["item_id"]) is not None:
        raise ShopItemDuplicate()
    shop_item = NpcShopItem(
        npc_id=npc_id,
        item_id=data["item_id"],
        buy_price=data["buy_price"],
        sell_price=data.get("sell_price", 0),
        stock=data.get("stock"),
        restock_target=data.get("restock_target", econ_core.DEFAULT_RESTOCK_TARGET),
        origin=econ_core.SHOP_ORIGIN_ADMIN,
    )
    session.add(shop_item)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise ShopItemDuplicate()
    await session.refresh(shop_item)
    return shop_item


async def get_npc_shop_items_admin(session: AsyncSession, npc_id: int,
                                   shop_item_id: Optional[int] = None) -> List[dict]:
    """All shop rows of an NPC (admin view, includes inactive and player-origin rows) with the
    item card, the effective goods group and the merchant's current ask / bid. `shop_item_id`
    narrows the list to one row."""
    query = """
        SELECT si.id, si.npc_id, si.item_id, si.buy_price, si.sell_price,
               si.stock, si.is_active, si.created_at,
               i.name AS item_name, i.image AS item_image,
               i.item_rarity, i.item_type,
               si.restock_target, si.origin, si.updated_at
        FROM npc_shop_items si
        LEFT JOIN items i ON si.item_id = i.id
        WHERE si.npc_id = :npc_id
    """
    params = {"npc_id": npc_id}
    if shop_item_id is not None:
        query += " AND si.id = :sid"
        params["sid"] = shop_item_id
    result = await session.execute(text(query + " ORDER BY si.id ASC"), params)
    rows = result.fetchall()
    if not rows:
        return []
    market = await merchant_market(session, npc_id)
    items = await get_item_markets(session, [row[2] for row in rows])
    out = []
    for row in rows:
        prices = price_shop_row(market, items.get(row[2]), row[3], row[4])
        out.append({
            "id": row[0],
            "npc_id": row[1],
            "item_id": row[2],
            "buy_price": row[3],
            "sell_price": row[4],
            "stock": row[5],
            "is_active": bool(row[6]),
            "created_at": row[7],
            "item_name": row[8],
            "item_image": row[9],
            "item_rarity": row[10],
            "item_type": row[11],
            "restock_target": row[12],
            "origin": row[13],
            "updated_at": row[14],
            "group": prices["group"],
            "off_market": prices["off_market"],
            "market": prices["market"],
            "ask": prices["ask"],
            "bid": prices["bid"],
        })
    return out


async def get_merchant_market_admin(session: AsyncSession, npc_id: int) -> Optional[dict]:
    """GET /admin/npc-shop/{npc_id}/market payload; None when there is no such NPC."""
    market = await merchant_market(session, npc_id)
    if market.reason == econ_core.MERCHANT_REASON_NOT_NPC:
        return None
    region_name = None
    if market.region_id:
        row = (await session.execute(
            text("SELECT name FROM Regions WHERE id = :id"), {"id": market.region_id})).first()
        region_name = row[0] if row else None
    cash_row = (await session.execute(
        text("SELECT currency_balance FROM characters WHERE id = :id"), {"id": npc_id})).first()
    groups = await merchant_buy_groups(session, market)
    names: Dict[str, str] = {}
    if groups:
        placeholders, params = econ_core.in_params("g", groups)
        name_rows = (await session.execute(
            text(f"SELECT code, name FROM econ_goods_groups WHERE code IN ({placeholders})"), params)).fetchall()
        names = {r[0]: r[1] for r in name_rows}
    return {
        "npc_id": npc_id,
        "living": market.living,
        "reason": market.reason,
        "region_id": market.region_id,
        "region_name": region_name,
        "location_id": market.location_id,
        "tax_rate": float(market.tax_rate) if market.tax_rate is not None else None,
        "cash": int(cash_row[0] or 0) if cash_row else 0,
        "buys_groups": [{"code": g, "name": names.get(g, g)} for g in groups],
    }


async def update_npc_shop_item(session: AsyncSession, shop_item_id: int, data: dict) -> Optional[NpcShopItem]:
    """Update an NPC shop row's prices, stock, restock target or active status. Any admin edit of a
    row bought from players (origin='player') turns it into an admin row."""
    result = await session.execute(
        select(NpcShopItem).where(NpcShopItem.id == shop_item_id)
    )
    shop_item = result.scalars().first()
    if not shop_item:
        return None

    if "buy_price" in data and data["buy_price"] is not None:
        shop_item.buy_price = data["buy_price"]
    if "sell_price" in data and data["sell_price"] is not None:
        shop_item.sell_price = data["sell_price"]
    if "stock" in data:
        shop_item.stock = data["stock"]
    if "restock_target" in data and data["restock_target"] is not None:
        shop_item.restock_target = data["restock_target"]
    if "is_active" in data and data["is_active"] is not None:
        shop_item.is_active = data["is_active"]
    if shop_item.origin != econ_core.SHOP_ORIGIN_ADMIN:
        shop_item.origin = econ_core.SHOP_ORIGIN_ADMIN

    await session.commit()
    await session.refresh(shop_item)
    return shop_item


async def delete_npc_shop_item(session: AsyncSession, shop_item_id: int) -> bool:
    """Remove an item from NPC's shop."""
    result = await session.execute(
        select(NpcShopItem).where(NpcShopItem.id == shop_item_id)
    )
    shop_item = result.scalars().first()
    if not shop_item:
        return False
    await session.delete(shop_item)
    await session.commit()
    return True


def effective_stock(market: MerchantMarket, stock: Optional[int]) -> Optional[int]:
    """Stock a player sees / can buy: NULL = unlimited for a legacy merchant only; a living merchant
    treats NULL as 0 (nothing to sell until the tick restocks the row). FEAT-193: econ_core helper."""
    return econ_core.effective_shop_stock(market.living, stock)


async def get_recipe_results(session: AsyncSession, item_ids: List[int]) -> Dict[int, tuple]:
    """FEAT-280: {recipe item id: (result image, result name)} in one query — the badge on a recipe's
    generic icon (`items.blueprint_recipe_id → recipes.result_item_id → items`, inventory-service tables).
    No ids (no recipe on sale) = no query."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    rows = (await session.execute(
        text("""
            SELECT i.id, ri.image, ri.name
            FROM items i
            JOIN recipes r ON r.id = i.blueprint_recipe_id
            JOIN items ri ON ri.id = r.result_item_id
            WHERE i.id IN :ids
        """).bindparams(bindparam("ids", expanding=True)),
        {"ids": ids},
    )).fetchall()
    return {int(r[0]): (r[1], r[2]) for r in rows}


async def get_npc_shop_items_player(session: AsyncSession, npc_id: int) -> List[dict]:
    """Active shop rows of an NPC for the player shop window (FEAT-183 3.6).

    buy_price / sell_price are the merchant's CURRENT prices (region multiplier for a living merchant
    and an on-market item; the bid is capped by the cheapest possible ask); base_* are the admin base
    prices. Rows bought from players (origin='player') are hidden while their stock is 0; admin rows
    stay visible with in_stock = false. No cash, restock target or tax is exposed.
    """
    query = text("""
        SELECT si.id, si.npc_id, si.item_id, si.buy_price, si.sell_price,
               si.stock, si.is_active, si.created_at,
               i.name AS item_name, i.image AS item_image,
               i.item_rarity, i.item_type, si.origin,
               i.armor_subclass, i.weapon_subclass, i.primary_damage_type
        FROM npc_shop_items si
        LEFT JOIN items i ON si.item_id = i.id
        WHERE si.npc_id = :npc_id AND si.is_active = 1
        ORDER BY si.id ASC
    """)
    rows = (await session.execute(query, {"npc_id": npc_id})).fetchall()
    if not rows:
        return []
    market = await merchant_market(session, npc_id)
    if market.reason == econ_core.MERCHANT_REASON_DEAD:
        return []                        # a dead merchant's shop is closed; [] hides the «Магазин» button
    items = await get_item_markets(session, [row[2] for row in rows])
    recipe_results = await get_recipe_results(session, [row[2] for row in rows if row[11] == "recipe"])
    out = []
    for row in rows:
        stock = effective_stock(market, row[5])
        if row[12] == econ_core.SHOP_ORIGIN_PLAYER and not stock:
            continue
        prices = price_shop_row(market, items.get(row[2]), row[3], row[4])
        out.append({
            "id": row[0],
            "npc_id": row[1],
            "item_id": row[2],
            "buy_price": prices["ask"],
            "sell_price": prices["bid"],
            "base_buy_price": row[3],
            "base_sell_price": row[4],
            "stock": stock,
            "in_stock": stock is None or stock > 0,
            "market": prices["market"],
            "price_level": prices["price_level"],
            "living": market.living,
            "is_active": bool(row[6]),
            "created_at": row[7],
            "item_name": row[8],
            "item_image": row[9],
            "item_rarity": row[10],
            "item_type": row[11],
            "armor_subclass": row[13],
            "weapon_subclass": row[14],
            "primary_damage_type": row[15],  # FEAT-273: «Тип урона» of a weapon on the shop card
            # FEAT-280: a recipe item's result — the badge on its generic icon
            "recipe_result_image": recipe_results.get(row[2], (None, None))[0],
            "recipe_result_name": recipe_results.get(row[2], (None, None))[1],
        })
    return out


class BidQuote(NamedTuple):
    """What a merchant pays per item right now (3.1 #4 / #7).

    row_id: the shop row the bought item lands in (None = a new player-origin row is created with
    buy_price = item_base and sell_price = new_row_bid).
    """
    unit_price: int
    row_id: Optional[int]
    item_base: int
    new_row_bid: int
    base_unit_price: Optional[int] = None   # FEAT-197: the bid before the reputation cut (None = no cut)


def _buys_groups(rows, items: Dict[int, econ_core.ItemMarket]) -> List[str]:
    """Effective groups of the active, on-market, admin-origin rows (SHOP_ROW_COLUMNS tuples).
    FEAT-193: econ_core.merchant_buys_groups."""
    return econ_core.merchant_buys_groups(rows, items)


def quote_bid(market: MerchantMarket, item: Optional[econ_core.ItemMarket], row,
              buys_groups) -> Optional[BidQuote]:
    """Merchant's bid for one item (pure). `row` = the NPC's shop row for the item (SHOP_ROW_COLUMNS
    tuple) or None. None = «does not buy».

    * row present: active with sell_price > 0 -> the row's current (capped) bid; else refused (an
      admin row with sell_price 0 or an inactive row means «not this item»);
    * no row, living merchant: on-market item of one of his goods groups -> default bid
      floor(item_base x bid_share) moved by the region and capped like any bid;
    * no row, legacy merchant: refused (he buys only his own rows).

    FEAT-193: the unit price comes from econ_core.shop_row_bid (shared with the guild price floor).
    """
    bid = econ_core.shop_row_bid(market.living, item, row, buys_groups, market.mults,
                                 market.group_base, market.bid_share)
    if bid < 1:
        return None
    if row is not None:
        return BidQuote(bid, int(row[0]), 0, 0)
    base = econ_core.item_base_price(item.price, market.group_base.get(item.group))
    return BidQuote(bid, None, base, econ_core.default_bid(base, market.bid_share))


async def quote_bids(session: AsyncSession, market: MerchantMarket, item_ids,
                     sell_pct=0) -> Dict[int, BidQuote]:
    """{item_id: BidQuote} for the items this merchant buys now; refused items are absent.

    FEAT-197 A1: `sell_pct` (<= 0, the seller's reputation tier in the merchant's region) lowers each bid via
    econ_core.reputation_bid; a bid cut to 0 means «does not buy» (the item is absent)."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    placeholders, params = econ_core.in_params("n", [market.npc_id])
    rows = (await session.execute(
        text(econ_core.sql_lock_shop_rows(placeholders, for_update=False)), params)).fetchall()
    by_item = {int(r[2]): r for r in rows}
    items = await get_item_markets(session, set(ids) | set(by_item))
    groups = set(_buys_groups(rows, items)) if market.living else set()
    stolen = await stolen_item_ids(session, ids)   # FEAT-211: ordinary merchants never buy stolen goods
    out: Dict[int, BidQuote] = {}
    for item_id in ids:
        if item_id in stolen:
            continue
        quote = quote_bid(market, items.get(item_id), by_item.get(item_id), groups)
        if quote is not None:
            cut = econ_core.reputation_bid(quote.unit_price, sell_pct)
            if cut != quote.unit_price:
                if cut < 1:
                    continue
                quote = quote._replace(unit_price=cut, base_unit_price=quote.unit_price)
            out[item_id] = quote
    return out


async def get_bag_quantities(session: AsyncSession, character_id: int) -> Dict[int, int]:
    """{item_id: quantity} of the character's bag (character_inventory; equipped items are not there).

    FEAT-272: identified rows only — a merchant or a fence does not buy unidentified gear."""
    rows = (await session.execute(text(
        "SELECT item_id, SUM(quantity) FROM character_inventory WHERE character_id = :c "
        "AND (is_identified IS NULL OR is_identified = 1) "
        "GROUP BY item_id ORDER BY item_id"), {"c": character_id})).fetchall()
    return {int(r[0]): int(r[1] or 0) for r in rows if int(r[1] or 0) > 0}


async def get_sell_offers(session: AsyncSession, npc_id: int, character_id: int,
                          max_quantity: int) -> List[dict]:
    """GET /npcs/{npc_id}/shop/sell-offers: the character's bag items this merchant buys now and at
    what bid. The merchant's cash is not disclosed (a broke merchant refuses on the sell itself).

    FEAT-197: 409 for a character the region's merchants refuse (Вне закона); a low tier lowers the bids
    (`base_unit_price` + `price_reasons` show the cut)."""
    market = await merchant_market(session, npc_id)
    if market.reason == econ_core.MERCHANT_REASON_DEAD:
        return []                        # a dead merchant's shop is closed
    terms = await reputation_read.trade_terms(session, character_id, market.region_id)
    reputation_read.require_trade(terms)
    bag = await get_bag_quantities(session, character_id)
    if not bag:
        return []
    quotes = await quote_bids(session, market, bag.keys(), terms.sell_pct)
    if not quotes:
        return []
    items = await get_item_markets(session, quotes.keys())
    out = []
    for item_id, quote in sorted(quotes.items()):
        item = items.get(item_id)
        out.append({
            "item_id": item_id,
            "item_name": item.name if item else None,
            "item_image": item.image if item else None,
            "unit_price": quote.unit_price,
            "max_quantity": min(bag[item_id], max_quantity),
            "base_unit_price": quote.base_unit_price or quote.unit_price,
            "price_reasons": reputation_read.bid_reasons(terms) if quote.base_unit_price else [],
        })
    return out


async def get_shop_item_by_id(session: AsyncSession, shop_item_id: int) -> Optional[NpcShopItem]:
    """Get a single shop item by its ID."""
    result = await session.execute(
        select(NpcShopItem).where(NpcShopItem.id == shop_item_id)
    )
    return result.scalars().first()


# ---------------------------------------------------------------------------
# FEAT-181 world economy: every gold change is a double-entry posting through
# econ_ledger (character <-> region/world treasury). These wrappers NEVER commit:
# the caller commits the payment together with its business rows.
# ---------------------------------------------------------------------------

ECON_SOURCE_SERVICE = "locations-service"


async def _treasury(session: AsyncSession, location_id: Optional[int], region_id: Optional[int]) -> AccountRef:
    """Region treasury (explicit region first, else the location's), else «Казна Скитальцев»."""
    if region_id:
        return AccountRef.region(int(region_id))
    return await econ_ledger.treasury_for_location(session, location_id)


async def _character_balance(session: AsyncSession, character_id: int) -> Optional[int]:
    row = (await session.execute(
        text("SELECT currency_balance FROM characters WHERE id = :cid"), {"cid": character_id},
    )).fetchone()
    return int(row[0]) if row and row[0] is not None else None


async def charge_character_op(
    session: AsyncSession,
    character_id: int,
    amount: int,
    *,
    op_type: str,
    location_id: Optional[int] = None,
    region_id: Optional[int] = None,
    metadata: Optional[dict] = None,
    idempotency_key: Optional[str] = None,
) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Like charge_character, but returns (new_balance, operation_id) so the caller can
    reverse the payment later (reverse_operation); None when the gold is not enough."""
    if amount <= 0:
        return await _character_balance(session, character_id), None
    payee = await _treasury(session, location_id, region_id)
    try:
        result = await econ_ledger.post_operation(
            session, op_type=op_type, legs=[Leg(AccountRef.character(character_id), payee, int(amount))],
            source_service=ECON_SOURCE_SERVICE, location_id=location_id,
            region_id=payee.ref_id if payee.kind == econ_core.KIND_REGION_TREASURY else None,
            metadata=metadata, idempotency_key=idempotency_key,
        )
    except InsufficientFunds:
        return None
    return result.balances.get(character_id), result.operation_id


async def reverse_operation(
    session: AsyncSession,
    operation_id: int,
    *,
    op_type: str,
    metadata: Optional[dict] = None,
) -> econ_ledger.PostingResult:
    """Post a new operation that mirrors every leg of `operation_id` (dst -> src, incl. its tax
    legs), without new tax: every account ends exactly where it was before. No commit."""
    head = (await session.execute(
        text("SELECT location_id, region_id FROM econ_operations WHERE id = :i"), {"i": operation_id},
    )).fetchone()
    if head is None:
        raise econ_ledger.EconomyError(f"operation {operation_id} not found")
    rows = (await session.execute(text(
        "SELECT fa.kind, fa.ref_id, ta.kind, ta.ref_id, p.amount FROM econ_postings p "
        "JOIN econ_accounts fa ON fa.id = p.from_account_id "
        "JOIN econ_accounts ta ON ta.id = p.to_account_id "
        "WHERE p.operation_id = :i ORDER BY p.id"), {"i": operation_id})).fetchall()
    legs = [Leg(AccountRef(r[2], int(r[3])), AccountRef(r[0], int(r[1])), int(r[4]), econ_core.LEG_REFUND)
            for r in rows]
    return await econ_ledger.post_operation(
        session, op_type=op_type, legs=legs, source_service=ECON_SOURCE_SERVICE,
        location_id=head[0], region_id=head[1], apply_tax=False,
        metadata={**(metadata or {}), "reverses_operation_id": operation_id},
    )


async def charge_character(
    session: AsyncSession,
    character_id: int,
    amount: int,
    *,
    op_type: str,
    location_id: Optional[int] = None,
    region_id: Optional[int] = None,
    metadata: Optional[dict] = None,
    idempotency_key: Optional[str] = None,
) -> Optional[int]:
    """Character pays `amount` into the treasury of the place. Returns the new balance, or None
    when the character has not enough gold (nothing is moved; the caller rolls back). No commit."""
    if amount <= 0:
        return await _character_balance(session, character_id)
    payee = await _treasury(session, location_id, region_id)
    try:
        result = await econ_ledger.post_operation(
            session, op_type=op_type, legs=[Leg(AccountRef.character(character_id), payee, int(amount))],
            source_service=ECON_SOURCE_SERVICE, location_id=location_id,
            region_id=payee.ref_id if payee.kind == econ_core.KIND_REGION_TREASURY else None,
            metadata=metadata, idempotency_key=idempotency_key,
        )
    except InsufficientFunds:
        return None
    return result.balances.get(character_id)


async def pay_character(
    session: AsyncSession,
    character_id: int,
    amount: int,
    *,
    op_type: str,
    location_id: Optional[int] = None,
    region_id: Optional[int] = None,
    metadata: Optional[dict] = None,
    idempotency_key: Optional[str] = None,
) -> Optional[int]:
    """The treasury of the place pays `amount` to the character (a treasury may go negative in
    stage 1). Returns the new balance. Raises DuplicateOperation for a reused key. No commit."""
    if amount <= 0:
        return await _character_balance(session, character_id)
    payer = await _treasury(session, location_id, region_id)
    result = await econ_ledger.post_operation(
        session, op_type=op_type, legs=[Leg(payer, AccountRef.character(character_id), int(amount))],
        source_service=ECON_SOURCE_SERVICE, location_id=location_id,
        region_id=payer.ref_id if payer.kind == econ_core.KIND_REGION_TREASURY else None,
        metadata=metadata, idempotency_key=idempotency_key,
    )
    return result.balances.get(character_id)


async def transfer_between_characters(
    session: AsyncSession,
    from_character_id: int,
    to_character_id: int,
    amount: int,
    *,
    op_type: str,
    location_id: Optional[int] = None,
    metadata: Optional[dict] = None,
) -> Optional[int]:
    """Direct player -> player transfer (one operation). Returns the payer's new balance, or None
    when the payer has not enough gold. No commit."""
    if amount <= 0:
        return await _character_balance(session, from_character_id)
    try:
        result = await econ_ledger.post_operation(
            session, op_type=op_type,
            legs=[Leg(AccountRef.character(from_character_id), AccountRef.character(to_character_id), int(amount))],
            source_service=ECON_SOURCE_SERVICE, location_id=location_id, metadata=metadata,
        )
    except InsufficientFunds:
        return None
    return result.balances.get(from_character_id)


async def not_enough_gold_message(session: AsyncSession, verb: str = "Не хватает") -> str:
    """«Не хватает золота» with the configured currency name."""
    forms = await econ_ledger.get_currency_forms(session)
    return f"{verb} {forms.genitive}"


async def format_gold(session: AsyncSession, amount: int) -> str:
    """«3 золотых» with the configured currency forms."""
    return econ_ledger.format_currency(amount, await econ_ledger.get_currency_forms(session))


async def _close_treasury(session: AsyncSession, source: AccountRef, target: AccountRef, metadata: dict) -> None:
    """`treasury_closed`: move the whole balance of `source` (either sign) to `target`, deactivate `source`."""
    lock = " FOR UPDATE" if session.get_bind().dialect.name != "sqlite" else ""
    row = (await session.execute(
        text("SELECT balance FROM econ_accounts WHERE kind = :kind AND ref_id = :ref_id" + lock),
        {"kind": source.kind, "ref_id": source.ref_id},
    )).fetchone()
    balance = int(row[0]) if row and row[0] is not None else 0
    if balance > 0:
        legs = [Leg(source, target, balance)]
    elif balance < 0:
        legs = [Leg(target, source, -balance)]
    else:
        legs = []
    if legs:
        await econ_ledger.post_operation(
            session, op_type=econ_core.OP_TREASURY_CLOSED, legs=legs,
            source_service=ECON_SOURCE_SERVICE, metadata=metadata,
        )
    if row is not None:
        await econ_ledger.deactivate_account(session, source)


async def get_character_location(session: AsyncSession, character_id: int) -> Optional[int]:
    """Get the current location ID of a character from shared DB."""
    result = await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    )
    row = result.fetchone()
    if not row:
        return None
    return row[0]


async def get_npc_location(session: AsyncSession, npc_id: int) -> Optional[int]:
    """Get the current location of an NPC from shared DB."""
    result = await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid AND is_npc = 1"),
        {"cid": npc_id},
    )
    row = result.fetchone()
    if not row:
        return None
    return row[0]


async def take_shop_stock(session: AsyncSession, shop_item_id: int, quantity: int) -> bool:
    """Conditional stock take (FEAT-183: before the payment, in its transaction — locks the shop row
    first, lock order 3.5). False = not enough stock (NULL / unlimited never matches) or a
    non-positive quantity (a negative :q would ADD stock through `stock >= -q`). No commit."""
    if int(quantity) < 1:
        return False
    result = await session.execute(text(econ_core.SQL_SHOP_STOCK_TAKE), {"id": shop_item_id, "q": quantity})
    return result.rowcount > 0


async def add_shop_stock(session: AsyncSession, shop_item_id: int, quantity: int) -> None:
    """stock += quantity (NULL counts as 0); a non-positive quantity is ignored. No commit."""
    if int(quantity) < 1:
        return
    await session.execute(text(econ_core.SQL_SHOP_STOCK_ADD), {"id": shop_item_id, "q": quantity})


async def charge_player_to_merchant(
    session: AsyncSession,
    character_id: int,
    npc_id: int,
    amount: int,
    *,
    tax: int,
    region_id: Optional[int],
    location_id: Optional[int],
    metadata: Optional[dict] = None,
) -> Optional[Tuple[Optional[int], Optional[int]]]:
    """Living merchant sale `npc_shop_buy`: player -> NPC (main) + NPC -> region treasury (trade_tax);
    the ledger adds the usual 10 % region -> country tax leg. Returns (player balance, operation id),
    None when the player has not enough money (nothing moved). No commit."""
    if amount <= 0:
        return await _character_balance(session, character_id), None
    legs = [Leg(AccountRef.character(character_id), AccountRef.character(npc_id), int(amount))]
    if tax > 0 and region_id:
        legs.append(Leg(AccountRef.character(npc_id), AccountRef.region(int(region_id)), int(tax),
                        econ_core.LEG_TRADE_TAX))
    try:
        result = await econ_ledger.post_operation(
            session, op_type=econ_core.OP_NPC_SHOP_BUY, legs=legs, source_service=ECON_SOURCE_SERVICE,
            location_id=location_id, region_id=region_id, metadata=metadata,
        )
    except InsufficientFunds:
        # only the player can be short: the NPC's net change is paid - tax >= 0
        return None
    return result.balances.get(character_id), result.operation_id


async def pay_player_from_merchant(
    session: AsyncSession,
    npc_id: int,
    character_id: int,
    amount: int,
    *,
    region_id: Optional[int],
    location_id: Optional[int],
    metadata: Optional[dict] = None,
) -> Optional[int]:
    """Living merchant buys from a player `npc_shop_sell`: NPC -> player (no tax: the payee is a
    character). Raises InsufficientFunds when the NPC's cash is short (nothing moved). Returns the
    player's new balance. No commit."""
    if amount <= 0:
        return await _character_balance(session, character_id)
    result = await econ_ledger.post_operation(
        session, op_type=econ_core.OP_NPC_SHOP_SELL,
        legs=[Leg(AccountRef.character(npc_id), AccountRef.character(character_id), int(amount))],
        source_service=ECON_SOURCE_SERVICE, location_id=location_id, region_id=region_id, metadata=metadata,
    )
    return result.balances.get(character_id)


async def merchant_cash(session: AsyncSession, npc_id: int) -> int:
    """The NPC's cash (characters.currency_balance), plain read; 0 when unknown."""
    return int(await _character_balance(session, npc_id) or 0)


# ---------------------------------------------------------------------------
# FEAT-211 3.11: the fence («Скупщик», NPC role ``fence``) buys stolen bales.
# Settings live in character-service ``econ_fences`` (no row = defaults); read here
# by raw SQL over the shared DB. Plain reads, never locked.
# ---------------------------------------------------------------------------

FENCE_ROLE = "fence"
FENCE_DEFAULT_PRICE_PCT = 40


class FenceTerms(NamedTuple):
    npc_id: int
    location_id: int
    region_id: Optional[int]
    price_pct: int
    accepted_groups: Optional[frozenset]   # None = every goods group
    mults: Dict[str, Decimal]              # region price_mult per group ({} = not simulated -> 1)


class FenceOffer(NamedTuple):
    item_id: int
    item_name: Optional[str]
    item_image: Optional[str]
    group_code: str
    unit_price: int


def _fence_groups(raw) -> Optional[frozenset]:
    """econ_fences.accepted_groups (JSON as str / bytes / list / None) -> set of codes; NULL / [] /
    garbage = None (all groups)."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            logger.warning("econ_fences.accepted_groups is not valid JSON: %r", raw[:200])
            return None
    if not isinstance(raw, (list, tuple)):
        return None
    groups = frozenset(str(g) for g in raw if g)
    return groups or None


async def fence_terms(session: AsyncSession, npc_id: int) -> Optional[FenceTerms]:
    """The fence's live terms, or None when this NPC is not an active, alive fence with a location
    (the caller answers 404 «Скупщик не найден»)."""
    row = (await session.execute(text(
        "SELECT is_npc, npc_role, npc_status, current_location_id FROM characters WHERE id = :id"),
        {"id": npc_id})).first()
    if row is None or not row[0] or row[1] != FENCE_ROLE or row[2] == "dead" or not row[3]:
        return None
    settings_row = (await session.execute(text(
        "SELECT is_active, price_pct, accepted_groups FROM econ_fences WHERE npc_id = :id"),
        {"id": npc_id})).first()
    price_pct = FENCE_DEFAULT_PRICE_PCT
    accepted = None
    if settings_row is not None:
        if not settings_row[0]:
            return None
        if settings_row[1] is not None:
            price_pct = int(settings_row[1])
        accepted = _fence_groups(settings_row[2])
    market = await merchant_market(session, npc_id)
    return FenceTerms(
        npc_id=int(npc_id), location_id=int(row[3]), region_id=market.region_id,
        price_pct=price_pct, accepted_groups=accepted,
        mults=dict(market.mults) if market.living else {},
    )


def fence_unit_price(item_price, mult, price_pct: int) -> int:
    """floor(items.price x region price_mult x price_pct / 100); < 1 = «does not buy» (pure)."""
    if not item_price or int(item_price) <= 0 or price_pct <= 0:
        return 0
    value = Decimal(int(item_price)) * Decimal(str(mult)) * Decimal(int(price_pct)) / Decimal(100)
    return int(value.to_integral_value(rounding="ROUND_FLOOR"))


async def fence_quotes(session: AsyncSession, terms: FenceTerms, item_ids) -> Dict[int, FenceOffer]:
    """{item_id: FenceOffer} for the stolen items among `item_ids` this fence buys now (accepted
    group, price >= 1). Anything else is absent."""
    ids = sorted({int(i) for i in item_ids})
    if not ids:
        return {}
    placeholders, params = econ_core.in_params("fi", ids)
    rows = (await session.execute(text(
        f"SELECT id, name, image, price, bale_group FROM items "
        f"WHERE is_stolen = 1 AND id IN ({placeholders}) ORDER BY id"), params)).fetchall()
    out: Dict[int, FenceOffer] = {}
    for item_id, name, image, price, group in rows:
        if not group or group not in econ_core.GOODS_GROUPS:
            continue
        if terms.accepted_groups is not None and group not in terms.accepted_groups:
            continue
        unit = fence_unit_price(price, terms.mults.get(group, Decimal(1)), terms.price_pct)
        if unit < 1:
            continue
        out[int(item_id)] = FenceOffer(int(item_id), name, image, group, unit)
    return out


async def goods_group_names(session: AsyncSession) -> Dict[str, str]:
    """{group_code: Russian name} from econ_goods_groups (character-service table)."""
    rows = (await session.execute(text("SELECT code, name FROM econ_goods_groups"))).fetchall()
    return {str(r[0]): str(r[1]) for r in rows if r[1]}


async def get_fence_offers(session: AsyncSession, terms: FenceTerms, character_id: int,
                           max_quantity: int) -> List[dict]:
    """GET /npcs/{npc_id}/fence/offers rows: the stolen bales of the bag this fence buys now."""
    bag = await get_bag_quantities(session, character_id)
    if not bag:
        return []
    quotes = await fence_quotes(session, terms, bag.keys())
    if not quotes:
        return []
    names = await goods_group_names(session)
    return [{
        "item_id": q.item_id,
        "item_name": q.item_name,
        "item_image": q.item_image,
        "group_code": q.group_code,
        "group_name": names.get(q.group_code, q.group_code),
        "unit_price": q.unit_price,
        "max_quantity": min(bag[item_id], max_quantity),
    } for item_id, q in sorted(quotes.items())]


async def store_item_bought_from_player(session: AsyncSession, npc_id: int, item_id: int, quantity: int,
                                        quote: "BidQuote") -> int:
    """A living merchant keeps what he buys (3.1 #7): the existing row gets stock += quantity, else a
    new origin='player' row (buy_price = item_base, sell_price = default bid, restock_target 0) is
    inserted with stock = quantity. A concurrent insert of the same (npc, item) falls back to the
    stock add. Runs before the payment (lock order 3.5: shop row -> characters). Returns the row id.
    No commit."""
    if quote.row_id is not None:
        await add_shop_stock(session, quote.row_id, quantity)
        return quote.row_id
    params = {"npc": npc_id, "item": item_id, "buy": quote.item_base, "sell": quote.new_row_bid,
              "q": quantity, "origin": econ_core.SHOP_ORIGIN_PLAYER}
    inserted = False
    try:
        async with econ_ledger._savepoint(session):
            await session.execute(text(
                "INSERT INTO npc_shop_items (npc_id, item_id, buy_price, sell_price, stock, is_active, "
                "restock_target, origin) VALUES (:npc, :item, :buy, :sell, :q, 1, 0, :origin)"), params)
        inserted = True
    except IntegrityError:
        pass   # a concurrent sale inserted the row first: add to it below
    # locking read = current read (a plain SELECT would not see a row a concurrent sale just committed)
    for_update = econ_core.supports_for_update(session.get_bind().dialect.name)
    row = (await session.execute(text(econ_core.sql_shop_row_by_item(for_update)),
                                 {"npc_id": npc_id, "item_id": item_id})).first()
    if row is None:
        raise econ_ledger.EconomyError(f"shop row of npc {npc_id} / item {item_id} not stored")
    if not inserted:
        await add_shop_stock(session, int(row[0]), quantity)
    return int(row[0])


async def get_item_name(session: AsyncSession, item_id: int) -> Optional[str]:
    """Get item name from shared items table."""
    result = await session.execute(
        text("SELECT name FROM items WHERE id = :iid"),
        {"iid": item_id},
    )
    row = result.fetchone()
    return row[0] if row else None


# -------------------------------
#   QUESTS (Admin CRUD)
# -------------------------------
QUEST_TYPE_REPEATABLE = "repeatable"


async def validate_quest_faction_fields(session: AsyncSession, faction_id: Optional[int],
                                        min_rank_id: Optional[int], rewards: Optional[list]) -> None:
    """FEAT-205 §3.10: the faction / min rank / faction-points reward of a quest refer to real factions
    (character-service tables, read via faction_read) and the rank belongs to the quest's faction. 422."""
    if min_rank_id and not faction_id:
        raise HTTPException(status_code=422, detail="Минимальное звание задаётся только вместе с фракцией")
    reward_ids = [int(r["faction_id"]) for r in rewards or []]
    wanted = set(reward_ids) | ({int(faction_id)} if faction_id else set())
    if not wanted:
        return
    factions = await faction_read.factions_by_ids(session, wanted)
    if faction_id and int(faction_id) not in factions:
        raise HTTPException(status_code=422, detail="Фракция не найдена")
    if any(fid not in factions for fid in reward_ids):
        raise HTTPException(status_code=422, detail="Фракция из награды не найдена")
    if min_rank_id:
        rank = (await faction_read.ranks_by_ids(session, [min_rank_id])).get(int(min_rank_id))
        if rank is None or rank.faction_id != int(faction_id):
            raise HTTPException(status_code=422, detail="Звание не найдено или принадлежит другой фракции")


QUEST_TYPE_DAILY = "daily"
# FEAT-227: weekly quests (reset Monday 00:00 UTC = 03:00 МСК) and the allowed types (validated on save)
QUEST_TYPE_STANDARD = "standard"
QUEST_TYPE_WEEKLY = "weekly"
QUEST_TYPES = (QUEST_TYPE_STANDARD, QUEST_TYPE_DAILY, QUEST_TYPE_REPEATABLE, QUEST_TYPE_WEEKLY)
MSG_UNKNOWN_QUEST_TYPE = "Неизвестный тип задания"
MSG_WEEKLY_DONE = "Задание уже выполнено на этой неделе, приходите в понедельник после 03:00 МСК"
QUEST_STATUS_ACTIVE = "active"
QUEST_STATUS_COMPLETED = "completed"

MSG_QUEST_ALREADY_ACCEPTED = "Квест уже принят"
MSG_QUEST_ALREADY_DONE = "Квест уже выполнен"
MSG_DAILY_DONE_TODAY = "Задание уже выполнено сегодня, приходите после 03:00 МСК"

# FEAT-218 R5: objectives counted live from the bag (their stored progress row is never advanced)
LIVE_OBJECTIVE_TYPES = frozenset({"collect"})
# objectives whose item is shown as `held` in the journal
HELD_OBJECTIVE_TYPES = frozenset({"collect", "deliver"})
# FEAT-218 R5/R7/R8: events of these types never advance anything (collect is live, deliver is
# handed over at the NPC, custom is ticked by a moderator; FEAT-225: a riddle is answered by the player)
QUEST_EVENTS_IGNORED = frozenset({"collect", "deliver", "custom", "riddle",
                                  "escort_npc"})  # FEAT-253: completed by the escort arrival hook only
# events that advance exactly their own objective type
QUEST_DIRECT_EVENTS = frozenset({
    "visit_location", "write_posts", "write_post_in_location", "write_chars",
    "write_chars_in_location", "talk_to", "complete_quest", "kill_mob_any", "defeat_any",
    # FEAT-219 §3.4
    "rp_post", "craft_item", "gather_resource", "complete_dungeon", "escort_caravan", "deliver_cargo",
})
# objective types whose `target_id` must match the event's (NULL target = any)
QUEST_TARGETED_TYPES = frozenset({
    "kill_mob", "defeat_npc", "visit_location", "write_post_in_location",
    "write_chars_in_location", "talk_to", "complete_quest",
    # FEAT-219: location (rp_post), result / gathered item, dungeon
    "rp_post", "craft_item", "gather_resource", "complete_dungeon",
})
# FEAT-219: kill-type objectives that may carry a `location_id` / `region_id` place filter
QUEST_PLACE_FILTERED_TYPES = frozenset({"kill_mob", "kill_mob_any", "kill_mob_tier", "defeat_npc", "defeat_any"})
QUEST_RP_POST_DEFAULT_MIN_CHARS = 300
# FEAT-237 stage 1b: the post counters go through the composer chips too (strict mode — a post advances only
# the objectives selected in it). A counter chip reserves POST_COUNTER_RESERVE_CHARS of the post's length.
POST_COUNT_OBJECTIVE_TYPES = ("write_posts", "write_post_in_location")        # +1 per post
CHAR_COUNT_OBJECTIVE_TYPES = ("write_chars", "write_chars_in_location")       # share of the free characters
POST_COUNTER_OBJECTIVE_TYPES = POST_COUNT_OBJECTIVE_TYPES + CHAR_COUNT_OBJECTIVE_TYPES
LOCATIONLESS_COUNTER_TYPES = ("write_posts", "write_chars")                   # no target location at all
POST_SELECTED_OBJECTIVE_TYPES = frozenset(("rp_post",) + POST_COUNTER_OBJECTIVE_TYPES)
POST_COUNTER_RESERVE_CHARS = 300
MOB_TIER_CODES = {"normal": 1, "elite": 2, "boss": 3}

# FEAT-218 R1: THE progress write — every path that advances an objective uses it.
# `is_completed` is assigned FIRST on purpose: MySQL evaluates a single-table SET left to right, so
# with `current_count` first the CASE saw the already-raised count and a 2/3 -> 3/3 step left
# `is_completed = 0` forever (the "stuck at N-1" bug). In this order MySQL and SQLite (which uses
# the old values) agree. The CASE instead of LEAST() keeps it portable. `is_completed = 0` in the
# WHERE makes a finished objective immutable.
SQL_ADVANCE_PROGRESS = text("""
    UPDATE character_quest_progress
    SET is_completed  = CASE WHEN current_count + :inc >= :target THEN 1 ELSE 0 END,
        current_count = CASE WHEN current_count + :inc >= :target THEN :target
                             ELSE current_count + :inc END
    WHERE id = :pid AND is_completed = 0
""")

REWARD_GRANT_PENDING = "pending"
REWARD_GRANT_GRANTED = "granted"
REWARD_GRANT_FAILED = "failed"
REWARD_GRANT_FAILED_PERMANENT = "failed_permanent"
REWARD_GRANT_DISMISSED = "dismissed"   # a failed_permanent grant the player acknowledged (hidden)
REWARD_GRANT_OPEN_STATUSES = (REWARD_GRANT_PENDING, REWARD_GRANT_FAILED, REWARD_GRANT_FAILED_PERMANENT)
REWARD_GRANT_RETRYABLE_STATUSES = (REWARD_GRANT_PENDING, REWARD_GRANT_FAILED)
REWARD_GRANT_ERROR_MAX = 255

ADMIN_PROGRESS_PAGE_SIZE_MAX = 100


def _utcnow() -> datetime:
    """Naive UTC now (all containers and MySQL run in UTC). A seam for tests."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def quest_day_start(now: Optional[datetime] = None) -> datetime:
    """FEAT-218 R11: start of the current quest day — 00:00 UTC (03:00 МСК), naive UTC."""
    now = now or _utcnow()
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def next_quest_day_start(now: Optional[datetime] = None) -> datetime:
    """When a daily quest done today can be taken again — timezone-aware UTC (serialised with +00:00)."""
    return (quest_day_start(now) + timedelta(days=1)).replace(tzinfo=timezone.utc)


def quest_week_start(now: Optional[datetime] = None) -> datetime:
    """FEAT-227: start of the current quest week — Monday 00:00 UTC (03:00 МСК), naive UTC."""
    day = quest_day_start(now)
    return day - timedelta(days=day.weekday())


def next_quest_week_start(now: Optional[datetime] = None) -> datetime:
    """When a weekly quest done this week can be taken again — timezone-aware UTC."""
    return (quest_week_start(now) + timedelta(days=7)).replace(tzinfo=timezone.utc)


def available_again_after_completion(quest_type: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """FEAT-227: daily -> tomorrow 00:00 UTC, weekly -> next Monday 00:00 UTC, anything else -> None."""
    if quest_type == QUEST_TYPE_DAILY:
        return next_quest_day_start(now)
    if quest_type == QUEST_TYPE_WEEKLY:
        return next_quest_week_start(now)
    return None


def validate_quest_type(quest_type: Optional[str]) -> None:
    """FEAT-227: 422 for a type outside standard / daily / repeatable / weekly."""
    if quest_type not in QUEST_TYPES:
        raise HTTPException(status_code=422, detail=MSG_UNKNOWN_QUEST_TYPE)


def validate_world_flag(is_world: bool, quest_type: Optional[str]) -> None:
    """FEAT-227: only an ordinary (standard) quest may be a world quest."""
    if is_world and (quest_type or QUEST_TYPE_STANDARD) != QUEST_TYPE_STANDARD:
        raise HTTPException(status_code=422, detail=quest_world.MSG_WORLD_ONLY_STANDARD)


def _as_datetime(value) -> Optional[datetime]:
    """MySQL gives datetime, SQLite a string."""
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _in_params(prefix: str, values) -> Tuple[str, dict]:
    """`:p0, :p1, ...` placeholders + params for a dynamic IN list (bound params only)."""
    values = list(values)
    return (", ".join(f":{prefix}{i}" for i in range(len(values))),
            {f"{prefix}{i}": v for i, v in enumerate(values)})


def parse_reward_items(raw) -> List[dict]:
    """quests.reward_items (JSON list / JSON string / None) -> [{item_id, quantity}] (bad entries dropped)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return []
    result = []
    for entry in raw or []:
        if not isinstance(entry, dict) or not entry.get("item_id"):
            continue
        try:
            result.append({"item_id": int(entry["item_id"]), "quantity": int(entry.get("quantity") or 1)})
        except (TypeError, ValueError):
            continue
    return result


async def get_item_infos(session: AsyncSession, item_ids) -> Dict[int, Tuple[Optional[str], Optional[str]]]:
    """{item_id: (name, image)} from the shared `items` table, one query. A failed read only costs the
    names (logged) — it never breaks the journal or a completion."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return {}
    placeholders, params = _in_params("it", ids)
    try:
        rows = (await session.execute(
            text(f"SELECT id, name, image FROM items WHERE id IN ({placeholders})"), params,
        )).fetchall()
    except Exception:
        logger.warning("Quest reward item names could not be read", exc_info=True)
        return {}
    return {int(r[0]): (r[1], r[2]) for r in rows}


def _enrich_reward_list(items: List[dict], infos: Dict[int, Tuple[Optional[str], Optional[str]]]) -> List[dict]:
    return [
        {**ri, "item_name": infos.get(ri["item_id"], (None, None))[0],
         "item_image": infos.get(ri["item_id"], (None, None))[1]}
        for ri in items
    ]


async def enrich_reward_items(session: AsyncSession, raw) -> List[dict]:
    """FEAT-218 R13: reward items with `item_name` / `item_image`."""
    items = parse_reward_items(raw)
    return _enrich_reward_list(items, await get_item_infos(session, [ri["item_id"] for ri in items]))


async def held_item_counts(session: AsyncSession, character_id: int, item_ids) -> Dict[int, int]:
    """FEAT-218 R5: how many of each item the character holds in the BAG (`character_inventory` only —
    equipped items, the camp backpack, the house and the auction do not count). One grouped query."""
    ids = sorted({int(i) for i in item_ids if i is not None})
    if not ids:
        return {}
    placeholders, params = _in_params("hi", ids)
    params["cid"] = character_id
    rows = (await session.execute(
        text(f"""
            SELECT item_id, COALESCE(SUM(quantity), 0) FROM character_inventory
            WHERE character_id = :cid AND item_id IN ({placeholders})
            GROUP BY item_id
        """),
        params,
    )).fetchall()
    return {int(r[0]): int(r[1] or 0) for r in rows}


def _objective_422(index: int, field: str, message: str) -> HTTPException:
    """A 422 shaped like Pydantic's, so the admin editor can say which objective is wrong."""
    return HTTPException(status_code=422, detail=[{
        "loc": ["body", "objectives", index, field], "msg": message, "type": "value_error",
    }])


async def _row_exists(session: AsyncSession, sql: str, params: dict) -> bool:
    return (await session.execute(text(sql), params)).first() is not None


async def validate_quest_objective_targets(
    session: AsyncSession, objectives: List[dict], quest_id: Optional[int] = None,
) -> None:
    """FEAT-218 R9: the target of every objective exists (shape is checked by the schema). 422."""
    for idx, obj in enumerate(objectives):
        otype = obj.get("objective_type")
        target = obj.get("target_id")
        if target is not None:
            if otype == "kill_mob":
                if not await _row_exists(session, "SELECT id FROM mob_templates WHERE id = :id", {"id": target}):
                    raise _objective_422(idx, "target_id", "Шаблон моба не найден")
            elif otype in ("defeat_npc", "talk_to"):
                if not await _row_exists(
                        session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": target}):
                    raise _objective_422(idx, "target_id", "НПС не найден")
            elif otype in ("collect", "deliver", "craft_item", "gather_resource"):
                if not await _row_exists(session, "SELECT id FROM items WHERE id = :id", {"id": target}):
                    raise _objective_422(idx, "target_id", "Предмет не найден")
            elif otype == "complete_dungeon":
                if not await _row_exists(session, "SELECT id FROM dungeons WHERE id = :id", {"id": target}):
                    raise _objective_422(idx, "target_id", "Подземелье не найдено")
            elif otype in ("visit_location", "write_post_in_location", "write_chars_in_location", "rp_post",
                           schemas.QUEST_OBJECTIVE_ESCORT):
                if not await _row_exists(session, "SELECT id FROM Locations WHERE id = :id", {"id": target}):
                    raise _objective_422(idx, "target_id", "Локация не найдена")
            elif otype == "complete_quest":
                if quest_id is not None and int(target) == int(quest_id):
                    raise _objective_422(idx, "target_id", "Задача не может ссылаться на этот же квест")
                if not await _row_exists(session, "SELECT id FROM quests WHERE id = :id", {"id": target}):
                    raise _objective_422(idx, "target_id", "Квест не найден")
        npc = obj.get("target_npc_id")
        if otype == schemas.QUEST_OBJECTIVE_ESCORT:
            await quest_escort.validate_objective(session, idx, obj, objectives)  # FEAT-253
        elif npc is not None and not await _row_exists(
                session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": npc}):
            raise _objective_422(idx, "target_npc_id", "НПС-получатель не найден")
        await _validate_objective_param_refs(session, idx, obj.get("params") or {})


# FEAT-219: id-valued objective params -> (existence query, Russian 422 text).
# `intent_target_id` is deliberately not checked: any id of the intent's target space (NPC, mob, ...).
_OBJECTIVE_PARAM_REFS = {
    "location_id": ("SELECT id FROM Locations WHERE id = :id", "Локация не найдена"),
    "region_id": ("SELECT id FROM Regions WHERE id = :id", "Регион не найден"),
    "from_region_id": ("SELECT id FROM Regions WHERE id = :id", "Регион отправления не найден"),
    "to_region_id": ("SELECT id FROM Regions WHERE id = :id", "Регион назначения не найден"),
    "profession_id": ("SELECT id FROM professions WHERE id = :id", "Профессия не найдена"),
}


async def _validate_objective_param_refs(session: AsyncSession, idx: int, params: dict) -> None:
    for key, (sql, message) in _OBJECTIVE_PARAM_REFS.items():
        value = params.get(key)
        if value is not None and not await _row_exists(session, sql, {"id": value}):
            raise HTTPException(status_code=422, detail=[{
                "loc": ["body", "objectives", idx, "params", key], "msg": message, "type": "value_error",
            }])


# -------------------------------
#   FEAT-219: chains, turn-in NPC, reward options (admin side)
# -------------------------------
MSG_PREREQ_NOT_FOUND = "Предыдущий квест не найден"
MSG_PREREQ_IN_CHAIN = "Квест нужен для цепочки других квестов"
MSG_PREREQ_SELF = "Квест не может требовать сам себя"
MSG_PREREQ_CYCLE = "Цепочка квестов замкнулась в кольцо: квест не может требовать сам себя через другие"
MSG_TURN_IN_NPC_NOT_FOUND = "НПС для сдачи не найден"
MSG_TURN_IN_NPC_ONLY_NPC_MODE = "НПС для сдачи указывается только при сдаче у НПС"
MSG_REWARD_OPTION_ITEM_NOT_FOUND = "Предмет из варианта награды не найден"
WARN_TURN_IN_NPC_DELETED = "НПС для сдачи удалён"
WARN_TURN_IN_NPC_DEAD = "НПС для сдачи мёртв — игроки сдают из журнала"
WARN_TURN_IN_NPC_UNPLACED = "НПС для сдачи не стоит ни в одной локации"
NPC_STATUS_DEAD = "dead"


def _prereq_chain_409(titles: List[str]) -> HTTPException:
    return HTTPException(status_code=409, detail="Квест нужен для цепочки: " + ", ".join(f"«{t}»" for t in titles))


async def validate_quest_prerequisites(session: AsyncSession, quest_id: Optional[int], ids: List[int]) -> None:
    """FEAT-219 §3.1: ids exist, no self-reference, no cycle (DFS over quest_prerequisites + new edges). 422."""
    if not ids:
        return
    if quest_id is not None and int(quest_id) in ids:
        raise HTTPException(status_code=422, detail=MSG_PREREQ_SELF)
    placeholders, params = _in_params("pq", ids)
    found = {int(r[0]) for r in (await session.execute(
        text(f"SELECT id FROM quests WHERE id IN ({placeholders})"), params)).fetchall()}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=422, detail=f"{MSG_PREREQ_NOT_FOUND}: id {', '.join(map(str, missing))}")
    if quest_id is None:
        return  # a new quest: nobody requires it yet, so no cycle is possible
    graph: Dict[int, List[int]] = {}
    for qid, req in (await session.execute(
            text("SELECT quest_id, required_quest_id FROM quest_prerequisites WHERE quest_id != :q"),
            {"q": quest_id})).fetchall():
        graph.setdefault(int(qid), []).append(int(req))
    graph[int(quest_id)] = list(ids)
    stack, seen = list(ids), set()
    while stack:
        node = stack.pop()
        if node == int(quest_id):
            raise HTTPException(status_code=422, detail=MSG_PREREQ_CYCLE)
        if node in seen:
            continue
        seen.add(node)
        stack.extend(graph.get(node, ()))


async def set_quest_prerequisites(session: AsyncSession, quest_id: int, ids: List[int]) -> None:
    """Replace the quest's prerequisite set (caller commits)."""
    await session.execute(text("DELETE FROM quest_prerequisites WHERE quest_id = :q"), {"q": quest_id})
    for req in ids:
        await session.execute(
            text("INSERT INTO quest_prerequisites (quest_id, required_quest_id) VALUES (:q, :r)"),
            {"q": quest_id, "r": req},
        )


async def quest_prerequisite_map(session: AsyncSession, quest_ids) -> Dict[int, List[int]]:
    """{quest_id: [required_quest_id, ...]} for the given quests (one query)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("pm", ids)
    out: Dict[int, List[int]] = {}
    for qid, req in (await session.execute(
            text(f"SELECT quest_id, required_quest_id FROM quest_prerequisites "
                 f"WHERE quest_id IN ({placeholders}) ORDER BY required_quest_id"), params)).fetchall():
        out.setdefault(int(qid), []).append(int(req))
    return out


async def npc_turn_in_states(session: AsyncSession, npc_ids) -> Dict[int, dict]:
    """FEAT-219 §3.2: {character_id: {is_npc, dead, location_id}} of possible turn-in NPCs (one query).
    A missing id = the character row is gone."""
    ids = sorted({int(i) for i in npc_ids if i is not None})
    if not ids:
        return {}
    placeholders, params = _in_params("tn", ids)
    rows = (await session.execute(
        text(f"SELECT id, is_npc, npc_status, current_location_id FROM characters WHERE id IN ({placeholders})"),
        params,
    )).fetchall()
    return {int(r[0]): {"is_npc": bool(r[1]), "dead": r[2] == NPC_STATUS_DEAD, "location_id": r[3]} for r in rows}


def turn_in_npc_warning(state: Optional[dict]) -> Optional[str]:
    """Why an NPC cannot take turn-ins (None = available). Same rule as the player-side resolution."""
    if state is None or not state["is_npc"]:
        return WARN_TURN_IN_NPC_DELETED
    if state["dead"]:
        return WARN_TURN_IN_NPC_DEAD
    if not state["location_id"]:
        return WARN_TURN_IN_NPC_UNPLACED
    return None


async def validate_quest_turn_in(session: AsyncSession, mode: str, npc_id: Optional[int]) -> None:
    """FEAT-219 §3.2: `turn_in_npc_id` only in NPC mode and must be an existing NPC. 422."""
    if npc_id is None:
        return
    if mode != schemas.QUEST_TURN_IN_NPC:
        raise HTTPException(status_code=422, detail=MSG_TURN_IN_NPC_ONLY_NPC_MODE)
    if not await _row_exists(session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": npc_id}):
        raise HTTPException(status_code=422, detail=MSG_TURN_IN_NPC_NOT_FOUND)


async def validate_reward_option_items(session: AsyncSession, options: List[dict]) -> None:
    """FEAT-219 §3.3: every item of every reward option exists. 422."""
    ids = sorted({int(it["item_id"]) for opt in options for it in opt.get("reward_items") or []})
    if not ids:
        return
    placeholders, params = _in_params("ri", ids)
    found = {int(r[0]) for r in (await session.execute(
        text(f"SELECT id FROM items WHERE id IN ({placeholders})"), params)).fetchall()}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=422,
                            detail=f"{MSG_REWARD_OPTION_ITEM_NOT_FOUND}: id {', '.join(map(str, missing))}")


def _option_items(raw) -> Optional[list]:
    items = [{"item_id": int(it["item_id"]), "quantity": int(it.get("quantity") or 1)} for it in raw or []]
    return items or None


async def sync_quest_reward_options(session: AsyncSession, quest_id: int, payload: List[dict]) -> None:
    """FEAT-219 §3.3: diff by id — matched options updated in place, unmatched inserted, missing deleted.
    (Ids of another quest / repeated ids count as new options.) Caller commits."""
    existing = (await session.execute(
        select(models.QuestRewardOption).where(models.QuestRewardOption.quest_id == quest_id)
    )).scalars().all()
    by_id = {o.id: o for o in existing}
    used = set()
    for idx, p in enumerate(payload):
        oid = p.get("id")
        opt = by_id.get(oid) if oid is not None and oid not in used else None
        if opt is None:
            opt = models.QuestRewardOption(quest_id=quest_id)
            session.add(opt)
        else:
            used.add(oid)
        opt.title = p.get("title")
        opt.sort_order = p.get("sort_order", idx)
        opt.reward_currency = p.get("reward_currency") or 0
        opt.reward_exp = p.get("reward_exp") or 0
        opt.reward_items = _option_items(p.get("reward_items"))
    for oid, opt in by_id.items():
        if oid not in used:
            await session.delete(opt)
    await session.flush()


async def reward_options_by_quest(session: AsyncSession, quest_ids) -> Dict[int, List[dict]]:
    """FEAT-219: {quest_id: [RewardOptionRead-shaped dict]} — items enriched with name / image (2 queries)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    rows = (await session.execute(
        select(models.QuestRewardOption)
        .where(models.QuestRewardOption.quest_id.in_(ids))
        .order_by(models.QuestRewardOption.sort_order, models.QuestRewardOption.id)
    )).scalars().all()
    parsed = {r.id: parse_reward_items(r.reward_items) for r in rows}
    infos = await get_item_infos(session, [it["item_id"] for items in parsed.values() for it in items])
    out: Dict[int, List[dict]] = {}
    for r in rows:
        out.setdefault(int(r.quest_id), []).append({
            "id": r.id, "title": r.title, "sort_order": r.sort_order or 0,
            "reward_currency": r.reward_currency or 0, "reward_exp": r.reward_exp or 0,
            "reward_items": _enrich_reward_list(parsed[r.id], infos),
        })
    return out


# -------------------------------
#   FEAT-220: quest stages + dialogue references (admin side)
# -------------------------------
MSG_STAGE_NEEDS_ENDING = "Хотя бы один этап должен быть концовкой"
MSG_STAGE_NEXT_NOT_FOUND = "Следующий этап не найден"
MSG_STAGE_NEXT_SELF = "Этап не может вести сам в себя"
MSG_STAGE_NEXT_ON_ENDING = "У концовки не бывает следующего этапа"
MSG_STAGE_NEXT_ON_FORK = "Развилка (этап без задач) ждёт выбора в диалоге — следующий этап у неё не задаётся"
MSG_STAGE_LAST_NOT_ENDING = "Последний этап должен быть концовкой"
MSG_STAGE_CYCLE = "Этапы замкнулись в кольцо — задайте другой следующий этап"
MSG_OBJECTIVE_STAGE_REQUIRED = "Укажите этап задачи"
MSG_OBJECTIVE_STAGE_NOT_FOUND = "Этап задачи не найден"
MSG_COLLECT_ONLY_IN_ENDING = ("Задача «Собрать предмет» возможна только в этапе-концовке — "
                              "на промежуточных этапах используйте «Доставить предмет»")
MSG_OBJECTIVE_WITHOUT_STAGE = "У задачи «{description}» не указан этап — сохраните задачи вместе с этапами"
MSG_STAGE_REWARD_ITEM_NOT_FOUND = "Предмет из награды концовки не найден"
MSG_STAGE_IN_DIALOGUE = "Этап «{stage}» используется в диалоге «{tree}» (НПС «{npc}»)"
MSG_QUEST_IN_DIALOGUE = "Квест используется в диалоге «{tree}» (НПС «{npc}»)"
WARN_FORK_WITHOUT_DIALOGUE = "Этап «{stage}» ждёт выбора в диалоге, но ни один активный диалог не переводит с него дальше"
WARN_STAGE_UNREACHABLE = "Этап «{stage}» недостижим"
WARN_DIALOGUE_ENDING_NOT_ENDING = "Диалог «{tree}» (НПС «{npc}») проверяет концовку «{stage}», но этот этап больше не концовка"
WARN_DIALOGUE_STAGE_GONE = "Диалог «{tree}» (НПС «{npc}») ссылается на удалённый этап задания"
DIALOGUE_NPC_FALLBACK_NAME = "НПС"


def _stage_422(index: Optional[int], field: Optional[str], message: str) -> HTTPException:
    loc: list = ["body", "stages"]
    if index is not None:
        loc.append(index)
    if field is not None:
        loc.append(field)
    return HTTPException(status_code=422, detail=[{"loc": loc, "msg": message, "type": "value_error"}])


def stage_order(stages: List[dict]) -> List[int]:
    """Payload indices of the stages in their final order: (sort_order, payload index)."""
    return sorted(range(len(stages)), key=lambda i: (stages[i].get("sort_order") or 0, i))


def validate_stage_plan(stages: List[dict], objectives: List[dict]) -> None:
    """FEAT-220 §3.7: the stage graph is sound (422, Russian, `loc` points at the stage / objective).

    `stages` in payload order (`next_stage_index` = payload index), `objectives` with `stage_index`."""
    n = len(stages)
    if n == 0:
        return
    counts = [0] * n
    for j, obj in enumerate(objectives):
        si = obj.get("stage_index")
        if si is None:
            raise _objective_422(j, "stage_index", MSG_OBJECTIVE_STAGE_REQUIRED)
        if not 0 <= si < n:
            raise _objective_422(j, "stage_index", MSG_OBJECTIVE_STAGE_NOT_FOUND)
        counts[si] += 1
        if obj.get("objective_type") in LIVE_OBJECTIVE_TYPES and not stages[si].get("is_ending"):
            raise _objective_422(j, "stage_index", MSG_COLLECT_ONLY_IN_ENDING)
    if not any(s.get("is_ending") for s in stages):
        raise _stage_422(None, None, MSG_STAGE_NEEDS_ENDING)
    order = stage_order(stages)
    pos = {i: k for k, i in enumerate(order)}

    def is_normal(i: int) -> bool:
        return not stages[i].get("is_ending") and counts[i] > 0

    def next_index(i: int) -> Optional[int]:
        nsi = stages[i].get("next_stage_index")
        if nsi is not None:
            return nsi
        return order[pos[i] + 1] if pos[i] + 1 < n else None

    for i, st in enumerate(stages):
        nsi = st.get("next_stage_index")
        if nsi is not None:
            if st.get("is_ending"):
                raise _stage_422(i, "next_stage_index", MSG_STAGE_NEXT_ON_ENDING)
            if not 0 <= nsi < n:
                raise _stage_422(i, "next_stage_index", MSG_STAGE_NEXT_NOT_FOUND)
            if nsi == i:
                raise _stage_422(i, "next_stage_index", MSG_STAGE_NEXT_SELF)
            if counts[i] == 0:
                raise _stage_422(i, "next_stage_index", MSG_STAGE_NEXT_ON_FORK)
        if is_normal(i) and next_index(i) is None:
            raise _stage_422(i, "is_ending", MSG_STAGE_LAST_NOT_ENDING)
    for start in range(n):
        seen = set()
        cur: Optional[int] = start
        while cur is not None and is_normal(cur):
            if cur in seen:
                raise _stage_422(start, "next_stage_index", MSG_STAGE_CYCLE)
            seen.add(cur)
            cur = next_index(cur)


async def validate_stage_reward_items(session: AsyncSession, stages: List[dict]) -> None:
    """Every item of every ending bonus exists. 422."""
    ids = sorted({int(it["item_id"]) for st in stages for it in st.get("reward_items") or []})
    if not ids:
        return
    placeholders, params = _in_params("si", ids)
    found = {int(r[0]) for r in (await session.execute(
        text(f"SELECT id FROM items WHERE id IN ({placeholders})"), params)).fetchall()}
    missing = [i for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=422,
                            detail=f"{MSG_STAGE_REWARD_ITEM_NOT_FOUND}: id {', '.join(map(str, missing))}")


MSG_QUEST_TITLE_NOT_FOUND = "Титул за задание не найден"
MSG_STAGE_TITLE_NOT_FOUND = "Титул концовки не найден"


async def title_names(session: AsyncSession, title_ids, *, on_error=None) -> Optional[Dict[int, str]]:
    """FEAT-233: {id_title: name} of the given titles (character-service `titles`, shared DB). Missing ids are absent.
    Player reads never fail on it: a SQL error is logged and returns `on_error` (default None → callers treat it
    as «no names»)."""
    ids = sorted({t for t in title_ids or [] if isinstance(t, int) and not isinstance(t, bool) and t > 0})
    if not ids:
        return {}
    placeholders, params = _in_params("ti", ids)
    try:
        rows = (await session.execute(
            text(f"SELECT id_title, name FROM titles WHERE id_title IN ({placeholders})"), params)).fetchall()
    except SQLAlchemyError:
        logger.exception("FEAT-233: title names read failed")
        return on_error
    return {int(r[0]): r[1] for r in rows}


async def validate_quest_titles(session: AsyncSession, quest_title_id: Optional[int], stages: Optional[List[dict]],
                                known: Optional[set] = None) -> None:
    """FEAT-233: the quest title and every ending title exist in `titles`. 422 with a Russian message.
    `known` — ids already stored on this quest (an unchanged reference to a since-deleted title is tolerated so the
    quest stays editable; «Требует внимания» reports it)."""
    known = {int(k) for k in known or set() if k is not None}
    quest_id_ = int(quest_title_id) if quest_title_id is not None and int(quest_title_id) not in known else None
    stage_ids = sorted({int(st["reward_title_id"]) for st in stages or []
                        if st.get("is_ending") and st.get("reward_title_id") is not None}
                       - known)
    wanted = ({quest_id_} if quest_id_ is not None else set()) | set(stage_ids)
    if not wanted:
        return
    placeholders, params = _in_params("vt", sorted(wanted))
    found = {int(r[0]) for r in (await session.execute(
        text(f"SELECT id_title FROM titles WHERE id_title IN ({placeholders})"), params)).fetchall()}
    if quest_id_ is not None and quest_id_ not in found:
        raise HTTPException(status_code=422, detail=MSG_QUEST_TITLE_NOT_FOUND)
    missing = [i for i in stage_ids if i not in found]
    if missing:
        raise HTTPException(status_code=422, detail=f"{MSG_STAGE_TITLE_NOT_FOUND}: id {', '.join(map(str, missing))}")


async def load_quest_stages(session: AsyncSession, quest_id: int) -> List["models.QuestStage"]:
    return list((await session.execute(
        select(models.QuestStage).where(models.QuestStage.quest_id == quest_id)
        .order_by(models.QuestStage.sort_order, models.QuestStage.id)
    )).scalars().all())


def stage_wanted_fields(stage) -> dict:
    """FEAT-271: the three «розыск за концовку» columns of a stored stage (admin read / write payload)."""
    return {"wanted_region_id": getattr(stage, "wanted_region_id", None),
            "wanted_country_id": getattr(stage, "wanted_country_id", None),
            "wanted_points": getattr(stage, "wanted_points", None)}


MSG_WANTED_REGION_NOT_FOUND = "Край розыска не найден"
MSG_WANTED_COUNTRY_NOT_FOUND = "Страна розыска не найдена"


async def validate_stage_wanted(session: AsyncSession, stages: Optional[List[dict]]) -> None:
    """FEAT-271: the region / country of every ending's «розыск» exists (422 with a Russian message)."""
    regions = sorted({int(st["wanted_region_id"]) for st in stages or []
                      if st.get("is_ending") and st.get("wanted_points") is not None and st.get("wanted_region_id")})
    countries = sorted({int(st["wanted_country_id"]) for st in stages or []
                        if st.get("is_ending") and st.get("wanted_points") is not None
                        and st.get("wanted_country_id") and not st.get("wanted_region_id")})
    for table, ids, message in (("Regions", regions, MSG_WANTED_REGION_NOT_FOUND),
                                ("Countries", countries, MSG_WANTED_COUNTRY_NOT_FOUND)):
        if not ids:
            continue
        placeholders, params = _in_params("vw", ids)
        found = {int(r[0]) for r in (await session.execute(
            text(f"SELECT id FROM {table} WHERE id IN ({placeholders})"), params)).fetchall()}
        missing = [i for i in ids if i not in found]
        if missing:
            raise HTTPException(status_code=422, detail=f"{message}: id {', '.join(map(str, missing))}")


def _stages_as_payload(stages: List["models.QuestStage"]) -> List[dict]:
    """Stored stages (ordered) in the write-payload shape (PUT without `stages`)."""
    index_of = {s.id: i for i, s in enumerate(stages)}
    return [{
        "id": s.id, "title": s.title, "description": s.description, "sort_order": i,
        "is_ending": bool(s.is_ending),
        "next_stage_index": index_of.get(int(s.next_stage_id)) if s.next_stage_id is not None else None,
        "ending_title": s.ending_title, "reward_currency": s.reward_currency or 0,
        "reward_exp": s.reward_exp or 0, "reward_items": parse_reward_items(s.reward_items),
        "fail_conditions": _fail_list(s.fail_conditions),  # FEAT-221
        "reward_reputation": s.reward_reputation, "reward_fame": s.reward_fame,  # FEAT-227
        "reward_shadow": s.reward_shadow,  # FEAT-228
        "reward_title_id": s.reward_title_id,  # FEAT-233
        "npc_fates": npc_fates.normalize_rules(getattr(s, "npc_fates", None)) or None,  # FEAT-252
        **stage_wanted_fields(s),  # FEAT-271
    } for i, s in enumerate(stages)]


def match_stage_ids(existing: List["models.QuestStage"], payload: List[dict]) -> Dict[int, "models.QuestStage"]:
    """payload index -> the existing stage it updates (by id; an id of another quest / a repeated id = new)."""
    by_id = {s.id: s for s in existing}
    matched: Dict[int, models.QuestStage] = {}
    for idx, p in enumerate(payload):
        sid = p.get("id")
        if sid is not None and sid in by_id and by_id[sid] not in matched.values():
            matched[idx] = by_id[sid]
    return matched


async def sync_quest_stages(session: AsyncSession, quest_id: int, existing: List["models.QuestStage"],
                            payload: List[dict]) -> List["models.QuestStage"]:
    """Insert / update the payload stages (diff by id; stored sort_order = final rank), resolve
    `next_stage_index` to ids. Returns the stages in PAYLOAD order. Removed stages are NOT deleted here
    (the caller re-points / deletes their objectives first, then calls `delete_quest_stages`)."""
    matched = match_stage_ids(existing, payload)
    rank = {i: k for k, i in enumerate(stage_order(payload))}
    rows: List[models.QuestStage] = []
    for idx, p in enumerate(payload):
        stage = matched.get(idx)
        if stage is None:
            stage = models.QuestStage(quest_id=quest_id)
            session.add(stage)
        stage.title = p["title"]
        stage.description = p.get("description")
        stage.sort_order = rank[idx]
        stage.is_ending = bool(p.get("is_ending"))
        stage.ending_title = p.get("ending_title") if p.get("is_ending") else None
        stage.reward_currency = p.get("reward_currency") or 0
        stage.reward_exp = p.get("reward_exp") or 0
        stage.reward_items = _option_items(p.get("reward_items"))
        stage.fail_conditions = p.get("fail_conditions") or None  # FEAT-221
        # FEAT-227: ending only (the schema refuses them elsewhere)
        stage.reward_reputation = p.get("reward_reputation") if p.get("is_ending") else None
        stage.reward_fame = p.get("reward_fame") if p.get("is_ending") else None
        stage.reward_shadow = p.get("reward_shadow") if p.get("is_ending") else None  # FEAT-228
        stage.reward_title_id = p.get("reward_title_id") if p.get("is_ending") else None  # FEAT-233
        # FEAT-252: ending only (the schema refuses them elsewhere)
        stage.npc_fates = npc_fates.rules_for_storage(p.get("npc_fates")) if p.get("is_ending") else None
        # FEAT-271: ending only (the schema refuses them elsewhere); no points = no wanted at all
        wanted = p.get("is_ending") and p.get("wanted_points") is not None
        stage.wanted_points = p.get("wanted_points") if wanted else None
        stage.wanted_region_id = p.get("wanted_region_id") if wanted else None
        stage.wanted_country_id = p.get("wanted_country_id") if wanted and not p.get("wanted_region_id") else None
        rows.append(stage)
    await session.flush()
    for idx, p in enumerate(payload):
        nsi = p.get("next_stage_index")
        rows[idx].next_stage_id = rows[nsi].id if nsi is not None and 0 <= nsi < len(rows) else None
    await session.flush()
    return rows


async def delete_quest_stages(session: AsyncSession, stages: List["models.QuestStage"]) -> None:
    for stage in stages:
        await session.delete(stage)
    if stages:
        await session.flush()


# --- dialogue references (option conditions / branch effects) -------------------------------------------
async def dialogue_quest_references(session: AsyncSession, active_only: bool = False) -> List[dict]:
    """Every dialogue option that carries conditions or a branch effect:
    [{option_text, tree_id, tree_title, tree_active, npc_name, conditions: [..], effect: {..} | None}]."""
    sql = """
        SELECT o.text, o.conditions, o.quest_effect, t.id, t.title, t.is_active, c.name, t.npc_id
        FROM dialogue_options o
        JOIN dialogue_nodes n ON n.id = o.node_id
        JOIN dialogue_trees t ON t.id = n.tree_id
        LEFT JOIN characters c ON c.id = t.npc_id
        WHERE (o.conditions IS NOT NULL OR o.quest_effect IS NOT NULL)
    """
    if active_only:
        sql += " AND t.is_active = 1"
    refs: List[dict] = []
    for r in (await session.execute(text(sql + " ORDER BY t.id, o.id"))).fetchall():
        conditions = _parse_json(r[1])
        effect = _parse_json(r[2])
        conditions = [c for c in conditions if isinstance(c, dict)] if isinstance(conditions, list) else []
        effect = effect if isinstance(effect, dict) and effect.get("quest_id") is not None else None
        if not conditions and effect is None:
            continue
        refs.append({"option_text": r[0], "tree_id": int(r[3]), "tree_title": r[4], "tree_active": bool(r[5]),
                     "npc_name": r[6] or DIALOGUE_NPC_FALLBACK_NAME, "npc_id": r[7],
                     "conditions": conditions, "effect": effect})
    return refs


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def ref_quest_ids(ref: dict) -> set:
    ids = {_int_or_none(c.get("quest_id")) for c in ref["conditions"]}
    if ref["effect"] is not None:
        ids.add(_int_or_none(ref["effect"].get("quest_id")))
    ids.discard(None)
    return ids


def ref_stage_ids(ref: dict, quest_id: int) -> set:
    """Stage ids of `quest_id` a reference points at (conditions quest_stage / quest_ending, effect to / from)."""
    out = set()
    for c in ref["conditions"]:
        if _int_or_none(c.get("quest_id")) == int(quest_id) and c.get("stage_id") is not None:
            out.add(_int_or_none(c.get("stage_id")))
    effect = ref["effect"]
    if effect is not None and _int_or_none(effect.get("quest_id")) == int(quest_id):
        out.add(_int_or_none(effect.get("to_stage_id")))
        out.update(_int_or_none(s) for s in effect.get("from_stage_ids") or [])
    out.discard(None)
    return out


async def guard_stage_deletion(session: AsyncSession, quest_id: int, removed: List["models.QuestStage"]) -> None:
    """409 when a stage about to be deleted is referenced by a dialogue condition / effect."""
    if not removed:
        return
    titles = {s.id: s.title for s in removed}
    for ref in await dialogue_quest_references(session):
        hit = ref_stage_ids(ref, quest_id) & set(titles)
        if hit:
            raise HTTPException(status_code=409, detail=MSG_STAGE_IN_DIALOGUE.format(
                stage=titles[min(hit)], tree=ref["tree_title"], npc=ref["npc_name"]))


async def guard_quest_deletion(session: AsyncSession, quest_id: int) -> None:
    """409 when a dialogue condition / effect references the quest."""
    for ref in await dialogue_quest_references(session):
        if int(quest_id) in ref_quest_ids(ref):
            raise HTTPException(status_code=409, detail=MSG_QUEST_IN_DIALOGUE.format(
                tree=ref["tree_title"], npc=ref["npc_name"]))


# --- FEAT-221: fail conditions / time limits / party quests (admin side) ---------------------------------
MSG_FAIL_FINAL_WITH_COOLDOWN = "Выберите: откат или окончательный провал"
MSG_PARTY_COLLECT = "В групповом задании вместо «Собрать предмет» используйте «Доставить предмет НПС»"
MSG_FAIL_NPC_NOT_FOUND = "НПС не найден"
MSG_QUEST_IN_FAIL_CONDITIONS = "Квест используется в условиях провала задания «{quest}»"
MSG_STAGE_IN_FAIL_CONDITIONS = "Этап «{stage}» используется в условиях провала задания «{quest}»"
WARN_FAIL_NPC_GONE = "Условие провала: НПС удалён — условие не сработает"
WARN_FAIL_NPC_DEAD = "Условие провала: НПС «{npc}» уже мёртв — задание провалится сразу после взятия"
WARN_FAIL_RIVAL_SELF = "Условие провала ссылается на само это задание"
WARN_FAIL_REF_GONE = "Условие провала ссылается на удалённое задание, этап или предмет — условие не сработает"


def _fail_422(loc: list, message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=[{"loc": ["body"] + loc, "msg": message, "type": "value_error"}])


async def _validate_condition_refs(session: AsyncSession, cond: dict, loc: list) -> None:
    """The quest / stage / item / region / NPC a fail condition names exist (shape: schema). 422 at `loc`."""
    if cond.get("quest_id") is not None and not await _row_exists(
            session, "SELECT id FROM quests WHERE id = :id", {"id": cond["quest_id"]}):
        raise _fail_422(loc, MSG_COND_QUEST_NOT_FOUND)
    if cond.get("stage_id") is not None:
        stage = await _stage_row(session, cond["stage_id"])
        if stage is None or stage[0] != int(cond["quest_id"]):
            raise _fail_422(loc, MSG_COND_STAGE_NOT_OF_QUEST)
        if cond["kind"] in ("quest_ending", "world_quest_ending") and not stage[1]:
            raise _fail_422(loc, MSG_COND_STAGE_NOT_ENDING.format(stage=stage[2]))
    if cond.get("item_id") is not None and not await _row_exists(
            session, "SELECT id FROM items WHERE id = :id", {"id": cond["item_id"]}):
        raise _fail_422(loc, MSG_COND_ITEM_NOT_FOUND)
    if cond.get("region_id") is not None and not await _row_exists(
            session, "SELECT id FROM Regions WHERE id = :id", {"id": cond["region_id"]}):
        raise _fail_422(loc, MSG_COND_REGION_NOT_FOUND)
    if cond.get("npc_id") is not None and not await _row_exists(
            session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": cond["npc_id"]}):
        raise _fail_422(loc, MSG_FAIL_NPC_NOT_FOUND)
    if cond.get("mob_template_id") is not None and not await _row_exists(  # FEAT-227
            session, "SELECT id FROM mob_templates WHERE id = :id", {"id": cond["mob_template_id"]}):
        raise _fail_422(loc, MSG_COND_MOB_NOT_FOUND)
    character_error = await _character_condition_ref_error(session, cond)  # FEAT-251
    if character_error:
        raise _fail_422(loc, character_error)


async def validate_take_conditions(session: AsyncSession, conditions: Optional[List[dict]]) -> None:
    """FEAT-227: references of a quest's take conditions (payload shapes). 422 at `take_conditions.k`."""
    for k, cond in enumerate(conditions or []):
        await _validate_condition_refs(session, cond, ["take_conditions", k])


async def guard_take_condition_references(session: AsyncSession, quest_id: int,
                                          removed_stages: Optional[List["models.QuestStage"]] = None) -> None:
    """FEAT-227: 409 when ANOTHER quest's take conditions name this quest (`removed_stages` None = the quest is
    being deleted) or one of its stages about to be deleted (same rule as the fail conditions)."""
    if removed_stages is not None and not removed_stages:
        return
    removed_titles = {int(st.id): st.title for st in removed_stages or []}
    rows = (await session.execute(text(
        "SELECT id, title, take_conditions FROM quests WHERE take_conditions IS NOT NULL AND id <> :q ORDER BY id"),
        {"q": int(quest_id)})).fetchall()
    for owner_id, owner_title, raw in rows:
        conds = _parse_json(raw)
        for c in conds if isinstance(conds, list) else []:
            if not isinstance(c, dict) or _int_or_none(c.get("quest_id")) != int(quest_id):
                continue
            if removed_stages is None:
                raise HTTPException(status_code=409, detail=MSG_QUEST_IN_TAKE_CONDITIONS.format(quest=owner_title))
            sid = _int_or_none(c.get("stage_id"))
            if sid in removed_titles:
                raise HTTPException(status_code=409, detail=MSG_STAGE_IN_TAKE_CONDITIONS.format(
                    stage=removed_titles[sid], quest=owner_title))


async def validate_fail_conditions(session: AsyncSession, quest_conditions: Optional[List[dict]],
                                   stages: Optional[List[dict]]) -> None:
    """FEAT-221 §3.7: references of the quest-level and the stage-level fail conditions (payload shapes)."""
    for k, cond in enumerate(quest_conditions or []):
        await _validate_condition_refs(session, cond, ["fail_conditions", k])
    for i, st in enumerate(stages or []):
        for k, cond in enumerate(st.get("fail_conditions") or []):
            await _validate_condition_refs(session, cond, ["stages", i, "fail_conditions", k])


def validate_fail_settings(fail_is_final: bool, retry_cooldown_minutes: Optional[int]) -> None:
    """FEAT-221 §3.1.2: a final failure and a retake cooldown exclude each other."""
    if fail_is_final and (retry_cooldown_minutes or 0) > 0:
        raise _fail_422(["retry_cooldown_minutes"], MSG_FAIL_FINAL_WITH_COOLDOWN)


def validate_party_objectives(is_party: bool, objectives: List[dict], from_payload: bool = True) -> None:
    """FEAT-221 §3.4.3 / decision 15: no `collect` objective in a party quest (the bag is per character)."""
    if not is_party:
        return
    for j, obj in enumerate(objectives):
        if obj.get("objective_type") in LIVE_OBJECTIVE_TYPES:
            if from_payload:
                raise _objective_422(j, "objective_type", MSG_PARTY_COLLECT)
            raise HTTPException(status_code=422, detail=MSG_PARTY_COLLECT)


async def fail_condition_sets(session: AsyncSession, quest_ids=None) -> Dict[int, List[Tuple[Optional[str], List[dict]]]]:
    """{quest_id: [(stage title | None for the quest level, [condition records])]} of quests that carry fail
    conditions (all quests when `quest_ids` is None). Two queries."""
    ids = None if quest_ids is None else sorted({int(q) for q in quest_ids})
    if ids == []:
        return {}
    where_q, where_s, params = "", "", {}
    if ids is not None:
        placeholders, params = _in_params("fq", ids)
        where_q = f" AND id IN ({placeholders})"
        where_s = f" AND quest_id IN ({placeholders})"
    out: Dict[int, List[Tuple[Optional[str], List[dict]]]] = {}
    for r in (await session.execute(text(
            f"SELECT id, fail_conditions FROM quests WHERE fail_conditions IS NOT NULL{where_q}"), params)).fetchall():
        conds = _parse_json(r[1])
        if isinstance(conds, list) and conds:
            out.setdefault(int(r[0]), []).append((None, [c for c in conds if isinstance(c, dict)]))
    for r in (await session.execute(text(
            f"SELECT quest_id, title, fail_conditions FROM quest_stages "
            f"WHERE fail_conditions IS NOT NULL{where_s} ORDER BY quest_id, sort_order, id"), params)).fetchall():
        conds = _parse_json(r[2])
        if isinstance(conds, list) and conds:
            out.setdefault(int(r[0]), []).append((r[1], [c for c in conds if isinstance(c, dict)]))
    return out


async def guard_fail_condition_references(session: AsyncSession, quest_id: int,
                                          removed_stages: Optional[List["models.QuestStage"]] = None) -> None:
    """409 when ANOTHER quest's fail conditions name this quest (`removed_stages` None = the quest is being
    deleted) or one of its stages about to be deleted. The quest's own conditions are skipped (they are being
    rewritten by the same save; a dangling self-reference is only a warning and never fires)."""
    if removed_stages is not None and not removed_stages:
        return
    removed_ids = {int(s.id) for s in removed_stages or []}
    removed_titles = {int(s.id): s.title for s in removed_stages or []}
    sets = await fail_condition_sets(session)
    owners = [qid for qid in sets if qid != int(quest_id)]
    if not owners:
        return
    placeholders, params = _in_params("fo", sorted(owners))
    titles = {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, title FROM quests WHERE id IN ({placeholders})"), params)).fetchall()}
    for owner in sorted(owners):
        for stage_title, conds in sets[owner]:
            for c in conds:
                if _int_or_none(c.get("quest_id")) != int(quest_id):
                    continue
                if removed_stages is None:
                    raise HTTPException(status_code=409, detail=MSG_QUEST_IN_FAIL_CONDITIONS.format(
                        quest=titles.get(owner, "")))
                sid = _int_or_none(c.get("stage_id"))
                if sid in removed_ids:
                    raise HTTPException(status_code=409, detail=MSG_STAGE_IN_FAIL_CONDITIONS.format(
                        stage=removed_titles[sid], quest=titles.get(owner, "")))


async def fail_condition_warnings(session: AsyncSession, quest_ids) -> Dict[int, List[str]]:
    """FEAT-221 admin hints: a fail-condition NPC deleted / already dead, a rival quest = the quest itself, a
    referenced quest / stage / item that no longer exists (such conditions never fire)."""
    sets = await fail_condition_sets(session, quest_ids)
    if not sets:
        return {}
    npc_ids, quest_refs, stage_refs, item_refs = set(), set(), set(), set()
    for entries in sets.values():
        for _title, conds in entries:
            for c in conds:
                npc_ids.add(_int_or_none(c.get("npc_id")))
                quest_refs.add(_int_or_none(c.get("quest_id")))
                stage_refs.add(_int_or_none(c.get("stage_id")))
                item_refs.add(_int_or_none(c.get("item_id")))
    for ids in (npc_ids, quest_refs, stage_refs, item_refs):
        ids.discard(None)

    async def _rows(sql: str, ids: set, prefix: str) -> dict:
        if not ids:
            return {}
        placeholders, params = _in_params(prefix, sorted(ids))
        return {int(r[0]): r for r in (await session.execute(text(sql.format(ph=placeholders)), params)).fetchall()}

    npcs = await _rows("SELECT id, name, npc_status FROM characters WHERE is_npc = 1 AND id IN ({ph})", npc_ids, "fn")
    quests_found = await _rows("SELECT id FROM quests WHERE id IN ({ph})", quest_refs, "fqr")
    stages_found = await _rows("SELECT id, quest_id FROM quest_stages WHERE id IN ({ph})", stage_refs, "fs")
    items_found = await _rows("SELECT id FROM items WHERE id IN ({ph})", item_refs, "fi")
    out: Dict[int, List[str]] = {}
    for qid, entries in sets.items():
        warnings: List[str] = []
        for _title, conds in entries:
            for c in conds:
                nid, rq = _int_or_none(c.get("npc_id")), _int_or_none(c.get("quest_id"))
                sid, iid = _int_or_none(c.get("stage_id")), _int_or_none(c.get("item_id"))
                if c.get("kind") == quest_requirements.REQ_NPC_DEAD and nid is not None:
                    npc = npcs.get(nid)
                    if npc is None:
                        warnings.append(WARN_FAIL_NPC_GONE)
                    elif npc[2] == quest_requirements.NPC_STATUS_DEAD and not c.get("not"):
                        warnings.append(WARN_FAIL_NPC_DEAD.format(npc=npc[1]))
                if rq is not None and rq == qid:
                    warnings.append(WARN_FAIL_RIVAL_SELF)
                if ((rq is not None and rq not in quests_found)
                        or (sid is not None and (sid not in stages_found or int(stages_found[sid][1]) != rq))
                        or (iid is not None and iid not in items_found)):
                    warnings.append(WARN_FAIL_REF_GONE)
        if warnings:
            out[qid] = list(dict.fromkeys(warnings))
    return out


async def quest_stage_warnings(session: AsyncSession, quest_ids) -> Dict[int, List[str]]:
    """FEAT-220 admin hints for staged quests: a fork no active dialogue leads out of, an unreachable stage,
    dialogue references to a deleted stage / to an ending that is no longer one. Stageless quests: no query
    beyond the stage graph."""
    graphs = await quest_stages.stage_graphs(session, quest_ids)
    if not graphs:
        return {}
    refs = await dialogue_quest_references(session)
    out: Dict[int, List[str]] = {}
    for qid, graph in graphs.items():
        warnings: List[str] = []
        effects = [r["effect"] for r in refs
                   if r["tree_active"] and r["effect"] is not None and _int_or_none(r["effect"].get("quest_id")) == qid]
        for stage in graph.stages:
            if not stage.is_fork:
                continue
            leaves = any(_int_or_none(e.get("to_stage_id")) != stage.id
                         and (not e.get("from_stage_ids")
                              or stage.id in {_int_or_none(s) for s in e.get("from_stage_ids")})
                         for e in effects)
            if not leaves:
                warnings.append(WARN_FORK_WITHOUT_DIALOGUE.format(stage=stage.title))
        reachable = {graph.first.id}
        queue = [graph.first] + [graph.by_id[t] for t in
                                 {_int_or_none(e.get("to_stage_id")) for e in effects} if t in graph.by_id]
        reachable.update(s.id for s in queue)
        while queue:
            stage = queue.pop()
            if stage.is_ending or stage.is_fork:
                continue
            nxt = graph.next_of(stage)
            if nxt is not None and nxt.id not in reachable:
                reachable.add(nxt.id)
                queue.append(nxt)
        for stage in graph.stages:
            if stage.id not in reachable:
                warnings.append(WARN_STAGE_UNREACHABLE.format(stage=stage.title))
        for ref in refs:
            stage_refs = ref_stage_ids(ref, qid)
            if any(sid not in graph.by_id for sid in stage_refs):
                warnings.append(WARN_DIALOGUE_STAGE_GONE.format(tree=ref["tree_title"], npc=ref["npc_name"]))
            for c in ref["conditions"]:
                if c.get("kind") == "quest_ending" and _int_or_none(c.get("quest_id")) == qid:
                    stage = graph.by_id.get(_int_or_none(c.get("stage_id")))
                    if stage is not None and not stage.is_ending:
                        warnings.append(WARN_DIALOGUE_ENDING_NOT_ENDING.format(
                            tree=ref["tree_title"], npc=ref["npc_name"], stage=stage.title))
        if warnings:
            out[qid] = list(dict.fromkeys(warnings))
    return out


async def quest_stages_view(session: AsyncSession, quest_id: int) -> List[dict]:
    """QuestStageRead-shaped dicts (ordered), bonus items enriched."""
    stages = await load_quest_stages(session, quest_id)
    if not stages:
        return []
    parsed = {s.id: parse_reward_items(s.reward_items) for s in stages}
    infos = await get_item_infos(session, [it["item_id"] for items in parsed.values() for it in items])
    index_of = {s.id: i for i, s in enumerate(stages)}
    return [{
        "id": s.id, "title": s.title, "description": s.description, "sort_order": s.sort_order or 0,
        "is_ending": bool(s.is_ending), "next_stage_id": s.next_stage_id,
        "next_stage_index": index_of.get(int(s.next_stage_id)) if s.next_stage_id is not None else None,
        "ending_title": s.ending_title, "reward_currency": s.reward_currency or 0,
        "reward_exp": s.reward_exp or 0, "reward_items": _enrich_reward_list(parsed[s.id], infos),
        "fail_conditions": _fail_list(s.fail_conditions),  # FEAT-221
        "reward_reputation": s.reward_reputation, "reward_fame": s.reward_fame,  # FEAT-227
        "reward_shadow": s.reward_shadow,  # FEAT-228
        "reward_title_id": s.reward_title_id,  # FEAT-233
        "npc_fates": npc_fates.normalize_rules(s.npc_fates) or None,  # FEAT-252
        **stage_wanted_fields(s),  # FEAT-271
    } for s in stages]


def _fail_list(raw) -> Optional[List[dict]]:
    """FEAT-221: stored fail conditions -> list of records (None when empty / malformed)."""
    conds = _parse_json(raw)
    conds = [c for c in conds if isinstance(c, dict)] if isinstance(conds, list) else []
    return conds or None


async def quest_stage_counts(session: AsyncSession, quest_ids) -> Dict[int, int]:
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("sc", ids)
    rows = (await session.execute(
        text(f"SELECT quest_id, COUNT(*) FROM quest_stages WHERE quest_id IN ({placeholders}) GROUP BY quest_id"),
        params)).fetchall()
    return {int(r[0]): int(r[1]) for r in rows}


# -------------------------------
#   FEAT-222: quest sources (NPC / board), notice look, boards (admin side)
# -------------------------------
MSG_SOURCE_NPC_REQUIRED = "Укажите жителя, который выдаёт задание"
MSG_SOURCE_NPC_NOT_FOUND = "Житель, выдающий задание, не найден"
MSG_SOURCE_BOARD_REQUIRED = "Укажите доску объявлений"
MSG_SOURCE_BOARD_NOT_FOUND = "Доска объявлений не найдена"
MSG_SOURCE_NPC_NO_BOARD = "У задания жителя не бывает доски — выберите источник «доска»"
MSG_CUSTOMER_ONLY_BOARD = "Заказчик указывается только у задания с доски"
MSG_CUSTOMER_NPC_NOT_FOUND = "Житель-заказчик не найден"
# FEAT-223 D13: «у доски» is allowed for every source and needs an effective turn-in board (the legacy constant
# name of FEAT-222 is kept as an alias)
MSG_TURN_IN_BOARD_REQUIRED = "Выберите доску для сдачи"
MSG_TURN_IN_BOARD_ONLY_BOARD = MSG_TURN_IN_BOARD_REQUIRED
MSG_TURN_IN_BOARD_NOT_FOUND = "Доска для сдачи не найдена"
MSG_TURN_IN_BOARD_NEEDS_NPC = "Для задания без жителя-источника укажите НПС для сдачи"
MSG_DELIVER_NEEDS_TARGET = "Для задания без жителя-источника укажите получателя доставки"
# FEAT-223 D1 / D2 / D8: item and place sources
MSG_SOURCE_UNKNOWN = "Источник: npc, board, item, place или personal"
MSG_SOURCE_ITEMS_REQUIRED = "Выберите хотя бы один предмет"
MSG_SOURCE_ITEM_NOT_FOUND = "Предмет #{item_id} не найден"
MSG_SOURCE_ITEM_TAKEN = "Предмет «{item}» уже открывает задание «{quest}»"
MSG_SOURCE_PLACE_REQUIRED = "Выберите локацию находки"
MSG_SOURCE_PLACE_NOT_FOUND = "Локация находки не найдена"
MSG_DISCOVERY_TEXT_REQUIRED = "Опишите, что замечает персонаж"
WARN_ITEMS_NONE = "Не привязан ни один предмет — задание никому не попадётся"
WARN_ITEM_DELETED = "Предмет #{item_id} удалён"
WARN_ITEM_NO_TEXT = "У предмета «{item}» нет текста для чтения — при чтении покажется описание"
WARN_PLACE_DELETED = "Локация находки удалена — задание никому не попадётся"
WARN_TURN_IN_BOARD_GONE = "Доска сдачи удалена / выключена — взятые сдаются из журнала"
WARN_HIDDEN_PLACE_IN_CHAIN = "Скрытая находка в цепочке: о ней не придёт «Доступно новое задание»"
MSG_BOARD_NOT_FOUND_ADMIN = "Доска не найдена"
MSG_BOARD_LOCATION_NOT_FOUND = "Локация не найдена"
WARN_BOARD_DELETED = "Доска удалена — задание без источника, игрокам не видно"
WARN_BOARD_INACTIVE = "Доска выключена — задание не видно игрокам"
WARN_BOARD_INACTIVE_TURN_IN = "Доска выключена — взятые задания сдаются из журнала"
WARN_TURN_IN_NPC_MISSING = "Сдача у НПС: не выбран НПС для сдачи"
WARN_GIVE_QUEST_ON_BOARD = ("Выдаётся в диалоге жителя — после переноса на доску действие «выдать задание» "
                            "не сработает")
WARN_GIVE_QUEST_NOT_NPC = ("Выдаётся в диалоге жителя — у задания другой источник, действие «выдать задание» "
                           "не сработает")
DELIVER_OBJECTIVE_TYPE = "deliver"
KILL_MOB_OBJECTIVE_TYPE = "kill_mob"


def default_notice_style(main_objective_type: Optional[str], main_target_id: Optional[int]) -> str:
    """D3: 'wanted' when the main objective is «убить конкретного моба», else 'plain'."""
    if main_objective_type == KILL_MOB_OBJECTIVE_TYPE and main_target_id is not None:
        return schemas.QUEST_NOTICE_WANTED
    return schemas.QUEST_NOTICE_PLAIN


async def main_objectives(session: AsyncSession, quest_ids) -> Dict[int, Tuple[str, Optional[int]]]:
    """D3: {quest_id: (objective_type, target_id)} of the MAIN objective — the first objective (sort_order, id)
    of the first stage (sort_order, id), or of the whole stageless quest. Quests without one are absent.
    Two queries for any number of quests."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("mo", ids)
    first_stage: Dict[int, Tuple[int, int]] = {}
    for qid, sid, order in (await session.execute(
            text(f"SELECT quest_id, id, sort_order FROM quest_stages WHERE quest_id IN ({placeholders})"),
            params)).fetchall():
        key = (int(order or 0), int(sid))
        if int(qid) not in first_stage or key < first_stage[int(qid)]:
            first_stage[int(qid)] = key
    best: Dict[int, Tuple[Tuple[int, int], str, Optional[int]]] = {}
    for qid, oid, otype, target, order, stage_id in (await session.execute(
            text(f"SELECT quest_id, id, objective_type, target_id, sort_order, stage_id FROM quest_objectives "
                 f"WHERE quest_id IN ({placeholders})"), params)).fetchall():
        qid = int(qid)
        stage = first_stage.get(qid)
        if stage is not None and (stage_id is None or int(stage_id) != stage[1]):
            continue
        key = (int(order or 0), int(oid))
        if qid not in best or key < best[qid][0]:
            best[qid] = (key, otype, int(target) if target is not None else None)
    return {qid: (v[1], v[2]) for qid, v in best.items()}


async def effective_notice_styles(session: AsyncSession, quests) -> Dict[int, str]:
    """D3: {quest_id: style} — the stored `notice_style`, else the read-time default."""
    quests = list(quests)
    auto = [q.id for q in quests if not getattr(q, "notice_style", None)]
    mains = await main_objectives(session, auto) if auto else {}
    out: Dict[int, str] = {}
    for q in quests:
        style = getattr(q, "notice_style", None)
        if not style:
            style = default_notice_style(*mains.get(int(q.id), (None, None)))
        out[int(q.id)] = style
    return out


async def board_rows(session: AsyncSession, board_ids) -> Dict[int, dict]:
    """{board_id: {id, name, location_id, location_name, is_active}} (one query; a missing id = deleted)."""
    ids = sorted({int(b) for b in board_ids if b})
    if not ids:
        return {}
    placeholders, params = _in_params("bd", ids)
    rows = (await session.execute(
        text(f"SELECT b.id, b.name, b.location_id, l.name, b.is_active FROM quest_boards b "
             f"LEFT JOIN Locations l ON l.id = b.location_id WHERE b.id IN ({placeholders})"), params,
    )).fetchall()
    return {int(r[0]): {"id": int(r[0]), "name": r[1], "location_id": int(r[2]) if r[2] is not None else None,
                        "location_name": r[3], "is_active": bool(r[4])} for r in rows}


def _source_400(message: str) -> HTTPException:
    return HTTPException(status_code=400, detail=message)


EFFECTIVE_TURN_IN_BOARD_SQL = (
    "COALESCE(q.turn_in_board_id, CASE WHEN q.source_type = 'board' THEN q.board_id END)")


def effective_turn_in_board_id(quest) -> Optional[int]:
    """FEAT-223 D13: the board a quest is turned in at with turn_in_mode 'board' — `turn_in_board_id`, else a
    board quest's own board (FEAT-222). Works on ORM quests and on row refs (a ref without `source_type` keeps
    the FEAT-222 reading: `board_id` is only ever set on board quests)."""
    turn_in_board = getattr(quest, "turn_in_board_id", None)
    if turn_in_board:
        return int(turn_in_board)
    source = getattr(quest, "source_type", None)
    if source is not None and source != schemas.QUEST_SOURCE_BOARD:
        return None
    board = getattr(quest, "board_id", None)
    return int(board) if board else None


async def row_anchor_location(session: AsyncSession, character_quest_id, quest=None) -> Optional[int]:
    """FEAT-223 D15: `character_quests.anchor_location_id` of a row (None = none / unknown row). With `quest`
    given, read only when that quest's anchor depends on it (item quest turned in from the journal)."""
    if character_quest_id is None:
        return None
    if quest is not None and not quest_anchor.item_needs_row_anchor(quest_anchor.anchor_ref(quest)):
        return None
    value = (await session.execute(
        text("SELECT anchor_location_id FROM character_quests WHERE id = :id"),
        {"id": int(character_quest_id)})).scalar()
    return int(value) if value is not None else None


async def location_names(session: AsyncSession, location_ids) -> Dict[int, Optional[str]]:
    ids = sorted({int(i) for i in location_ids if i})
    if not ids:
        return {}
    placeholders, params = _in_params("ln", ids)
    return {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, name FROM Locations WHERE id IN ({placeholders})"), params)).fetchall()}


async def source_item_links(session: AsyncSession, quest_ids) -> Dict[int, List[int]]:
    """FEAT-223 D2: {quest_id: [item_id]} of item-source links (ordered by link id)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("si", ids)
    out: Dict[int, List[int]] = {}
    for qid, item_id in (await session.execute(
            text(f"SELECT quest_id, item_id FROM quest_source_items WHERE quest_id IN ({placeholders}) "
                 f"ORDER BY id"), params)).fetchall():
        out.setdefault(int(qid), []).append(int(item_id))
    return out


async def item_rows(session: AsyncSession, item_ids) -> Dict[int, dict]:
    """FEAT-223: {item_id: {name, image, has_read_text}} from the shared `items` table (inventory-owned;
    FEAT-225: `read_pages` JSON = inventory migration 040, deployed together with locations 071). A missing id =
    deleted."""
    ids = sorted({int(i) for i in item_ids if i})
    if not ids:
        return {}
    placeholders, params = _in_params("it", ids)
    rows = (await session.execute(
        text(f"SELECT id, name, image, read_pages FROM items WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): {"name": r[1], "image": r[2], "has_read_text": bool(parse_read_pages(r[3]))} for r in rows}


def parse_read_pages(raw) -> List[dict]:
    """FEAT-225 D4: `items.read_pages` read defensively — [{title, text}] with a non-blank text (non-list / bad
    entries skipped, title / text clipped to the D2 limits, at most READ_PAGES_MAX pages)."""
    value = _parse_json(raw)
    if not isinstance(value, list):
        return []
    pages: List[dict] = []
    for entry in value:
        if not isinstance(entry, dict):
            continue
        body = entry.get("text")
        body = body.strip() if isinstance(body, str) else ""
        if not body:
            continue
        title = entry.get("title")
        title = title.strip()[:schemas.READ_PAGE_TITLE_MAX] if isinstance(title, str) else ""
        pages.append({"title": title or None, "text": body[:schemas.READ_PAGE_TEXT_MAX]})
        if len(pages) >= schemas.READ_PAGES_MAX:
            break
    return pages


async def validate_source_items(session: AsyncSession, quest_id: Optional[int], item_ids: List[int]) -> None:
    """FEAT-223 D2: every item exists and is not linked to ANOTHER quest. 400."""
    if not item_ids:
        raise _source_400(MSG_SOURCE_ITEMS_REQUIRED)
    placeholders, params = _in_params("vi", item_ids)
    found = {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, name FROM items WHERE id IN ({placeholders})"), params)).fetchall()}
    for item_id in item_ids:
        if item_id not in found:
            raise _source_400(MSG_SOURCE_ITEM_NOT_FOUND.format(item_id=item_id))
    taken = (await session.execute(
        text(f"SELECT l.item_id, q.title FROM quest_source_items l JOIN quests q ON q.id = l.quest_id "
             f"WHERE l.item_id IN ({placeholders}) AND l.quest_id <> :own ORDER BY l.id"),
        {**params, "own": int(quest_id) if quest_id is not None else 0})).first()
    if taken is not None:
        raise _source_400(MSG_SOURCE_ITEM_TAKEN.format(item=found.get(int(taken[0])) or f"#{taken[0]}",
                                                       quest=taken[1]))


async def replace_source_items(session: AsyncSession, quest_id: int, item_ids: List[int]) -> None:
    """FEAT-223 D2: the quest's item links = `item_ids` (delete + insert, no commit)."""
    await session.execute(text("DELETE FROM quest_source_items WHERE quest_id = :q"), {"q": int(quest_id)})
    await session.flush()
    for item_id in item_ids:
        session.add(models.QuestSourceItem(quest_id=int(quest_id), item_id=int(item_id)))
    await session.flush()


async def validate_quest_source(
    session: AsyncSession, *, source_type: str, npc_id: Optional[int], board_id: Optional[int],
    customer_npc_id: Optional[int], turn_in_mode: str, turn_in_npc_id: Optional[int],
    objectives: List[dict], check_npc: bool, check_board: bool,
    turn_in_board_id: Optional[int] = None, check_turn_in_board: bool = False,
    place_location_id: Optional[int] = None, discovery_text: Optional[str] = None, check_place: bool = False,
) -> None:
    """FEAT-222 D1 / D2 / D6 / D13 + FEAT-223 D1 / D8 / D13 / D14 on the state the quest will END UP in (create
    payload or merged PUT). 400. Explicit 4-way branch on the source — no `else = board`.

    `check_npc` / `check_board` / `check_place` = the giver NPC / the board / the place location is new (created
    / moved) — only then its existence is checked (a stored quest whose NPC / board / location was deleted stays
    editable as it is). `check_turn_in_board` = `turn_in_board_id` is new. `objectives` = [{objective_type,
    target_npc_id}] as they will end up. Item links are validated separately (`validate_source_items`)."""
    async def _check_turn_in_board() -> None:
        # D13: «у доски» for every source — needs an effective board (turn_in_board_id, else a board quest's own;
        # an orphaned board quest — board deleted — stays editable as it is)
        if turn_in_mode != schemas.QUEST_TURN_IN_BOARD:
            return
        own_board = board_id if source_type == schemas.QUEST_SOURCE_BOARD else None
        if turn_in_board_id is None and own_board is None and (
                source_type != schemas.QUEST_SOURCE_BOARD or check_board):
            raise _source_400(MSG_TURN_IN_BOARD_REQUIRED)
        if turn_in_board_id is not None and check_turn_in_board and not await _row_exists(
                session, "SELECT id FROM quest_boards WHERE id = :id", {"id": turn_in_board_id}):
            raise _source_400(MSG_TURN_IN_BOARD_NOT_FOUND)

    if source_type == schemas.QUEST_SOURCE_NPC:
        if npc_id is None:
            raise _source_400(MSG_SOURCE_NPC_REQUIRED)
        if check_npc and not await _row_exists(
                session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": npc_id}):
            raise _source_400(MSG_SOURCE_NPC_NOT_FOUND)
        await _check_turn_in_board()
        return
    if source_type == schemas.QUEST_SOURCE_BOARD:
        if board_id is None and check_board:
            raise _source_400(MSG_SOURCE_BOARD_REQUIRED)
        if board_id is not None and check_board and not await _row_exists(
                session, "SELECT id FROM quest_boards WHERE id = :id", {"id": board_id}):
            raise _source_400(MSG_SOURCE_BOARD_NOT_FOUND)
        if customer_npc_id is not None and not await _row_exists(
                session, "SELECT id FROM characters WHERE id = :id AND is_npc = 1", {"id": customer_npc_id}):
            raise _source_400(MSG_CUSTOMER_NPC_NOT_FOUND)
    elif source_type == schemas.QUEST_SOURCE_PLACE:
        if place_location_id is None and check_place:
            raise _source_400(MSG_SOURCE_PLACE_REQUIRED)
        if place_location_id is not None and check_place and not await _row_exists(
                session, "SELECT id FROM Locations WHERE id = :id", {"id": place_location_id}):
            raise _source_400(MSG_SOURCE_PLACE_NOT_FOUND)
        if not (discovery_text or "").strip():
            raise _source_400(MSG_DISCOVERY_TEXT_REQUIRED)
    elif source_type not in (schemas.QUEST_SOURCE_ITEM, schemas.QUEST_SOURCE_PERSONAL):
        # FEAT-224 D1: a personal quest has nothing source-specific — only the giver-less tail below
        raise _source_400(MSG_SOURCE_UNKNOWN)
    await _check_turn_in_board()
    # every giver-less source (board / item / place / personal): NPC turn-in names its NPC, deliveries name the recipient
    if turn_in_mode == schemas.QUEST_TURN_IN_NPC and turn_in_npc_id is None:
        raise _source_400(MSG_TURN_IN_BOARD_NEEDS_NPC)
    for obj in objectives:
        if obj.get("objective_type") == DELIVER_OBJECTIVE_TYPE and obj.get("target_npc_id") is None:
            raise _source_400(MSG_DELIVER_NEEDS_TARGET)


def _check_npc_source_payload(data: dict) -> None:
    """D1 / D2: an NPC quest carries no board and no customer (explicit values in the payload = 400)."""
    if data.get("board_id") is not None:
        raise _source_400(MSG_SOURCE_NPC_NO_BOARD)
    if data.get("customer_text") or data.get("customer_npc_id") is not None:
        raise _source_400(MSG_CUSTOMER_ONLY_BOARD)


async def quest_source_warnings(session: AsyncSession, quests,
                                prereqs: Optional[Dict[int, List[int]]] = None) -> Dict[int, List[str]]:
    """FEAT-222 admin hints of board quests: board deleted / switched off (+ turn-in fallback), NPC turn-in
    without an NPC (defensive), a `give_quest` dialogue action that no longer works after the move (D10).
    FEAT-223 D17: item quests (no / deleted items, item without read text), place quests (location deleted, a
    hidden «находка» in a chain), a turn-in board (`turn_in_board_id`) deleted / switched off — any source."""
    def _source(q) -> str:
        return getattr(q, "source_type", None) or schemas.QUEST_SOURCE_NPC

    checked = [q for q in quests if _source(q) != schemas.QUEST_SOURCE_NPC or getattr(q, "turn_in_board_id", None)]
    if not checked:
        return {}
    prereqs = prereqs or {}
    boards = await board_rows(session, [q.board_id for q in checked if q.board_id]
                              + [q.turn_in_board_id for q in checked if getattr(q, "turn_in_board_id", None)])
    item_quests = [q for q in checked if _source(q) == schemas.QUEST_SOURCE_ITEM]
    links = await source_item_links(session, [q.id for q in item_quests]) if item_quests else {}
    items = await item_rows(session, [i for ids in links.values() for i in ids]) if links else {}
    given_in_dialogue = set()
    if any(_source(q) != schemas.QUEST_SOURCE_NPC for q in checked):
        for (raw,) in (await session.execute(
                text("SELECT action_data FROM dialogue_nodes WHERE action_type = 'give_quest'"))).fetchall():
            data = _parse_json(raw)
            if isinstance(data, dict) and _int_or_none(data.get("quest_id")) is not None:
                given_in_dialogue.add(_int_or_none(data.get("quest_id")))
    out: Dict[int, List[str]] = {}
    for q in checked:
        qid = int(q.id)
        source = _source(q)
        if source == schemas.QUEST_SOURCE_BOARD:
            board = boards.get(int(q.board_id)) if q.board_id else None
            if board is None:
                out.setdefault(qid, []).append(WARN_BOARD_DELETED)
            elif not board["is_active"]:
                out.setdefault(qid, []).append(
                    WARN_BOARD_INACTIVE_TURN_IN
                    if q.turn_in_mode == schemas.QUEST_TURN_IN_BOARD and not getattr(q, "turn_in_board_id", None)
                    else WARN_BOARD_INACTIVE)
        elif source == schemas.QUEST_SOURCE_ITEM:
            linked = links.get(qid, [])
            if not linked:
                out.setdefault(qid, []).append(WARN_ITEMS_NONE)
            for item_id in linked:
                item = items.get(item_id)
                if item is None:
                    out.setdefault(qid, []).append(WARN_ITEM_DELETED.format(item_id=item_id))
                elif not item["has_read_text"]:
                    out.setdefault(qid, []).append(WARN_ITEM_NO_TEXT.format(item=item["name"] or f"#{item_id}"))
        elif source == schemas.QUEST_SOURCE_PLACE:
            if not getattr(q, "place_location_id", None):
                out.setdefault(qid, []).append(WARN_PLACE_DELETED)
            if getattr(q, "discovery_hidden_until_met", True) is not False and prereqs.get(qid):
                out.setdefault(qid, []).append(WARN_HIDDEN_PLACE_IN_CHAIN)
        turn_in_board = getattr(q, "turn_in_board_id", None)
        if q.turn_in_mode == schemas.QUEST_TURN_IN_BOARD and turn_in_board:
            board = boards.get(int(turn_in_board))
            if board is None or not board["is_active"]:
                out.setdefault(qid, []).append(WARN_TURN_IN_BOARD_GONE)
        if source != schemas.QUEST_SOURCE_NPC:
            if q.turn_in_mode == schemas.QUEST_TURN_IN_NPC and not q.turn_in_npc_id:
                out.setdefault(qid, []).append(WARN_TURN_IN_NPC_MISSING)
            if qid in given_in_dialogue:
                out.setdefault(qid, []).append(
                    WARN_GIVE_QUEST_ON_BOARD if source == schemas.QUEST_SOURCE_BOARD else WARN_GIVE_QUEST_NOT_NPC)
    return out


# --- boards (admin CRUD, D4 / D12) ------------------------------------------------------------------------
async def _validate_board_fields(session: AsyncSession, data: dict) -> None:
    """D4: faction + rank (as quests, FEAT-205) and the references of the access conditions. 422."""
    await validate_quest_faction_fields(session, data.get("faction_id"), data.get("min_faction_rank_id"), None)
    for k, cond in enumerate(data.get("access_conditions") or []):
        await _validate_condition_refs(session, cond, ["access_conditions", k])


async def _board_counts(session: AsyncSession, board_ids) -> Dict[int, Tuple[int, int]]:
    """{board_id: (quests, active quests)}."""
    ids = sorted({int(b) for b in board_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("bc", ids)
    rows = (await session.execute(
        text(f"SELECT board_id, COUNT(*), SUM(CASE WHEN is_active = 1 THEN 1 ELSE 0 END) FROM quests "
             f"WHERE board_id IN ({placeholders}) GROUP BY board_id"), params)).fetchall()
    return {int(r[0]): (int(r[1] or 0), int(r[2] or 0)) for r in rows}


def _board_admin_dict(board: "models.QuestBoard", counts: Tuple[int, int]) -> dict:
    conditions = _parse_json(board.access_conditions)
    conditions = [c for c in conditions if isinstance(c, dict)] if isinstance(conditions, list) else []
    return {
        "id": board.id, "location_id": board.location_id, "name": board.name, "description": board.description,
        "is_active": bool(board.is_active),
        "access_conditions": conditions or None,
        "faction_id": board.faction_id, "min_faction_rank_id": board.min_faction_rank_id,
        "sort_order": board.sort_order or 0, "created_at": board.created_at,
        "quests_count": counts[0], "active_quests_count": counts[1],
    }


async def list_location_boards_admin(session: AsyncSession, location_id: int) -> List[dict]:
    """Every board of the location (inactive included), ordered (sort_order, id)."""
    boards = (await session.execute(
        select(models.QuestBoard).where(models.QuestBoard.location_id == location_id)
        .order_by(models.QuestBoard.sort_order, models.QuestBoard.id))).scalars().all()
    counts = await _board_counts(session, [b.id for b in boards])
    return [_board_admin_dict(b, counts.get(int(b.id), (0, 0))) for b in boards]


async def board_admin_view(session: AsyncSession, board: "models.QuestBoard") -> dict:
    counts = await _board_counts(session, [board.id])
    return _board_admin_dict(board, counts.get(int(board.id), (0, 0)))


async def create_board(session: AsyncSession, location_id: int, data: dict) -> "models.QuestBoard":
    if not await _row_exists(session, "SELECT id FROM Locations WHERE id = :id", {"id": location_id}):
        raise HTTPException(status_code=404, detail=MSG_BOARD_LOCATION_NOT_FOUND)
    await _validate_board_fields(session, data)
    board = models.QuestBoard(
        location_id=location_id, name=data["name"], description=data.get("description"),
        is_active=True if data.get("is_active") is None else bool(data["is_active"]),
        access_conditions=data.get("access_conditions") or None,
        faction_id=data.get("faction_id"), min_faction_rank_id=data.get("min_faction_rank_id"),
        sort_order=data.get("sort_order") or 0,
    )
    session.add(board)
    await session.commit()
    await session.refresh(board)
    return board


async def get_board(session: AsyncSession, board_id: int) -> Optional["models.QuestBoard"]:
    return (await session.execute(
        select(models.QuestBoard).where(models.QuestBoard.id == board_id))).scalars().first()


async def update_board(session: AsyncSession, board_id: int, data: dict) -> "models.QuestBoard":
    """Partial update: absent = unchanged; nullable fields cleared by an explicit null. Faction fields are
    validated as they will end up."""
    board = await get_board(session, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail=MSG_BOARD_NOT_FOUND_ADMIN)
    merged = {
        "faction_id": data["faction_id"] if "faction_id" in data else board.faction_id,
        "min_faction_rank_id": data["min_faction_rank_id"] if "min_faction_rank_id" in data
        else board.min_faction_rank_id,
        "access_conditions": data.get("access_conditions") if "access_conditions" in data else None,
    }
    await _validate_board_fields(session, merged)
    if data.get("name") is not None:
        board.name = data["name"]
    if "description" in data:
        board.description = data["description"]
    if data.get("is_active") is not None:
        board.is_active = bool(data["is_active"])
    if "access_conditions" in data:
        board.access_conditions = data["access_conditions"] or None
    if "faction_id" in data:
        board.faction_id = data["faction_id"]
    if "min_faction_rank_id" in data:
        board.min_faction_rank_id = data["min_faction_rank_id"]
    if data.get("sort_order") is not None:
        board.sort_order = data["sort_order"]
    await session.commit()
    await session.refresh(board)
    return board


async def delete_board(session: AsyncSession, board_id: int) -> int:
    """D12: detach the board's quests (they stay, `board_id` NULL = «без источника»), then delete the board.
    Returns the number of detached quests. 404 for an unknown board."""
    board = await get_board(session, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail=MSG_BOARD_NOT_FOUND_ADMIN)
    detached = (await session.execute(
        text("UPDATE quests SET board_id = NULL WHERE board_id = :id"), {"id": board_id})).rowcount or 0
    # FEAT-223 D13: quests turned in at this board fall back to the journal (FK SET NULL on MySQL as well)
    await session.execute(
        text("UPDATE quests SET turn_in_board_id = NULL WHERE turn_in_board_id = :id"), {"id": board_id})
    await quest_pools.delete_source(session, quest_pools.SOURCE_BOARD, board_id)  # FEAT-230
    await session.delete(board)
    await session.commit()
    return int(detached)


async def quest_admin_warnings(session: AsyncSession, quests, prereqs: Dict[int, List[int]]) -> Dict[int, List[str]]:
    """FEAT-219 §3.2: admin hints per quest — turn-in NPC deleted / dead / not placed, inactive previous quest."""
    out: Dict[int, List[str]] = {}
    # FEAT-222: a board quest has no giver — an NPC turn-in without `turn_in_npc_id` is a source warning, never
    # int(None)
    npc_mode = [q for q in quests if q.turn_in_mode == schemas.QUEST_TURN_IN_NPC and (q.turn_in_npc_id or q.npc_id)]
    states = await npc_turn_in_states(session, [q.turn_in_npc_id or q.npc_id for q in npc_mode])
    for q in npc_mode:
        warning = turn_in_npc_warning(states.get(int(q.turn_in_npc_id or q.npc_id)))
        if warning:
            out.setdefault(int(q.id), []).append(warning)
    for qid, source_warnings in (await quest_source_warnings(session, quests, prereqs)).items():
        out.setdefault(qid, []).extend(source_warnings)
    required = sorted({r for reqs in prereqs.values() for r in reqs})
    if required:
        placeholders, params = _in_params("rq", required)
        inactive = {int(r[0]): r[1] for r in (await session.execute(
            text(f"SELECT id, title FROM quests WHERE id IN ({placeholders}) AND is_active = 0"), params,
        )).fetchall()}
        for qid, reqs in prereqs.items():
            for req in reqs:
                if req in inactive:
                    out.setdefault(int(qid), []).append(
                        f"Предыдущий квест «{inactive[req]}» выключен — цепочка недоступна")
    # FEAT-221: fail-condition hints (NPC deleted / already dead, rival = itself, dangling references)
    for qid, fail_warnings in (await fail_condition_warnings(session, [q.id for q in quests])).items():
        out.setdefault(int(qid), []).extend(fail_warnings)
    # FEAT-225 D13: a riddle without a question (fine when the book / note / dialogue asks it)
    for qid in await riddles_without_question(session, [q.id for q in quests]):
        out.setdefault(int(qid), []).append(WARN_RIDDLE_NO_QUESTION)
    # FEAT-229: issued items without a stolen version / gone
    for qid, issue_warnings in (await quest_courier.issue_warnings(session, quests)).items():
        out.setdefault(int(qid), []).extend(issue_warnings)
    # FEAT-253: escorted NPC dead / already at the destination / a functional role that travels with him
    for qid, escort_warnings in (await quest_escort.admin_warnings(session, [q.id for q in quests])).items():
        out.setdefault(int(qid), []).extend(escort_warnings)
    return out


WARN_RIDDLE_NO_QUESTION = "Загадка без текста вопроса — убедитесь, что вопрос есть в записке, книге или диалоге"


async def riddles_without_question(session: AsyncSession, quest_ids) -> List[int]:
    """FEAT-225: ids of the quests (among `quest_ids`) with a riddle objective whose params have no question
    (one warning per quest)."""
    ids = sorted({int(q) for q in quest_ids if q})
    if not ids:
        return []
    placeholders, params = _in_params("rq", ids)
    rows = (await session.execute(
        text(f"SELECT quest_id, params FROM quest_objectives WHERE quest_id IN ({placeholders}) "
             f"AND objective_type = :riddle ORDER BY quest_id, id"),
        {**params, "riddle": schemas.QUEST_OBJECTIVE_RIDDLE})).fetchall()
    out: List[int] = []
    for qid, raw in rows:
        parsed = _parse_json(raw)
        question = parsed.get("question") if isinstance(parsed, dict) else None
        if not (isinstance(question, str) and question.strip()) and int(qid) not in out:
            out.append(int(qid))
    return out


async def assignment_counts(session: AsyncSession, quest_ids) -> Dict[int, Tuple[int, int]]:
    """FEAT-224: {quest_id: (open offers, every assignment row)} (one query; absent = (0, 0))."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("ac", ids)
    return {int(r[0]): (int(r[1] or 0), int(r[2] or 0)) for r in (await session.execute(
        text(f"SELECT quest_id, SUM(CASE WHEN status = 'offered' THEN 1 ELSE 0 END), COUNT(*) "
             f"FROM quest_assignments WHERE quest_id IN ({placeholders}) GROUP BY quest_id"), params)).fetchall()}


async def quest_admin_view(session: AsyncSession, quest: Quest) -> dict:
    """FEAT-219: QuestRead-shaped dict — the quest + prerequisites, reward options, warnings."""
    prereqs = await quest_prerequisite_map(session, [quest.id])
    options = await reward_options_by_quest(session, [quest.id])
    warnings = await quest_admin_warnings(session, [quest], prereqs)
    stage_warnings = await quest_stage_warnings(session, [quest.id])  # FEAT-220
    data = {c.name: getattr(quest, c.name) for c in Quest.__table__.columns}
    # FEAT-222: the board's name + the effective note look of a board quest (stored or the read-time default)
    boards = await board_rows(session, [quest.board_id, getattr(quest, "turn_in_board_id", None)])
    board = boards.get(int(quest.board_id)) if quest.board_id else None
    # FEAT-223 D17: linked items, the place, the turn-in board
    source_items = []
    if quest.source_type == schemas.QUEST_SOURCE_ITEM:
        linked = (await source_item_links(session, [quest.id])).get(int(quest.id), [])
        infos = await item_rows(session, linked)
        source_items = [{"item_id": i, "name": (infos.get(i) or {}).get("name"),
                         "image": (infos.get(i) or {}).get("image"),
                         "has_read_text": bool((infos.get(i) or {}).get("has_read_text")), "exists": i in infos}
                        for i in linked]
    place_id = getattr(quest, "place_location_id", None)
    turn_in_board = boards.get(int(quest.turn_in_board_id)) if getattr(quest, "turn_in_board_id", None) else None
    offers_count, assigned_count = (await assignment_counts(session, [quest.id])).get(int(quest.id), (0, 0))
    stages_view = await quest_stages_view(session, quest.id)
    import quest_letters  # FEAT-249 stage 3 (local: quest_letters imports crud)
    import quest_secrets  # FEAT-260 (local: imports crud)
    data.update(
        lead_letter_trigger=quest_letters.parse_trigger(getattr(quest, "lead_letter_trigger", None)),
        after_lead_quest_ids=(await quest_letters.after_lead_ids(session, [quest.id])).get(int(quest.id), []),
        # FEAT-252: quest-level fates (normalised) + editor hints of every fate rule
        npc_fates=npc_fates.normalize_rules(getattr(quest, "npc_fates", None)) or None,
        npc_fate_warnings=await npc_fates.rule_warnings(session, quest, stages_view),
        open_offers_count=offers_count,  # FEAT-224
        assignments_count=assigned_count,
        source_items=source_items,
        place_location_name=(await location_names(session, [place_id])).get(int(place_id)) if place_id else None,
        turn_in_board_name=turn_in_board["name"] if turn_in_board else None,
        board_name=board["name"] if board else None,
        effective_notice_style=(await effective_notice_styles(session, [quest]))[int(quest.id)]
        if quest.source_type == schemas.QUEST_SOURCE_BOARD else None,
        turn_in_mode=quest.turn_in_mode or schemas.QUEST_TURN_IN_JOURNAL,
        objectives=list(quest.objectives),
        prerequisite_quest_ids=prereqs.get(int(quest.id), []),
        reward_options=options.get(int(quest.id), []),
        stages=stages_view,
        fail_conditions=_fail_list(quest.fail_conditions),
        warnings=warnings.get(int(quest.id), []) + stage_warnings.get(int(quest.id), []),
        # FEAT-227
        is_world=bool(quest.is_world),
        world_state=(await quest_world.world_states(session, [quest.id])).get(int(quest.id))
        if quest.is_world else None,
        take_conditions=_fail_list(quest.take_conditions),
        issue_items=await quest_courier.admin_issue_view(session, getattr(quest, "issue_items", None)),  # FEAT-229
        **await quest_secrets.admin_view(session, quest),  # FEAT-260
    )
    return data


async def quest_admin_list_view(session: AsyncSession, quests) -> List[dict]:
    """FEAT-219: QuestListItem-shaped dicts with `warnings` (a constant number of queries)."""
    prereqs = await quest_prerequisite_map(session, [q.id for q in quests])
    warnings = await quest_admin_warnings(session, quests, prereqs)
    # FEAT-220: stage counts + stage / dialogue hints (the dialogue scan runs only if a quest has stages)
    counts = await quest_stage_counts(session, [q.id for q in quests])
    stage_warnings = await quest_stage_warnings(session, list(counts)) if counts else {}
    boards = await board_rows(session, [q.board_id for q in quests if getattr(q, "board_id", None)])  # FEAT-222
    # FEAT-223: item link counts, place names
    item_counts = {qid: len(ids) for qid, ids in (await source_item_links(
        session, [q.id for q in quests if getattr(q, "source_type", None) == schemas.QUEST_SOURCE_ITEM])).items()}
    places = await location_names(session, [getattr(q, "place_location_id", None) for q in quests])
    assigned = await assignment_counts(session, [q.id for q in quests])  # FEAT-224
    world = await quest_world.world_states(session, [q.id for q in quests if q.is_world])  # FEAT-227
    return [
        {"id": q.id, "npc_id": q.npc_id, "title": q.title, "quest_type": q.quest_type, "min_level": q.min_level,
         "is_active": q.is_active, "created_at": q.created_at,
         "warnings": warnings.get(int(q.id), []) + stage_warnings.get(int(q.id), []),
         "stages_count": counts.get(int(q.id), 0),
         "time_limit_minutes": q.time_limit_minutes, "is_party": bool(q.is_party),
         "source_type": getattr(q, "source_type", None) or schemas.QUEST_SOURCE_NPC,
         "board_id": getattr(q, "board_id", None),
         "board_name": (boards.get(int(q.board_id)) or {}).get("name") if getattr(q, "board_id", None) else None,
         "customer_text": getattr(q, "customer_text", None),
         "source_items_count": item_counts.get(int(q.id), 0),
         "place_location_id": getattr(q, "place_location_id", None),
         "place_location_name": places.get(int(q.place_location_id)) if getattr(q, "place_location_id", None)
         else None,
         "turn_in_board_id": getattr(q, "turn_in_board_id", None),
         "open_offers_count": assigned.get(int(q.id), (0, 0))[0],
         "assignments_count": assigned.get(int(q.id), (0, 0))[1],
         "is_world": bool(q.is_world), "world_state": world.get(int(q.id)),  # FEAT-227
         "pool_pinned": quest_pools.stored_flag(getattr(q, "pool_pinned", False))}  # FEAT-230
        for q in quests
    ]


async def get_regions_lookup(session: AsyncSession) -> List[dict]:
    """FEAT-219: [{id, name, country_id}] of all regions (admin region picker; FEAT-279: the recipe
    menu groups the cook's dishes country → region, the country comes from here)."""
    rows = (await session.execute(
        select(Region.id, Region.name, Region.country_id).order_by(Region.name, Region.id)
    )).all()
    return [{"id": r[0], "name": r[1], "country_id": r[2]} for r in rows]


async def create_quest(session: AsyncSession, data: dict) -> Quest:
    """Create a quest with objectives."""
    objectives_data = data.pop("objectives", [])
    prerequisite_ids = data.pop("prerequisite_quest_ids", None) or []
    reward_options = data.pop("reward_options", None) or []
    stages_payload = data.pop("stages", None) or []  # FEAT-220
    turn_in_mode = data.get("turn_in_mode") or schemas.QUEST_TURN_IN_JOURNAL
    # FEAT-227: known type, a world quest only of the standard type, take-condition references
    validate_quest_type(data.get("quest_type") or QUEST_TYPE_STANDARD)
    validate_world_flag(bool(data.get("is_world")), data.get("quest_type") or QUEST_TYPE_STANDARD)
    await validate_take_conditions(session, data.get("take_conditions"))
    await validate_quest_faction_fields(
        session, data.get("faction_id"), data.get("min_faction_rank_id"), data.get("faction_points_rewards"))
    await validate_quest_objective_targets(session, objectives_data)
    await validate_quest_prerequisites(session, None, prerequisite_ids)
    await validate_quest_turn_in(session, turn_in_mode, data.get("turn_in_npc_id"))
    await validate_reward_option_items(session, reward_options)
    if stages_payload:
        validate_stage_plan(stages_payload, objectives_data)
        await validate_stage_reward_items(session, stages_payload)
    await validate_quest_titles(session, data.get("reward_title_id"), stages_payload)  # FEAT-233
    await validate_stage_wanted(session, stages_payload)  # FEAT-271
    await npc_fates.validate_rules(session, data.get("npc_fates"), stages_payload)  # FEAT-252
    # FEAT-221: final failure vs cooldown, no `collect` in a party quest, fail-condition references
    validate_fail_settings(bool(data.get("fail_is_final")), data.get("retry_cooldown_minutes"))
    validate_party_objectives(bool(data.get("is_party")), objectives_data)
    await validate_fail_conditions(session, data.get("fail_conditions"), stages_payload)
    # FEAT-229: issued items — anti-farm rules (party / world / final / cooldown) and item references
    issue_items = quest_courier.normalize_issue_items(data.get("issue_items"))
    await quest_courier.validate_courier(
        session, issue_items, quest_type=data.get("quest_type") or QUEST_TYPE_STANDARD,
        fail_is_final=bool(data.get("fail_is_final")), retry_cooldown_minutes=data.get("retry_cooldown_minutes"),
        is_party=bool(data.get("is_party")), is_world=bool(data.get("is_world")))
    # FEAT-222 D1 / D2 / D6 / D13 + FEAT-223 D1 / D2 / D8 / D13: the source (NPC giver, board, item, place) and
    # what depends on it — explicit 4-way, the other sources' fields forced off
    source_type = data.get("source_type") or schemas.QUEST_SOURCE_NPC
    npc_id = board_id = customer_text = customer_npc_id = place_location_id = discovery_text = None
    source_item_ids: List[int] = []
    if source_type == schemas.QUEST_SOURCE_NPC:
        _check_npc_source_payload(data)
        npc_id = data.get("npc_id")
    elif source_type == schemas.QUEST_SOURCE_BOARD:
        board_id = data.get("board_id")
        customer_text, customer_npc_id = data.get("customer_text"), data.get("customer_npc_id")
    elif source_type == schemas.QUEST_SOURCE_ITEM:
        source_item_ids = list(dict.fromkeys(int(i) for i in data.get("source_item_ids") or []))
        await validate_source_items(session, None, source_item_ids)
    elif source_type == schemas.QUEST_SOURCE_PLACE:
        place_location_id, discovery_text = data.get("place_location_id"), data.get("discovery_text")
    # FEAT-224 D1: a personal quest keeps nothing of the other sources (every source field stays NULL)
    is_personal = source_type == schemas.QUEST_SOURCE_PERSONAL
    keeps_note_look = source_type not in (schemas.QUEST_SOURCE_ITEM, schemas.QUEST_SOURCE_PLACE,
                                          schemas.QUEST_SOURCE_PERSONAL)  # note look kept
    turn_in_board_id = data.get("turn_in_board_id") if turn_in_mode == schemas.QUEST_TURN_IN_BOARD else None
    await validate_quest_source(
        session, source_type=source_type, npc_id=npc_id, board_id=board_id, customer_npc_id=customer_npc_id,
        turn_in_mode=turn_in_mode, turn_in_npc_id=data.get("turn_in_npc_id"), objectives=objectives_data,
        check_npc=True, check_board=True, turn_in_board_id=turn_in_board_id, check_turn_in_board=True,
        place_location_id=place_location_id, discovery_text=discovery_text, check_place=True)
    quest = Quest(
        npc_id=npc_id,
        source_type=source_type,
        board_id=board_id,
        customer_text=customer_text,
        customer_npc_id=customer_npc_id,
        notice_style=(data.get("notice_style") or None) if keeps_note_look else None,
        seal_color=(data.get("seal_color") or None) if keeps_note_look else None,
        # FEAT-223
        consume_source_item=True if is_personal or data.get("consume_source_item") is None
        else bool(data["consume_source_item"]),
        place_location_id=place_location_id,
        discovery_text=discovery_text,
        discovery_hidden_until_met=True if is_personal or data.get("discovery_hidden_until_met") is None
        else bool(data["discovery_hidden_until_met"]),
        turn_in_board_id=turn_in_board_id,
        title=data["title"],
        description=data.get("description"),
        quest_type=data.get("quest_type", "standard"),
        min_level=data.get("min_level", 1),
        reward_currency=data.get("reward_currency", 0),
        reward_exp=data.get("reward_exp", 0),
        reward_items=data.get("reward_items"),
        is_active=data.get("is_active", True),
        reputation_reward=data.get("reputation_reward"),
        min_reputation_tier=data.get("min_reputation_tier"),
        min_fame_tier=data.get("min_fame_tier"),
        fame_reward=data.get("fame_reward"),
        shadow_reward=data.get("shadow_reward"),  # FEAT-228
        reward_title_id=data.get("reward_title_id"),  # FEAT-233
        issue_items=issue_items,  # FEAT-229
        fail_reputation_penalty=data.get("fail_reputation_penalty"),
        fail_shadow_penalty=data.get("fail_shadow_penalty"),
        faction_id=data.get("faction_id"),
        min_faction_rank_id=data.get("min_faction_rank_id"),
        faction_points_rewards=data.get("faction_points_rewards") or None,
        turn_in_mode=turn_in_mode,
        turn_in_npc_id=data.get("turn_in_npc_id"),
        time_limit_minutes=data.get("time_limit_minutes"),
        retry_cooldown_minutes=data.get("retry_cooldown_minutes"),
        fail_is_final=bool(data.get("fail_is_final")),
        fail_conditions=data.get("fail_conditions") or None,
        is_party=bool(data.get("is_party")),
        is_world=bool(data.get("is_world")),  # FEAT-227
        take_conditions=data.get("take_conditions") or None,
        pool_pinned=bool(data.get("pool_pinned")),  # FEAT-230
        hide_source_hint=bool(data.get("hide_source_hint")),  # FEAT-245
        show_stages=not data.get("is_world") if data.get("show_stages") is None
        else bool(data["show_stages"]),  # FEAT-258
        npc_fates=npc_fates.rules_for_storage(data.get("npc_fates")),  # FEAT-252
    )
    session.add(quest)
    await session.flush()
    if quest.is_world:
        await quest_world.ensure_state(session, quest.id)
    import quest_letters  # FEAT-249 stage 3 (local: quest_letters imports crud)
    await quest_letters.apply_lead_content(session, quest, data)

    # FEAT-220: stages first (ids), then every objective gets the id of its stage
    stage_rows = await sync_quest_stages(session, quest.id, [], stages_payload) if stages_payload else []
    for obj_data in objectives_data:
        si = obj_data.get("stage_index")
        objective = QuestObjective(
            quest_id=quest.id,
            description=obj_data["description"],
            objective_type=obj_data["objective_type"],
            target_id=obj_data.get("target_id"),
            target_npc_id=obj_data.get("target_npc_id"),
            target_count=obj_data.get("target_count", 1),
            sort_order=obj_data.get("sort_order", 0),
            params=obj_data.get("params"),
            stage_id=stage_rows[si].id if stage_rows and si is not None else None,
        )
        session.add(objective)
    if prerequisite_ids:
        await set_quest_prerequisites(session, quest.id, prerequisite_ids)
    if reward_options:
        await sync_quest_reward_options(session, quest.id, reward_options)
    if source_item_ids:  # FEAT-223 D2
        await replace_source_items(session, quest.id, source_item_ids)
    if data.get("npc_secrets"):  # FEAT-260: needs the saved objectives
        import quest_secrets  # local: imports crud
        await quest_secrets.apply(session, quest, data["npc_secrets"])

    await session.commit()
    await session.refresh(quest)

    # Eagerly load objectives
    result = await session.execute(
        select(Quest)
        .options(selectinload(Quest.objectives))
        .where(Quest.id == quest.id)
    )
    return result.scalars().first()


QUEST_SOURCE_FILTER_NONE = "none"  # FEAT-222 admin list filter: board quests without a board
QUEST_SOURCE_FILTERS = schemas.QUEST_SOURCES + (QUEST_SOURCE_FILTER_NONE,)


async def get_quests_admin(
    session: AsyncSession,
    npc_id: Optional[int] = None,
    quest_type: Optional[str] = None,
    board_id: Optional[int] = None,
    source: Optional[str] = None,
    item_id: Optional[int] = None,
    place_location_id: Optional[int] = None,
) -> List[Quest]:
    """List all quests with optional filters. FEAT-222: `board_id`; `source` = npc | board | none (board quests
    whose board was deleted — «без источника»). FEAT-223 D17: `source` item | place; `none` also = an item quest
    without any linked item / a place quest without a location; `item_id` = quests linked to the item;
    `place_location_id`."""
    linked = select(models.QuestSourceItem.quest_id)
    stmt = select(Quest).options(selectinload(Quest.objectives))
    if npc_id is not None:
        stmt = stmt.where(Quest.npc_id == npc_id)
    if board_id is not None:
        stmt = stmt.where(Quest.board_id == board_id)
    if item_id is not None:
        stmt = stmt.where(Quest.id.in_(linked.where(models.QuestSourceItem.item_id == item_id)))
    if place_location_id is not None:
        stmt = stmt.where(Quest.place_location_id == place_location_id)
    if source == QUEST_SOURCE_FILTER_NONE:
        stmt = stmt.where(or_(
            and_(Quest.source_type == schemas.QUEST_SOURCE_BOARD, Quest.board_id.is_(None)),
            and_(Quest.source_type == schemas.QUEST_SOURCE_ITEM, Quest.id.notin_(linked)),
            and_(Quest.source_type == schemas.QUEST_SOURCE_PLACE, Quest.place_location_id.is_(None)),
        ))
    elif source is not None:
        stmt = stmt.where(Quest.source_type == source)
    if quest_type is not None:
        stmt = stmt.where(Quest.quest_type == quest_type)
    stmt = stmt.order_by(Quest.id.asc())
    result = await session.execute(stmt)
    return result.scalars().all()


async def get_quest_by_id(session: AsyncSession, quest_id: int) -> Optional[Quest]:
    """Get a single quest with objectives."""
    result = await session.execute(
        select(Quest)
        .options(selectinload(Quest.objectives))
        .where(Quest.id == quest_id)
    )
    return result.scalars().first()


# progress rows of ACTIVE quests only — finished quests keep their history as it was
_ACTIVE_PROGRESS_OF_OBJECTIVE = (
    "objective_id = :oid AND character_quest_id IN "
    "(SELECT id FROM character_quests WHERE status = 'active')"
)


def _match_objectives(existing: List[QuestObjective], payload: List[dict]) -> Dict[int, QuestObjective]:
    """FEAT-218 R4: payload index -> existing objective it updates.

    By `id` (an id of another quest or a repeated id = a new objective). A legacy payload without any
    id (stale admin page) while the quest has objectives is matched pairwise in order by
    (objective_type, target_id) — never a blanket delete."""
    matched: Dict[int, QuestObjective] = {}
    if existing and all(p.get("id") is None for p in payload):
        free = list(existing)
        for idx, p in enumerate(payload):
            for obj in free:
                if obj.objective_type == p["objective_type"] and obj.target_id == p.get("target_id"):
                    matched[idx] = obj
                    free.remove(obj)
                    break
        return matched
    by_id = {obj.id: obj for obj in existing}
    used = set()
    for idx, p in enumerate(payload):
        oid = p.get("id")
        if oid is not None and oid in by_id and oid not in used:
            matched[idx] = by_id[oid]
            used.add(oid)
    return matched


async def _sync_quest_objectives(session: AsyncSession, quest: Quest, payload: List[dict]) -> None:
    """FEAT-218 R4: diff the objectives instead of delete + insert, so saving a quest keeps progress.

    * matched, goal changed (type / target / recipient NPC / params) -> that objective's active progress resets;
    * matched, only target_count changed -> count clamped, is_completed recomputed;
    * description / sort_order -> no progress change;
    * unmatched payload item -> new objective + a 0-progress row for every active holder;
    * existing objective missing from the payload -> deleted with its progress rows."""
    existing = sorted(quest.objectives, key=lambda o: (o.sort_order, o.id))
    matched = _match_objectives(existing, payload)
    kept_ids = {obj.id for obj in matched.values()}

    removed = [obj for obj in existing if obj.id not in kept_ids]
    if removed:
        await session.execute(
            delete(CharacterQuestProgress).where(
                CharacterQuestProgress.objective_id.in_([obj.id for obj in removed]))
        )
        for obj in removed:
            quest.objectives.remove(obj)  # delete-orphan

    added: List[QuestObjective] = []
    resets: List[int] = []
    clamps: List[Tuple[int, int]] = []
    for idx, p in enumerate(payload):
        obj = matched.get(idx)
        target_count = p.get("target_count", 1)
        if obj is None:
            obj = QuestObjective(
                quest_id=quest.id,
                description=p["description"],
                objective_type=p["objective_type"],
                target_id=p.get("target_id"),
                target_npc_id=p.get("target_npc_id"),
                target_count=target_count,
                sort_order=p.get("sort_order", 0),
                params=p.get("params"),
                stage_id=p.get("stage_id"),  # FEAT-220 (resolved by update_quest)
            )
            quest.objectives.append(obj)
            added.append(obj)
            continue
        # FEAT-219: a params change (location / region filter, min_chars, ...) is a goal change too.
        # FEAT-225 D13: not for a riddle that stays a riddle — new answers / question / limits keep a solved
        # riddle solved and the attempts spent
        riddle_kept = obj.objective_type == p["objective_type"] == schemas.QUEST_OBJECTIVE_RIDDLE
        goal_changed = (obj.objective_type != p["objective_type"]
                        or obj.target_id != p.get("target_id")
                        or obj.target_npc_id != p.get("target_npc_id")
                        or (not riddle_kept and (obj.params or None) != (p.get("params") or None)))
        if goal_changed:
            resets.append(obj.id)
        elif obj.target_count != target_count:
            clamps.append((obj.id, target_count))
        obj.description = p["description"]
        obj.objective_type = p["objective_type"]
        obj.target_id = p.get("target_id")
        obj.target_npc_id = p.get("target_npc_id")
        obj.target_count = target_count
        obj.sort_order = p.get("sort_order", 0)
        obj.params = p.get("params")
        # FEAT-220: moving an objective to another stage is not a goal change — progress is kept
        obj.stage_id = p.get("stage_id")

    await session.flush()

    for oid in resets:
        await session.execute(
            # FEAT-225: a goal change also restarts the riddle attempts
            text(f"UPDATE character_quest_progress SET is_completed = 0, current_count = 0, attempts_used = 0, "
                 f"last_attempt_at = NULL WHERE {_ACTIVE_PROGRESS_OF_OBJECTIVE}"),
            {"oid": oid},
        )
    for oid, target_count in clamps:
        # is_completed first (see SQL_ADVANCE_PROGRESS): it must see the old count
        await session.execute(
            text(f"""
                UPDATE character_quest_progress
                SET is_completed  = CASE WHEN current_count >= :t THEN 1 ELSE 0 END,
                    current_count = CASE WHEN current_count > :t THEN :t ELSE current_count END
                WHERE {_ACTIVE_PROGRESS_OF_OBJECTIVE}
            """),
            {"oid": oid, "t": target_count},
        )
    for obj in added:
        await session.execute(
            text("""
                INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, is_completed)
                SELECT id, :oid, 0, 0 FROM character_quests WHERE quest_id = :qid AND status = 'active'
            """),
            {"oid": obj.id, "qid": quest.id},
        )
    # FEAT-219 §3.5: a reset / new / raised objective can make a "ready" quest unfinished again — the
    # «можно сдать» push may fire once more when it is ready again
    if resets or clamps or added:
        await session.execute(
            text("UPDATE character_quests SET ready_notified_at = NULL "
                 "WHERE quest_id = :qid AND status = 'active' AND ready_notified_at IS NOT NULL"),
            {"qid": quest.id},
        )


async def update_quest(session: AsyncSession, quest_id: int, data: dict,
                       transitions_out: Optional[list] = None) -> Optional[Quest]:
    """Update a quest. Objectives (when given) are diffed by id — player progress survives (FEAT-218 R4).

    FEAT-220: `stages` (None = unchanged, [] = stageless) are diffed by id too; active holders are reconciled
    in the same transaction (§3.2.4) and their stage transitions appended to `transitions_out` (the caller
    notifies after the commit)."""
    result = await session.execute(
        select(Quest)
        .options(selectinload(Quest.objectives))
        .where(Quest.id == quest_id)
    )
    quest = result.scalars().first()
    if not quest:
        return None

    # FEAT-205: the faction fields are validated as they will end up (explicit null clears a field)
    if any(k in data for k in ("faction_id", "min_faction_rank_id", "faction_points_rewards")):
        await validate_quest_faction_fields(
            session,
            data["faction_id"] if "faction_id" in data else quest.faction_id,
            data["min_faction_rank_id"] if "min_faction_rank_id" in data else quest.min_faction_rank_id,
            data["faction_points_rewards"] if "faction_points_rewards" in data else quest.faction_points_rewards,
        )
    # FEAT-227: a known type (an unknown stored value sent back unchanged is tolerated), the world flag only
    # with the standard type (as the quest will end up), take-condition references
    if data.get("quest_type") is not None and data["quest_type"] != quest.quest_type:
        validate_quest_type(data["quest_type"])
    effective_type = data["quest_type"] if data.get("quest_type") is not None else quest.quest_type
    effective_world = bool(data["is_world"]) if data.get("is_world") is not None else bool(quest.is_world)
    validate_world_flag(effective_world, effective_type)
    if "take_conditions" in data:
        await validate_take_conditions(session, data.get("take_conditions"))
    # FEAT-205: a quest used as a faction entry / rank condition must stay non-repeatable
    if (data.get("quest_type") == QUEST_TYPE_REPEATABLE and quest.quest_type != QUEST_TYPE_REPEATABLE
            and await faction_read.quest_referenced(session, quest_id)):
        raise HTTPException(status_code=409, detail=faction_read.MSG_QUEST_IN_USE)
    objectives_payload = data.get("objectives")
    if objectives_payload is not None:
        await validate_quest_objective_targets(session, objectives_payload, quest_id)
    # FEAT-219: None / absent = unchanged; [] clears
    prerequisite_ids = data.get("prerequisite_quest_ids")
    if prerequisite_ids is not None:
        await validate_quest_prerequisites(session, quest_id, prerequisite_ids)
    reward_options = data.get("reward_options")
    if reward_options is not None:
        await validate_reward_option_items(session, reward_options)
    # turn-in validated as it will end up. Switching to journal drops a stored NPC unless one is sent.
    turn_in_mode = data.get("turn_in_mode") or quest.turn_in_mode or schemas.QUEST_TURN_IN_JOURNAL
    if "turn_in_npc_id" in data:
        turn_in_npc_id = data["turn_in_npc_id"]
    else:
        turn_in_npc_id = quest.turn_in_npc_id if turn_in_mode == schemas.QUEST_TURN_IN_NPC else None
    await validate_quest_turn_in(session, turn_in_mode, turn_in_npc_id)
    # FEAT-222 D1 / D2 / D6 / D11 / D13 + FEAT-223 D1 / D2 / D8 / D13 on the merged state (stored + patch);
    # moving between sources is a PUT. Explicit 4-way; switching away clears the old source's data.
    stored_source = quest.source_type or schemas.QUEST_SOURCE_NPC
    source_type = data.get("source_type") or stored_source
    npc_id = board_id = customer_text = customer_npc_id = place_location_id = discovery_text = None
    check_npc = check_board = check_place = False
    source_item_ids: Optional[List[int]] = None  # None = links unchanged
    if source_type == schemas.QUEST_SOURCE_NPC:
        _check_npc_source_payload(data)
        npc_id = data["npc_id"] if data.get("npc_id") is not None else quest.npc_id
        check_npc = stored_source != source_type or npc_id != quest.npc_id
    elif source_type == schemas.QUEST_SOURCE_BOARD:
        board_id = data["board_id"] if "board_id" in data else quest.board_id
        customer_text = data["customer_text"] if "customer_text" in data else quest.customer_text
        customer_npc_id = data["customer_npc_id"] if "customer_npc_id" in data else quest.customer_npc_id
        # a new / moved board must exist; an orphaned board quest (board deleted) stays editable as it is
        check_board = stored_source != source_type or board_id != quest.board_id
    elif source_type == schemas.QUEST_SOURCE_ITEM:
        if data.get("source_item_ids") is not None:
            source_item_ids = list(dict.fromkeys(int(i) for i in data["source_item_ids"]))
            await validate_source_items(session, quest_id, source_item_ids)
        elif stored_source != source_type:
            raise _source_400(MSG_SOURCE_ITEMS_REQUIRED)  # moving to «предмет» needs the items
    elif source_type == schemas.QUEST_SOURCE_PLACE:
        place_location_id = data["place_location_id"] if "place_location_id" in data else (
            quest.place_location_id if stored_source == source_type else None)
        discovery_text = data["discovery_text"] if "discovery_text" in data else (
            quest.discovery_text if stored_source == source_type else None)
        # a new / moved location must exist; a place quest whose location was deleted stays editable as it is
        check_place = stored_source != source_type or place_location_id != quest.place_location_id
    # FEAT-224 D1: `personal` — nothing source-specific; every source field above stays NULL
    if stored_source == schemas.QUEST_SOURCE_ITEM and source_type != schemas.QUEST_SOURCE_ITEM:
        source_item_ids = []  # switching away from «предмет» drops the links
    # D13: the turn-in board is stored only with turn-in mode 'board'
    if turn_in_mode == schemas.QUEST_TURN_IN_BOARD:
        turn_in_board_id = data["turn_in_board_id"] if "turn_in_board_id" in data else quest.turn_in_board_id
    else:
        turn_in_board_id = None
    check_turn_in_board = turn_in_board_id is not None and turn_in_board_id != quest.turn_in_board_id
    if objectives_payload is not None:
        source_objectives = objectives_payload
    else:
        source_objectives = [{"objective_type": o.objective_type, "target_npc_id": o.target_npc_id}
                             for o in quest.objectives]
    await validate_quest_source(
        session, source_type=source_type, npc_id=npc_id, board_id=board_id, customer_npc_id=customer_npc_id,
        turn_in_mode=turn_in_mode, turn_in_npc_id=turn_in_npc_id, objectives=source_objectives,
        check_npc=check_npc, check_board=check_board, turn_in_board_id=turn_in_board_id,
        check_turn_in_board=check_turn_in_board, place_location_id=place_location_id,
        discovery_text=discovery_text, check_place=check_place)

    # FEAT-220: the stage plan is validated as it will end up (payload stages or the stored ones)
    stages_payload = data.get("stages")
    existing_stages: List[models.QuestStage] = []
    if stages_payload is not None or objectives_payload is not None:
        existing_stages = await load_quest_stages(session, quest_id)
    had_stages = bool(existing_stages)
    removed_stages: List[models.QuestStage] = []
    stage_index_of: Dict[int, int] = {}  # stored stage id -> index in the effective stage list
    if stages_payload is not None:
        matched_stages = match_stage_ids(existing_stages, stages_payload)
        stage_index_of = {st.id: idx for idx, st in matched_stages.items()}
        removed_stages = [st for st in existing_stages if st.id not in stage_index_of]
        plan_stages = stages_payload
    else:
        plan_stages = _stages_as_payload(existing_stages)
        stage_index_of = {st.id: idx for idx, st in enumerate(existing_stages)}
    if plan_stages and (stages_payload is not None or objectives_payload is not None):
        if objectives_payload is not None:
            plan_objectives = objectives_payload
        else:
            plan_objectives = []
            removed_ids = {st.id for st in removed_stages}
            for obj in sorted(quest.objectives, key=lambda o: (o.sort_order or 0, o.id)):
                if obj.stage_id is None:
                    raise HTTPException(status_code=422, detail=MSG_OBJECTIVE_WITHOUT_STAGE.format(
                        description=obj.description))
                if obj.stage_id in removed_ids:
                    continue  # deleted together with its stage
                plan_objectives.append({"objective_type": obj.objective_type,
                                        "stage_index": stage_index_of.get(obj.stage_id)})
        validate_stage_plan(plan_stages, plan_objectives)
    if stages_payload:
        await validate_stage_reward_items(session, stages_payload)
    # FEAT-233: new title references exist (the ones already stored on this quest are tolerated)
    if "reward_title_id" in data or stages_payload:
        stored_titles = {quest.reward_title_id} | {st.reward_title_id for st in existing_stages}
        await validate_quest_titles(session, data.get("reward_title_id"), stages_payload, known=stored_titles)
    if stages_payload:
        await validate_stage_wanted(session, stages_payload)  # FEAT-271
    await guard_stage_deletion(session, quest_id, removed_stages)
    await guard_take_condition_references(session, quest_id, removed_stages)  # FEAT-227
    # FEAT-252: the sent fate rules (quest level / ending stages) reference live NPCs and locations
    await npc_fates.validate_rules(session, data.get("npc_fates"), stages_payload)
    # FEAT-221: as the quest will end up (absent = stored; an explicit null flag = unchanged)
    fail_is_final = quest.fail_is_final if data.get("fail_is_final") is None else data["fail_is_final"]
    retry_cooldown = data["retry_cooldown_minutes"] if "retry_cooldown_minutes" in data \
        else quest.retry_cooldown_minutes
    validate_fail_settings(bool(fail_is_final), retry_cooldown)
    is_party = quest.is_party if data.get("is_party") is None else data["is_party"]
    if objectives_payload is not None:
        validate_party_objectives(bool(is_party), objectives_payload)
    else:
        validate_party_objectives(bool(is_party), [{"objective_type": o.objective_type} for o in quest.objectives],
                                  from_payload=False)
    await validate_fail_conditions(session, data.get("fail_conditions"), stages_payload)
    await guard_fail_condition_references(session, quest_id, removed_stages)
    # FEAT-229: issued items as the quest will end up (absent = stored; null / [] clears)
    issue_items = quest_courier.normalize_issue_items(
        data.get("issue_items") if "issue_items" in data else quest.issue_items)
    await quest_courier.validate_courier(
        session, issue_items, quest_type=effective_type, fail_is_final=bool(fail_is_final),
        retry_cooldown_minutes=retry_cooldown, is_party=bool(is_party), is_world=effective_world)

    if "title" in data and data["title"] is not None:
        quest.title = data["title"]
    if "description" in data and data["description"] is not None:
        quest.description = data["description"]
    if "quest_type" in data and data["quest_type"] is not None:
        quest.quest_type = data["quest_type"]
    if "min_level" in data and data["min_level"] is not None:
        quest.min_level = data["min_level"]
    if "reward_currency" in data and data["reward_currency"] is not None:
        quest.reward_currency = data["reward_currency"]
    if "reward_exp" in data and data["reward_exp"] is not None:
        quest.reward_exp = data["reward_exp"]
    if "reward_items" in data:
        quest.reward_items = data["reward_items"]
    if "is_active" in data and data["is_active"] is not None:
        quest.is_active = data["is_active"]
    # FEAT-197: nullable on purpose — an explicit null clears the reward override / the gate
    if "reputation_reward" in data:
        quest.reputation_reward = data["reputation_reward"]
    if "min_reputation_tier" in data:
        quest.min_reputation_tier = data["min_reputation_tier"]
    # FEAT-199: same nullable semantics (null clears the fame gate / the fame override)
    if "min_fame_tier" in data:
        quest.min_fame_tier = data["min_fame_tier"]
    if "fame_reward" in data:
        quest.fame_reward = data["fame_reward"]
    if "shadow_reward" in data:  # FEAT-228: null / 0 = no shadow
        quest.shadow_reward = data["shadow_reward"]
    if "reward_title_id" in data:  # FEAT-233: null clears
        quest.reward_title_id = data["reward_title_id"]
    if data.get("npc_fates") is not None:  # FEAT-252: null = unchanged, [] clears
        quest.npc_fates = npc_fates.rules_for_storage(data["npc_fates"])
    # FEAT-229: issued items (validated above; a new list applies to new accepts) + the failure penalty (null clears)
    if "issue_items" in data:
        quest.issue_items = issue_items
    if "fail_reputation_penalty" in data:
        quest.fail_reputation_penalty = data["fail_reputation_penalty"]
    if "fail_shadow_penalty" in data:
        quest.fail_shadow_penalty = data["fail_shadow_penalty"]
    # FEAT-205: nullable, an explicit null clears
    if "faction_id" in data:
        quest.faction_id = data["faction_id"]
    if "min_faction_rank_id" in data:
        quest.min_faction_rank_id = data["min_faction_rank_id"]
    if "faction_points_rewards" in data:
        quest.faction_points_rewards = data["faction_points_rewards"] or None
    # FEAT-219
    quest.turn_in_mode = turn_in_mode
    quest.turn_in_npc_id = turn_in_npc_id
    # FEAT-222: source + customer as validated above; note look — absent = unchanged, null / '' = automatic
    quest.source_type = source_type
    quest.npc_id = npc_id
    quest.board_id = board_id
    quest.customer_text = customer_text
    quest.customer_npc_id = customer_npc_id
    if source_type in (schemas.QUEST_SOURCE_ITEM, schemas.QUEST_SOURCE_PLACE, schemas.QUEST_SOURCE_PERSONAL):
        quest.notice_style = None  # FEAT-223 D1 / FEAT-224 D1: no note look without a board / NPC
        quest.seal_color = None
    else:
        if "notice_style" in data:
            quest.notice_style = data["notice_style"] or None
        if "seal_color" in data:
            quest.seal_color = data["seal_color"] or None
    # FEAT-223: item / place config, turn-in board (absent flag = unchanged; leaving «место» resets the place)
    quest.place_location_id = place_location_id
    quest.discovery_text = discovery_text
    if source_type == schemas.QUEST_SOURCE_PLACE:
        if data.get("discovery_hidden_until_met") is not None:
            quest.discovery_hidden_until_met = bool(data["discovery_hidden_until_met"])
    else:
        quest.discovery_hidden_until_met = True
    if source_type == schemas.QUEST_SOURCE_PERSONAL:
        quest.consume_source_item = True  # FEAT-224 D1: back to the default
    elif data.get("consume_source_item") is not None:
        quest.consume_source_item = bool(data["consume_source_item"])
    quest.turn_in_board_id = turn_in_board_id
    # FEAT-221: nullable limits (explicit null clears; a new limit applies to new accepts only), flags
    if "time_limit_minutes" in data:
        quest.time_limit_minutes = data["time_limit_minutes"]
    if "retry_cooldown_minutes" in data:
        quest.retry_cooldown_minutes = data["retry_cooldown_minutes"]
    quest.fail_is_final = bool(fail_is_final)
    quest.is_party = bool(is_party)
    if "fail_conditions" in data:
        quest.fail_conditions = data["fail_conditions"] or None
    # FEAT-227: the world flag (state row created when it becomes a world quest) and the take conditions
    if data.get("show_stages") is not None:  # FEAT-258: explicit, else reset only when the world flag changes
        quest.show_stages = bool(data["show_stages"])
    elif effective_world != bool(quest.is_world):
        quest.show_stages = not effective_world
    quest.is_world = effective_world
    if effective_world:
        await quest_world.ensure_state(session, quest_id)
    if "take_conditions" in data:
        quest.take_conditions = data["take_conditions"] or None
    if data.get("pool_pinned") is not None:  # FEAT-230
        quest.pool_pinned = bool(data["pool_pinned"])
    if data.get("hide_source_hint") is not None:  # FEAT-245
        quest.hide_source_hint = bool(data["hide_source_hint"])
    # FEAT-249 stage 3: «намёк», the letter + trigger, «после сдачи даёт зацепки» (validated on the merged state)
    import quest_letters  # local: quest_letters imports crud
    await quest_letters.apply_lead_content(session, quest, data)

    # FEAT-220: stages first (new ones need ids), objectives get the id of their stage
    stage_rows: List[models.QuestStage] = []
    if stages_payload is not None:
        stage_rows = await sync_quest_stages(session, quest_id, existing_stages, stages_payload)
    elif objectives_payload is not None:
        stage_rows = existing_stages
    if objectives_payload is not None:
        for p in objectives_payload:
            si = p.get("stage_index")
            p["stage_id"] = stage_rows[si].id if stage_rows and si is not None and 0 <= si < len(stage_rows) else None
    # FEAT-218 R4: objectives absent / null -> untouched; otherwise diffed (progress kept)
    if objectives_payload is not None:
        await _sync_quest_objectives(session, quest, objectives_payload)
    elif stages_payload is not None:
        removed_ids = {st.id for st in removed_stages}
        doomed = []
        for obj in list(quest.objectives):
            if not stages_payload:
                obj.stage_id = None  # stageless again: every objective counts
            elif obj.stage_id in removed_ids:
                doomed.append(obj)
        if doomed:
            await session.execute(delete(CharacterQuestProgress).where(
                CharacterQuestProgress.objective_id.in_([obj.id for obj in doomed])))
            for obj in doomed:
                quest.objectives.remove(obj)  # delete-orphan
        await session.flush()
    await delete_quest_stages(session, removed_stages)
    if (had_stages or stages_payload) and (stages_payload is not None or objectives_payload is not None):
        await session.flush()
        stage_transitions = await quest_stages.reconcile_holders(session, quest_id)
        if transitions_out is not None:
            transitions_out.extend(stage_transitions)
    if prerequisite_ids is not None:
        await set_quest_prerequisites(session, quest_id, prerequisite_ids)
    if reward_options is not None:
        await sync_quest_reward_options(session, quest_id, reward_options)
    if source_item_ids is not None:  # FEAT-223 D2: replace (or drop when leaving «предмет»)
        await replace_source_items(session, quest_id, source_item_ids)
    if data.get("npc_secrets") is not None or quest.npc_secrets:  # FEAT-260: null = unchanged, [] clears
        import quest_secrets  # local: imports crud
        await quest_secrets.apply(session, quest, data.get("npc_secrets"))

    await session.commit()
    # Re-fetch with objectives (populate_existing: the identity map holds the pre-save collection)
    result = await session.execute(
        select(Quest)
        .options(selectinload(Quest.objectives))
        .where(Quest.id == quest_id)
        .execution_options(populate_existing=True)
    )
    return result.scalars().first()


async def delete_quest(session: AsyncSession, quest_id: int) -> bool:
    """Delete a quest and its objectives (cascade)."""
    result = await session.execute(
        select(Quest).where(Quest.id == quest_id)
    )
    quest = result.scalars().first()
    if not quest:
        return False
    # FEAT-205: a faction entry / rank condition cannot disappear
    if await faction_read.quest_referenced(session, quest_id):
        raise HTTPException(status_code=409, detail=faction_read.MSG_QUEST_IN_USE)
    # FEAT-219: a link of a chain cannot disappear (FK RESTRICT is the safety net)
    dependents = [r[0] for r in (await session.execute(
        text("SELECT q.title FROM quest_prerequisites p JOIN quests q ON q.id = p.quest_id "
             "WHERE p.required_quest_id = :id ORDER BY q.id"), {"id": quest_id})).fetchall()]
    if dependents:
        raise _prereq_chain_409(dependents)
    # FEAT-220: a quest referenced by a dialogue condition / branch effect cannot disappear
    await guard_quest_deletion(session, quest_id)
    # FEAT-221: ... nor one named in another quest's fail conditions
    await guard_fail_condition_references(session, quest_id)
    await guard_take_condition_references(session, quest_id)  # FEAT-227: ... nor in take conditions
    await session.delete(quest)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_PREREQ_IN_CHAIN)
    return True


# -------------------------------
#   FEAT-219: player side — requirements, turn-in at an NPC, reward choice, history (task #2)
# -------------------------------
MSG_TURN_IN_WRONG_PLACE = "Сдать задание можно только у НПС «{npc}» ({location})"
MSG_TURN_IN_WRONG_BOARD = "Сдать это задание можно на доске «{board}» ({location})"  # FEAT-222
TURN_IN_BOARD_FALLBACK_NAME = "доска объявлений"
MSG_CHOOSE_REWARD = "Выберите награду"
MSG_REWARD_OPTIONS_CHANGED = "Варианты награды изменились — выберите снова"
TURN_IN_NPC_FALLBACK_NAME = "НПС"
TURN_IN_LOCATION_FALLBACK_NAME = "неизвестная локация"
HISTORY_PAGE_SIZE_DEFAULT = 20
HISTORY_PAGE_SIZE_MAX = 50


class _TurnInRef(NamedTuple):
    """The quest columns `resolve_turn_ins` needs, for raw-SQL rows."""
    id: int
    turn_in_mode: Optional[str]
    turn_in_npc_id: Optional[int]
    npc_id: Optional[int]
    board_id: Optional[int] = None  # FEAT-222
    turn_in_board_id: Optional[int] = None  # FEAT-223 D13
    source_type: Optional[str] = None


async def quest_requirement_results(
    session: AsyncSession, character_id: int, quests,
    ctx: Optional["quest_requirements.RequirementContext"] = None,
) -> Dict[int, List["quest_requirements.RequirementResult"]]:
    """§3.1: {quest_id: [RequirementResult]} for the quests (one context = at most one read per kind)."""
    quests = list(quests)
    ctx = ctx or quest_requirements.RequirementContext(session, character_id)
    prereqs = await quest_prerequisite_map(session, [q.id for q in quests])
    # every prerequisite title of the whole list in one read (evaluate() then finds them cached)
    all_required = [r for reqs in prereqs.values() for r in reqs]
    if all_required:
        await ctx.quest_infos(all_required)
    # FEAT-245: «Где взять» of every required quest of the list (prerequisites + take conditions) in one read
    hint_ids = all_required + [qid for q in quests
                               for qid in quest_requirements.hint_quest_ids(quest_requirements.take_requirements(q))]
    await quest_requirements.prefetch_source_hints(ctx, hint_ids)
    out = {}
    for q in quests:
        out[int(q.id)] = await quest_requirements.evaluate(
            ctx, quest_requirements.quest_requirements(q, prereqs.get(int(q.id), [])))
        # FEAT-227: the quest's take conditions (dialogue-condition records; dialogue texts, `not` honoured)
        take = quest_requirements.take_requirements(q)
        if take:
            out[int(q.id)] = list(out[int(q.id)]) + await quest_requirements.evaluate(ctx, take, dialogue=True)
    return out


async def resolve_turn_ins(session: AsyncSession, quests) -> Dict[int, dict]:
    """§3.2: where each quest is turned in — {quest_id: {configured_mode, mode, npc_id, npc_name, board_id,
    board_name, location_id, location_name, available}}. `quests` = objects with id / turn_in_mode /
    turn_in_npc_id / npc_id (/ board_id, FEAT-222).

    `mode` is the EFFECTIVE mode: 'npc' only when the turn-in NPC (turn_in_npc_id, NULL = the quest giver)
    exists, is an NPC, is alive and stands in a location; FEAT-222: 'board' only while the quest's own board
    (FEAT-223 D13: the EFFECTIVE turn-in board — `turn_in_board_id`, else a board quest's own) exists and is
    switched on. Otherwise the quest falls back to the journal (players are never stuck; the
    admin sees a warning). A board quest in NPC mode without `turn_in_npc_id` has no NPC -> journal. One query
    per kind for all quests."""
    quests = list(quests)
    npc_mode: Dict[int, Optional[int]] = {}
    board_mode: Dict[int, Optional[int]] = {}
    for q in quests:
        mode = q.turn_in_mode or schemas.QUEST_TURN_IN_JOURNAL
        if mode == schemas.QUEST_TURN_IN_NPC:
            npc = q.turn_in_npc_id or q.npc_id
            npc_mode[int(q.id)] = int(npc) if npc else None
        elif mode == schemas.QUEST_TURN_IN_BOARD:
            board_mode[int(q.id)] = effective_turn_in_board_id(q)  # FEAT-223 D13
    rows = {}
    npc_ids = sorted({n for n in npc_mode.values() if n is not None})
    if npc_ids:
        placeholders, params = _in_params("ti", npc_ids)
        rows = {int(r[0]): r for r in (await session.execute(
            text(f"""
                SELECT c.id, c.name, c.is_npc, c.npc_status, c.current_location_id, l.name
                FROM characters c LEFT JOIN Locations l ON l.id = c.current_location_id
                WHERE c.id IN ({placeholders})
            """), params)).fetchall()}
    boards = await board_rows(session, [b for b in board_mode.values() if b is not None])
    out: Dict[int, dict] = {}
    for q in quests:
        qid = int(q.id)
        if qid in board_mode:
            board = boards.get(board_mode[qid]) if board_mode[qid] is not None else None
            available = bool(board and board["is_active"])
            out[qid] = {
                "configured_mode": schemas.QUEST_TURN_IN_BOARD,
                "mode": schemas.QUEST_TURN_IN_BOARD if available else schemas.QUEST_TURN_IN_JOURNAL,
                "npc_id": None, "npc_name": None,
                "board_id": board["id"] if available else None,
                "board_name": board["name"] if available else None,
                "location_id": board["location_id"] if available else None,
                "location_name": board["location_name"] if available else None,
                "available": available,
            }
            continue
        if qid not in npc_mode:
            out[qid] = {"configured_mode": schemas.QUEST_TURN_IN_JOURNAL, "mode": schemas.QUEST_TURN_IN_JOURNAL,
                        "npc_id": None, "npc_name": None, "board_id": None, "board_name": None,
                        "location_id": None, "location_name": None, "available": True}
            continue
        npc_id = npc_mode[qid]
        row = rows.get(npc_id) if npc_id is not None else None
        state = None if row is None else {
            "is_npc": bool(row[2]), "dead": row[3] == NPC_STATUS_DEAD, "location_id": row[4]}
        available = turn_in_npc_warning(state) is None
        out[qid] = {
            "configured_mode": schemas.QUEST_TURN_IN_NPC,
            "mode": schemas.QUEST_TURN_IN_NPC if available else schemas.QUEST_TURN_IN_JOURNAL,
            "npc_id": npc_id if available else None,
            "npc_name": row[1] if available else None,
            "board_id": None, "board_name": None,
            "location_id": int(row[4]) if available else None,
            "location_name": row[5] if available else None,
            "available": available,
        }
    return out


async def resolve_turn_in(session: AsyncSession, quest) -> dict:
    return (await resolve_turn_ins(session, [quest]))[int(quest.id)]


def turn_in_wrong_place_message(turn_in: dict) -> str:
    if turn_in.get("mode") == schemas.QUEST_TURN_IN_BOARD:  # FEAT-222
        return MSG_TURN_IN_WRONG_BOARD.format(
            board=turn_in.get("board_name") or TURN_IN_BOARD_FALLBACK_NAME,
            location=turn_in.get("location_name") or TURN_IN_LOCATION_FALLBACK_NAME)
    return MSG_TURN_IN_WRONG_PLACE.format(npc=turn_in.get("npc_name") or TURN_IN_NPC_FALLBACK_NAME,
                                          location=turn_in.get("location_name") or TURN_IN_LOCATION_FALLBACK_NAME)


def journal_turn_in_fields(turn_in: dict) -> dict:
    """§3.2 journal / board fields of one quest (effective mode, see `resolve_turn_ins`)."""
    return {
        "turn_in_mode": turn_in["mode"],
        "turn_in_npc_id": turn_in["npc_id"],
        "turn_in_npc_name": turn_in["npc_name"],
        "turn_in_location_id": turn_in["location_id"],
        "turn_in_location_name": turn_in["location_name"],
        "can_turn_in_from_journal": turn_in["mode"] == schemas.QUEST_TURN_IN_JOURNAL,
        # FEAT-222: the turn-in board (effective 'board' mode; its location = turn_in_location_*)
        "turn_in_board_id": turn_in.get("board_id"),
        "turn_in_board_name": turn_in.get("board_name"),
    }


def pick_reward_option(options: List[dict], option_id: Optional[int]) -> Optional[dict]:
    """§3.3: the chosen option of a quest with options. No options -> None (the choice is ignored).
    Missing choice -> 400 «Выберите награду»; an id that is not an option (edited meanwhile) -> 400."""
    if not options:
        return None
    if option_id is None:
        raise HTTPException(status_code=400, detail=MSG_CHOOSE_REWARD)
    for option in options:
        if int(option["id"]) == int(option_id):
            return option
    raise HTTPException(status_code=400, detail=MSG_REWARD_OPTIONS_CHANGED)


def merged_reward_items(base_items, option: Optional[dict]) -> List[dict]:
    """Base reward items + the chosen option's items as plain [{item_id, quantity}] (grant rows per entry)."""
    items = parse_reward_items(base_items)
    if option:
        items += [{"item_id": int(it["item_id"]), "quantity": int(it.get("quantity") or 1)}
                  for it in option.get("reward_items") or []]
    return items


def ending_wanted(stage: Optional[dict]) -> Optional[dict]:
    """FEAT-271: the «розыск» of a reached ending — {scope, region_id, country_id, points} — else None (stageless,
    not an ending, no points, no scope). A region wins over a country (the schema never stores both)."""
    if not stage or not stage.get("is_ending"):
        return None
    points = stage.get("wanted_points")
    if not isinstance(points, int) or isinstance(points, bool) or points <= 0:
        return None
    if stage.get("wanted_region_id"):
        return {"scope": "region", "region_id": int(stage["wanted_region_id"]), "country_id": None,
                "points": int(points)}
    if stage.get("wanted_country_id"):
        return {"scope": "country", "region_id": None, "country_id": int(stage["wanted_country_id"]),
                "points": int(points)}
    return None


async def wanted_read(session: AsyncSession, spec: Optional[dict]) -> Optional[dict]:
    """FEAT-271: the player-side view of an ending's «розыск» ({scope, region_id, country_id, name}; no points).
    A failed name read keeps the line (name None)."""
    if not spec:
        return None
    table, ref = ("Regions", spec["region_id"]) if spec["scope"] == "region" else ("Countries", spec["country_id"])
    try:
        name = (await session.execute(text(f"SELECT name FROM {table} WHERE id = :i"), {"i": int(ref)})).scalar()
    except SQLAlchemyError:
        logger.exception("FEAT-271: wanted scope name read failed")
        name = None
    return {"scope": spec["scope"], "region_id": spec["region_id"], "country_id": spec["country_id"], "name": name}


def snapshot_wanted(raw) -> Optional[dict]:
    """FEAT-271: the `wanted` of a reward snapshot (malformed -> None)."""
    if not isinstance(raw, dict) or raw.get("scope") not in ("region", "country"):
        return None
    return {"scope": raw["scope"], "region_id": raw.get("region_id"), "country_id": raw.get("country_id"),
            "name": raw.get("name")}


def build_reward_snapshot(currency: int, exp: int, items: List[dict], option: Optional[dict],
                          ending: Optional[dict] = None, shadow: Optional[int] = None,
                          titles: Optional[List[dict]] = None, wanted: Optional[dict] = None) -> dict:
    """§3.3: what the completion really gave (the history reads it). FEAT-220: + the ending reached
    ({stage_id, title} | None) — its bonus is already inside the totals. FEAT-228: + `shadow` (only when > 0).
    FEAT-233: + `titles` [{id, name}] (only when any; the name as of the completion)."""
    snapshot = {
        "currency": int(currency),
        "exp": int(exp),
        "items": [{"item_id": int(it["item_id"]), "quantity": int(it["quantity"])} for it in items],
        "option": {"id": int(option["id"]), "title": option.get("title")} if option else None,
    }
    if ending is not None:  # stageless snapshots keep their FEAT-219 shape
        snapshot["ending"] = ending
    if shadow:  # FEAT-228: older snapshots / quests without shadow keep their shape
        snapshot["shadow"] = int(shadow)
    if titles:  # FEAT-233: same — only when the completion gave a title
        snapshot["titles"] = [{"id": int(t["id"]), "name": t.get("name")} for t in titles]
    if wanted:  # FEAT-271: same — only when the reached ending carries «розыск» (player view, no points)
        snapshot["wanted"] = {k: wanted.get(k) for k in ("scope", "region_id", "country_id", "name")}
    return snapshot


def ending_ref(stage: Optional[dict]) -> Optional[dict]:
    """FEAT-220: {stage_id, title} of an ending stage (`quest_stages.stage_details` row), else None."""
    if not stage or not stage.get("is_ending"):
        return None
    # FEAT-227: + the ending's own reputation / fame (None = the quest's values)
    ref = {"stage_id": int(stage["id"]), "title": quest_stages.ending_label(stage)}
    # (keys only when the ending sets them — an ending without overrides keeps its old shape)
    if stage.get("reward_reputation") is not None:
        ref["reputation"] = int(stage["reward_reputation"])
    if stage.get("reward_fame") is not None:
        ref["fame"] = int(stage["reward_fame"])
    if stage.get("reward_shadow") is not None:  # FEAT-228
        ref["shadow"] = int(stage["reward_shadow"])
    return ref


def ending_reputation(quest, stage: Optional[dict]) -> Optional[int]:
    """FEAT-227 §3.7: the reputation a turn-in gives — the ending's own value REPLACES the quest's when set."""
    if stage and stage.get("is_ending") and stage.get("reward_reputation") is not None:
        return int(stage["reward_reputation"])
    return quest.reputation_reward


def ending_fame(quest, stage: Optional[dict]) -> Optional[int]:
    """FEAT-227 §3.7: the fame a turn-in gives — the ending's own value REPLACES the quest's when set."""
    if stage and stage.get("is_ending") and stage.get("reward_fame") is not None:
        return int(stage["reward_fame"])
    return quest.fame_reward


def ending_title_ids(quest, stage: Optional[dict]) -> List[int]:
    """FEAT-233: the titles a turn-in gives — the quest's title, then the reached ending's own title (IN ADDITION:
    titles are distinct rewards, nothing is replaced). The same id twice is given once. [] = none."""
    out: List[int] = []
    for value in (getattr(quest, "reward_title_id", None),
                  stage.get("reward_title_id") if stage and stage.get("is_ending") else None):
        if isinstance(value, int) and not isinstance(value, bool) and value > 0 and value not in out:
            out.append(value)
    return out


async def reward_titles(session: AsyncSession, title_ids: List[int]) -> List[dict]:
    """FEAT-233: [{id, name}] in the given order. A title deleted since the save is dropped (nothing to grant; the
    «Требует внимания» list reports it); when the names cannot be read at all every id is kept (name None) and
    character-service decides."""
    if not title_ids:
        return []
    names = await title_names(session, title_ids)
    if names is None:
        return [{"id": int(t), "name": None} for t in title_ids]
    return [{"id": int(t), "name": names[int(t)]} for t in title_ids if int(t) in names]


def snapshot_titles(raw) -> List[dict]:
    """FEAT-233: the `titles` of a reward snapshot as [{id, name}] (malformed rows dropped)."""
    out = []
    for t in raw if isinstance(raw, list) else []:
        if isinstance(t, dict) and isinstance(t.get("id"), int):
            out.append({"id": int(t["id"]), "name": t.get("name")})
    return out


def ending_shadow(quest, stage: Optional[dict]) -> int:
    """FEAT-228: the «тень» a turn-in gives — the ending's own value REPLACES the quest's when set (an ending
    with 0 cancels the quest's shadow). NULL / 0 everywhere = none (there is no default, unlike fame)."""
    if stage and stage.get("is_ending") and stage.get("reward_shadow") is not None:
        return max(0, int(stage["reward_shadow"]))
    value = getattr(quest, "shadow_reward", None)
    return max(0, int(value)) if isinstance(value, int) and not isinstance(value, bool) else 0


def ending_bonus_items(stage: Optional[dict]) -> List[dict]:
    """FEAT-220: the ending bonus items as plain [{item_id, quantity}] (none for a non-ending)."""
    if not stage or not stage.get("is_ending"):
        return []
    return parse_reward_items(_parse_json(stage.get("reward_items")))


async def save_reward_choice(session: AsyncSession, character_quest_id: int, option_id: Optional[int],
                             snapshot: dict) -> None:
    """Store the choice + snapshot on the completed row — the caller commits with the completion."""
    await session.execute(
        text("UPDATE character_quests SET reward_option_id = :o, reward_snapshot = :s WHERE id = :cq"),
        {"o": option_id, "s": json.dumps(snapshot, ensure_ascii=False), "cq": character_quest_id},
    )


def _parse_json(raw):
    if isinstance(raw, (str, bytes)):
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            return None
    return raw


def _missing_objective_texts(states: List[dict]) -> List[str]:
    return [f"{s['description']}: {s['current_count']}/{s['target_count']}"
            for s in states if not s["is_completed"]]


async def get_npc_turn_in_offers(session: AsyncSession, character_id: int, npc_id: int) -> List[dict]:
    """§3.2 `TurnInOffer`s: the character's active quests turned in at THIS NPC (effective NPC mode). Ready =
    the same rule as `check_quest_completable` (stored objectives done + the bag holds every collect item).
    FEAT-221: an overdue row is not offered."""
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, q.id, q.title, q.turn_in_mode, q.turn_in_npc_id, q.npc_id,
                   q.reward_currency, q.reward_exp, q.reward_items, cq.current_stage_id
            FROM character_quests cq JOIN quests q ON q.id = cq.quest_id
            WHERE cq.character_id = :cid AND cq.status = 'active' AND q.turn_in_mode = :mode
              AND COALESCE(q.turn_in_npc_id, q.npc_id) = :npc
              AND {quest_stages.NOT_OVERDUE_SQL}
            ORDER BY cq.accepted_at ASC, cq.id ASC
        """),
        {"cid": character_id, "mode": schemas.QUEST_TURN_IN_NPC, "npc": npc_id,
         quest_stages.DEADLINE_NOW_PARAM: _utcnow()},
    )).fetchall()
    if not rows:
        return []
    turn_ins = await resolve_turn_ins(session, [_TurnInRef(r[1], r[3], r[4], r[5]) for r in rows])
    rows = [r for r in rows if turn_ins[int(r[1])]["mode"] == schemas.QUEST_TURN_IN_NPC]
    return await _turn_in_offers(session, character_id, rows)


TURN_IN_MARK_READY = "ready"
TURN_IN_MARK_PENDING = "pending"


async def npc_turn_in_marks(session: AsyncSession, character_id: int, npc_ids) -> Dict[int, str]:
    """FEAT-249 §3.3 «?»: {npc_id: 'ready' | 'pending'} — the batched twin of `get_npc_turn_in_offers` (same SQL
    with `IN`, same effective-NPC-mode filter, same readiness from `_turn_in_offers`) for several NPCs at once.
    Every quest type (the character's own taken quest). NPCs with nothing to hand in are left out."""
    ids = sorted({int(n) for n in npc_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("tm", ids)
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, q.id, q.title, q.turn_in_mode, q.turn_in_npc_id, q.npc_id,
                   q.reward_currency, q.reward_exp, q.reward_items, cq.current_stage_id
            FROM character_quests cq JOIN quests q ON q.id = cq.quest_id
            WHERE cq.character_id = :cid AND cq.status = 'active' AND q.turn_in_mode = :mode
              AND COALESCE(q.turn_in_npc_id, q.npc_id) IN ({placeholders})
              AND {quest_stages.NOT_OVERDUE_SQL}
            ORDER BY cq.accepted_at ASC, cq.id ASC
        """),
        {"cid": character_id, "mode": schemas.QUEST_TURN_IN_NPC, **params,
         quest_stages.DEADLINE_NOW_PARAM: _utcnow()},
    )).fetchall()
    if not rows:
        return {}
    turn_ins = await resolve_turn_ins(session, [_TurnInRef(r[1], r[3], r[4], r[5]) for r in rows])
    rows = [r for r in rows if turn_ins[int(r[1])]["mode"] == schemas.QUEST_TURN_IN_NPC
            and turn_ins[int(r[1])]["npc_id"] in ids]
    offers = await _turn_in_offers(session, character_id, rows)
    out: Dict[int, str] = {}
    for r, offer in zip(rows, offers):
        npc = int(turn_ins[int(r[1])]["npc_id"])
        if offer["ready"]:
            out[npc] = TURN_IN_MARK_READY
        else:
            out.setdefault(npc, TURN_IN_MARK_PENDING)
    return out


async def _turn_in_offers(session: AsyncSession, character_id: int, rows, boards: Optional[Dict[int, dict]] = None
                          ) -> List[dict]:
    """`TurnInOffer`s of already filtered rows (cq.id, q.id, q.title, q.turn_in_mode, q.turn_in_npc_id, q.npc_id,
    q.reward_currency, q.reward_exp, q.reward_items, cq.current_stage_id[, q.board_id]). FEAT-222: with `boards`
    ({board_id: board row}) the offer carries `board_id` / `board_name` of column 10."""
    if not rows:
        return []
    cq_ids = [int(r[0]) for r in rows]
    placeholders, params = _in_params("oc", cq_ids)
    # FEAT-220: only the current stage's objectives count
    objective_rows = await _objective_rows(
        session, f"cq.id IN ({placeholders}) AND {quest_stages.STAGE_SCOPE_SQL}", params)
    held = await held_item_counts(session, character_id, [
        r[7] for r in objective_rows if r[6] in HELD_OBJECTIVE_TYPES])
    by_cq: Dict[int, list] = {}
    for r in objective_rows:
        by_cq.setdefault(int(r[0]), []).append(r)
    options = await reward_options_by_quest(session, [r[1] for r in rows])
    staged = await _staged_quest_ids(session, [r[1] for r in rows])
    stages = await quest_stages.stage_details(session, [r[9] for r in rows if r[9] is not None])
    reward_lists = {}
    for r in rows:
        stage = _own_stage(stages, r[9], r[1])
        reward_lists[int(r[0])] = parse_reward_items(r[8]) + ending_bonus_items(stage)
    infos = await get_item_infos(session, [ri["item_id"] for items in reward_lists.values() for ri in items])
    # FEAT-233: the titles of the turn-in (the quest's + the current ending's)
    quest_ids = sorted({int(r[1]) for r in rows})
    q_placeholders, q_params = _in_params("ot", quest_ids)
    quest_titles = {int(q[0]): q[1] for q in (await session.execute(
        text(f"SELECT id, reward_title_id FROM quests WHERE id IN ({q_placeholders})"), q_params)).fetchall()}
    offer_titles = {int(r[0]): ending_title_ids(_TitleRef(quest_titles.get(int(r[1]))), _own_stage(stages, r[9], r[1]))
                    for r in rows}
    offer_title_names = await title_names(session, [t for ids in offer_titles.values() for t in ids]) or {}

    offers = []
    for r in rows:
        cq_id = int(r[0])
        objs = by_cq.get(cq_id, [])
        states = [_objective_state(o, held) for o in objs]
        stored_done = all(bool(o[4]) for o in objs if o[6] not in LIVE_OBJECTIVE_TYPES)
        required: Dict[int, int] = {}
        for o in objs:
            if o[6] in LIVE_OBJECTIVE_TYPES and o[7] is not None:
                required[int(o[7])] = required.get(int(o[7]), 0) + int(o[8])
        short = [item_id for item_id, need in required.items() if held.get(item_id, 0) < need]
        stage = _own_stage(stages, r[9], r[1])
        at_ending = int(r[1]) not in staged or bool(stage and stage["is_ending"])
        ready = stored_done and not short and at_ending
        missing = [] if ready else _missing_objective_texts(states)
        if not ready and not missing and short:  # two collect objectives on one item: the sum is short
            item_names = await get_item_infos(session, short)
            missing = [f"{item_names.get(i, (None, None))[0] or f'предмет #{i}'}: "
                       f"{held.get(i, 0)}/{required[i]}" for i in short]
        if not at_ending:  # FEAT-220 §3.7
            missing.append(MSG_STAGE_NOT_FINAL.format(stage=(stage or {}).get("title") or STAGE_FALLBACK_TITLE))
        bonus_currency = int(stage["reward_currency"]) if stage and stage["is_ending"] else 0
        bonus_exp = int(stage["reward_exp"]) if stage and stage["is_ending"] else 0
        offers.append({
            "quest_id": int(r[1]),
            "character_quest_id": cq_id,
            "title": r[2],
            "ready": ready,
            "missing": missing,
            # FEAT-220: the ending bonus is merged into the shown totals
            "reward_currency": int(r[6] or 0) + bonus_currency,
            "reward_exp": int(r[7] or 0) + bonus_exp,
            "reward_items": _enrich_reward_list(reward_lists[cq_id], infos),
            "reward_options": options.get(int(r[1]), []),
            "ending": ending_ref(stage),
            "reward_titles": [{"id": t, "name": offer_title_names[t]}
                              for t in offer_titles[cq_id] if t in offer_title_names],  # FEAT-233
        })
        if boards is not None:  # FEAT-222: a board offer
            board = boards.get(int(r[10])) if r[10] is not None else None
            offers[-1]["board_id"] = board["id"] if board else None
            offers[-1]["board_name"] = board["name"] if board else None
    return offers


async def get_board_turn_in_offers(session: AsyncSession, character_id: int, board_ids) -> Dict[int, List[dict]]:
    """FEAT-222 §3.3: {board_id: [TurnInOffer]} — the character's active quests whose EFFECTIVE turn-in is one of
    these boards (turn-in mode 'board', the board exists and is switched on). Same readiness rule as the NPC
    offers; an overdue row is not offered."""
    ids = sorted({int(b) for b in board_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("tb", ids)
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, q.id, q.title, q.turn_in_mode, q.turn_in_npc_id, q.npc_id,
                   q.reward_currency, q.reward_exp, q.reward_items, cq.current_stage_id,
                   {EFFECTIVE_TURN_IN_BOARD_SQL}
            FROM character_quests cq JOIN quests q ON q.id = cq.quest_id
            WHERE cq.character_id = :cid AND cq.status = 'active' AND q.turn_in_mode = :mode
              AND {EFFECTIVE_TURN_IN_BOARD_SQL} IN ({placeholders})
              AND {quest_stages.NOT_OVERDUE_SQL}
            ORDER BY cq.accepted_at ASC, cq.id ASC
        """),
        {"cid": character_id, "mode": schemas.QUEST_TURN_IN_BOARD, **params,
         quest_stages.DEADLINE_NOW_PARAM: _utcnow()},
    )).fetchall()
    if not rows:
        return {}
    # column 10 is already the EFFECTIVE turn-in board (FEAT-223 D13)
    turn_ins = await resolve_turn_ins(session, [_TurnInRef(r[1], r[3], r[4], r[5], r[10]) for r in rows])
    rows = [r for r in rows if turn_ins[int(r[1])]["mode"] == schemas.QUEST_TURN_IN_BOARD]
    boards = await board_rows(session, [r[10] for r in rows])
    offers = await _turn_in_offers(session, character_id, rows, boards)
    out: Dict[int, List[dict]] = {}
    for r, offer in zip(rows, offers):
        out.setdefault(int(r[10]), []).append(offer)
    return out


MSG_STAGE_NOT_FINAL = "текущий этап «{stage}» ещё не финальный"
MSG_NOT_AT_ENDING = "Задание ещё не завершено: текущий этап «{stage}»"
MSG_QUEST_CHANGED = "Задание изменилось — откройте журнал снова"
STAGE_FALLBACK_TITLE = "без названия"


def _own_stage(stages: Dict[int, dict], stage_id, quest_id) -> Optional[dict]:
    """The stage row of a holder's `current_stage_id` when it still belongs to the quest."""
    if stage_id is None:
        return None
    stage = stages.get(int(stage_id))
    return stage if stage is not None and stage["quest_id"] == int(quest_id) else None


async def _staged_quest_ids(session: AsyncSession, quest_ids) -> set:
    """FEAT-220: the quests (of `quest_ids`) that have stages — one query."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return set()
    placeholders, params = _in_params("sq", ids)
    return {int(r[0]) for r in (await session.execute(
        text(f"SELECT DISTINCT quest_id FROM quest_stages WHERE quest_id IN ({placeholders})"), params)).fetchall()}


async def get_completed_quests(session: AsyncSession, character_id: int, page: int = 1,
                               page_size: int = HISTORY_PAGE_SIZE_DEFAULT) -> dict:
    """§3.5 history: the character's completed quests, newest first (`completed_at DESC, id DESC`), one entry
    per completion. `rewards` = `reward_snapshot`; legacy rows (NULL) -> the quest's current base rewards."""
    where = "cq.character_id = :cid AND cq.status = 'completed'"
    total = int((await session.execute(
        text(f"SELECT COUNT(*) FROM character_quests cq WHERE {where}"), {"cid": character_id})).scalar() or 0)
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, cq.quest_id, q.title, q.description, q.quest_type, q.npc_id, c.name,
                   cq.accepted_at, cq.completed_at, cq.reward_snapshot,
                   q.reward_currency, q.reward_exp, q.reward_items, cq.ending_stage_id,
                   q.source_type, q.board_id, q.customer_text, cq.source_item_id, q.place_location_id,
                   q.is_world
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            LEFT JOIN characters c ON c.id = q.npc_id
            WHERE {where}
            ORDER BY cq.completed_at DESC, cq.id DESC
            LIMIT :lim OFFSET :off
        """),
        {"cid": character_id, "lim": page_size, "off": (page - 1) * page_size},
    )).fetchall()
    rewards_by_cq = {}
    for r in rows:
        snap = _parse_json(r[9])
        if isinstance(snap, dict):
            rewards_by_cq[int(r[0])] = {
                "currency": int(snap.get("currency") or 0), "exp": int(snap.get("exp") or 0),
                "items": parse_reward_items(snap.get("items")),
                "option": snap.get("option") if isinstance(snap.get("option"), dict) else None,
                "shadow": int(snap.get("shadow") or 0),  # FEAT-228
                "titles": snapshot_titles(snap.get("titles")),  # FEAT-233
                "wanted": snapshot_wanted(snap.get("wanted")),  # FEAT-271
            }
        else:
            rewards_by_cq[int(r[0])] = {"currency": int(r[10] or 0), "exp": int(r[11] or 0),
                                        "items": parse_reward_items(r[12]), "option": None, "shadow": 0,
                                        "titles": [], "wanted": None}
    infos = await get_item_infos(
        session, [it["item_id"] for rw in rewards_by_cq.values() for it in rw["items"]])
    # FEAT-220: the ending reached (snapshot first; else the stored ending stage, its title of now / of the
    # path) and the stage path — one query each for the page
    paths = await quest_stages.stage_paths(session, [r[0] for r in rows])
    ending_stages = await quest_stages.stage_details(session, [r[13] for r in rows if r[13] is not None])
    boards = await board_rows(session, [r[15] for r in rows if r[15]])  # FEAT-222
    source_extras = await quest_source_extras(session, [(r[0], r[14], r[1], r[17], r[18]) for r in rows])
    gm_fields = await gm_journal_fields(session, [r[0] for r in rows])  # FEAT-224 D10
    items = []
    for r in rows:
        rewards = rewards_by_cq[int(r[0])]
        rewards["items"] = _enrich_reward_list(rewards["items"], infos)
        path = paths.get(int(r[0]), [])
        items.append({
            "id": int(r[0]), "quest_id": int(r[1]), "title": r[2], "description": r[3], "quest_type": r[4],
            "npc_id": r[5], "npc_name": r[6], "accepted_at": _as_datetime(r[7]),
            "completed_at": _as_datetime(r[8]), "rewards": rewards,
            "ending": _history_ending(_parse_json(r[9]), r[13], ending_stages, path),
            "stages": [{"title": p["title"], "choice_text": p["choice_text"],
                        "entered_at": _as_datetime(p["entered_at"])} for p in _past_stage_entries(path, False)],
            # FEAT-222: board quests show the board / customer instead of the (absent) giver
            "source_type": r[14] or schemas.QUEST_SOURCE_NPC,
            "board_name": (boards.get(int(r[15])) or {}).get("name") if r[15] else None,
            "customer_text": r[16],
            **source_extras[r[0]],  # FEAT-223 D16
            **gm_fields[int(r[0])],  # FEAT-224 D10
            "is_world": bool(r[19]),  # FEAT-227
        })
    return {"total": total, "page": page, "page_size": page_size, "items": items}


def _history_ending(snap, ending_stage_id, ending_stages: Dict[int, dict], path: List[dict]) -> Optional[dict]:
    """{stage_id, title} of the ending a completion reached (None = stageless / legacy)."""
    if isinstance(snap, dict) and isinstance(snap.get("ending"), dict):
        return snap["ending"]
    if ending_stage_id is None:
        return None
    stage = ending_stages.get(int(ending_stage_id))
    if stage is not None:
        return {"stage_id": int(ending_stage_id), "title": quest_stages.ending_label(stage)}
    titles = [p["title"] for p in path if p["stage_id"] == int(ending_stage_id)]
    return {"stage_id": int(ending_stage_id), "title": titles[-1] if titles else None}


# -------------------------------
#   QUESTS (Player)
# -------------------------------
async def _last_completions(session: AsyncSession, character_id: int, quest_id: Optional[int] = None
                            ) -> Dict[int, Optional[datetime]]:
    """{quest_id: latest completed_at} of the character's completed rows (history is kept, FEAT-218 R12)."""
    sql = ("SELECT quest_id, MAX(completed_at) FROM character_quests "
           "WHERE character_id = :cid AND status = 'completed'")
    params: dict = {"cid": character_id}
    if quest_id is not None:
        sql += " AND quest_id = :qid"
        params["qid"] = quest_id
    sql += " GROUP BY quest_id"
    rows = (await session.execute(text(sql), params)).fetchall()
    return {int(r[0]): _as_datetime(r[1]) for r in rows}


def _completed_blocks(quest_type: str, last_completed: Optional[datetime], day_start: datetime) -> bool:
    """FEAT-218 R11/R12: does a past completion keep the quest closed?
    repeatable -> never; daily -> only when done in the current UTC day; FEAT-227: weekly -> only when done in the
    current quest week (since Monday 00:00 UTC); anything else -> always."""
    if quest_type == QUEST_TYPE_REPEATABLE:
        return False
    if quest_type == QUEST_TYPE_DAILY:
        # a row without completed_at (legacy) counts as "long ago"
        return last_completed is not None and last_completed >= day_start
    if quest_type == QUEST_TYPE_WEEKLY:
        return last_completed is not None and last_completed >= quest_week_start(day_start)
    return True


async def get_available_quests_for_npc(
    session: AsyncSession, npc_id: int, character_id: int
) -> List[dict]:
    """
    Quests of an NPC for a character with `player_status`:
    active > completed (non-repeatable, or a daily done today — with `available_again_at`) > failed_final >
    cooldown (with `available_again_at`) > available (FEAT-221: retake after a penalising failure).

    FEAT-219 §3.1: quests above the character's level are listed too — locked. Every item carries its
    `requirements` ([{kind, text, met}]); `locked_reason` of an available quest = faction gate, else the NPC's
    reputation gate (unchanged texts), else «Нужно: …» of the unmet requirements.
    """
    now = _utcnow()
    # Get all active quests for this NPC
    stmt = (
        select(Quest)
        .options(selectinload(Quest.objectives))
        .where(Quest.npc_id == npc_id, Quest.is_active == True, quest_world.gone_filter())  # FEAT-227
        .order_by(Quest.id.asc())
    )
    result = await session.execute(stmt)
    all_quests = result.scalars().all()

    # FEAT-197: the NPC's own reputation gate comes first (unchanged text) — FEAT-222: the card building is
    # shared with the quest boards (`_quest_cards`)
    npc_gate_message = None
    if all_quests:
        npc_gate_message = await reputation_read.npc_gate_failure(session, character_id, npc_id)
    return await _quest_cards(session, all_quests, character_id, now, npc_gate_text=npc_gate_message,
                              apply_pools=True)  # FEAT-230


async def _quest_cards(session: AsyncSession, all_quests, character_id: int, now: datetime, *,
                       npc_gate_text: Optional[str] = None, board_fields: bool = False,
                       gm_offer: bool = False, bypass_requirements: bool = False,
                       apply_pools: bool = False) -> List[dict]:
    """FEAT-222 D14: the quest cards of an NPC list / a quest board (extracted unchanged from
    `get_available_quests_for_npc`). `all_quests` = active quests with `objectives` loaded, in display order.
    `npc_gate_text` = the NPC reputation gate text (it comes right after the faction gate in `locked_reason`).
    `board_fields` adds the turn-in board / location keys (board cards only — the NPC output stays identical).
    A faction-hidden quest the character does not hold is left out.
    FEAT-224: `gm_offer` = the card of a GM offer — a faction-hidden quest is shown anyway (the GM addressed it to
    this character); `bypass_requirements` (offer with «игнорировать требования») = never `locked_reason`
    (requirements still listed for information).
    FEAT-230: `apply_pools` (the NPC list and the boards only) leaves out a quest rotated out of its source's pool
    today unless the character holds it (active) or it shows as done («Выполнено»); every card carries `rotates`
    ('daily' | 'weekly' when the quest takes part in a rotation, else None)."""
    # Get IDs of quests this character currently has active (FEAT-221: an overdue row is not active)
    active_result = await session.execute(
        text(f"""
            SELECT quest_id FROM character_quests cq
            WHERE character_id = :cid AND status = 'active' AND {quest_stages.NOT_OVERDUE_SQL}
        """),
        {"cid": character_id, quest_stages.DEADLINE_NOW_PARAM: now},
    )
    active_quest_ids = {row[0] for row in active_result.fetchall()}
    last_completed = await _last_completions(session, character_id)
    last_failed = await quest_failure.last_failures(session, character_id)  # FEAT-221 §3.1.2
    day_start = quest_day_start(now)

    # FEAT-219: the quest's requirements (level, previous quests, reputation in the giver's region, fame) —
    # one context, one read per kind for the whole list
    npc_gate_message = npc_gate_text
    requirement_results: Dict[int, list] = {}
    ctx = quest_requirements.RequirementContext(session, character_id, now)
    if all_quests:
        requirement_results = await quest_requirement_results(session, character_id, all_quests, ctx)
        # FEAT-221 §3.4.2: a party quest shows the virtual «лидер отряда (от 2 участников)» requirement
        party_quests = [q for q in all_quests if q.is_party]
        if party_quests:
            party_results = await quest_requirements.evaluate(ctx, [quest_requirements.party_leader_requirement()])
            for q in party_quests:
                requirement_results[int(q.id)] = list(requirement_results.get(int(q.id), [])) + party_results
    turn_ins = await resolve_turn_ins(session, all_quests)
    reward_options = await reward_options_by_quest(session, [q.id for q in all_quests])
    # FEAT-205 §3.9: faction quests — read only when some quest of the list has a faction
    faction_gates = await faction_read.quest_faction_gates(
        session, character_id, [(q.faction_id, q.min_faction_rank_id) for q in all_quests])
    reward_lists = {q.id: parse_reward_items(q.reward_items) for q in all_quests}
    # FEAT-233: the quest-level titles (one read for the list; an ending's own title stays a surprise)
    card_title_names = await title_names(session, [getattr(q, "reward_title_id", None) for q in all_quests]) or {}
    item_infos = await get_item_infos(
        session, [ri["item_id"] for items in reward_lists.values() for ri in items]
        + quest_courier.issued_item_ids(all_quests))  # FEAT-229: «Вам выдадут: …»
    # FEAT-220: `objectives` of a staged quest = its FIRST stage only; the rest only in `stage_path` (FEAT-258)
    stage_graphs = await quest_stages.stage_graphs(session, [q.id for q in all_quests]) if all_quests else {}
    # FEAT-227: a quest gone for the world (closed / its first target — a unique mob — dead) is shown only to a
    # character still holding it (the safety nets fail such rows; a killer may still turn it in)
    gone = await quest_world.gone_quest_ids(session, all_quests) if all_quests else set()
    # FEAT-230: the subset of today is the same for everyone (character-independent); locks apply after it
    pools = await quest_pools.pool_state(session, all_quests, now) if apply_pools and all_quests \
        else quest_pools.PoolState(set(), {})

    available = []
    for q in all_quests:
        if int(q.id) in gone and q.id not in active_quest_ids:
            continue
        available_again_at = None
        retake = quest_failure.retake_block(q.fail_is_final, q.retry_cooldown_minutes, last_failed.get(int(q.id)), now)
        if q.id in active_quest_ids:
            status = 'active'
        elif q.id in last_completed and _completed_blocks(q.quest_type, last_completed[q.id], day_start):
            status = 'completed'
            available_again_at = available_again_after_completion(q.quest_type, now)  # FEAT-227: + weekly
        elif retake is not None:  # FEAT-221 §3.1.2: active > completed > failed_final > cooldown > available
            status = retake[0]
            available_again_at = quest_failure.as_utc(retake[1])
        else:
            status = 'available'
        if int(q.id) in pools.hidden and status not in ('active', 'completed'):
            continue  # FEAT-230: rotated out today — hidden, but a holder still sees (and turns in) it
        faction_gate = faction_gates.gate(q.faction_id, q.min_faction_rank_id)
        if status in ('available', quest_failure.PLAYER_STATUS_COOLDOWN, quest_failure.PLAYER_STATUS_FAILED_FINAL) \
                and faction_gate.hidden and not gm_offer:
            continue  # a secret faction's quest is invisible to non-members
        # FEAT-221 decision 21: the quest-level fail conditions the player sees before taking it
        fail_conditions = []
        if q.fail_conditions:
            fail_conditions = await quest_failure.condition_texts(
                ctx, quest_failure.parse_conditions(q.fail_conditions), q.npc_id, q.board_id,
                quest_anchor.anchor_ref(q))  # FEAT-223 D15 (npc / board: unchanged)
        available.append({
            "id": q.id,
            "title": q.title,
            "description": q.description,
            "quest_type": q.quest_type,
            "min_level": q.min_level,
            "reward_currency": q.reward_currency,
            "reward_exp": q.reward_exp,
            "reward_items": _enrich_reward_list(reward_lists[q.id], item_infos),
            # FEAT-228: the quest-level shadow only (an ending's own value is a surprise until it is reached)
            "reward_shadow": int(q.shadow_reward or 0),
            "reward_titles": [{"id": t, "name": card_title_names.get(t)}
                              for t in ending_title_ids(q, None) if t in card_title_names],  # FEAT-233
            # FEAT-229: issued at accept + «При провале: …»
            **quest_courier.card_fields(q, item_infos),
            "objectives": [
                {"id": o.id, "description": o.description, "objective_type": o.objective_type, "target_count": o.target_count, "sort_order": o.sort_order}
                for o in sorted(q.objectives, key=lambda x: x.sort_order)
                if q.id not in stage_graphs or o.stage_id == stage_graphs[q.id].first.id
            ],
            "has_stages": q.id in stage_graphs,
            # FEAT-258: the stages up to the first fork; None = stageless or hidden (a missing flag hides)
            "stage_path": (quest_stages.visible_path(stage_graphs[q.id], stage_graphs[q.id].first)
                           if q.id in stage_graphs and getattr(q, "show_stages", False) else None),
            "player_status": status,
            "available_again_at": available_again_at,
            "min_reputation_tier": q.min_reputation_tier,
            "min_fame_tier": q.min_fame_tier,
            # FEAT-205: no faction fields for players (secret factions' ids/points must not leak)
            "locked_reason": (
                faction_gate.reason or npc_gate_message
                or quest_requirements.locked_reason(requirement_results.get(int(q.id), []))
            ) if status == 'available' and not bypass_requirements else None,
            # FEAT-219 §3.1 / §3.2 / §3.3
            "requirements": [r.as_dict() for r in requirement_results.get(int(q.id), [])],
            "turn_in_mode": turn_ins[int(q.id)]["mode"],
            "turn_in_npc_id": turn_ins[int(q.id)]["npc_id"],
            "turn_in_npc_name": turn_ins[int(q.id)]["npc_name"],
            "reward_options": reward_options.get(int(q.id), []),
            # FEAT-221: time limit / retake rule / party flag / «Провал, если: …»
            "time_limit_minutes": q.time_limit_minutes,
            "retry_cooldown_minutes": q.retry_cooldown_minutes,
            "fail_is_final": bool(q.fail_is_final),
            "is_party": bool(q.is_party),
            "fail_conditions": fail_conditions,
            "is_world": quest_world.is_world(q),  # FEAT-227
            "rotates": pools.rotating.get(int(q.id)),  # FEAT-230
        })
        if board_fields:  # FEAT-222: where a board card is turned in
            available[-1].update({
                "turn_in_board_id": turn_ins[int(q.id)].get("board_id"),
                "turn_in_board_name": turn_ins[int(q.id)].get("board_name"),
                "turn_in_location_id": turn_ins[int(q.id)]["location_id"],
                "turn_in_location_name": turn_ins[int(q.id)]["location_name"],
            })

    return available


# -------------------------------
#   FEAT-222: quest boards — player side (access, notes, turn-ins)
# -------------------------------
MSG_BOARD_NOT_FOUND = "Доска не найдена"
MSG_LOCATION_NOT_FOUND = "Локация не найдена"


class BoardAccess(NamedTuple):
    locked: bool
    locked_reason: Optional[str]
    requirements: List[dict]


def board_conditions(board) -> List["quest_requirements.Requirement"]:
    """D4: the board's access conditions as requirements (dialogue-condition kinds); a `reputation_tier` record
    without `region_id` judges the board location's region (`board_id` param -> the quest anchor)."""
    raw = _parse_json(getattr(board, "access_conditions", None))
    out = []
    for record in (raw if isinstance(raw, list) else []):
        requirement = quest_requirements.requirement_from_dict(record, quest_requirements.DIALOGUE_CONDITION_KINDS)
        if requirement is None:
            continue
        if requirement.kind == quest_requirements.REQ_REPUTATION_TIER and not requirement.params.get("region_id"):
            requirement = quest_requirements.Requirement(
                requirement.kind, {**requirement.params, "board_id": int(board.id)})
        out.append(requirement)
    return out


async def board_access(session: AsyncSession, character_id: int, boards,
                       ctx: Optional["quest_requirements.RequirementContext"] = None) -> Dict[int, BoardAccess]:
    """D4: {board_id: BoardAccess(locked, locked_reason, requirements)} — the faction gate first (a secret
    faction is only «Закрыто», its name is not leaked), then the access conditions («Нужно: …»). One requirement
    context and one faction read for all boards."""
    boards = list(boards)
    ctx = ctx or quest_requirements.RequirementContext(session, character_id)
    faction_gates = await faction_read.quest_faction_gates(
        session, character_id, [(b.faction_id, b.min_faction_rank_id) for b in boards])
    # FEAT-245: «Где взять» of every quest named by the boards' conditions in one read
    await quest_requirements.prefetch_source_hints(
        ctx, [qid for b in boards for qid in quest_requirements.hint_quest_ids(board_conditions(b))])
    out: Dict[int, BoardAccess] = {}
    for board in boards:
        results = await quest_requirements.evaluate(ctx, board_conditions(board), dialogue=True)
        gate = faction_gates.gate(board.faction_id, board.min_faction_rank_id)
        reason = faction_read.LABEL_CLOSED if gate.hidden else gate.reason
        reason = reason or quest_requirements.locked_reason(results)
        out[int(board.id)] = BoardAccess(reason is not None, reason, [r.as_dict() for r in results])
    return out


async def active_board_quests(session: AsyncSession, board_ids) -> List[Quest]:
    """Active quests of these boards (objectives loaded), ordered by id like the NPC list."""
    ids = sorted({int(b) for b in board_ids})
    if not ids:
        return []
    return list((await session.execute(
        select(Quest).options(selectinload(Quest.objectives))
        .where(Quest.board_id.in_(ids), Quest.is_active == True,  # noqa: E712
               Quest.source_type == schemas.QUEST_SOURCE_BOARD, quest_world.gone_filter())  # FEAT-227
        .order_by(Quest.id.asc()))).scalars().all())


async def _wanted_mobs(session: AsyncSession, mob_ids) -> Dict[int, dict]:
    """D3 «Разыскивается»: {mob_template_id: {mob_id, name, avatar, tier}} — one read of the shared
    `mob_templates` table (character-service), no HTTP."""
    ids = sorted({int(m) for m in mob_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("wm", ids)
    rows = (await session.execute(
        text(f"SELECT id, name, avatar, tier FROM mob_templates WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): {"mob_id": int(r[0]), "name": r[1], "avatar": r[2], "tier": r[3]} for r in rows}


async def _board_card_extras(session: AsyncSession, quests, boards: Dict[int, "models.QuestBoard"]
                             ) -> Dict[int, dict]:
    """{quest_id: {source_type, board_id, customer, notice}} — the note look of each board quest.

    `customer.text` = what the note is signed with: `customer_text`, else the customer NPC's name, else the board
    name. `notice.style` = stored style or the read-time default (`style_is_default`); `seal_color` only for
    `seal` (NULL stored = red); `wanted` only for `wanted` with a `kill_mob` main objective (None = no portrait,
    e.g. the mob was deleted)."""
    quests = list(quests)
    styles = await effective_notice_styles(session, quests)
    wanted_ids = [q.id for q in quests if styles[int(q.id)] == schemas.QUEST_NOTICE_WANTED]
    mains = await main_objectives(session, wanted_ids) if wanted_ids else {}
    mob_of = {qid: target for qid, (otype, target) in mains.items()
              if otype == KILL_MOB_OBJECTIVE_TYPE and target is not None}
    mobs = await _wanted_mobs(session, mob_of.values())
    customer_names = await _character_names(session, [q.customer_npc_id for q in quests if q.customer_npc_id])
    out: Dict[int, dict] = {}
    for q in quests:
        qid = int(q.id)
        style = styles[qid]
        board = boards.get(int(q.board_id)) if q.board_id else None
        npc_name = customer_names.get(int(q.customer_npc_id)) if q.customer_npc_id else None
        out[qid] = {
            "source_type": schemas.QUEST_SOURCE_BOARD,
            "board_id": q.board_id,
            "customer": {
                "text": q.customer_text or npc_name or (board.name if board else None),
                "npc_id": q.customer_npc_id,
                "npc_name": npc_name,
            },
            "notice": {
                "style": style,
                "style_is_default": not q.notice_style,
                "seal_color": (q.seal_color or schemas.QUEST_SEAL_COLOR_DEFAULT)
                if style == schemas.QUEST_NOTICE_SEAL else None,
                "wanted": mobs.get(mob_of[qid]) if style == schemas.QUEST_NOTICE_WANTED and qid in mob_of else None,
            },
        }
    return out


async def board_gate_open(session: AsyncSession, character_id: int, location_id: int) -> bool:
    """D7: an open «Изучить доску» gate of the character in the location (any — the intent is targetless)."""
    return await check_action_gate(session, character_id, location_id, "board", None)


def _board_summary(board, access: BoardAccess, notes_count: int, ready_turn_ins: int) -> dict:
    return {
        "id": int(board.id), "name": board.name, "description": board.description,
        "sort_order": int(board.sort_order or 0),
        "locked": access.locked, "locked_reason": access.locked_reason, "requirements": access.requirements,
        "notes_count": notes_count, "ready_turn_ins": ready_turn_ins,
    }


async def _board_views(session: AsyncSession, character_id: int, boards) -> Tuple[List[dict], Dict[int, list]]:
    """([board summary], {board_id: [quest card]}) of switched-on boards — the cards are built once for all
    boards (`_quest_cards`, faction-hidden quests already left out), so `notes_count` is exactly what the board
    would show."""
    boards = list(boards)
    now = _utcnow()
    ctx = quest_requirements.RequirementContext(session, character_id, now)
    access = await board_access(session, character_id, boards, ctx)
    quests = await active_board_quests(session, [b.id for b in boards])
    cards = await _quest_cards(session, quests, character_id, now, board_fields=True, apply_pools=True)  # FEAT-230
    by_id = {int(q.id): q for q in quests}
    cards_by_board: Dict[int, list] = {}
    for card in cards:
        cards_by_board.setdefault(int(by_id[int(card["id"])].board_id), []).append(card)
    offers = await get_board_turn_in_offers(session, character_id, [b.id for b in boards])
    summaries = [
        _board_summary(b, access[int(b.id)], len(cards_by_board.get(int(b.id), [])),
                       sum(1 for o in offers.get(int(b.id), []) if o["ready"]))
        for b in boards
    ]
    if quests:
        extras = await _board_card_extras(session, quests, {int(b.id): b for b in boards})
        for card in cards:
            card.update(extras[int(card["id"])])
    return summaries, cards_by_board


async def _active_boards_of_location(session: AsyncSession, location_id: int) -> List["models.QuestBoard"]:
    return list((await session.execute(
        select(models.QuestBoard)
        .where(models.QuestBoard.location_id == location_id, models.QuestBoard.is_active == True)  # noqa: E712
        .order_by(models.QuestBoard.sort_order, models.QuestBoard.id))).scalars().all())


async def get_location_boards(session: AsyncSession, location_id: int, character_id: int) -> dict:
    """§3.3 `GET /{location_id}/boards`: {location_id, gate_open, boards: [summary]} — switched-on boards only.
    404 «Локация не найдена»."""
    if not await _row_exists(session, "SELECT id FROM Locations WHERE id = :id", {"id": location_id}):
        raise HTTPException(status_code=404, detail=MSG_LOCATION_NOT_FOUND)
    boards = await _active_boards_of_location(session, location_id)
    summaries, _cards = await _board_views(session, character_id, boards) if boards else ([], {})
    return {
        "location_id": int(location_id),
        "gate_open": await board_gate_open(session, character_id, location_id),
        "boards": summaries,
    }


async def quest_source(session: AsyncSession, quest_id: int) -> Optional[str]:
    """FEAT-223 D5: the quest's `source_type` ('npc' for a legacy NULL), None for an unknown quest."""
    row = (await session.execute(
        text("SELECT source_type FROM quests WHERE id = :id"), {"id": quest_id})).first()
    if row is None:
        return None
    return row[0] or schemas.QUEST_SOURCE_NPC


async def quest_is_board_sourced(session: AsyncSession, quest_id: int) -> bool:
    """D9: is the quest a board quest (`source_type = 'board'`)? False for an unknown quest."""
    return await quest_source(session, quest_id) == schemas.QUEST_SOURCE_BOARD


async def get_active_board(session: AsyncSession, board_id: int) -> Optional["models.QuestBoard"]:
    board = await get_board(session, board_id)
    return board if board is not None and board.is_active else None


async def get_board_quests(session: AsyncSession, board_id: int, character_id: int) -> dict:
    """§3.3 `GET /boards/{board_id}/quests`: {board, location_id, location_name, gate_open, quests}. `quests` is
    [] without the «Изучить доску» gate or on a locked board (the note texts are not leaked). 404 «Доска не
    найдена» for an unknown / switched-off board."""
    board = await get_active_board(session, board_id)
    if board is None:
        raise HTTPException(status_code=404, detail=MSG_BOARD_NOT_FOUND)
    location_id = int(board.location_id)
    summaries, cards = await _board_views(session, character_id, [board])
    summary = summaries[0]
    gate_open = await board_gate_open(session, character_id, location_id)
    location_name = (await session.execute(
        text("SELECT name FROM Locations WHERE id = :id"), {"id": location_id})).scalar()
    return {
        "board": summary,
        "location_id": location_id,
        "location_name": location_name,
        "gate_open": gate_open,
        "quests": cards.get(int(board.id), []) if gate_open and not summary["locked"] else [],
    }


MSG_PARTY_NOT_LEADER = "Групповое задание берёт лидер отряда"
MSG_PARTY_TOO_FEW = "Для группового задания нужен отряд хотя бы из двух участников, которым оно доступно"
MSG_PARTY_RACE = "Кто-то из отряда уже взял это задание — попробуйте снова"
MSG_PARTY_SKIP_HIDDEN = "задание недоступно"
PARTY_SKIPPED_JOINER = "; "


async def _take_block(session: AsyncSession, quest: Quest, character_id: int, now: datetime, *,
                      bypass_requirements: bool = False) -> Optional[HTTPException]:
    """Why this character may not take the quest now (the error the accept answers), None = may take it:
    faction gate (404 secret / 403), NPC reputation gate + requirements (403 «Нужно: …»), already active (400),
    completed / daily done today (400), retake cooldown / final failure (400, FEAT-221 §3.1.2).

    FEAT-224 D3: `bypass_requirements=True` (only the GM paths of `quest_assign`, an assignment with
    «игнорировать требования») checks «уже активно» alone — everything else is the GM's decision."""
    quest_id = int(quest.id)
    if bypass_requirements:
        return await _active_block(session, character_id, quest_id)
    # FEAT-205 §3.9: faction quest — secret faction & non-member -> 404, else members (from the rank) only -> 403
    if quest.faction_id:
        faction_gates = await faction_read.quest_faction_gates(
            session, character_id, [(quest.faction_id, quest.min_faction_rank_id)])
        faction_gate = faction_gates.gate(quest.faction_id, quest.min_faction_rank_id)
        if faction_gate.hidden:
            return HTTPException(status_code=faction_read.HIDDEN_STATUS, detail=faction_read.MSG_QUEST_NOT_FOUND)
        if faction_gate.reason:
            return HTTPException(status_code=faction_read.GATE_STATUS, detail=faction_gate.reason)

    # FEAT-197: the NPC's tier gate, region of the quest giver (403, unchanged text)
    locked = await reputation_read.npc_gate_failure(session, character_id, quest.npc_id) if quest.npc_id else None
    if not locked:
        # FEAT-219 §3.1: level, previous quests, quest reputation tier, fame — 403 «Нужно: …». Checked only
        # here: a quest already taken stays taken when a requirement stops being met later.
        results = (await quest_requirement_results(session, character_id, [quest]))[quest_id]
        locked = quest_requirements.locked_reason(results)
    if locked:
        return HTTPException(status_code=reputation_read.GATE_STATUS, detail=locked)

    active = await _active_block(session, character_id, quest_id)
    if active is not None:
        return active
    last = await _last_completions(session, character_id, quest_id)
    if quest_id in last and _completed_blocks(quest.quest_type, last[quest_id], quest_day_start()):
        detail = {QUEST_TYPE_DAILY: MSG_DAILY_DONE_TODAY, QUEST_TYPE_WEEKLY: MSG_WEEKLY_DONE}.get(
            quest.quest_type, MSG_QUEST_ALREADY_DONE)
        return HTTPException(status_code=400, detail=detail)
    # FEAT-221 §3.1.2: retake after a (penalising) failure
    retake = quest_failure.retake_block(
        quest.fail_is_final, quest.retry_cooldown_minutes,
        (await quest_failure.last_failures(session, character_id, [quest_id])).get(quest_id), now)
    if retake is not None:
        return HTTPException(status_code=400, detail=quest_failure.retake_message(retake))
    return None


async def _active_block(session: AsyncSession, character_id: int, quest_id: int) -> Optional[HTTPException]:
    """400 «already accepted» when the character holds an active row of the quest, else None."""
    active = (await session.execute(
        text("SELECT id FROM character_quests "
             "WHERE character_id = :cid AND quest_id = :qid AND status = 'active' LIMIT 1"),
        {"cid": character_id, "qid": quest_id},
    )).first()
    if active:
        return HTTPException(status_code=400, detail=MSG_QUEST_ALREADY_ACCEPTED)
    return None


async def _character_names(session: AsyncSession, character_ids) -> Dict[int, Optional[str]]:
    ids = sorted({int(c) for c in character_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("cn", ids)
    rows = (await session.execute(
        text(f"SELECT id, name FROM characters WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): r[1] for r in rows}


async def _new_character_quest(session: AsyncSession, quest: Quest, character_id: int, now: datetime,
                               party_run_id: Optional[int] = None, anchor_location_id: Optional[int] = None,
                               source_item_id: Optional[int] = None,
                               assignment_id: Optional[int] = None) -> CharacterQuest:
    """One `character_quests` row + its progress rows + the first stage (FEAT-220). Flushes, no commit;
    an IntegrityError (`uq_character_quest_active`) propagates. FEAT-223: `anchor_location_id` (item quests —
    D15) and `source_item_id` (the note read — D16). FEAT-224: `assignment_id` (given by a GM)."""
    objective_ids = [objective.id for objective in quest.objectives]
    # FEAT-221 §3.1: the limit covers the whole quest, fixed at accept (admin edits apply to new accepts);
    # FEAT-242: a daily / weekly quest gets 24 h / 7 d (own shorter limit wins) — missing it expires quietly
    deadline_at, quiet_expiry = quest_failure.accept_deadline(
        quest.quest_type, quest.time_limit_minutes, getattr(quest, "issue_items", None), now)
    cq = CharacterQuest(
        character_id=character_id,
        quest_id=quest.id,
        status='active',
        deadline_at=deadline_at,
        quiet_expiry=quiet_expiry,
        party_run_id=party_run_id,
        anchor_location_id=anchor_location_id,
        source_item_id=source_item_id,
        assignment_id=assignment_id,
    )
    session.add(cq)
    await session.flush()
    # Create progress entries for each objective
    for objective_id in objective_ids:
        session.add(CharacterQuestProgress(
            character_quest_id=cq.id,
            objective_id=objective_id,
            current_count=0,
            is_completed=False,
        ))
    # FEAT-220 §3.1: a staged quest starts on its first stage (history row via 'start', no notification)
    await session.flush()
    await quest_stages.seat_first_stage(session, cq.id, character_id, quest.id)
    return cq


async def _accept_anchor(session: AsyncSession, quest: Quest, character_id: int) -> Optional[int]:
    """FEAT-223 D15: the anchor written on the rows of an item (FEAT-224 D11: or personal) quest — the taker's
    (party: the leader's) current location at accept (used by journal turn-in; NPC / board turn-in resolve their
    own place). None otherwise."""
    if (quest.source_type or schemas.QUEST_SOURCE_NPC) not in quest_anchor.ROW_ANCHOR_SOURCES:
        return None
    value = (await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :id"), {"id": int(character_id)})).scalar()
    return int(value) if value is not None else None


async def accept_preflight(session: AsyncSession, quest_id: int, character_id: int, *,
                           bypass_requirements: bool = False) -> Quest:
    """FEAT-223 D6: the checks `accept_quest` does for the CALLER before writing anything — the quest exists and
    is active (404), the character exists (404), a party quest: the caller leads a party (403), `_take_block`
    for the caller — so the common refusals never touch a note. Raises the same HTTPExceptions as
    `accept_quest`; returns the quest. (The refresh of the caller's rows runs in `accept_quest` itself.)
    FEAT-224 D3: `bypass_requirements` is passed to `_take_block` (the party-leader rule is never bypassed)."""
    now = _utcnow()
    quest = await get_quest_by_id(session, quest_id)
    if not quest or not quest.is_active:
        raise HTTPException(status_code=404, detail="Квест не найден или неактивен")
    gone = await quest_world.gone_block(session, quest)  # FEAT-227: even for a GM «игнорировать требования»
    if gone is not None:
        raise gone
    if not await _row_exists(session, "SELECT id FROM characters WHERE id = :id", {"id": character_id}):
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if quest.is_party:
        party = await party_read.party_of(session, character_id)
        if party is None or int(party.leader_character_id) != int(character_id):
            raise HTTPException(status_code=403, detail=MSG_PARTY_NOT_LEADER)
    block = await _take_block(session, quest, character_id, now, bypass_requirements=bypass_requirements)
    if block is not None:
        raise block
    return quest


async def accept_quest(
    session: AsyncSession, quest_id: int, character_id: int, failures_out: Optional[list] = None,
    party_out: Optional[dict] = None, source_item_id: Optional[int] = None,
    bypass_requirements: bool = False, assignment_id: Optional[int] = None,
) -> CharacterQuest:
    """Accept a quest. Creates character_quest and progress entries.

    FEAT-218 R11/R12: old rows are never deleted (history of repeatables / dailies). At most one ACTIVE
    row per character and quest is enforced by `uq_character_quest_active` — a concurrent second accept
    hits the IntegrityError and gets the same 400 as a sequential one.

    FEAT-221: the character's rows are refreshed first (an overdue / doomed row is failed — committed, the
    failures go to `failures_out` for the after-commit notification — so it neither blocks nor counts);
    a penalising failure closes the quest for good (`fail_is_final`) or until the cooldown ends (400); a timed
    quest gets `deadline_at = now + time_limit_minutes`. A party quest (`is_party`) goes to
    `_accept_party_quest` (`party_out` gets the run, participants and skipped members).

    FEAT-224 D3: `bypass_requirements` (GM assignment with «игнорировать требования») keeps only «уже активно»
    from `_take_block`; `assignment_id` is written on every taken row. Both default off = unchanged."""
    now = _utcnow()
    failures = await quest_failure.refresh_character(session, character_id, now)
    if failures_out is not None:
        failures_out.extend(failures)
    # Verify quest exists and is active
    quest = await get_quest_by_id(session, quest_id)
    if not quest or not quest.is_active:
        raise HTTPException(status_code=404, detail="Квест не найден или неактивен")
    gone = await quest_world.gone_block(session, quest)  # FEAT-227: closed for the world / its target is dead
    if gone is not None:
        raise gone

    char_row = (await session.execute(
        text("SELECT id FROM characters WHERE id = :cid"), {"cid": character_id},
    )).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    if quest.is_party:
        return await _accept_party_quest(session, quest, character_id, now, failures_out, party_out,
                                         source_item_id=source_item_id, bypass_requirements=bypass_requirements,
                                         assignment_id=assignment_id)

    block = await _take_block(session, quest, character_id, now, bypass_requirements=bypass_requirements)
    if block is not None:
        raise block
    # FEAT-277: a limited item issued at accept must still have a free copy (409, nothing written)
    await quest_courier.reserve_issue_copies(getattr(quest, "issue_items", None))

    try:
        cq = await _new_character_quest(session, quest, character_id, now,
                                        anchor_location_id=await _accept_anchor(session, quest, character_id),
                                        source_item_id=source_item_id, assignment_id=assignment_id)
        # FEAT-229: issued items — pending grants in the SAME commit (delivered by the caller after it)
        await quest_courier.create_issue_grants(session, cq.id, character_id, quest.id,
                                                getattr(quest, "issue_items", None))
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=400, detail=MSG_QUEST_ALREADY_ACCEPTED)
    await session.refresh(cq)
    return cq


async def _accept_party_quest(
    session: AsyncSession, quest: Quest, leader_id: int, now: datetime, failures_out: Optional[list],
    party_out: Optional[dict], source_item_id: Optional[int] = None,
    bypass_requirements: bool = False, assignment_id: Optional[int] = None,
) -> CharacterQuest:
    """FEAT-221 §3.4.2: the party leader takes a party quest for the party.
    FEAT-224 D3: `bypass_requirements` applies to the leader and the members alike (never to the leader rule
    nor to the participant minimum); `assignment_id` goes on every participant row.

    403 «Групповое задание берёт лидер отряда» (not in a party / not its leader); the leader passes every
    check of a solo accept (raised as is); every other accepted member is refreshed and checked the same way —
    a member who may not take it is SKIPPED with the reason (no error); fewer than
    `PARTY_QUEST_MIN_PARTICIPANTS` participants -> 400 with the reasons. One transaction: the run row + a row
    per participant (same deadline, first stage, `party_run_id`); a concurrent accept by anyone of them ->
    400 «Кто-то из отряда уже взял это задание — попробуйте снова». Participants are fixed here (decision 12).
    `party_out` = {run_id, participants: [{character_id, name}], skipped: [{character_id, name, reason}]}."""
    party = await party_read.party_of(session, leader_id)
    if party is None or int(party.leader_character_id) != int(leader_id):
        raise HTTPException(status_code=403, detail=MSG_PARTY_NOT_LEADER)
    block = await _take_block(session, quest, leader_id, now, bypass_requirements=bypass_requirements)
    if block is not None:
        raise block
    names = await _character_names(session, party.members | {int(leader_id)})
    participants = [int(leader_id)]
    skipped: List[dict] = []
    for member_id in sorted(int(m) for m in party.members if int(m) != int(leader_id)):
        member_failures = await quest_failure.refresh_character(session, member_id, now)
        if failures_out is not None:
            failures_out.extend(member_failures)
        member_block = await _take_block(session, quest, member_id, now, bypass_requirements=bypass_requirements)
        if member_block is None:
            participants.append(member_id)
            continue
        reason = MSG_PARTY_SKIP_HIDDEN if member_block.status_code == faction_read.HIDDEN_STATUS \
            else str(member_block.detail)
        skipped.append({"character_id": member_id, "name": names.get(member_id), "reason": reason})
    if len(participants) < quest_party.PARTY_QUEST_MIN_PARTICIPANTS:
        detail = MSG_PARTY_TOO_FEW
        if skipped:
            detail += ": " + PARTY_SKIPPED_JOINER.join(
                f"{s['name'] or s['character_id']} — {s['reason']}" for s in skipped)
        raise HTTPException(status_code=400, detail=detail)

    anchor = await _accept_anchor(session, quest, leader_id)  # FEAT-223 D15: the leader's, on every row
    run = models.QuestPartyRun(quest_id=quest.id, party_id=int(party.party_id), leader_character_id=int(leader_id),
                               status=quest_party.RUN_ACTIVE, created_at=now)
    session.add(run)
    try:
        await session.flush()
        rows = {}
        for cid in sorted(participants):  # ascending: one insert / lock order for concurrent accepts
            rows[cid] = await _new_character_quest(
                session, quest, cid, now, party_run_id=int(run.id), anchor_location_id=anchor,
                source_item_id=source_item_id if cid == int(leader_id) else None, assignment_id=assignment_id)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=400, detail=MSG_PARTY_RACE)
    leader_cq = rows[int(leader_id)]
    await session.refresh(leader_cq)
    if party_out is not None:
        party_out.update({
            "run_id": int(run.id),
            "participants": [{"character_id": cid, "name": names.get(cid)} for cid in participants],
            "skipped": skipped,
        })
    return leader_cq


async def _objective_rows(session: AsyncSession, where: str, params: dict) -> list:
    """Objectives of character quests with their progress (a missing progress row reads as 0 / not done).
    Columns: cq_id, objective_id, progress_id, current_count, is_completed, description, objective_type,
    target_id, target_count, target_npc_id, params (FEAT-219), attempts_used, last_attempt_at (FEAT-225)."""
    return (await session.execute(
        text(f"""
            SELECT cq.id, qo.id, cqp.id, cqp.current_count, cqp.is_completed,
                   qo.description, qo.objective_type, qo.target_id, qo.target_count, qo.target_npc_id,
                   qo.params, cqp.attempts_used, cqp.last_attempt_at
            FROM character_quests cq
            JOIN quest_objectives qo ON qo.quest_id = cq.quest_id
            LEFT JOIN character_quest_progress cqp
                   ON cqp.character_quest_id = cq.id AND cqp.objective_id = qo.id
            WHERE {where}
            ORDER BY qo.sort_order ASC, qo.id ASC
        """),
        params,
    )).fetchall()


def _objective_state(row, held: Dict[int, int]) -> dict:
    """One objective as the player sees it: stored progress, or the live bag count for `collect`.
    FEAT-225 D7 / D12: params go through `schemas.public_objective_params` (a riddle's answers never reach a
    player — its params are None) and a riddle carries its `riddle` state block instead."""
    otype, target_id, target_count = row[6], row[7], int(row[8])
    current, done = int(row[3] or 0), bool(row[4])
    held_now = None
    if otype in HELD_OBJECTIVE_TYPES and target_id is not None:
        held_now = held.get(int(target_id), 0)
    if otype in LIVE_OBJECTIVE_TYPES:
        current, done = min(held_now or 0, target_count), (held_now or 0) >= target_count
    return {
        "objective_id": row[1],
        "progress_id": row[2],
        "description": row[5],
        "objective_type": otype,
        "target_id": target_id,
        "target_npc_id": row[9],
        "target_count": target_count,
        "current_count": current,
        "is_completed": done,
        "held": held_now,
        # FEAT-219: UI hints — whitelisted per type (FEAT-225: riddle -> None)
        "params": schemas.public_objective_params(otype, _parse_json(row[10])) if len(row) > 10 else None,
        "riddle": _riddle_state_of(row, done) if otype == schemas.QUEST_OBJECTIVE_RIDDLE else None,
        "escort": None,  # FEAT-253: filled by quest_escort.journal_blocks (journal only)
    }


def _riddle_state_of(row, done: bool) -> Optional[dict]:
    """FEAT-225 D12: the riddle block of an `_objective_rows` row (columns 10-12)."""
    import quest_riddles  # lazy: quest_riddles imports crud
    if len(row) <= 12:
        return None
    return quest_riddles.riddle_state(row[10], row[11], row[12], done, _utcnow())


def _past_stage_entries(path: List[dict], current_open: bool) -> List[dict]:
    """The passed part of a stage path ({stage_id, title, choice_text, entered_at, completed_at});
    `choice_text` = the dialogue answer given ON that stage (see `quest_stages.choices_made_on`).
    `current_open`: the last row is the current stage (not passed yet)."""
    choices = quest_stages.choices_made_on(path)
    passed = path[:-1] if current_open and path else path
    return [{"stage_id": p["stage_id"], "title": p["title"], "choice_text": choices[i],
             "entered_at": _as_datetime(p["entered_at"]), "completed_at": _as_datetime(p["completed_at"])}
            for i, p in enumerate(passed)]


async def _journal_stage_fields(session: AsyncSession, rows) -> Dict[int, dict]:
    """FEAT-220 §3.7 journal fields per character quest: has_stages, at_ending, current_stage, past_stages,
    stage_path (FEAT-258: from the current stage up to the first fork; None = hidden).
    `rows`: (cq_id, quest_id, ... , current_stage_id at index 13, ... , show_stages LAST). Future stages are sent
    only in `stage_path`."""
    staged = await _staged_quest_ids(session, [r[1] for r in rows])
    stages = await quest_stages.stage_details(session, [r[13] for r in rows if r[13] is not None])
    staged_cq = [int(r[0]) for r in rows if int(r[1]) in staged]
    paths = await quest_stages.stage_paths(session, staged_cq)
    graphs = await quest_stages.stage_graphs(session, staged) if staged else {}
    bonus_lists = {int(r[0]): ending_bonus_items(_own_stage(stages, r[13], r[1])) for r in rows}
    infos = await get_item_infos(session, [it["item_id"] for items in bonus_lists.values() for it in items])
    out: Dict[int, dict] = {}
    for r in rows:
        cq_id, quest_id = int(r[0]), int(r[1])
        if quest_id not in staged:
            out[cq_id] = {"has_stages": False, "at_ending": True, "current_stage": None, "past_stages": [],
                          "stage_path": None}
            continue
        stage = _own_stage(stages, r[13], quest_id)
        path = paths.get(cq_id, [])
        current_open = bool(path) and stage is not None and path[-1]["stage_id"] == stage["id"] \
            and path[-1]["completed_at"] is None
        past = _past_stage_entries(path, current_open)
        current = None
        stage_path = None
        if stage is not None:
            graph = graphs.get(quest_id)
            graph_stage = graph.by_id.get(stage["id"]) if graph else None
            if graph_stage is not None and r[36]:  # q.show_stages (FEAT-271 appended columns after it)
                stage_path = quest_stages.visible_path(graph, graph_stage)
            is_ending = stage["is_ending"]
            current = {
                "id": stage["id"], "number": len(past) + 1, "title": stage["title"],
                "description": stage["description"], "is_ending": is_ending,
                "ending_title": quest_stages.ending_label(stage) if is_ending else None,
                "awaiting_choice": bool(graph_stage and graph_stage.is_fork),
                "reward_currency": stage["reward_currency"] if is_ending else 0,
                "reward_exp": stage["reward_exp"] if is_ending else 0,
                "reward_items": _enrich_reward_list(bonus_lists[cq_id], infos),
            }
        out[cq_id] = {"has_stages": True, "at_ending": bool(stage and stage["is_ending"]),
                      "current_stage": current, "past_stages": past, "stage_path": stage_path}
    return out


async def get_active_quests(session: AsyncSession, character_id: int) -> List[dict]:
    """Get all active quests for a character with progress details (collect counted live from the bag).
    FEAT-221: an overdue row is not listed; + `deadline_at` (UTC), `seconds_left`, `time_limit_minutes`,
    `fail_conditions` (quest + current stage, [{kind, text}]) and `party` (task #3, None for solo rows)."""
    now = _utcnow()
    result = await session.execute(
        text(f"""
            SELECT cq.id, cq.quest_id, cq.status, cq.accepted_at,
                   q.title, q.description, q.quest_type, q.npc_id,
                   q.reward_currency, q.reward_exp, q.reward_items, q.turn_in_mode, q.turn_in_npc_id,
                   cq.current_stage_id,
                   cq.deadline_at, q.time_limit_minutes, q.fail_conditions, qs.fail_conditions,
                   cq.party_run_id, q.board_id, q.source_type, q.customer_text,
                   q.turn_in_board_id, q.place_location_id, cq.source_item_id, cq.anchor_location_id,
                   q.is_world, q.shadow_reward, qs.is_ending, qs.reward_shadow,
                   q.issue_items, q.fail_reputation_penalty, q.fail_shadow_penalty,
                   q.reward_title_id, qs.reward_title_id, cq.quiet_expiry,
                   q.show_stages, qs.wanted_region_id, qs.wanted_country_id, qs.wanted_points
            FROM character_quests cq
            JOIN quests q ON cq.quest_id = q.id
            LEFT JOIN quest_stages qs ON qs.id = cq.current_stage_id AND qs.quest_id = cq.quest_id
            WHERE cq.character_id = :cid AND cq.status = 'active' AND {quest_stages.NOT_OVERDUE_SQL}
            ORDER BY cq.accepted_at DESC, cq.id DESC
        """),
        {"cid": character_id, quest_stages.DEADLINE_NOW_PARAM: now},
    )
    rows = result.fetchall()
    if not rows:
        return []

    # FEAT-220: objectives of the current stage only (stageless: all)
    objective_rows = await _objective_rows(
        session, f"cq.character_id = :cid AND cq.status = 'active' AND {quest_stages.STAGE_SCOPE_SQL}",
        {"cid": character_id})
    held = await held_item_counts(session, character_id, [
        r[7] for r in objective_rows if r[6] in HELD_OBJECTIVE_TYPES])
    by_cq: Dict[int, List[dict]] = {}
    for r in objective_rows:
        state = _objective_state(r, held)
        state.pop("progress_id")
        by_cq.setdefault(r[0], []).append(state)
    # FEAT-253: the «Сопроводить жителя» block of every escort objective
    await quest_escort.journal_blocks(session, character_id, rows, by_cq)

    reward_lists = {row[0]: parse_reward_items(row[10]) for row in rows}
    courier_refs = {row[0]: _CourierRef(row[30], row[31], row[32]) for row in rows}  # FEAT-229
    item_infos = await get_item_infos(
        session, [ri["item_id"] for items in reward_lists.values() for ri in items]
        + quest_courier.issued_item_ids(courier_refs.values()))
    # FEAT-219 §3.2 / §3.3: where each quest is turned in + its reward variants
    turn_ins = await resolve_turn_ins(
        session, [_TurnInRef(row[1], row[11], row[12], row[7], row[19], row[22], row[20]) for row in rows])
    # FEAT-222: the board a board quest came from (+ its location), even when switched off
    source_boards = await board_rows(session, [row[19] for row in rows if row[19]])
    reward_options = await reward_options_by_quest(session, [row[1] for row in rows])
    stage_fields = await _journal_stage_fields(session, rows)
    timer_fields = await _journal_failure_fields(session, character_id, rows, now)
    # FEAT-223 D16: the note read / the place of the «находка»
    source_extras = await quest_source_extras(session, [(row[0], row[20], row[1], row[24], row[23]) for row in rows])
    gm_fields = await gm_journal_fields(session, [row[0] for row in rows])  # FEAT-224 D10
    # FEAT-233: the titles this turn-in would give now (the quest's + the reached ending's)
    journal_titles = {row[0]: ending_title_ids(_TitleRef(row[33]), {"is_ending": bool(row[28]),
                                                                    "reward_title_id": row[34]}) for row in rows}
    journal_title_names = await title_names(session, [t for ids in journal_titles.values() for t in ids]) or {}
    # FEAT-271: the «розыск» this turn-in would put on the character now (the reached ending's)
    journal_wanted = {}
    for row in rows:
        spec = ending_wanted({"is_ending": bool(row[28]), "wanted_region_id": row[37], "wanted_country_id": row[38],
                              "wanted_points": int(row[39]) if row[39] is not None else None})
        journal_wanted[row[0]] = await wanted_read(session, spec) if spec else None

    return [{
        **timer_fields[int(row[0])],
        **journal_turn_in_fields(turn_ins[int(row[1])]),
        **stage_fields[int(row[0])],
        "reward_options": reward_options.get(int(row[1]), []),
        "id": row[0],
        "quest_id": row[1],
        "status": row[2],
        "accepted_at": row[3],
        "title": row[4],
        "description": row[5],
        "quest_type": row[6],
        "npc_id": row[7],
        "reward_currency": row[8],
        "reward_exp": row[9],
        "reward_items": _enrich_reward_list(reward_lists[row[0]], item_infos),
        "objectives": by_cq.get(row[0], []),
        **_journal_source_fields(row[20], row[19], row[21], source_boards),
        **source_extras[row[0]],
        **gm_fields[int(row[0])],
        "is_world": bool(row[26]),  # FEAT-227
        # FEAT-228: the shadow this turn-in would give now (the reached ending's own value replaces the quest's)
        "reward_shadow": ending_shadow(_ShadowRef(row[27]), {"is_ending": bool(row[28]), "reward_shadow": row[29]}),
        "reward_titles": [{"id": t, "name": journal_title_names[t]}
                          for t in journal_titles[row[0]] if t in journal_title_names],  # FEAT-233
        "reward_wanted": journal_wanted[row[0]],  # FEAT-271
        **quest_courier.card_fields(courier_refs[row[0]], item_infos),  # FEAT-229
    } for row in rows]


class _TitleRef:
    """FEAT-233: a quest-like holder of `reward_title_id` for :func:`ending_title_ids` on raw rows."""
    __slots__ = ("reward_title_id",)

    def __init__(self, reward_title_id):
        self.reward_title_id = reward_title_id


class _CourierRef:
    """FEAT-229: a quest-like holder of the courier columns for `quest_courier.card_fields` on raw rows."""
    __slots__ = ("issue_items", "fail_reputation_penalty", "fail_shadow_penalty")

    def __init__(self, issue_items, fail_reputation_penalty, fail_shadow_penalty):
        self.issue_items = issue_items
        self.fail_reputation_penalty = fail_reputation_penalty
        self.fail_shadow_penalty = fail_shadow_penalty


class _ShadowRef:
    """FEAT-228: a quest-like holder of `shadow_reward` for :func:`ending_shadow` on raw rows."""
    __slots__ = ("shadow_reward",)

    def __init__(self, shadow_reward):
        self.shadow_reward = shadow_reward


SOURCE_ITEM_FALLBACK_NAME = "записка"


async def quest_source_extras(session: AsyncSession, entries) -> Dict:
    """FEAT-223 D16: {key: {source_item_id, source_item_name, source_location_id, source_location_name}} for
    `entries` = [(key, source_type, quest_id, source_item_id, place_location_id)]. Item quests: the note read at
    take (else the first linked item, else «записка»); place quests: the location of the «находка»."""
    entries = list(entries)
    item_quests = [e[2] for e in entries if e[1] == schemas.QUEST_SOURCE_ITEM and not e[3]]
    links = await source_item_links(session, item_quests) if item_quests else {}
    item_ids = [e[3] for e in entries if e[1] == schemas.QUEST_SOURCE_ITEM and e[3]] + \
        [ids[0] for ids in links.values() if ids]
    infos = await get_item_infos(session, item_ids) if item_ids else {}
    places = await location_names(session, [e[4] for e in entries if e[1] == schemas.QUEST_SOURCE_PLACE and e[4]])
    out: Dict = {}
    for key, source_type, quest_id, source_item_id, place_id in entries:
        extra = {"source_item_id": None, "source_item_name": None,
                 "source_location_id": None, "source_location_name": None}
        if source_type == schemas.QUEST_SOURCE_ITEM:
            item_id = int(source_item_id) if source_item_id else (links.get(int(quest_id)) or [None])[0]
            name = infos.get(int(item_id), (None, None))[0] if item_id else None
            extra.update(source_item_id=int(item_id) if item_id else None,
                         source_item_name=name or SOURCE_ITEM_FALLBACK_NAME)
        elif source_type == schemas.QUEST_SOURCE_PLACE and place_id:
            extra.update(source_location_id=int(place_id), source_location_name=places.get(int(place_id)))
        out[key] = extra
    return out


async def gm_journal_fields(session: AsyncSession, character_quest_ids) -> Dict[int, dict]:
    """FEAT-224 D10: {cq_id: {assigned_by_gm, gm_signature, gm_message}} for every id — rows taken through a GM
    assignment (`character_quests.assignment_id`, any source) carry the constant signature «Летописец» and the
    GM's message. Never the moderator's identity. One query."""
    ids = sorted({int(i) for i in character_quest_ids})
    out = {i: {"assigned_by_gm": False, "gm_signature": None, "gm_message": None} for i in ids}
    if not ids:
        return out
    placeholders, params = _in_params("gm", ids)
    linked = {int(r[0]): int(r[1]) for r in (await session.execute(
        text(f"SELECT id, assignment_id FROM character_quests WHERE id IN ({placeholders}) "
             f"AND assignment_id IS NOT NULL"), params)).fetchall()}
    if not linked:
        return out  # the common case: nothing given by a GM — the assignments table is not read
    a_placeholders, a_params = _in_params("ga", sorted(set(linked.values())))
    messages = {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, message FROM quest_assignments WHERE id IN ({a_placeholders})"), a_params)).fetchall()}
    for cq_id, assignment_id in linked.items():
        out[cq_id] = {"assigned_by_gm": True, "gm_signature": schemas.GM_SIGNATURE,
                      "gm_message": messages.get(assignment_id)}
    return out


def _journal_source_fields(source_type, board_id, customer_text, boards: Dict[int, dict]) -> dict:
    """FEAT-222 journal fields: where a board quest came from (board + its location) and the customer."""
    board = boards.get(int(board_id)) if board_id else None
    return {
        "source_type": source_type or schemas.QUEST_SOURCE_NPC,
        "board_id": int(board_id) if board_id else None,
        "board_name": board["name"] if board else None,
        "board_location_id": board["location_id"] if board else None,
        "board_location_name": board["location_name"] if board else None,
        "customer_text": customer_text,
    }


async def _journal_failure_fields(session: AsyncSession, character_id: int, rows, now: datetime) -> Dict[int, dict]:
    """FEAT-221 journal fields per character quest: deadline_at (aware UTC), seconds_left (server-computed),
    time_limit_minutes, fail_conditions (quest + current stage, as the player sees them), party (§3.4: the run's
    participants, current leader, who may turn it in; None for solo rows).
    `rows`: get_active_quests rows (deadline at 14, limit 15, quest / stage fail conditions 16 / 17, run 18)."""
    ctx = None
    out: Dict[int, dict] = {}
    blocks = await quest_party.party_blocks(
        session, [r[18] for r in rows if len(r) > 18 and r[18] is not None], character_id, now)
    for r in rows:
        deadline = _as_datetime(r[14])
        conditions = quest_failure.parse_conditions(r[16]) + quest_failure.parse_conditions(r[17])
        texts: List[dict] = []
        if conditions:
            ctx = ctx or quest_requirements.RequirementContext(session, character_id, now)
            anchor = None  # FEAT-223 D15: item / place quests (the row's accept-time anchor); FEAT-224: personal
            if len(r) > 25 and r[20] in quest_anchor.SOURCELESS_ANCHOR_SOURCES:
                anchor = quest_anchor.AnchorRef(r[20], None, None, r[23], r[11], r[12], r[22], r[25])
            texts = await quest_failure.condition_texts(
                ctx, conditions, r[7], r[19] if len(r) > 19 else None, anchor)  # FEAT-222: board anchor
        out[int(r[0])] = {
            "deadline_at": quest_failure.as_utc(deadline),
            "seconds_left": max(0, int((deadline - now).total_seconds())) if deadline is not None else None,
            "time_limit_minutes": r[15],
            # FEAT-242: the deadline is the daily / weekly limit — missing it removes the quest without a penalty
            "expires_quietly": bool(r[35]) if len(r) > 35 else False,
            "fail_conditions": texts,
            "party": blocks.get(int(r[18])) if len(r) > 18 and r[18] is not None else None,
        }
    return out


async def update_quest_progress(
    session: AsyncSession,
    character_id: int,
    quest_id: int,
    objective_id: int,
    increment: int = 1,
    failures_out: Optional[list] = None,
) -> Optional[dict]:
    """
    Update progress on a quest objective (internal route).
    Returns updated progress info or None if not found.

    FEAT-221 §3.4.4: the character's party runs are synced with `party_members` first (as the event engine
    does) — a participant who left the party drops out (``party_left``) and his progress counts for nobody.
    The failures are committed and appended to `failures_out` (for ``quest_notify.notify_failures``).
    """
    failures = await quest_party.sync_character_runs(session, character_id, _utcnow())
    if failures:
        await session.commit()
        if failures_out is not None:
            failures_out.extend(failures)
    row = (await session.execute(
        text(f"""
            SELECT cqp.id, qo.target_count, cq.id, cqp.is_completed
            FROM character_quests cq
            JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id
            JOIN quest_objectives qo ON qo.id = cqp.objective_id
            WHERE cq.character_id = :cid AND cq.quest_id = :qid AND cq.status = 'active'
              AND cqp.objective_id = :oid
              AND qo.objective_type <> :riddle
              AND {quest_stages.STAGE_SCOPE_SQL}
              AND {quest_stages.NOT_OVERDUE_SQL}
        """),
        {"cid": character_id, "qid": quest_id, "oid": objective_id, quest_stages.DEADLINE_NOW_PARAM: _utcnow(),
         "riddle": schemas.QUEST_OBJECTIVE_RIDDLE},
    )).first()
    if not row:
        # also: an objective of another stage than the current one (FEAT-220) / overdue (FEAT-221);
        # FEAT-225: a riddle is solved only by the player's answer (answer route) or a moderator tick
        return None
    progress_id, target_count, cq_id, was_done = row[0], int(row[1]), row[2], bool(row[3])

    # FEAT-221 §3.4.3: a party row mirrors the write to the same objective of every active row of its run
    # (a solo row: just itself)
    opened = []
    for t_cq, _t_char, t_pid, _t_count, t_done in await quest_party.progress_mirror_rows(session, progress_id):
        await session.execute(SQL_ADVANCE_PROGRESS, {"inc": increment, "target": target_count, "pid": t_pid})
        if not t_done:
            opened.append({"character_quest_id": t_cq, "just_completed": True})
    if opened:  # FEAT-220 §3.2.1: the stage advance in the same transaction
        await _advance_stages_of(session, opened)
    await session.commit()

    prog_row = (await session.execute(
        text("SELECT current_count, is_completed FROM character_quest_progress WHERE id = :pid"),
        {"pid": progress_id},
    )).first()
    if not prog_row:
        return None

    return {
        "objective_id": objective_id,
        "current_count": prog_row[0],
        "is_completed": bool(prog_row[1]),
        "target_count": target_count,
    }


async def check_quest_completable(session: AsyncSession, character_id: int, quest_id: int) -> Optional[dict]:
    """
    Can the character's active quest be turned in?

    FEAT-218: stored objectives must be completed; `collect` is counted live from the bag (one requirement
    per item — two collect objectives on the same item need both amounts). Returns None without an active
    quest, else {character_quest_id, all_completed, collect_items: [{item_id, quantity}],
    shortages: [{item_id, required, held}]} — `all_completed` is False when anything is missing;
    `shortages` lists the bag items that are short (only meaningful when the stored objectives are done).
    """
    # FEAT-221 §3.1.1: an overdue row is not completable — unless its turn-in was reserved before the deadline
    # (less than TURN_IN_RESERVATION_MINUTES ago): a turn-in started in time always finishes
    now = _utcnow()
    cq_row = (await session.execute(
        text("""
            SELECT cq.id, cq.accepted_at, cq.current_stage_id, cq.deadline_at, cq.party_run_id
            FROM character_quests cq
            WHERE cq.character_id = :cid AND cq.quest_id = :qid AND cq.status = 'active'
              AND (cq.deadline_at IS NULL OR cq.deadline_at > :now OR cq.turn_in_started_at > :reserved_after)
        """),
        {"cid": character_id, "qid": quest_id, "now": now,
         "reserved_after": now - timedelta(minutes=quest_failure.TURN_IN_RESERVATION_MINUTES)},
    )).first()
    if not cq_row:
        return None
    cq_id = cq_row[0]
    # FEAT-220 §3.2.2: a staged quest is turned in only on an ending stage, and only that stage's
    # objectives count (stageless: one implicit stage = at the ending)
    stage = await quest_stage_state(session, quest_id, cq_row[2])

    rows = await _objective_rows(session, f"cq.id = :cqid AND {quest_stages.STAGE_SCOPE_SQL}", {"cqid": cq_id})
    stored_done = all(bool(r[4]) for r in rows if r[6] not in LIVE_OBJECTIVE_TYPES)
    required: Dict[int, int] = {}
    for r in rows:
        if r[6] in LIVE_OBJECTIVE_TYPES and r[7] is not None:
            required[int(r[7])] = required.get(int(r[7]), 0) + int(r[8])
    held = await held_item_counts(session, character_id, required.keys())
    shortages = [
        {"item_id": item_id, "required": need, "held": held.get(item_id, 0)}
        for item_id, need in required.items() if held.get(item_id, 0) < need
    ]
    return {
        "character_quest_id": cq_id,
        "accepted_at": cq_row[1],
        "all_completed": stored_done and not shortages and stage["at_ending"],
        "stored_completed": stored_done,
        "collect_items": [{"item_id": item_id, "quantity": need} for item_id, need in required.items()],
        "shortages": shortages,
        # FEAT-220
        "has_stages": stage["has_stages"],
        "at_ending": stage["at_ending"],
        "stage_id": stage["stage_id"],
        "stage": stage["stage"],
        "deadline_at": _as_datetime(cq_row[3]),  # FEAT-221: a timed row is reserved before the take
        "party_run_id": int(cq_row[4]) if cq_row[4] is not None else None,  # FEAT-221 §3.4.5
    }


async def quest_stage_state(session: AsyncSession, quest_id: int, current_stage_id: Optional[int]) -> dict:
    """FEAT-220: {has_stages, at_ending, stage_id, stage (quest_stages.stage_details row | None)} of one
    character quest. Stageless -> at_ending True. A staged quest whose holder is not seated / sits on a
    deleted stage is not at an ending (the admin save reconciles such holders)."""
    has_stages = bool((await session.execute(
        text("SELECT 1 FROM quest_stages WHERE quest_id = :q LIMIT 1"), {"q": int(quest_id)})).first())
    if not has_stages:
        return {"has_stages": False, "at_ending": True, "stage_id": None, "stage": None}
    stage = None
    if current_stage_id is not None:
        stage = (await quest_stages.stage_details(session, [current_stage_id])).get(int(current_stage_id))
        if stage is not None and stage["quest_id"] != int(quest_id):
            stage = None
    return {"has_stages": True, "at_ending": bool(stage and stage["is_ending"]),
            "stage_id": stage["id"] if stage else None, "stage": stage}


# FEAT-218 review: operation / idempotency keys must not rest on AUTO_INCREMENT ids alone — the ledger and
# inventory's item_operation_receipts outlive our tables, and after a rebuild the ids restart and would
# collide with old keys (an old receipt would "replay" a grant that never happened). Every key below is built
# from a UUID or from the id plus the row's own acceptance time and character.
def _stamp(value) -> str:
    """accepted_at (datetime from MySQL, string from SQLite) -> 'YYYYMMDDHHMMSS'."""
    if isinstance(value, datetime):
        return value.strftime("%Y%m%d%H%M%S")
    return re.sub(r"\D", "", str(value or ""))[:14] or "0"


def collect_take_key(character_id: int, character_quest_id: int, accepted_at,
                     stage_id: Optional[int] = None) -> str:
    """Operation key of the collect take of one character quest (inventory-service replays it).
    FEAT-220: a staged quest keys the take per ending stage — after a branch switch the other ending's
    collect items are a different take (stageless keys unchanged)."""
    key = f"quest_collect:{int(character_id)}:{int(character_quest_id)}:{_stamp(accepted_at)}"
    return key if stage_id is None else f"{key}:s{int(stage_id)}"


def deliver_take_key(character_id: int, progress_id: int, accepted_at) -> str:
    """Operation key of the item take of one `deliver` objective."""
    return f"quest_deliver:{int(character_id)}:{int(progress_id)}:{_stamp(accepted_at)}"


def reward_grant_op_key(grant_key: str) -> str:
    """Inventory operation key of one reward grant row (its UUID `grant_key`)."""
    return f"quest_reward:grant:{grant_key}"


def dialogue_gift_key(character_id: int, claim_key: str) -> str:
    """Ledger / inventory key of a dialogue gift: the node's stable claim_key (UUID) per character."""
    return f"dialogue_gift:{int(character_id)}:{claim_key}"


async def collect_take_started(session: AsyncSession, take_key: str) -> bool:
    """Was this collect take already sent? (marker in `quest_event_receipts`)"""
    return (await session.execute(
        text("SELECT 1 FROM quest_event_receipts WHERE source_key = :k"), {"k": take_key},
    )).first() is not None


async def clear_take_started(session: AsyncSession, take_key: str) -> None:
    """FEAT-259: drop the "take sent" marker — inventory-service answered that nothing was taken. Commits."""
    await session.execute(text("DELETE FROM quest_event_receipts WHERE source_key = :k"), {"k": take_key})
    await session.commit()


async def mark_collect_take_started(session: AsyncSession, take_key: str) -> None:
    """Commit the "take sent" marker BEFORE the HTTP take (a collect turn-in, FEAT-259: a `deliver` hand-over). If the
    turn-in then fails after inventory took the
    items, the next turn-in skips the local bag pre-check (the bag is already empty) and lets the take replay
    with the same key — no double take, and the quest is not locked forever."""
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    await session.execute(text(f"{insert} INTO quest_event_receipts (source_key) VALUES (:k)"), {"k": take_key})
    await session.commit()


# FEAT-221 (QA #7): one party participant at a time hands in a run's `deliver` objective — the claim is taken
# BEFORE the HTTP take, so a second participant is refused before inventory-service takes anything. Released
# when the hand-in ends; a claim left behind by a crash is taken over after this many seconds.
PARTY_DELIVERY_CLAIM_STALE_SECONDS = 120


def party_delivery_claim_key(run_id: int, objective_id: int) -> str:
    """Claim key (row of `quest_event_receipts`) of one `deliver` objective of one party run."""
    return f"quest_deliver_claim:{int(run_id)}:{int(objective_id)}"


async def claim_party_delivery(session: AsyncSession, run_id: int, objective_id: int) -> Optional[str]:
    """Take the run's hand-in claim of this objective. Returns the key, or None while another hand-in of the
    run holds it (a stale claim is taken over). Commits."""
    key = party_delivery_claim_key(run_id, objective_id)
    now = _utcnow()
    await session.execute(
        text("DELETE FROM quest_event_receipts WHERE source_key = :k AND created_at < :stale"),
        {"k": key, "stale": now - timedelta(seconds=PARTY_DELIVERY_CLAIM_STALE_SECONDS)})
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    result = await session.execute(
        text(f"{insert} INTO quest_event_receipts (source_key, created_at) VALUES (:k, :now)"),
        {"k": key, "now": now})
    await session.commit()
    return key if result.rowcount == 1 else None


async def release_party_delivery(session: AsyncSession, key: str) -> None:
    """Drop a hand-in claim (whatever happened to the hand-in). Commits."""
    await session.rollback()
    await session.execute(text("DELETE FROM quest_event_receipts WHERE source_key = :k"), {"k": key})
    await session.commit()


_UNSET = object()


async def complete_quest_record(session: AsyncSession, character_quest_id: int,
                                expected_stage_id=_UNSET) -> bool:
    """Mark an ACTIVE character_quest as completed (conditional, no commit).

    FEAT-181: returns False when the row is no longer active — a concurrent completion
    already took it — so the caller pays nothing. The caller commits.

    FEAT-220 §3.2.3: with `expected_stage_id` (None = stageless) the claim also requires the holder to be
    still on that stage — a branch switch racing the turn-in -> False, nothing paid; on success the ending
    is stored in `ending_stage_id` (and the open stage-history row is closed by the caller).
    """
    sql = "UPDATE character_quests SET status = 'completed', completed_at = NOW()"
    params: dict = {"cqid": character_quest_id}
    where = "WHERE id = :cqid AND status = 'active'"
    if expected_stage_id is not _UNSET:
        if expected_stage_id is None:
            where += " AND current_stage_id IS NULL"
        else:
            sql += ", ending_stage_id = :stage"
            where += " AND current_stage_id = :stage"
            params["stage"] = int(expected_stage_id)
    result = await session.execute(text(f"{sql} {where}"), params)
    return result.rowcount > 0


async def character_quest_state(session: AsyncSession, character_quest_id: int) -> Optional[Tuple[str, Optional[int]]]:
    """(status, current_stage_id) of a character quest — a fresh read (call after a rollback)."""
    row = (await session.execute(
        text("SELECT status, current_stage_id FROM character_quests WHERE id = :cq"),
        {"cq": character_quest_id})).first()
    return None if row is None else (row[0], row[1])


def _quest_event_types(event_type: str, meta: dict) -> List[str]:
    """FEAT-218 R2: the objective types one event advances. One `kill_mob` per defeated mob fans out to
    kill_mob / kill_mob_any / defeat_any (+ kill_mob_tier with a tier); `defeat_npc` to defeat_npc /
    defeat_any. collect / deliver / custom events are ignored (R5/R7/R8)."""
    if event_type in QUEST_EVENTS_IGNORED:
        return []
    if event_type == "kill_mob":
        types = ["kill_mob", "kill_mob_any", "defeat_any"]
        if meta.get("tier"):
            types.append("kill_mob_tier")
        return types
    if event_type == "defeat_npc":
        return ["defeat_npc", "defeat_any"]
    if event_type in QUEST_DIRECT_EVENTS:
        return [event_type]
    return []


def _objective_params(raw) -> dict:
    """`quest_objectives.params` -> dict (MySQL JSON via text() and SQLite give a string)."""
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _meta_int(meta: dict, key: str) -> Optional[int]:
    value = meta.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _rp_post_params_match(params: dict, meta: dict) -> bool:
    """FEAT-219 rp_post: length >= min_chars; with `intent` the post must carry that intent (and the
    intent target among its targets when `intent_target_id` is set)."""
    chars = _meta_int(meta, "chars") or 0
    if chars < int(params.get("min_chars") or QUEST_RP_POST_DEFAULT_MIN_CHARS):
        return False
    intent = params.get("intent")
    if not intent:
        return True
    want_target = params.get("intent_target_id")
    for gate in meta.get("intents") or []:
        if not isinstance(gate, dict) or gate.get("action_type") != intent:
            continue
        if want_target is None:
            return True
        try:
            if int(want_target) in {int(t) for t in (gate.get("targets") or [])}:
                return True
        except (TypeError, ValueError):
            continue
    return False


def _params_match(objective_type: str, params: dict, meta: dict, region_of_event) -> bool:
    """FEAT-219 §3.4: per-type params filters. `region_of_event` = region of meta.location_id (or None)."""
    if not params:
        return objective_type != "rp_post" or _rp_post_params_match({}, meta)
    if objective_type in QUEST_PLACE_FILTERED_TYPES:
        if params.get("location_id") is not None:
            return _meta_int(meta, "location_id") == int(params["location_id"])
        if params.get("region_id") is not None:
            return region_of_event is not None and region_of_event == int(params["region_id"])
        return True
    if objective_type == "rp_post":
        return _rp_post_params_match(params, meta)
    if objective_type == "craft_item":
        return params.get("profession_id") is None or _meta_int(meta, "profession_id") == int(params["profession_id"])
    if objective_type == "gather_resource":
        return params.get("skill_slug") is None or meta.get("skill_slug") == params["skill_slug"]
    if objective_type in ("escort_caravan", "deliver_cargo"):
        for key in ("from_region_id", "to_region_id"):
            if params.get(key) is not None and _meta_int(meta, key) != int(params[key]):
                return False
        return True
    return True


def _post_objective_selected(objective_id, meta: dict) -> bool:
    """FEAT-237 strict mode: an `rp_post` / post-counter event advances only the objectives its post was written
    for (`meta.quest_objective_ids`, chosen by the author). No list (old clients, other emitters) = nothing."""
    if objective_id is None:
        return False
    selected = set()
    for raw in (meta.get("quest_objective_ids") or []) if isinstance(meta, dict) else []:
        if isinstance(raw, bool):
            continue
        try:
            selected.add(int(raw))
        except (TypeError, ValueError):
            continue
    try:
        return int(objective_id) in selected
    except (TypeError, ValueError):
        return False


_rp_post_selected = _post_objective_selected  # stage-1 name


def _objective_matches(objective_type: str, obj_target_id, target_id, meta: dict,
                       params: Optional[dict] = None, region_of_event: Optional[int] = None,
                       objective_id=None) -> bool:
    # FEAT-237: checked here — BEFORE the party branch of `_advance_matching_objectives` — so an unselected
    # objective never advances nor mirrors to the party; the length / intent checks below stay (defence in depth).
    if objective_type in POST_SELECTED_OBJECTIVE_TYPES and not _post_objective_selected(objective_id, meta):
        return False
    # FEAT-257: a counted conversation names the objectives it was about — a stage opened meanwhile is not closed
    if objective_type == "talk_to" and isinstance(meta, dict) and "quest_objective_ids" in meta \
            and not _post_objective_selected(objective_id, meta):
        return False
    if objective_type == "kill_mob_tier":
        target_ok = obj_target_id is None or MOB_TIER_CODES.get(meta.get("tier")) == obj_target_id
    elif objective_type in QUEST_TARGETED_TYPES:
        target_ok = obj_target_id is None or target_id == obj_target_id
    else:
        target_ok = True  # kill_mob_any, defeat_any, write_posts, write_chars, escort/cargo — no target
    return target_ok and _params_match(objective_type, params or {}, meta, region_of_event)


def _needs_event_region(objective_type: str, params: dict) -> bool:
    return objective_type in QUEST_PLACE_FILTERED_TYPES and params.get("region_id") is not None


async def _event_region(session: AsyncSession, meta: dict, region_cache: Optional[dict]) -> Optional[int]:
    """Region of the event's meta.location_id (cached per batch); None without a location / region."""
    location_id = _meta_int(meta, "location_id")
    if location_id is None:
        return None
    if region_cache is not None and location_id in region_cache:
        return region_cache[location_id]
    region_id, _country_id = await econ_ledger.resolve_location(session, location_id)
    if region_cache is not None:
        region_cache[location_id] = region_id
    return region_id


async def _advance_matching_objectives(
    session: AsyncSession,
    character_id: int,
    event_type: str,
    increment: int = 1,
    target_id: int | None = None,
    meta: dict | None = None,
    region_cache: Optional[dict] = None,
    party_state: Optional[dict] = None,
) -> list[dict]:
    """Advance every matching unfinished objective of the character's active quests. No commit.

    FEAT-219: params-aware (location / region filters of kill types, rp_post / craft / gather / escort /
    cargo params); `region_cache` = {location_id: region_id} shared by one batch. FEAT-221: an overdue row
    never progresses (events after the deadline do not count, even before the row is formally failed). Every updated row also
    carries `character_id`, `character_quest_id`, `quest_id`, `description` and `just_completed` (this call
    flipped it to done — the notification collector reads it).

    FEAT-221 §3.4.3 party rows: the run is synced against the party once per `party_state` (a participant who
    left fails, his deeds stop counting; failures -> `party_state["failures"]`); a group deed (`meta.group_ref`)
    counts once per run (receipt `qpr:{run}:{ref}`, claimed on the first matching objective of this event); the
    write is mirrored to the same objective of every active row of the run (ascending ids), each mirrored row
    reported as its own update (per-member notifications, stage advance)."""
    meta = meta if isinstance(meta, dict) else {}
    matching_types = _quest_event_types(event_type, meta)
    if not matching_types or increment is None or increment < 1:
        return []

    now = _utcnow()
    placeholders, params = _in_params("ot", matching_types)
    params["cid"] = character_id
    rows = (await session.execute(
        text(f"""
            SELECT cqp.id, qo.id, qo.objective_type, qo.target_id, qo.target_count, cqp.current_count,
                   qo.params, cq.id, cq.quest_id, qo.description, cq.party_run_id
            FROM character_quest_progress cqp
            JOIN character_quests cq ON cq.id = cqp.character_quest_id
            JOIN quest_objectives qo ON qo.id = cqp.objective_id
            WHERE cq.character_id = :cid
              AND cq.status = 'active'
              AND cqp.is_completed = 0
              AND qo.objective_type IN ({placeholders})
              AND {quest_stages.STAGE_SCOPE_SQL}
              AND {quest_stages.NOT_OVERDUE_SQL}
        """),
        {**params, quest_stages.DEADLINE_NOW_PARAM: now},
    )).fetchall()

    updated = []
    region_of_event: Optional[int] = None
    region_loaded = False
    run_claims: Dict[int, bool] = {}  # FEAT-221: group-deed receipt per run, for THIS event
    if party_state is None:
        party_state = {}
    for (progress_id, objective_id, objective_type, obj_target_id, obj_target_count, current_count,
         raw_params, cq_id, quest_id, description, run_id) in rows:
        obj_params = _objective_params(raw_params)
        if _needs_event_region(objective_type, obj_params) and not region_loaded:
            region_of_event = await _event_region(session, meta, region_cache)
            region_loaded = True
        if not _objective_matches(objective_type, obj_target_id, target_id, meta, obj_params, region_of_event,
                                  objective_id=objective_id):
            continue
        if run_id is not None:
            updated += await _advance_party_objective(
                session, int(run_id), int(cq_id), int(objective_id), objective_type, int(obj_target_count),
                increment, int(quest_id), description, meta, now, run_claims, party_state)
            continue
        result = await session.execute(
            SQL_ADVANCE_PROGRESS, {"inc": increment, "target": obj_target_count, "pid": progress_id})
        if result.rowcount == 0:
            continue  # finished concurrently
        new_count = min(int(current_count) + increment, int(obj_target_count))
        done = new_count >= obj_target_count
        updated.append({
            "objective_id": objective_id,
            "objective_type": objective_type,
            "current_count": new_count,
            "target_count": obj_target_count,
            "is_completed": done,
            "character_id": int(character_id),
            "character_quest_id": cq_id,
            "quest_id": quest_id,
            "description": description,
            "just_completed": done,  # the row was open (is_completed = 0) before this write
        })
    return updated


async def _advance_party_objective(
    session: AsyncSession, run_id: int, cq_id: int, objective_id: int, objective_type: str, target_count: int,
    increment: int, quest_id: int, description, meta: dict, now: datetime, run_claims: Dict[int, bool],
    party_state: dict,
) -> List[dict]:
    """FEAT-221 §3.4.3: one matched objective of a party row -> membership sync (once per `party_state`),
    group-deed receipt (once per run and event), mirrored `SQL_ADVANCE_PROGRESS` to every active row of the
    run. Returns the update rows (one per row that changed)."""
    synced = party_state.setdefault("synced", set())
    if run_id not in synced:
        synced.add(run_id)
        party_state.setdefault("failures", []).extend(await quest_party.sync_run(session, run_id, now))
    targets = await quest_party.mirror_targets(session, run_id, objective_id, now)
    if not any(t[0] == cq_id for t in targets):
        return []  # the acting participant dropped out (left the party / failed): his deeds no longer count
    receipt = quest_party.group_receipt_key(run_id, meta.get("group_ref"))
    if receipt is not None:
        if run_id not in run_claims:
            run_claims[run_id] = await _claim_event_key(session, receipt)
        if not run_claims[run_id]:
            return []  # the same group deed was already counted for this run (another participant's event)
    out = []
    for t_cq, t_char, t_pid, t_count, t_done in targets:
        if t_done:
            continue
        result = await session.execute(
            SQL_ADVANCE_PROGRESS, {"inc": increment, "target": target_count, "pid": t_pid})
        if result.rowcount == 0:
            continue
        new_count = min(t_count + increment, target_count)
        done = new_count >= target_count
        out.append({
            "objective_id": objective_id, "objective_type": objective_type, "current_count": new_count,
            "target_count": target_count, "is_completed": done, "character_id": t_char,
            "character_quest_id": t_cq, "quest_id": quest_id, "description": description,
            "just_completed": done,
        })
    return out


TRANSITION_KIND_FAILED = "failed"  # = quest_notify.KIND_FAILED (no import: quest_notify imports crud)


def _failure_transitions(failures: List[dict]) -> List[dict]:
    """FEAT-221: failures riding on a transitions list (`quest_notify.notify_transitions` routes kind 'failed')."""
    return [{**f, "kind": TRANSITION_KIND_FAILED} for f in failures]


async def auto_progress_quests(
    session: AsyncSession,
    character_id: int,
    event_type: str,
    increment: int = 1,
    target_id: int | None = None,
    meta: dict | None = None,
    transitions_out: Optional[list] = None,
) -> list[dict]:
    """
    Advance quest objectives of a character for one game event and commit.

    Events: kill_mob (target_id = mob_template_id, meta.tier), defeat_npc (NPC character id),
    defeat_any, kill_mob_any (legacy), visit_location / write_post_in_location /
    write_chars_in_location (location id), write_posts, write_chars (increment = char count),
    talk_to (npc id), complete_quest (quest id). collect / deliver / custom are ignored.

    Returns list of updated objectives.

    FEAT-220: when an objective got done, the stage advance (§3.2.1) runs before the commit; its stage
    transitions go to `transitions_out` (the return value keeps its contract: objective rows only).
    """
    party_state: dict = {}
    updated = await _advance_matching_objectives(
        session, character_id, event_type, increment, target_id, meta, party_state=party_state)
    failures = party_state.get("failures") or []
    if updated or failures:
        stage_transitions = await _advance_stages_of(session, updated)
        if transitions_out is not None:
            transitions_out.extend(stage_transitions)
            transitions_out.extend(_failure_transitions(failures))  # FEAT-221: party sync inside the engine
        await session.commit()
    return updated


async def _advance_stages_of(session: AsyncSession, rows: list, graphs: Optional[dict] = None) -> List[dict]:
    """FEAT-220 §3.2.1: stage advance for the character quests in which `rows` completed an objective."""
    cq_ids = {int(r["character_quest_id"]) for r in rows if r.get("just_completed")}
    if not cq_ids:
        return []
    return await quest_stages.advance_stages(session, cq_ids, graphs)


def _event_field(event, name, default=None):
    return event.get(name, default) if isinstance(event, dict) else getattr(event, name, default)


async def _claim_event_key(session: AsyncSession, key: str) -> bool:
    """FEAT-219: per-event receipt in `quest_event_receipts` (same transaction as the progress). False when
    the key was seen before — also a second copy inside the same batch."""
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    result = await session.execute(
        text(f"{insert} INTO quest_event_receipts (source_key) VALUES (:k)"), {"k": key})
    return result.rowcount == 1


# -------------------------------
#   FEAT-237: QUESTS THROUGH GATES (posts written for chosen rp_post objectives)
# -------------------------------
MSG_POST_QUEST_UNAVAILABLE = "Задание недоступно для этого поста"
MSG_POST_QUEST_NOT_HERE = "Задание «{title}» нельзя засчитать в этом посте"
MSG_POST_QUEST_NEEDS_INTENT = "Для задания «{title}» отметьте в посте действие «{label}»{target}"
RP_POST_EVENT_KEY = "rpq:{post_id}:{objective_id}"
POST_COUNTER_EVENT_KEY = "rpc:{post_id}:{objective_id}"  # stage 1b: a selected counter objective


async def eligible_post_quest_objectives(session: AsyncSession, character_id: int, location_id: int,
                                         now: Optional[datetime] = None) -> List[dict]:
    """FEAT-237 3.1.2 — the single source of truth for «which quest objectives can this post count for»:
    the character's unfinished `rp_post` objectives of active quests on the current stage, not overdue, whose
    location is this one (or none). Sorted by quest title, then objective order. Party membership is NOT
    synced here (the engine still drops a participant who left).

    Stage 1b: + the post counters (`write_posts` / `write_chars` anywhere, `write_post_in_location` /
    `write_chars_in_location` only in their location or with none) — same scope; their `min_chars` is the
    POST_COUNTER_RESERVE_CHARS a selected counter chip adds to the post's budget, no intent."""
    now = now or _utcnow()
    types = ("rp_post",) + POST_COUNTER_OBJECTIVE_TYPES
    type_ph, type_params = _in_params("pqt", list(types))
    free_ph, free_params = _in_params("pqf", list(LOCATIONLESS_COUNTER_TYPES))
    rows = (await session.execute(
        text(f"""
            SELECT qo.id, cq.id, cq.quest_id, q.title, qo.description, qo.params,
                   cqp.current_count, qo.target_count, cq.party_run_id, qo.objective_type
            FROM character_quest_progress cqp
            JOIN character_quests cq ON cq.id = cqp.character_quest_id
            JOIN quest_objectives qo ON qo.id = cqp.objective_id
            JOIN quests q ON q.id = cq.quest_id
            WHERE cq.character_id = :cid
              AND cq.status = 'active'
              AND cqp.is_completed = 0
              AND qo.objective_type IN ({type_ph})
              AND (qo.objective_type IN ({free_ph}) OR qo.target_id IS NULL OR qo.target_id = :loc)
              AND {quest_stages.STAGE_SCOPE_SQL}
              AND {quest_stages.NOT_OVERDUE_SQL}
            ORDER BY q.title, qo.sort_order, qo.id
        """),
        {**type_params, **free_params, "cid": int(character_id), "loc": int(location_id),
         quest_stages.DEADLINE_NOW_PARAM: now},
    )).fetchall()
    out = []
    for (objective_id, cq_id, quest_id, title, description, raw_params, current, target, run_id,
         objective_type) in rows:
        params = _objective_params(raw_params)
        counter = objective_type in POST_COUNTER_OBJECTIVE_TYPES
        intent_target = None if counter else params.get("intent_target_id")
        out.append({
            "objective_id": int(objective_id),
            "objective_type": objective_type,
            "character_quest_id": int(cq_id),
            "quest_id": int(quest_id),
            "quest_title": title,
            "description": description,
            "min_chars": (POST_COUNTER_RESERVE_CHARS if counter
                          else int(params.get("min_chars") or QUEST_RP_POST_DEFAULT_MIN_CHARS)),
            "intent": None if counter else (params.get("intent") or None),
            "intent_target_id": int(intent_target) if intent_target is not None else None,
            "current_count": int(current or 0),
            "target_count": int(target or 1),
            "party": run_id is not None,
        })
    return out


async def _intent_target_names(session: AsyncSession, location_id: int, pairs) -> Dict[Tuple[str, int], str]:
    """{(intent, target_id): name} via the moderation resolver (characters / nodes / dungeons / caravans).
    Best effort: an unknown target simply has no name."""
    pairs = [(at, int(t)) for at, t in pairs if at and t is not None]
    if not pairs:
        return {}
    gates: Dict[str, list] = {}
    for at, t in pairs:
        bucket = gates.setdefault(at, [])
        if t not in bucket:
            bucket.append(t)
    item = {"location_id": location_id,
            "gates": [{"action_type": at, "targets": tg} for at, tg in gates.items()]}
    await _resolve_gate_targets(session, [item])
    out = {}
    for at, resolved in (item.get("targets_resolved") or {}).items():
        for r in resolved:
            if r.get("id") is not None and r.get("name"):
                out[(at, int(r["id"]))] = r["name"]
    return out


async def post_quest_options(session: AsyncSession, character_id: int, location_id: int) -> List[dict]:
    """FEAT-237 3.1.3: the composer chips — eligible objectives + the resolved name of a required intent target."""
    options = await eligible_post_quest_objectives(session, character_id, location_id)
    names = await _intent_target_names(
        session, location_id, [(o["intent"], o["intent_target_id"]) for o in options])
    for o in options:
        o["intent_target_name"] = (names.get((o["intent"], o["intent_target_id"]))
                                   if o["intent_target_id"] is not None else None)
    return options


def _gate_has_intent(gate_list, intent: str, intent_target_id) -> bool:
    for g in gate_list or []:
        if g.get("action_type") != intent:
            continue
        if intent_target_id is None or intent in TARGETLESS_GATE_TYPES:
            return True
        if int(intent_target_id) in {int(t) for t in (g.get("targets") or []) if t is not None}:
            return True
    return False


async def select_post_quest_objectives(session: AsyncSession, character_id: int, location_id: int,
                                       objective_ids, gate_list) -> List[dict]:
    """FEAT-237 3.1.4 steps 1–2: the objectives a new post claims. Ids are deduplicated; every one must be
    eligible here (else 400 — the title only when it is the character's own quest, nothing leaks), and an
    objective with a required intent needs that intent (and its target) among the post's gates (400).
    Returns the eligible rows in the requested order (their `min_chars` feed the budget, step 3)."""
    ids: List[int] = []
    for raw in objective_ids or []:
        value = int(raw)
        if value not in ids:
            ids.append(value)
    if not ids:
        return []
    eligible = {o["objective_id"]: o for o in
                await eligible_post_quest_objectives(session, character_id, location_id)}
    missing = [i for i in ids if i not in eligible]
    if missing:
        placeholders, params = _in_params("oid", missing)
        own = (await session.execute(
            text(f"""
                SELECT qo.id, q.title FROM quest_objectives qo
                JOIN quests q ON q.id = qo.quest_id
                WHERE qo.id IN ({placeholders})
                  AND EXISTS (SELECT 1 FROM character_quests cq
                              WHERE cq.quest_id = q.id AND cq.character_id = :cid)
            """),
            {**params, "cid": int(character_id)},
        )).fetchall()
        titles = {int(r[0]): r[1] for r in own}
        for i in missing:
            if i in titles:
                raise HTTPException(status_code=400, detail=MSG_POST_QUEST_NOT_HERE.format(title=titles[i]))
        raise HTTPException(status_code=400, detail=MSG_POST_QUEST_UNAVAILABLE)
    selected = [eligible[i] for i in ids]
    for o in selected:
        intent = o["intent"]
        if not intent or _gate_has_intent(gate_list, intent, o["intent_target_id"]):
            continue
        target = ""
        if o["intent_target_id"] is not None and intent not in TARGETLESS_GATE_TYPES:
            names = await _intent_target_names(session, location_id, [(intent, o["intent_target_id"])])
            name = names.get((intent, o["intent_target_id"]))
            target = f" с целью «{name}»" if name else " с нужной целью"
        raise HTTPException(status_code=400, detail=MSG_POST_QUEST_NEEDS_INTENT.format(
            title=o["quest_title"], label=GATE_LABELS_NOMINATIVE.get(intent, intent), target=target))
    return selected


async def record_post_quest_objectives(session: AsyncSession, post_id: int, character_id: int,
                                       selected: List[dict], post_obj=None) -> List[int]:
    """FEAT-237 3.1.4 step 4: `post_quest_objectives` rows of a just-created post (one commit). The post is
    already accepted, so a failure is logged and returns [] — and then no quest event is emitted for them.
    `post_obj` (the created ORM post) is reloaded after the rollback, which expires it — the caller still
    serialises it into the response."""
    if not selected:
        return []
    try:
        for o in selected:
            session.add(models.PostQuestObjective(
                post_id=int(post_id), character_id=int(character_id),
                character_quest_id=int(o["character_quest_id"]), objective_id=int(o["objective_id"]),
            ))
        await session.commit()
    except Exception as e:
        logger.warning(f"post_quest_objectives insert failed for post {post_id}: {e}")
        try:
            await session.rollback()
            if post_obj is not None:
                await session.refresh(post_obj)
        except Exception:
            pass
        return []
    return [int(o["objective_id"]) for o in selected]


def _objective_chip_min_chars(objective_type: str, raw_params) -> int:
    """The characters ONE chip of this objective adds to a post's budget — the `min_chars` of
    `eligible_post_quest_objectives` (rp_post: its params / the default; counters: the 300 reserve)."""
    if objective_type in POST_COUNTER_OBJECTIVE_TYPES:
        return POST_COUNTER_RESERVE_CHARS
    return int(_objective_params(raw_params).get("min_chars") or QUEST_RP_POST_DEFAULT_MIN_CHARS)


def _objective_chip_intent(objective_type: str, raw_params) -> dict:
    """FEAT-244: the gate ONE chip of this objective requires — `intent` / `intent_target_id` as in
    `eligible_post_quest_objectives` (counters require none). Feeds `quest_gate_overlap`."""
    if objective_type in POST_COUNTER_OBJECTIVE_TYPES:
        return {"intent": None, "intent_target_id": None}
    params = _objective_params(raw_params)
    target = params.get("intent_target_id")
    return {"intent": params.get("intent") or None,
            "intent_target_id": int(target) if target is not None else None}


async def post_recorded_quest_objectives(session: AsyncSession, post_id: int) -> List[dict]:
    """FEAT-243: the chips a post already holds (`post_quest_objectives`), whatever their state now (a completed
    objective still costs its characters) — rows shaped like the eligible ones for the budget / char share."""
    rows = (await session.execute(
        text("SELECT objective_id, character_quest_id FROM post_quest_objectives WHERE post_id = :pid ORDER BY id"),
        {"pid": int(post_id)},
    )).fetchall()
    if not rows:
        return []
    placeholders, params = _in_params("rqo", [int(r[0]) for r in rows])
    objectives = {int(r[0]): (r[1], r[2]) for r in (await session.execute(
        text(f"SELECT id, objective_type, params FROM quest_objectives WHERE id IN ({placeholders})"), params,
    )).fetchall()}
    out = []
    for objective_id, cq_id in rows:
        objective_type, raw_params = objectives.get(int(objective_id), (None, None))
        otype = objective_type or "rp_post"
        out.append({"objective_id": int(objective_id), "character_quest_id": int(cq_id),
                    "objective_type": otype, "min_chars": _objective_chip_min_chars(otype, raw_params),
                    **_objective_chip_intent(otype, raw_params)})
    return out


async def post_skill_use_count(session: AsyncSession, post_id: int) -> int:
    """FEAT-243: skills used in a post (each one is a 300-character «Навык» gate of its budget)."""
    return int((await session.execute(
        text("SELECT COUNT(*) FROM post_skill_uses WHERE post_id = :pid"), {"pid": int(post_id)},
    )).scalar() or 0)


def _quest_id_list(objective_ids) -> List[int]:
    ids: List[int] = []
    for raw in objective_ids or []:
        value = int(raw)
        if value not in ids:
            ids.append(value)
    return ids


async def _quests_taken_after(session: AsyncSession, rows: List[dict], post_created_at) -> List[dict]:
    """FEAT-243: the rows whose character quest was accepted AFTER the post was published (compared in SQL —
    both are naive DB timestamps)."""
    if not rows:
        return []
    placeholders, params = _in_params("tcq", [int(o["character_quest_id"]) for o in rows])
    late = {int(r[0]) for r in (await session.execute(
        text(f"SELECT id FROM character_quests WHERE id IN ({placeholders}) AND accepted_at > :created"),
        {**params, "created": post_created_at},
    )).fetchall()}
    return [o for o in rows if int(o["character_quest_id"]) in late]


async def select_added_post_quest_objectives(session: AsyncSession, post_row, recorded: List[dict],
                                             objective_ids, gate_list, is_owner: bool) -> List[dict]:
    """FEAT-243: the quest chips an edit ADDS to a post. `objective_ids` = the full chip set wanted (None = no
    change). Every recorded chip must be in it (400, add-only); the new ones need the author (403), the add
    window (403, `quest_window` of the locked post row — evaluated by the DB), the publication eligibility
    (`select_post_quest_objectives` on the post's location with its granted gates — 400) and a quest accepted
    no later than the post (400). Returns the eligible rows of the new chips."""
    if objective_ids is None:
        return []
    wanted = _quest_id_list(objective_ids)
    recorded_ids = {int(o["objective_id"]) for o in recorded}
    if not recorded_ids.issubset(set(wanted)):
        raise HTTPException(status_code=400, detail=MSG_POST_QUEST_REMOVE)
    new_ids = [i for i in wanted if i not in recorded_ids]
    if not new_ids:
        return []
    if not is_owner:
        raise HTTPException(status_code=403, detail=MSG_POST_QUEST_NOT_OWNER)
    if not post_row.quest_window:
        raise HTTPException(status_code=403, detail=MSG_POST_QUEST_ADD_WINDOW)
    selected = await select_post_quest_objectives(
        session, int(post_row.character_id), int(post_row.location_id), new_ids, gate_list)
    if any(o["objective_type"] in CHAR_COUNT_OBJECTIVE_TYPES for o in recorded):
        twice = [o for o in selected if o.get("objective_type") in CHAR_COUNT_OBJECTIVE_TYPES]
        if twice:
            raise HTTPException(status_code=400,
                                detail=MSG_POST_QUEST_CHARS_TWICE.format(title=twice[0]["quest_title"]))
    late = await _quests_taken_after(session, selected, post_row.created_at)
    if late:
        raise HTTPException(status_code=400, detail=MSG_POST_QUEST_TAKEN_AFTER.format(title=late[0]["quest_title"]))
    return selected


def edit_added_quest_events(location_id: int, char_count: int, granted_gates, budget_gates, post_id: int,
                            all_rows: List[dict], new_rows: List[dict], skill_reserve: int = 0) -> List[dict]:
    """FEAT-243: the quest events of chips added by an edit — `post_quest_events` over the post's WHOLE chip set
    (so new `write_chars*` chips get the share they would have had with all chips at publication), kept only for
    the new chips. The post never holds old `write_chars*` chips here (`select_added_post_quest_objectives`
    refuses a second batch), so the split is over the new ones only — no character is credited twice. `granted_gates` (the post's `action_gates`) are the intents an rp_post event carries; the
    extra cost of pending / requested gates (`budget_gates` minus them) is reserved like the skills."""
    reserved = max(0, int(skill_reserve)) + max(
        0, gate_symbol_total(budget_gates) - gate_symbol_total(granted_gates))
    new_ids = {int(o["objective_id"]) for o in new_rows}
    events = post_quest_events(location_id, char_count, granted_gates, post_id, all_rows, reserved)
    return [e for e in events if int((e.get("meta") or {}).get("quest_objective_ids", [0])[0]) in new_ids]


async def post_quest_options_for_edit(session: AsyncSession, character_id: int, location_id: int,
                                      post_id: int) -> List[dict]:
    """FEAT-243: the chips an edit of `post_id` may add — the composer chips minus the ones the post already
    holds and the quests taken after it. 404 for a post of another character / location."""
    post = (await session.execute(
        text("SELECT character_id, location_id, created_at FROM posts WHERE id = :pid"), {"pid": int(post_id)},
    )).fetchone()
    if not post or int(post.character_id) != int(character_id) or int(post.location_id) != int(location_id):
        raise HTTPException(status_code=404, detail="Пост не найден")
    recorded = {int(o["objective_id"]) for o in await post_recorded_quest_objectives(session, post_id)}
    options = [o for o in await post_quest_options(session, character_id, location_id)
               if o["objective_id"] not in recorded]
    late = {id(o) for o in await _quests_taken_after(session, options, post.created_at)}
    options = [o for o in options if id(o) not in late]
    # FEAT-244 (review): whether the post HOLDS the gate unit the chip requires (target included) — the edit modal
    # knows only gate counts, so without this it would take a chip needing another target as covered by its gate
    held = await gate_list_for_post(session, post_id)
    for o in options:
        o["intent_held"] = (not o["intent"]) or _gate_has_intent(held, o["intent"], o["intent_target_id"])
    return options


def _selected_post_objectives(selected) -> List[dict]:
    """`selected` items: eligible rows (dicts with objective_type / min_chars) or bare ids (= rp_post)."""
    out = []
    for item in selected or []:
        if isinstance(item, dict):
            out.append({"objective_id": int(item["objective_id"]),
                        "objective_type": item.get("objective_type") or "rp_post",
                        "min_chars": int(item.get("min_chars") or 0),
                        "intent": item.get("intent") or None,
                        "intent_target_id": item.get("intent_target_id")})
        else:
            out.append({"objective_id": int(item), "objective_type": "rp_post", "min_chars": 0,
                        "intent": None, "intent_target_id": None})
    return out


def post_char_counter_share(char_count: int, gates, selected, reserved_chars: int = 0) -> int:
    """FEAT-237 stage 1b: the characters ONE selected `write_chars*` chip gets — the post's length minus the
    gates' summed cost, the selected rp_post minimums and POST_COUNTER_RESERVE_CHARS per selected
    `write_posts*` chip, split evenly between the selected `write_chars*` chips (floor). The budget
    (`required_symbols_for_post`) guarantees >= POST_COUNTER_RESERVE_CHARS each; 0 without such chips."""
    rows = _selected_post_objectives(selected)
    n_chars = sum(1 for o in rows if o["objective_type"] in CHAR_COUNT_OBJECTIVE_TYPES)
    if not n_chars:
        return 0
    # FEAT-244: a gate an rp_post chip requires is inside that chip's minimum — charged once, as in the budget
    gate_cost = gate_symbol_total(gates) - quest_gate_overlap(gates, rows)
    rp_min = sum(o["min_chars"] for o in rows if o["objective_type"] == "rp_post")
    n_posts = sum(1 for o in rows if o["objective_type"] in POST_COUNT_OBJECTIVE_TYPES)
    # FEAT-238: `reserved_chars` = the «Навык» gates of the post (300 per skill) — not free characters either
    free = int(char_count) - gate_cost - rp_min - POST_COUNTER_RESERVE_CHARS * n_posts - max(0, int(reserved_chars))
    return max(0, free // n_chars)


def post_quest_events(location_id: int, char_count: int, gates: list, post_id: Optional[int] = None,
                      selected_objective_ids=None, reserved_chars: int = 0) -> List[dict]:
    """FEAT-218/219/237: quest events of one created RP post — ONLY for the objectives selected in it.
    `rp_post`: one event per selected objective (receipt `rpq:{post}:{objective}`). Stage 1b counters, one event
    per selected objective (receipt `rpc:{post}:{objective}`): `write_posts*` +1, `write_chars*` their share of
    the free characters (`post_char_counter_share`). No selection — no events at all (strict mode).
    `selected_objective_ids`: the eligible rows recorded for the post (bare ids are taken as rp_post)."""
    events = []
    rows = _selected_post_objectives(selected_objective_ids)
    intents = [{"action_type": g["action_type"], "targets": list(g.get("targets") or [])} for g in (gates or [])]
    share = post_char_counter_share(char_count, gates, rows, reserved_chars)
    for o in rows:
        objective_id, otype = o["objective_id"], o["objective_type"]
        if otype == "rp_post":
            event = {"event_type": "rp_post", "target_id": location_id,
                     "meta": {"chars": char_count,
                              "intents": [dict(i, targets=list(i["targets"])) for i in intents],
                              "quest_objective_ids": [objective_id]}}
            key = RP_POST_EVENT_KEY
        elif otype in POST_COUNTER_OBJECTIVE_TYPES:
            increment = 1 if otype in POST_COUNT_OBJECTIVE_TYPES else share
            if increment < 1:
                continue
            event = {"event_type": otype, "increment": increment,
                     "meta": {"quest_objective_ids": [objective_id]}}
            if otype not in LOCATIONLESS_COUNTER_TYPES:
                event["target_id"] = location_id
            key = POST_COUNTER_EVENT_KEY
        else:
            continue
        if post_id is not None:
            event["source_key"] = key.format(post_id=int(post_id), objective_id=objective_id)
        events.append(event)
    return events


async def quest_marks_for_posts(session: AsyncSession, post_ids: list) -> Dict[int, List[dict]]:
    """FEAT-237 3.1.6: {post_id: [{quest_title, objective_id}]} for a feed — one batch query. Best effort:
    a failed read gives no marks (the feed must not break on a badge)."""
    if not post_ids:
        return {}
    try:
        placeholders, params = _in_params("pid", [int(p) for p in post_ids])
        rows = (await session.execute(
            text(f"""
                SELECT pqo.post_id, pqo.objective_id, q.title, qo.objective_type, qo.params
                FROM post_quest_objectives pqo
                JOIN quest_objectives qo ON qo.id = pqo.objective_id
                JOIN quests q ON q.id = qo.quest_id
                WHERE pqo.post_id IN ({placeholders})
                ORDER BY pqo.post_id, pqo.id
            """),
            params,
        )).fetchall()
    except Exception as e:
        logger.warning(f"quest_marks_for_posts failed: {e}")
        return {}
    out: Dict[int, List[dict]] = {}
    for pid, objective_id, title, objective_type, raw_params in rows or []:
        # FEAT-243: + the chip's type and characters — the edit modal charges recorded chips in its budget
        otype = objective_type or "rp_post"
        out.setdefault(int(pid), []).append({"quest_title": title, "objective_id": int(objective_id),
                                             "objective_type": otype,
                                             "min_chars": _objective_chip_min_chars(otype, raw_params),
                                             # FEAT-244: the gate the chip required (inside its minimum)
                                             **_objective_chip_intent(otype, raw_params)})
    return out


VISIT_LOCATION_EVENT = "visit_location"


async def clear_discovery_dismissals(session: AsyncSession, character_id: int, location_id: int) -> int:
    """FEAT-223 D10: an arrival in L clears «Пройти мимо» of the character's place quests of L (no commit;
    portable SQL). Skipped — no write at all — when the location has no place quest (the common case)."""
    if (await session.execute(
            text("SELECT id FROM quests WHERE source_type = :place AND place_location_id = :l LIMIT 1"),
            {"l": int(location_id), "place": schemas.QUEST_SOURCE_PLACE})).first() is None:
        return 0
    result = await session.execute(text(
        "UPDATE character_quest_discoveries SET dismissed_at = NULL "
        "WHERE character_id = :c AND dismissed_at IS NOT NULL AND quest_id IN "
        "(SELECT id FROM quests WHERE source_type = :place AND place_location_id = :l)"),
        {"c": int(character_id), "l": int(location_id), "place": schemas.QUEST_SOURCE_PLACE})
    return int(result.rowcount or 0)


async def process_quest_event_batch(session: AsyncSession, source_key: Optional[str], events,
                                    transitions: Optional[list] = None, arrivals: Optional[list] = None) -> dict:
    """FEAT-218: many quest events in ONE transaction. With a `source_key` (e.g. "battle:123") the
    receipt row is written first — a replay (or a concurrent duplicate, which waits on the PK) finds it
    and changes nothing: {"duplicate": True, "updated": 0, "skipped": 0}.

    FEAT-219: an event with its own `source_key` is counted once (receipt per event; a repeated key ->
    the event is skipped, `skipped` counts them). `transitions` (optional list) collects the objectives
    this batch completed — the caller hands it to `quest_notify` AFTER the commit.
    FEAT-220: + the stage transitions (kind 'stage'); stages advance after each event.
    FEAT-223 D10: a `visit_location` event (an arrival) also clears the «Пройти мимо» of the place quests of that
    location; `arrivals` (optional list) collects (character_id, location_id) for `quest_notify.notify_discoveries`
    AFTER the commit."""
    if source_key:
        session.add(models.QuestEventReceipt(source_key=source_key))
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            return {"duplicate": True, "updated": 0, "skipped": 0}
    updated = 0
    skipped = 0
    region_cache: dict = {}
    graphs: dict = {}  # FEAT-220: stage graphs cached for the whole batch
    party_state: dict = {}  # FEAT-221: party runs synced once per batch
    done: list = []
    for event in events:
        event_key = _event_field(event, "source_key")
        if event_key and not await _claim_event_key(session, str(event_key)):
            skipped += 1
            continue
        rows = await _advance_matching_objectives(
            session,
            int(_event_field(event, "character_id")),
            _event_field(event, "event_type"),
            int(_event_field(event, "increment", 1) or 1),
            _event_field(event, "target_id"),
            _event_field(event, "meta"),
            region_cache,
            party_state,
        )
        updated += len(rows)
        done.extend(r for r in rows if r.get("just_completed"))
        # FEAT-220 §3.2.1 / decision 8: advance stages after EACH event — the next events of the same
        # batch (e.g. the remaining kills of one battle) already count for the new stage
        done.extend(await _advance_stages_of(session, rows, graphs))
        # FEAT-223 D10: an arrival — reset «Пройти мимо» here, the «вы что-то заметили» push after the commit
        if _event_field(event, "event_type") == VISIT_LOCATION_EVENT and _event_field(event, "target_id"):
            arrival = (int(_event_field(event, "character_id")), int(_event_field(event, "target_id")))
            await clear_discovery_dismissals(session, *arrival)
            if arrivals is not None and arrival not in arrivals:
                arrivals.append(arrival)
    done.extend(_failure_transitions(party_state.get("failures") or []))
    await session.commit()
    if transitions is not None:
        transitions.extend(done)
    return {"duplicate": False, "updated": updated, "skipped": skipped}


async def quest_has_fail_rules(session: AsyncSession, quest_id: int) -> bool:
    """FEAT-221 decision 8: a time limit, a retake cooldown, a final failure or fail conditions (quest or any
    stage) — abandoning such a quest is a failure (no dodging the timer / the cooldown)."""
    row = (await session.execute(
        text("SELECT time_limit_minutes, retry_cooldown_minutes, fail_is_final, fail_conditions, "
             "issue_items, fail_reputation_penalty, fail_shadow_penalty "
             "FROM quests WHERE id = :q"), {"q": int(quest_id)})).first()
    if row is None:
        return False
    # FEAT-229: issued items / a failure penalty — abandoning is a failure too (abandon = theft)
    if quest_courier.parse_issue_items(row[4]) or (row[5] or 0) > 0 or (row[6] or 0) > 0:
        return True
    if row[0] or row[1] or row[2] or quest_failure.parse_conditions(row[3]):
        return True
    return (await session.execute(
        text("SELECT 1 FROM quest_stages WHERE quest_id = :q AND fail_conditions IS NOT NULL LIMIT 1"),
        {"q": int(quest_id)})).first() is not None


async def abandon_quest(session: AsyncSession, character_id: int, quest_id: int,
                        outcome: Optional[dict] = None) -> bool:
    """Abandon a quest. Returns True if found and abandoned.

    FEAT-221: an overdue row is not abandonable (it is a timeout — refresh first). A quest with fail rules
    (`quest_has_fail_rules`) is FAILED instead (reason 'abandoned', the cooldown applies); a party row only
    drops its own participant (reason 'party_left', no cooldown — decision 18). `outcome` (optional dict)
    gets {"failed": bool, "failures": [..]}. Commits."""
    now = _utcnow()
    row = (await session.execute(
        text(f"SELECT id, party_run_id FROM character_quests cq WHERE character_id = :cid AND quest_id = :qid "
             f"AND status = 'active' AND {quest_stages.NOT_OVERDUE_SQL}"),
        {"cid": character_id, "qid": quest_id, quest_stages.DEADLINE_NOW_PARAM: now},
    )).first()
    if row is None:
        return False
    failures: List[dict] = []
    if row[1] is not None:
        failures = await quest_failure.fail_rows(session, [row[0]], quest_failure.REASON_PARTY_LEFT,
                                                 quest_failure.TEXT_PARTY_LEFT, now=now)
    elif await quest_has_fail_rules(session, quest_id):
        failures = await quest_failure.fail_rows(session, [row[0]], quest_failure.REASON_ABANDONED,
                                                 quest_failure.TEXT_ABANDONED, now=now)
    else:
        result = await session.execute(
            text("UPDATE character_quests SET status = 'abandoned' WHERE id = :cq AND status = 'active'"),
            {"cq": row[0]},
        )
        await session.commit()
        if outcome is not None:
            outcome.update({"failed": False, "failures": []})
        return result.rowcount > 0
    await session.commit()
    if outcome is not None:
        outcome.update({"failed": bool(failures), "failures": failures, "party": row[1] is not None})
    return bool(failures)


# -------------------------------
#   QUESTS — custom objectives ticked by a moderator (FEAT-218 R8)
# -------------------------------
async def get_failed_quests(session: AsyncSession, character_id: int, page: int = 1,
                            page_size: int = HISTORY_PAGE_SIZE_DEFAULT) -> dict:
    """FEAT-221 «Проваленные»: the character's failed quests, newest first (`failed_at DESC, id DESC`), one entry
    per failure, with the reason, whether / when the quest may be taken again and the stage path."""
    now = _utcnow()
    where = "cq.character_id = :cid AND cq.status = :failed"
    params = {"cid": character_id, "failed": quest_failure.STATUS_FAILED}
    total = int((await session.execute(
        text(f"SELECT COUNT(*) FROM character_quests cq WHERE {where}"), params)).scalar() or 0)
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, cq.quest_id, q.title, cq.accepted_at, cq.failed_at, cq.fail_reason, cq.fail_text,
                   cq.party_run_id, q.fail_is_final, q.retry_cooldown_minutes,
                   q.source_type, cq.source_item_id, q.place_location_id, q.is_world, cq.fail_penalty
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            WHERE {where}
            ORDER BY cq.failed_at DESC, cq.id DESC
            LIMIT :lim OFFSET :off
        """),
        {**params, "lim": page_size, "off": (page - 1) * page_size},
    )).fetchall()
    paths = await quest_stages.stage_paths(session, [r[0] for r in rows])
    latest = await quest_failure.last_failures(session, character_id, [r[1] for r in rows])
    source_extras = await quest_source_extras(session, [(r[0], r[10], r[1], r[11], r[12]) for r in rows])
    gm_fields = await gm_journal_fields(session, [r[0] for r in rows])  # FEAT-224 D10
    stolen = await stolen_items_by_cq(session, [r[0] for r in rows])  # FEAT-229
    items = []
    for r in rows:
        failed_at = _as_datetime(r[4])
        penalising = r[5] in quest_failure.PENALISING_REASONS
        final = penalising and bool(r[8])
        again = None
        # the retake rule follows the LATEST penalising failure of the quest (an older entry shows it too)
        block = quest_failure.retake_block(r[8], r[9], latest.get(int(r[1])), now) if penalising else None
        if block is not None and block[0] == quest_failure.PLAYER_STATUS_COOLDOWN:
            again = quest_failure.as_utc(block[1])
        items.append({
            "character_quest_id": int(r[0]), "quest_id": int(r[1]), "title": r[2],
            "accepted_at": _as_datetime(r[3]), "failed_at": quest_failure.as_utc(failed_at),
            "fail_reason": r[5], "fail_text": r[6], "party": r[7] is not None,
            "available_again_at": again, "final": final,
            "stages": [{"title": p["title"], "choice_text": p["choice_text"],
                        "entered_at": _as_datetime(p["entered_at"])}
                       for p in _past_stage_entries(paths.get(int(r[0]), []), False)],
            "source_type": r[10] or schemas.QUEST_SOURCE_NPC,  # FEAT-223 D16
            **source_extras[r[0]],
            **gm_fields[int(r[0])],  # FEAT-224 D10
            "is_world": bool(r[13]),  # FEAT-227
            # FEAT-229: what this failure cost (snapshot of the claim; a non-penalising failure has none)
            "penalty_reputation": quest_courier._int(quest_courier.parse_snapshot(r[14]).get("reputation"))
            if penalising else 0,
            "penalty_shadow": quest_courier._int(quest_courier.parse_snapshot(r[14]).get("shadow"))
            if penalising else 0,
            "stolen_items": stolen.get(int(r[0]), []),
        })
    return {"total": total, "page": page, "page_size": page_size, "items": items}


async def stolen_items_by_cq(session: AsyncSession, cq_ids) -> Dict[int, List[dict]]:
    """FEAT-229: {cq_id: [{item_id, item_name, quantity}]} — the stolen versions the failure turned parcels into
    (taken from the bag; delivered or still in the journal banner)."""
    ids = sorted({int(i) for i in cq_ids})
    if not ids:
        return {}
    placeholders, params = _in_params("sc", ids)
    rows = (await session.execute(
        text(f"SELECT character_quest_id, item_id, quantity FROM quest_reward_grants "
             f"WHERE kind = :k AND status IN (:p, :f, :g, :fp) AND character_quest_id IN ({placeholders}) ORDER BY id"),
        {**params, "k": quest_courier.KIND_STOLEN, "p": REWARD_GRANT_PENDING, "f": REWARD_GRANT_FAILED,
         "g": REWARD_GRANT_GRANTED, "fp": REWARD_GRANT_FAILED_PERMANENT})).fetchall()
    infos = await get_item_infos(session, [r[1] for r in rows])
    out: Dict[int, List[dict]] = {}
    for cq_id, item_id, quantity in rows:
        out.setdefault(int(cq_id), []).append({"item_id": int(item_id), "quantity": int(quantity),
                                               "item_name": (infos.get(int(item_id)) or (None, None))[0]})
    return out


MSG_ADMIN_FAIL_NOT_FOUND = "Активное задание не найдено"
ADMIN_FAIL_SCOPE_PARTY = "party"


async def admin_fail_character_quest(session: AsyncSession, character_quest_id: int, reason: Optional[str],
                                     scope: str = ADMIN_FAIL_SCOPE_PARTY) -> List[dict]:
    """FEAT-221 §3.2.3: fail an active character quest by hand (reason 'admin', the given text or «Провалено
    администрацией»); `scope` 'party' takes the whole party run (ignored for solo rows). 404 when not active.
    Commits; returns the failures (notify after)."""
    row = (await session.execute(
        text("SELECT id FROM character_quests WHERE id = :cq AND status = 'active'"),
        {"cq": int(character_quest_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_ADMIN_FAIL_NOT_FOUND)
    ids = [int(character_quest_id)]
    if scope == ADMIN_FAIL_SCOPE_PARTY:
        ids = sorted(set(ids) | set(await quest_party.run_rows(session, character_quest_id)))
    failures = await quest_failure.fail_rows(
        session, ids, quest_failure.REASON_ADMIN, (reason or "").strip() or quest_failure.TEXT_ADMIN, now=_utcnow())
    if not failures:
        await session.rollback()
        raise HTTPException(status_code=404, detail=MSG_ADMIN_FAIL_NOT_FOUND)
    await session.commit()
    return failures


async def reserve_turn_in(session: AsyncSession, character_quest_id: int) -> bool:
    """FEAT-221 §3.1.1: reserve the turn-in of a timed row BEFORE any item take — succeeds while the deadline
    has not passed (or a reservation younger than TURN_IN_RESERVATION_MINUTES exists: a retry). Once reserved
    the expiry skips the row and the completion claim ignores the deadline. Commits."""
    now = _utcnow()
    result = await session.execute(
        text("UPDATE character_quests SET turn_in_started_at = :now WHERE id = :cq AND status = 'active' "
             "AND (deadline_at IS NULL OR deadline_at > :now OR turn_in_started_at > :reserved_after)"),
        {"now": now, "cq": int(character_quest_id),
         "reserved_after": now - timedelta(minutes=quest_failure.TURN_IN_RESERVATION_MINUTES)},
    )
    await session.commit()
    return result.rowcount == 1


async def latest_quest_failure(session: AsyncSession, character_id: int, quest_id: int) -> Optional[dict]:
    """The character's newest row of the quest when it is FAILED ({reason, fail_text}), else None — tells a
    turn-in / abandon of a quest that just failed («Время на задание вышло») from one never taken (404).
    FEAT-242: a quietly expired newest row answers too (reason 'expired' -> «Срок задания истёк»)."""
    row = (await session.execute(
        text("SELECT status, fail_reason, fail_text FROM character_quests WHERE character_id = :cid "
             "AND quest_id = :qid ORDER BY id DESC LIMIT 1"),
        {"cid": int(character_id), "qid": int(quest_id)})).first()
    if row is None or row[0] not in (quest_failure.STATUS_FAILED, quest_failure.STATUS_EXPIRED):
        return None
    return {"reason": row[1], "fail_text": row[2]}


async def get_quest_progress_holders(
    session: AsyncSession, quest_id: int, search: Optional[str], page: int, page_size: int,
) -> dict:
    """Characters holding the quest ACTIVE with their objectives (paginated, search by name)."""
    where = "cq.quest_id = :qid AND cq.status = 'active'"
    params: dict = {"qid": quest_id}
    if search and search.strip():
        where += " AND c.name LIKE :search"
        params["search"] = f"%{search.strip()}%"
    total = (await session.execute(
        text(f"SELECT COUNT(*) FROM character_quests cq LEFT JOIN characters c ON c.id = cq.character_id "
             f"WHERE {where}"),
        params,
    )).scalar() or 0
    holders = (await session.execute(
        text(f"""
            SELECT cq.id, cq.character_id, c.name, cq.accepted_at, cq.current_stage_id, qs.title, cq.deadline_at,
                   cq.party_run_id
            FROM character_quests cq LEFT JOIN characters c ON c.id = cq.character_id
            LEFT JOIN quest_stages qs ON qs.id = cq.current_stage_id
            WHERE {where}
            ORDER BY cq.accepted_at DESC, cq.id DESC
            LIMIT :limit OFFSET :offset
        """),
        {**params, "limit": page_size, "offset": (page - 1) * page_size},
    )).fetchall()
    items = []
    if holders:
        placeholders, cq_params = _in_params("cq", [h[0] for h in holders])
        rows = (await session.execute(
            text(f"""
                SELECT cqp.character_quest_id, cqp.id, qo.id, qo.description, qo.objective_type,
                       cqp.current_count, qo.target_count, cqp.is_completed, qo.target_id, qo.stage_id,
                       cqp.attempts_used
                FROM character_quest_progress cqp
                JOIN quest_objectives qo ON qo.id = cqp.objective_id
                WHERE cqp.character_quest_id IN ({placeholders})
                ORDER BY qo.sort_order ASC, qo.id ASC
            """),
            cq_params,
        )).fetchall()
        # `collect` is live: the admin sees the bag count, like the player's journal
        char_of_cq = {h[0]: h[1] for h in holders}
        blocks = await quest_party.party_blocks(session, [h[7] for h in holders if h[7] is not None])
        bag = await _held_by_character(
            session, set(char_of_cq.values()),
            {r[8] for r in rows if r[4] in LIVE_OBJECTIVE_TYPES and r[8] is not None})
        by_cq: Dict[int, list] = {}
        for r in rows:
            current, target, done, held = int(r[5]), int(r[6]), bool(r[7]), None
            if r[4] in LIVE_OBJECTIVE_TYPES and r[8] is not None:
                held = bag.get((char_of_cq[r[0]], int(r[8])), 0)
                current, done = min(held, target), held >= target
            by_cq.setdefault(r[0], []).append({
                "progress_id": r[1], "objective_id": r[2], "description": r[3], "objective_type": r[4],
                "current_count": current, "target_count": target, "is_completed": done, "held": held,
                "stage_id": r[9], "attempts_used": int(r[10] or 0),  # FEAT-225
            })
        items = [{
            "character_quest_id": h[0], "character_id": h[1], "character_name": h[2], "accepted_at": h[3],
            "objectives": by_cq.get(h[0], []),
            "current_stage_id": h[4], "current_stage_title": h[5] if h[4] is not None else None,
            # FEAT-221: deadline + the party run (participants with their row status, current leader)
            "deadline_at": quest_failure.as_utc(_as_datetime(h[6])), "party_run_id": h[7],
            "party_leader_character_id": (blocks.get(int(h[7])) or {}).get("leader_character_id")
            if h[7] is not None else None,
            "party_participants": [
                {"character_id": p["character_id"], "name": p["name"], "status": p["status"]}
                for p in (blocks.get(int(h[7])) or {}).get("participants", [])] if h[7] is not None else [],
        } for h in holders]
    return {"total": int(total), "items": items}


MSG_ADMIN_STAGE_CQ_NOT_FOUND = "Активное задание не найдено"
MSG_ADMIN_STAGE_NOT_OF_QUEST = "Этап не относится к этому заданию"
MSG_ADMIN_STAGE_CHANGED = "Задание изменилось — обновите страницу"


async def admin_move_to_stage(session: AsyncSession, character_quest_id: int, stage_id: int) -> Tuple[dict, List[dict]]:
    """FEAT-220 §3.2.4: move a holder of a staged quest to a stage (stuck players), then advance through
    stages whose objectives are already done. 404 (no active row), 422 (stage of another quest), 409 (lost
    the claim to a concurrent move / turn-in). Commits; returns (AdminStageMoveResponse dict, transitions)."""
    row = (await session.execute(
        text("SELECT id, character_id, quest_id, current_stage_id FROM character_quests "
             "WHERE id = :cq AND status = 'active'"),
        {"cq": character_quest_id},
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_ADMIN_STAGE_CQ_NOT_FOUND)
    graph = await quest_stages.stage_graph(session, int(row[2]))
    target = graph.by_id.get(int(stage_id)) if graph is not None else None
    if target is None:
        raise HTTPException(status_code=422, detail=MSG_ADMIN_STAGE_NOT_OF_QUEST)
    transitions: List[dict] = []
    if row[3] is None or int(row[3]) != target.id:
        # FEAT-221: a party row moves the whole run (rows on the same stage, ascending ids — the mirror invariant)
        moved = await quest_party.stage_mirror_rows(session, row[0], row[3])
        for row_id, row_char in moved:
            if not await quest_stages.enter_stage(session, row_id, row[3], target.id, quest_stages.VIA_ADMIN,
                                                  stage_title=target.title):
                await session.rollback()
                raise HTTPException(status_code=409, detail=MSG_ADMIN_STAGE_CHANGED)
            transitions.append(quest_stages.stage_transition(row_char, row_id, row[2], target, quest_stages.VIA_ADMIN))
        transitions += await quest_stages.advance_stages(session, [r[0] for r in moved], {int(row[2]): graph})
    await session.commit()
    current = (await session.execute(
        text("SELECT cq.current_stage_id, qs.title FROM character_quests cq "
             "LEFT JOIN quest_stages qs ON qs.id = cq.current_stage_id WHERE cq.id = :cq"),
        {"cq": character_quest_id},
    )).first()
    return ({"character_quest_id": int(row[0]), "current_stage_id": current[0] if current else None,
             "current_stage_title": current[1] if current else None}, transitions)


async def _held_by_character(session: AsyncSession, character_ids, item_ids) -> Dict[Tuple[int, int], int]:
    """{(character_id, item_id): quantity in the bag} for several characters at once (one grouped query)."""
    if not character_ids or not item_ids:
        return {}
    c_ph, params = _in_params("hc", sorted(character_ids))
    i_ph, i_params = _in_params("hi", sorted(int(i) for i in item_ids))
    params.update(i_params)
    rows = (await session.execute(
        text(f"""
            SELECT character_id, item_id, COALESCE(SUM(quantity), 0) FROM character_inventory
            WHERE character_id IN ({c_ph}) AND item_id IN ({i_ph})
            GROUP BY character_id, item_id
        """),
        params,
    )).fetchall()
    return {(int(r[0]), int(r[1])): int(r[2] or 0) for r in rows}


# FEAT-225 D13: a moderator may also tick a riddle (rescue for an exhausted riddle without a fail)
MANUAL_TICK_OBJECTIVE_TYPES = frozenset({"custom", "riddle"})
MSG_MANUAL_TICK_ONLY = "Вручную отмечаются только задачи «Особое» и «Загадка»"


async def set_custom_objective_progress(session: AsyncSession, progress_id: int, completed: bool,
                                        transitions_out: Optional[list] = None) -> dict:
    """Tick / untick a `custom` (FEAT-225: or `riddle`) objective of an ACTIVE quest. 404 (no such progress /
    quest not active), 400 (another objective type). Commits; returns the objective as the admin panel shows it.
    FEAT-220: a tick runs the stage advance in the same transaction (stage transitions -> `transitions_out`).
    Unticking never moves a holder back; a tick on another stage's objective is stored and counts when the
    holder reaches that stage."""
    row = (await session.execute(
        text("""
            SELECT cqp.id, qo.id, qo.description, qo.objective_type, qo.target_count, cq.status,
                   cqp.is_completed, cq.id, cq.character_id, cq.quest_id, cq.deadline_at, cqp.attempts_used
            FROM character_quest_progress cqp
            JOIN quest_objectives qo ON qo.id = cqp.objective_id
            JOIN character_quests cq ON cq.id = cqp.character_quest_id
            WHERE cqp.id = :pid
        """),
        {"pid": progress_id},
    )).first()
    deadline = _as_datetime(row[10]) if row else None
    if not row or row[5] != QUEST_STATUS_ACTIVE or (deadline is not None and deadline <= _utcnow()):
        # FEAT-221: an overdue row is not active either
        raise HTTPException(status_code=404, detail="Активный квест с этой задачей не найден")
    if row[3] not in MANUAL_TICK_OBJECTIVE_TYPES:
        raise HTTPException(status_code=400, detail=MSG_MANUAL_TICK_ONLY)
    target_count = int(row[4])
    current = target_count if completed else 0
    # FEAT-221 §3.4.3: a party row — the tick / untick goes to the same objective of every active row of the run
    mirrors = [t for t in await quest_party.progress_mirror_rows(session, progress_id, stage_scoped=False)
               if t[2] != int(progress_id)]
    await session.execute(
        text("UPDATE character_quest_progress SET is_completed = :done, current_count = :cnt WHERE id = :pid"),
        {"done": 1 if completed else 0, "cnt": current, "pid": progress_id},
    )
    cq_ids = [row[7]]
    for t_cq, t_char, t_pid, _t_count, t_done in mirrors:
        await session.execute(
            text("UPDATE character_quest_progress SET is_completed = :done, current_count = :cnt WHERE id = :pid"),
            {"done": 1 if completed else 0, "cnt": current, "pid": t_pid})
        cq_ids.append(t_cq)
        if completed and not t_done and transitions_out is not None:
            transitions_out.append(await _progress_transition(session, t_pid, t_cq, t_char))
    if completed:
        stage_transitions = await quest_stages.advance_stages(session, cq_ids)
        if transitions_out is not None:
            transitions_out.extend(stage_transitions)
    await session.commit()
    return {
        "progress_id": row[0], "objective_id": row[1], "description": row[2], "objective_type": row[3],
        "current_count": current, "target_count": target_count, "is_completed": bool(completed),
        "attempts_used": int(row[11] or 0),  # FEAT-225
        # FEAT-219 notification collector (not part of the admin response model)
        "character_quest_id": row[7], "character_id": row[8], "quest_id": row[9],
        "just_completed": bool(completed) and not bool(row[6]),
    }


# -------------------------------
#   QUESTS — reward item grants (FEAT-218 R13)
# -------------------------------
async def create_reward_grants(session: AsyncSession, character_quest_id: int, character_id: int,
                               quest_id: int, reward_items) -> None:
    """`pending` grant rows for a completion — the caller commits them together with the completion."""
    for ri in parse_reward_items(reward_items):
        session.add(models.QuestRewardGrant(
            character_quest_id=character_quest_id, character_id=character_id, quest_id=quest_id,
            item_id=ri["item_id"], quantity=ri["quantity"], status=REWARD_GRANT_PENDING, attempts=0,
        ))


async def list_reward_grants(
    session: AsyncSession, character_id: int, statuses=REWARD_GRANT_OPEN_STATUSES,
    character_quest_id: Optional[int] = None,
) -> List[dict]:
    """Grant rows of a character (by status, optionally of one completion), with quest title and item info."""
    placeholders, params = _in_params("st", statuses)
    params["cid"] = character_id
    where = f"g.character_id = :cid AND g.status IN ({placeholders})"
    if character_quest_id is not None:
        where += " AND g.character_quest_id = :cqid"
        params["cqid"] = character_quest_id
    rows = (await session.execute(
        text(f"""
            SELECT g.id, g.character_quest_id, g.quest_id, q.title, g.item_id, g.quantity, g.status, g.attempts,
                   g.grant_key, g.kind
            FROM quest_reward_grants g LEFT JOIN quests q ON q.id = g.quest_id
            WHERE {where}
            ORDER BY g.id ASC
        """),
        params,
    )).fetchall()
    infos = await get_item_infos(session, [r[4] for r in rows])
    return [{
        "grant_id": r[0], "character_quest_id": r[1], "quest_id": r[2], "quest_title": r[3],
        "item_id": r[4], "item_name": infos.get(int(r[4]), (None, None))[0],
        "item_image": infos.get(int(r[4]), (None, None))[1],
        "quantity": int(r[5]), "status": r[6], "attempts": int(r[7] or 0), "grant_key": r[8],
        "kind": r[9] or quest_courier.KIND_REWARD,  # FEAT-229
    } for r in rows]


async def dismiss_reward_grant(session: AsyncSession, character_id: int, grant_id: int) -> None:
    """Hide a `failed_permanent` grant of this character from the journal. 404 / 409. Commits."""
    row = (await session.execute(
        text("SELECT status FROM quest_reward_grants WHERE id = :id AND character_id = :cid"),
        {"id": grant_id, "cid": character_id},
    )).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Награда не найдена")
    if row[0] == REWARD_GRANT_DISMISSED:
        return
    if row[0] != REWARD_GRANT_FAILED_PERMANENT:
        raise HTTPException(status_code=409, detail="Эту награду ещё можно получить — повторите выдачу")
    await session.execute(
        text("UPDATE quest_reward_grants SET status = :st WHERE id = :id AND status = :old"),
        {"st": REWARD_GRANT_DISMISSED, "id": grant_id, "old": REWARD_GRANT_FAILED_PERMANENT},
    )
    await session.commit()


async def mark_reward_grant(session: AsyncSession, grant_id: int, status: str,
                            error: Optional[str] = None) -> None:
    """Record the outcome of one delivery attempt (no commit). A granted row is never touched again."""
    if status == REWARD_GRANT_GRANTED:
        await session.execute(
            text("UPDATE quest_reward_grants SET status = :st, attempts = attempts + 1, last_error = NULL, "
                 "granted_at = :now WHERE id = :id AND status <> 'granted'"),
            {"st": status, "now": _utcnow(), "id": grant_id},
        )
        return
    await session.execute(
        text("UPDATE quest_reward_grants SET status = :st, attempts = attempts + 1, last_error = :err "
             "WHERE id = :id AND status <> 'granted'"),
        {"st": status, "err": (error or "")[:REWARD_GRANT_ERROR_MAX] or None, "id": grant_id},
    )


async def add_experience(
    session: AsyncSession,
    character_id: int,
    amount: int,
    xp_multiplier: Optional[float] = None,
    commit: bool = True,
) -> int:
    """Add passive experience to a character via direct SQL on shared DB.

    FEAT-221: `commit=False` leaves the commit to the caller (a party turn-in pays every participant in ONE
    transaction).

    FEAT-168 #6: the amount is multiplied by the character's active XP book.
    Returns the amount actually awarded so the caller can report it.

    `xp_multiplier` must be resolved by the **caller**, at the entry point of the
    request and before any DB work: an open transaction may never wait on another
    service (prod incident 2026-09-04), and rolling the session back to free the
    connection is not an option either — it expires the caller's loaded ORM
    objects, which then explode on their next attribute read. `None` means «no
    book» and awards the base amount.
    """
    amount = multiply_xp(amount, xp_multiplier)
    # FEAT-241: every passive XP gain brings the same active XP (1:1); a deduction does not.
    await session.execute(
        text("""
            UPDATE character_attributes
            SET passive_experience = passive_experience + :amount,
                active_experience = COALESCE(active_experience, 0) + :active_amount
            WHERE character_id = :cid
        """),
        {"cid": character_id, "amount": amount, "active_amount": max(int(amount), 0)},
    )
    if commit:
        await session.commit()
    return amount


# -------------------------------
#   ARCHIVE CATEGORIES
# -------------------------------
async def get_all_categories(session: AsyncSession):
    """Get all archive categories ordered by sort_order, with article_count."""
    # Subquery for article count per category
    count_subq = (
        select(
            ArchiveArticleCategory.category_id,
            sa_func.count(ArchiveArticleCategory.article_id).label("article_count"),
        )
        .group_by(ArchiveArticleCategory.category_id)
        .subquery()
    )

    stmt = (
        select(ArchiveCategory, sa_func.coalesce(count_subq.c.article_count, 0).label("article_count"))
        .outerjoin(count_subq, ArchiveCategory.id == count_subq.c.category_id)
        .order_by(ArchiveCategory.sort_order.asc(), ArchiveCategory.id.asc())
    )
    result = await session.execute(stmt)
    rows = result.all()

    categories = []
    for row in rows:
        cat = row[0]
        cat.article_count = row[1]
        categories.append(cat)
    return categories


async def create_category(session: AsyncSession, data: ArchiveCategoryCreate) -> ArchiveCategory:
    """Create a new archive category. Raises 409 if slug already exists."""
    existing = await session.execute(
        select(ArchiveCategory).where(ArchiveCategory.slug == data.slug)
    )
    if existing.scalars().first():
        raise HTTPException(status_code=409, detail="Категория с таким slug уже существует")

    new_cat = ArchiveCategory(
        name=data.name,
        slug=data.slug,
        description=data.description,
        sort_order=data.sort_order,
    )
    session.add(new_cat)
    await session.commit()
    await session.refresh(new_cat)
    return new_cat


async def update_category(session: AsyncSession, category_id: int, data: ArchiveCategoryUpdate) -> ArchiveCategory:
    """Partial update of archive category. Raises 404 if not found, 409 if slug duplicate."""
    result = await session.execute(
        select(ArchiveCategory).where(ArchiveCategory.id == category_id)
    )
    db_cat = result.scalars().first()
    if not db_cat:
        raise HTTPException(status_code=404, detail="Категория не найдена")

    update_data = data.dict(exclude_unset=True)

    # Validate slug uniqueness if slug is being changed
    if "slug" in update_data and update_data["slug"] != db_cat.slug:
        dup = await session.execute(
            select(ArchiveCategory).where(ArchiveCategory.slug == update_data["slug"])
        )
        if dup.scalars().first():
            raise HTTPException(status_code=409, detail="Категория с таким slug уже существует")

    for field, value in update_data.items():
        setattr(db_cat, field, value)

    await session.commit()
    await session.refresh(db_cat)
    return db_cat


async def delete_category(session: AsyncSession, category_id: int) -> None:
    """Delete archive category by ID. Raises 404 if not found. CASCADE handles join table."""
    result = await session.execute(
        select(ArchiveCategory).where(ArchiveCategory.id == category_id)
    )
    db_cat = result.scalars().first()
    if not db_cat:
        raise HTTPException(status_code=404, detail="Категория не найдена")

    await session.execute(
        delete(ArchiveCategory).where(ArchiveCategory.id == category_id)
    )
    await session.commit()


async def reorder_categories(session: AsyncSession, items: list) -> None:
    """Bulk update sort_order for archive categories. items = [{id, sort_order}, ...]."""
    for item in items:
        result = await session.execute(
            select(ArchiveCategory).where(ArchiveCategory.id == item["id"])
        )
        db_cat = result.scalars().first()
        if db_cat:
            db_cat.sort_order = item["sort_order"]
    await session.commit()


# -------------------------------
#   ARCHIVE ARTICLES
# -------------------------------
async def get_articles(
    session: AsyncSession,
    category_slug: Optional[str] = None,
    search: Optional[str] = None,
    page: int = 1,
    per_page: int = 20,
):
    """List articles with pagination, optional category filter and search.
    Returns (articles_list, total_count). Does not load content field."""
    # Base query — select specific columns to avoid loading content
    base_stmt = select(ArchiveArticle).options(selectinload(ArchiveArticle.categories))

    # Category filter via join table
    if category_slug:
        base_stmt = base_stmt.join(
            ArchiveArticleCategory,
            ArchiveArticle.id == ArchiveArticleCategory.article_id,
        ).join(
            ArchiveCategory,
            ArchiveArticleCategory.category_id == ArchiveCategory.id,
        ).where(ArchiveCategory.slug == category_slug)

    # Search filter
    if search:
        base_stmt = base_stmt.where(ArchiveArticle.title.like(f"%{search}%"))

    # Count total
    count_stmt = select(sa_func.count()).select_from(base_stmt.subquery())
    total_result = await session.execute(count_stmt)
    total = total_result.scalar() or 0

    # Paginate and order
    offset = (page - 1) * per_page
    data_stmt = base_stmt.order_by(ArchiveArticle.created_at.desc()).offset(offset).limit(per_page)
    result = await session.execute(data_stmt)
    articles = result.scalars().unique().all()

    # Strip content from list results to keep payloads lightweight
    for article in articles:
        article.content = None

    return articles, total


async def get_article_by_slug(session: AsyncSession, slug: str) -> ArchiveArticle:
    """Get single article by slug with full content and categories. Raises 404 if not found."""
    result = await session.execute(
        select(ArchiveArticle)
        .options(selectinload(ArchiveArticle.categories))
        .where(ArchiveArticle.slug == slug)
    )
    article = result.scalars().first()
    if not article:
        raise HTTPException(status_code=404, detail="Статья не найдена")
    return article


async def get_article_preview(session: AsyncSession, slug: str):
    """Get minimal article data for hover preview (id, title, slug, summary, cover_image_url)."""
    result = await session.execute(
        select(
            ArchiveArticle.id,
            ArchiveArticle.title,
            ArchiveArticle.slug,
            ArchiveArticle.summary,
            ArchiveArticle.cover_image_url,
        ).where(ArchiveArticle.slug == slug)
    )
    row = result.first()
    if not row:
        raise HTTPException(status_code=404, detail="Статья не найдена")
    return {
        "id": row[0],
        "title": row[1],
        "slug": row[2],
        "summary": row[3],
        "cover_image_url": row[4],
    }


async def create_article(session: AsyncSession, data: ArchiveArticleCreate, user_id: int) -> ArchiveArticle:
    """Create article with category assignments. Raises 409 if slug duplicate."""
    existing = await session.execute(
        select(ArchiveArticle).where(ArchiveArticle.slug == data.slug)
    )
    if existing.scalars().first():
        raise HTTPException(status_code=409, detail="Статья с таким slug уже существует")

    new_article = ArchiveArticle(
        title=data.title,
        slug=data.slug,
        content=data.content,
        summary=data.summary,
        cover_image_url=data.cover_image_url,
        cover_text_color=data.cover_text_color or "#FFFFFF",
        is_featured=data.is_featured,
        featured_sort_order=data.featured_sort_order,
        created_by_user_id=user_id,
    )
    session.add(new_article)
    await session.flush()  # Get the ID before creating join entries

    # Create category assignments
    for cat_id in data.category_ids:
        session.add(ArchiveArticleCategory(article_id=new_article.id, category_id=cat_id))

    await session.commit()
    await session.refresh(new_article)

    # Eagerly load categories for the response
    result = await session.execute(
        select(ArchiveArticle)
        .options(selectinload(ArchiveArticle.categories))
        .where(ArchiveArticle.id == new_article.id)
    )
    return result.scalars().first()


async def update_article(session: AsyncSession, article_id: int, data: ArchiveArticleUpdate) -> ArchiveArticle:
    """Partial update of archive article. Handles category_ids reassignment. Raises 404/409."""
    result = await session.execute(
        select(ArchiveArticle).where(ArchiveArticle.id == article_id)
    )
    db_article = result.scalars().first()
    if not db_article:
        raise HTTPException(status_code=404, detail="Статья не найдена")

    update_data = data.dict(exclude_unset=True)

    # Validate slug uniqueness if slug is being changed
    if "slug" in update_data and update_data["slug"] != db_article.slug:
        dup = await session.execute(
            select(ArchiveArticle).where(ArchiveArticle.slug == update_data["slug"])
        )
        if dup.scalars().first():
            raise HTTPException(status_code=409, detail="Статья с таким slug уже существует")

    # Handle category_ids separately
    category_ids = update_data.pop("category_ids", None)
    if category_ids is not None:
        # Delete existing join entries
        await session.execute(
            delete(ArchiveArticleCategory).where(ArchiveArticleCategory.article_id == article_id)
        )
        # Create new join entries
        for cat_id in category_ids:
            session.add(ArchiveArticleCategory(article_id=article_id, category_id=cat_id))

    # Update scalar fields
    for field, value in update_data.items():
        setattr(db_article, field, value)

    await session.commit()
    await session.refresh(db_article)

    # Eagerly load categories for the response
    result = await session.execute(
        select(ArchiveArticle)
        .options(selectinload(ArchiveArticle.categories))
        .where(ArchiveArticle.id == db_article.id)
    )
    return result.scalars().first()


async def delete_article(session: AsyncSession, article_id: int) -> None:
    """Delete archive article by ID. Raises 404 if not found. CASCADE handles join table."""
    result = await session.execute(
        select(ArchiveArticle).where(ArchiveArticle.id == article_id)
    )
    db_article = result.scalars().first()
    if not db_article:
        raise HTTPException(status_code=404, detail="Статья не найдена")

    await session.execute(
        delete(ArchiveArticle).where(ArchiveArticle.id == article_id)
    )
    await session.commit()


async def get_featured_articles(session: AsyncSession):
    """Get articles where is_featured=True, ordered by featured_sort_order. No content loaded."""
    result = await session.execute(
        select(ArchiveArticle)
        .options(selectinload(ArchiveArticle.categories))
        .where(ArchiveArticle.is_featured == True)
        .order_by(ArchiveArticle.featured_sort_order.asc(), ArchiveArticle.id.asc())
    )
    articles = result.scalars().unique().all()

    # Strip content for list response
    for article in articles:
        article.content = None

    return articles


# -------------------------------
#   TRANSITION ARROWS
# -------------------------------
async def create_transition_arrow(
    session: AsyncSession,
    data: TransitionArrowCreate,
) -> dict:
    """
    Create a transition arrow from region_id to target_region_id.
    Auto-creates a paired arrow in the target region pointing back.
    Returns both arrows with target_region_name populated.
    """
    # Validate regions exist and are different
    if data.region_id == data.target_region_id:
        raise HTTPException(status_code=400, detail="region_id and target_region_id must be different")

    region_result = await session.execute(
        select(Region).where(Region.id == data.region_id)
    )
    region = region_result.scalars().first()
    if not region:
        raise HTTPException(status_code=404, detail=f"Region {data.region_id} not found")

    target_result = await session.execute(
        select(Region).where(Region.id == data.target_region_id)
    )
    target_region = target_result.scalars().first()
    if not target_region:
        raise HTTPException(status_code=404, detail=f"Target region {data.target_region_id} not found")

    # Validate coordinates if provided
    if data.x is not None and not (0 <= data.x <= 100):
        raise HTTPException(status_code=400, detail="x must be between 0 and 100")
    if data.y is not None and not (0 <= data.y <= 100):
        raise HTTPException(status_code=400, detail="y must be between 0 and 100")

    # Create the primary arrow
    arrow = RegionTransitionArrow(
        region_id=data.region_id,
        target_region_id=data.target_region_id,
        x=data.x,
        y=data.y,
        label=data.label,
        rotation=data.rotation or 0,
    )
    session.add(arrow)
    await session.flush()

    # Create the paired arrow (in the target region, pointing back)
    paired_arrow = RegionTransitionArrow(
        region_id=data.target_region_id,
        target_region_id=data.region_id,
        x=None,
        y=None,
        label=None,
        rotation=0,
    )
    session.add(paired_arrow)
    await session.flush()

    # Link them together
    arrow.paired_arrow_id = paired_arrow.id
    paired_arrow.paired_arrow_id = arrow.id
    await session.commit()
    await session.refresh(arrow)
    await session.refresh(paired_arrow)

    return {
        "arrow": {
            "id": arrow.id,
            "region_id": arrow.region_id,
            "target_region_id": arrow.target_region_id,
            "target_region_name": target_region.name,
            "paired_arrow_id": arrow.paired_arrow_id,
            "x": arrow.x,
            "y": arrow.y,
            "label": arrow.label,
            "rotation": arrow.rotation,
        },
        "paired_arrow": {
            "id": paired_arrow.id,
            "region_id": paired_arrow.region_id,
            "target_region_id": paired_arrow.target_region_id,
            "target_region_name": region.name,
            "paired_arrow_id": paired_arrow.paired_arrow_id,
            "x": paired_arrow.x,
            "y": paired_arrow.y,
            "label": paired_arrow.label,
            "rotation": paired_arrow.rotation,
        },
    }


async def update_transition_arrow(
    session: AsyncSession,
    arrow_id: int,
    data: TransitionArrowUpdate,
) -> dict:
    """Update arrow position and/or label."""
    result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = result.scalars().first()
    if not arrow:
        raise HTTPException(status_code=404, detail="Arrow not found")

    update_data = data.dict(exclude_unset=True)

    # Validate coordinates if provided
    if "x" in update_data and update_data["x"] is not None:
        if not (0 <= update_data["x"] <= 100):
            raise HTTPException(status_code=400, detail="x must be between 0 and 100")
    if "y" in update_data and update_data["y"] is not None:
        if not (0 <= update_data["y"] <= 100):
            raise HTTPException(status_code=400, detail="y must be between 0 and 100")

    for key, value in update_data.items():
        setattr(arrow, key, value)

    await session.commit()
    await session.refresh(arrow)

    # Get target region name
    target_result = await session.execute(
        select(Region.name).where(Region.id == arrow.target_region_id)
    )
    target_name = target_result.scalar()

    return {
        "id": arrow.id,
        "region_id": arrow.region_id,
        "target_region_id": arrow.target_region_id,
        "target_region_name": target_name,
        "paired_arrow_id": arrow.paired_arrow_id,
        "x": arrow.x,
        "y": arrow.y,
        "label": arrow.label,
        "rotation": arrow.rotation,
    }


async def delete_transition_arrow(
    session: AsyncSession,
    arrow_id: int,
) -> dict:
    """
    Delete an arrow and its paired arrow (if exists).
    Nullifies paired_arrow_id references first to avoid FK constraint issues.
    """
    result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = result.scalars().first()
    if not arrow:
        raise HTTPException(status_code=404, detail="Arrow not found")

    deleted_ids = [arrow.id]
    paired_arrow = None

    if arrow.paired_arrow_id:
        paired_result = await session.execute(
            select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow.paired_arrow_id)
        )
        paired_arrow = paired_result.scalars().first()

    # Clean up cross-region auto-neighbors BEFORE deleting arrows
    # (ArrowNeighbors cascade-delete with arrows, so we must read them first)
    await cleanup_cross_region_neighbors_for_arrow(session, arrow_id)

    # Nullify paired_arrow_id references to avoid FK issues during deletion
    if paired_arrow:
        deleted_ids.append(paired_arrow.id)
        paired_arrow.paired_arrow_id = None
    arrow.paired_arrow_id = None
    await session.flush()

    # Delete both arrows (ArrowNeighbor rows cascade-deleted by FK)
    if paired_arrow:
        await session.delete(paired_arrow)
    await session.delete(arrow)
    await session.commit()

    return {"status": "deleted", "deleted_ids": deleted_ids}


async def sync_cross_region_neighbors(session: AsyncSession, arrow_id: int) -> None:
    """
    Recalculate all cross-region LocationNeighbors for a given arrow pair.
    Creates bidirectional is_auto_arrow=True LocationNeighbor rows
    for each (locA, locB) pair where locA connects to this arrow
    and locB connects to the paired arrow.
    """
    from sqlalchemy import or_, and_

    # Load arrow
    arrow_result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = arrow_result.scalars().first()
    if not arrow or not arrow.paired_arrow_id:
        return

    paired_arrow_id = arrow.paired_arrow_id

    # Get ArrowNeighbors for this arrow
    local_result = await session.execute(
        select(ArrowNeighbor).where(ArrowNeighbor.arrow_id == arrow_id)
    )
    local_ans = local_result.scalars().all()

    # Get ArrowNeighbors for paired arrow
    remote_result = await session.execute(
        select(ArrowNeighbor).where(ArrowNeighbor.arrow_id == paired_arrow_id)
    )
    remote_ans = remote_result.scalars().all()

    if not local_ans or not remote_ans:
        return

    local_location_ids = [an.location_id for an in local_ans]
    remote_location_ids = [an.location_id for an in remote_ans]

    # Delete every existing link between these location sets, manual ones
    # included: the arrow owns these pairs now, and keeping a manual row next
    # to the new auto row left two transitions with different costs.
    await session.execute(
        delete(LocationNeighbor).where(
            or_(
                and_(
                    LocationNeighbor.location_id.in_(local_location_ids),
                    LocationNeighbor.neighbor_id.in_(remote_location_ids),
                ),
                and_(
                    LocationNeighbor.location_id.in_(remote_location_ids),
                    LocationNeighbor.neighbor_id.in_(local_location_ids),
                ),
            )
        )
    )

    # FEAT-213 (G4): a deck never gets a transition and a sea zone links only to
    # zones — such pairs are skipped (and logged), the rest of the arrow works.
    all_ids = set(local_location_ids) | set(remote_location_ids)
    decks = set(await sea_read.ships_by_decks(session, all_ids))
    zone_flags = await _zone_flags(session, all_ids)

    # Create N x M bidirectional LocationNeighbors
    for local_an in local_ans:
        for remote_an in remote_ans:
            a, b = local_an.location_id, remote_an.location_id
            if (int(a) in decks or int(b) in decks
                    or zone_flags.get(int(a), False) != zone_flags.get(int(b), False)):
                logger.warning("Arrow %s: skipped transition %s <-> %s (deck or sea zone vs land)",
                               arrow_id, a, b)
                continue
            total_cost = local_an.energy_cost + remote_an.energy_cost
            # Forward: local -> remote
            session.add(LocationNeighbor(
                location_id=local_an.location_id,
                neighbor_id=remote_an.location_id,
                energy_cost=total_cost,
                path_data=None,
                is_auto_arrow=True,
            ))
            # Reverse: remote -> local
            session.add(LocationNeighbor(
                location_id=remote_an.location_id,
                neighbor_id=local_an.location_id,
                energy_cost=total_cost,
                path_data=None,
                is_auto_arrow=True,
            ))

    await session.flush()


async def cleanup_cross_region_neighbors_for_arrow(session: AsyncSession, arrow_id: int) -> None:
    """
    Delete all auto-arrow LocationNeighbors linked to a specific arrow pair.
    Must be called BEFORE deleting arrows/ArrowNeighbors (since we need to read them).
    """
    from sqlalchemy import or_, and_

    # Load arrow
    arrow_result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = arrow_result.scalars().first()
    if not arrow or not arrow.paired_arrow_id:
        return

    paired_arrow_id = arrow.paired_arrow_id

    # Get location_ids from ArrowNeighbors of this arrow
    local_result = await session.execute(
        select(ArrowNeighbor.location_id).where(ArrowNeighbor.arrow_id == arrow_id)
    )
    local_ids = [row[0] for row in local_result.all()]

    # Get location_ids from ArrowNeighbors of paired arrow
    remote_result = await session.execute(
        select(ArrowNeighbor.location_id).where(ArrowNeighbor.arrow_id == paired_arrow_id)
    )
    remote_ids = [row[0] for row in remote_result.all()]

    if not local_ids or not remote_ids:
        return

    # Delete auto-arrow LocationNeighbors between these location sets
    await session.execute(
        delete(LocationNeighbor).where(
            and_(
                LocationNeighbor.is_auto_arrow == True,
                or_(
                    and_(
                        LocationNeighbor.location_id.in_(local_ids),
                        LocationNeighbor.neighbor_id.in_(remote_ids),
                    ),
                    and_(
                        LocationNeighbor.location_id.in_(remote_ids),
                        LocationNeighbor.neighbor_id.in_(local_ids),
                    ),
                )
            )
        )
    )

    await session.flush()


async def create_arrow_neighbor(
    session: AsyncSession,
    arrow_id: int,
    data: ArrowNeighborCreate,
) -> dict:
    """
    Create or update a path between a location and an arrow.
    If a row with the same location_id + arrow_id exists, update it.
    """
    # Validate arrow exists
    arrow_result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = arrow_result.scalars().first()
    if not arrow:
        raise HTTPException(status_code=404, detail="Arrow not found")

    # Validate location exists
    loc_result = await session.execute(
        select(Location).where(Location.id == data.location_id)
    )
    if not loc_result.scalars().first():
        raise HTTPException(status_code=404, detail=f"Location {data.location_id} not found")
    # FEAT-213 (G4): a ship's deck never gets a transition.
    await check_not_deck(session, data.location_id)

    # Validate path_data limits
    if data.path_data and len(data.path_data) > 50:
        raise HTTPException(status_code=400, detail="path_data exceeds maximum of 50 waypoints")

    # Check for existing row (upsert)
    existing_result = await session.execute(
        select(ArrowNeighbor).where(
            ArrowNeighbor.location_id == data.location_id,
            ArrowNeighbor.arrow_id == arrow_id,
        )
    )
    existing = existing_result.scalars().first()

    path_data_raw = [{"x": p.x, "y": p.y} for p in data.path_data] if data.path_data else None

    if existing:
        existing.energy_cost = data.energy_cost
        existing.path_data = path_data_raw
        await session.flush()
        await sync_cross_region_neighbors(session, arrow_id)
        await session.commit()
        await session.refresh(existing)
        return {
            "id": existing.id,
            "location_id": existing.location_id,
            "arrow_id": existing.arrow_id,
            "energy_cost": existing.energy_cost,
            "path_data": existing.path_data,
        }

    neighbor = ArrowNeighbor(
        location_id=data.location_id,
        arrow_id=arrow_id,
        energy_cost=data.energy_cost,
        path_data=path_data_raw,
    )
    session.add(neighbor)
    await session.flush()
    await sync_cross_region_neighbors(session, arrow_id)
    await session.commit()
    await session.refresh(neighbor)

    return {
        "id": neighbor.id,
        "location_id": neighbor.location_id,
        "arrow_id": neighbor.arrow_id,
        "energy_cost": neighbor.energy_cost,
        "path_data": neighbor.path_data,
    }


async def update_arrow_neighbor_path(
    session: AsyncSession,
    location_id: int,
    arrow_id: int,
    path_data: list,
) -> dict:
    """Update the path_data on an existing arrow neighbor."""
    result = await session.execute(
        select(ArrowNeighbor).where(
            ArrowNeighbor.location_id == location_id,
            ArrowNeighbor.arrow_id == arrow_id,
        )
    )
    neighbor = result.scalars().first()
    if not neighbor:
        raise HTTPException(status_code=404, detail="Arrow neighbor not found")

    if path_data and len(path_data) > 50:
        raise HTTPException(status_code=400, detail="path_data exceeds maximum of 50 waypoints")

    neighbor.path_data = path_data
    await session.commit()
    await session.refresh(neighbor)

    return {
        "location_id": neighbor.location_id,
        "arrow_id": neighbor.arrow_id,
        "energy_cost": neighbor.energy_cost,
        "path_data": neighbor.path_data,
    }


async def delete_arrow_neighbor(
    session: AsyncSession,
    location_id: int,
    arrow_id: int,
) -> dict:
    """Delete an arrow neighbor path and clean up cross-region auto-neighbors."""
    from sqlalchemy import or_, and_

    result = await session.execute(
        select(ArrowNeighbor).where(
            ArrowNeighbor.location_id == location_id,
            ArrowNeighbor.arrow_id == arrow_id,
        )
    )
    neighbor = result.scalars().first()
    if not neighbor:
        raise HTTPException(status_code=404, detail="Arrow neighbor not found")

    # Clean up cross-region neighbors for this specific location before deleting
    arrow_result = await session.execute(
        select(RegionTransitionArrow).where(RegionTransitionArrow.id == arrow_id)
    )
    arrow = arrow_result.scalars().first()
    if arrow and arrow.paired_arrow_id:
        remote_result = await session.execute(
            select(ArrowNeighbor.location_id).where(
                ArrowNeighbor.arrow_id == arrow.paired_arrow_id
            )
        )
        remote_ids = [row[0] for row in remote_result.all()]
        if remote_ids:
            await session.execute(
                delete(LocationNeighbor).where(
                    and_(
                        LocationNeighbor.is_auto_arrow == True,
                        or_(
                            and_(
                                LocationNeighbor.location_id == location_id,
                                LocationNeighbor.neighbor_id.in_(remote_ids),
                            ),
                            and_(
                                LocationNeighbor.location_id.in_(remote_ids),
                                LocationNeighbor.neighbor_id == location_id,
                            ),
                        )
                    )
                )
            )

    await session.delete(neighbor)
    await session.commit()

    return {"status": "deleted"}


# -------------------------------
#   FLOATING STRUCTURES (FEAT-123)
# -------------------------------
async def _ensure_district_exists(session: AsyncSession, district_id: Optional[int]) -> None:
    if district_id is None:
        return
    result = await session.execute(select(District).where(District.id == district_id))
    if result.scalars().first() is None:
        raise HTTPException(
            status_code=404,
            detail=f"Район с id={district_id} не найден",
        )


async def list_floating_structures(
    session: AsyncSession, area_id: Optional[int] = None
) -> List[FloatingStructure]:
    query = select(FloatingStructure)
    if area_id is not None:
        query = query.where(FloatingStructure.area_id == area_id)
    result = await session.execute(query.order_by(FloatingStructure.id.asc()))
    return result.scalars().all()


async def get_floating_structure(
    session: AsyncSession, structure_id: int
) -> Optional[FloatingStructure]:
    result = await session.execute(
        select(FloatingStructure).where(FloatingStructure.id == structure_id)
    )
    return result.scalars().first()


async def create_floating_structure(session: AsyncSession, data) -> FloatingStructure:
    await _ensure_district_exists(session, data.internal_district_id)
    obj = FloatingStructure(
        name=data.name,
        description=data.description,
        icon_url=data.icon_url,
        route_json=data.route_json,
        speed=data.speed,
        started_at=data.started_at,
        internal_district_id=data.internal_district_id,
        area_id=data.area_id,
    )
    session.add(obj)
    await session.commit()
    await session.refresh(obj)
    return obj


async def update_floating_structure(
    session: AsyncSession, structure_id: int, data
) -> FloatingStructure:
    obj = await get_floating_structure(session, structure_id)
    if obj is None:
        raise HTTPException(status_code=404, detail="Плавающая структура не найдена")

    payload = data.dict(exclude_unset=True)
    if 'internal_district_id' in payload:
        await _ensure_district_exists(session, payload['internal_district_id'])

    for field, value in payload.items():
        setattr(obj, field, value)

    await session.commit()
    await session.refresh(obj)
    return obj


async def delete_floating_structure(session: AsyncSession, structure_id: int) -> None:
    obj = await get_floating_structure(session, structure_id)
    if obj is None:
        raise HTTPException(status_code=404, detail="Плавающая структура не найдена")
    await session.delete(obj)
    await session.commit()


# -----------------------------------------------------------------------------
# SEA GEOGRAPHY (FEAT-213)
# -----------------------------------------------------------------------------
# Ports (Locations.is_port), sea zones (Locations.is_sea_zone, locations of a
# hidden country) and the zone a port opens to (Locations.port_sea_zone_id).
# Ships, stops and passes are character-service's — read via sea_read.py.
# Invariant G4: a deck has no LocationNeighbors / arrow links, a zone links
# only to zones, so zones never join the land graph (caravans, patrols, map).

SEA_ZONE_NOT_HIDDEN = "Морские зоны создаются в скрытой стране (например, «Моря»)"
SEA_ZONE_LINKS_ONLY_ZONES = "Морские зоны соединяются только с морскими зонами"
SEA_ZONE_NOT_PORT = "Морская зона не может быть портом"
SEA_ZONE_NOT_STARTING = "Морская зона не может быть стартовой локацией"
SEA_ZONE_NOT_DECK = "Палуба корабля «{name}» не может быть морской зоной"
SEA_ZONE_HAS_LINKS = "Сначала уберите переходы этой морской зоны"
SEA_ZONE_USED_BY_PORT = "Эта морская зона — выход в море для порта «{name}»"
SEA_PORT_ZONE_PORTS_ONLY = "Выход в море задаётся только порту"
SEA_PORT_ZONE_NOT_ZONE = "Выход в море — это морская зона (локация с флажком «Морская зона»)"
SEA_PORT_ON_ROUTE = "Порт входит в маршрут корабля «{name}»"
SEA_DECK_NO_LINKS = "Палуба корабля не соединяется переходами"
SEA_DECK_DELETE = "Это палуба корабля «{name}» — сначала удалите корабль"


async def _region_country_hidden(session: AsyncSession, district_id: Optional[int],
                                 region_id: Optional[int]) -> bool:
    """Is the country above this district / region hidden? Unresolvable = not hidden."""
    if district_id:
        region_id = (await session.execute(
            select(District.region_id).where(District.id == district_id)
        )).scalar()
    if not region_id:
        return False
    hidden = (await session.execute(
        select(Country.is_hidden)
        .select_from(Region)
        .join(Country, Country.id == Region.country_id)
        .where(Region.id == region_id)
    )).scalar()
    return bool(hidden)


async def _zone_flags(session: AsyncSession, location_ids) -> Dict[int, bool]:
    ids = sorted({int(i) for i in location_ids if i is not None})
    if not ids:
        return {}
    rows = (await session.execute(
        select(Location.id, Location.is_sea_zone).where(Location.id.in_(ids))
    )).all()
    return {int(i): bool(z) for i, z in rows}


async def validate_sea_fields(session: AsyncSession, location: Optional[Location], data: dict) -> None:
    """FEAT-213 §3.12: port / sea zone rules for a location create (``location`` None) or update.

    ``data`` holds only the fields being written; explicit nulls of the sea fields are already removed and a
    ``port_sea_zone_id`` of 0 is already turned into None (= clear). Mutates ``data``: unflagging a port clears
    its zone. Raises 409 with a Russian text."""
    def prev(name, default=None):
        return getattr(location, name, default) if location is not None else default

    was_port, was_zone = bool(prev('is_port', False)), bool(prev('is_sea_zone', False))
    is_port = bool(data.get('is_port', was_port))
    is_zone = bool(data.get('is_sea_zone', was_zone))
    is_starting = bool(data.get('is_starting', prev('is_starting', False)))
    location_id = prev('id')

    # Ports: a port on a ship's route stays a port; the zone link is for ports only.
    if was_port and not is_port and location_id is not None:
        on_route = await sea_read.ships_stopping_at(session, [location_id])
        if on_route:
            raise HTTPException(status_code=409, detail=SEA_PORT_ON_ROUTE.format(name=on_route[0].name))
    if not is_port:
        if data.get('port_sea_zone_id') is not None:
            raise HTTPException(status_code=409, detail=SEA_PORT_ZONE_PORTS_ONLY)
        if prev('port_sea_zone_id') is not None or 'port_sea_zone_id' in data:
            data['port_sea_zone_id'] = None
    zone_id = data.get('port_sea_zone_id')
    if zone_id is not None:
        if not (await _zone_flags(session, [zone_id])).get(int(zone_id)):
            raise HTTPException(status_code=409, detail=SEA_PORT_ZONE_NOT_ZONE)

    # Sea zones.
    if is_zone:
        if is_port:
            raise HTTPException(status_code=409, detail=SEA_ZONE_NOT_PORT)
        if is_starting:
            raise HTTPException(status_code=409, detail=SEA_ZONE_NOT_STARTING)
        district_id = data.get('district_id', prev('district_id'))
        region_id = data.get('region_id', prev('region_id'))
        if not await _region_country_hidden(session, district_id, region_id):
            raise HTTPException(status_code=409, detail=SEA_ZONE_NOT_HIDDEN)
        if not was_zone and location_id is not None:
            ship = await sea_read.ship_by_deck(session, location_id)
            if ship is not None:
                raise HTTPException(status_code=409, detail=SEA_ZONE_NOT_DECK.format(name=ship.name))
            land_neighbor = (await session.execute(
                select(LocationNeighbor.id)
                .join(Location, Location.id == LocationNeighbor.neighbor_id)
                .where(LocationNeighbor.location_id == location_id, Location.is_sea_zone.is_(False))
                .limit(1)
            )).scalar()
            if land_neighbor is not None:
                raise HTTPException(status_code=409, detail=SEA_ZONE_LINKS_ONLY_ZONES)
    elif was_zone and location_id is not None:
        has_links = (await session.execute(
            select(LocationNeighbor.id).where(
                (LocationNeighbor.location_id == location_id) | (LocationNeighbor.neighbor_id == location_id)
            ).limit(1)
        )).scalar()
        if has_links is not None:
            raise HTTPException(status_code=409, detail=SEA_ZONE_HAS_LINKS)
        port_name = (await session.execute(
            select(Location.name).where(Location.port_sea_zone_id == location_id).order_by(Location.id).limit(1)
        )).scalar()
        if port_name is not None:
            raise HTTPException(status_code=409, detail=SEA_ZONE_USED_BY_PORT.format(name=port_name))


# FEAT-216: a customs post («Таможня») stands on land only — never on a ship's deck or a sea zone.
CUSTOMS_NOT_AT_SEA = "Таможня не может стоять на корабле или в море"


async def validate_customs_flag(session: AsyncSession, location: Optional[Location], data: dict) -> None:
    """FEAT-216 §3.4: refuse ``is_customs`` on a ship's deck or a sea zone (400, Russian text).

    ``data`` holds only the fields being written (explicit nulls already removed). Checked against the
    resulting state, so flagging a customs post as a sea zone is refused too."""
    def prev(name, default=None):
        return getattr(location, name, default) if location is not None else default

    if not bool(data.get('is_customs', prev('is_customs', False))):
        return
    if bool(data.get('is_sea_zone', prev('is_sea_zone', False))):
        raise HTTPException(status_code=400, detail=CUSTOMS_NOT_AT_SEA)
    location_id = prev('id')
    if location_id is not None and await sea_read.ship_by_deck(session, location_id) is not None:
        raise HTTPException(status_code=400, detail=CUSTOMS_NOT_AT_SEA)


# FEAT-217: a pirate haven («Пиратская гавань») is a port that accepts every ship and has no customs.
PIRATE_HAVEN_PORTS_ONLY = "Пиратской гаванью может быть только порт"
PIRATE_HAVEN_NOT_CUSTOMS = "Пиратская гавань не может быть таможней"


def validate_pirate_haven_flag(location: Optional[Location], data: dict) -> None:
    """FEAT-217 §3.2: ``is_pirate_haven`` only on a port and never together with ``is_customs`` (400).

    ``data`` holds only the fields being written (explicit nulls already removed); checked against the
    resulting state, so unflagging the port of a haven or making a haven a customs post is refused too."""
    def prev(name, default=None):
        return getattr(location, name, default) if location is not None else default

    if not bool(data.get('is_pirate_haven', prev('is_pirate_haven', False))):
        return
    if not bool(data.get('is_port', prev('is_port', False))):
        raise HTTPException(status_code=400, detail=PIRATE_HAVEN_PORTS_ONLY)
    if bool(data.get('is_customs', prev('is_customs', False))):
        raise HTTPException(status_code=400, detail=PIRATE_HAVEN_NOT_CUSTOMS)


# FEAT-217 §3.8 L1: decks of player-owned ships. character-service picks an orphan deck (no ship bound, nobody
# standing there) or asks for a new one; the deck is a plain location of a hidden-country region with no links.
SHIP_DECK_REGION_NOT_FOUND = "Регион для палуб не найден"
SHIP_DECK_REGION_NOT_HIDDEN = "Палубы кораблей создаются в регионе скрытой страны"
SHIP_DECK_NOT_FOUND = "Локация палубы не найдена"
SHIP_DECK_OTHER_REGION = "Локация палубы находится в другом регионе"
SHIP_DECK_NOT_PLAIN = "Порт или морская зона не может быть палубой"
SHIP_DECK_HAS_LINKS = "У палубы не должно быть переходов"
SHIP_DECK_TAKEN = "Это уже палуба корабля «{name}»"
SHIP_DECK_DESCRIPTION = ""
SHIP_DECK_RECOMMENDED_LEVEL = 1
# Locations.image_url is VARCHAR(255) while the contract allows 512 — a longer url is dropped, not failed.
LOCATION_IMAGE_URL_MAX = 255


def _deck_image(image_url: Optional[str]) -> Optional[str]:
    if image_url is None:
        return None
    if len(image_url) > LOCATION_IMAGE_URL_MAX:
        logger.warning("Ship deck image url longer than %s chars is dropped", LOCATION_IMAGE_URL_MAX)
        return ""
    return image_url


async def create_or_rename_ship_deck(session: AsyncSession, region_id: int, name: str,
                                     image_url: Optional[str], location_id: Optional[int]) -> Location:
    """Create a deck location in ``region_id`` (a region of a hidden country) or rename an orphan one.

    400 region not hidden; 404 region / location missing; 409 the orphan is in another region, is a port / zone,
    has LocationNeighbors / arrow links or is already a ship's deck. Commits."""
    region_hidden = (await session.execute(
        select(Country.is_hidden)
        .select_from(Region)
        .join(Country, Country.id == Region.country_id)
        .where(Region.id == int(region_id))
    )).first()
    if region_hidden is None:
        raise HTTPException(status_code=404, detail=SHIP_DECK_REGION_NOT_FOUND)
    if not bool(region_hidden[0]):
        raise HTTPException(status_code=400, detail=SHIP_DECK_REGION_NOT_HIDDEN)
    image = _deck_image(image_url)

    if location_id is None:
        deck = Location(
            name=name, region_id=int(region_id), district_id=None, parent_id=None, type='location',
            image_url=image or "", description=SHIP_DECK_DESCRIPTION,
            recommended_level=SHIP_DECK_RECOMMENDED_LEVEL, quick_travel_marker=False, no_quick_move=False,
            marker_type='safe', is_starting=False, is_port=False, is_sea_zone=False, port_sea_zone_id=None,
            is_customs=False, is_pirate_haven=False,
        )
        session.add(deck)
        await session.commit()
        await session.refresh(deck)
        return deck

    deck = (await session.execute(select(Location).where(Location.id == int(location_id)))).scalars().first()
    if deck is None:
        raise HTTPException(status_code=404, detail=SHIP_DECK_NOT_FOUND)
    deck_region = deck.region_id
    if deck_region is None and deck.district_id is not None:
        deck_region = (await session.execute(
            select(District.region_id).where(District.id == deck.district_id)
        )).scalar()
    if deck_region is None or int(deck_region) != int(region_id):
        raise HTTPException(status_code=409, detail=SHIP_DECK_OTHER_REGION)
    if bool(deck.is_port) or bool(deck.is_sea_zone):
        raise HTTPException(status_code=409, detail=SHIP_DECK_NOT_PLAIN)
    linked = (await session.execute(
        select(LocationNeighbor.id).where(
            (LocationNeighbor.location_id == deck.id) | (LocationNeighbor.neighbor_id == deck.id)
        ).limit(1)
    )).scalar()
    arrow = (await session.execute(
        select(ArrowNeighbor.id).where(ArrowNeighbor.location_id == deck.id).limit(1)
    )).scalar()
    if linked is not None or arrow is not None:
        raise HTTPException(status_code=409, detail=SHIP_DECK_HAS_LINKS)
    ship = await sea_read.ship_by_deck(session, deck.id)
    if ship is not None:
        raise HTTPException(status_code=409, detail=SHIP_DECK_TAKEN.format(name=ship.name))
    deck.name = name
    if image is not None:
        deck.image_url = image
    await session.commit()
    await session.refresh(deck)
    return deck


async def check_neighbor_links(session: AsyncSession, location_id: int, other_ids) -> None:
    """G4: a deck gets no transitions, a sea zone links only to zones (409 otherwise)."""
    others = sorted({int(i) for i in other_ids if i is not None and int(i) != int(location_id)})
    if not others:
        return
    if await sea_read.ships_by_decks(session, [location_id, *others]):
        raise HTTPException(status_code=409, detail=SEA_DECK_NO_LINKS)
    flags = await _zone_flags(session, [location_id, *others])
    mine = flags.get(int(location_id), False)
    if any(flags.get(o, mine) != mine for o in others):
        raise HTTPException(status_code=409, detail=SEA_ZONE_LINKS_ONLY_ZONES)


async def check_not_deck(session: AsyncSession, location_id: int) -> None:
    """A deck is never linked to a transition arrow (G4)."""
    if await sea_read.ship_by_deck(session, location_id) is not None:
        raise HTTPException(status_code=409, detail=SEA_DECK_NO_LINKS)


async def check_location_deletable(session: AsyncSession, location_id: int) -> None:
    """A ship's deck or a port on a ship's route can't be deleted from the locations admin (409).
    Deleting a zone used by ports is allowed (FK SET NULL; ships skip such a port until fixed)."""
    ship = await sea_read.ship_by_deck(session, location_id)
    if ship is not None:
        raise HTTPException(status_code=409, detail=SEA_DECK_DELETE.format(name=ship.name))
    on_route = await sea_read.ships_stopping_at(session, [location_id])
    if on_route:
        raise HTTPException(status_code=409, detail=SEA_PORT_ON_ROUTE.format(name=on_route[0].name))


async def _sea_location_infos(session: AsyncSession, location_ids) -> Dict[int, dict]:
    """Location → region → country (+ area) for the given ids, one query.

    A location hangs off a district or, standalone, a region directly;
    District.region_id is NOT NULL even for nested districts.
    """
    ids = sorted({int(i) for i in location_ids if i is not None})
    if not ids:
        return {}
    region_id_expr = sa_func.coalesce(District.region_id, Location.region_id)
    stmt = (
        select(
            Location.id, Location.name, Location.port_sea_zone_id,
            Region.id, Region.name,
            Country.id, Country.name, Country.area_id,
        )
        .select_from(Location)
        .outerjoin(District, District.id == Location.district_id)
        .outerjoin(Region, Region.id == region_id_expr)
        .outerjoin(Country, Country.id == Region.country_id)
        .where(Location.id.in_(ids))
    )
    rows = (await session.execute(stmt)).all()
    infos = {}
    for (loc_id, name, zone_id, region_id, region_name,
         country_id, country_name, area_id) in rows:
        infos[int(loc_id)] = {
            "id": int(loc_id),
            "name": name,
            "port_sea_zone_id": int(zone_id) if zone_id is not None else None,
            "region_id": region_id,
            "region_name": region_name,
            "country_id": country_id,
            "country_name": country_name,
            "area_id": area_id,
        }
    return infos


async def list_sea_ports(session: AsyncSession) -> List[dict]:
    """L5: every port with its region / country and the zone it opens to."""
    ids = (
        await session.execute(
            select(Location.id).where(Location.is_port.is_(True)).order_by(Location.name.asc(), Location.id.asc())
        )
    ).scalars().all()
    infos = await _sea_location_infos(session, ids)
    zone_names = {}
    zone_ids = {i["port_sea_zone_id"] for i in infos.values() if i["port_sea_zone_id"] is not None}
    if zone_ids:
        zone_names = {int(i): n for i, n in (await session.execute(
            select(Location.id, Location.name).where(Location.id.in_(sorted(zone_ids)))
        )).all()}
    out = []
    for loc_id in ids:
        info = infos.get(int(loc_id))
        if info is None:
            continue
        out.append({**info, "port_sea_zone_name": zone_names.get(info["port_sea_zone_id"])})
    return out


async def list_sea_zones(session: AsyncSession) -> List[dict]:
    """L8: every sea zone with its sea (region), country and its neighbour zones."""
    ids = (
        await session.execute(
            select(Location.id).where(Location.is_sea_zone.is_(True)).order_by(Location.name.asc(), Location.id.asc())
        )
    ).scalars().all()
    if not ids:
        return []
    infos = await _sea_location_infos(session, ids)
    neighbors: Dict[int, set] = {int(i): set() for i in ids}
    rows = (await session.execute(
        select(LocationNeighbor.location_id, LocationNeighbor.neighbor_id)
        .where(LocationNeighbor.location_id.in_(list(ids)))
    )).all()
    for a, b in rows:
        if int(b) in neighbors and int(a) != int(b):
            neighbors[int(a)].add(int(b))
    out = []
    for loc_id in ids:
        info = infos.get(int(loc_id))
        if info is None:
            continue
        out.append({
            "id": info["id"],
            "name": info["name"],
            "region_id": info["region_id"],
            "region_name": info["region_name"],
            "country_name": info["country_name"],
            "neighbor_ids": sorted(neighbors[int(loc_id)]),
        })
    return out


# -----------------------------------------------------------------------------
# GATHERING NODE — ADMIN CRUD (FEAT-128)
# -----------------------------------------------------------------------------
async def _ensure_location_exists(session: AsyncSession, location_id: int) -> None:
    """Raise 404 if Locations.id does not exist."""
    result = await session.execute(
        select(Location.id).where(Location.id == location_id)
    )
    if result.scalars().first() is None:
        raise HTTPException(status_code=404, detail="Локация не найдена")


async def _ensure_item_exists(session: AsyncSession, item_id: int) -> None:
    """Cross-service existence check on the shared `items` table.

    The `items` table is owned by inventory-service. We use a raw SELECT
    (no FK by codebase convention 2.5#6).
    """
    result = await session.execute(
        text("SELECT id FROM items WHERE id = :iid"),
        {"iid": item_id},
    )
    if result.fetchone() is None:
        raise HTTPException(status_code=422, detail="Предмет не найден")


async def _fetch_item_brief(
    session: AsyncSession, item_ids: List[int]
) -> Dict[int, Dict[str, Optional[str]]]:
    """Batch-fetch name/image/item_type from items table for a list of ids."""
    if not item_ids:
        return {}
    # SQLAlchemy text() with `expanding` bindparam for IN clause
    from sqlalchemy import bindparam
    stmt = text(
        "SELECT id, name, image, item_type FROM items WHERE id IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    result = await session.execute(stmt, {"ids": list(item_ids)})
    out: Dict[int, Dict[str, Optional[str]]] = {}
    for row in result.fetchall():
        out[int(row[0])] = {
            "name": row[1],
            "image": row[2],
            "item_type": row[3],
        }
    return out


def _serialize_gathering_node(
    node: GatheringNode, item_brief: Optional[Dict[str, Optional[str]]] = None
) -> dict:
    """Convert a GatheringNode ORM row + optional item brief into a dict suitable
    for `GatheringNodeAdmin` response (works with `orm_mode`-style validation
    when wrapped via `parse_obj`)."""
    return {
        "id": node.id,
        "location_id": node.location_id,
        "node_name": node.node_name,
        "category": node.category,
        "result_item_id": node.result_item_id,
        "result_quantity_per_gather": node.result_quantity_per_gather,
        "stamina_per_gather": node.stamina_per_gather,
        "daily_bank_max": node.daily_bank_max,
        "current_bank": node.current_bank,
        "allow_concurrent_gather": bool(node.allow_concurrent_gather),
        "depleted_at": _ensure_aware_utc(node.depleted_at),
        "restore_at": _ensure_aware_utc(node.restore_at),
        "is_enabled": bool(node.is_enabled),
        "required_skill_rank": getattr(node, "required_skill_rank", None),
        "created_at": _ensure_aware_utc(node.created_at),
        "updated_at": _ensure_aware_utc(node.updated_at),
        "result_item_name": (item_brief or {}).get("name"),
        "result_item_image": (item_brief or {}).get("image"),
        "result_item_type": (item_brief or {}).get("item_type"),
    }


async def list_gathering_nodes_admin(
    session: AsyncSession, location_id: int
) -> List[dict]:
    """List all gathering nodes for a location (admin view, includes disabled)."""
    await _ensure_location_exists(session, location_id)
    result = await session.execute(
        select(GatheringNode)
        .where(GatheringNode.location_id == location_id)
        .order_by(GatheringNode.id.asc())
    )
    nodes: List[GatheringNode] = list(result.scalars().all())
    item_ids = {n.result_item_id for n in nodes if n.result_item_id is not None}
    items_brief = await _fetch_item_brief(session, list(item_ids))
    return [_serialize_gathering_node(n, items_brief.get(n.result_item_id)) for n in nodes]


async def create_gathering_node_admin(
    session: AsyncSession, location_id: int, data: GatheringNodeAdminCreate
) -> dict:
    """Create a new gathering node for a location.

    - Verifies location exists (404 if not).
    - Verifies result_item_id exists in items table (422 with Russian message if not).
    - Initializes current_bank = daily_bank_max, depleted_at = NULL, restore_at = NULL.
    """
    await _ensure_location_exists(session, location_id)
    await _ensure_item_exists(session, data.result_item_id)

    node = GatheringNode(
        location_id=location_id,
        node_name=data.node_name,
        category=data.category,
        result_item_id=data.result_item_id,
        result_quantity_per_gather=data.result_quantity_per_gather,
        stamina_per_gather=data.stamina_per_gather,
        daily_bank_max=data.daily_bank_max,
        current_bank=data.daily_bank_max,
        allow_concurrent_gather=bool(data.allow_concurrent_gather),
        depleted_at=None,
        restore_at=None,
        is_enabled=bool(data.is_enabled),
        required_skill_rank=data.required_skill_rank,
    )
    session.add(node)
    await session.commit()
    await session.refresh(node)

    items_brief = await _fetch_item_brief(session, [node.result_item_id])
    return _serialize_gathering_node(node, items_brief.get(node.result_item_id))


async def update_gathering_node_admin(
    session: AsyncSession,
    node_id: int,
    data: GatheringNodeAdminUpdate,
) -> dict:
    """Partial-update a gathering node.

    Active sessions are NOT affected: their `effective_*` snapshots ensure
    they finish with the bonuses they started with.
    `current_bank` is left unchanged here — admins use the dedicated
    `restore` endpoint to top it up. If `daily_bank_max` is set lower than
    `current_bank`, we clamp `current_bank` down to the new max (per spec
    decision in 3.1.2).
    """
    result = await session.execute(
        select(GatheringNode).where(GatheringNode.id == node_id)
    )
    node: Optional[GatheringNode] = result.scalars().first()
    if node is None:
        raise HTTPException(status_code=404, detail="Нода добычи не найдена")

    payload = data.dict(exclude_unset=True)

    # Cross-service item existence check if result_item_id is being changed
    if "result_item_id" in payload and payload["result_item_id"] != node.result_item_id:
        await _ensure_item_exists(session, payload["result_item_id"])

    for field, value in payload.items():
        setattr(node, field, value)

    # Clamp current_bank if daily_bank_max was lowered below it.
    if "daily_bank_max" in payload and node.current_bank > node.daily_bank_max:
        node.current_bank = node.daily_bank_max

    await session.commit()
    await session.refresh(node)

    items_brief = await _fetch_item_brief(session, [node.result_item_id])
    return _serialize_gathering_node(node, items_brief.get(node.result_item_id))


async def delete_gathering_node_admin(
    session: AsyncSession, node_id: int
) -> None:
    """Delete a gathering node. FK ON DELETE CASCADE removes its sessions."""
    result = await session.execute(
        select(GatheringNode).where(GatheringNode.id == node_id)
    )
    node: Optional[GatheringNode] = result.scalars().first()
    if node is None:
        raise HTTPException(status_code=404, detail="Нода добычи не найдена")

    await session.execute(
        delete(GatheringNode).where(GatheringNode.id == node_id)
    )
    await session.commit()


async def restore_gathering_node_admin(
    session: AsyncSession, node_id: int
) -> dict:
    """Manual full restore: current_bank=daily_bank_max, clear depleted_at/restore_at."""
    result = await session.execute(
        select(GatheringNode).where(GatheringNode.id == node_id)
    )
    node: Optional[GatheringNode] = result.scalars().first()
    if node is None:
        raise HTTPException(status_code=404, detail="Нода добычи не найдена")

    node.current_bank = node.daily_bank_max
    node.depleted_at = None
    node.restore_at = None

    await session.commit()
    await session.refresh(node)

    items_brief = await _fetch_item_brief(session, [node.result_item_id])
    return _serialize_gathering_node(node, items_brief.get(node.result_item_id))
    await session.commit()


# -----------------------------------------------------------------------------
# GATHERING — CLIENT-FACING HELPERS (FEAT-128 task #11)
# -----------------------------------------------------------------------------
#
# This block adds the lazy-restore + lazy-finalize machinery surfaced from
# `GET /locations/{id}/client/details`. See FEAT-128 sections 3.5.2 and 3.6.
#
# Key invariants:
#   - Lazy-restore: when a node's `restore_at` is in the past, refill the bank
#     and clear depletion timestamps before returning data. Idempotent.
#   - Lazy-finalize: any active session whose `complete_at` is past is closed
#     (status -> completed | inventory_full) and the resource is awarded via
#     inventory-service. Bank is decremented atomically; on inventory_full we
#     re-credit the unused portion back to the bank.
#   - Both helpers use SELECT ... FOR UPDATE on the row level so a manual cancel
#     racing with the lazy finalize sees a consistent state.
#   - Cross-service inventory call is best-effort: a 5xx/timeout leaves the
#     session as `active` so the next poll retries. We never break the calling
#     `client/details` request because of an inventory hiccup.


def _ensure_aware_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Treat naive timestamps coming from MySQL as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


async def lazy_restore_depleted_nodes(
    session: AsyncSession, location_id: int
) -> None:
    """Refill any depleted gathering nodes on the location whose restore_at
    has passed.

    Atomically sets `current_bank = daily_bank_max`, `depleted_at = NULL`,
    `restore_at = NULL`. Driven by a single UPDATE so it remains race-safe
    against concurrent gather-finalize hits.
    """
    await session.execute(
        text(
            "UPDATE gathering_nodes "
            "SET current_bank = daily_bank_max, "
            "    depleted_at = NULL, "
            "    restore_at = NULL "
            "WHERE location_id = :lid "
            "  AND restore_at IS NOT NULL "
            "  AND restore_at <= NOW()"
        ),
        {"lid": location_id},
    )
    # Commit happens at the boundary (caller). We don't commit here so that
    # the lazy-restore + lazy-finalize sequence inside `client/details` shares
    # a single transaction.


def _roll_double_units(base_quantity: int, double_chance_pct: float) -> int:
    """Per-base-unit double-roll. Returns the number of EXTRA units rolled.

    Per FEAT-128 section 3.6: for each base unit, roll uniform 0..100 and add
    one if the roll succeeds. Sum of extras is returned (clamping happens at
    the caller).
    """
    if base_quantity <= 0 or double_chance_pct <= 0:
        return 0
    extras = 0
    threshold = double_chance_pct
    for _ in range(base_quantity):
        if random.random() * 100.0 < threshold:
            extras += 1
    return extras


async def _award_via_inventory(
    character_id: int,
    skill_slug: str,
    result_item_id: int,
    granted_quantity: int,
    tool_inventory_item_id: Optional[int],
) -> Optional[Dict]:
    """Best-effort POST to inventory-service /internal/.../gathering/award.

    Returns the parsed JSON on success, None on any transport / 5xx failure.
    The caller must treat None as "leave the session active and retry next
    poll" — never propagate the error to the client/details handler.
    """
    payload = {
        "skill_slug": skill_slug,
        "result_item_id": int(result_item_id),
        "result_quantity": int(granted_quantity),
        "xp_to_add": int(granted_quantity),  # 1 XP per unit gathered, FEAT-128 §1
        "tool_inventory_item_id": (
            int(tool_inventory_item_id)
            if tool_inventory_item_id is not None
            else None
        ),
        "tool_durability_to_consume": (
            int(granted_quantity) if tool_inventory_item_id is not None else 0
        ),
    }
    url = (
        f"{settings.INVENTORY_SERVICE_URL}"
        f"/inventory/internal/characters/{character_id}/gathering/award"
    )
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                url, json=payload, headers=_internal_token_headers(),
            )
        if resp.status_code != 200:
            logger.warning(
                "gathering award returned status %s for char %s: %s",
                resp.status_code, character_id, resp.text,
            )
            # 4xx is a permanent input error — surface as non-success so the
            # session retries (in case of transient validation drift). For
            # 5xx/timeouts we also retry. Either way, return None.
            return None
        return resp.json()
    except Exception as exc:
        logger.warning(
            "gathering award call failed for char %s: %s", character_id, exc,
        )
        return None


async def _get_tool_current_durability(
    session: AsyncSession, tool_inventory_item_id: int
) -> Optional[int]:
    """Read `character_inventory.current_durability` for a tool slot from the
    shared DB. Returns None if the row is missing or has NULL durability
    (NULL = full per inventory-service convention).

    Per FEAT-128 §3.5.4: the durability cap on awarded units is
    `current_durability_now + 1` (one grace unit on the very last point).
    """
    try:
        result = await session.execute(
            text(
                "SELECT current_durability FROM character_inventory "
                "WHERE id = :iid LIMIT 1"
            ),
            {"iid": tool_inventory_item_id},
        )
        row = result.fetchone()
    except Exception as exc:
        logger.warning(
            "Failed to read tool durability for inventory_item_id %s: %s",
            tool_inventory_item_id, exc,
        )
        return None
    if row is None:
        return None
    val = row[0]
    if val is None:
        # NULL = full — no cap from durability is meaningful here, return a
        # sentinel large value so the caller's `min(...)` is a no-op.
        return None
    return int(val)


# Snapshot of node category -> skill slug used by the inventory award call.
_CATEGORY_TO_SKILL_SLUG = {
    "ore": "mining",
    "herb": "herbalism",
    "wood": "woodcutting",
    "ingredient": "foraging",  # FEAT-165
}


async def finalize_due_sessions(
    db: AsyncSession, character_id: Optional[int] = None
) -> List[Dict]:
    """Lazy-finalize active gathering sessions whose `complete_at <= NOW()`.

    Reusable from both `client/details` (no character filter — finalizes any
    overdue session globally so the location surface stays consistent) and
    the per-character poll endpoint (filtered to one character).

    For each due session:
      1. SELECT FOR UPDATE the session row + parent node row.
      2. Roll the base + per-unit double-chance to compute desired quantity.
      3. Cap by `tool_durability_at_start + 1` per FEAT-128 §3.5.4. Since we
         do not snapshot starting durability, we read the tool's current
         durability now (i.e. what's left after any prior partial spends) and
         use `current_durability_now + 1` as the cap. Without a tool, no cap.
      4. Cap by `current_bank` of the node (the pool can't go negative).
      5. Decrement bank atomically; if it hits 0, mark depleted and start the
         24h restore timer.
      6. Call inventory-service award (best-effort). If it fails, leave the
         session active for retry on the next poll.
      7. Apply the response: status=completed | inventory_full,
         finished_at=NOW(), result_quantity=actual_quantity_added,
         xp_awarded=response.xp_awarded.
      8. If inventory was full and only part of the granted units was
         accepted, re-credit the unused portion back to the bank (which may
         also resurrect the node from `depleted` back to live).

    Returns the list of finalize summary dicts (one per finalized session).
    The list is currently used by callers for logging / future extension; the
    poll endpoint will instead read the session row back to build its own
    response shape.
    """
    # 1. Find due active sessions (optionally scoped to a single character).
    sql = (
        "SELECT id FROM gathering_sessions "
        "WHERE status = 'active' AND complete_at <= NOW() "
    )
    params: Dict[str, int] = {}
    if character_id is not None:
        sql += "AND character_id = :cid "
        params["cid"] = int(character_id)
    sql += "ORDER BY complete_at ASC LIMIT 50 FOR UPDATE"

    try:
        due_rows = (await db.execute(text(sql), params)).fetchall()
    except Exception as exc:
        # Never break the calling endpoint because of a finalize SELECT
        # failure — the next poll will retry.
        logger.warning("finalize_due_sessions select failed: %s", exc)
        return []

    summaries: List[Dict] = []

    for (sess_id,) in due_rows:
        try:
            summary = await _finalize_one_session(db, int(sess_id))
            if summary is not None:
                summaries.append(summary)
        except Exception as exc:
            # Per session: log and continue. Don't poison the rest of the
            # batch and don't propagate to the calling endpoint.
            logger.exception(
                "finalize_due_sessions: failure on session %s: %s",
                sess_id, exc,
            )

    # Caller controls the outer commit (e.g. client/details handler), but if
    # there were finalizations we flush them now so subsequent reads in the
    # same transaction see updated state.
    if summaries:
        try:
            await db.commit()
        except Exception as exc:
            logger.warning("finalize_due_sessions commit failed: %s", exc)
            try:
                await db.rollback()
            except Exception:
                pass
        else:
            # FEAT-219: the session results are committed — now count them for quests
            await emit_gather_quest_events(db, summaries)

    return summaries


GATHER_QUEST_KEY_PREFIX = "gather"


def gather_quest_key(session_id: int, started_at) -> str:
    """FEAT-219 per-event key of one finished gathering session (id + its start time, not the id alone)."""
    return f"{GATHER_QUEST_KEY_PREFIX}:{int(session_id)}:{_stamp(started_at)}"


async def emit_gather_quest_events(db: AsyncSession, summaries: List[Dict]) -> None:
    """FEAT-219 §3.4: one `gather_resource` event per finished session that actually put units into the bag
    (`result_quantity` > 0). Runs after the finalizer's commit, in the same session; keyed per session so a
    replay counts nothing twice. Best effort — never breaks the gathering response."""
    done = [s for s in summaries
            if s.get("status") in ("completed", "inventory_full") and int(s.get("result_quantity") or 0) > 0
            and s.get("result_item_id")]
    if not done:
        return
    try:
        placeholders, params = _in_params("gs", [int(s["session_id"]) for s in done])
        rows = (await db.execute(
            text(f"SELECT gs.id, gs.started_at, gn.location_id FROM gathering_sessions gs "
                 f"LEFT JOIN gathering_nodes gn ON gn.id = gs.node_id WHERE gs.id IN ({placeholders})"),
            params,
        )).fetchall()
        info = {int(r[0]): (r[1], r[2]) for r in rows}
        events = []
        for s in done:
            started_at, location_id = info.get(int(s["session_id"]), (None, None))
            events.append({
                "character_id": int(s["character_id"]),
                "event_type": "gather_resource",
                "target_id": int(s["result_item_id"]),
                "increment": int(s["result_quantity"]),
                "meta": {"skill_slug": s.get("skill_slug"),
                         "location_id": int(location_id) if location_id is not None else None},
                "source_key": gather_quest_key(s["session_id"], started_at),
            })
        transitions: list = []
        await process_quest_event_batch(db, None, events, transitions)
    except Exception as exc:
        logger.warning("gather quest events failed: %s", exc)
        try:
            await db.rollback()
        except Exception:
            pass
        return
    if transitions:
        import quest_notify  # lazy: quest_notify imports crud
        await quest_notify.notify_transitions(transitions)


async def _finalize_one_session(
    db: AsyncSession, session_id: int
) -> Optional[Dict]:
    """Finalize a single overdue gathering session. Returns a summary dict on
    success, None if the session was no longer active by the time we locked
    it (raced with manual cancel)."""
    # Re-lock the row with FOR UPDATE so a concurrent cancel can't slip in.
    sess_row = (
        await db.execute(
            text(
                "SELECT id, node_id, character_id, tool_inventory_item_id, "
                "       complete_at, effective_double_chance_pct, "
                "       stamina_paid, status "
                "FROM gathering_sessions "
                "WHERE id = :sid FOR UPDATE"
            ),
            {"sid": session_id},
        )
    ).fetchone()
    if sess_row is None:
        return None
    if sess_row.status != "active":
        # Already cancelled/finalized between the outer SELECT and this lock.
        return None

    node_id = int(sess_row.node_id)
    character_id = int(sess_row.character_id)
    tool_inv_id = (
        int(sess_row.tool_inventory_item_id)
        if sess_row.tool_inventory_item_id is not None
        else None
    )
    double_chance_pct = float(sess_row.effective_double_chance_pct or 0.0)

    # Lock the parent node so concurrent finalizers serialize on the bank.
    node_row = (
        await db.execute(
            text(
                "SELECT id, location_id, node_name, category, result_item_id, "
                "       result_quantity_per_gather, current_bank, "
                "       daily_bank_max "
                "FROM gathering_nodes WHERE id = :nid FOR UPDATE"
            ),
            {"nid": node_id},
        )
    ).fetchone()
    if node_row is None:
        # Node was deleted — close the session as cancelled to keep the table
        # clean.
        await db.execute(
            text(
                "UPDATE gathering_sessions "
                "SET status = 'cancelled', finished_at = NOW(), "
                "    result_quantity = 0, xp_awarded = 0 "
                "WHERE id = :sid"
            ),
            {"sid": session_id},
        )
        return {
            "session_id": session_id,
            "node_id": node_id,
            "character_id": character_id,
            "tool_inventory_item_id": tool_inv_id,
            "status": "cancelled",
            "result_quantity": 0,
            "xp_gained": 0,
            "rank_up_to": None,
            "skill_slug": None,
            "tool_durability_remaining": None,
            "tool_broke": False,
            "node_name": None,
            "result_item_id": None,
            "result_item_name": None,
        }

    base_quantity = int(node_row.result_quantity_per_gather or 0)
    current_bank = int(node_row.current_bank or 0)
    daily_bank_max = int(node_row.daily_bank_max or 0)

    # Step 2: per-base-unit double-chance roll
    extras = _roll_double_units(base_quantity, double_chance_pct)
    desired = base_quantity + extras

    # Step 3: tool-durability cap (FEAT-128 §3.5.4)
    if tool_inv_id is not None:
        cur_dur = await _get_tool_current_durability(db, tool_inv_id)
        if cur_dur is not None:
            cap = max(0, cur_dur) + 1
            if desired > cap:
                desired = cap
    # else: no tool, no durability cap

    # Step 4: cap by available bank
    granted = max(0, min(desired, current_bank))

    # Step 5: decrement the bank atomically. We compute the new value here
    # because we already hold the row lock; a single UPDATE covers it.
    new_bank = current_bank - granted
    bank_was_depleted_now = new_bank <= 0
    if bank_was_depleted_now:
        await db.execute(
            text(
                "UPDATE gathering_nodes "
                "SET current_bank = 0, "
                "    depleted_at = NOW(), "
                "    restore_at = DATE_ADD(NOW(), INTERVAL 24 HOUR) "
                "WHERE id = :nid"
            ),
            {"nid": node_id},
        )
        new_bank = 0
    else:
        await db.execute(
            text(
                "UPDATE gathering_nodes "
                "SET current_bank = :nb "
                "WHERE id = :nid"
            ),
            {"nb": new_bank, "nid": node_id},
        )

    # Step 6: best-effort inventory-service award
    skill_slug = _CATEGORY_TO_SKILL_SLUG.get(
        str(node_row.category), "mining"
    )

    if granted == 0:
        # Nothing to award (bank empty or durability was 0 from the cap).
        # Close as completed with zeros — no inventory call needed.
        await db.execute(
            text(
                "UPDATE gathering_sessions "
                "SET status = 'completed', finished_at = NOW(), "
                "    result_quantity = 0, xp_awarded = 0 "
                "WHERE id = :sid"
            ),
            {"sid": session_id},
        )
        # No inventory call -> tool durability is whatever it currently is on
        # the row (we already read it above for the cap, may be None).
        tool_durability_now: Optional[int] = None
        if tool_inv_id is not None:
            try:
                tool_durability_now = await _get_tool_current_durability(
                    db, tool_inv_id
                )
            except Exception:
                tool_durability_now = None
        return {
            "session_id": session_id,
            "node_id": node_id,
            "character_id": character_id,
            "tool_inventory_item_id": tool_inv_id,
            "status": "completed",
            "result_quantity": 0,
            "xp_gained": 0,
            "rank_up_to": None,
            "skill_slug": skill_slug,
            "tool_durability_remaining": tool_durability_now,
            "tool_broke": False,
            "node_name": str(node_row.node_name or ""),
            "result_item_id": int(node_row.result_item_id),
            "result_item_name": None,
        }

    award_resp = await _award_via_inventory(
        character_id=character_id,
        skill_slug=skill_slug,
        result_item_id=int(node_row.result_item_id),
        granted_quantity=granted,
        tool_inventory_item_id=tool_inv_id,
    )

    if award_resp is None:
        # Inventory-service is unavailable. Roll back our bank decrement and
        # leave the session as `active` so the next poll retries.
        rollback_bank = current_bank  # original value before decrement
        await db.execute(
            text(
                "UPDATE gathering_nodes "
                "SET current_bank = :nb, "
                "    depleted_at = NULL, "
                "    restore_at = NULL "
                "WHERE id = :nid"
            ),
            {"nb": rollback_bank, "nid": node_id},
        )
        return None

    actual_added = int(award_resp.get("actual_quantity_added", 0) or 0)
    inv_full = bool(award_resp.get("inventory_full", False))
    xp_gained = int(award_resp.get("xp_awarded", 0) or 0)
    rank_up = bool(award_resp.get("rank_up", False))
    new_rank_val = award_resp.get("current_rank")
    new_rank_int = int(new_rank_val) if new_rank_val is not None else None
    # rank_up_to is the new rank number IFF a rank-up actually happened this
    # session. Otherwise None — frontend uses truthiness to detect rank-up.
    rank_up_to = new_rank_int if rank_up else None
    tool_broke = bool(award_resp.get("tool_broke", False))
    tool_durability_remaining_val = award_resp.get("tool_durability_remaining")
    tool_durability_remaining = (
        int(tool_durability_remaining_val)
        if tool_durability_remaining_val is not None
        else None
    )

    if inv_full or actual_added < granted:
        # Inventory could not absorb everything — re-credit the unused
        # portion back to the bank. If this re-credit pulls the bank back
        # above zero, undo the depletion timestamps we just set.
        unused = granted - actual_added
        new_status = "inventory_full"
        if unused > 0:
            await db.execute(
                text(
                    "UPDATE gathering_nodes "
                    "SET current_bank = LEAST(current_bank + :inc, :cap), "
                    "    depleted_at = CASE "
                    "        WHEN (current_bank + :inc) > 0 "
                    "        THEN NULL ELSE depleted_at END, "
                    "    restore_at = CASE "
                    "        WHEN (current_bank + :inc) > 0 "
                    "        THEN NULL ELSE restore_at END "
                    "WHERE id = :nid"
                ),
                {"inc": unused, "cap": daily_bank_max, "nid": node_id},
            )
    else:
        new_status = "completed"

    await db.execute(
        text(
            "UPDATE gathering_sessions "
            "SET status = :st, finished_at = NOW(), "
            "    result_quantity = :rq, xp_awarded = :xp "
            "WHERE id = :sid"
        ),
        {
            "st": new_status,
            "rq": actual_added,
            "xp": xp_gained,
            "sid": session_id,
        },
    )

    # Resolve item name for the toast (best-effort, single SELECT on items).
    result_item_name: Optional[str] = None
    try:
        items_brief = await _fetch_item_brief(db, [int(node_row.result_item_id)])
        result_item_name = (
            (items_brief.get(int(node_row.result_item_id)) or {}).get("name")
        )
    except Exception:
        result_item_name = None

    return {
        "session_id": session_id,
        "node_id": node_id,
        "character_id": character_id,
        "tool_inventory_item_id": tool_inv_id,
        "status": new_status,
        "result_quantity": actual_added,
        "xp_gained": xp_gained,
        "rank_up_to": rank_up_to,
        "skill_slug": skill_slug,
        "tool_durability_remaining": tool_durability_remaining,
        "tool_broke": tool_broke,
        "node_name": str(node_row.node_name or ""),
        "result_item_id": int(node_row.result_item_id),
        "result_item_name": result_item_name,
    }


async def _fetch_active_sessions_for_nodes(
    session: AsyncSession, node_ids: List[int]
) -> Dict[int, List[Dict]]:
    """Return active (non-overdue) sessions grouped by node_id.

    Uses a single SQL query and is callable after `finalize_due_sessions` has
    closed any overdue rows, so the listing reflects only sessions still in
    progress (`status='active' AND complete_at > NOW()`).
    """
    if not node_ids:
        return {}
    from sqlalchemy import bindparam
    stmt = text(
        "SELECT id, node_id, character_id, started_at, complete_at "
        "FROM gathering_sessions "
        "WHERE node_id IN :nids "
        "  AND status = 'active' "
        "  AND complete_at > NOW() "
        "ORDER BY complete_at ASC"
    ).bindparams(bindparam("nids", expanding=True))
    rows = (await session.execute(stmt, {"nids": list(node_ids)})).fetchall()
    out: Dict[int, List[Dict]] = {}
    for row in rows:
        out.setdefault(int(row.node_id), []).append({
            "session_id": int(row.id),
            "character_id": int(row.character_id),
            "started_at": _ensure_aware_utc(row.started_at),
            "complete_at": _ensure_aware_utc(row.complete_at),
        })
    return out


async def _fetch_character_brief_map(
    character_ids: List[int]
) -> Dict[int, Dict[str, Optional[str]]]:
    """Batch-fetch `{id: {name, avatar}}` from character-service.

    Calls `/characters/internal/{cid}/short_info` for each id (the service has
    no explicit batch endpoint — see analyst notes 2.2). Failures are
    non-fatal: we return an empty entry for that id so the surface still
    renders.

    FEAT-171 C4i: публичный `short_info` теряет баланс и может стать тоньше,
    поэтому сервис-к-сервису читает внутренний двойник с X-Internal-Token.
    """
    if not character_ids:
        return {}
    out: Dict[int, Dict[str, Optional[str]]] = {}
    async with httpx.AsyncClient(timeout=5.0) as client:
        for cid in set(character_ids):
            url = (
                f"{settings.CHARACTER_SERVICE_URL}"
                f"/characters/internal/{cid}/short_info"
            )
            try:
                resp = await client.get(url, headers=_internal_token_headers())
                if resp.status_code == 200:
                    data = resp.json() or {}
                    out[int(cid)] = {
                        "name": data.get("name", ""),
                        "avatar": data.get("avatar"),
                    }
                else:
                    out[int(cid)] = {"name": "", "avatar": None}
            except Exception as exc:
                logger.warning(
                    "short_info lookup failed for character %s via %s: %s",
                    cid, url, exc,
                )
                out[int(cid)] = {"name": "", "avatar": None}
    return out


async def _fetch_username_map(user_ids: List[int]) -> Dict[int, Optional[str]]:
    """Batch-fetch `{user_id: username}` from user-service.

    Mirrors `_fetch_character_brief_map`: user-service has no batch users
    endpoint, so we call `GET /users/{id}` once per **distinct** id. Failures
    are non-fatal — the id maps to `None` and the caller renders a fallback.
    """
    if not user_ids:
        return {}
    out: Dict[int, Optional[str]] = {}
    async with httpx.AsyncClient(timeout=5.0) as client:
        for uid in set(user_ids):
            try:
                resp = await client.get(f"{settings.USER_SERVICE_URL}/users/{uid}")
                if resp.status_code == 200:
                    data = resp.json() or {}
                    out[int(uid)] = data.get("username") or None
                else:
                    out[int(uid)] = None
            except Exception as exc:
                logger.warning("username lookup failed for user %s: %s", uid, exc)
                out[int(uid)] = None
    return out


async def fetch_gathering_nodes_with_active_sessions(
    session: AsyncSession,
    location_id: int,
    players_at_location: Optional[List[Dict]] = None,
) -> List[Dict]:
    """Build the `gathering_nodes[]` payload for `LocationClientDetails`.

    - Pulls all enabled-or-disabled nodes on the location (admins surface
      both; clients see them all and the frontend filters by `is_enabled`).
    - JOINs `result_item_*` from the shared `items` table in batch.
    - Lists each node's currently-active sessions (status='active',
      complete_at > NOW()) with character_name / avatar enriched in batch.
    - Falls back to `players_at_location` (already loaded by the
      `client/details` handler) before reaching out to character-service to
      avoid duplicate HTTP calls when the gatherer is the player viewing.
    """
    result = await session.execute(
        select(GatheringNode)
        .where(GatheringNode.location_id == location_id)
        .order_by(GatheringNode.id.asc())
    )
    nodes: List[GatheringNode] = list(result.scalars().all())
    if not nodes:
        return []

    # Batch item lookup
    item_ids = {n.result_item_id for n in nodes if n.result_item_id is not None}
    items_brief = await _fetch_item_brief(session, list(item_ids))

    # Batch active-sessions per node
    sessions_by_node = await _fetch_active_sessions_for_nodes(
        session, [n.id for n in nodes]
    )

    # Collect all character_ids needing name/avatar enrichment
    needed_cids: set = set()
    for sess_list in sessions_by_node.values():
        for sess in sess_list:
            needed_cids.add(sess["character_id"])

    # Use already-loaded players list as a no-cost lookup map first.
    player_map: Dict[int, Dict[str, Optional[str]]] = {}
    if players_at_location:
        for p in players_at_location:
            try:
                pid = int(p.get("id"))
            except (TypeError, ValueError):
                continue
            player_map[pid] = {
                "name": p.get("name") or p.get("character_name") or "",
                "avatar": p.get("avatar") or p.get("character_photo"),
            }

    missing_cids = [cid for cid in needed_cids if cid not in player_map]
    fetched_map = await _fetch_character_brief_map(missing_cids)
    char_map: Dict[int, Dict[str, Optional[str]]] = {}
    char_map.update(player_map)
    char_map.update(fetched_map)

    out: List[Dict] = []
    for n in nodes:
        item_brief = items_brief.get(n.result_item_id) or {}
        active_payload: List[Dict] = []
        for sess in sessions_by_node.get(n.id, []):
            cid = sess["character_id"]
            cdata = char_map.get(cid) or {}
            active_payload.append({
                "session_id": sess["session_id"],
                "character_id": cid,
                "character_name": cdata.get("name") or "",
                "character_avatar_url": cdata.get("avatar"),
                "started_at": sess["started_at"],
                "complete_at": sess["complete_at"],
            })

        out.append({
            "id": int(n.id),
            "node_name": n.node_name,
            "category": str(n.category),
            "result_item_id": int(n.result_item_id),
            "result_item_name": item_brief.get("name"),
            "result_item_image": item_brief.get("image"),
            "result_item_type": item_brief.get("item_type"),
            "result_quantity_per_gather": int(n.result_quantity_per_gather or 0),
            "stamina_per_gather": int(n.stamina_per_gather or 0),
            # Per spec 3.6: base_seconds = stamina_per_gather * 5 * 60
            "base_seconds": int((n.stamina_per_gather or 0) * 5 * 60),
            "current_bank": int(n.current_bank or 0),
            "daily_bank_max": int(n.daily_bank_max or 0),
            "allow_concurrent_gather": bool(n.allow_concurrent_gather),
            "tool_required": is_tool_required_for_category(str(n.category)),
            "depleted_at": _ensure_aware_utc(n.depleted_at),
            "restore_at": _ensure_aware_utc(n.restore_at),
            "is_enabled": bool(n.is_enabled),
            "required_skill_rank": getattr(n, "required_skill_rank", None),
            "active_sessions": active_payload,
        })

    return out


# -----------------------------------------------------------------------------
# GATHERING — START SESSION (FEAT-128 task #14)
# -----------------------------------------------------------------------------
#
# Implements POST /locations/{lid}/gathering-nodes/{nid}/start per FEAT-128
# section 3.5.1. The route handler in main.py is a thin wrapper; this helper
# does the bulk of validation + cross-service orchestration.
#
# Key invariants:
#   - SELECT ... FOR UPDATE on the gathering_nodes row is held from the bank /
#     concurrency check through to the gathering_sessions INSERT and final
#     COMMIT. Concurrent starts on the same node block here and re-evaluate
#     bank / occupancy on resume.
#   - Stamina is consumed via attributes-service BEFORE the session row is
#     inserted; on cross-service failure the route returns 502 and the
#     session is never created (stamina untouched per the receiving service).
#   - Auto-post creation is best-effort. If posting fails, we log and ignore;
#     the gathering session is still committed (the player has already paid
#     stamina and we don't want to roll that back over a cosmetic post).


# Mapping from gathering node category to required tool category and the
# inventory-service skill slug. Single source of truth for FEAT-128 §3.6.
_GATHER_NODE_CATEGORY_TO_TOOL_CATEGORY = {
    "ore": "pickaxe",
    "herb": "sickle",
    "wood": "axe",
}
_GATHER_NODE_CATEGORY_TO_SKILL_SLUG = {
    "ore": "mining",
    "herb": "herbalism",
    "wood": "woodcutting",
    "ingredient": "foraging",  # FEAT-165
}
# FEAT-165: categories gathered without any tool. For these a tool is not
# accepted, there is no x2 time penalty and the rank double chance applies.
TOOLLESS_GATHER_CATEGORIES = frozenset({"ingredient"})


def is_tool_required_for_category(node_category: str) -> bool:
    return str(node_category) not in TOOLLESS_GATHER_CATEGORIES

# Caps from FEAT-128 §3.6.
_GATHER_SPEED_CAP_PCT = 60.0
_GATHER_STAMINA_CAP_PCT = 50.0
_GATHER_DOUBLE_CHANCE_CAP_PCT = 80.0
_GATHER_MIN_SECONDS = 30
_GATHER_MIN_STAMINA = 1


async def _load_gathering_node_for_update(
    session: AsyncSession, node_id: int, location_id: int
):
    """Load a gathering node by id with FOR UPDATE row lock.

    Raises 404 if missing or if its `location_id` does not match the path
    (so requests like `/locations/5/gathering-nodes/12/start` referring to
    a node that belongs to location 7 fail cleanly).
    """
    stmt = (
        select(GatheringNode)
        .where(GatheringNode.id == node_id)
        .with_for_update()
    )
    result = await session.execute(stmt)
    node: Optional[GatheringNode] = result.scalars().first()
    if node is None:
        raise HTTPException(status_code=404, detail="Нода добычи не найдена")
    if int(node.location_id) != int(location_id):
        raise HTTPException(status_code=404, detail="Нода добычи не найдена")
    return node


async def _count_active_sessions_on_node(
    session: AsyncSession, node_id: int
) -> int:
    """Count sessions on a node that are still in-flight (active and not
    overdue). Sessions whose `complete_at` is past are excluded — they are
    effectively closed pending lazy finalize and shouldn't count for the
    `allow_concurrent_gather=False` guard.
    """
    result = await session.execute(
        text(
            "SELECT COUNT(*) FROM gathering_sessions "
            "WHERE node_id = :nid AND status = 'active' AND complete_at > NOW()"
        ),
        {"nid": node_id},
    )
    val = result.scalar()
    return int(val or 0)


async def _gatherers_on_node(session: AsyncSession, node_id: int) -> List[int]:
    """character_ids currently gathering a node (active, not overdue)."""
    result = await session.execute(
        text(
            "SELECT character_id FROM gathering_sessions "
            "WHERE node_id = :nid AND status = 'active' AND complete_at > NOW()"
        ),
        {"nid": node_id},
    )
    return [int(r[0]) for r in result.fetchall()]


async def active_gatherers_among(session: AsyncSession, character_ids: List[int]) -> List[int]:
    """Which of the given character_ids are actively gathering (FEAT-144 Ф3) —
    used to keep busy squadmates out of a group mob fight."""
    from sqlalchemy import bindparam
    if not character_ids:
        return []
    result = await session.execute(
        text(
            "SELECT DISTINCT character_id FROM gathering_sessions "
            "WHERE character_id IN :ids AND status = 'active' AND complete_at > NOW()"
        ).bindparams(bindparam("ids", expanding=True)),
        {"ids": list(character_ids)},
    )
    return [int(r[0]) for r in result.fetchall()]


async def _party_active_member_ids(character_id: int, location_id: int) -> set:
    """Co-located accepted squadmates of a character, via party-service (Ф3)."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{settings.PARTY_SERVICE_URL}/party/internal/active-members",
                params={"character_id": character_id, "location_id": location_id},
                headers=_internal_token_headers(),
            )
            if resp.status_code == 200:
                return set(resp.json().get("member_character_ids", []))
    except Exception as exc:
        logger.warning("party active-members failed for %s: %s", character_id, exc)
    return set()


async def _load_tool_for_gathering(
    session: AsyncSession,
    tool_inventory_item_id: int,
    character_id: int,
    node_category: str,
) -> Dict:
    """Validate a tool selection against a gathering node category.

    Performs a single raw-SQL JOIN against the shared `character_inventory`
    + `items` tables (both owned by inventory-service). All validation errors
    raise HTTPException with Russian messages and the proper status codes.

    Returns a dict with the tool's gather_* bonuses (ready to feed into the
    formula in FEAT-128 §3.6).
    """
    expected_tool_category = _GATHER_NODE_CATEGORY_TO_TOOL_CATEGORY.get(node_category)
    if expected_tool_category is None:
        # Defensive: should be impossible since node.category is constrained.
        raise HTTPException(
            status_code=422,
            detail="Неизвестная категория ноды добычи",
        )

    result = await session.execute(
        text(
            "SELECT ci.character_id, ci.current_durability, "
            "       i.item_type, i.tool_category, "
            "       COALESCE(i.gather_double_chance_bonus, 0) AS dbl, "
            "       COALESCE(i.gather_speed_bonus_pct, 0) AS spd, "
            "       COALESCE(i.gather_stamina_bonus_pct, 0) AS stm "
            "FROM character_inventory ci "
            "JOIN items i ON i.id = ci.item_id "
            "WHERE ci.id = :iid"
        ),
        {"iid": tool_inventory_item_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Инструмент не найден")

    if int(row[0]) != int(character_id):
        raise HTTPException(
            status_code=403,
            detail="Этот инструмент не принадлежит вашему персонажу",
        )

    item_type = row[2]
    tool_category_actual = row[3]

    if item_type != "gathering_tool":
        raise HTTPException(
            status_code=422,
            detail="Предмет не является инструментом сбора",
        )

    if tool_category_actual != expected_tool_category:
        raise HTTPException(
            status_code=422,
            detail="Инструмент не подходит для этого ресурса",
        )

    durability = row[1]
    # NULL durability == full per inventory-service convention; only treat
    # explicit 0 as "broken".
    if durability is not None and int(durability) <= 0:
        raise HTTPException(status_code=422, detail="Инструмент сломан")

    return {
        "gather_double_chance_bonus": float(row[4] or 0.0),
        "gather_speed_bonus_pct": float(row[5] or 0.0),
        "gather_stamina_bonus_pct": float(row[6] or 0.0),
    }


async def _fetch_rank_bonuses_for_category(
    character_id: int, node_category: str
) -> Dict[str, float]:
    """Cross-service GET to inventory-service to read the character's current
    gathering-skill rank bonuses for the matching skill (mining/herbalism/
    woodcutting). Returns a dict with `S_speed`, `S_stamina`, `S_double` keys.

    On any cross-service failure we degrade gracefully: rank bonuses default
    to zero. This matches the lazy-create behaviour on the inventory side
    (any new character starts at rank 1 with all bonuses = 0 anyway).
    """
    skill_slug = _GATHER_NODE_CATEGORY_TO_SKILL_SLUG.get(node_category)
    if skill_slug is None:
        return {"speed_pct": 0.0, "stamina_pct": 0.0, "double_chance_pct": 0.0}

    url = (
        f"{settings.INVENTORY_SERVICE_URL}"
        f"/inventory/internal/characters/{character_id}/gathering-skills"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers=_internal_token_headers())
        if resp.status_code != 200:
            logger.warning(
                "gathering-skills lookup returned %s for char %s: %s",
                resp.status_code, character_id, resp.text,
            )
            return {"speed_pct": 0.0, "stamina_pct": 0.0, "double_chance_pct": 0.0}
        data = resp.json() or {}
    except Exception as exc:
        logger.warning(
            "gathering-skills lookup failed for char %s: %s", character_id, exc,
        )
        return {"speed_pct": 0.0, "stamina_pct": 0.0, "double_chance_pct": 0.0}

    for skill in (data.get("skills") or []):
        if skill.get("slug") == skill_slug:
            cur = skill.get("current_rank_bonuses") or {}
            return {
                "speed_pct": float(cur.get("speed_bonus_pct", 0.0) or 0.0),
                "stamina_pct": float(cur.get("stamina_bonus_pct", 0.0) or 0.0),
                "double_chance_pct": float(cur.get("double_chance_bonus", 0.0) or 0.0),
            }

    return {"speed_pct": 0.0, "stamina_pct": 0.0, "double_chance_pct": 0.0}


# FEAT-276: Russian skill names for the rank-gate error (inventory gathering_skills.name).
_GATHER_SKILL_NAME_BY_CATEGORY = {
    "ore": "Горное дело",
    "herb": "Травничество",
    "wood": "Лесорубство",
    "ingredient": "Собирательство",
}


async def _fetch_gathering_skill_rank(
    character_id: int, node_category: str
) -> Optional[int]:
    """FEAT-276: the character's current rank of the gathering skill for this
    node category, read from inventory-service (`current_rank` of
    GET /inventory/internal/characters/{id}/gathering-skills, X-Internal-Token).

    Returns None when the rank cannot be read (HTTP error, bad payload). Unlike
    `_fetch_rank_bonuses_for_category` this must NOT degrade to a default: the
    caller uses it for a gate and has to fail closed. A skill missing from a
    good answer means the character never gathered — rank 1, as the
    inventory side lazily creates it.
    """
    skill_slug = _GATHER_NODE_CATEGORY_TO_SKILL_SLUG.get(node_category)
    if skill_slug is None:
        return None
    url = (
        f"{settings.INVENTORY_SERVICE_URL}"
        f"/inventory/internal/characters/{character_id}/gathering-skills"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers=_internal_token_headers())
        if resp.status_code != 200:
            logger.warning(
                "gathering-skills rank lookup returned %s for char %s",
                resp.status_code, character_id,
            )
            return None
        data = resp.json() or {}
        for skill in (data.get("skills") or []):
            if skill.get("slug") == skill_slug:
                return int(skill.get("current_rank") or 1)
        return 1
    except Exception as exc:
        logger.warning(
            "gathering-skills rank lookup failed for char %s: %s", character_id, exc,
        )
        return None


async def _ensure_gathering_skill_rank(node, character_id: int) -> None:
    """FEAT-276: refuse to start on a node gated by the gathering-skill rank
    when the character's rank is lower. Nodes without a gate (NULL or 1) skip
    the lookup entirely and behave as before. If the rank cannot be read the
    start is refused (fail closed)."""
    required = getattr(node, "required_skill_rank", None)
    if required is None or int(required) <= 1:
        return
    category = str(node.category)
    skill_name = _GATHER_SKILL_NAME_BY_CATEGORY.get(category, "навык сбора")
    rank = await _fetch_gathering_skill_rank(character_id, category)
    if rank is None:
        raise HTTPException(
            status_code=503,
            detail=(
                f"Не удалось проверить навык «{skill_name}». "
                "Попробуйте начать добычу чуть позже"
            ),
        )
    if rank < int(required):
        raise HTTPException(
            status_code=400,
            detail=(
                f"Нужен навык «{skill_name}» не ниже ранга {int(required)} "
                f"(у вас ранг {rank})"
            ),
        )


def _compute_effective_gather_params(
    base_stamina: int,
    has_tool: bool,
    rank_bonuses: Dict[str, float],
    tool_bonuses: Dict[str, float],
    tool_required: bool = True,
) -> Dict[str, float]:
    """Apply the FEAT-128 §3.6 formulas (lenient no-tool variant).

    Returns a dict with effective_seconds (int), effective_stamina_paid (int),
    effective_speed_bonus_pct (float, capped), effective_double_chance_pct
    (float, gated on tool), effective_stamina_bonus_pct (float, capped).

    FEAT-165: the x2 time penalty and the "no double chance" gate apply only
    when `tool_required and not has_tool`. Toolless categories get the rank
    bonuses with the same caps and zero tool bonuses.
    """
    base_seconds = int(base_stamina) * 5 * 60  # 1 stamina = 5 min

    s_speed = float(rank_bonuses.get("speed_pct", 0.0) or 0.0)
    s_stamina = float(rank_bonuses.get("stamina_pct", 0.0) or 0.0)
    s_double = float(rank_bonuses.get("double_chance_pct", 0.0) or 0.0)

    if has_tool:
        t_speed = float(tool_bonuses.get("gather_speed_bonus_pct", 0.0) or 0.0)
        t_stamina = float(tool_bonuses.get("gather_stamina_bonus_pct", 0.0) or 0.0)
        t_double = float(tool_bonuses.get("gather_double_chance_bonus", 0.0) or 0.0)
    else:
        t_speed = 0.0
        t_stamina = 0.0
        t_double = 0.0

    missing_required_tool = tool_required and not has_tool

    speed_total_pct = min(s_speed + t_speed, _GATHER_SPEED_CAP_PCT)
    seconds = math.floor(base_seconds * (1.0 - speed_total_pct / 100.0))
    if missing_required_tool:
        seconds = seconds * 2  # ×2 penalty AFTER rank speed bonus
    seconds = max(int(seconds), _GATHER_MIN_SECONDS)

    stamina_total_pct = min(s_stamina + t_stamina, _GATHER_STAMINA_CAP_PCT)
    paid = math.ceil(int(base_stamina) * (1.0 - stamina_total_pct / 100.0))
    paid = max(int(paid), _GATHER_MIN_STAMINA)

    if missing_required_tool:
        double_chance = 0.0
    else:
        double_chance = min(s_double + t_double, _GATHER_DOUBLE_CHANCE_CAP_PCT)

    return {
        "effective_seconds": int(seconds),
        "effective_stamina_paid": int(paid),
        "effective_speed_bonus_pct": float(speed_total_pct),
        "effective_double_chance_pct": float(double_chance),
        "effective_stamina_bonus_pct": float(stamina_total_pct),
    }


async def _consume_stamina_via_attributes(
    character_id: int, amount: int
) -> bool:
    """Cross-service POST to attributes-service /consume_stamina.

    Returns True on a 200 OK, False on any other outcome (4xx/5xx/transport).
    On False the caller MUST return a 502 to the player without inserting a
    session row — we do not want to create a session that was never paid for.
    """
    url = (
        f"{settings.ATTRIBUTES_SERVICE_URL}"
        f"/attributes/{character_id}/consume_stamina"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                url,
                json={"amount": int(amount)},
                headers=_internal_token_headers(),
            )
        if resp.status_code != 200:
            logger.warning(
                "consume_stamina returned %s for char %s: %s",
                resp.status_code, character_id, resp.text,
            )
            return False
        return True
    except Exception as exc:
        logger.warning(
            "consume_stamina call failed for char %s: %s", character_id, exc,
        )
        return False


async def _read_current_stamina(character_id: int) -> Optional[int]:
    """Cross-service GET to attributes-service /attributes/internal/{cid}.

    FEAT-171 A1i: игровой маршрут уходит под гейт владельца, поэтому читаем
    внутренний двойник с X-Internal-Token.
    Returns current_stamina (int) on success, None on failure.
    """
    url = f"{settings.ATTRIBUTES_SERVICE_URL}/attributes/internal/{character_id}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url, headers=_internal_token_headers())
        if resp.status_code != 200:
            return None
        data = resp.json() or {}
        val = data.get("current_stamina")
        if val is None:
            return None
        return int(val)
    except Exception as exc:
        logger.warning(
            "attributes lookup failed for char %s via %s: %s",
            character_id, url, exc,
        )
        return None


async def _check_inventory_has_free_slot(character_id: int) -> bool:
    """Cross-service POST to inventory-service /internal/free_slots_check.

    Returns True if the character has at least one free slot, False if full
    OR if the cross-service call fails (fail-safe: blocking is the right
    behaviour rather than letting the player start a session whose award
    might bounce). The caller surfaces this as 400 to the player.
    """
    url = (
        f"{settings.INVENTORY_SERVICE_URL}"
        f"/inventory/internal/characters/{character_id}/free_slots_check"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                url, json={}, headers=_internal_token_headers(),
            )
        if resp.status_code != 200:
            logger.warning(
                "free_slots_check returned %s for char %s: %s",
                resp.status_code, character_id, resp.text,
            )
            return False
        data = resp.json() or {}
        return not bool(data.get("is_full", True))
    except Exception as exc:
        logger.warning(
            "free_slots_check call failed for char %s: %s", character_id, exc,
        )
        return False


async def _read_character_for_start(
    session: AsyncSession, character_id: int
) -> Tuple[int, Optional[int], str]:
    """Read the minimal character fields needed by the start endpoint from
    the shared `characters` table: (user_id, current_location_id, name).

    Raises 404 if the character does not exist. Owner-check is performed by
    the caller, not here.
    """
    result = await session.execute(
        text(
            "SELECT user_id, current_location_id, name "
            "FROM characters WHERE id = :cid LIMIT 1"
        ),
        {"cid": character_id},
    )
    row = result.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    return (
        int(row[0]) if row[0] is not None else None,
        int(row[1]) if row[1] is not None else None,
        row[2] or "",
    )


async def start_gathering(
    db: AsyncSession,
    *,
    location_id: int,
    node_id: int,
    character_id: int,
    tool_inventory_item_id: Optional[int],
    current_user_id: int,
) -> Dict:
    """Start a gathering session on a node. Implements FEAT-128 §3.5.1.

    Holds a SELECT FOR UPDATE on the node row from the validation block all
    the way through to the final commit, so concurrent calls on the same
    node serialize cleanly.

    Returns a dict suitable for `StartGatheringResponse.parse_obj`.
    """
    # 1. Load character + ownership check.
    user_id, current_loc, character_name = await _read_character_for_start(
        db, character_id
    )
    if user_id != int(current_user_id):
        raise HTTPException(
            status_code=403,
            detail="Вы можете управлять только своими персонажами",
        )

    # 2. Same-location check.
    if current_loc is None or int(current_loc) != int(location_id):
        raise HTTPException(
            status_code=400,
            detail="Персонаж не находится на этой локации",
        )

    # 3. Reap any stale completed sessions for THIS character before proceeding.
    # If finalize commits inside the helper we just lost any FOR UPDATE we
    # were holding — but we haven't taken any locks yet, so this is fine.
    try:
        await finalize_due_sessions(db, character_id=character_id)
    except Exception as exc:
        logger.warning(
            "finalize_due_sessions(%s) failed pre-start, continuing: %s",
            character_id, exc,
        )

    # 4. Battle-lock + already-gathering-lock checks. Late import keeps the
    # main->crud import direction one-way (no module-level cycle).
    from main import check_not_in_battle, check_not_gathering, check_not_activity_locked  # noqa: WPS433
    await check_not_activity_locked(db, character_id)
    await check_not_in_battle(
        db, character_id, "Нельзя начать добычу во время боя"
    )
    await check_not_gathering(db, character_id, "Уже идёт добыча")

    # 5. Lock the node row. From here on we hold the lock until commit.
    node = await _load_gathering_node_for_update(db, node_id, location_id)

    # 6. Enabled?
    if not bool(node.is_enabled):
        raise HTTPException(status_code=400, detail="Нода отключена")

    # 7. Bank not exhausted? A node with current_bank=0 OR a future restore_at
    # is depleted.
    now = datetime.now(timezone.utc)
    restore_at = _ensure_aware_utc(node.restore_at)
    is_depleted = (
        int(node.current_bank or 0) <= 0
        or (restore_at is not None and restore_at > now)
    )
    if is_depleted:
        raise HTTPException(status_code=400, detail="Нода истощена")

    # 7b. FEAT-276: gathering-skill rank gate (no lookup for ungated nodes).
    await _ensure_gathering_skill_rank(node, character_id)

    # 8. Concurrency guard: if the node disallows concurrent gathering, refuse
    # if any other active (non-overdue) session exists.
    if not bool(node.allow_concurrent_gather):
        gatherers = await _gatherers_on_node(db, int(node.id))
        others = [g for g in gatherers if g != character_id]
        if others:
            # Squadmates may gather the same node together (FEAT-144 Ф3): allow
            # only when every current gatherer is an accepted co-located squadmate.
            mates = await _party_active_member_ids(character_id, location_id)
            if not set(others).issubset(mates):
                raise HTTPException(
                    status_code=409,
                    detail="Нода занята другим персонажем",
                )

    # 9. Tool validation (if provided). Reads from shared DB inside the same
    # transaction as the FOR UPDATE on the node.
    has_tool = tool_inventory_item_id is not None
    tool_required = is_tool_required_for_category(str(node.category))
    if has_tool and not tool_required:
        raise HTTPException(
            status_code=422,
            detail="Для сбора этого ресурса инструмент не нужен",
        )
    tool_bonuses: Dict[str, float] = {
        "gather_double_chance_bonus": 0.0,
        "gather_speed_bonus_pct": 0.0,
        "gather_stamina_bonus_pct": 0.0,
    }
    if has_tool:
        tool_bonuses = await _load_tool_for_gathering(
            db, int(tool_inventory_item_id), character_id, str(node.category),
        )

    # 10. Compute effective parameters.
    rank_bonuses = await _fetch_rank_bonuses_for_category(
        character_id, str(node.category)
    )
    eff = _compute_effective_gather_params(
        base_stamina=int(node.stamina_per_gather),
        has_tool=has_tool,
        rank_bonuses=rank_bonuses,
        tool_bonuses=tool_bonuses,
        tool_required=tool_required,
    )

    # 11. Stamina sufficiency check (read first, consume after pre-flight).
    current_stamina = await _read_current_stamina(character_id)
    if current_stamina is None or current_stamina < eff["effective_stamina_paid"]:
        raise HTTPException(status_code=400, detail="Недостаточно стамины")

    # 12. Pre-flight inventory check (no point spending stamina if there's no
    # room for the result item even before we factor doubles).
    has_free = await _check_inventory_has_free_slot(character_id)
    if not has_free:
        raise HTTPException(
            status_code=400,
            detail="Инвентарь полон — освободите слот",
        )

    # 13. Spend stamina via attributes-service. On failure we abort BEFORE
    # creating the session.
    spent = await _consume_stamina_via_attributes(
        character_id, int(eff["effective_stamina_paid"])
    )
    if not spent:
        # Don't leak a session; lock on node will be released by rollback.
        await db.rollback()
        raise HTTPException(status_code=502, detail="Не удалось списать стамину")

    # 14. Insert the session row. Times are computed server-side using NOW()
    # for `started_at` (so the row matches the DB's clock used in lazy queries
    # like `complete_at <= NOW()`); we mirror them in Python for the response.
    # `tool_durability_at_start` is read here as a snapshot so the response can
    # surface it (FEAT-128 §3.1.1, fix Review #1 issue #3). The actual cap on
    # awarded units at finalize uses `current_durability_now + 1` (§3.5.4),
    # not this snapshot — the field is informational for the frontend.
    tool_durability_at_start: Optional[int] = None
    if tool_inventory_item_id is not None:
        try:
            tool_durability_at_start = await _get_tool_current_durability(
                db, int(tool_inventory_item_id)
            )
        except Exception:
            tool_durability_at_start = None
    started_at_py = datetime.now(timezone.utc)
    complete_at_py = started_at_py + timedelta(seconds=int(eff["effective_seconds"]))
    new_session = GatheringSession(
        node_id=int(node.id),
        character_id=int(character_id),
        tool_inventory_item_id=(
            int(tool_inventory_item_id) if tool_inventory_item_id is not None else None
        ),
        started_at=started_at_py,
        complete_at=complete_at_py,
        effective_speed_bonus_pct=float(eff["effective_speed_bonus_pct"]),
        effective_double_chance_pct=float(eff["effective_double_chance_pct"]),
        effective_stamina_bonus_pct=float(eff["effective_stamina_bonus_pct"]),
        stamina_paid=int(eff["effective_stamina_paid"]),
        status="active",
    )
    db.add(new_session)
    await db.flush()  # populate new_session.id without releasing locks

    # 15. Auto-post on the location (mirror the quick_move pattern). Best-
    # effort: a failure here MUST NOT roll back the gathering session.
    # `crud.create_post` calls `await session.commit()` internally, so this
    # commit also flushes our gathering_session insert and releases the FOR
    # UPDATE lock on the node row. That's intentional — we want both writes
    # to land atomically before responding.
    result_item_name = ""
    try:
        items_brief = await _fetch_item_brief(db, [int(node.result_item_id)])
        result_item_name = (
            (items_brief.get(int(node.result_item_id)) or {}).get("name") or ""
        )
    except Exception:
        result_item_name = ""

    auto_content = (
        f"<em>*{character_name} начинает добычу: {result_item_name}*</em>"
        if result_item_name
        else f"<em>*{character_name} начинает добычу*</em>"
    )
    auto_post_committed = False
    auto_post_id: Optional[int] = None
    try:
        post_in = PostCreate(
            character_id=int(character_id),
            location_id=int(location_id),
            content=auto_content,
        )
        new_post_obj = await create_post(db, post_in)
        auto_post_committed = True
        if new_post_obj is not None and getattr(new_post_obj, "id", None) is not None:
            auto_post_id = int(new_post_obj.id)
    except Exception as exc:
        logger.warning(
            "Auto-post on gathering start failed for char %s, node %s: %s",
            character_id, node.id, exc,
        )

    # 16. If create_post did NOT commit (because it raised), we still need to
    # commit our gathering_session row + locked node so the player sees the
    # session and the stamina charge isn't a black hole.
    if not auto_post_committed:
        try:
            await db.commit()
        except Exception as exc:
            logger.error(
                "Failed to commit gathering_session after post failure for "
                "char %s, node %s: %s. Stamina was already consumed.",
                character_id, node.id, exc,
            )
            await db.rollback()
            raise HTTPException(
                status_code=500,
                detail="Не удалось сохранить сессию добычи",
            )

    # 17. Re-read state for the response. The session is committed, so a
    # plain SELECT (no FOR UPDATE) is fine here.
    refreshed_active = await _count_active_sessions_on_node(db, int(node.id))
    return {
        "session_id": int(new_session.id),
        "node_id": int(node.id),
        "character_id": int(character_id),
        "started_at": started_at_py,
        "complete_at": complete_at_py,
        "effective_seconds": int(eff["effective_seconds"]),
        "effective_stamina_paid": int(eff["effective_stamina_paid"]),
        "effective_speed_bonus_pct": float(eff["effective_speed_bonus_pct"]),
        "effective_double_chance_pct": float(eff["effective_double_chance_pct"]),
        "effective_stamina_bonus_pct": float(eff["effective_stamina_bonus_pct"]),
        "tool_inventory_item_id": (
            int(tool_inventory_item_id) if tool_inventory_item_id is not None else None
        ),
        "tool_durability_at_start": tool_durability_at_start,
        "status": "active",
        "auto_post_id": auto_post_id,
        "node_state_after": {
            # Bank only decrements at finalize per FEAT-128 §3.5.1 step 15;
            # we expose the unchanged value so the frontend can refresh
            # without a second round-trip.
            "current_bank": int(node.current_bank or 0),
            "active_sessions_count": int(refreshed_active),
        },
    }


# ---------------------------------------------------------------------------
# FEAT-128 task #15 — cancel gathering (player-facing manual + internal)
# ---------------------------------------------------------------------------
# Both flows share the bulk of the logic: row-locked SELECT of the active
# session, ceil(stamina_paid/2) refund via attributes-service (best-effort —
# we do not roll back the cancel if the refund call fails), then a status
# update. The two flows differ only in:
#   * how the active session is located (node_id known for manual, any node
#     for internal),
#   * the final `status` value ('cancelled' vs 'interrupted_by_battle'),
#   * the auth/ownership checks (manual = owner-only, internal = trusted
#     internal token, performed by the route handler).
# Per FEAT-128 §3.6 the refund formula is `ceil(stamina_paid * 0.5)` —
# player-friendly rounding decided in §3.7.

async def _refund_stamina_via_attributes(
    character_id: int, amount: int
) -> bool:
    """Best-effort POST to attributes-service /attributes/{cid}/refund_stamina.

    Returns True on a 200 OK, False on any other outcome. Per spec, the
    caller MUST tolerate a False here (the cancel still proceeds — the
    refund failure is a recoverable accounting bug, not a blocker).
    """
    if amount <= 0:
        return True
    url = (
        f"{settings.ATTRIBUTES_SERVICE_URL}"
        f"/attributes/{character_id}/refund_stamina"
    )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.post(
                url,
                json={"amount": int(amount)},
                headers=_internal_token_headers(),
            )
        if resp.status_code != 200:
            logger.warning(
                "refund_stamina returned %s for char %s: %s",
                resp.status_code, character_id, resp.text,
            )
            return False
        return True
    except Exception as exc:
        logger.warning(
            "refund_stamina call failed for char %s: %s", character_id, exc,
        )
        return False


def _compute_refund(stamina_paid: int) -> int:
    """ceil(stamina_paid * 0.5) — see FEAT-128 §3.6.

    Implemented via integer arithmetic (no float) so paid=0 -> 0, paid=1 -> 1,
    paid=5 -> 3.
    """
    if stamina_paid is None or stamina_paid <= 0:
        return 0
    return (int(stamina_paid) + 1) // 2


async def _lock_active_session_for_character(
    db: AsyncSession,
    character_id: int,
    node_id: Optional[int] = None,
) -> Optional[Dict]:
    """SELECT ... FOR UPDATE the active session row for `character_id` (and
    optionally constrained to a specific `node_id` for the manual cancel
    path). Returns a dict with the columns we need, or None if no active
    session exists.

    The FOR UPDATE serializes simultaneous cancel attempts: the second
    caller will see `status != 'active'` (or no row, if the row has just
    been updated) and short-circuit.
    """
    sql = (
        "SELECT id, node_id, character_id, stamina_paid, status "
        "FROM gathering_sessions "
        "WHERE character_id = :cid AND status = 'active' "
    )
    params: Dict[str, int] = {"cid": int(character_id)}
    if node_id is not None:
        sql += "AND node_id = :nid "
        params["nid"] = int(node_id)
    sql += "ORDER BY started_at DESC LIMIT 1 FOR UPDATE"
    row = (await db.execute(text(sql), params)).fetchone()
    if row is None:
        return None
    return {
        "id": int(row.id),
        "node_id": int(row.node_id),
        "character_id": int(row.character_id),
        "stamina_paid": int(row.stamina_paid or 0),
        "status": str(row.status),
    }


async def cancel_gathering_manual(
    db: AsyncSession,
    *,
    location_id: int,
    node_id: int,
    character_id: int,
    current_user_id: int,
) -> Dict:
    """Player-facing manual cancel. Implements FEAT-128 §3.5.4.

    Errors raised:
      * 403 if the character is not owned by `current_user_id`.
      * 400 if the character is not on `location_id`.
      * 404 if the node does not exist or belongs to a different location.
      * 400 "Активная добыча не найдена" if no row matches the node + char
        with status='active'.
    """
    # 1. Load character + ownership + same-location check.
    user_id, current_loc, _name = await _read_character_for_start(
        db, character_id
    )
    if user_id != int(current_user_id):
        raise HTTPException(
            status_code=403,
            detail="Вы можете управлять только своими персонажами",
        )
    if current_loc is None or int(current_loc) != int(location_id):
        raise HTTPException(
            status_code=400,
            detail="Персонаж не находится на этой локации",
        )

    # 2. Verify the node exists on this location (404 otherwise — keeps the
    # error mode consistent with the start endpoint).
    node_row = (
        await db.execute(
            text(
                "SELECT id, location_id FROM gathering_nodes "
                "WHERE id = :nid LIMIT 1"
            ),
            {"nid": int(node_id)},
        )
    ).fetchone()
    if node_row is None:
        raise HTTPException(status_code=404, detail="Нода не найдена")
    if int(node_row.location_id) != int(location_id):
        raise HTTPException(status_code=404, detail="Нода не найдена на этой локации")

    # 3. Lock the active session row for this (node, character).
    sess = await _lock_active_session_for_character(
        db, character_id=character_id, node_id=node_id,
    )
    if sess is None:
        raise HTTPException(
            status_code=400,
            detail="Активная добыча не найдена",
        )

    # 4. Compute refund and call attributes-service. Failures are tolerated.
    refund = _compute_refund(sess["stamina_paid"])
    refund_ok = await _refund_stamina_via_attributes(
        character_id=character_id, amount=refund,
    )
    if not refund_ok:
        logger.warning(
            "Stamina refund failed for char %s session %s — cancel proceeding",
            character_id, sess["id"],
        )

    # 5. Update session row. If the refund call failed we still record the
    # nominal refund amount in the response — the session is closed; the
    # accounting drift is logged for ops follow-up.
    await db.execute(
        text(
            "UPDATE gathering_sessions "
            "SET status = 'cancelled', finished_at = NOW(), "
            "    result_quantity = 0, xp_awarded = 0 "
            "WHERE id = :sid AND status = 'active'"
        ),
        {"sid": sess["id"]},
    )
    await db.commit()

    return {
        "cancelled": True,
        "session_id": sess["id"],
        "stamina_refunded": int(refund),
    }


# FEAT-162 §3.8 — why the session ended -> the status it is closed with.
# `None` is the historical (battle-service) caller and MUST keep today's
# `interrupted_by_battle`. Everything else closes as the generic `cancelled`,
# the closest existing value in the `gathering_session_status` enum — the
# enum is deliberately NOT widened for this.
_CANCEL_REASON_TO_STATUS = {
    None: "interrupted_by_battle",
    "battle": "interrupted_by_battle",
}
_CANCEL_DEFAULT_STATUS = "cancelled"


def _gathering_status_for_reason(reason: Optional[str]) -> str:
    return _CANCEL_REASON_TO_STATUS.get(reason, _CANCEL_DEFAULT_STATUS)


async def cancel_gathering_internal(
    db: AsyncSession,
    *,
    character_id: int,
    reason: Optional[str] = None,
) -> Dict:
    """Internal cancel — called by battle-service when a battle starts, and
    (FEAT-162) by the admin teleport before relocating a character.

    Idempotent: if no active session exists, returns
    `{cancelled: False, reason: 'no_active_session'}` rather than raising.

    `reason=None` keeps the pre-FEAT-162 behaviour byte-for-byte: the session
    is closed as `interrupted_by_battle`.
    """
    sess = await _lock_active_session_for_character(
        db, character_id=character_id, node_id=None,
    )
    if sess is None:
        return {"cancelled": False, "reason": "no_active_session"}

    refund = _compute_refund(sess["stamina_paid"])
    refund_ok = await _refund_stamina_via_attributes(
        character_id=character_id, amount=refund,
    )
    if not refund_ok:
        logger.warning(
            "Stamina refund failed for char %s session %s "
            "(internal cancel) — cancel proceeding",
            character_id, sess["id"],
        )

    await db.execute(
        text(
            "UPDATE gathering_sessions "
            "SET status = :st, finished_at = NOW(), "
            "    result_quantity = 0, xp_awarded = 0 "
            "WHERE id = :sid AND status = 'active'"
        ),
        {"sid": sess["id"], "st": _gathering_status_for_reason(reason)},
    )
    await db.commit()

    return {
        "cancelled": True,
        "session_id": sess["id"],
        "stamina_refunded": int(refund),
    }


# ---------------------------------------------------------------------------
# FEAT-128 task #16 — poll active gathering for a character
# ---------------------------------------------------------------------------
# Strategy for `last_finished_session`: when `finalize_due_sessions` finalizes
# any sessions for THIS character during this very request, we surface the
# most recent one as `last_finished_session`. On subsequent polls,
# `finalize_due_sessions` is a no-op (no due sessions remain) so the field
# returns null — the client only ever sees a completion toast once.

async def get_active_gathering_for_character(
    db: AsyncSession,
    character_id: int,
) -> Dict:
    """Fetch the active (or just-finalized) gathering session for a character.

    Flow:
      1. Run `finalize_due_sessions` filtered to this character. Capture any
         summaries it produced — those are sessions that finished during
         THIS request and should be surfaced as `last_finished_session`.
      2. SELECT the most recent active session for the character (if any).
      3. Build the response shape per FEAT-128 §3.1.1.
    """
    # 1. Lazy-finalize any due sessions for this character. May commit.
    finalized: List[Dict] = []
    try:
        finalized = await finalize_due_sessions(
            db, character_id=character_id,
        )
    except Exception as exc:
        logger.warning(
            "finalize_due_sessions(%s) failed during poll, continuing: %s",
            character_id, exc,
        )
        finalized = []

    # 2. Query the most-recent active session (if any).
    row = (
        await db.execute(
            text(
                "SELECT s.id, s.node_id, s.started_at, s.complete_at, "
                "       s.stamina_paid, s.tool_inventory_item_id, "
                "       s.effective_speed_bonus_pct, "
                "       s.effective_double_chance_pct, "
                "       s.effective_stamina_bonus_pct, "
                "       n.node_name, n.location_id "
                "FROM gathering_sessions s "
                "JOIN gathering_nodes n ON n.id = s.node_id "
                "WHERE s.character_id = :cid AND s.status = 'active' "
                "ORDER BY s.started_at DESC LIMIT 1"
            ),
            {"cid": int(character_id)},
        )
    ).fetchone()

    # Flat top-level payload (FEAT-128 §3.1.1, fix Review #1 issue #1).
    # Active-only fields are populated only when there's an active session;
    # otherwise they are absent from the dict and Pydantic will default them
    # to None on the response model.
    active_fields: Dict = {}
    if row is not None:
        complete_at = _ensure_aware_utc(row.complete_at)
        now = datetime.now(timezone.utc)
        if complete_at is not None:
            remaining_seconds = max(
                0, int((complete_at - now).total_seconds())
            )
        else:
            remaining_seconds = 0
        active_fields = {
            "session_id": int(row.id),
            "node_id": int(row.node_id),
            "node_name": str(row.node_name or ""),
            "location_id": (
                int(row.location_id) if row.location_id is not None else None
            ),
            "started_at": _ensure_aware_utc(row.started_at),
            "complete_at": _ensure_aware_utc(row.complete_at),
            "remaining_seconds": int(remaining_seconds),
            "stamina_paid": int(row.stamina_paid or 0),
            "tool_inventory_item_id": (
                int(row.tool_inventory_item_id)
                if row.tool_inventory_item_id is not None
                else None
            ),
            "effective_speed_bonus_pct": float(
                row.effective_speed_bonus_pct or 0.0
            ),
            "effective_double_chance_pct": float(
                row.effective_double_chance_pct or 0.0
            ),
            "effective_stamina_bonus_pct": float(
                row.effective_stamina_bonus_pct or 0.0
            ),
        }

    # Build last_finished_session from the in-request finalize summaries
    # (if any). Pick the most recent by session_id (later id == later start
    # in practice for a single character). Field names match
    # `LastFinishedSessionInfo` schema and frontend `FinishedGatheringSummary`.
    last_finished_payload: Optional[Dict] = None
    if finalized:
        # Some entries (e.g. node-deleted branch) may have status='cancelled'
        # but still belong to this character — surface them too. Filter to
        # this character to be defensive (finalize_due_sessions was already
        # filtered, but the helper is shared with other callers).
        my_finals = [
            s for s in finalized
            if s.get("character_id") == int(character_id)
        ]
        if my_finals:
            latest = max(my_finals, key=lambda s: int(s.get("session_id", 0)))
            rank_up_to_val = latest.get("rank_up_to")
            tdr_val = latest.get("tool_durability_remaining")
            last_finished_payload = {
                "session_id": int(latest.get("session_id")),
                "node_id": (
                    int(latest["node_id"])
                    if latest.get("node_id") is not None
                    else None
                ),
                "node_name": latest.get("node_name") or "",
                "result_item_id": latest.get("result_item_id"),
                "result_item_name": latest.get("result_item_name"),
                "result_quantity": int(latest.get("result_quantity") or 0),
                "xp_gained": int(latest.get("xp_gained") or 0),
                "skill_slug": latest.get("skill_slug"),
                "rank_up_to": (
                    int(rank_up_to_val) if rank_up_to_val is not None else None
                ),
                "tool_durability_remaining": (
                    int(tdr_val) if tdr_val is not None else None
                ),
                "tool_broke": bool(latest.get("tool_broke") or False),
                "status": str(latest.get("status") or "completed"),
            }

    return {
        "active": row is not None,
        **active_fields,
        "last_finished_session": last_finished_payload,
    }




# ---------------------------------------------------------------------------
#   FEAT-154 — STARTING POINTS & ORIGIN COUNTRIES
# ---------------------------------------------------------------------------

def _starting_point_row_to_dict(
    loc: Location, district_name, region_name, country_name, is_recommended=False
) -> dict:
    return {
        "id": loc.id,
        "name": loc.name,
        "image_url": loc.image_url or None,
        "starting_blurb": loc.starting_blurb,
        "district_name": district_name,
        "region_name": region_name,
        "country_name": country_name,
        "sort_order": loc.sort_order or 0,
        "is_recommended": bool(is_recommended),
    }


def _location_breadcrumbs_query():
    """Locations joined up the world hierarchy (district -> region -> country).

    A location hangs either off a district or straight off a region, so the
    region is resolved via ``COALESCE(District.region_id, Location.region_id)``.
    Every join is an OUTER join — an orphaned location still shows up, just
    without its breadcrumbs.
    """
    return (
        select(Location, District.name, Region.name, Country.name)
        .outerjoin(District, District.id == Location.district_id)
        .outerjoin(
            Region,
            Region.id == sa_func.coalesce(District.region_id, Location.region_id),
        )
        .outerjoin(Country, Country.id == Region.country_id)
    )


def _starting_points_query():
    """Curated starting points only."""
    return _location_breadcrumbs_query().where(Location.is_starting.is_(True))


async def get_starting_points(
    session: AsyncSession, origin_id: Optional[int] = None
) -> List[dict]:
    """Rule 19 — the curated list only, never the full location catalogue.

    FEAT-155: with ``origin_id`` the very same list comes back, only annotated
    with ``is_recommended`` and reordered so the recommended points lead. The
    wizard needs the *whole* list with a marker, not just the recommended
    subset — hence a query parameter here rather than a second endpoint.
    Without ``origin_id`` the behaviour is byte-for-byte what it was before.
    """
    if origin_id is None:
        stmt = _starting_points_query().order_by(
            Location.sort_order.asc(), Location.name.asc()
        )
        result = await session.execute(stmt)
        return [_starting_point_row_to_dict(*row) for row in result.all()]

    link = OriginStartingPoint
    stmt = (
        _starting_points_query()
        .add_columns(link.id, link.sort_order)
        .outerjoin(
            link,
            (link.location_id == Location.id) & (link.origin_id == origin_id),
        )
        .order_by(
            # recommended first: IS NULL sorts 0 for a matched link, 1 otherwise
            link.id.is_(None).asc(),
            sa_func.coalesce(link.sort_order, 0).asc(),
            Location.sort_order.asc(),
            Location.name.asc(),
        )
    )
    result = await session.execute(stmt)
    rows = []
    for loc, district_name, region_name, country_name, link_id, _link_sort in result.all():
        rows.append(
            _starting_point_row_to_dict(
                loc, district_name, region_name, country_name, link_id is not None
            )
        )
    return rows


# LIKE wildcard escaping for the admin location search.
# "!" instead of the more usual "\": a backslash is itself an escape character
# inside MySQL string literals, so rendering ESCAPE '\' is dialect-dependent,
# while ESCAPE '!' is plain text in both MySQL and SQLite.
_LIKE_ESCAPE_CHAR = "!"


def _escape_like(value: str) -> str:
    """Turn user input into a LIKE pattern fragment that matches literally.

    The escape character goes first, otherwise the "!" we insert in front of a
    "%" would itself get escaped on the next pass.
    """
    for char in (_LIKE_ESCAPE_CHAR, "%", "_"):
        value = value.replace(char, _LIKE_ESCAPE_CHAR + char)
    return value


async def search_locations_with_breadcrumbs(
    session: AsyncSession, q: str, limit: int = 20
) -> List[dict]:
    """FEAT-155 rule 6 — find a location by name without walking the tree.

    Reuses the same OUTER-JOIN breadcrumb query as the starting-point list, so
    the admin sees *where* each match sits and can tell ten «Ворота» apart.
    """
    q_stripped = (q or "").strip()
    if not q_stripped:
        return []

    limit = max(1, min(int(limit or 20), 50))
    # "%" and "_" typed into the search box are ordinary characters, not a
    # pattern the admin is writing — escape them before they reach LIKE.
    name_filter = sa_func.lower(Location.name).like(
        f"%{_escape_like(q_stripped.lower())}%", escape=_LIKE_ESCAPE_CHAR
    )
    if q_stripped.isdigit():
        condition = (Location.id == int(q_stripped)) | name_filter
    else:
        condition = name_filter

    stmt = (
        _location_breadcrumbs_query()
        .where(condition)
        .order_by(Location.name.asc(), Location.id.asc())
        .limit(limit)
    )
    result = await session.execute(stmt)
    return [
        {
            "id": loc.id,
            "name": loc.name,
            "image_url": loc.image_url or None,
            "district_name": district_name,
            "region_name": region_name,
            "country_name": country_name,
            "is_starting": bool(loc.is_starting),
        }
        for loc, district_name, region_name, country_name in result.all()
    ]


async def get_starting_point(session: AsyncSession, location_id: int) -> Optional[dict]:
    """Validation probe used by character-service on submit and on approve.

    Returns ``None`` when the location does not exist *or* is not flagged as a
    starting point — the caller turns both cases into a 404.
    """
    stmt = _starting_points_query().where(Location.id == location_id)
    result = await session.execute(stmt)
    row = result.first()
    if row is None:
        return None
    return _starting_point_row_to_dict(*row)


async def get_origin_countries(
    session: AsyncSession, include_inactive: bool = False
) -> List[OriginCountry]:
    """Rules 8-10. The public list hides soft-deleted rows."""
    stmt = select(OriginCountry)
    if not include_inactive:
        stmt = stmt.where(OriginCountry.is_active.is_(True))
    stmt = stmt.order_by(OriginCountry.sort_order.asc(), OriginCountry.name.asc())
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_origin_country_by_id(
    session: AsyncSession, origin_id: int
) -> Optional[OriginCountry]:
    result = await session.execute(
        select(OriginCountry).where(OriginCountry.id == origin_id)
    )
    return result.scalars().first()


async def create_origin_country(
    session: AsyncSession, data: OriginCountryCreate
) -> OriginCountry:
    origin = OriginCountry(**data.dict())
    session.add(origin)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Происхождение с таким названием уже существует.",
        )
    await session.refresh(origin)
    return origin


async def update_origin_country(
    session: AsyncSession, origin_id: int, data: OriginCountryUpdate
) -> OriginCountry:
    origin = await get_origin_country_by_id(session, origin_id)
    if not origin:
        raise HTTPException(status_code=404, detail="Происхождение не найдено.")

    update_data = data.dict(exclude_unset=True)
    # These columns are NOT NULL — an explicit null means "leave as is".
    for not_null_field in ("name", "is_active", "sort_order"):
        if update_data.get(not_null_field, "sentinel") is None:
            update_data.pop(not_null_field)

    for field, value in update_data.items():
        setattr(origin, field, value)

    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Происхождение с таким названием уже существует.",
        )
    await session.refresh(origin)
    return origin


async def deactivate_origin_country(
    session: AsyncSession, origin_id: int
) -> OriginCountry:
    """Soft delete (§3.1): the row is hidden, never removed.

    ``characters.origin_id`` and ``character_requests.origin_id`` live in
    character-service, so a hard delete could not be checked for references
    without querying across a service boundary. Hiding the row sidesteps that.
    """
    origin = await get_origin_country_by_id(session, origin_id)
    if not origin:
        raise HTTPException(status_code=404, detail="Происхождение не найдено.")
    origin.is_active = False
    await session.commit()
    await session.refresh(origin)
    return origin


# ---------------------------------------------------------------------------
#   FEAT-155 — РЕКОМЕНДОВАННЫЕ СТАРТОВЫЕ ТОЧКИ ПРОИСХОЖДЕНИЯ
# ---------------------------------------------------------------------------

async def _require_origin(session: AsyncSession, origin_id: int) -> OriginCountry:
    origin = await get_origin_country_by_id(session, origin_id)
    if not origin:
        raise HTTPException(status_code=404, detail="Происхождение не найдено.")
    return origin


async def _promote_to_starting_points(
    session: AsyncSession, location_ids: List[int]
) -> List[int]:
    """Rule 7 — recommending a location makes it a starting point.

    The admin must not be sent to another screen just to tick a flag, so the
    promotion happens right here, in the link handler. Returns the ids that
    were actually flipped (for the response / logs).
    """
    if not location_ids:
        return []
    result = await session.execute(
        select(Location).where(Location.id.in_(location_ids))
    )
    found = {loc.id: loc for loc in result.scalars().all()}
    missing = [lid for lid in location_ids if lid not in found]
    if missing:
        raise HTTPException(
            status_code=404,
            detail=f"Локация не найдена: {missing[0]}.",
        )
    promoted = []
    for loc in found.values():
        if not loc.is_starting:
            loc.is_starting = True
            promoted.append(loc.id)
    return promoted


async def get_origin_starting_points(
    session: AsyncSession, origin_id: int
) -> List[dict]:
    """The recommended set of one origin, in its curated order.

    A location deleted from the world takes its link with it (ON DELETE
    CASCADE), so nothing dangling can ever reach this list — rule 9.

    An unknown origin is a 404, not an empty set: an empty array would tell the
    admin "the set is empty" when the truth is "there is no such origin". The
    three writing handlers already answer 404 through the same helper.
    """
    await _require_origin(session, origin_id)
    link = OriginStartingPoint
    stmt = (
        _location_breadcrumbs_query()
        .add_columns(link.sort_order)
        .join(link, link.location_id == Location.id)
        .where(link.origin_id == origin_id)
        .order_by(link.sort_order.asc(), Location.name.asc())
    )
    result = await session.execute(stmt)
    return [
        _starting_point_row_to_dict(loc, d_name, r_name, c_name, True)
        for loc, d_name, r_name, c_name, _sort in result.all()
    ]


async def set_origin_starting_points(
    session: AsyncSession, origin_id: int, location_ids: List[int]
) -> List[dict]:
    """Replace the whole recommended set of an origin (ordered)."""
    await _require_origin(session, origin_id)

    ordered: List[int] = []
    for loc_id in location_ids or []:
        if loc_id not in ordered:
            ordered.append(int(loc_id))

    await _promote_to_starting_points(session, ordered)

    await session.execute(
        delete(OriginStartingPoint).where(OriginStartingPoint.origin_id == origin_id)
    )
    for index, loc_id in enumerate(ordered):
        session.add(
            OriginStartingPoint(
                origin_id=origin_id, location_id=loc_id, sort_order=index
            )
        )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Не удалось сохранить набор стартовых точек.",
        )
    return await get_origin_starting_points(session, origin_id)


async def add_origin_starting_point(
    session: AsyncSession, origin_id: int, location_id: int
) -> List[dict]:
    """Add one recommended point. Idempotent — a repeat is not an error."""
    await _require_origin(session, origin_id)
    await _promote_to_starting_points(session, [location_id])

    existing = await session.execute(
        select(OriginStartingPoint).where(
            OriginStartingPoint.origin_id == origin_id,
            OriginStartingPoint.location_id == location_id,
        )
    )
    if existing.scalars().first() is None:
        max_sort = await session.execute(
            select(sa_func.max(OriginStartingPoint.sort_order)).where(
                OriginStartingPoint.origin_id == origin_id
            )
        )
        next_sort = (max_sort.scalar() or 0) + 1
        session.add(
            OriginStartingPoint(
                origin_id=origin_id, location_id=location_id, sort_order=next_sort
            )
        )
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Эта локация уже рекомендована данному происхождению.",
        )
    return await get_origin_starting_points(session, origin_id)


async def remove_origin_starting_point(
    session: AsyncSession, origin_id: int, location_id: int
) -> List[dict]:
    """Drop one recommended point. The location keeps its ``is_starting`` flag
    — it may well be a starting point on its own account (rule 8)."""
    await _require_origin(session, origin_id)
    result = await session.execute(
        select(OriginStartingPoint).where(
            OriginStartingPoint.origin_id == origin_id,
            OriginStartingPoint.location_id == location_id,
        )
    )
    link = result.scalars().first()
    if link is None:
        raise HTTPException(
            status_code=404,
            detail="Эта локация не входит в набор рекомендованных.",
        )
    await session.delete(link)
    await session.commit()
    return await get_origin_starting_points(session, origin_id)


# -------------------------------
#   POST DRAFTS (FEAT-156)
# -------------------------------
# Живой черновик пары «персонаж + локация» — строка с ``active = 1``.
# Архивная строка — ``active = NULL``: либо вытесненный из живого слота черновик,
# либо текст уже отправленного поста (``sent_at IS NOT NULL``).
# Значение ``0`` в ``active`` не пишется никогда: уникальность
# ``(character_id, location_id, active)`` держится именно на различимости NULL.
DRAFT_ACTIVE = 1


def _draft_preview(content: str) -> Tuple[str, int]:
    """Превью и длина обычного текста черновика.

    Возвращает ``(preview, char_count)``: превью обрезано до
    ``DRAFT_PREVIEW_LENGTH`` символов с многоточием, ``char_count`` — полная
    длина текста без HTML.
    """
    plain = strip_html_tags(content or "")
    if len(plain) > DRAFT_PREVIEW_LENGTH:
        return plain[:DRAFT_PREVIEW_LENGTH].rstrip() + "…", len(plain)
    return plain, len(plain)


def _validate_draft_length(content: str) -> str:
    """Отбраковать слишком длинный черновик. Возвращает исходный текст."""
    content = content or ""
    if len(content) > MAX_DRAFT_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=f"Черновик слишком длинный — максимум {MAX_DRAFT_LENGTH} символов",
        )
    return content


async def get_active_draft(
    session: AsyncSession, character_id: int, location_id: int
) -> Optional[PostDraft]:
    """Живой черновик персонажа в локации либо ``None``."""
    result = await session.execute(
        select(PostDraft).where(
            PostDraft.character_id == character_id,
            PostDraft.location_id == location_id,
            PostDraft.active == DRAFT_ACTIVE,
        )
    )
    return result.scalars().first()


async def get_draft_by_id(
    session: AsyncSession, draft_id: int
) -> Optional[PostDraft]:
    """Черновик по идентификатору — без проверки владельца.

    Владельца проверяет вызывающая сторона по ``row.character_id``: доверять
    ``character_id`` из запроса на маршруте, адресованном строкой, нельзя.
    """
    result = await session.execute(
        select(PostDraft).where(PostDraft.id == draft_id)
    )
    return result.scalars().first()


async def list_drafts(session: AsyncSession, character_id: int) -> List[dict]:
    """История текстов персонажа: не более ``MAX_DRAFTS_PER_CHARACTER`` строк,
    от свежих к старым. Без ``content`` — только превью и длина.

    ``outerjoin`` на ``Locations``: локацию могли удалить между записью и
    чтением (каскад её черновики снесёт, но список не должен падать на гонке).
    """
    result = await session.execute(
        select(PostDraft, Location.name)
        .outerjoin(Location, Location.id == PostDraft.location_id)
        .where(PostDraft.character_id == character_id)
        .order_by(PostDraft.updated_at.desc(), PostDraft.id.desc())
        .limit(MAX_DRAFTS_PER_CHARACTER)
    )
    items: List[dict] = []
    for draft, location_name in result.all():
        preview, char_count = _draft_preview(draft.content)
        items.append({
            "id": draft.id,
            "location_id": draft.location_id,
            "location_name": location_name,
            "preview": preview,
            "char_count": char_count,
            "is_sent": draft.sent_at is not None,
            "is_active": draft.active == DRAFT_ACTIVE,
            "created_at": draft.created_at,
            "updated_at": draft.updated_at,
        })
    return items


async def evict_drafts(session: AsyncSession, character_id: int) -> int:
    """Оставить персонажу только ``MAX_DRAFTS_PER_CHARACTER`` самых свежих
    текстов, остальные удалить. Возвращает число удалённых строк.

    Не коммитит — вызывается внутри той же транзакции, что и запись.

    Вытеснить может и живой черновик другой локации. Это правильно: под нож
    попадает самый давно не менявшийся из десяти текстов, то есть заведомо не
    тот, в который сейчас печатают.
    """
    result = await session.execute(
        select(PostDraft.id)
        .where(PostDraft.character_id == character_id)
        .order_by(PostDraft.updated_at.desc(), PostDraft.id.desc())
        .offset(MAX_DRAFTS_PER_CHARACTER)
    )
    stale_ids = [row[0] for row in result.all()]
    if not stale_ids:
        return 0
    await session.execute(
        delete(PostDraft).where(PostDraft.id.in_(stale_ids))
    )
    return len(stale_ids)


async def upsert_draft(
    session: AsyncSession, character_id: int, location_id: int, content: str
) -> Optional[PostDraft]:
    """Автосохранение: создать или обновить живой черновик локации.

    Пустой текст черновиком не считается — живая строка удаляется, возвращается
    ``None`` (правило брифа «пустой черновик не создаём и не храним»).

    Гонка «две вкладки сразу» закрыта уникальным ключом: если параллельная
    вставка успела первой, ловим ``IntegrityError``, перечитываем строку и
    обновляем её — last-write-wins, как и договорились в брифе.
    """
    content = _validate_draft_length(content)

    if not strip_html_tags(content):
        await delete_active_draft(session, character_id, location_id)
        return None

    now = datetime.now(timezone.utc)
    draft = await get_active_draft(session, character_id, location_id)

    if draft is None:
        draft = PostDraft(
            character_id=character_id,
            location_id=location_id,
            content=content,
            active=DRAFT_ACTIVE,
            created_at=now,
            updated_at=now,
        )
        session.add(draft)
        try:
            await session.flush()
        except IntegrityError:
            await session.rollback()
            draft = await get_active_draft(session, character_id, location_id)
            if draft is None:
                # Строки нет, и вставить её не вышло — дальше гадать нечего.
                raise HTTPException(
                    status_code=409,
                    detail="Не удалось сохранить черновик, попробуйте ещё раз",
                )
            draft.content = content
            draft.updated_at = now
    else:
        draft.content = content
        draft.updated_at = now

    await evict_drafts(session, character_id)
    await session.commit()
    await session.refresh(draft)
    return draft


async def delete_active_draft(
    session: AsyncSession, character_id: int, location_id: int
) -> int:
    """Жёстко удалить живой черновик локации. Идемпотентно: возвращает число
    удалённых строк (0, если черновика не было)."""
    result = await session.execute(
        delete(PostDraft).where(
            PostDraft.character_id == character_id,
            PostDraft.location_id == location_id,
            PostDraft.active == DRAFT_ACTIVE,
        )
    )
    await session.commit()
    return int(result.rowcount or 0)


async def archive_active_draft(
    session: AsyncSession, character_id: int, location_id: int
) -> int:
    """Кнопка «Отмена»: убрать черновик из поля ввода, но сохранить текст.

    Живая строка уходит в архив — ``active = NULL``. ``sent_at`` остаётся
    ``NULL`` (текст так и не стал постом), ``content`` не трогаем. Освободить
    живой слот обязательно: иначе следующий пост в этой же локации перезапишет
    ту самую строку по ``uq_post_drafts_active`` — ровно та потеря текста,
    против которой делалась вся фича (раздел 3.13 FEAT-156).

    ``updated_at`` поднимается намеренно: писатель только что работал с этим
    текстом, значит он идёт первым в списке и вытесняется последним.

    Идемпотентно: живого черновика не было — возвращаем 0, сохранять нечего.

    Отдельная функция, а не общий код с ``archive_draft_on_post``: та
    перезаписывает ``content``, ставит ``sent_at`` и создаёт строку, если
    живой не было. Здесь всё три раза наоборот.
    """
    draft = await get_active_draft(session, character_id, location_id)
    if draft is None:
        return 0

    draft.active = None
    draft.updated_at = datetime.now(timezone.utc)

    await evict_drafts(session, character_id)
    await session.commit()
    return 1


async def delete_draft_by_id(session: AsyncSession, draft_id: int) -> int:
    """Удалить черновик по идентификатору. Владельца проверяет вызывающая
    сторона — см. ``get_draft_by_id``."""
    result = await session.execute(
        delete(PostDraft).where(PostDraft.id == draft_id)
    )
    await session.commit()
    return int(result.rowcount or 0)


async def archive_draft_on_post(
    session: AsyncSession, character_id: int, location_id: int, content: str
) -> PostDraft:
    """Пост отправлен: живой черновик локации уходит в архив «дописанным».

    ``active = NULL`` освобождает живой слот, ``sent_at`` помечает текст как
    ставший настоящим постом, ``content`` перезаписывается тем, что реально
    отправлено (последний автосейв мог отстать от финальной правки).

    Если живого черновика не было (например, API черновиков лежало во время
    набора), архивная строка создаётся сразу.
    """
    now = datetime.now(timezone.utc)
    draft = await get_active_draft(session, character_id, location_id)

    if draft is None:
        draft = PostDraft(
            character_id=character_id,
            location_id=location_id,
            content=content,
            active=None,
            sent_at=now,
            created_at=now,
            updated_at=now,
        )
        session.add(draft)
        await session.flush()
    else:
        draft.content = content
        draft.active = None
        draft.sent_at = now
        draft.updated_at = now

    await evict_drafts(session, character_id)
    await session.commit()
    await session.refresh(draft)
    return draft


async def delete_drafts_by_character(
    session: AsyncSession, character_id: int
) -> int:
    """Снести все черновики персонажа — и живые, и архивные.

    Служебная очистка при удалении персонажа (D7): character-service зовёт её
    тем же graceful-паттерном, что и очистку инвентаря, навыков и характеристик.
    Идемпотентна: второй вызов вернёт 0.

    Трогает только ``post_drafts``. ``posts``, ``post_likes`` и ``action_gates``
    остаются на месте — это продуктовое решение (раздел 3.12 FEAT-156), а не
    недосмотр: посты удалённого персонажа держат общий отыгрыш локации.
    """
    result = await session.execute(
        delete(PostDraft).where(PostDraft.character_id == character_id)
    )
    await session.commit()
    return int(result.rowcount or 0)


# --- FEAT-246: «цель обращения» and AI-reply marks -------------------------------------------------------------

def add_post_npc_purposes(session: AsyncSession, post_id: int, character_id: int, npc_purposes) -> int:
    """Stage the post's purposes (``[NpcPurposeIn]``, already validated) — the caller commits them together
    with the action gates. Returns the number of rows staged."""
    from models import PostNpcPurpose
    n = 0
    for p in npc_purposes or []:
        session.add(PostNpcPurpose(post_id=int(post_id), character_id=int(character_id),
                                   npc_id=int(p.npc_id), purpose=p.purpose))
        n += 1
    return n


async def npc_purpose_marks_for_posts(session: AsyncSession, post_ids) -> Dict[int, List[dict]]:
    """{post_id: [NpcPurposeMark]} — one batch query. Best effort (no marks on error)."""
    ids = sorted({int(p) for p in post_ids or []})
    if not ids:
        return {}
    try:
        rows = (await session.execute(
            text("SELECT pnp.post_id, pnp.npc_id, pnp.purpose, c.name FROM post_npc_purposes pnp "
                 "LEFT JOIN characters c ON c.id = pnp.npc_id WHERE pnp.post_id IN :ids "
                 "ORDER BY pnp.post_id, pnp.id").bindparams(bindparam("ids", expanding=True)),
            {"ids": ids},
        )).fetchall()
    except Exception as e:
        logger.warning(f"npc_purpose_marks_for_posts failed: {e}")
        return {}
    out: Dict[int, List[dict]] = {}
    for post_id, npc_id, purpose, npc_name in rows:
        out.setdefault(int(post_id), []).append(
            {"npc_id": int(npc_id), "purpose": purpose, "label": purpose_label(purpose), "npc_name": npc_name})
    return out


def _json_list(value) -> list:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return []
    return value if isinstance(value, list) else []


async def ai_reply_marks_for_posts(session: AsyncSession, post_ids) -> Dict[int, dict]:
    """{reply_post_id: AiReplyMark} for NPC reply posts written by the AI (status 'done') — two batch queries
    (replies, then the offered quests' titles). No cost / token fields. Best effort (no marks on error)."""
    ids = sorted({int(p) for p in post_ids or []})
    if not ids:
        return {}
    try:
        rows = (await session.execute(
            text("SELECT reply_post_id, source_post_id, character_id, purpose, actions, offered_quest_id "
                 "FROM npc_ai_replies WHERE reply_post_id IN :ids AND status = 'done'")
            .bindparams(bindparam("ids", expanding=True)),
            {"ids": ids},
        )).fetchall()
        quest_ids = sorted({int(r[5]) for r in rows if r[5]})
        titles: Dict[int, str] = {}
        if quest_ids:
            titles = {int(q): t for q, t in (await session.execute(
                text("SELECT id, title FROM quests WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
                {"ids": quest_ids},
            )).fetchall()}
    except Exception as e:
        logger.warning(f"ai_reply_marks_for_posts failed: {e}")
        return {}
    out: Dict[int, dict] = {}
    for reply_post_id, source_post_id, character_id, purpose, actions, offered_quest_id in rows:
        offered = None
        if offered_quest_id and int(offered_quest_id) in titles:
            offered = {"quest_id": int(offered_quest_id), "title": titles[int(offered_quest_id)]}
        out[int(reply_post_id)] = {
            "source_post_id": int(source_post_id),
            "character_id": int(character_id),
            "purpose": purpose,
            "purpose_label": purpose_label(purpose),
            "actions": [{"key": a.get("key"), "label": a.get("label") or purpose_label(a.get("key"))}
                        for a in _json_list(actions) if isinstance(a, dict) and a.get("key")],
            "offered_quest": offered,
        }
    return out
