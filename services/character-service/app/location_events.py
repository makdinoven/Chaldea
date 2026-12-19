"""
FEAT-218 R10 — one choke point for "a player arrived in a location" (quest objective ``visit_location``).

Every write of ``characters.current_location_id`` lives in character-service (locations-service moves go through
``PUT /characters/internal/{id}/update_location``), so the hook sits on the ORM layer here:

* an attribute ``set`` listener on ``Character.current_location_id`` records, per session, the **first** old value
  and the **final** new value of every player (NPCs, mobs and guards are skipped). "Moved and moved back" in one
  transaction — or a guard sending you straight to jail — reports only the final, actually different location;
* raw-SQL writers that bypass the ORM call :func:`note_arrivals` (``caravan_escort_crud.move_escorts``);
* ``after_commit`` hands the arrivals to a small thread pool that POSTs one batch to locations-service
  ``POST /locations/quests/internal/auto-progress/batch`` (``visit_location``, ``target_id = location``);
* a rollback of the root transaction (or a session closed without commit) drops them.

The hook must never break or slow a move: every listener body swallows (and logs) its own errors, the HTTP call
runs on a background thread with a short timeout, and a failed post is only logged (a lost visit is the worst case).

Known limit: arrivals recorded inside a SAVEPOINT that is rolled back while the outer transaction commits are still
reported. No location write in this service runs inside a savepoint (they are all plain reads), so this is accepted.

FEAT-219: the same after-commit plumbing carries other quest events. :func:`note_quest_event` queues a ready event
(``escort_caravan`` from ``caravan_escort_crud.reward_one``, ``deliver_cargo`` from ``sea_cargo.charge_freight``) on
the session; the commit sends arrivals **and** queued events in one batch (chunks of 500), a rollback drops both. These
events carry a stable per-event ``source_key`` (see :func:`stamp`), so a replayed pass is a no-op in locations-service.

FEAT-250: the same commit also reports the moves to the movement feed («Кто приходил и уходил»): one
``{character_id, from_location_id, to_location_id, kind, announced}`` per player whose location really changed, POSTed
to ``POST /locations/internal/movements/batch``. Move sites tag the kind with :func:`tag_move` (``walk``, ``teleport``,
``jail``, ``flee``, ``eject``, ``ashore``; untagged → ``appear``). A move can also carry a *hide reason*; whether a
reason keeps the move out of the feed (and out of the favourites notice) is decided in ONE place,
:data:`FEED_HIDDEN_REASONS` — today a slip past the guards (FEAT-203) and caravan escorts (they ride inside the wagon,
FEAT-212). A future stealth mode only needs a new reason here and a ``tag_move(..., hidden_reason=…)`` at its site.

Tests: ``tests/conftest.py`` replaces :data:`_dispatch` and :data:`_dispatch_moves` with recorders (no HTTP from the
test suite).
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

import httpx
from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

import auth_http
import models
from config import settings

logger = logging.getLogger("character-service.location_events")

# session.info key: {character_id: (first_old_location_id, final_location_id)}
SESSION_KEY = "feat218_quest_arrivals"
# session.info key: [event dict, ...] queued by note_quest_event (FEAT-219)
QUEST_EVENTS_KEY = "feat219_quest_events"
# session.info key: {character_id: {"kind": str | None, "hidden": set of reasons, "announced": bool}} (FEAT-250)
MOVES_TAG_KEY = "feat250_move_tags"

# FEAT-250 move kinds (locations-service movement_text.KINDS; anything else is stored as "appear")
KIND_WALK = "walk"
KIND_TELEPORT = "teleport"
KIND_JAIL = "jail"
KIND_FLEE = "flee"
KIND_EJECT = "eject"
KIND_ASHORE = "ashore"
KIND_APPEAR = "appear"

# FEAT-250 hide reasons — facts recorded at the move sites ...
HIDE_SLIPPED_PAST_GUARDS = "slipped_past_guards"   # FEAT-203: a wanted character the guards did not notice
HIDE_CARAVAN_ESCORT = "caravan_escort"             # FEAT-212: an escort rides inside the wagon (masked publicly)
# ... and THE policy: which of them keep a move out of the movement feed and the favourites notice.
# (Owner, 19.12: temporary — a real stealth mode will be proposed later; change it here.)
FEED_HIDDEN_REASONS = frozenset({HIDE_SLIPPED_PAST_GUARDS, HIDE_CARAVAN_ESCORT})

MOVES_PATH = "/locations/internal/movements/batch"

EVENT_TYPE = "visit_location"
BATCH_PATH = "/locations/quests/internal/auto-progress/batch"
MAX_EVENTS_PER_BATCH = 500  # the batch route accepts 1..500 events
# Fire-and-forget: short timeouts, the caller never waits for them anyway.
HTTP_TIMEOUT = httpx.Timeout(5.0, connect=2.0)
MAX_WORKERS = 2
SOURCE_KEY_MAX_LENGTH = 128   # locations-service QuestAutoProgressRequest.source_key
STAMP_DIGITS = 14             # YYYYMMDDHHMMSS

_executor = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="location-events")


def _as_int(value) -> Optional[int]:
    """Location ids arrive as int / str / None (and SQLAlchemy's NO_VALUE / NEVER_SET symbols as old values)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _record(session: Session, character_id: int, old_location_id: Optional[int],
            new_location_id: Optional[int]) -> None:
    pending: Dict[int, Tuple[Optional[int], Optional[int]]] = session.info.setdefault(SESSION_KEY, {})
    if character_id in pending:
        pending[character_id] = (pending[character_id][0], new_location_id)
    else:
        pending[character_id] = (old_location_id, new_location_id)


