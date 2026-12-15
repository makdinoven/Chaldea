"""FEAT-231 — «Квесты краёв»: the region quest map (admin read model).

**Region of a quest** (``anchor_region``) — the region of the FIRST anchor that resolves to a region:

1. ``source``    — npc: the giver NPC's ``current_location_id``; board: the board's ``location_id`` (also a switched-off
                   board); place: ``place_location_id``;
2. ``turn_in``   — ``turn_in_mode = 'npc'``: ``turn_in_npc_id`` (NULL = the giver); ``'board'``: ``turn_in_board_id``
                   (NULL = the quest's own board);
3. ``customer``  — the real NPC behind a board note (``customer_npc_id``);
4. ``objective`` — in objective order: kill objectives' ``params.region_id`` / ``params.location_id``, the location
                   targets (``visit_location``, ``write_*_in_location``, ``rp_post``), the ``deliver`` receiver and the
                   ``talk_to`` NPC.

No anchor -> «Без края» (``region_id`` None, filter value ``none``). Item / personal quests therefore follow their
turn-in place or their objectives. Location -> region walks the parents exactly like ``econ_core.SQL_RESOLVE_LOCATION``
(the district's region, else the location's own ``region_id``, else the parent), but on ONE load of ``Locations`` /
``Districts`` — never a recursive query per quest.

**Group** (first match): ``world`` (is_world) -> ``inactive`` (switched off: events / seasonal) -> ``courier``
(issue_items) -> ``routine`` (daily / weekly / repeatable) -> ``one_time``.

**State** (first match): ``closed`` (closed for the world) -> ``gone`` (the first ask is to kill a dead unique mob) ->
``off`` (switched off) -> ``waiting`` (a character-independent take condition — ``world_quest_closed`` /
``world_quest_ending`` / ``unique_mob_dead`` — is unmet now) -> ``open``.

Everything is read in a fixed number of batched queries (``load_snapshot``); the per-quest counts are ONE
``GROUP BY`` over ``character_quests`` (``quest_counts``). Self-contained raw SQL (no ``crud`` import).
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import quest_failure
import quest_pools
import quest_world

logger = logging.getLogger(__name__)

GROUP_WORLD = "world"
GROUP_INACTIVE = "inactive"
GROUP_COURIER = "courier"
GROUP_ROUTINE = "routine"
GROUP_ONE_TIME = "one_time"
GROUPS = (GROUP_WORLD, GROUP_ONE_TIME, GROUP_ROUTINE, GROUP_COURIER, GROUP_INACTIVE)
ROUTINE_TYPES = ("daily", "weekly", "repeatable")

STATE_OPEN = "open"
STATE_CLOSED = "closed"
STATE_WAITING = "waiting"
STATE_OFF = "off"
STATE_GONE = "gone"
STATES = (STATE_OPEN, STATE_CLOSED, STATE_WAITING, STATE_OFF, STATE_GONE)

ANCHOR_SOURCE = "source"
ANCHOR_TURN_IN = "turn_in"
ANCHOR_CUSTOMER = "customer"
ANCHOR_OBJECTIVE = "objective"

REGION_ALL = "all"
REGION_NONE = "none"
REGION_PATTERN = r"^(\d{1,18}|none|all)$"
SEARCH_MAX = 100
CLOSED_WITHIN_MAX_DAYS = 365
LOCATION_PARENT_DEPTH = 20  # = econ_core.LOCATION_PARENT_DEPTH (cycle guard)

# condition evaluation of the character-independent (world) kinds
COND_MET = "met"
COND_WAITING = "waiting"
COND_NEVER = "never"

KILL_TYPES = ("kill_mob", "kill_mob_any", "kill_mob_tier", "defeat_npc", "defeat_any")
LOCATION_TARGET_TYPES = ("visit_location", "write_post_in_location", "write_chars_in_location", "rp_post")
TYPE_LABELS = {"standard": "Обычное", "daily": "Ежедневное", "weekly": "Еженедельное", "repeatable": "Повторяемое"}

SOURCE_NPC = "npc"
SOURCE_BOARD = "board"
SOURCE_ITEM = "item"
SOURCE_PLACE = "place"
SOURCE_PERSONAL = "personal"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


_in = quest_world._in
_json = quest_world._json


def _int(value) -> Optional[int]:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def _dt(value) -> Optional[datetime]:
    return quest_failure._as_datetime(value)


def _utc(value) -> Optional[datetime]:
    return quest_failure.as_utc(_dt(value))


def _flag(value) -> bool:
    return isinstance(value, (bool, int)) and bool(value)


# ------------------------------------------------------------------------------------------------ snapshot

@dataclass
class Snapshot:
    """Everything the region page and the attention rules read, loaded once."""
    countries: Dict[int, str] = field(default_factory=dict)
    regions: Dict[int, Tuple[str, Optional[int]]] = field(default_factory=dict)       # id -> (name, country_id)
    district_regions: Dict[int, Optional[int]] = field(default_factory=dict)
    locations: Dict[int, SimpleNamespace] = field(default_factory=dict)
    quests: Dict[int, SimpleNamespace] = field(default_factory=dict)
    objectives: Dict[int, List[SimpleNamespace]] = field(default_factory=dict)       # by quest, in order
    stages: Dict[int, List[SimpleNamespace]] = field(default_factory=dict)           # by quest, in order
    boards: Dict[int, SimpleNamespace] = field(default_factory=dict)
    people: Dict[int, SimpleNamespace] = field(default_factory=dict)                 # characters (NPCs, winners)
    world_states: Dict[int, dict] = field(default_factory=dict)
    source_items: Dict[int, List[int]] = field(default_factory=dict)
    notes: Dict[int, str] = field(default_factory=dict)
    deaths: Dict[int, dict] = field(default_factory=dict)                            # open unique deaths
    _region_cache: Dict[int, Optional[int]] = field(default_factory=dict)

    def location_region(self, location_id) -> Optional[int]:
        """Region of a location: the parent walk of ``SQL_RESOLVE_LOCATION`` (None = no region / unknown)."""
        loc_id = _int(location_id)
        if loc_id is None:
            return None
        if loc_id in self._region_cache:
            return self._region_cache[loc_id]
        result, cur, depth = None, loc_id, 0
        while cur is not None and depth <= LOCATION_PARENT_DEPTH:
            row = self.locations.get(cur)
            if row is None:
                break
            region = self.district_regions.get(row.district_id) if row.district_id is not None else None
            region = region if region is not None else row.region_id
            if region is not None and region in self.regions:
                result = int(region)
                break
            cur, depth = row.parent_id, depth + 1
        self._region_cache[loc_id] = result
        return result

    def npc_location(self, npc_id) -> Optional[int]:
        person = self.people.get(_int(npc_id)) if _int(npc_id) is not None else None
        return _int(person.current_location_id) if person is not None else None

    def board_location(self, board_id) -> Optional[int]:
        board = self.boards.get(_int(board_id)) if _int(board_id) is not None else None
        return _int(board.location_id) if board is not None else None

    def location_name(self, location_id) -> Optional[str]:
        row = self.locations.get(_int(location_id)) if _int(location_id) is not None else None
        return row.name if row is not None else None

    def person_name(self, character_id) -> Optional[str]:
        person = self.people.get(_int(character_id)) if _int(character_id) is not None else None
        return person.name if person is not None else None

    def region_name(self, region_id) -> Optional[str]:
        row = self.regions.get(_int(region_id)) if _int(region_id) is not None else None
        return row[0] if row is not None else None

    def is_closed(self, quest_id) -> bool:
        q = self.quests.get(_int(quest_id))
        state = self.world_states.get(_int(quest_id))
        return (q is not None and q.world_closed_at is not None) or (
            state is not None and state.get("status") == quest_world.STATUS_CLOSED)


async def _rows(session: AsyncSession, sql: str, params: Optional[dict] = None, optional: bool = False):
    """Rows of a read; `optional` = a table another service owns may be missing (tests / not migrated) -> []."""
    try:
        return (await session.execute(text(sql), params or {})).fetchall()
    except SQLAlchemyError as exc:
        if not optional:
            raise
        logger.debug("region quests: optional read skipped (%s)", exc)
        return []


async def load_snapshot(session: AsyncSession, quest_ids: Optional[Iterable[int]] = None) -> Snapshot:
    """The world hierarchy + every quest (or only `quest_ids`) with what the map needs. ~12 queries in all."""
    snap = Snapshot()
    snap.countries = {int(r[0]): r[1] for r in await _rows(session, "SELECT id, name FROM Countries")}
    snap.regions = {int(r[0]): (r[1], _int(r[2])) for r in await _rows(
        session, "SELECT id, name, country_id FROM Regions")}
    snap.district_regions = {int(r[0]): _int(r[1]) for r in await _rows(
        session, "SELECT id, region_id FROM Districts")}
    snap.locations = {int(r[0]): SimpleNamespace(name=r[1], district_id=_int(r[2]), region_id=_int(r[3]),
                                                 parent_id=_int(r[4]))
                      for r in await _rows(session,
                                           "SELECT id, name, district_id, region_id, parent_id FROM Locations")}

    where, params = "", {}
    if quest_ids is not None:
        ids = sorted({int(q) for q in quest_ids})
        if not ids:
            return snap
        placeholders, params = _in("rq", ids)
        where = f" WHERE id IN ({placeholders})"
    for r in await _rows(session,
                         "SELECT id, title, quest_type, source_type, npc_id, board_id, place_location_id, "
                         "turn_in_mode, turn_in_npc_id, turn_in_board_id, customer_npc_id, is_active, is_world, "
                         "world_closed_at, issue_items, pool_pinned, take_conditions, reward_items, reward_title_id "
                         f"FROM quests{where} ORDER BY id", params):
        snap.quests[int(r[0])] = SimpleNamespace(
            id=int(r[0]), title=r[1], quest_type=r[2] or "standard", source_type=r[3] or SOURCE_NPC,
            npc_id=_int(r[4]), board_id=_int(r[5]), place_location_id=_int(r[6]), turn_in_mode=r[7] or "journal",
            turn_in_npc_id=_int(r[8]), turn_in_board_id=_int(r[9]), customer_npc_id=_int(r[10]),
            is_active=_flag(r[11]), is_world=_flag(r[12]), world_closed_at=_dt(r[13]),
            issue_items=_json(r[14]) or [], pool_pinned=_flag(r[15]), take_conditions=_json(r[16]) or [],
            reward_items=_json(r[17]) or [], reward_title_id=_int(r[18]))  # FEAT-233
    if not snap.quests:
        return snap
    placeholders, params = _in("rq", sorted(snap.quests))

    for r in await _rows(session,
                         f"SELECT id, quest_id, stage_id, objective_type, target_id, target_npc_id, params, "
                         f"target_count FROM quest_objectives WHERE quest_id IN ({placeholders}) "
                         f"ORDER BY quest_id, sort_order, id", params):
        snap.objectives.setdefault(int(r[1]), []).append(SimpleNamespace(
            id=int(r[0]), quest_id=int(r[1]), stage_id=_int(r[2]), objective_type=r[3], target_id=_int(r[4]),
            target_npc_id=_int(r[5]), params=_json(r[6]) if isinstance(_json(r[6]), dict) else {},
            target_count=_int(r[7]) or 1))
    for r in await _rows(session,
                         f"SELECT id, quest_id, title, is_ending, ending_title, reward_items, reward_title_id "
                         f"FROM quest_stages "
                         f"WHERE quest_id IN ({placeholders}) ORDER BY quest_id, sort_order, id", params):
        snap.stages.setdefault(int(r[1]), []).append(SimpleNamespace(
            id=int(r[0]), quest_id=int(r[1]), title=r[2], is_ending=_flag(r[3]), ending_title=r[4],
            reward_items=_json(r[5]) or [], reward_title_id=_int(r[6])))  # FEAT-233
    for r in await _rows(session,
                         f"SELECT quest_id, item_id FROM quest_source_items WHERE quest_id IN ({placeholders}) "
                         f"ORDER BY id", params):
        snap.source_items.setdefault(int(r[0]), []).append(int(r[1]))
    for r in await _rows(session,
                         f"SELECT quest_id, status, closed_at, closed_by, winner_character_id, ending_stage_id, "
                         f"ending_title FROM world_quest_states WHERE quest_id IN ({placeholders})", params):
        snap.world_states[int(r[0])] = {"status": r[1], "closed_at": _dt(r[2]), "closed_by": r[3],
                                        "winner_character_id": _int(r[4]), "ending_stage_id": _int(r[5]),
                                        "ending_title": r[6]}
    for r in await _rows(session, f"SELECT quest_id, note FROM quest_admin_notes WHERE quest_id IN ({placeholders})",
                         params, optional=True):
        snap.notes[int(r[0])] = r[1]

    for r in await _rows(session, "SELECT id, location_id, name, is_active, access_conditions FROM quest_boards"):
        snap.boards[int(r[0])] = SimpleNamespace(id=int(r[0]), location_id=_int(r[1]), name=r[2],
                                                 is_active=_flag(r[3]), access_conditions=_json(r[4]) or [])

    people = set()
    for q in snap.quests.values():
        people.update(p for p in (q.npc_id, q.turn_in_npc_id, q.customer_npc_id) if p is not None)
    for objs in snap.objectives.values():
        for o in objs:
            if o.target_npc_id is not None:
                people.add(o.target_npc_id)
            if o.objective_type in ("talk_to", "defeat_npc") and o.target_id is not None:
                people.add(o.target_id)
    people.update(s["winner_character_id"] for s in snap.world_states.values()
                  if s.get("winner_character_id") is not None)
    if people:
        p_placeholders, p_params = _in("rp", sorted(people))
        for r in await _rows(session,
                             f"SELECT id, name, is_npc, npc_status, current_location_id FROM characters "
                             f"WHERE id IN ({p_placeholders})", p_params):
            snap.people[int(r[0])] = SimpleNamespace(id=int(r[0]), name=r[1], is_npc=_flag(r[2]),
                                                     npc_status=r[3] or "alive", current_location_id=_int(r[4]))
    snap.deaths = await quest_world.open_deaths(session)
    return snap


# -------------------------------------------------------------------------------------------- the mapping

def anchor_candidates(snap: Snapshot, q) -> List[Tuple[str, Optional[int], Optional[int]]]:
    """[(anchor kind, location_id, region_id)] in priority order (region_id given directly only by an objective's
    ``params.region_id``)."""
    out: List[Tuple[str, Optional[int], Optional[int]]] = []
    if q.source_type == SOURCE_BOARD:
        out.append((ANCHOR_SOURCE, snap.board_location(q.board_id), None))
    elif q.source_type == SOURCE_PLACE:
        out.append((ANCHOR_SOURCE, q.place_location_id, None))
    elif q.source_type == SOURCE_NPC:
        out.append((ANCHOR_SOURCE, snap.npc_location(q.npc_id), None))
    if q.turn_in_mode == "npc":
        out.append((ANCHOR_TURN_IN, snap.npc_location(q.turn_in_npc_id or q.npc_id), None))
    elif q.turn_in_mode == "board":
        out.append((ANCHOR_TURN_IN, snap.board_location(q.turn_in_board_id or q.board_id), None))
    if q.customer_npc_id is not None:
        out.append((ANCHOR_CUSTOMER, snap.npc_location(q.customer_npc_id), None))
    for o in snap.objectives.get(q.id, []):
        if o.objective_type in KILL_TYPES:
            if o.params.get("region_id") is not None:
                out.append((ANCHOR_OBJECTIVE, None, _int(o.params.get("region_id"))))
            if o.params.get("location_id") is not None:
                out.append((ANCHOR_OBJECTIVE, _int(o.params.get("location_id")), None))
        elif o.objective_type in LOCATION_TARGET_TYPES and o.target_id is not None:
            out.append((ANCHOR_OBJECTIVE, o.target_id, None))
        elif o.objective_type == "deliver":
            out.append((ANCHOR_OBJECTIVE, snap.npc_location(o.target_npc_id or q.npc_id), None))
        elif o.objective_type == "talk_to" and o.target_id is not None:
            out.append((ANCHOR_OBJECTIVE, snap.npc_location(o.target_id), None))
    return out


def anchor_region(snap: Snapshot, q) -> Tuple[Optional[int], Optional[str], Optional[int]]:
    """(region_id, anchor kind, anchor location_id) of a quest; (None, None, None) = «Без края»."""
    for kind, location_id, region_id in anchor_candidates(snap, q):
        if region_id is not None and region_id in snap.regions:
            return int(region_id), kind, None
        region = snap.location_region(location_id)
        if region is not None:
            return region, kind, location_id
    return None, None, None


def region_matches(region_id: Optional[int], selector: str) -> bool:
    if selector == REGION_ALL:
        return True
    if selector == REGION_NONE:
        return region_id is None
    return region_id is not None and str(region_id) == str(selector)


# --------------------------------------------------------------------------------------- group and state

def quest_group(q) -> str:
    if q.is_world:
        return GROUP_WORLD
    if not q.is_active:
        return GROUP_INACTIVE
    if any(isinstance(i, dict) and i.get("item_id") for i in q.issue_items or []):
        return GROUP_COURIER
    if q.quest_type in ROUTINE_TYPES:
        return GROUP_ROUTINE
    return GROUP_ONE_TIME


def first_stage_kill_targets(snap: Snapshot, quest_id: int) -> set:
    """Mirror of ``quest_world.first_stage_kill_targets`` on the snapshot (no query)."""
    stages = snap.stages.get(quest_id, [])
    first = stages[0].id if stages else None
    return {o.target_id for o in snap.objectives.get(quest_id, [])
            if o.objective_type == quest_world.KILL_MOB and o.target_id is not None
            and (o.stage_id is None or o.stage_id == first)}


def is_gone(snap: Snapshot, quest_id: int) -> bool:
    return bool(first_stage_kill_targets(snap, quest_id) & set(snap.deaths))


def world_condition(snap: Snapshot, cond: dict) -> Optional[str]:
    """met | waiting | never of a character-independent record; None = not a world kind (per character)."""
    if not isinstance(cond, dict):
        return None
    kind, negated = cond.get("kind"), bool(cond.get("not"))
    if kind == "unique_mob_dead":
        dead = _int(cond.get("mob_template_id")) in snap.deaths
        if negated:
            return COND_MET if not dead else COND_NEVER
        return COND_MET if dead else COND_WAITING
    if kind not in ("world_quest_closed", "world_quest_ending"):
        return None
    qid = _int(cond.get("quest_id"))
    closed = snap.is_closed(qid)
    if kind == "world_quest_closed":
        if negated:
            return COND_NEVER if closed else COND_MET
        return COND_MET if closed else COND_WAITING
    state = snap.world_states.get(qid) or {}
    ending_hit = (closed and state.get("closed_by") == quest_world.CLOSED_BY_TURN_IN
                  and state.get("ending_stage_id") is not None
                  and state.get("ending_stage_id") == _int(cond.get("stage_id")))
    if negated:
        return COND_NEVER if ending_hit else COND_MET
    if not closed:
        return COND_WAITING
    return COND_MET if ending_hit else COND_NEVER


def quest_state(snap: Snapshot, q) -> str:
    if snap.is_closed(q.id):
        return STATE_CLOSED
    if is_gone(snap, q.id):
        return STATE_GONE
    if not q.is_active:
        return STATE_OFF
    for cond in q.take_conditions if isinstance(q.take_conditions, list) else []:
        if world_condition(snap, cond) in (COND_WAITING, COND_NEVER):
            return STATE_WAITING
    return STATE_OPEN


# ------------------------------------------------------------------------------------------------ counts

def _seconds_sql(session: AsyncSession) -> str:
    try:
        dialect = session.bind.dialect.name
    except Exception:
        dialect = "mysql"
    if dialect == "sqlite":
        return "(julianday(completed_at) - julianday(accepted_at)) * 86400.0"
    return "TIMESTAMPDIFF(SECOND, accepted_at, completed_at)"


async def quest_counts(session: AsyncSession, quest_ids: Sequence[int]) -> Dict[int, dict]:
    """{quest_id: {holders, completed, failed, last_completed_at, avg_seconds}} — ONE aggregate query."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in("qc", ids)
    secs = _seconds_sql(session)
    rows = await _rows(session,
                       f"SELECT quest_id, "
                       f"SUM(CASE WHEN status = 'active' THEN 1 ELSE 0 END), "
                       f"SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END), "
                       f"SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END), "
                       f"MAX(CASE WHEN status = 'completed' THEN completed_at END), "
                       f"AVG(CASE WHEN status = 'completed' AND completed_at IS NOT NULL THEN {secs} END) "
                       f"FROM character_quests WHERE quest_id IN ({placeholders}) GROUP BY quest_id", params)
    out = {}
    for r in rows:
        out[int(r[0])] = {"holders": int(r[1] or 0), "completed": int(r[2] or 0), "failed": int(r[3] or 0),
                          "last_completed_at": _utc(r[4]),
                          "avg_seconds": float(r[5]) if r[5] is not None else None}
    return out


