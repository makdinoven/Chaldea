"""FEAT-230 — quest pools: a source (a board or an NPC giver) shows N of its M rotating quests.

Rules (see docs/services/locations-service.md, «Пулы заданий»):

* A source has at most one pool row (`quest_source_pools`): `daily_size` (N of its daily quests per quest day) and
  `weekly_size` (N of its weekly quests per quest week). NULL / 0 = no pool for that type — every quest is shown.
* Only `daily` and `weekly` quests rotate. `standard` (one-time, world quests included) and `repeatable` quests are
  never rotated: a repeatable quest has no reset cadence to rotate on. A quest flagged `pool_pinned` («всегда на
  доске») is always shown and does not count in M.
* The rotation candidates of a source (M) are chosen WITHOUT looking at any character: the source's quests that are
  switched on, not gone for the world (closed / first target dead), of the type, not pinned. Locks (level, chains,
  take conditions, factions, reputation) are applied AFTER the rotation, per character, exactly as before — a
  locked quest of today's subset is shown with its padlock (or hidden by a secret faction), it is not replaced.
* The subset is deterministic: each candidate gets the rank sha256(`SALT|kind|source_id|type|period|quest_id`)
  and the N smallest ranks are shown. `period` = the quest day (00:00 UTC = 03:00 МСК) for daily quests, the quest
  week's Monday for weekly ones. Same day -> same subset for everyone, no reroll on refresh; adding / removing one
  candidate moves at most one quest of the subset.
* Hidden != broken: a character holding an active row of a rotated-out quest still sees it at its source, does it
  and turns it in as usual; only a NEW take of a rotated-out quest is refused (409, `take_block`).

Self-contained raw SQL like `quest_world` (no `crud` import: crud / main import this module). The day / week
helpers mirror `crud.quest_day_start` / `crud.quest_week_start` (a test pins that they agree).
"""

import hashlib
from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import quest_world

SOURCE_BOARD = "board"
SOURCE_NPC = "npc"
SOURCE_KINDS = (SOURCE_BOARD, SOURCE_NPC)
TYPE_DAILY = "daily"
TYPE_WEEKLY = "weekly"
ROTATING_TYPES = (TYPE_DAILY, TYPE_WEEKLY)
POOL_SIZE_MAX = 50
SEED_SALT = "chaldea-quest-pool-v1"
TAKE_REFUSAL_STATUS = 409
PREVIEW_DAYS = 2  # «сегодня» + «завтра»

MSG_NOT_TODAY = "Сегодня этого задания нет — поручения меняются каждый день в 03:00 МСК"
MSG_NOT_THIS_WEEK = "На этой неделе этого задания нет — поручения меняются по понедельникам в 03:00 МСК"
MSG_UNKNOWN_SOURCE = "Неизвестный источник заданий"
MSG_BOARD_NOT_FOUND = "Доска не найдена"
MSG_NPC_NOT_FOUND = "НПС не найден"

Ref = Tuple[str, int]


class PoolState(NamedTuple):
    hidden: set                 # quest ids rotated out now
    rotating: Dict[int, str]    # quest id -> 'daily' | 'weekly' for every quest that takes part in a rotation


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def day_start(now: datetime) -> datetime:
    """The quest day — 00:00 UTC (03:00 МСК), naive UTC (= `crud.quest_day_start`)."""
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def week_start(now: datetime) -> datetime:
    """The quest week — Monday 00:00 UTC (03:00 МСК), naive UTC (= `crud.quest_week_start`)."""
    day = day_start(now)
    return day - timedelta(days=day.weekday())


def period_key(quest_type: str, now: datetime) -> str:
    """The rotation period of the type at `now`: the quest day (daily) or the week's Monday (weekly)."""
    start = week_start(now) if quest_type == TYPE_WEEKLY else day_start(now)
    return start.date().isoformat()


def next_change(quest_type: str, now: datetime) -> datetime:
    """When the subset of the type changes next — timezone-aware UTC."""
    if quest_type == TYPE_WEEKLY:
        nxt = week_start(now) + timedelta(days=7)
    else:
        nxt = day_start(now) + timedelta(days=1)
    return nxt.replace(tzinfo=timezone.utc)


