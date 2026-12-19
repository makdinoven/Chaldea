"""FEAT-223 — quests from items («записка») and places («находка»): the player side.

* **Item quests** (``quests.source_type = 'item'``, links in ``quest_source_items``): the holder of a linked item
  reads it (``read_item``: the item's book pages ``read_pages`` (FEAT-225) — else its description — + the quest
  card + the open riddles of the quest) and takes the quest
  by reading (``POST /locations/quests/items/{item_id}/take``, orchestrated in ``main``). When the quest consumes
  the note, the take goes through the item-loss ledger ``quest_item_takes`` (D7): ledger row ``taking`` (committed)
  -> inventory take (key ``quest_item_take:{op_key}``) -> accept -> ``accepted``; a failed accept gives the item
  back (key ``quest_item_refund:{op_key}``) -> ``refunded`` / ``refund_failed``; ``retry_item_refunds`` finishes
  what a crash or an inventory outage left behind (both keys are exactly-once in inventory-service).
* **Place quests** (``'place'``, ``quests.place_location_id`` + ``discovery_text``): ``visible_discoveries`` is the
  single discovery predicate (D9) used by the location block, its take route and the notifications; per-character
  state in ``character_quest_discoveries`` («Пройти мимо» until the next arrival, the «вы что-то заметили» push
  claimed once ever).

The HTTP calls to inventory-service stay in ``main`` (``_take_items_from_bag`` / ``_give_item_to_bag``, internal
token) and are passed in as callables, so this module has no import of ``main``.
"""

import logging
from datetime import timedelta
from types import SimpleNamespace
from typing import Awaitable, Callable, Dict, List, Optional
import uuid

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import models
import quest_leads  # FEAT-249
import quest_requirements
import quest_riddles
import quest_world
import schemas

logger = logging.getLogger(__name__)

MSG_ITEM_NOT_IN_BAG = "Предмет не найден в сумке"
MSG_ITEM_NO_QUEST = "Эта записка не открывает задания"
MSG_ITEM_TEXT_EMPTY = "Текст не разобрать."
MSG_ITEM_CONSUMED_HINT = "Записка уйдёт в задание"
MSG_DISCOVERY_NOT_FOUND = "Находка не найдена"
MSG_DISMISSED = "Вы прошли мимо"
MSG_LOCATION_NOT_FOUND = "Локация не найдена"

PLAYER_STATUS_AVAILABLE = "available"

# D7 ledger statuses + inventory operation keys
TAKE_TAKING = "taking"
TAKE_NOT_TAKEN = "not_taken"
TAKE_ACCEPTED = "accepted"
TAKE_REFUNDED = "refunded"
TAKE_REFUND_FAILED = "refund_failed"
TAKE_KEY = "quest_item_take:{op}"
REFUND_KEY = "quest_item_refund:{op}"
TAKE_QUANTITY = 1
LAST_ERROR_MAX = 255
ACCEPT_CLOCK_SLACK_SECONDS = 1  # `_accepted_since`: whole-second NOW() vs a rounded TIMESTAMP(0) ledger stamp

TakeFn = Callable[[AsyncSession, int, str, list], Awaitable[bool]]
GiveFn = Callable[[int, int, int, str], Awaitable[None]]


# --------------------------------------------------------------------------------------------- items (D2 / D4)
async def bag_quantity(session: AsyncSession, character_id: int, item_id: int) -> int:
    """How many of the item the character has in the BAG (`character_inventory`; equipped / backpack excluded)."""
    value = (await session.execute(
        text("SELECT SUM(quantity) FROM character_inventory WHERE character_id = :c AND item_id = :i"),
        {"c": int(character_id), "i": int(item_id)})).scalar()
    return int(value or 0)


async def quest_for_item(session: AsyncSession, item_id: int) -> Optional["models.Quest"]:
    """The ACTIVE item-source quest the item opens (objectives loaded), None otherwise."""
    return (await session.execute(
        select(models.Quest).options(selectinload(models.Quest.objectives))
        .join(models.QuestSourceItem, models.QuestSourceItem.quest_id == models.Quest.id)
        .where(models.QuestSourceItem.item_id == int(item_id), models.Quest.is_active == True,  # noqa: E712
               models.Quest.source_type == schemas.QUEST_SOURCE_ITEM))).scalars().first()