# ------------------------------------------------------------------------------------------------ the rows

def source_view(snap: Snapshot, q) -> dict:
    """{kind, id, name, location_id, location_name} of the quest's source."""
    kind = q.source_type
    if kind == SOURCE_BOARD:
        board = snap.boards.get(q.board_id) if q.board_id is not None else None
        loc = board.location_id if board is not None else None
        return {"kind": kind, "id": q.board_id, "name": board.name if board is not None else None,
                "location_id": loc, "location_name": snap.location_name(loc)}
    if kind == SOURCE_PLACE:
        return {"kind": kind, "id": q.place_location_id, "name": snap.location_name(q.place_location_id),
                "location_id": q.place_location_id, "location_name": snap.location_name(q.place_location_id)}
    if kind == SOURCE_ITEM:
        items = snap.source_items.get(q.id, [])
        return {"kind": kind, "id": items[0] if items else None, "name": None, "location_id": None,
                "location_name": None}
    if kind == SOURCE_PERSONAL:
        return {"kind": kind, "id": None, "name": None, "location_id": None, "location_name": None}
    loc = snap.npc_location(q.npc_id)
    return {"kind": SOURCE_NPC, "id": q.npc_id, "name": snap.person_name(q.npc_id), "location_id": loc,
            "location_name": snap.location_name(loc)}


