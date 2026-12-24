"""FEAT-265 — daily activities of the «Активности» page: «Карты Таро» and the login calendar.

Rules (owner decisions, see features/FEAT-265-*.md):
- limits are per account (user_id); the reward goes to the account's active character;
- a day is a calendar day in Europe/Kyiv, reset at 00:00 Kyiv;
- «Карты Таро»: 22 major arcana with a fixed reward set and a weight each; per account per day the server deals
  six DISTINCT cards (weighted, without replacement), fixed for the day; the player picks one position, gets
  that card's rewards; the other five are never revealed;
- calendar: 20 reward slots per month, one claim per day opens the next slot in order,
  a skipped day skips nothing, progress starts over on the 1st.

Exactly-once delivery: the claim row (with the picked / copied reward) is committed first — the DB unique
constraints make a double click or a second tab lose the race. Delivery then uses idempotency keys built
from the same identity as the unique constraint (inventory `operation_key`, character-service ledger
`idempotency_key`), so re-delivering a "pending" row after a failure can never grant twice.
"""
import json
import logging
import random
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import crud
from models import (
    BpLevel, BpReward, BpUserProgress, BpUserReward,
    ActCalendarClaim, ActCalendarSlot, ActCalendarTheme, ActTarotCard, ActTarotDraw, ActTarotReward, ActTarotSettings,
)

logger = logging.getLogger(__name__)

KYIV_TZ = ZoneInfo("Europe/Kyiv")

KIND_ITEM = "item"
KIND_MARKS = "marks"
KIND_ACTIVE_XP = "active_xp"
KIND_DONATE_COINS = "donate_coins"
# Extensible: a new reward type gets its own kind + a branch in `_deliver_tarot`.
TAROT_REWARD_KINDS = (KIND_ITEM, KIND_ACTIVE_XP, KIND_MARKS, KIND_DONATE_COINS)
TAROT_MAX_AMOUNT = {KIND_ITEM: 99, KIND_ACTIVE_XP: 100_000, KIND_MARKS: 100_000, KIND_DONATE_COINS: 10_000}
TAROT_MAX_REWARDS = 10
TAROT_CARDS = 22
TAROT_HAND = 6
TAROT_MAX_WEIGHT = 1_000_000
TAROT_IMAGE_MARK = "/tarot_images/"
TAROT_DONATE_REASON = "tarot_reward"
ROMAN_NUMERALS = [
    "0", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X",
    "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII", "XVIII", "XIX", "XX", "XXI",
]

CALENDAR_SLOTS = 20
CALENDAR_MAX_MARKS = 1000
CALENDAR_DEFAULT_MILESTONES = (5, 10, 15, 20)
THEME_TITLE_MAX = 64
THEME_FLAVOR_MAX = 200
CALENDAR_IMAGE_MARK = "/calendar_images/"
MAX_ITEM_QUANTITY = 99

STATUS_DRAWN = "drawn"
STATUS_PENDING = "pending"
STATUS_GRANTED = "granted"

TAROT_KEY_PREFIX = "activity_tarot"
CALENDAR_KEY_PREFIX = "activity_calendar"

MSG_NO_CHARACTER = "Сначала выберите активного персонажа — награда уходит ему"
MSG_NOT_CONFIGURED = "Призы ещё не настроены"
MSG_TAROT_NOT_CONFIGURED = "Карты Таро ещё не настроены"
MSG_TAROT_ALREADY = "Сегодня карта уже выбрана. Возвращайтесь завтра!"
MSG_BAD_POSITION = "Выберите одну из шести карт"
MSG_ALREADY_CLAIMED = "Сегодняшняя награда уже получена. Возвращайтесь завтра!"
MSG_MONTH_DONE = "Все награды этого месяца уже получены"
MSG_SLOT_NOT_CONFIGURED = "Награда для следующего дня ещё не настроена"
MSG_DELIVERY_FAILED = (
    "Не удалось выдать награду. Она сохранена за вами — попробуйте ещё раз чуть позже"
)
MSG_IN_PROGRESS = "Награда уже выдаётся — обновите страницу"