def stored_flag(value) -> bool:
    """A stored boolean (a MagicMock attribute of a test double is never a flag)."""
    return isinstance(value, (bool, int)) and bool(value)


def source_ref(quest) -> Optional[Ref]:
    """The pooled source of a quest: ('board', board_id) for a board quest, ('npc', npc_id) for an NPC quest (a
    legacy NULL source = NPC); None for item / place / personal quests and orphans."""
    source = getattr(quest, "source_type", None) or SOURCE_NPC
    if source == SOURCE_BOARD:
        board_id = getattr(quest, "board_id", None)
        return (SOURCE_BOARD, int(board_id)) if isinstance(board_id, int) else None
    if source == SOURCE_NPC:
        npc_id = getattr(quest, "npc_id", None)
        return (SOURCE_NPC, int(npc_id)) if isinstance(npc_id, int) else None
    return None


def may_rotate(quest) -> bool:
    """A daily / weekly quest that is not pinned, of a board / NPC source (the pool itself is checked separately)."""
    return (getattr(quest, "quest_type", None) in ROTATING_TYPES
            and not stored_flag(getattr(quest, "pool_pinned", False)) and source_ref(quest) is not None)


def rank(kind: str, source_id: int, quest_type: str, period: str, quest_id: int) -> str:
    return hashlib.sha256(
        f"{SEED_SALT}|{kind}|{int(source_id)}|{quest_type}|{period}|{int(quest_id)}".encode("utf-8")).hexdigest()


def pick(kind: str, source_id: int, quest_type: str, now: datetime, quest_ids: Iterable[int],
         size: Optional[int]) -> set:
    """The ids shown in the period of `now`: all when there is no pool (size NULL / 0) or N >= M, else the N
    smallest ranks."""
    ids = sorted({int(q) for q in quest_ids})
    if not size or size <= 0 or size >= len(ids):
        return set(ids)
    period = period_key(quest_type, now)
    return set(sorted(ids, key=lambda q: rank(kind, source_id, quest_type, period, q))[:int(size)])


def _size(settings: Tuple[Optional[int], Optional[int]], quest_type: str) -> Optional[int]:
    value = settings[0] if quest_type == TYPE_DAILY else settings[1]
    return int(value) if value else None


async def pool_settings(session: AsyncSession, refs: Iterable[Ref]) -> Dict[Ref, Tuple[Optional[int], Optional[int]]]:
    """{(kind, id): (daily_size, weekly_size)} of the given sources that have a pool row."""
    refs = sorted({(k, int(i)) for k, i in refs})
    out: Dict[Ref, Tuple[Optional[int], Optional[int]]] = {}
    for kind in SOURCE_KINDS:
        ids = [i for k, i in refs if k == kind]
        if not ids:
            continue
        names = {f"ps{n}": v for n, v in enumerate(ids)}
        rows = (await session.execute(
            text(f"SELECT source_id, daily_size, weekly_size FROM quest_source_pools "
                 f"WHERE source_kind = :kind AND source_id IN ({', '.join(':' + n for n in names)})"),
            {"kind": kind, **names})).fetchall()
        for r in rows:
            out[(kind, int(r[0]))] = (r[1], r[2])
    return out


async def candidates(session: AsyncSession, ref: Ref) -> Dict[str, List[Tuple[int, str]]]:
    """{type: [(quest_id, title)]} — the rotation candidates (M) of the source, by id: switched on, not gone for
    the world, daily / weekly, not pinned. Character-independent on purpose."""
    kind, source_id = ref
    where = ("source_type = 'board' AND board_id = :sid" if kind == SOURCE_BOARD
             else "(source_type = 'npc' OR source_type IS NULL) AND npc_id = :sid")
    rows = (await session.execute(
        text(f"SELECT id, title, quest_type FROM quests WHERE {where} AND is_active = 1 "
             f"AND world_closed_at IS NULL AND pool_pinned = 0 AND quest_type IN ('daily', 'weekly') "
             f"ORDER BY id"),
        {"sid": int(source_id)})).fetchall()
    dead = await quest_world.dead_target_quest_ids(session, [int(r[0]) for r in rows]) if rows else set()
    out: Dict[str, List[Tuple[int, str]]] = {TYPE_DAILY: [], TYPE_WEEKLY: []}
    for r in rows:
        if int(r[0]) not in dead:
            out[r[2]].append((int(r[0]), r[1]))
    return out