def editor_ref(snap: Snapshot, q, item_names: Dict[int, str]) -> Optional[dict]:
    """How the frontend opens the existing quest editor of this quest (None = no source to open it from)."""
    src = source_view(snap, q)
    kind = src["kind"]
    if kind == SOURCE_PERSONAL:
        return {"kind": kind, "id": None, "name": None, "location_id": None}
    if src["id"] is None:
        return None
    if kind == SOURCE_ITEM:
        return {"kind": kind, "id": src["id"], "name": item_names.get(src["id"]), "location_id": None}
    return {"kind": kind, "id": src["id"], "name": src["name"], "location_id": src["location_id"]}


async def _item_names(session: AsyncSession, ids: Iterable[int]) -> Dict[int, str]:
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        return {}
    placeholders, params = _in("in", ids)
    return {int(r[0]): r[1] for r in await _rows(session, f"SELECT id, name FROM items WHERE id IN ({placeholders})",
                                                 params, optional=True)}


async def _pool_views(session: AsyncSession, quests: List, now: datetime) -> Dict[int, dict]:
    """{quest_id: {rotation, in_today, pinned}} for daily / weekly quests of a source that has a pool of that type."""
    rotating = [q for q in quests if q.quest_type in quest_pools.ROTATING_TYPES and quest_pools.source_ref(q)]
    if not rotating:
        return {}
    settings = await quest_pools.pool_settings(session, [quest_pools.source_ref(q) for q in rotating])
    if not settings:
        return {}
    state = await quest_pools.pool_state(session, rotating, now)
    out = {}
    for q in rotating:
        sizes = settings.get(quest_pools.source_ref(q))
        size = quest_pools._size(sizes, q.quest_type) if sizes else None
        if not size:
            continue
        out[q.id] = {"rotation": q.quest_type, "pinned": bool(q.pool_pinned),
                     "in_today": True if q.pool_pinned else (q.id in state.rotating and q.id not in state.hidden)}
    return out