async def readable_item_ids(session: AsyncSession, character_id: int) -> List[int]:
    """§3.3: ids of the items in the character's bag linked to an active item quest (one join). FEAT-227: a quest
    gone for the world (closed / its first target dead) no longer makes its note readable."""
    rows = (await session.execute(text(
        "SELECT DISTINCT ci.item_id, q.id FROM character_inventory ci "
        "JOIN quest_source_items l ON l.item_id = ci.item_id "
        "JOIN quests q ON q.id = l.quest_id "
        "WHERE ci.character_id = :c AND ci.quantity > 0 AND q.is_active = 1 AND q.source_type = :item "
        "AND q.world_closed_at IS NULL "
        "ORDER BY ci.item_id"), {"c": int(character_id), "item": schemas.QUEST_SOURCE_ITEM})).fetchall()
    dead = await quest_world.dead_target_quest_ids(session, [int(r[1]) for r in rows]) if rows else set()
    return sorted({int(r[0]) for r in rows if int(r[1]) not in dead})


async def _source_card(session: AsyncSession, quest, character_id: int, source_type: str) -> Optional[dict]:
    """The QuestAvailableRead-shaped card (`crud._quest_cards`, turn-in board / location keys) + `source_type`;
    None for a faction-hidden quest."""
    cards = await crud._quest_cards(session, [quest], character_id, crud._utcnow(), board_fields=True)
    if not cards:
        return None
    card = cards[0]
    card["source_type"] = source_type
    return card