# =====================================================================================================================
# recording
# =====================================================================================================================

@event.listens_for(models.Character.current_location_id, "set", active_history=True)
def _on_location_set(target, value, oldvalue, initiator):
    try:
        state = inspect(target)
        session = state.session
        # A character being created (no identity yet) has no quests; a detached object has no transaction.
        if session is None or state.identity is None:
            return
        is_npc = state.dict.get("is_npc")
        if is_npc is None and "is_npc" not in state.dict:
            is_npc = target.is_npc  # loads the column inside the current transaction
        if is_npc:
            return
        character_id = int(state.identity[0])
        _record(session, character_id, _as_int(oldvalue), _as_int(value))
        # FEAT-250: an escort moved with its caravan (hire at a fence, a ship's hold) — set before the location write
        if "escort_caravan_id" in state.dict:
            escort = state.dict.get("escort_caravan_id")
        else:
            escort = target.escort_caravan_id
        if escort is not None:
            tag_move(session, character_id, hidden_reason=HIDE_CARAVAN_ESCORT)
    except Exception:  # never break a move
        logger.exception("location_events: failed to record a location change")


def note_arrivals(db: Session, character_ids: Iterable[int], location_id, *,
                  hidden_reason: Optional[str] = None) -> None:
    """Record arrivals written by raw SQL (the ORM listener does not see them). The caller passes **players only**
    whose location actually changed; they are reported after the session commits, like ORM moves. FEAT-250:
    ``hidden_reason`` tags them all (see :data:`FEED_HIDDEN_REASONS`)."""
    try:
        loc = _as_int(location_id)
        if loc is None:
            return
        for cid in character_ids:
            _record(db, int(cid), None, loc)
            if hidden_reason:
                tag_move(db, int(cid), hidden_reason=hidden_reason)
    except Exception:
        logger.exception("location_events: failed to note raw arrivals")


def tag_move(db: Session, character_id, *, kind: Optional[str] = None, hidden_reason: Optional[str] = None,
             announced: Optional[bool] = None) -> None:
    """FEAT-250: describe the pending move of ``character_id`` for the movement feed. The last non-None ``kind`` wins;
    hide reasons accumulate; ``announced`` (a post announces the arrival — no favourites notice) is sticky. A tag
    without a real location change is ignored at commit. Never raises."""
    try:
        cid = _as_int(character_id)
        if cid is None or db is None:
            return
        tags = db.info.setdefault(MOVES_TAG_KEY, {})
        tag = tags.setdefault(cid, {"kind": None, "hidden": set(), "announced": False})
        if kind:
            tag["kind"] = str(kind)
        if hidden_reason:
            tag["hidden"].add(str(hidden_reason))
        if announced:
            tag["announced"] = True
    except Exception:
        logger.exception("location_events: failed to tag a move")


def is_hidden_from_feed(tag: Optional[Dict[str, Any]]) -> bool:
    """THE FEAT-250 visibility rule: a move with any reason from :data:`FEED_HIDDEN_REASONS` is not reported."""
    return bool(tag) and bool(set(tag.get("hidden") or ()) & FEED_HIDDEN_REASONS)


def stamp(value: Any) -> str:
    """``YYYYMMDDHHMMSS`` of a row timestamp for per-event source keys (FEAT-218 review rule: a key never rests on an
    AUTO_INCREMENT id alone). Accepts a datetime or the string a raw SELECT returns on SQLite; unknown → ``0``."""
    if isinstance(value, datetime):
        return value.strftime("%Y%m%d%H%M%S")
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())[:STAMP_DIGITS]
    return digits or "0"


def note_quest_event(db: Session, event: Dict[str, Any]) -> None:
    """FEAT-219: queue one quest event (``{character_id, event_type, target_id?, increment?, meta?, source_key?}``)
    to be posted after the session's root transaction commits; dropped on rollback. Never raises."""
    try:
        cid = _as_int(event.get("character_id"))
        if cid is None or not event.get("event_type"):
            return
        item: Dict[str, Any] = {"character_id": cid, "event_type": str(event["event_type"]),
                                "target_id": _as_int(event.get("target_id")),
                                "increment": max(1, _as_int(event.get("increment")) or 1)}
        if event.get("meta") is not None:
            item["meta"] = dict(event["meta"])
        if event.get("source_key"):
            item["source_key"] = str(event["source_key"])[:SOURCE_KEY_MAX_LENGTH]
        db.info.setdefault(QUEST_EVENTS_KEY, []).append(item)
    except Exception:
        logger.exception("location_events: failed to queue a quest event")


