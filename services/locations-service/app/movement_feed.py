"""FEAT-250 §3.2 / §3.4 — the movement feed («Кто приходил и уходил»): write a batch, read a location's feed.

Writes come only from character-service (``POST /locations/internal/movements/batch``), after the move is committed
there: its location-change hook (``location_events``) reports every player whose location really changed, minus the
moves it hides (caravan escorts, a slip past the guards — see ``FEED_HIDDEN_REASONS`` there). A walk gives a
``leave`` row at the old location (``other_location_id`` = where to) and an ``arrive`` row at the new one (= where
from); every other kind has no direction. Rows older than :data:`RETENTION_DAYS` are deleted on each write (the feed
shows :data:`FEED_WINDOW_HOURS`).

Timestamps are naive UTC from Python (``datetime.utcnow``), never SQL ``NOW()`` (the tests run on SQLite).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import movement_text as mt

RETENTION_DAYS = 3
FEED_WINDOW_HOURS = 24
RETENTION_DELETE_CHUNK = 1000
FEED_LIMIT_DEFAULT = 30
FEED_LIMIT_MAX = 100


@dataclass(frozen=True)
class Arrival:
    """An ``arrive`` row just written (for the favourites notice)."""
    location_id: int
    character_id: int
    kind: str
    announced: bool


def _in_params(prefix: str, values: Iterable[int]):
    values = list(values)
    params = {f"{prefix}{i}": v for i, v in enumerate(values)}
    return ", ".join(f":{prefix}{i}" for i in range(len(values))), params


async def _existing_locations(session: AsyncSession, ids: Iterable[int]) -> set:
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        return set()
    ph, params = _in_params("l", ids)
    rows = (await session.execute(text(f"SELECT id FROM Locations WHERE id IN ({ph})"), params)).fetchall()
    return {int(r[0]) for r in rows}


async def _delete_expired(session: AsyncSession, now: datetime) -> int:
    cut = now - timedelta(days=RETENTION_DAYS)
    ids = [int(r[0]) for r in (await session.execute(
        text("SELECT id FROM location_movements WHERE created_at < :cut ORDER BY id LIMIT :lim"),
        {"cut": cut, "lim": RETENTION_DELETE_CHUNK})).fetchall()]
    if ids:
        ph, params = _in_params("d", ids)
        await session.execute(text(f"DELETE FROM location_movements WHERE id IN ({ph})"), params)
    return len(ids)


async def record_batch(session: AsyncSession, moves, now: Optional[datetime] = None):
    """Write the rows of ``moves`` (``MovementBatchItem``-like: character_id, from_location_id, to_location_id,
    kind, announced) in one INSERT, delete expired rows, commit. Missing locations are dropped; ``from == to`` writes
    nothing. Returns ``(rows written, [Arrival, ...])``."""
    now = now or datetime.utcnow()
    existing = await _existing_locations(
        session, [m.from_location_id for m in moves] + [m.to_location_id for m in moves])
    rows: List[dict] = []
    arrivals: List[Arrival] = []
    for m in moves:
        src, dst = m.from_location_id, m.to_location_id
        if src == dst:
            continue
        kind = mt.normalize_kind(m.kind)
        walk = kind == mt.KIND_WALK
        if src is not None and src in existing:
            rows.append({"loc": int(src), "cid": int(m.character_id), "dir": mt.DIRECTION_LEAVE, "kind": kind,
                         "other": int(dst) if walk and dst is not None else None, "at": now})
        if dst is not None and dst in existing:
            rows.append({"loc": int(dst), "cid": int(m.character_id), "dir": mt.DIRECTION_ARRIVE, "kind": kind,
                         "other": int(src) if walk and src is not None else None, "at": now})
            arrivals.append(Arrival(int(dst), int(m.character_id), kind, bool(getattr(m, "announced", False))))
    if rows:
        await session.execute(text(
            "INSERT INTO location_movements (location_id, character_id, direction, kind, other_location_id, "
            "created_at) VALUES (:loc, :cid, :dir, :kind, :other, :at)"), rows)
    await _delete_expired(session, now)
    await session.commit()
    return len(rows), arrivals


async def read_feed(session: AsyncSession, location_id: int, limit: int = FEED_LIMIT_DEFAULT,
                    now: Optional[datetime] = None) -> List[dict]:
    """The rows of the last :data:`FEED_WINDOW_HOURS` at ``location_id``, newest first, with the rendered sentence.
    A row of a deleted character is skipped (inner join)."""
    now = now or datetime.utcnow()
    cutoff = now - timedelta(hours=FEED_WINDOW_HOURS)
    rows = (await session.execute(text(
        "SELECT m.id, m.character_id, m.direction, m.kind, m.other_location_id, m.created_at, "
        "c.name, c.avatar, c.sex, c.user_id, o.name AS other_name, o.name_genitive AS other_genitive "
        "FROM location_movements m "
        "JOIN characters c ON c.id = m.character_id "
        "LEFT JOIN Locations o ON o.id = m.other_location_id "
        "WHERE m.location_id = :loc AND m.created_at >= :cutoff "
        "ORDER BY m.id DESC LIMIT :lim"),
        {"loc": int(location_id), "cutoff": cutoff, "lim": int(limit)})).mappings().all()
    items = []
    for r in rows:
        other_name = r["other_name"]
        other_id = r["other_location_id"] if other_name is not None else None
        items.append({
            "id": int(r["id"]),
            "character_id": int(r["character_id"]),
            "user_id": int(r["user_id"]) if r["user_id"] is not None else None,
            "character_name": r["name"] or mt.FALLBACK_NAME,
            "character_avatar": r["avatar"],
            "direction": r["direction"],
            "kind": mt.normalize_kind(r["kind"]),
            "other_location_id": int(other_id) if other_id is not None else None,
            "other_location_name": other_name,
            "created_at": r["created_at"],
            "parts": mt.render_parts(int(r["id"]), r["direction"], r["kind"], r["name"], r["sex"],
                                     other_name, r["other_genitive"]),
        })
    return items


async def last_movement_id(session: AsyncSession, location_id: int) -> Optional[int]:
    last = (await session.execute(text("SELECT MAX(id) FROM location_movements WHERE location_id = :id"),
                                  {"id": int(location_id)})).scalar()
    return int(last) if last is not None else None
