"""FEAT-250 (owner decision 19.12) — «someone arrived» notices for players who keep the location in favourites.

Replaces the old «Новый пост на локации …» notice of the quick move (that auto-post is gone). The same channel and
category as every favourites notice: ``rabbitmq_publisher`` → ``general_notifications``, category ``world``.

Who gets what:

* only ``arrive`` rows of :data:`NOTIFY_KINDS` — every kind except ``appear`` (a system placement: the first
  placement of a new character, the return after a dungeon wipe — nobody "came" there);
* not an arrival already announced by a post (``announced``: the move-and-post route sends its own «Новый пост»
  notice to the same favourites, so the arrival notice is skipped there instead of duplicated);
* hidden moves (caravan escorts, a slip past the guards) never reach locations-service at all;
* a subscriber is never told about his own characters.

Batching (per location, per subscriber): the first arrival at a quiet location is sent at once and opens a
:data:`WINDOW_SECONDS` window; arrivals inside the window are collected and sent as one notice when it closes
(«На локацию «X» прибыли 3 персонажа»), which opens the next window; a window that closes empty ends the burst. Each
subscriber's notice counts only the other players' characters. State is in memory (one uvicorn worker): a restart
loses at most one pending notice. Best-effort: nothing here may fail or slow the batch write.
"""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import movement_text as mt
from rabbitmq_publisher import publish_notification_sync

logger = logging.getLogger("locations-service.movement_notify")

WINDOW_SECONDS = 60.0
NOTIFY_KINDS = frozenset(k for k in mt.KINDS if k != mt.KIND_APPEAR)


@dataclass(frozen=True)
class Arriver:
    character_id: int
    user_id: Optional[int]
    name: str
    sex: Optional[str]


@dataclass
class _Window:
    location_name: str
    closes_at: float
    subscribers: List[int] = field(default_factory=list)
    pending: Dict[int, Arriver] = field(default_factory=dict)


def plural_characters(n: int) -> str:
    """«1 персонаж», «2 персонажа», «5 персонажей», «21 персонаж»."""
    n = abs(int(n))
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} персонаж"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} персонажа"
    return f"{n} персонажей"


def arrived_verb_plural(n: int) -> str:
    """The verb agrees with the numeral: «прибыл 21 персонаж», «прибыли 3 персонажа»."""
    n = abs(int(n))
    return "прибыл" if n % 10 == 1 and n % 100 != 11 else "прибыли"


def message_for(location_name: str, arrivers: Sequence[Arriver]) -> Optional[str]:
    """The notice text for one subscriber (``None`` for nobody). The location stays in the nominative inside quotes
    after «На локацию», so no inflection is needed."""
    if not arrivers:
        return None
    where = f"На локацию «{location_name}»"
    if len(arrivers) == 1:
        a = arrivers[0]
        name = (a.name or "").strip() or mt.FALLBACK_NAME
        if a.sex == mt.SEX_FEMALE:
            return f"{where} прибыла {name}"
        if a.sex == mt.SEX_MALE:
            return f"{where} прибыл {name}"
        return f"{where} прибыл персонаж {name}"  # «персонаж» is masculine: no guess about the character's gender
    return f"{where} {arrived_verb_plural(len(arrivers))} {plural_characters(len(arrivers))}"


def _default_sender(user_id: int, message: str) -> None:
    try:
        loop = asyncio.get_running_loop()
        loop.run_in_executor(None, publish_notification_sync, user_id, message)
    except RuntimeError:  # no running loop (a sync caller): publish inline
        publish_notification_sync(user_id, message)


def _default_scheduler(delay: float, callback: Callable[[], None]) -> None:
    asyncio.get_running_loop().call_later(delay, callback)