def world_view(snap: Snapshot, q) -> Optional[dict]:
    if not q.is_world or not snap.is_closed(q.id):
        return None
    state = snap.world_states.get(q.id) or {}
    return {"closed_at": quest_failure.as_utc(state.get("closed_at") or q.world_closed_at),
            "closed_by": state.get("closed_by"),
            "winner_character_id": state.get("winner_character_id"),
            "winner_name": snap.person_name(state.get("winner_character_id")),
            "ending_title": state.get("ending_title")}


async def region_page(session: AsyncSession, snap: Snapshot, *, region: str = REGION_ALL,
                      group: Optional[str] = None, state: Optional[str] = None,
                      closed_within_days: Optional[int] = None, search: Optional[str] = None,
                      attention_by_quest: Optional[Dict[int, int]] = None, now: Optional[datetime] = None) -> dict:
    """``GET /admin/region-quests``: the quests of a region (filters applied), grouped counts, and per quest the
    source, state, counts, world result, pool view, editor ref, note and attention count."""
    now = now or _utcnow()
    attention_by_quest = attention_by_quest or {}
    needle = (search or "").strip().lower()
    since = now - timedelta(days=int(closed_within_days)) if closed_within_days else None
    picked = []
    counts_by_group = {g: 0 for g in GROUPS}
    for q in snap.quests.values():
        region_id, anchor, _loc = anchor_region(snap, q)
        if not region_matches(region_id, region):
            continue
        q_group, q_state = quest_group(q), quest_state(snap, q)
        if needle and needle not in (q.title or "").lower() and needle != str(q.id):
            continue
        if state and q_state != state:
            continue
        if since is not None:
            closed_at = (snap.world_states.get(q.id) or {}).get("closed_at") or q.world_closed_at
            if q_state != STATE_CLOSED or closed_at is None or closed_at < since:
                continue
        counts_by_group[q_group] += 1
        if group and q_group != group:
            continue
        picked.append((q, region_id, anchor, q_group, q_state))
    counts = await quest_counts(session, [p[0].id for p in picked])
    pools = await _pool_views(session, [p[0] for p in picked], now)
    item_names = await _item_names(session, [snap.source_items[p[0].id][0] for p in picked
                                             if p[0].source_type == SOURCE_ITEM and snap.source_items.get(p[0].id)])
    items = []
    for q, region_id, anchor, q_group, q_state in picked:
        c = counts.get(q.id) or {"holders": 0, "completed": 0, "failed": 0, "last_completed_at": None,
                                 "avg_seconds": None}
        finished = c["completed"] + c["failed"]
        items.append({
            "quest_id": q.id, "title": q.title, "group": q_group, "quest_type": q.quest_type,
            "is_world": q.is_world, "is_active": q.is_active, "state": q_state,
            "source": source_view(snap, q), "region_id": region_id, "anchor": anchor,
            "holders": c["holders"], "completed": c["completed"], "failed": c["failed"],
            "last_completed_at": c["last_completed_at"],
            "avg_completion_minutes": round(c["avg_seconds"] / 60.0, 1) if c["avg_seconds"] is not None else None,
            "fail_rate": round(c["failed"] / finished, 3) if finished else None,
            "world": world_view(snap, q), "pool": pools.get(q.id),
            "editor": editor_ref(snap, q, item_names), "admin_note": snap.notes.get(q.id),
            "attention_count": int(attention_by_quest.get(q.id, 0)),
        })
    group_order = {g: i for i, g in enumerate(GROUPS)}
    items.sort(key=lambda it: (group_order.get(it["group"], 99), (it["title"] or "").lower(), it["quest_id"]))
    region_info = None
    if region not in (REGION_ALL, REGION_NONE):
        rid = _int(region)
        row = snap.regions.get(rid) if rid is not None else None
        if row is not None:
            region_info = {"id": rid, "name": row[0], "country_id": row[1],
                           "country_name": snap.countries.get(row[1]) if row[1] is not None else None}
    return {"region": region_info, "items": items, "counts": counts_by_group}


