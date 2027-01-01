"""FEAT-277: limited copies — what locations-service does when inventory-service refuses a NEW copy.

inventory-service answers a gated grant (`check_copies: true`) of a limited item at its limit with
409 `{"code": "copies_exhausted", "item_id", "item_name", "price", ...}`. A quest reward or an NPC gift then pays
marks instead: `price × COPIES_COMPENSATION_MULTIPLIER × quantity` (ledger, the caller's usual treasury and op type,
own idempotency key — a retried delivery never pays twice) and tells the player
«Этот предмет уже разошёлся по миру — вместо него вы получили N марок».
"""
import logging
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

COPIES_EXHAUSTED_CODE = "copies_exhausted"
COPIES_COMPENSATION_MULTIPLIER = 2
# quest_reward_grants.status of a reward replaced by marks (VARCHAR(20): no migration; not an open status)
REWARD_GRANT_COMPENSATED = "compensated"
MSG_COPIES_GONE = "Этот предмет уже разошёлся по миру"
MSG_NOTHING_INSTEAD = f"{MSG_COPIES_GONE} — получить его больше нельзя"
# ledger idempotency keys are at most 128 chars
IDEMPOTENCY_KEY_MAX = 128
NOTIFY_CATEGORY = "progress"


def exhausted_info(resp) -> Optional[dict]:
    """The 409 body of a `copies_exhausted` refusal, else None."""
    if getattr(resp, "status_code", None) != 409:
        return None
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 — not JSON: not ours
        return None
    if isinstance(body, dict) and body.get("code") == COPIES_EXHAUSTED_CODE:
        return body
    return None


def compensation_amount(info: dict, quantity: int) -> int:
    try:
        price = max(0, int(info.get("price") or 0))
    except (TypeError, ValueError):
        price = 0
    return price * COPIES_COMPENSATION_MULTIPLIER * max(1, int(quantity or 1))


def compensation_key(base: str) -> str:
    return f"copies:{base}"[:IDEMPOTENCY_KEY_MAX]


async def compensate(session: AsyncSession, character_id: int, info: dict, quantity: int, *, op_type: str,
                     location_id: Optional[int], idempotency_key: str, metadata: Optional[dict] = None) -> str:
    """Pay the compensation (no commit) and return the player's notice. A replay of the same key pays nothing
    again (DuplicateOperation swallowed: the first delivery already paid)."""
    import crud
    import econ_ledger
    amount = compensation_amount(info, quantity)
    if amount <= 0:
        return MSG_NOTHING_INSTEAD
    meta = {"reason": "copies_exhausted", "item_id": info.get("item_id"), "quantity": int(quantity)}
    meta.update(metadata or {})
    try:
        await crud.pay_character(session, character_id, amount, op_type=op_type, location_id=location_id,
                                 metadata=meta, idempotency_key=compensation_key(idempotency_key))
    except econ_ledger.DuplicateOperation:
        pass
    return f"{MSG_COPIES_GONE} — вместо него вы получили {await crud.format_gold(session, amount)}"


async def notify(session: AsyncSession, character_id: int, message: str) -> None:
    """Personal notification to the character's player (never raises)."""
    try:
        import quest_notify
        import rabbitmq_publisher
        users = await quest_notify._user_ids(session, [character_id])
        user_id = users.get(int(character_id))
        if user_id:
            await rabbitmq_publisher.publish_notification(user_id, message, category=NOTIFY_CATEGORY)
    except Exception as exc:  # noqa: BLE001 — the marks are paid; only the notice is lost
        logger.warning("FEAT-277: copies notice for character %s not sent: %s", character_id, exc)


def savepoint(session: AsyncSession):
    """The compensation runs inside a SAVEPOINT (the ledger's own helper): a failed payment is undone without a full
    rollback, which would expire every ORM object the caller still reads (MissingGreenlet on async sessions)."""
    import econ_ledger
    return econ_ledger._savepoint(session)
