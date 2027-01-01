"""FEAT-277: limited copies of an item (`items.max_copies`).

Design (docs/services/inventory-service.md, «Тираж»):

* A copy is every existing instance in the world — bag, worn, backpack, house storage and furniture, auction
  (active listing / storage), ground loot, a dungeon group's loot, gems in sockets — see `QUANTITY_HOLDERS`.
* A gated grant LOCKS the `items` row (`SELECT … FOR UPDATE`) and counts the live copies. Concurrent grants of the
  same item serialize on that lock, so the count + the grant is atomic. On MySQL the count runs on a FRESH
  connection: one REPEATABLE READ snapshot taken after the lock sees every committed grant and every committed move
  as a whole (a move deletes from one table and inserts into another in one commit), and it takes no row locks
  (three holder tables have no `item_id` index — a locking read there would lock the whole table).
* There are no decrement hooks: a destroyed copy (eaten, sold to an NPC, discarded, crafted away, lost in a dungeon)
  simply is not counted next time. `items.copies_alive` is only a cached figure for display; it is written with a
  conditional UPDATE (`… AND :new <= max_copies`) at every gated grant, on the admin read and by `recount`.
* Unlimited items (`max_copies IS NULL`) skip all of it.
"""
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.orm import Session

import models

logger = logging.getLogger("copies")

COPIES_EXHAUSTED_CODE = "copies_exhausted"
MSG_COPIES_EXHAUSTED = "Этот предмет уже разошёлся по миру"
MSG_RECIPE_RESULT_LIMITED = "Результат рецепта не может иметь тираж — скрафченные предметы не ограничены"
MSG_ITEM_IS_RECIPE_RESULT = "Этот предмет создаётся по рецепту — у скрафченных предметов тиража нет"
# A dungeon group-loot claim is counted as a live copy this long (the dungeon inserts its row right after).
COPY_HOLD_TTL_SECONDS = 120
GEM_ITEM_TYPES = ("gem", "rune")

# (table, amount expression, extra condition) — every table that holds item instances by `item_id`.
QUANTITY_HOLDERS = (
    ("character_inventory", "SUM(quantity)", ""),
    ("equipment_slots", "COUNT(*)", ""),
    ("character_backpack", "SUM(quantity)", ""),
    ("house_storage", "SUM(quantity)", ""),
    ("auction_listings", "SUM(quantity)", " AND status = 'active'"),
    ("auction_storage", "SUM(quantity)", ""),
    ("house_furniture", "COUNT(*)", ""),          # locations-service
    ("location_loot", "SUM(quantity)", ""),        # locations-service
    ("dungeon_session_inventory", "SUM(quantity)", ""),  # dungeon-service
)
# Gems / runes sit in the `socketed_gems` JSON list ([42, null, 15]) of a gear row ...
SOCKET_HOLDERS = (
    ("character_inventory", "socketed_gems", ""),
    ("equipment_slots", "socketed_gems", ""),
    ("house_storage", "socketed_gems", ""),
)
# ... or in `enhancement_data` ({"socketed_gems": [...], ...}) of a gear row on the auction.
ENHANCEMENT_HOLDERS = (
    ("auction_listings", "enhancement_data", " AND status = 'active'"),
    ("auction_storage", "enhancement_data", ""),
)


class CopiesExhausted(Exception):
    """The grant would push the item past `max_copies`."""

    def __init__(self, item: models.Items, requested: int, in_world: int):
        super().__init__(MSG_COPIES_EXHAUSTED)
        self.item_id = item.id
        self.item_name = item.name
        self.price = int(item.price or 0)
        self.max_copies = item.max_copies
        self.requested = int(requested)
        self.in_world = int(in_world)

    def body(self, detail: str = MSG_COPIES_EXHAUSTED) -> dict:
        """The 409 body every caller parses (`code` tells it from the other 409s)."""
        return {
            "detail": detail,
            "code": COPIES_EXHAUSTED_CODE,
            "item_id": self.item_id,
            "item_name": self.item_name,
            "price": self.price,
            "max_copies": self.max_copies,
            "copies_in_world": self.in_world,
            "requested": self.requested,
        }


def _gem_ids(raw) -> list:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, dict):
        return _gem_ids(raw.get("socketed_gems"))
    return raw if isinstance(raw, list) else []