def quest_regions(snap: Snapshot) -> Dict[int, Optional[int]]:
    """{quest_id: region_id | None} of every quest of the snapshot."""
    return {qid: anchor_region(snap, q)[0] for qid, q in snap.quests.items()}


def regions_tree(snap: Snapshot, regions_of: Dict[int, Optional[int]],
                 attention_new_by_region: Dict[Optional[int], int]) -> dict:
    """``GET /admin/region-quests/regions``: countries -> regions with quest counts and new attention items."""
    quest_count: Dict[Optional[int], int] = {}
    for region_id in regions_of.values():
        quest_count[region_id] = quest_count.get(region_id, 0) + 1
    countries = []
    for cid, cname in sorted(snap.countries.items(), key=lambda kv: (kv[1] or "", kv[0])):
        regions = [{"id": rid, "name": rname, "quest_count": quest_count.get(rid, 0),
                    "attention_new": attention_new_by_region.get(rid, 0)}
                   for rid, (rname, rcountry) in sorted(snap.regions.items(), key=lambda kv: (kv[1][0] or "", kv[0]))
                   if rcountry == cid]
        if regions:
            countries.append({"id": cid, "name": cname, "regions": regions})
    return {"countries": countries,
            "no_region": {"quest_count": quest_count.get(None, 0),
                          "attention_new": attention_new_by_region.get(None, 0)}}


