"""FEAT-231 — site notifications for the staff about world events.

What is alerted: the chronicle rows (``world_events``) ``world_quest_closed`` (a winner's turn-in or «дело сделано
другими» — ``target_gone``) and ``unique_mob_killed``. An admin reset writes ``world_quest_reset`` /
``unique_mob_reset`` — never alerted.

Exactly one alert per event: ``world_events.staff_notified_at`` is the claim — ``UPDATE … SET staff_notified_at = now
WHERE id = :id AND staff_notified_at IS NULL``; only the caller that changed the row publishes (at most once; a lost
publish is logged, never repeated). ``notify_pending`` runs right after the winner's commit, after the unique-mob sync
and in every quest sweep pass (a lost call is caught up). It always works in its OWN session, so it never rolls back
the caller's request session. Events older than ``STALE_AFTER`` are claimed without sending (migration 077 stamped
the whole old chronicle).

Recipients (``staff_recipients``): users whose role level is at least the moderator level (admins, moderators; the
legacy ``users.role`` string too). The region of the event is passed through on purpose — the future «ГМы края»
module adds its resolver there (``RECIPIENT_RESOLVERS``) without touching the callers. If the recipients cannot be
read the event stays pending (retried by the sweep).

Publishing: one ``general_notifications`` payload per user (``rabbitmq_publisher``), category ``system`` (mandatory,
never muted), ``ws_type`` ``world_admin_alert`` with ``{region_id, quest_id, mob_template_id}`` — the bell links to
the region quest page.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Dict, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

import quest_failure
import quest_world
import rabbitmq_publisher
import region_quests as rq

logger = logging.getLogger(__name__)

ALERT_EVENT_TYPES = (quest_world.EVENT_QUEST_CLOSED, quest_world.EVENT_MOB_KILLED)
STALE_AFTER = timedelta(hours=24)
BATCH_LIMIT = 50
STAFF_MIN_LEVEL = 50                       # roles.level of a moderator (admin = 100)
STAFF_LEGACY_ROLES = ("admin", "moderator")
CATEGORY = "system"
WS_TYPE = "world_admin_alert"
NO_REGION = "Без края"
MESSAGE_MAX = 500

MSG_CLOSED = "{region}: закрыто «{quest}»{ending}, победитель — {winner}"
MSG_CLOSED_TARGET_GONE = "{region}: закрыто «{quest}» — цель убита другими{killer}"
MSG_NO_CONTINUATION = ". Продолжения нет"
MSG_MOB_KILLED = "{region}: убит уникальный «{mob}»{killer}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ------------------------------------------------------------------------------------------- recipients

async def _staff_users(session: AsyncSession, region_id: Optional[int]) -> List[int]:
    """Admins and moderators (role level >= moderator, or the legacy role string). `region_id` is unused today."""
    rows = (await session.execute(text(
        "SELECT u.id FROM users u LEFT JOIN roles r ON r.id = u.role_id "
        "WHERE r.level >= :lvl OR (u.role_id IS NULL AND u.role IN ('admin', 'moderator')) ORDER BY u.id"),
        {"lvl": STAFF_MIN_LEVEL})).fetchall()
    return [int(r[0]) for r in rows]


# The seam for «ГМы края»: every resolver gets (session, region_id) and returns user ids; the union is notified.
RECIPIENT_RESOLVERS: List[Callable[[AsyncSession, Optional[int]], Awaitable[List[int]]]] = [_staff_users]


async def staff_recipients(session: AsyncSession, region_id: Optional[int]) -> List[int]:
    out: List[int] = []
    for resolver in RECIPIENT_RESOLVERS:
        for uid in await resolver(session, region_id):
            if uid not in out:
                out.append(uid)
    return out


# --------------------------------------------------------------------------------------------- messages

async def _event_region(session: AsyncSession, quest_id: Optional[int], location_id: Optional[int]):
    """(region_id, region name, snapshot) of an event: the quest's region (FEAT-231 mapping) or the death location's."""
    snap = await rq.load_snapshot(session, [quest_id] if quest_id is not None else [])
    region_id = None
    if quest_id is not None and int(quest_id) in snap.quests:
        region_id = rq.anchor_region(snap, snap.quests[int(quest_id)])[0]
    elif location_id is not None:
        region_id = snap.location_region(location_id)
    return region_id, snap.region_name(region_id) or NO_REGION, snap


async def build_message(session: AsyncSession, event: dict) -> Dict:
    """{message, region_id, quest_id, mob_template_id} of one chronicle row."""
    import quest_attention  # lazy: quest_attention -> region_quests (no cycle, but keeps startup light)
    region_id, region_name, snap = await _event_region(session, event["quest_id"], event["location_id"])
    if event["event_type"] == quest_world.EVENT_MOB_KILLED:
        killer = f" — {event['character_name']}" if event.get("character_name") else ""
        message = MSG_MOB_KILLED.format(region=region_name, mob=event.get("mob_name") or "?", killer=killer)
    else:
        title = event.get("quest_title") or (snap.quests[event["quest_id"]].title
                                             if event.get("quest_id") in snap.quests else "?")
        if event.get("closed_by") == quest_world.CLOSED_BY_TARGET_GONE:
            killer = f" ({event['character_name']})" if event.get("character_name") else ""
            message = MSG_CLOSED_TARGET_GONE.format(region=region_name, quest=title, killer=killer)
        else:
            ending = f" ({event['ending_title']})" if event.get("ending_title") else ""
            message = MSG_CLOSED.format(region=region_name, quest=title, ending=ending,
                                        winner=event.get("character_name") or "неизвестен")
        if event.get("quest_id") is not None:
            full = await rq.load_snapshot(session)
            refs = await quest_attention.load_references(session, full)
            if not quest_attention.has_continuation(refs, event["quest_id"]):
                message += MSG_NO_CONTINUATION
    return {"message": message[:MESSAGE_MAX], "region_id": region_id, "quest_id": event.get("quest_id"),
            "mob_template_id": event.get("mob_template_id")}


# ----------------------------------------------------------------------------------------------- publish

async def _publish(user_ids: List[int], alert: Dict) -> None:
    ws_data = {"region_id": alert["region_id"], "quest_id": alert["quest_id"],
               "mob_template_id": alert["mob_template_id"]}
    for uid in user_ids:
        try:
            await rabbitmq_publisher.publish_notification(uid, alert["message"], category=CATEGORY, ws_type=WS_TYPE,
                                                          ws_data=dict(ws_data))
        except Exception:
            logger.exception("World alert to user %s could not be published", uid)


async def _pending(session: AsyncSession, limit: int) -> List[dict]:
    placeholders, params = quest_world._in("at", list(ALERT_EVENT_TYPES))
    rows = (await session.execute(text(
        f"SELECT id, event_type, quest_id, quest_title, mob_template_id, mob_name, character_name, ending_title, "
        f"location_id, closed_by, created_at FROM world_events WHERE staff_notified_at IS NULL "
        f"AND event_type IN ({placeholders}) ORDER BY id LIMIT :lim"), {**params, "lim": int(limit)})).fetchall()
    return [{"id": int(r[0]), "event_type": r[1], "quest_id": int(r[2]) if r[2] is not None else None,
             "quest_title": r[3], "mob_template_id": int(r[4]) if r[4] is not None else None, "mob_name": r[5],
             "character_name": r[6], "ending_title": r[7], "location_id": int(r[8]) if r[8] is not None else None,
             "closed_by": r[9], "created_at": quest_failure._as_datetime(r[10])} for r in rows]


async def _claim(session: AsyncSession, event_id: int, now: datetime) -> bool:
    result = await session.execute(
        text("UPDATE world_events SET staff_notified_at = :now WHERE id = :id AND staff_notified_at IS NULL"),
        {"now": now, "id": int(event_id)})
    await session.commit()
    return result.rowcount == 1


async def notify_pending(session_factory, now: Optional[datetime] = None, limit: int = BATCH_LIMIT) -> int:
    """Alert the staff about every pending chronicle row (oldest first). Returns how many events were sent.
    Never raises (logged): a failure leaves the event pending for the next sweep pass."""
    now = now or _utcnow()
    sent = 0
    try:
        async with session_factory() as session:
            events = await _pending(session, limit)
            for event in events:
                if event["created_at"] is not None and event["created_at"] < now - STALE_AFTER:
                    await _claim(session, event["id"], now)  # history — never alerted
                    continue
                try:
                    alert = await build_message(session, event)
                    recipients = await staff_recipients(session, alert["region_id"])
                except Exception:
                    logger.exception("World alert for event %s postponed (recipients / message)", event["id"])
                    await session.rollback()
                    continue
                if not await _claim(session, event["id"], now):
                    continue  # somebody else sent it
                if recipients:
                    await _publish(recipients, alert)
                sent += 1
    except Exception:
        logger.exception("World alerts pass failed")
    return sent


def factory_of(session: AsyncSession):
    """A sessionmaker on the engine of `session` (a fresh session — the caller's one is never rolled back)."""
    bind = session.bind
    if bind is None:
        raise RuntimeError("session has no bind")
    return sessionmaker(bind, class_=AsyncSession, expire_on_commit=False)


async def notify_after(session: AsyncSession) -> int:
    """After a commit that may have written chronicle rows (turn-in close, unique-mob sync). Never raises."""
    try:
        factory = factory_of(session)
    except Exception:
        logger.debug("World alerts skipped: no engine on the session")
        return 0
    return await notify_pending(factory)


async def sweep_step(session_factory=None, now: Optional[datetime] = None) -> int:
    """Quest sweep step: the alerts a lost call left pending."""
    if session_factory is None:
        from database import async_session as session_factory
    return await notify_pending(session_factory, now=now)