async def shown_sets(session: AsyncSession, settings: Dict[Ref, Tuple[Optional[int], Optional[int]]],
                     now: datetime) -> Dict[Tuple[Ref, str], set]:
    """{(source, type): ids shown now} for every pooled (source, type)."""
    out: Dict[Tuple[Ref, str], set] = {}
    for ref, sizes in settings.items():
        if not any(_size(sizes, t) for t in ROTATING_TYPES):
            continue
        cands = await candidates(session, ref)
        for quest_type in ROTATING_TYPES:
            size = _size(sizes, quest_type)
            if size:
                out[(ref, quest_type)] = pick(ref[0], ref[1], quest_type, now,
                                              [q for q, _t in cands[quest_type]], size)
    return out


async def pool_state(session: AsyncSession, quests, now: Optional[datetime] = None) -> PoolState:
    """Which of the given quests are rotated out now and which take part in a rotation. No query at all when no
    quest may rotate (so a list of ordinary quests costs nothing)."""
    now = now or _utcnow()
    rotating = [q for q in quests if may_rotate(q)]
    if not rotating:
        return PoolState(set(), {})
    settings = await pool_settings(session, [source_ref(q) for q in rotating])
    if not settings:
        return PoolState(set(), {})
    shown = await shown_sets(session, settings, now)
    hidden, kinds = set(), {}
    for q in rotating:
        key = (source_ref(q), q.quest_type)
        if key not in shown:
            continue  # no pool for this type at this source
        kinds[int(q.id)] = q.quest_type
        if int(q.id) not in shown[key]:
            hidden.add(int(q.id))
    return PoolState(hidden, kinds)


async def _holds_active(session: AsyncSession, character_id: int, quest_id: int) -> bool:
    return (await session.execute(
        text("SELECT id FROM character_quests WHERE character_id = :cid AND quest_id = :qid AND status = 'active' "
             "LIMIT 1"), {"cid": int(character_id), "qid": int(quest_id)})).first() is not None


async def take_block(session: AsyncSession, quest, character_id: int,
                     now: Optional[datetime] = None) -> Optional[HTTPException]:
    """409 for a take of a quest rotated out of its source now (by the board / NPC list or a dialogue
    `give_quest`); None = the pool does not stop it. A character holding an active row gets None (the accept then
    answers its own «Квест уже принят»). GM assignments never call this (the GM addressed the quest)."""
    state = await pool_state(session, [quest], now)
    if int(quest.id) not in state.hidden:
        return None
    if await _holds_active(session, character_id, int(quest.id)):
        return None
    detail = MSG_NOT_THIS_WEEK if quest.quest_type == TYPE_WEEKLY else MSG_NOT_TODAY
    return HTTPException(status_code=TAKE_REFUSAL_STATUS, detail=detail)


# --------------------------------------------------------------------------------------------- admin
async def _source_exists(session: AsyncSession, kind: str, source_id: int) -> None:
    if kind == SOURCE_BOARD:
        sql, msg = "SELECT id FROM quest_boards WHERE id = :id", MSG_BOARD_NOT_FOUND
    elif kind == SOURCE_NPC:
        sql, msg = "SELECT id FROM characters WHERE id = :id AND is_npc = 1", MSG_NPC_NOT_FOUND
    else:
        raise HTTPException(status_code=422, detail=MSG_UNKNOWN_SOURCE)
    if (await session.execute(text(sql), {"id": int(source_id)})).first() is None:
        raise HTTPException(status_code=404, detail=msg)


