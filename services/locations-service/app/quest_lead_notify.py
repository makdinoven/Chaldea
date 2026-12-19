"""FEAT-249 — the account notification «В записной книжке новая запись», batched per character.

A lead write (new record, heard -> knows, «где взять» learned, «рано» -> takeable, missed by a world close) calls
``schedule([character_id])``. The first call of a character opens a window of ``NOTIFY_WINDOW_S``; at its end ONE
notification counts what changed in that window — read from the stamps (``quest_leads.changed_at`` /
``change_kind``), so a write that was rolled back tells nothing and many writes make one message («3 новые
записи»). Taking a quest writes no stamp, so it never notifies.

Best effort and non-blocking: ``schedule`` only creates a task; the send runs in its own session, every error is
logged and swallowed. The windows live in this process (single uvicorn worker); a restart loses an open window —
the notebook itself still shows the records as unread.

Delivery: notification-service category «Зацепки» (``leads``, the player may mute it), ws type ``quest_update`` with
``kind: 'leads'`` (an open journal refreshes; a click opens the «Зацепки» tab).
"""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Dict, Iterable, Optional, Set

from sqlalchemy import text

import crud
import rabbitmq_publisher
from database import async_session

logger = logging.getLogger(__name__)

LEADS_NOTIFY_CATEGORY = "leads"   # notification-service «Зацепки»
LEADS_WS_TYPE = "quest_update"    # the journal's push (the frontend routes kind 'leads' to the «Зацепки» tab)
LEADS_WS_KIND = "leads"
NOTIFY_WINDOW_S = 60.0            # one notification per character per minute at most
WINDOW_SLACK_S = 5                # a write stamped just before its `schedule` call still counts

KIND_NEW = "new"

_windows: Dict[int, datetime] = {}     # character_id -> the window's «since»
_last_sent: Dict[int, datetime] = {}   # character_id -> the end of the last counted window (no double count)
_tasks: Set[asyncio.Task] = set()


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Russian plural: 1 запись, 2 записи, 5 записей (11–14 -> many)."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def message_text(new_count: int, updated_count: int) -> Optional[str]:
    """«В записной книжке новая запись» / «… 3 новые записи» / «… обновилась запись» / «… 2 новые записи и
    1 обновление»; None when nothing changed."""
    parts = []
    if new_count == 1 and not updated_count:
        return "В записной книжке новая запись"
    if updated_count == 1 and not new_count:
        return "В записной книжке обновилась запись"
    if new_count:
        parts.append(f"{new_count} {_plural(new_count, 'новая запись', 'новые записи', 'новых записей')}")
    if updated_count:
        parts.append(f"{updated_count} {_plural(updated_count, 'обновление', 'обновления', 'обновлений')}")
    return f"В записной книжке {' и '.join(parts)}" if parts else None


def schedule(character_ids: Iterable[int]) -> None:
    """Open a window for each character that has none (non-blocking; outside a running loop -> nothing)."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    now = crud._utcnow()
    for cid in {int(c) for c in character_ids if c is not None}:
        if cid in _windows:
            continue  # a window is open: its send counts this change too
        since = now - timedelta(seconds=WINDOW_SLACK_S)
        last = _last_sent.get(cid)
        _windows[cid] = max(since, last) if last else since
        task = loop.create_task(_fire(cid))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)


async def _fire(character_id: int) -> None:
    try:
        await asyncio.sleep(NOTIFY_WINDOW_S)
    except asyncio.CancelledError:
        _windows.pop(character_id, None)
        return
    since = _windows.pop(character_id, None)
    if since is None:
        return
    until = crud._utcnow()
    _last_sent[character_id] = until
    try:
        await send(character_id, since)
    except Exception as exc:
        logger.warning("Уведомление о зацепках не отправлено (character %s): %s", character_id, exc)


async def send(character_id: int, since: datetime) -> Optional[str]:
    """Count the character's changes stamped since `since` and publish one notification. Returns the message."""
    async with async_session() as session:
        owner = (await session.execute(
            text("SELECT user_id, is_npc FROM characters WHERE id = :c"), {"c": int(character_id)})).first()
        if owner is None or owner[0] is None or owner[1]:
            return None
        rows = (await session.execute(text(
            "SELECT change_kind, COUNT(*) FROM quest_leads WHERE character_id = :c AND changed_at >= :since "
            "AND change_kind IS NOT NULL AND hidden_at IS NULL GROUP BY change_kind"),
            {"c": int(character_id), "since": since})).fetchall()
    counts = {r[0]: int(r[1]) for r in rows}
    new_count = counts.pop(KIND_NEW, 0)
    message = message_text(new_count, sum(counts.values()))
    if message is None:
        return None
    await rabbitmq_publisher.publish_notification(
        int(owner[0]), message, category=LEADS_NOTIFY_CATEGORY, ws_type=LEADS_WS_TYPE,
        ws_data={"character_id": int(character_id), "kind": LEADS_WS_KIND,
                 "new": new_count, "updated": sum(counts.values())})
    return message


def reset() -> None:
    """Tests: forget the windows (open tasks are cancelled)."""
    for task in list(_tasks):
        task.cancel()
    _tasks.clear()
    _windows.clear()
    _last_sent.clear()