class ArrivalNotifier:
    """The per-location windows. ``sender(user_id, message)``, ``scheduler(delay, callback)`` and ``clock()`` are
    injectable for the tests."""

    def __init__(self, sender: Callable[[int, str], None] = _default_sender,
                 scheduler: Callable[[float, Callable[[], None]], None] = _default_scheduler,
                 clock: Callable[[], float] = time.monotonic, window: float = WINDOW_SECONDS):
        self.sender = sender
        self.scheduler = scheduler
        self.clock = clock
        self.window = window
        self.windows: Dict[int, _Window] = {}

    def _send(self, location_name: str, subscribers: Iterable[int], arrivers: Sequence[Arriver]) -> int:
        sent = 0
        for uid in subscribers:
            mine = [a for a in arrivers if a.user_id is None or int(a.user_id) != int(uid)]
            msg = message_for(location_name, mine)
            if msg is None:
                continue
            try:
                self.sender(int(uid), msg)
                sent += 1
            except Exception:
                logger.exception("movement_notify: a favourites notice failed")
        return sent

    def _open(self, location_id: int, location_name: str, subscribers: List[int]) -> None:
        opened = _Window(location_name, self.clock() + self.window, list(subscribers))
        self.windows[location_id] = opened
        try:
            # the timer closes only the window it was set for (a newer one may have replaced it)
            self.scheduler(self.window, lambda: self.flush(location_id, opened))
        except Exception:  # no loop → no window: the next arrival is sent at once again
            self.windows.pop(location_id, None)

    def add(self, location_id: int, location_name: str, subscribers: Sequence[int],
            arrivers: Sequence[Arriver]) -> int:
        """Arrivals at one location. Returns the number of notices sent now (0 when they were queued)."""
        if not arrivers:
            return 0
        current = self.windows.get(location_id)
        if current is not None and current.closes_at > self.clock():
            current.location_name = location_name
            current.subscribers = list(subscribers)
            for a in arrivers:
                current.pending[a.character_id] = a
            return 0
        # an expired window whose timer has not fired yet: its collected arrivals go out with these
        earlier = list(current.pending.values()) if current is not None else []
        unique = list({a.character_id: a for a in earlier + list(arrivers)}.values())
        sent = self._send(location_name, subscribers, unique)
        self._open(location_id, location_name, list(subscribers))
        return sent

    def flush(self, location_id: int, expected: Optional[_Window] = None) -> int:
        """Close the window of ``location_id``: send what it collected (and open the next window), or end it.
        ``expected`` (the timer's own window): a newer window is left alone."""
        current = self.windows.get(location_id)
        if current is None or (expected is not None and current is not expected):
            return 0
        self.windows.pop(location_id, None)
        if not current.pending:
            return 0
        sent = self._send(current.location_name, current.subscribers, list(current.pending.values()))
        self._open(location_id, current.location_name, current.subscribers)
        return sent


notifier = ArrivalNotifier()


def notifiable(arrivals) -> list:
    """The arrivals that may produce a favourites notice (see the module docstring)."""
    return [a for a in arrivals if a.kind in NOTIFY_KINDS and not a.announced]


async def notify_arrivals(session: AsyncSession, arrivals, target: Optional[ArrivalNotifier] = None) -> int:
    """Look up the favourites, the characters and the location names of ``arrivals`` (``movement_feed.Arrival``)
    and hand them to the notifier. Best-effort: logs and returns 0 on any error."""
    target = target or notifier
    try:
        todo = notifiable(arrivals)
        if not todo:
            return 0
        loc_ids = sorted({a.location_id for a in todo})
        char_ids = sorted({a.character_id for a in todo})
        lph = ", ".join(f":l{i}" for i in range(len(loc_ids)))
        cph = ", ".join(f":c{i}" for i in range(len(char_ids)))
        lparams = {f"l{i}": v for i, v in enumerate(loc_ids)}
        cparams = {f"c{i}": v for i, v in enumerate(char_ids)}
        favs: Dict[int, List[int]] = {}
        for loc, uid in (await session.execute(text(
                f"SELECT location_id, user_id FROM location_favorites WHERE location_id IN ({lph})"),
                lparams)).fetchall():
            favs.setdefault(int(loc), []).append(int(uid))
        if not favs:
            return 0
        names = {int(r[0]): r[1] for r in (await session.execute(text(
            f"SELECT id, name FROM Locations WHERE id IN ({lph})"), lparams)).fetchall()}
        chars = {int(r[0]): Arriver(int(r[0]), int(r[1]) if r[1] is not None else None, r[2] or "", r[3])
                 for r in (await session.execute(text(
                     f"SELECT id, user_id, name, sex FROM characters WHERE id IN ({cph})"), cparams)).fetchall()}
        sent = 0
        for loc in loc_ids:
            subscribers = favs.get(loc)
            if not subscribers:
                continue
            arrivers = [chars[a.character_id] for a in todo if a.location_id == loc and a.character_id in chars]
            sent += target.add(loc, names.get(loc) or f"локация #{loc}", subscribers, arrivers)
        return sent
    except Exception:
        logger.exception("movement_notify: favourites lookup failed")
        return 0