async def _pinned(session: AsyncSession, ref: Ref) -> List[dict]:
    kind, source_id = ref
    where = ("source_type = 'board' AND board_id = :sid" if kind == SOURCE_BOARD
             else "(source_type = 'npc' OR source_type IS NULL) AND npc_id = :sid")
    rows = (await session.execute(
        text(f"SELECT id, title, quest_type FROM quests WHERE {where} AND is_active = 1 AND world_closed_at IS NULL "
             f"AND pool_pinned = 1 AND quest_type IN ('daily', 'weekly') ORDER BY id"),
        {"sid": int(source_id)})).fetchall()
    return [{"id": int(r[0]), "title": r[1], "quest_type": r[2]} for r in rows]


def _day_view(ref: Ref, cands: Dict[str, List[Tuple[int, str]]], sizes, now: datetime, label: str) -> dict:
    out = {"label": label, "date": day_start(now).date().isoformat(),
           "week_start": week_start(now).date().isoformat()}
    for quest_type in ROTATING_TYPES:
        size = _size(sizes, quest_type)
        shown = pick(ref[0], ref[1], quest_type, now, [q for q, _t in cands[quest_type]], size)
        out[quest_type] = [{"id": q, "title": t} for q, t in cands[quest_type] if q in shown]
    return out


async def admin_view(session: AsyncSession, kind: str, source_id: int, on: Optional[date] = None,
                     now: Optional[datetime] = None) -> dict:
    """The pool of a source + the preview: the subset of the quest day of `on` (default: today) and of the next
    day, the pinned quests and the candidate counts (M). 404 unknown source, 422 unknown kind."""
    await _source_exists(session, kind, source_id)
    ref = (kind, int(source_id))
    base = datetime.combine(on, time(12, 0)) if on is not None else (now or _utcnow())
    sizes = (await pool_settings(session, [ref])).get(ref, (None, None))
    cands = await candidates(session, ref)
    days = [_day_view(ref, cands, sizes, base + timedelta(days=n), label)
            for n, label in enumerate(("today", "tomorrow")[:PREVIEW_DAYS])]
    return {
        "source_kind": kind, "source_id": int(source_id),
        "daily_size": _size(sizes, TYPE_DAILY), "weekly_size": _size(sizes, TYPE_WEEKLY),
        "daily_total": len(cands[TYPE_DAILY]), "weekly_total": len(cands[TYPE_WEEKLY]),
        "pinned": await _pinned(session, ref),
        "days": days,
        "next_daily_change": next_change(TYPE_DAILY, base),
        "next_weekly_change": next_change(TYPE_WEEKLY, base),
    }


async def save(session: AsyncSession, kind: str, source_id: int, daily_size: Optional[int],
               weekly_size: Optional[int], now: Optional[datetime] = None) -> None:
    """Upsert the pool of a source (0 is stored as NULL = no pool); both empty removes the row. Commits."""
    await _source_exists(session, kind, source_id)
    daily = int(daily_size) if daily_size else None
    weekly = int(weekly_size) if weekly_size else None
    params = {"kind": kind, "sid": int(source_id)}
    existing = (await session.execute(
        text("SELECT id FROM quest_source_pools WHERE source_kind = :kind AND source_id = :sid"), params)).first()
    if daily is None and weekly is None:
        if existing is not None:
            await session.execute(text("DELETE FROM quest_source_pools WHERE id = :id"), {"id": existing[0]})
    elif existing is None:
        await session.execute(
            text("INSERT INTO quest_source_pools (source_kind, source_id, daily_size, weekly_size, updated_at) "
                 "VALUES (:kind, :sid, :d, :w, :at)"),
            {**params, "d": daily, "w": weekly, "at": now or _utcnow()})
    else:
        await session.execute(
            text("UPDATE quest_source_pools SET daily_size = :d, weekly_size = :w, updated_at = :at WHERE id = :id"),
            {"id": existing[0], "d": daily, "w": weekly, "at": now or _utcnow()})
    await session.commit()


async def delete_source(session: AsyncSession, kind: str, source_id: int) -> None:
    """Remove the pool row of a deleted source (no commit — the caller's transaction)."""
    await session.execute(text("DELETE FROM quest_source_pools WHERE source_kind = :kind AND source_id = :sid"),
                          {"kind": kind, "sid": int(source_id)})