def _count(conn, item_id: int, item_type: Optional[str], now: datetime) -> int:
    params = {"i": int(item_id)}
    total = 0
    for table, amount, extra in QUANTITY_HOLDERS:
        total += int(conn.execute(
            text(f"SELECT COALESCE({amount}, 0) FROM {table} WHERE item_id = :i{extra}"), params).scalar() or 0)
    total += int(conn.execute(
        text("SELECT COALESCE(SUM(quantity), 0) FROM item_copy_holds WHERE item_id = :i AND expires_at > :now"),
        {**params, "now": now}).scalar() or 0)
    if item_type in GEM_ITEM_TYPES:
        # LIKE narrows the rows, the JSON parse counts exactly (id 4 must not match 42)
        like = {"p": f"%{int(item_id)}%"}
        for table, column, extra in SOCKET_HOLDERS + ENHANCEMENT_HOLDERS:
            rows = conn.execute(
                text(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL AND {column} LIKE :p{extra}"),
                like).fetchall()
            for (raw,) in rows:
                total += sum(1 for gem in _gem_ids(raw) if gem is not None and int(gem) == int(item_id))
    return total


def _item_type(item: models.Items) -> Optional[str]:
    value = item.item_type
    return getattr(value, "value", value)


def count_live_copies(db: Session, item: models.Items, now: Optional[datetime] = None) -> int:
    """Copies of `item` in the world right now. On MySQL a fresh connection (latest committed snapshot, no locks);
    elsewhere (SQLite tests) the session itself."""
    now = now or datetime.utcnow()
    bind = db.get_bind()
    if bind.dialect.name == "mysql":
        with bind.connect() as conn:
            return _count(conn, item.id, _item_type(item), now)
    return _count(db, item.id, _item_type(item), now)


def _lock_item(db: Session, item_id: int) -> Optional[models.Items]:
    return (
        db.query(models.Items)
        .filter(models.Items.id == int(item_id))
        .with_for_update()
        .populate_existing()
        .first()
    )


def reserve_copies(db: Session, item_id: int, quantity: int, *, force: bool = False,
                   now: Optional[datetime] = None) -> Optional[int]:
    """Gate a grant of `quantity` NEW copies inside the caller's transaction (call BEFORE adding the rows; the
    caller commits). Unlimited item → None, nothing locked. Limited → locks the item row until the caller's commit,
    counts live copies and writes `copies_alive = live + quantity` with a conditional UPDATE; past the limit raises
    CopiesExhausted (the caller rolls back). `force` (admin) grants past the limit. Returns the new count."""
    quantity = int(quantity)
    if quantity <= 0:
        return None
    probe = db.query(models.Items.max_copies).filter(models.Items.id == int(item_id)).first()
    if probe is None or probe[0] is None:
        return None
    item = _lock_item(db, item_id)
    if item is None or item.max_copies is None:  # limit removed meanwhile
        return None
    live = count_live_copies(db, item, now)
    new_count = live + quantity
    query = db.query(models.Items).filter(models.Items.id == item.id)
    if not force:
        query = query.filter(models.Items.max_copies >= new_count)
    updated = query.update({models.Items.copies_alive: new_count}, synchronize_session=False)
    if not updated:
        raise CopiesExhausted(item, quantity, live)
    item.copies_alive = new_count
    if force and new_count > item.max_copies:
        logger.warning("FEAT-277: item %s granted past its limit (%s of %s)", item.id, new_count, item.max_copies)
    return new_count


def available_copies(db: Session, item_id: int, wanted: int, now: Optional[datetime] = None) -> int:
    """How many of `wanted` new copies fit right now (gathering: a partial yield). Locks the item row like
    `reserve_copies` and reserves what it returns. Unlimited → `wanted`."""
    wanted = int(wanted)
    if wanted <= 0:
        return 0
    probe = db.query(models.Items.max_copies).filter(models.Items.id == int(item_id)).first()
    if probe is None or probe[0] is None:
        return wanted
    item = _lock_item(db, item_id)
    if item is None or item.max_copies is None:
        return wanted
    live = count_live_copies(db, item, now)
    fit = max(0, min(wanted, int(item.max_copies) - live))
    updated = (
        db.query(models.Items)
        .filter(models.Items.id == item.id, models.Items.max_copies >= live + fit)
        .update({models.Items.copies_alive: live + fit}, synchronize_session=False)
    )
    if not updated:
        return 0
    item.copies_alive = live + fit
    return fit


def claim_hold(db: Session, item_id: int, quantity: int, now: Optional[datetime] = None) -> Optional[int]:
    """Dungeon group loot: reserve `quantity` copies and keep them counted for COPY_HOLD_TTL_SECONDS with a hold
    row (the dungeon's own row appears meanwhile). Raises CopiesExhausted. No commit."""
    now = now or datetime.utcnow()
    db.query(models.ItemCopyHold).filter(
        models.ItemCopyHold.item_id == int(item_id), models.ItemCopyHold.expires_at <= now,
    ).delete(synchronize_session=False)
    new_count = reserve_copies(db, item_id, quantity, now=now)
    if new_count is None:
        return None  # unlimited: no hold needed
    db.add(models.ItemCopyHold(item_id=int(item_id), quantity=int(quantity),
                               expires_at=now + timedelta(seconds=COPY_HOLD_TTL_SECONDS), created_at=now))
    return new_count


def refresh_cached_count(db: Session, item: models.Items, now: Optional[datetime] = None) -> int:
    """Live count written to `copies_alive` (no gate, no lock). The caller commits."""
    live = count_live_copies(db, item, now)
    db.query(models.Items).filter(models.Items.id == item.id).update(
        {models.Items.copies_alive: live}, synchronize_session=False)
    item.copies_alive = live
    return live


def copies_view(item: models.Items, in_world: int) -> Dict[str, Optional[int]]:
    return {"item_id": item.id, "max_copies": item.max_copies, "copies_in_world": int(in_world),
            "copies_alive": int(item.copies_alive or 0)}


def recount(db: Session, item_id: Optional[int] = None) -> List[Dict[str, Optional[int]]]:
    """Rebuild `copies_alive` of one item or of every limited item from the holder tables. Commits."""
    query = db.query(models.Items)
    query = query.filter(models.Items.id == int(item_id)) if item_id is not None \
        else query.filter(models.Items.max_copies.isnot(None))
    result = []
    for item in query.order_by(models.Items.id.asc()).all():
        live = refresh_cached_count(db, item)
        result.append(copies_view(item, live))
    db.commit()
    return result


def is_recipe_result(db: Session, item_id: int) -> bool:
    return db.query(models.Recipe.id).filter(models.Recipe.result_item_id == int(item_id)).first() is not None