async def read_item(session: AsyncSession, character_id: int, item_id: int) -> dict:
    """D4: what the holder reads. 404 «Предмет не найден в сумке» when the bag holds none of it — the same answer
    whatever the item is linked to (no oracle). FEAT-225: `pages` = the item's `read_pages` (parsed defensively),
    else one page from the description (`text_is_description`), else one page «Текст не разобрать.». `quest` = the
    card of the linked active quest, None when there is none / it is faction-hidden; `active_riddles` = the open
    riddles of the character's active row of that quest (current stage), never their answers."""
    if await bag_quantity(session, character_id, item_id) < TAKE_QUANTITY:
        raise HTTPException(status_code=404, detail=MSG_ITEM_NOT_IN_BAG)
    row = (await session.execute(
        text("SELECT id, name, image, read_pages, description FROM items WHERE id = :i"),
        {"i": int(item_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_ITEM_NOT_IN_BAG)
    pages = crud.parse_read_pages(row[3])
    description = (row[4] or "").strip()
    text_is_description = not pages and bool(description)
    if not pages:
        pages = [{"title": None, "text": description or MSG_ITEM_TEXT_EMPTY}]
    quest = await quest_for_item(session, item_id)
    card = await _source_card(session, quest, character_id, schemas.QUEST_SOURCE_ITEM) if quest else None
    consume = bool(card is not None and quest.consume_source_item)
    riddles = await quest_riddles.active_riddles_for(session, character_id, int(quest.id)) if card else []
    return {
        "item_id": int(row[0]), "item_name": row[1], "item_image": row[2],
        "pages": pages,
        "text_is_description": text_is_description,
        "consume_item": consume,
        "bag_hint": MSG_ITEM_CONSUMED_HINT if consume else None,
        "quest": card,
        "active_riddles": riddles,
    }


# ------------------------------------------------------------------------------------------ item ledger (D7)
def take_key(op_key: str) -> str:
    return TAKE_KEY.format(op=op_key)


def refund_key(op_key: str) -> str:
    return REFUND_KEY.format(op=op_key)


async def start_item_take(session: AsyncSession, character_id: int, quest_id: int, item_id: int) -> dict:
    """Ledger row `taking` — COMMITTED before the inventory take, so a crash can always be reconciled."""
    now = crud._utcnow()
    entry = models.QuestItemTake(op_key=str(uuid.uuid4()), character_id=int(character_id), quest_id=int(quest_id),
                                 item_id=int(item_id), status=TAKE_TAKING, created_at=now, updated_at=now)
    session.add(entry)
    await session.flush()
    take_id, op_key = int(entry.id), entry.op_key
    await session.commit()
    return {"id": take_id, "op_key": op_key, "character_id": int(character_id),
            "quest_id": int(quest_id), "item_id": int(item_id), "created_at": now}


async def mark_item_take(session: AsyncSession, take_id: int, status: str, *,
                         character_quest_id: Optional[int] = None, error: Optional[str] = None) -> None:
    """Set the ledger status (+ the accepted row / the last error). Commits."""
    await session.execute(
        text("UPDATE quest_item_takes SET status = :s, character_quest_id = COALESCE(:cq, character_quest_id), "
             "last_error = :e, updated_at = :now WHERE id = :id"),
        {"s": status, "cq": int(character_quest_id) if character_quest_id is not None else None,
         "e": (error or None) and str(error)[:LAST_ERROR_MAX], "now": crud._utcnow(), "id": int(take_id)})
    await session.commit()


def _accepted_since(created_at):
    """The earliest `accepted_at` an accept of this take can carry. `accepted_at` is the DB's NOW() in whole
    seconds (truncated) while the ledger `created_at` is python time with microseconds — and MySQL TIMESTAMP(0)
    ROUNDS it on insert (xx:00.6 -> xx:01). So the bound is the ledger second floored, minus one more second."""
    if created_at is None:
        return None
    return created_at.replace(microsecond=0) - timedelta(seconds=ACCEPT_CLOCK_SLACK_SECONDS)


async def _accepted_row(session: AsyncSession, entry: dict) -> Optional[int]:
    """The character quest the take ended up in (the accept committed although the request died after it): the
    EARLIEST row of (character, quest) with this note accepted no earlier than the ledger row (clock slack, see
    `_accepted_since`) that no other ledger row already owns — so a stale row never grabs the row of a later
    retake, nor an older run of a repeatable quest."""
    since = _accepted_since(entry["created_at"])
    if since is None:
        return None
    row = (await session.execute(
        text("SELECT id FROM character_quests WHERE character_id = :c AND quest_id = :q AND source_item_id = :i "
             "AND accepted_at >= :since AND id NOT IN ("
             "  SELECT character_quest_id FROM quest_item_takes "
             "  WHERE character_id = :c AND character_quest_id IS NOT NULL AND id <> :take) "
             "ORDER BY id ASC LIMIT 1"),
        {"c": entry["character_id"], "q": entry["quest_id"], "i": entry["item_id"],
         "since": since, "take": entry["id"]})).first()
    return int(row[0]) if row is not None else None


async def refund_item_take(session: AsyncSession, entry: dict, give_fn: GiveFn) -> str:
    """Give the taken note back after a failed accept (key `quest_item_refund:{op}` — exactly once). If the accept
    did commit after all, the ledger becomes `accepted` and nothing is given. Returns the final status; never
    raises."""
    try:
        accepted = await _accepted_row(session, entry)
        if accepted is not None:
            await mark_item_take(session, entry["id"], TAKE_ACCEPTED, character_quest_id=accepted)
            return TAKE_ACCEPTED
        await give_fn(entry["character_id"], entry["item_id"], TAKE_QUANTITY, refund_key(entry["op_key"]))
    except Exception as exc:  # inventory down / refused: retried later by `retry_item_refunds`
        logger.warning("Quest item refund failed (take %s): %s", entry.get("id"), type(exc).__name__)
        try:
            await session.rollback()
            await mark_item_take(session, entry["id"], TAKE_REFUND_FAILED, error=type(exc).__name__)
        except Exception:
            logger.exception("Quest item take %s could not be marked refund_failed", entry.get("id"))
        return TAKE_REFUND_FAILED
    await mark_item_take(session, entry["id"], TAKE_REFUNDED)
    return TAKE_REFUNDED


def _entry(row) -> dict:
    return {"id": int(row[0]), "op_key": row[1], "character_id": int(row[2]), "quest_id": int(row[3]),
            "item_id": int(row[4]), "status": row[5], "created_at": crud._as_datetime(row[6])}


async def retry_item_refunds(session: AsyncSession, character_id: int, take_fn: TakeFn, give_fn: GiveFn) -> int:
    """D7 retry (start of the read / readable / take routes and of the journal): `refund_failed` rows -> give back
    again (same refund key = exactly once); `taking` rows older than ITEM_TAKE_STALE_MINUTES -> `accepted` when
    the accept did happen, else the take is re-sent with the SAME key (inventory answers «replayed» if it had
    been taken, takes it now, or 409 shortage = it never was -> `not_taken`) and a taken note is given back.
    Returns the number of rows settled; never raises."""
    try:
        rows = (await session.execute(
            text("SELECT id, op_key, character_id, quest_id, item_id, status, created_at FROM quest_item_takes "
                 "WHERE character_id = :c AND status IN (:t, :f) ORDER BY id"),
            {"c": int(character_id), "t": TAKE_TAKING, "f": TAKE_REFUND_FAILED})).fetchall()
    except Exception:
        logger.exception("Quest item ledger of character %s could not be read", character_id)
        return 0
    if not rows:
        return 0
    stale_before = crud._utcnow() - timedelta(minutes=schemas.ITEM_TAKE_STALE_MINUTES)
    settled = 0
    for row in rows:
        entry = _entry(row)
        try:
            if entry["status"] == TAKE_REFUND_FAILED:
                if await refund_item_take(session, entry, give_fn) != TAKE_REFUND_FAILED:
                    settled += 1
                continue
            if entry["created_at"] is not None and entry["created_at"] > stale_before:
                continue  # a take that may still be running
            accepted = await _accepted_row(session, entry)
            if accepted is not None:
                await mark_item_take(session, entry["id"], TAKE_ACCEPTED, character_quest_id=accepted)
                settled += 1
                continue
            try:
                await take_fn(session, entry["character_id"], take_key(entry["op_key"]),
                              [{"item_id": entry["item_id"], "quantity": TAKE_QUANTITY}])
            except HTTPException as exc:
                if exc.status_code == 400:  # shortage: the take never happened
                    await mark_item_take(session, entry["id"], TAKE_NOT_TAKEN, error=str(exc.detail))
                    settled += 1
                continue  # 502: outcome still unknown — next time
            if await refund_item_take(session, entry, give_fn) != TAKE_REFUND_FAILED:
                settled += 1
        except Exception:
            logger.exception("Quest item take %s could not be reconciled", entry["id"])
            try:
                await session.rollback()
            except Exception:
                pass
    return settled


# ------------------------------------------------------------------------------------------- places (D9-D11)
def requirements_met(card: dict) -> bool:
    """D9: the quest's requirements are met — the virtual party-leader requirement is IGNORED (a non-leader sees
    the card locked with «Нужно: лидер отряда…»), any other lock (requirements, faction rank) is not."""
    requirements = card.get("requirements") or []
    if any(not r.get("met") and r.get("kind") != quest_requirements.REQ_PARTY_LEADER for r in requirements):
        return False
    locked = card.get("locked_reason")
    if locked is None:
        return True
    party_only = [SimpleNamespace(text=r.get("text"), met=False) for r in requirements
                  if not r.get("met") and r.get("kind") == quest_requirements.REQ_PARTY_LEADER]
    return bool(party_only) and locked == quest_requirements.locked_reason(party_only)


async def character_location(session: AsyncSession, character_id: int) -> Optional[int]:
    value = (await session.execute(
        text("SELECT current_location_id FROM characters WHERE id = :id"), {"id": int(character_id)})).scalar()
    return int(value) if value is not None else None


async def place_quests(session: AsyncSession, location_id: int, quest_ids=None) -> List["models.Quest"]:
    """Active place quests of the location (objectives loaded), ordered by id."""
    stmt = (select(models.Quest).options(selectinload(models.Quest.objectives))
            .where(models.Quest.is_active == True,  # noqa: E712
                   models.Quest.source_type == schemas.QUEST_SOURCE_PLACE,
                   models.Quest.place_location_id == int(location_id),
                   quest_world.gone_filter()))  # FEAT-227 (a dead first target: `_quest_cards` leaves it out)
    if quest_ids is not None:
        stmt = stmt.where(models.Quest.id.in_([int(q) for q in quest_ids]))
    return list((await session.execute(stmt.order_by(models.Quest.id.asc()))).scalars().all())


async def _dismissed(session: AsyncSession, character_id: int, quest_ids) -> set:
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return set()
    placeholders, params = crud._in_params("dd", ids)
    return {int(r[0]) for r in (await session.execute(
        text(f"SELECT quest_id FROM character_quest_discoveries WHERE character_id = :c "
             f"AND dismissed_at IS NOT NULL AND quest_id IN ({placeholders})"),
        {**params, "c": int(character_id)})).fetchall()}


async def visible_discoveries(session: AsyncSession, character_id: int, location_id: int, *,
                              include_dismissed: bool = False, quest_ids=None) -> List[dict]:
    """D9 — the single discovery predicate: [{quest, card, takeable}] of the place quests of L the character sees
    now. Q is listed iff it is an active place quest of L, the character stands in L, has no active row of Q, the
    card's status is 'available' (not completed-blocked / daily done / cooldown / final failure), Q is not
    faction-hidden, and — when `discovery_hidden_until_met` — its requirements are met (party requirement
    ignored). A dismissed one is left out unless `include_dismissed`. `takeable` = requirements met."""
    if await character_location(session, character_id) != int(location_id):
        return []
    quests = await place_quests(session, location_id, quest_ids)
    if not quests:
        return []
    if not include_dismissed:
        dismissed = await _dismissed(session, character_id, [q.id for q in quests])
        quests = [q for q in quests if int(q.id) not in dismissed]
        if not quests:
            return []
    by_id = {int(q.id): q for q in quests}
    cards = await crud._quest_cards(session, quests, character_id, crud._utcnow(), board_fields=True)
    out: List[dict] = []
    for card in cards:
        if card.get("player_status") != PLAYER_STATUS_AVAILABLE:
            continue
        quest = by_id[int(card["id"])]
        met = requirements_met(card)
        if quest.discovery_hidden_until_met and not met:
            continue  # a secret must not shine through a padlock
        card["source_type"] = schemas.QUEST_SOURCE_PLACE
        out.append({"quest": quest, "card": card, "takeable": met})
    return out


async def claim_discovery_notifications(session: AsyncSession, character_id: int, quest_ids) -> List[int]:
    """D11: claim the one «вы что-то заметили» push per (character, quest) ever — conditional UPDATE of
    `notified_at` (rowcount 1 wins), the state row created first when missing. No commit. Returns the quests
    claimed now."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return []
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    now = crud._utcnow()
    claimed: List[int] = []
    for quest_id in ids:
        await session.execute(
            text(f"{insert} INTO character_quest_discoveries (character_id, quest_id) VALUES (:c, :q)"),
            {"c": int(character_id), "q": quest_id})
        result = await session.execute(
            text("UPDATE character_quest_discoveries SET notified_at = :now "
                 "WHERE character_id = :c AND quest_id = :q AND notified_at IS NULL"),
            {"now": now, "c": int(character_id), "q": quest_id})
        if result.rowcount == 1:
            claimed.append(quest_id)
    return claimed


async def location_name(session: AsyncSession, location_id: int) -> Optional[str]:
    row = (await session.execute(
        text("SELECT name FROM Locations WHERE id = :id"), {"id": int(location_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_LOCATION_NOT_FOUND)
    return row[0]


async def get_discoveries(session: AsyncSession, character_id: int, location_id: int) -> dict:
    """§3.3 `GET /{location_id}/discoveries`: {location_id, location_name, discoveries: [{quest, discovery_text}]}.
    404 for an unknown location; a character elsewhere gets [] (no oracle). The takeable ones listed get their
    push claimed silently (D11c — the player already sees the block). Commits."""
    name = await location_name(session, location_id)
    entries = await visible_discoveries(session, character_id, location_id)
    takeable = [int(e["quest"].id) for e in entries if e["takeable"]]
    if takeable:
        await claim_discovery_notifications(session, character_id, takeable)
        await session.commit()
    return {
        "location_id": int(location_id), "location_name": name,
        "discoveries": [{"quest": e["card"], "discovery_text": e["quest"].discovery_text} for e in entries],
    }


async def dismiss_discovery(session: AsyncSession, character_id: int, location_id: int, quest_id: int) -> dict:
    """«Пройти мимо»: `dismissed_at = now` (idempotent upsert) until the next arrival in L. Only a discovery the
    character can see right now (the D9 predicate, an already dismissed one included — idempotent) may be
    dismissed; anything else — not here, hidden, taken, no such quest — is the one 404 «Находка не найдена»
    (no oracle over hidden discoveries). Commits."""
    if not await visible_discoveries(session, character_id, location_id, include_dismissed=True,
                                     quest_ids=[quest_id]):
        raise HTTPException(status_code=404, detail=MSG_DISCOVERY_NOT_FOUND)
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    await session.execute(
        text(f"{insert} INTO character_quest_discoveries (character_id, quest_id) VALUES (:c, :q)"),
        {"c": int(character_id), "q": int(quest_id)})
    await session.execute(
        text("UPDATE character_quest_discoveries SET dismissed_at = :now WHERE character_id = :c AND quest_id = :q"),
        {"now": crud._utcnow(), "c": int(character_id), "q": int(quest_id)})
    # FEAT-249 source 5: the find becomes a lead («мне там что-то показалось») in the same commit; a SAVEPOINT
    # keeps a failed lead write from breaking the dismiss
    lead_written = 0
    try:
        async with session.begin_nested():
            lead_written = await quest_leads.record_find(session, character_id, location_id, quest_id)
    except Exception as exc:
        logger.warning("Quest lead (find) of character %s, quest %s failed: %s", character_id, quest_id, exc)
    await session.commit()
    if lead_written:
        quest_leads.quest_lead_notify.schedule([character_id])  # the batched «В записной книжке…»
    return {"detail": MSG_DISMISSED}


async def takeable_discovery_claims(session: AsyncSession, character_id: int, location_id: int,
                                    quest_ids=None) -> List[int]:
    """D11 (a) / (b): claim the push of the takeable discoveries of L (no commit) — [] when the character is not
    there or nothing new is takeable."""
    entries = await visible_discoveries(session, character_id, location_id, quest_ids=quest_ids)
    takeable = [int(e["quest"].id) for e in entries if e["takeable"]]
    return await claim_discovery_notifications(session, character_id, takeable) if takeable else []