# =====================================================================================================================
# transaction boundaries (registered on every Session: SessionLocal, scheduler factories, test sessionmakers)
# =====================================================================================================================

def _is_root(transaction) -> bool:
    return getattr(transaction, "parent", None) is None and not getattr(transaction, "nested", False)


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    try:
        pending = session.info.pop(SESSION_KEY, None)
        queued = session.info.pop(QUEST_EVENTS_KEY, None)
        tags = session.info.pop(MOVES_TAG_KEY, None)
        events = (build_events(pending) if pending else []) + list(queued or [])
        if events:
            _dispatch(events)
        moves = build_moves(pending, tags) if pending else []
        if moves:
            _dispatch_moves(moves)
    except Exception:
        logger.exception("location_events: failed to hand off quest events / moves")


def _drop_pending(session) -> None:
    session.info.pop(SESSION_KEY, None)
    session.info.pop(QUEST_EVENTS_KEY, None)
    session.info.pop(MOVES_TAG_KEY, None)


@event.listens_for(Session, "after_soft_rollback")
def _after_soft_rollback(session, previous_transaction):
    if _is_root(previous_transaction):
        _drop_pending(session)


@event.listens_for(Session, "after_transaction_end")
def _after_transaction_end(session, transaction):
    # after_commit has already popped committed events; whatever is left here was never committed.
    if _is_root(transaction):
        _drop_pending(session)


def build_events(pending: Dict[int, Tuple[Optional[int], Optional[int]]]) -> List[dict]:
    """``visit_location`` events of the arrivals whose final location differs from the first old one."""
    events = []
    for cid in sorted(pending):
        old, new = pending[cid]
        if new is None or new == old:
            continue
        events.append({"character_id": int(cid), "event_type": EVENT_TYPE, "target_id": int(new), "increment": 1})
    return events


def build_moves(pending: Dict[int, Tuple[Optional[int], Optional[int]]],
                tags: Optional[Dict[int, Dict[str, Any]]] = None) -> List[dict]:
    """FEAT-250: the movement-feed items of the players whose final location differs from the first old one, minus
    the hidden ones (:func:`is_hidden_from_feed`). Untagged → ``appear``."""
    tags = tags or {}
    moves = []
    for cid in sorted(pending):
        old, new = pending[cid]
        if new == old:
            continue
        tag = tags.get(cid)
        if is_hidden_from_feed(tag):
            continue
        moves.append({"character_id": int(cid), "from_location_id": old, "to_location_id": new,
                      "kind": (tag or {}).get("kind") or KIND_APPEAR,
                      "announced": bool((tag or {}).get("announced"))})
    return moves


# =====================================================================================================================
# delivery (background thread, fire-and-forget)
# =====================================================================================================================

def _post_batch(events: List[dict]) -> None:
    url = f"{settings.LOCATIONS_SERVICE_URL.rstrip('/')}{BATCH_PATH}"
    headers = {"X-Internal-Token": auth_http.INTERNAL_SERVICE_TOKEN}
    for start in range(0, len(events), MAX_EVENTS_PER_BATCH):
        chunk = events[start:start + MAX_EVENTS_PER_BATCH]
        try:
            response = httpx.post(url, json={"source_key": None, "events": chunk}, headers=headers,
                                  timeout=HTTP_TIMEOUT)
            if response.status_code != 200:
                logger.warning(f"location_events: quest batch answered {response.status_code} "
                               f"({len(chunk)} quest events lost)")
        except Exception as e:
            logger.warning(f"location_events: quest batch failed ({type(e).__name__}; "
                           f"{len(chunk)} quest events lost)")


def _submit(events: List[dict]) -> None:
    _executor.submit(_post_batch, events)


def _post_moves(moves: List[dict]) -> None:
    """FEAT-250: POST the moves to the movement feed (chunks of 500); failures are logged, never raised."""
    url = f"{settings.LOCATIONS_SERVICE_URL.rstrip('/')}{MOVES_PATH}"
    headers = {"X-Internal-Token": auth_http.INTERNAL_SERVICE_TOKEN}
    for start in range(0, len(moves), MAX_EVENTS_PER_BATCH):
        chunk = moves[start:start + MAX_EVENTS_PER_BATCH]
        try:
            response = httpx.post(url, json={"moves": chunk}, headers=headers, timeout=HTTP_TIMEOUT)
            if response.status_code != 200:
                logger.warning(f"location_events: movement batch answered {response.status_code} "
                               f"({len(chunk)} feed rows lost)")
        except Exception as e:
            logger.warning(f"location_events: movement batch failed ({type(e).__name__}; "
                           f"{len(chunk)} feed rows lost)")


def _submit_moves(moves: List[dict]) -> None:
    _executor.submit(_post_moves, moves)


# Replaced in tests (tests/conftest.py) by recorders.
_dispatch = _submit
_dispatch_moves = _submit_moves