_rng = random.SystemRandom()


class ActivityError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# ---------------------------------------------------------------------------
# Kyiv day / month
# ---------------------------------------------------------------------------

def kyiv_now(now: Optional[datetime] = None) -> datetime:
    """Aware Kyiv time. `now` may be naive UTC, aware, or None (= current time)."""
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(KYIV_TZ)


def day_key(now: Optional[datetime] = None) -> date:
    return kyiv_now(now).date()


def month_key_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def previous_month_key(month_key: str) -> str:
    year, month = (int(p) for p in month_key.split("-"))
    if month == 1:
        return f"{year - 1:04d}-12"
    return f"{year:04d}-{month - 1:02d}"


def next_reset(now: Optional[datetime] = None) -> Tuple[datetime, int]:
    """Next 00:00 Kyiv (DST-aware) as an aware UTC datetime, and the seconds left until it."""
    local = kyiv_now(now)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=KYIV_TZ)
    reset_utc = midnight.astimezone(timezone.utc)
    seconds = max(0, int((reset_utc - local.astimezone(timezone.utc)).total_seconds()))
    return reset_utc, seconds


def days_left_in_month(today: date) -> int:
    """Days from today to the end of the month, today included."""
    first_next = date(today.year + (today.month == 12), today.month % 12 + 1, 1)
    return (first_next - today).days


def calendar_key(user_id: int, month_key: str, slot: int) -> str:
    return f"{CALENDAR_KEY_PREFIX}:u:{user_id}:m:{month_key}:s:{slot}"


# ---------------------------------------------------------------------------
# Hooks and helpers
# ---------------------------------------------------------------------------

async def item_info(db: AsyncSession, item_ids: Iterable[Optional[int]]) -> Dict[int, Dict[str, Any]]:
    """Name / image / rarity of items (inventory-service table `items`, read via shared DB)."""
    ids = sorted({int(i) for i in item_ids if i})
    if not ids:
        return {}
    stmt = text(
        "SELECT id, name, image, item_rarity, item_type FROM items WHERE id IN :ids"
    ).bindparams(bindparam("ids", expanding=True))
    rows = (await db.execute(stmt, {"ids": ids})).fetchall()
    return {int(r[0]): {"name": r[1], "image": r[2], "rarity": r[3], "type": r[4]} for r in rows}


def _item_fields(info: Dict[int, Dict[str, Any]], item_id: Optional[int]) -> Dict[str, Any]:
    data = info.get(int(item_id)) if item_id else None
    return {
        "item_name": data["name"] if data else None,
        "item_image": data["image"] if data else None,
        "item_rarity": data["rarity"] if data else None,
        "item_type": data["type"] if data else None,
    }


async def ensure_items_exist(db: AsyncSession, item_ids: Iterable[Optional[int]]) -> None:
    wanted = {int(i) for i in item_ids if i}
    if not wanted:
        return
    found = set((await item_info(db, wanted)).keys())
    missing = sorted(wanted - found)
    if missing:
        raise ActivityError(400, f"Предмет не найден: {', '.join(str(m) for m in missing)}")


async def _deliver_row(db: AsyncSession, row: Any, base_key: str) -> bool:
    """Deliver a pending claim row (item and/or marks) to its stored character. Idempotent per key."""
    row.attempts = int(row.attempts or 0) + 1
    try:
        if row.item_id and int(row.quantity or 0) > 0:
            await crud._deliver_item(
                row.character_id, row.item_id, int(row.quantity), operation_key=f"{base_key}:item",
            )
        if int(row.marks or 0) > 0:
            await crud._deliver_gold_xp(
                row.character_id, xp=0, gold=int(row.marks), idempotency_key=f"{base_key}:marks",
            )
    except Exception as exc:  # noqa: BLE001 — any delivery failure leaves the row pending for a retry
        logger.error("Activity reward %s delivery failed: %s", base_key, exc)
        row.last_error = str(exc)[:255]
        await db.commit()
        return False
    row.status = STATUS_GRANTED
    row.granted_at = datetime.utcnow()
    row.last_error = None
    await db.commit()
    return True