# ------------------------------------------------------------------------------------------- admin notes

NOTE_MAX = 2000
MSG_QUEST_NOT_FOUND = "Квест не найден"


async def save_note(session: AsyncSession, quest_id: int, note: Optional[str], user_id: int,
                    now: Optional[datetime] = None) -> dict:
    """Upsert (empty = delete) the admin note of a quest. 404 unknown quest. COMMITS."""
    from fastapi import HTTPException
    exists = (await session.execute(text("SELECT id FROM quests WHERE id = :q"), {"q": int(quest_id)})).first()
    if exists is None:
        raise HTTPException(status_code=404, detail=MSG_QUEST_NOT_FOUND)
    now = now or _utcnow()
    note = (note or "").strip()[:NOTE_MAX]
    if not note:
        await session.execute(text("DELETE FROM quest_admin_notes WHERE quest_id = :q"), {"q": int(quest_id)})
        await session.commit()
        return {"quest_id": int(quest_id), "note": None, "updated_at": quest_failure.as_utc(now)}
    params = {"q": int(quest_id), "n": note, "u": int(user_id), "at": now}
    result = await session.execute(text(
        "UPDATE quest_admin_notes SET note = :n, updated_by_user_id = :u, updated_at = :at WHERE quest_id = :q"),
        params)
    if result.rowcount == 0:
        await session.execute(text(
            "INSERT INTO quest_admin_notes (quest_id, note, updated_by_user_id, updated_at) VALUES (:q, :n, :u, :at)"),
            params)
    await session.commit()
    return {"quest_id": int(quest_id), "note": note, "updated_at": quest_failure.as_utc(now)}