def _reward_out(row: Any, info: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    kind = getattr(row, "kind", None) or (KIND_ITEM if row.item_id else KIND_MARKS)
    return {
        "kind": kind,
        "item_id": row.item_id,
        "quantity": int(row.quantity or 0),
        "marks": int(row.marks or 0),
        **_item_fields(info, row.item_id),
    }


def _reset_fields(now: Optional[datetime]) -> Dict[str, Any]:
    reset_at, seconds = next_reset(now)
    return {"next_reset_at": reset_at.isoformat(), "seconds_until_reset": seconds}


async def _require_character(db: AsyncSession, user: Any) -> Dict[str, Any]:
    char = await crud.get_active_character(db, user)
    if not char:
        raise ActivityError(400, MSG_NO_CHARACTER)
    return char


async def _character_name(db: AsyncSession, character_id: int) -> Optional[str]:
    row = (await db.execute(
        text("SELECT name FROM characters WHERE id = :cid"), {"cid": character_id},
    )).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# «Карты Таро»: six distinct arcana per account per Kyiv day, the player picks one
# ---------------------------------------------------------------------------

def sample_without_replacement(cards: Sequence[Any], k: int, rng: random.Random = _rng) -> List[Any]:
    """Weighted sampling of `k` DISTINCT cards (successive weighted draws, each drawn card removed).

    Cards with weight <= 0 are never drawn; fewer than `k` positive-weight cards -> 409.
    """
    pool = [c for c in cards if (c.weight or 0) > 0]
    if len(pool) < k:
        raise ActivityError(409, MSG_TAROT_NOT_CONFIGURED)
    chosen: List[Any] = []
    for _ in range(k):
        pick = rng.choices(range(len(pool)), weights=[c.weight for c in pool], k=1)[0]
        chosen.append(pool.pop(pick))
    return chosen


def tarot_key(user_id: int, day: date) -> str:
    return f"{TAROT_KEY_PREFIX}:u:{user_id}:d:{day.isoformat()}"


def roman(n: int) -> str:
    return ROMAN_NUMERALS[n] if 0 <= n < len(ROMAN_NUMERALS) else str(n)


async def _tarot_cards(db: AsyncSession) -> List[ActTarotCard]:
    return list((await db.execute(
        select(ActTarotCard).options(selectinload(ActTarotCard.rewards)).order_by(ActTarotCard.id)
    )).scalars().all())


def _eligible(cards: Sequence[ActTarotCard]) -> List[ActTarotCard]:
    """A card can be dealt when it has a positive weight and at least one reward."""
    return [c for c in cards if (c.weight or 0) > 0 and c.rewards]


async def _back_image(db: AsyncSession) -> Optional[str]:
    row = await db.get(ActTarotSettings, 1)
    return row.back_image_url if row else None


async def _get_draw(db: AsyncSession, user_id: int, day: date) -> Optional[ActTarotDraw]:
    return (await db.execute(
        select(ActTarotDraw).where(ActTarotDraw.user_id == user_id, ActTarotDraw.day_key == day)
    )).scalars().first()


async def _ensure_draw(db: AsyncSession, user_id: int, day: date) -> ActTarotDraw:
    """Today's six cards of the account: created on the first request of the day, then fixed."""
    row = await _get_draw(db, user_id, day)
    if row is not None:
        return row
    hand = sample_without_replacement(_eligible(await _tarot_cards(db)), TAROT_HAND)
    row = ActTarotDraw(
        user_id=user_id, day_key=day, card_ids=",".join(str(c.id) for c in hand),
        status=STATUS_DRAWN, xp_done=False, attempts=0,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        # Two tabs opened the page at once: keep the six the other request dealt.
        await db.rollback()
        row = await _get_draw(db, user_id, day)
        if row is None:
            raise ActivityError(409, MSG_IN_PROGRESS)
    return row


async def _picked_out(db: AsyncSession, row: ActTarotDraw) -> Dict[str, Any]:
    """The picked card and what it gave. Never includes the other five."""
    card = await db.get(ActTarotCard, row.picked_card_id)
    rewards = json.loads(row.rewards_json or "[]")
    info = await item_info(db, [r.get("item_id") for r in rewards])
    return {
        "position": row.picked_position,
        "card_id": row.picked_card_id,
        "numeral": roman(int(row.picked_card_id)),
        "name": card.name if card else None,
        "image_url": card.image_url if card else None,
        "rewards": [{"kind": r["kind"], "item_id": r.get("item_id"), "amount": int(r["amount"]),
                     **_item_fields(info, r.get("item_id"))} for r in rewards],
        "character_id": row.character_id,
        "character_name": await _character_name(db, row.character_id) if row.character_id else None,
        "pending": row.status == STATUS_PENDING,
    }


async def _deliver_tarot(db: AsyncSession, row: ActTarotDraw) -> bool:
    """Deliver a picked card's reward set. Exactly-once per line:
    item -> inventory `operation_key`; marks -> ledger `idempotency_key`; donate coins -> user-service
    ledger `idempotency_key`; active XP -> a direct shared-DB UPDATE written in the same transaction as
    `xp_done=True` (the established pattern of locations-service for XP)."""
    base = tarot_key(row.user_id, row.day_key)
    rewards = json.loads(row.rewards_json or "[]")
    row.attempts = int(row.attempts or 0) + 1
    try:
        for i, r in enumerate(rewards):
            key = f"{base}:r:{i}:{r['kind']}"
            amount = int(r["amount"])
            if r["kind"] == KIND_ITEM:
                await crud._deliver_item(row.character_id, int(r["item_id"]), amount, operation_key=key)
            elif r["kind"] == KIND_MARKS:
                await crud._deliver_gold_xp(row.character_id, xp=0, gold=amount, idempotency_key=key)
            elif r["kind"] == KIND_DONATE_COINS:
                await crud._deliver_donate_coins(row.user_id, amount, key, reason=TAROT_DONATE_REASON)
    except Exception as exc:  # noqa: BLE001 — the row stays pending for a retry with the same keys
        logger.error("Tarot reward %s delivery failed: %s", base, exc)
        row.last_error = str(exc)[:255]
        await db.commit()
        return False

    xp_total = sum(int(r["amount"]) for r in rewards if r["kind"] == KIND_ACTIVE_XP)
    try:
        if xp_total > 0 and not row.xp_done:
            res = await db.execute(
                text("UPDATE character_attributes "
                     "SET active_experience = COALESCE(active_experience, 0) + :xp WHERE character_id = :cid"),
                {"xp": xp_total, "cid": row.character_id},
            )
            if not res.rowcount:
                raise RuntimeError("character attributes not found")
            row.xp_done = True
        row.status = STATUS_GRANTED
        row.granted_at = datetime.utcnow()
        row.last_error = None
        await db.commit()
    except Exception as exc:  # noqa: BLE001
        logger.error("Tarot active XP %s failed: %s", base, exc)
        await db.rollback()
        await db.refresh(row)
        row.attempts = int(row.attempts or 0) + 1
        row.last_error = str(exc)[:255]
        await db.commit()
        return False
    return True


async def retry_pending_draws(db: AsyncSession, user_id: int, skip_day: Optional[date] = None) -> None:
    rows = (await db.execute(
        select(ActTarotDraw).where(ActTarotDraw.user_id == user_id, ActTarotDraw.status == STATUS_PENDING)
    )).scalars().all()
    for row in rows:
        if skip_day is not None and row.day_key == skip_day:
            continue
        await _deliver_tarot(db, row)


async def tarot_status(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Today's table. Before the pick: only the number of face-down positions and the card back."""
    today = day_key(now)
    char = await crud.get_active_character(db, user)
    row: Optional[ActTarotDraw] = None
    reason: Optional[str] = None
    try:
        row = await _ensure_draw(db, user.id, today)
    except ActivityError as exc:
        reason = exc.detail

    picked = await _picked_out(db, row) if row is not None and row.status != STATUS_DRAWN else None
    if reason is None:
        if row.status == STATUS_GRANTED:
            reason = MSG_TAROT_ALREADY
        elif not char:
            reason = MSG_NO_CHARACTER
    return {
        "configured": row is not None,
        "positions": TAROT_HAND if row is not None else 0,
        "back_image_url": await _back_image(db),
        "can_pick": reason is None,
        "reason": reason,
        "picked": picked,
        "day_key": today.isoformat(),
        "character_id": char["id"] if char else None,
        "character_name": char["name"] if char else None,
        **_reset_fields(now),
    }


async def tarot_pick(db: AsyncSession, user: Any, position: int, now: Optional[datetime] = None) -> Dict[str, Any]:
    today = day_key(now)
    char = await _require_character(db, user)
    await retry_pending_draws(db, user.id, skip_day=today)
    if position < 0 or position >= TAROT_HAND:
        raise ActivityError(400, MSG_BAD_POSITION)

    row = await _ensure_draw(db, user.id, today)
    retried = row.status != STATUS_DRAWN
    if row.status == STATUS_DRAWN:
        card_id = int(row.card_ids.split(",")[position])
        card = (await db.execute(
            select(ActTarotCard).options(selectinload(ActTarotCard.rewards)).where(ActTarotCard.id == card_id)
        )).scalars().first()
        snapshot = [{"kind": r.kind, "item_id": r.item_id, "amount": int(r.amount)}
                    for r in (card.rewards if card else [])]
        res = await db.execute(
            update(ActTarotDraw)
            .where(ActTarotDraw.id == row.id, ActTarotDraw.status == STATUS_DRAWN)
            .values(status=STATUS_PENDING, picked_position=position, picked_card_id=card_id,
                    character_id=char["id"], rewards_json=json.dumps(snapshot, ensure_ascii=False),
                    picked_at=datetime.utcnow())
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        if not res.rowcount:
            retried = True  # another tab picked first: deliver / show its card, never a second one
        await db.refresh(row)

    if row.status == STATUS_GRANTED:
        raise ActivityError(409, MSG_TAROT_ALREADY)
    if not await _deliver_tarot(db, row):
        raise ActivityError(502, MSG_DELIVERY_FAILED)
    return {"card": await _picked_out(db, row), "retried": retried, **_reset_fields(now)}


# -- tarot admin ---------------------------------------------------------------

def _card_admin_out(card: ActTarotCard, info: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "id": card.id,
        "numeral": roman(card.id),
        "name": card.name,
        "weight": card.weight,
        "image_url": card.image_url,
        "rewards": [{"kind": r.kind, "item_id": r.item_id, "amount": int(r.amount),
                     **_item_fields(info, r.item_id)} for r in card.rewards],
    }


async def admin_tarot(db: AsyncSession) -> Dict[str, Any]:
    cards = await _tarot_cards(db)
    info = await item_info(db, [r.item_id for c in cards for r in c.rewards])
    return {
        "back_image_url": await _back_image(db),
        "hand_size": TAROT_HAND,
        "eligible_count": len(_eligible(cards)),
        "cards": [_card_admin_out(c, info) for c in cards],
    }


async def update_tarot_card(db: AsyncSession, card_id: int, data: Any) -> Dict[str, Any]:
    card = (await db.execute(
        select(ActTarotCard).options(selectinload(ActTarotCard.rewards)).where(ActTarotCard.id == card_id)
    )).scalars().first()
    if not card:
        raise ActivityError(404, "Карта не найдена")
    await ensure_items_exist(db, [r.item_id for r in data.rewards if r.kind == KIND_ITEM])
    card.name = data.name
    card.weight = data.weight
    card.image_url = data.image_url
    card.rewards.clear()
    await db.flush()
    for i, r in enumerate(data.rewards):
        card.rewards.append(ActTarotReward(
            sort_order=i, kind=r.kind, item_id=r.item_id if r.kind == KIND_ITEM else None, amount=r.amount,
        ))
    await db.commit()
    db.expire_all()
    cards = await _tarot_cards(db)
    card = next(c for c in cards if c.id == card_id)
    return _card_admin_out(card, await item_info(db, [r.item_id for r in card.rewards]))


async def set_tarot_back(db: AsyncSession, image_url: Optional[str]) -> Dict[str, Any]:
    row = await db.get(ActTarotSettings, 1)
    if row is None:
        row = ActTarotSettings(id=1)
        db.add(row)
    row.back_image_url = image_url
    await db.commit()
    return {"back_image_url": row.back_image_url}


# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------

async def _month_slots(db: AsyncSession, month_key: str) -> List[ActCalendarSlot]:
    return list((await db.execute(
        select(ActCalendarSlot).where(ActCalendarSlot.month_key == month_key).order_by(ActCalendarSlot.slot)
    )).scalars().all())


async def _month_claims(db: AsyncSession, user_id: int, month_key: str) -> List[ActCalendarClaim]:
    return list((await db.execute(
        select(ActCalendarClaim)
        .where(ActCalendarClaim.user_id == user_id, ActCalendarClaim.month_key == month_key)
        .order_by(ActCalendarClaim.slot)
    )).scalars().all())


async def _claim_of_day(db: AsyncSession, user_id: int, day: date) -> Optional[ActCalendarClaim]:
    return (await db.execute(
        select(ActCalendarClaim).where(ActCalendarClaim.user_id == user_id, ActCalendarClaim.day_key == day)
    )).scalars().first()


async def retry_pending_claims(db: AsyncSession, user_id: int, skip_day: Optional[date] = None) -> None:
    rows = (await db.execute(
        select(ActCalendarClaim).where(
            ActCalendarClaim.user_id == user_id, ActCalendarClaim.status == STATUS_PENDING,
        )
    )).scalars().all()
    for row in rows:
        if skip_day is not None and row.day_key == skip_day:
            continue
        await _deliver_row(db, row, calendar_key(user_id, row.month_key, row.slot))


def _slot_out(slot: ActCalendarSlot, info: Dict[int, Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "slot": slot.slot,
        "item_id": slot.item_id,
        "quantity": int(slot.quantity or 0),
        "marks": int(slot.marks or 0),
        "is_milestone": bool(slot.is_milestone),
        **_item_fields(info, slot.item_id),
    }


async def _theme(db: AsyncSession, month_key: str) -> Optional[Dict[str, Any]]:
    row = await db.get(ActCalendarTheme, month_key)
    if row is None or not (row.title or row.flavor or row.image_url):
        return None
    return {"title": row.title, "flavor": row.flavor, "image_url": row.image_url}


async def calendar_status(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    today = day_key(now)
    month_key = month_key_of(today)
    char = await crud.get_active_character(db, user)
    slots = await _month_slots(db, month_key)
    claims = await _month_claims(db, user.id, month_key)
    info = await item_info(db, [s.item_id for s in slots])

    claimed = {c.slot: c for c in claims}
    today_claim = next((c for c in claims if c.day_key == today), None)
    claimed_count = len(claims)
    next_slot = claimed_count + 1 if claimed_count < CALENDAR_SLOTS else None
    slot_numbers = {s.slot for s in slots}

    reason: Optional[str] = None
    if today_claim and today_claim.status == STATUS_GRANTED:
        reason = MSG_ALREADY_CLAIMED
    elif today_claim is None and not slots:
        reason = MSG_NOT_CONFIGURED
    elif today_claim is None and next_slot is None:
        reason = MSG_MONTH_DONE
    elif today_claim is None and next_slot not in slot_numbers:
        reason = MSG_SLOT_NOT_CONFIGURED
    elif not char:
        reason = MSG_NO_CHARACTER

    out_slots = []
    for s in slots:
        if s.slot in claimed:
            state = "claimed" if claimed[s.slot].status == STATUS_GRANTED else "pending"
        elif s.slot == next_slot and today_claim is None:
            state = "available"
        else:
            state = "upcoming"
        out_slots.append({**_slot_out(s, info), "state": state})

    return {
        "month_key": month_key,
        "day_key": today.isoformat(),
        "configured": bool(slots),
        "theme": await _theme(db, month_key),
        "total_slots": CALENDAR_SLOTS,
        "slots": out_slots,
        "claimed_count": claimed_count,
        "next_slot": next_slot,
        "can_claim": reason is None,
        "reason": reason,
        "claimed_today": today_claim is not None and today_claim.status == STATUS_GRANTED,
        "days_left_in_month": days_left_in_month(today),
        "character_id": char["id"] if char else None,
        "character_name": char["name"] if char else None,
        **_reset_fields(now),
    }


async def claim(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    today = day_key(now)
    month_key = month_key_of(today)
    char = await _require_character(db, user)
    await retry_pending_claims(db, user.id, skip_day=today)

    row = await _claim_of_day(db, user.id, today)
    if row is None:
        slots = {s.slot: s for s in await _month_slots(db, month_key)}
        if not slots:
            raise ActivityError(404, MSG_NOT_CONFIGURED)
        claimed_count = (await db.execute(
            select(func.count(ActCalendarClaim.id)).where(
                ActCalendarClaim.user_id == user.id, ActCalendarClaim.month_key == month_key,
            )
        )).scalar() or 0
        if claimed_count >= CALENDAR_SLOTS:
            raise ActivityError(409, MSG_MONTH_DONE)
        slot = slots.get(claimed_count + 1)
        if slot is None:
            raise ActivityError(404, MSG_SLOT_NOT_CONFIGURED)
        row = ActCalendarClaim(
            user_id=user.id,
            month_key=month_key,
            slot=slot.slot,
            day_key=today,
            character_id=char["id"],
            item_id=slot.item_id,
            quantity=int(slot.quantity or 0) if slot.item_id else 0,
            marks=int(slot.marks or 0),
            status=STATUS_PENDING,
            attempts=0,
        )
        db.add(row)
        try:
            await db.commit()
        except IntegrityError:
            await db.rollback()
            row = await _claim_of_day(db, user.id, today)
            if row is None:
                raise ActivityError(409, MSG_IN_PROGRESS)

    if row.status == STATUS_GRANTED:
        raise ActivityError(409, MSG_ALREADY_CLAIMED)

    if not await _deliver_row(db, row, calendar_key(user.id, row.month_key, row.slot)):
        raise ActivityError(502, MSG_DELIVERY_FAILED)

    info = await item_info(db, [row.item_id])
    claimed_count = (await db.execute(
        select(func.count(ActCalendarClaim.id)).where(
            ActCalendarClaim.user_id == user.id, ActCalendarClaim.month_key == row.month_key,
        )
    )).scalar() or 0
    return {
        "slot": row.slot,
        "month_key": row.month_key,
        "reward": _reward_out(row, info),
        "claimed_count": int(claimed_count),
        "character_id": row.character_id,
        "character_name": await _character_name(db, row.character_id),
        **_reset_fields(now),
    }


# -- calendar admin -----------------------------------------------------------

async def admin_calendar(db: AsyncSession, month_key: str) -> Dict[str, Any]:
    slots = await _month_slots(db, month_key)
    info = await item_info(db, [s.item_id for s in slots])
    return {
        "month_key": month_key,
        "previous_month_key": previous_month_key(month_key),
        "slots": [_slot_out(s, info) for s in slots],
        "theme": await _theme(db, month_key),
    }


async def put_calendar(db: AsyncSession, month_key: str, slots: Sequence[Any]) -> Dict[str, Any]:
    await ensure_items_exist(db, [s.item_id for s in slots])
    await db.execute(delete(ActCalendarSlot).where(ActCalendarSlot.month_key == month_key))
    for s in slots:
        db.add(ActCalendarSlot(
            month_key=month_key,
            slot=s.slot,
            item_id=s.item_id,
            quantity=s.quantity if s.item_id else 0,
            marks=s.marks,
            is_milestone=bool(s.is_milestone),
        ))
    await db.commit()
    return await admin_calendar(db, month_key)


async def copy_previous_calendar(db: AsyncSession, month_key: str) -> Dict[str, Any]:
    prev = await _month_slots(db, previous_month_key(month_key))
    if not prev:
        raise ActivityError(404, "В прошлом месяце календарь не настроен — копировать нечего")
    await db.execute(delete(ActCalendarSlot).where(ActCalendarSlot.month_key == month_key))
    for s in prev:
        db.add(ActCalendarSlot(
            month_key=month_key, slot=s.slot, item_id=s.item_id, quantity=s.quantity, marks=s.marks,
            is_milestone=bool(s.is_milestone),
        ))
    await db.commit()
    return await admin_calendar(db, month_key)


async def put_calendar_theme(db: AsyncSession, month_key: str, data: Any) -> Dict[str, Any]:
    """Set (or, with everything empty, remove) the month's theme. Not copied by «copy previous month»."""
    row = await db.get(ActCalendarTheme, month_key)
    if not (data.title or data.flavor or data.image_url):
        if row is not None:
            await db.delete(row)
            await db.commit()
        return {"month_key": month_key, "theme": None}
    if row is None:
        row = ActCalendarTheme(month_key=month_key)
        db.add(row)
    row.title, row.flavor, row.image_url = data.title, data.flavor, data.image_url
    await db.commit()
    return {"month_key": month_key, "theme": await _theme(db, month_key)}


# ---------------------------------------------------------------------------
# Home hints: is today's calendar gift / Tarot pick still waiting?
# ---------------------------------------------------------------------------

NO_HINTS = {"calendar_available": False, "tarot_available": False, "battle_pass_claimable": False}


async def battle_pass_claimable(db: AsyncSession, user_id: int) -> bool:
    """True when the current season has something to take right now: a reached level's reward on an available
    track that is not yet claimed, or (while the season is active) a mission of an open week whose progress has
    reached the target but which is not completed yet. Read-only: never enrols the player."""
    season = await crud.get_current_season(db)
    if not season:
        return False
    status = crud.compute_season_status(season)
    if status == "ended":
        return False
    progress = (await db.execute(select(BpUserProgress).where(
        BpUserProgress.user_id == user_id, BpUserProgress.season_id == season.id,
    ))).scalars().first()
    if progress is None:
        return False

    tracks = ["free", "premium"] if progress.is_premium else ["free"]
    claimed = select(BpUserReward.id).where(
        BpUserReward.user_id == user_id,
        BpUserReward.level_id == BpLevel.id,
        BpUserReward.track == BpReward.track,
    ).exists()
    open_reward = (await db.execute(
        select(BpReward.id).join(BpLevel, BpReward.level_id == BpLevel.id).where(
            BpLevel.season_id == season.id,
            BpLevel.level_number <= progress.current_level,
            BpReward.track.in_(tracks),
            ~claimed,
        ).limit(1)
    )).first()
    if open_reward:
        return True

    if status != "active":
        return False
    for mission in await crud.get_season_missions(db, season.id, crud.compute_current_week(season)):
        record = await crud.get_user_mission_progress_record(db, user_id, mission.id)
        if record and record.completed_at is not None:
            continue
        if await crud.compute_mission_progress(db, user_id, season, mission) >= mission.target_count:
            return True
    return False


async def daily_hints(db: AsyncSession, user: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Three booleans for the /home hero (one call). Read-only: never deals the Tarot six, never enrols in the
    battle pass. Each part fails safe to False (logged) so one broken source does not hide the others."""
    today = day_key(now)
    char = await crud.get_active_character(db, user)
    if not char:
        return dict(NO_HINTS)
    out = dict(NO_HINTS)
    try:
        out["calendar_available"] = bool((await calendar_status(db, user, now))["can_claim"])
    except Exception as exc:  # noqa: BLE001 — a decorative hint
        logger.warning("daily hints: calendar failed: %s", exc)
    try:
        draw = await _get_draw(db, user.id, today)
        if draw is not None:
            out["tarot_available"] = draw.status != STATUS_GRANTED
        else:
            out["tarot_available"] = len(_eligible(await _tarot_cards(db))) >= TAROT_HAND
    except Exception as exc:  # noqa: BLE001
        logger.warning("daily hints: tarot failed: %s", exc)
    try:
        out["battle_pass_claimable"] = await battle_pass_claimable(db, user.id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("daily hints: battle pass failed: %s", exc)
    return out
