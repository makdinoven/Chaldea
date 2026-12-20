"""FEAT-219 §3.1 / FEAT-220 §3.3 — reusable requirement evaluator (quest-take requirements and dialogue
option conditions).

A requirement is a small typed record ``Requirement(kind, params)``. Quests build their list from their columns
and ``quest_prerequisites`` (``quest_requirements``); dialogue options store the same records as JSON
(``requirement_from_dict(raw, DIALOGUE_CONDITION_KINDS)``) and call ``evaluate(..., dialogue=True)``.

Kinds (params):
    quest_completed  {quest_id}                         — at least one ``completed`` row of that quest
    min_level        {level}                            — ``characters.level`` >= level
    reputation_tier  {tier, region_id?, npc_id?, board_id?} — reputation tier in the region (no region_id: the
                                                          region of the quest anchor = ``npc_id``'s location,
                                                          else ``board_id``'s location, FEAT-222)
    fame_tier        {tier}                             — fame tier (fame never decays)
  dialogue conditions only (FEAT-220):
    quest_active     {quest_id}                         — an ``active`` row of that quest
    quest_stage      {quest_id, stage_id}               — the active row stands on that stage
    quest_ending     {quest_id, stage_id}               — a ``completed`` row finished on that ending
    has_item         {item_id, quantity=1}              — bag count (``character_inventory`` only) >= quantity
  fail conditions only (FEAT-221 §3.2.1, together with has_item / quest_completed / quest_ending /
  reputation_tier — ``FAIL_CONDITION_KINDS``):
    npc_dead         {npc_id}                           — ``characters.npc_status = 'dead'`` (a deleted NPC is
                                                          broken = unmet: a failure never comes from missing data)
    jailed           {}                                 — ``characters.jailed_until`` in the future (FEAT-198)
  world memory (FEAT-227 — dialogue options, board access, fail conditions, quest take conditions):
    world_quest_closed {quest_id}                        — the world quest is closed (any way: turn-in, target
                                                          gone, admin)
    world_quest_ending {quest_id, stage_id}              — closed by a turn-in that reached that ending
    unique_mob_dead    {mob_template_id}                 — the unique mob has an un-reset death
                                                          (character-service ``unique_mob_deaths``)
  character identity / titles (FEAT-251 — dialogue options, board access, quest take conditions; NOT fail
  conditions: these never change during a quest):
    char_sex         {sex}                              — ``characters.sex`` == sex ('male' | 'female' | 'genderless')
    char_class       {class_ids}                        — ``characters.id_class`` in class_ids («Воин или Плут»)
    char_race        {race_ids, subrace_ids}            — ``id_race`` in race_ids OR ``id_subrace`` in subrace_ids
    has_title        {title_id}                         — a ``character_titles`` row (held, equipped or not; a
                                                          switched-off title still counts)
    A referenced class / race / subrace / title that no longer exists is broken (unmet); a character without a
    class / subrace value is simply unmet. The identity kinds (``IDENTITY_KINDS``) can never become true for a
    character who fails them — FEAT-249 leads skip such quests (``quest_leads.gate_details`` -> «never»).
  virtual (FEAT-221 §3.4.2, never stored — shown on the NPC board of a party quest):
    party_leader     {}                                 — the character leads a party of >= 2 accepted members
  every record may carry ``not: true`` — the result is flipped and the negative text is used.

Dialogue texts name the state («задание «X» выполнено» / «… ещё не выполнено»); a faction quest is «секретное
задание» (its stage / ending titles are not shown either). A referenced quest / stage / item that no longer
exists makes a dialogue condition UNMET whatever ``not`` says (an admin warning names it).

Unknown tier codes and a reputation requirement without a resolvable region are OPEN and not listed (same
rule as the FEAT-197 / FEAT-199 gates). Texts are Russian, without the «Нужно: » prefix; a prerequisite that
is a faction quest is named «предыдущее задание» (secret factions' quests must not leak).

All reads are lazy and cached per ``RequirementContext`` (one context per character and request): a whole
NPC list / dialogue node costs at most one query per kind (``prefetch`` batches the ids of many lists). Read-only, no HTTP — safe inside any transaction.
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import fame_read
import party_read
import quest_anchor
import reputation_core as rc
import reputation_read

logger = logging.getLogger(__name__)

REQ_QUEST_COMPLETED = "quest_completed"
REQ_MIN_LEVEL = "min_level"
REQ_REPUTATION_TIER = "reputation_tier"
REQ_FAME_TIER = "fame_tier"
REQUIREMENT_KINDS = (REQ_QUEST_COMPLETED, REQ_MIN_LEVEL, REQ_REPUTATION_TIER, REQ_FAME_TIER)
# FEAT-220 §3.3: dialogue option conditions (quest-take requirements keep using only the four above)
REQ_QUEST_ACTIVE = "quest_active"
REQ_QUEST_STAGE = "quest_stage"
REQ_QUEST_ENDING = "quest_ending"
REQ_HAS_ITEM = "has_item"
# FEAT-227: world memory (true or false for everybody alike)
REQ_WORLD_QUEST_CLOSED = "world_quest_closed"
REQ_WORLD_QUEST_ENDING = "world_quest_ending"
REQ_UNIQUE_MOB_DEAD = "unique_mob_dead"
WORLD_KINDS = (REQ_WORLD_QUEST_CLOSED, REQ_WORLD_QUEST_ENDING, REQ_UNIQUE_MOB_DEAD)
# FEAT-251: character identity (never changes) + held titles
REQ_CHAR_SEX = "char_sex"
REQ_CHAR_CLASS = "char_class"
REQ_CHAR_RACE = "char_race"
REQ_HAS_TITLE = "has_title"
IDENTITY_KINDS = (REQ_CHAR_SEX, REQ_CHAR_CLASS, REQ_CHAR_RACE)
CHARACTER_KINDS = IDENTITY_KINDS + (REQ_HAS_TITLE,)
# keep equal to schemas.DIALOGUE_CONDITION_KINDS (a kind missing on one side saves but never evaluates)
DIALOGUE_CONDITION_KINDS = REQUIREMENT_KINDS + (REQ_QUEST_ACTIVE, REQ_QUEST_STAGE, REQ_QUEST_ENDING, REQ_HAS_ITEM) \
    + WORLD_KINDS + CHARACTER_KINDS
QUEST_KINDS = (REQ_QUEST_COMPLETED, REQ_QUEST_ACTIVE, REQ_QUEST_STAGE, REQ_QUEST_ENDING,
               REQ_WORLD_QUEST_CLOSED, REQ_WORLD_QUEST_ENDING)
STAGE_KINDS = (REQ_QUEST_STAGE, REQ_QUEST_ENDING, REQ_WORLD_QUEST_ENDING)
# FEAT-221 §3.2.1: fail conditions (any-of) — two new kinds + the FEAT-219/220 records that make sense there
REQ_NPC_DEAD = "npc_dead"
REQ_JAILED = "jailed"
FAIL_CONDITION_KINDS = (REQ_NPC_DEAD, REQ_JAILED, REQ_HAS_ITEM, REQ_QUEST_COMPLETED, REQ_QUEST_ENDING,
                        REQ_REPUTATION_TIER) + WORLD_KINDS  # FEAT-227 (world kinds: never personal)
# per-character kinds fail only that participant's row of a party run; world kinds are true for everyone
FAIL_PERSONAL_KINDS = (REQ_JAILED, REQ_HAS_ITEM, REQ_REPUTATION_TIER)
# FEAT-221 §3.4.2: virtual take requirement of a party quest (never stored)
REQ_PARTY_LEADER = "party_leader"
PARTY_LEADER_MIN_MEMBERS = 2  # = quest_party.PARTY_QUEST_MIN_PARTICIPANTS (no import: quest_party is above)
NEGATE_KEY = "not"

LOCKED_PREFIX = "Нужно: "
LOCKED_SEPARATOR = "; "
TEXT_LEVEL = "уровень {level}"
TEXT_QUEST = "задание «{title}»"
TEXT_QUEST_HIDDEN = "предыдущее задание"
TEXT_REPUTATION = "репутация в крае: {name}"
TEXT_FAME = "слава: {name}"
# FEAT-220: dialogue texts (positive / with `not`)
TEXT_QUEST_SECRET = "секретное задание"
TEXT_QUEST_DONE = "{quest} выполнено"
TEXT_QUEST_NOT_DONE = "{quest} ещё не выполнено"
TEXT_QUEST_ACTIVE = "взято {quest}"
TEXT_QUEST_NOT_ACTIVE = "{quest} не взято"
TEXT_QUEST_STAGE = "{quest}: этап «{stage}»"
TEXT_QUEST_NOT_STAGE = "{quest} не на этапе «{stage}»"
TEXT_QUEST_STAGE_SECRET = "{quest}: нужный этап"
TEXT_QUEST_NOT_STAGE_SECRET = "{quest} не на нужном этапе"
TEXT_QUEST_ENDING = "{quest} завершено: «{ending}»"
TEXT_QUEST_NOT_ENDING = "{quest} не завершено так: «{ending}»"
TEXT_QUEST_ENDING_SECRET = "{quest} завершено нужным образом"
TEXT_QUEST_NOT_ENDING_SECRET = "{quest} завершено не так"
TEXT_ITEM = "предмет «{name}»"
TEXT_ITEM_QTY = "предмет «{name}» ×{qty}"
TEXT_NO_ITEM = "нет предмета «{name}»"
TEXT_ITEM_LESS = "предмета «{name}» меньше {qty}"
TEXT_LEVEL_BELOW = "уровень ниже {level}"
TEXT_REPUTATION_BELOW = "репутация в крае ниже: {name}"
TEXT_FAME_BELOW = "слава ниже: {name}"
# FEAT-245: where an unmet required quest is given (appended to the «задание «X»» line as `source_hint`)
TEXT_SOURCE_NPC = "Где взять: {location} — {npc}"
TEXT_SOURCE_BOARD = "Где взять: {location} — доска «{board}»"
TEXT_SOURCE_PLACE = "Где взять: {location}"
SOURCE_NPC, SOURCE_BOARD, SOURCE_PLACE = "npc", "board", "place"  # = schemas.QUEST_SOURCE_* (no import here)
TEXT_UNAVAILABLE = "условие больше не выполнимо"  # a dangling reference (quest / stage / item deleted)
# FEAT-221
TEXT_NPC_DEAD = "погиб «{name}»"
TEXT_NPC_ALIVE = "«{name}» жив"
TEXT_JAILED = "вы попали в тюрьму"
TEXT_NOT_JAILED = "вы не в тюрьме"
TEXT_PARTY_LEADER = "лидер отряда (от {count} участников)"
TEXT_NOT_PARTY_LEADER = "не лидер отряда"
NPC_STATUS_DEAD = "dead"
# FEAT-227: world memory texts (a faction quest is «секретное событие»)
TEXT_EVENT_SECRET = "секретное событие"
TEXT_EVENT = "«{title}»"
TEXT_WORLD_CLOSED = "свершилось: {event}"
TEXT_WORLD_NOT_CLOSED = "ещё не свершилось: {event}"
TEXT_WORLD_ENDING = "{event} завершилось: «{ending}»"
TEXT_WORLD_NOT_ENDING = "{event} завершилось не так"
TEXT_WORLD_ENDING_SECRET = "{event} завершилось нужным образом"
TEXT_MOB_DEAD = "повержен «{name}»"
TEXT_MOB_ALIVE = "«{name}» ещё жив"
WORLD_STATUS_CLOSED = "closed"
# FEAT-251: character identity / titles
SEX_TEXT = {"male": "мужской", "female": "женский", "genderless": "бесполый"}
CLASS_IDS_MAX = 5
RACE_IDS_MAX = 10
SUBRACE_IDS_MAX = 20
TEXT_SEX = "пол: {sex}"
TEXT_NOT_SEX = "пол не {sex}"
TEXT_CLASS = "класс: {names}"
TEXT_NOT_CLASS = "класс не {names}"
TEXT_RACE = "раса: {names}"
TEXT_NOT_RACE = "раса не {names}"
TEXT_SUBRACE = "подраса: {names}"
TEXT_NOT_SUBRACE = "подраса не {names}"
TEXT_ANY_OF_JOIN = " или "        # «Воин или Плут»
TEXT_NONE_OF_JOIN = " и не "      # «не Воин и не Плут»
TEXT_RACE_PART_JOIN = " или "     # «раса: Эльф или подраса: Лесной эльф»
TEXT_NOT_RACE_PART_JOIN = " и "   # «раса не Эльф и подраса не Лесной эльф»
TEXT_TITLE = "титул «{name}»"
TEXT_NO_TITLE = "нет титула «{name}»"
WORLD_CLOSED_BY_TURN_IN = "turn_in"

MIN_LEVEL_FLOOR = 1  # every character has level >= 1: «уровень 1» is not a requirement worth listing


@dataclass(frozen=True)
class Requirement:
    kind: str
    params: dict = field(default_factory=dict)


@dataclass(frozen=True)
class RequirementResult:
    kind: str
    text: str
    met: bool
    source_hint: Optional[str] = None  # FEAT-245: «Где взять: …» of an unmet required quest

    def as_dict(self) -> dict:
        out = {"kind": self.kind, "text": self.text, "met": self.met}
        if self.source_hint:  # the key exists only when there is a hint
            out["source_hint"] = self.source_hint
        return out


@dataclass(frozen=True)
class _Outcome:
    """What an evaluator found: `met` before negation, the positive / negative texts; `broken` = a referenced
    quest / stage / item is gone (unmet whatever `not` says)."""
    met: bool
    text: str
    text_not: str = ""
    broken: bool = False


def requirement_from_dict(raw: dict, allowed: Sequence[str] = REQUIREMENT_KINDS) -> Optional[Requirement]:
    """A stored JSON record ``{"kind": ..., ...params}`` -> Requirement (None for a kind outside `allowed`).
    ``not`` stays in the params."""
    if not isinstance(raw, dict) or raw.get("kind") not in allowed:
        return None
    return Requirement(raw["kind"], {k: v for k, v in raw.items() if k != "kind"})


def _int(value) -> Optional[int]:
    """A positive int id / amount from stored JSON, None when absent or malformed."""
    try:
        if value is None or isinstance(value, bool):
            return None
        number = int(value)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


def _in(prefix: str, ids: Sequence[int]) -> Tuple[str, dict]:
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


class RequirementContext:
    """The character's state, read lazily once per kind (and once per region / NPC)."""

    def __init__(self, session: AsyncSession, character_id: int, now: Optional[datetime] = None):
        self.session = session
        self.character_id = int(character_id)
        # FEAT-221: the moment `jailed` is judged at (naive UTC; a seam for tests / the sweep)
        self.now = now or datetime.now(timezone.utc).replace(tzinfo=None)
        self._level: Optional[int] = None
        self._completed: Optional[set] = None
        self._quest_infos: Dict[int, Tuple[Optional[str], Optional[int]]] = {}
        self._fame: Optional[fame_read.FameGates] = None
        self._rep_tiers: Optional[List[rc.Tier]] = None
        self._rep_values: Dict[int, int] = {}
        self._npc_regions: Dict[int, Optional[int]] = {}
        self._board_regions: Dict[int, Optional[int]] = {}  # FEAT-222
        self._anchor_regions: Dict[tuple, Optional[int]] = {}  # FEAT-223 (by AnchorRef)
        self._location: Optional[int] = None
        self._location_read = False
        # FEAT-220 (dialogue conditions)
        self._active: Optional[Dict[int, Tuple[int, Optional[int]]]] = None
        self._endings: Optional[set] = None
        self._stages: Dict[int, Optional[tuple]] = {}
        self._items: Dict[int, Optional[str]] = {}
        self._held: Dict[int, int] = {}
        # FEAT-221 (fail conditions, party quests)
        self._npcs: Dict[int, Optional[Tuple[str, bool]]] = {}
        self._jailed_until: Optional[datetime] = None
        self._jailed_read = False
        self._party: Optional[party_read.PartyInfo] = None
        self._party_read = False
        # FEAT-227 (world memory)
        self._world: Dict[int, Optional[Tuple[str, Optional[str], Optional[int]]]] = {}
        self._mobs: Dict[int, Optional[Tuple[str, bool]]] = {}
        # FEAT-245: «Где взять: …» per required quest (None = no hint)
        self._source_hints: Dict[int, Optional[str]] = {}
        # FEAT-251: identity (sex, id_class, id_race, id_subrace), reference names, held titles
        self._identity: Optional[Tuple[Optional[str], Optional[int], Optional[int], Optional[int]]] = None
        self._class_names: Dict[int, Optional[str]] = {}
        self._race_names: Dict[int, Optional[str]] = {}
        self._subrace_names: Dict[int, Optional[str]] = {}
        self._title_names: Dict[int, Optional[str]] = {}
        self._held_titles: Optional[set] = None

    async def identity(self) -> Tuple[Optional[str], Optional[int], Optional[int], Optional[int]]:
        """FEAT-251: (sex, id_class, id_race, id_subrace) of the character, read once. Deliberately NOT wrapped
        in a blanket except: a failing read is a bug, never an «open» condition."""
        if self._identity is None:
            row = (await self.session.execute(
                text("SELECT sex, id_class, id_race, id_subrace FROM characters WHERE id = :cid"),
                {"cid": self.character_id})).first()
            if row is None:
                self._identity = (None, None, None, None)
            else:
                self._identity = (row[0], _int(row[1]), _int(row[2]), _int(row[3]))
        return self._identity

    async def _names(self, cache: Dict[int, Optional[str]], table: str, id_column: str, prefix: str,
                     ids: Iterable[int]) -> Dict[int, Optional[str]]:
        """{id: name | None (row gone)} of a reference table — missing ids fetched in one query. `table` /
        `id_column` are module constants, never user input."""
        missing = sorted({int(i) for i in ids} - set(cache))
        if missing:
            placeholders, params = _in(prefix, missing)
            rows = (await self.session.execute(
                text(f"SELECT {id_column}, name FROM {table} WHERE {id_column} IN ({placeholders})"),
                params)).fetchall()
            found = {int(r[0]): (r[1] or "") for r in rows}
            for i in missing:
                cache[i] = found.get(i)
        return cache

    async def class_names(self, ids: Iterable[int]) -> Dict[int, Optional[str]]:
        return await self._names(self._class_names, "classes", "id_class", "rcl", ids)

    async def race_names(self, ids: Iterable[int]) -> Dict[int, Optional[str]]:
        return await self._names(self._race_names, "races", "id_race", "rra", ids)

    async def subrace_names(self, ids: Iterable[int]) -> Dict[int, Optional[str]]:
        return await self._names(self._subrace_names, "subraces", "id_subrace", "rsr", ids)

    async def title_names(self, ids: Iterable[int]) -> Dict[int, Optional[str]]:
        """Title names; an unreadable `titles` table (logged) reads as «every title gone» = broken = unmet."""
        try:
            return await self._names(self._title_names, "titles", "id_title", "rti", ids)
        except SQLAlchemyError as exc:
            logger.warning("titles недоступна: %s", exc)
            for i in ids:
                self._title_names.setdefault(int(i), None)
            return self._title_names

    async def held_titles(self) -> set:
        """FEAT-251: ids of every title the character holds (equipped or not), read once. An unreadable table
        (logged) reads as «no titles» — unmet, never a false «met»."""
        if self._held_titles is None:
            try:
                rows = (await self.session.execute(
                    text("SELECT title_id FROM character_titles WHERE character_id = :cid"),
                    {"cid": self.character_id})).fetchall()
                self._held_titles = {int(r[0]) for r in rows}
            except SQLAlchemyError as exc:
                logger.warning("character_titles недоступна: %s", exc)
                self._held_titles = set()
        return self._held_titles

    async def level(self) -> int:
        if self._level is None:
            row = (await self.session.execute(
                text("SELECT level FROM characters WHERE id = :cid"), {"cid": self.character_id})).first()
            self._level = int(row[0]) if row is not None and row[0] is not None else MIN_LEVEL_FLOOR
        return self._level

    async def completed_quest_ids(self) -> set:
        if self._completed is None:
            rows = (await self.session.execute(
                text("SELECT DISTINCT quest_id FROM character_quests "
                     "WHERE character_id = :cid AND status = 'completed'"),
                {"cid": self.character_id})).fetchall()
            self._completed = {int(r[0]) for r in rows}
        return self._completed

    async def quest_infos(self, quest_ids: Iterable[int]) -> Dict[int, Tuple[Optional[str], Optional[int]]]:
        """{quest_id: (title, faction_id)} — missing ids are fetched in one query."""
        missing = sorted({int(q) for q in quest_ids} - set(self._quest_infos))
        if missing:
            placeholders = ", ".join(f":rq{i}" for i in range(len(missing)))
            params = {f"rq{i}": q for i, q in enumerate(missing)}
            rows = (await self.session.execute(
                text(f"SELECT id, title, faction_id FROM quests WHERE id IN ({placeholders})"), params)).fetchall()
            found = {int(r[0]): (r[1], r[2]) for r in rows}
            for q in missing:
                self._quest_infos[q] = found.get(q, (None, None))
        return self._quest_infos

    async def source_hints(self, quest_ids: Iterable[int]) -> Dict[int, Optional[str]]:
        """FEAT-245: {quest_id: «Где взять: …» | None} — missing ids fetched in ONE query (quest + giver NPC +
        board + place, each with its location). No hint (None) when the quest is gone, inactive, closed for the
        world, a faction quest (its title is masked too), marked «Скрыть, где берут» (`hide_source_hint`), a
        hidden «находка» (`discovery_hidden_until_met`), from an item / personal / board-less source, or when the
        giver NPC is dead / unplaced, or the board is inactive / a faction board. Read-only; an unreadable
        table reads as «no hint» (a hint is never worth a failed page)."""
        missing = sorted({int(q) for q in quest_ids} - set(self._source_hints))
        if not missing:
            return self._source_hints
        placeholders, params = _in("rsh", missing)
        try:
            rows = (await self.session.execute(text(f"""
                SELECT q.id, q.is_active, q.hide_source_hint, q.faction_id, q.world_closed_at, q.source_type,
                       q.discovery_hidden_until_met,
                       n.name, n.is_npc, n.npc_status, nl.name,
                       b.name, b.is_active, b.faction_id, bl.name,
                       pl.name
                FROM quests q
                LEFT JOIN characters n ON q.source_type = '{SOURCE_NPC}' AND n.id = q.npc_id
                LEFT JOIN Locations nl ON nl.id = n.current_location_id
                LEFT JOIN quest_boards b ON q.source_type = '{SOURCE_BOARD}' AND b.id = q.board_id
                LEFT JOIN Locations bl ON bl.id = b.location_id
                LEFT JOIN Locations pl ON q.source_type = '{SOURCE_PLACE}' AND pl.id = q.place_location_id
                WHERE q.id IN ({placeholders})
            """), params)).fetchall()
        except SQLAlchemyError as exc:
            logger.warning("Подсказка «где взять» недоступна: %s", exc)
            rows = []
        found = {int(r[0]): _source_hint_text(r) for r in rows}
        for q in missing:
            self._source_hints[q] = found.get(q)
        return self._source_hints

    async def active_quests(self) -> Dict[int, Tuple[int, Optional[int]]]:
        """{quest_id: (character_quest_id, current_stage_id)} of the character's ACTIVE quests. FEAT-221: an
        overdue row (deadline passed at `now`, not formally failed yet) is not active."""
        if self._active is None:
            rows = (await self.session.execute(
                text("SELECT quest_id, id, current_stage_id FROM character_quests "
                     "WHERE character_id = :cid AND status = 'active' "
                     "AND (deadline_at IS NULL OR deadline_at > :now) ORDER BY id"),
                {"cid": self.character_id, "now": self.now})).fetchall()
            self._active = {int(r[0]): (int(r[1]), int(r[2]) if r[2] is not None else None) for r in rows}
        return self._active

    async def completed_endings(self) -> set:
        """{(quest_id, ending_stage_id)} of the character's completed staged quests."""
        if self._endings is None:
            rows = (await self.session.execute(
                text("SELECT DISTINCT quest_id, ending_stage_id FROM character_quests "
                     "WHERE character_id = :cid AND status = 'completed' AND ending_stage_id IS NOT NULL"),
                {"cid": self.character_id})).fetchall()
            self._endings = {(int(r[0]), int(r[1])) for r in rows}
        return self._endings

    async def stages(self, stage_ids: Iterable[int]) -> Dict[int, Optional[tuple]]:
        """{stage_id: (quest_id, title, ending_title, is_ending) | None} — missing ids fetched in one query."""
        missing = sorted({int(s) for s in stage_ids} - set(self._stages))
        if missing:
            placeholders, params = _in("rs", missing)
            rows = (await self.session.execute(
                text(f"SELECT id, quest_id, title, ending_title, is_ending FROM quest_stages "
                     f"WHERE id IN ({placeholders})"), params)).fetchall()
            found = {int(r[0]): (int(r[1]), r[2], r[3], bool(r[4])) for r in rows}
            for sid in missing:
                self._stages[sid] = found.get(sid)
        return self._stages

    async def item_names(self, item_ids: Iterable[int]) -> Dict[int, Optional[str]]:
        """{item_id: name | None (item gone)} — missing ids fetched in one query."""
        missing = sorted({int(i) for i in item_ids} - set(self._items))
        if missing:
            placeholders, params = _in("ri", missing)
            rows = (await self.session.execute(
                text(f"SELECT id, name FROM items WHERE id IN ({placeholders})"), params)).fetchall()
            found = {int(r[0]): (r[1] or "") for r in rows}
            for iid in missing:
                self._items[iid] = found.get(iid)
        return self._items

    async def held(self, item_ids: Iterable[int]) -> Dict[int, int]:
        """{item_id: count in the BAG} (``character_inventory`` only — the same rule as ``collect``; equipment,
        camp backpack, house and auction do not count). Missing ids fetched in one grouped query."""
        missing = sorted({int(i) for i in item_ids} - set(self._held))
        if missing:
            placeholders, params = _in("rh", missing)
            params["cid"] = self.character_id
            rows = (await self.session.execute(
                text(f"SELECT item_id, COALESCE(SUM(quantity), 0) FROM character_inventory "
                     f"WHERE character_id = :cid AND item_id IN ({placeholders}) GROUP BY item_id"),
                params)).fetchall()
            found = {int(r[0]): int(r[1] or 0) for r in rows}
            for iid in missing:
                self._held[iid] = found.get(iid, 0)
        return self._held

    async def npc_states(self, npc_ids: Iterable[int]) -> Dict[int, Optional[Tuple[str, bool]]]:
        """{npc_id: (name, is_dead) | None (no such NPC)} — missing ids fetched in one query."""
        missing = sorted({int(n) for n in npc_ids} - set(self._npcs))
        if missing:
            placeholders, params = _in("rn", missing)
            rows = (await self.session.execute(
                text(f"SELECT id, name, npc_status FROM characters WHERE is_npc = 1 AND id IN ({placeholders})"),
                params)).fetchall()
            found = {int(r[0]): (r[1] or "", r[2] == NPC_STATUS_DEAD) for r in rows}
            for nid in missing:
                self._npcs[nid] = found.get(nid)
        return self._npcs

    async def world_states(self, quest_ids: Iterable[int]) -> Dict[int, Optional[Tuple[str, Optional[str], Optional[int]]]]:
        """FEAT-227: {quest_id: (status, closed_by, ending_stage_id) | None (no state row = open)} — missing ids
        fetched in one query. An unreadable table reads as «open» (a world event never comes from missing data)."""
        missing = sorted({int(q) for q in quest_ids} - set(self._world))
        if missing:
            placeholders, params = _in("rw", missing)
            try:
                rows = (await self.session.execute(
                    text(f"SELECT quest_id, status, closed_by, ending_stage_id FROM world_quest_states "
                         f"WHERE quest_id IN ({placeholders})"), params)).fetchall()
            except SQLAlchemyError as exc:
                logger.warning("world_quest_states недоступна: %s", exc)
                rows = []
            found = {int(r[0]): (r[1], r[2], int(r[3]) if r[3] is not None else None) for r in rows}
            for qid in missing:
                self._world[qid] = found.get(qid)
        return self._world

    async def mob_states(self, template_ids: Iterable[int]) -> Dict[int, Optional[Tuple[str, bool]]]:
        """FEAT-227: {template_id: (name, dead) | None (no such template)} — two queries for the missing ids
        (templates, then the un-reset deaths). A missing death table reads as «alive»."""
        missing = sorted({int(t) for t in template_ids} - set(self._mobs))
        if missing:
            placeholders, params = _in("rm", missing)
            try:
                rows = (await self.session.execute(
                    text(f"SELECT id, name FROM mob_templates WHERE id IN ({placeholders})"), params)).fetchall()
            except SQLAlchemyError as exc:
                logger.warning("mob_templates недоступна: %s", exc)
                rows = []
            names = {int(r[0]): (r[1] or "") for r in rows}
            dead: set = set()
            if names:
                d_placeholders, d_params = _in("rd", sorted(names))
                try:
                    dead = {int(r[0]) for r in (await self.session.execute(
                        text(f"SELECT DISTINCT mob_template_id FROM unique_mob_deaths WHERE reset_at IS NULL "
                             f"AND mob_template_id IN ({d_placeholders})"), d_params)).fetchall()}
                except SQLAlchemyError as exc:
                    logger.warning("unique_mob_deaths недоступна: %s", exc)
            for tid in missing:
                self._mobs[tid] = (names[tid], tid in dead) if tid in names else None
        return self._mobs

    async def jailed_until(self) -> Optional[datetime]:
        """``characters.jailed_until`` (naive UTC) or None. A missing column (character-service migration not
        applied yet) reads as "not jailed" — a failure never comes from missing data."""
        if not self._jailed_read:
            self._jailed_read = True
            try:
                row = (await self.session.execute(
                    text("SELECT jailed_until FROM characters WHERE id = :cid"), {"cid": self.character_id})).first()
            except SQLAlchemyError as exc:
                logger.warning("characters.jailed_until недоступен: %s", exc)
                row = None
            self._jailed_until = _naive_utc(row[0]) if row is not None else None
        return self._jailed_until

    async def party(self) -> Optional["party_read.PartyInfo"]:
        """The character's accepted party (FEAT-221), read once."""
        if not self._party_read:
            self._party_read = True
            self._party = await party_read.party_of(self.session, self.character_id)
        return self._party

    async def fame(self) -> fame_read.FameGates:
        if self._fame is None:
            tiers = await fame_read.load_fame_tiers(self.session)
            self._fame = fame_read.FameGates(await fame_read.fame_value(self.session, self.character_id), tiers)
        return self._fame

    async def reputation_tiers(self) -> List[rc.Tier]:
        if self._rep_tiers is None:
            self._rep_tiers = await reputation_read.load_tiers(self.session)
        return self._rep_tiers

    async def reputation_value(self, region_id: int) -> int:
        if region_id not in self._rep_values:
            self._rep_values[region_id] = await reputation_read.effective_value(
                self.session, self.character_id, region_id)
        return self._rep_values[region_id]

    async def npc_region(self, npc_id: Optional[int]) -> Optional[int]:
        """Region of the NPC's current location (None without NPC / location / region)."""
        if not npc_id:
            return None
        npc_id = int(npc_id)
        if npc_id not in self._npc_regions:
            _code, location_id = await reputation_read.npc_gate(self.session, npc_id)
            self._npc_regions[npc_id] = await reputation_read.location_region(self.session, location_id)
        return self._npc_regions[npc_id]

    async def quest_region(self, npc_id: Optional[int], board_id: Optional[int] = None) -> Optional[int]:
        """FEAT-222 D5: region of the quest anchor — the NPC's region when an NPC is given (exactly
        `npc_region`), else the board location's region (cached per board), else None."""
        if npc_id:
            return await self.npc_region(npc_id)
        if not board_id:
            return None
        board_id = int(board_id)
        if board_id not in self._board_regions:
            location_id = await quest_anchor.anchor_location_id(self.session, None, board_id)
            self._board_regions[board_id] = await reputation_read.location_region(self.session, location_id)
        return self._board_regions[board_id]

    async def character_location(self) -> Optional[int]:
        """FEAT-223: the character's current location (read once)."""
        if not self._location_read:
            row = (await self.session.execute(
                text("SELECT current_location_id FROM characters WHERE id = :id"),
                {"id": self.character_id})).first()
            self._location = int(row[0]) if row is not None and row[0] is not None else None
            self._location_read = True
        return self._location

    async def anchor_region(self, params: dict) -> Optional[int]:
        """FEAT-223 D15: region of the quest anchor carried by the params — item / place quests through
        ``quest_anchor.AnchorRef`` (an item quest turned in from the journal and not taken yet judges the
        character's current location), everything else exactly as ``quest_region`` (FEAT-222)."""
        ref = quest_anchor.ref_from_params(params)
        if ref is None:
            return await self.quest_region(params.get("npc_id"), params.get("board_id"))
        if quest_anchor.item_needs_row_anchor(ref) and ref.row_anchor_location_id is None:
            ref = ref._replace(row_anchor_location_id=await self.character_location())
        if ref not in self._anchor_regions:
            location_id = await quest_anchor.anchor_location(self.session, ref)
            self._anchor_regions[ref] = await reputation_read.location_region(self.session, location_id)
        return self._anchor_regions[ref]


def _source_hint_text(row) -> Optional[str]:
    """FEAT-245: one `source_hints` row -> «Где взять: …» or None (see `RequirementContext.source_hints`)."""
    (_qid, is_active, hide, faction_id, world_closed_at, source_type, discovery_hidden,
     npc_name, is_npc, npc_status, npc_location, board_name, board_active, board_faction, board_location,
     place_location) = row
    if not is_active or hide or faction_id or world_closed_at is not None:
        return None
    if source_type == SOURCE_NPC:
        if not npc_name or not is_npc or npc_status == NPC_STATUS_DEAD or not npc_location:
            return None
        return TEXT_SOURCE_NPC.format(location=npc_location, npc=npc_name)
    if source_type == SOURCE_BOARD:
        if not board_name or not board_active or board_faction or not board_location:
            return None
        return TEXT_SOURCE_BOARD.format(location=board_location, board=board_name)
    if source_type == SOURCE_PLACE:
        if discovery_hidden or not place_location:
            return None
        return TEXT_SOURCE_PLACE.format(location=place_location)
    return None  # item / personal: given nowhere in particular


def _naive_utc(value) -> Optional[datetime]:
    """A DATETIME column value (aiomysql: datetime; SQLite: ISO string) as naive UTC, None when unreadable."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        value = (value - value.utcoffset()).replace(tzinfo=None)
    return value


# ----------------------------------------------------------------------------------------------- evaluators

def _negated(params: dict) -> bool:
    return params.get(NEGATE_KEY) is True


async def _quest_label(ctx: RequirementContext, quest_id: int, dialogue: bool) -> Tuple[Optional[str], bool]:
    """(label, secret): «задание «X»» / «секретное задание» (dialogue) or «предыдущее задание» (take
    requirements) for a faction or unknown quest. Label None = the quest no longer exists."""
    title, faction_id = (await ctx.quest_infos([quest_id]))[quest_id]
    if title and not faction_id:
        return TEXT_QUEST.format(title=title), False
    hidden = TEXT_QUEST_SECRET if dialogue else TEXT_QUEST_HIDDEN
    return (hidden if title else None), True


def _broken(text_: str = TEXT_UNAVAILABLE) -> _Outcome:
    return _Outcome(False, text_, text_, broken=True)


async def _eval_quest_completed(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    quest_id = _int(params.get("quest_id"))
    if quest_id is None:
        return _broken()
    label, _secret = await _quest_label(ctx, quest_id, dialogue)
    met = quest_id in await ctx.completed_quest_ids()
    if not dialogue:  # FEAT-219 take requirement: the label alone
        return _Outcome(met, label or TEXT_QUEST_HIDDEN)
    if label is None:
        return _broken()
    return _Outcome(met, TEXT_QUEST_DONE.format(quest=label), TEXT_QUEST_NOT_DONE.format(quest=label))


async def _eval_quest_active(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    quest_id = _int(params.get("quest_id"))
    label = (await _quest_label(ctx, quest_id, True))[0] if quest_id is not None else None
    if label is None:
        return _broken()
    met = quest_id in await ctx.active_quests()
    return _Outcome(met, TEXT_QUEST_ACTIVE.format(quest=label), TEXT_QUEST_NOT_ACTIVE.format(quest=label))


async def _quest_and_stage(ctx: RequirementContext, params: dict):
    """(quest_id, stage_id, label, secret, stage row) or None when the quest / stage (of that quest) is gone."""
    quest_id, stage_id = _int(params.get("quest_id")), _int(params.get("stage_id"))
    if quest_id is None or stage_id is None:
        return None
    label, secret = await _quest_label(ctx, quest_id, True)
    stage = (await ctx.stages([stage_id]))[stage_id]
    if label is None or stage is None or stage[0] != quest_id:
        return None
    return quest_id, stage_id, label, secret, stage


async def _eval_quest_stage(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    found = await _quest_and_stage(ctx, params)
    if found is None:
        return _broken()
    quest_id, stage_id, label, secret, stage = found
    active = (await ctx.active_quests()).get(quest_id)
    met = active is not None and active[1] == stage_id
    if secret:
        return _Outcome(met, TEXT_QUEST_STAGE_SECRET.format(quest=label),
                        TEXT_QUEST_NOT_STAGE_SECRET.format(quest=label))
    return _Outcome(met, TEXT_QUEST_STAGE.format(quest=label, stage=stage[1]),
                    TEXT_QUEST_NOT_STAGE.format(quest=label, stage=stage[1]))


async def _eval_quest_ending(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    found = await _quest_and_stage(ctx, params)
    if found is None:
        return _broken()
    quest_id, stage_id, label, secret, stage = found
    met = (quest_id, stage_id) in await ctx.completed_endings()
    if secret:
        return _Outcome(met, TEXT_QUEST_ENDING_SECRET.format(quest=label),
                        TEXT_QUEST_NOT_ENDING_SECRET.format(quest=label))
    ending = stage[2] or stage[1]
    return _Outcome(met, TEXT_QUEST_ENDING.format(quest=label, ending=ending),
                    TEXT_QUEST_NOT_ENDING.format(quest=label, ending=ending))


async def _eval_has_item(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    item_id = _int(params.get("item_id"))
    if item_id is None:
        return _broken()
    quantity = _int(params.get("quantity")) or 1
    name = (await ctx.item_names([item_id]))[item_id]
    if name is None:
        return _broken()
    met = (await ctx.held([item_id]))[item_id] >= quantity
    if quantity > 1:
        return _Outcome(met, TEXT_ITEM_QTY.format(name=name, qty=quantity), TEXT_ITEM_LESS.format(name=name, qty=quantity))
    return _Outcome(met, TEXT_ITEM.format(name=name), TEXT_NO_ITEM.format(name=name))


async def _eval_min_level(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    level = _int(params.get("level")) or MIN_LEVEL_FLOOR
    if level <= MIN_LEVEL_FLOOR and not _negated(params):
        return None
    return _Outcome(await ctx.level() >= level, TEXT_LEVEL.format(level=level),
                    TEXT_LEVEL_BELOW.format(level=level))


async def _eval_reputation_tier(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    code = params.get("tier")
    if not code:
        return None
    region_id = params.get("region_id") or await ctx.anchor_region(params)
    if not region_id:
        return None  # a quest giver / dialogue NPC without a region = no reputation gate (FEAT-197)
    tiers = await ctx.reputation_tiers()
    tier = rc.tier_by_code(code, tiers)
    if tier is None:
        return None
    met = rc.meets(await ctx.reputation_value(int(region_id)), code, tiers)
    return _Outcome(met, TEXT_REPUTATION.format(name=tier.name), TEXT_REPUTATION_BELOW.format(name=tier.name))


async def _eval_fame_tier(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    code = params.get("tier")
    if not code:
        return None
    gates = await ctx.fame()
    tier = fame_read.tier_by_code(code, gates.tiers)
    if tier is None:
        return None
    return _Outcome(gates.reason(code) is None, TEXT_FAME.format(name=tier.name),
                    TEXT_FAME_BELOW.format(name=tier.name))


async def _eval_npc_dead(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    npc_id = _int(params.get("npc_id"))
    if npc_id is None:
        return _broken()
    state = (await ctx.npc_states([npc_id]))[npc_id]
    if state is None:
        return _broken()  # a deleted NPC never fails a quest (the admin editor warns)
    name, dead = state
    return _Outcome(dead, TEXT_NPC_DEAD.format(name=name), TEXT_NPC_ALIVE.format(name=name))


async def _eval_jailed(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    until = await ctx.jailed_until()
    return _Outcome(until is not None and until > ctx.now, TEXT_JAILED, TEXT_NOT_JAILED)


async def _eval_party_leader(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    party = await ctx.party()
    met = (party is not None and party.leader_character_id == ctx.character_id
           and len(party.members) >= PARTY_LEADER_MIN_MEMBERS)
    return _Outcome(met, TEXT_PARTY_LEADER.format(count=PARTY_LEADER_MIN_MEMBERS), TEXT_NOT_PARTY_LEADER)


async def _event_label(ctx: RequirementContext, quest_id: Optional[int]) -> Tuple[Optional[str], bool]:
    """FEAT-227: («Title» | «секретное событие» for a faction quest, secret); label None = the quest is gone."""
    if quest_id is None:
        return None, False
    title, faction_id = (await ctx.quest_infos([quest_id]))[quest_id]
    if not title:
        return None, False
    if faction_id:
        return TEXT_EVENT_SECRET, True
    return TEXT_EVENT.format(title=title), False


async def _eval_world_quest_closed(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    quest_id = _int(params.get("quest_id"))
    label, _secret = await _event_label(ctx, quest_id)
    if label is None:
        return _broken()
    state = (await ctx.world_states([quest_id]))[quest_id]
    met = state is not None and state[0] == WORLD_STATUS_CLOSED
    return _Outcome(met, TEXT_WORLD_CLOSED.format(event=label), TEXT_WORLD_NOT_CLOSED.format(event=label))


async def _eval_world_quest_ending(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    quest_id, stage_id = _int(params.get("quest_id")), _int(params.get("stage_id"))
    label, secret = await _event_label(ctx, quest_id)
    stage = (await ctx.stages([stage_id]))[stage_id] if stage_id is not None else None
    if label is None or stage is None or stage[0] != quest_id:
        return _broken()
    state = (await ctx.world_states([quest_id]))[quest_id]
    met = (state is not None and state[0] == WORLD_STATUS_CLOSED and state[1] == WORLD_CLOSED_BY_TURN_IN
           and state[2] == stage_id)
    if secret:
        return _Outcome(met, TEXT_WORLD_ENDING_SECRET.format(event=label), TEXT_WORLD_NOT_ENDING.format(event=label))
    return _Outcome(met, TEXT_WORLD_ENDING.format(event=label, ending=stage[2] or stage[1]),
                    TEXT_WORLD_NOT_ENDING.format(event=label))


async def _eval_unique_mob_dead(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    template_id = _int(params.get("mob_template_id"))
    if template_id is None:
        return _broken()
    state = (await ctx.mob_states([template_id]))[template_id]
    if state is None:
        return _broken()  # a deleted template never fires (the admin editor warns)
    name, dead = state
    return _Outcome(dead, TEXT_MOB_DEAD.format(name=name), TEXT_MOB_ALIVE.format(name=name))


def _int_list(value) -> Optional[List[int]]:
    """FEAT-251: a stored id list -> unique positive ints in order; None when not a list or an element is
    malformed (a malformed record is broken, never «met»)."""
    if not isinstance(value, list):
        return None if value is not None else []
    out: List[int] = []
    for raw in value:
        number = _int(raw)
        if number is None:
            return None
        if number not in out:
            out.append(number)
    return out


async def _eval_char_sex(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    sex = params.get("sex")
    if not isinstance(sex, str) or sex not in SEX_TEXT:
        return _broken()
    current = (await ctx.identity())[0]
    return _Outcome(current == sex, TEXT_SEX.format(sex=SEX_TEXT[sex]), TEXT_NOT_SEX.format(sex=SEX_TEXT[sex]))


async def _eval_char_class(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    class_ids = _int_list(params.get("class_ids"))
    if not class_ids:
        return _broken()
    names = await ctx.class_names(class_ids)
    if any(names.get(c) is None for c in class_ids):
        return _broken()
    labels = [names[c] for c in class_ids]
    current = (await ctx.identity())[1]
    return _Outcome(current is not None and current in class_ids,
                    TEXT_CLASS.format(names=TEXT_ANY_OF_JOIN.join(labels)),
                    TEXT_NOT_CLASS.format(names=TEXT_NONE_OF_JOIN.join(labels)))


async def _eval_char_race(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    race_ids, subrace_ids = _int_list(params.get("race_ids")), _int_list(params.get("subrace_ids"))
    if race_ids is None or subrace_ids is None or not (race_ids or subrace_ids):
        return _broken()
    races = await ctx.race_names(race_ids) if race_ids else {}
    subraces = await ctx.subrace_names(subrace_ids) if subrace_ids else {}
    if any(races.get(r) is None for r in race_ids) or any(subraces.get(s) is None for s in subrace_ids):
        return _broken()
    positive, negative = [], []
    if race_ids:
        labels = [races[r] for r in race_ids]
        positive.append(TEXT_RACE.format(names=TEXT_ANY_OF_JOIN.join(labels)))
        negative.append(TEXT_NOT_RACE.format(names=TEXT_NONE_OF_JOIN.join(labels)))
    if subrace_ids:
        labels = [subraces[s] for s in subrace_ids]
        positive.append(TEXT_SUBRACE.format(names=TEXT_ANY_OF_JOIN.join(labels)))
        negative.append(TEXT_NOT_SUBRACE.format(names=TEXT_NONE_OF_JOIN.join(labels)))
    _sex, _class, race, subrace = await ctx.identity()
    met = (race is not None and race in race_ids) or (subrace is not None and subrace in subrace_ids)
    return _Outcome(met, TEXT_RACE_PART_JOIN.join(positive), TEXT_NOT_RACE_PART_JOIN.join(negative))


async def _eval_has_title(ctx: RequirementContext, params: dict, dialogue: bool) -> Optional[_Outcome]:
    title_id = _int(params.get("title_id"))
    if title_id is None:
        return _broken()
    name = (await ctx.title_names([title_id]))[title_id]
    if name is None:
        return _broken()
    met = title_id in await ctx.held_titles()
    return _Outcome(met, TEXT_TITLE.format(name=name), TEXT_NO_TITLE.format(name=name))


_EVALUATORS = {
    REQ_QUEST_COMPLETED: _eval_quest_completed,
    REQ_MIN_LEVEL: _eval_min_level,
    REQ_REPUTATION_TIER: _eval_reputation_tier,
    REQ_FAME_TIER: _eval_fame_tier,
    REQ_QUEST_ACTIVE: _eval_quest_active,
    REQ_QUEST_STAGE: _eval_quest_stage,
    REQ_QUEST_ENDING: _eval_quest_ending,
    REQ_HAS_ITEM: _eval_has_item,
    REQ_NPC_DEAD: _eval_npc_dead,      # FEAT-221
    REQ_JAILED: _eval_jailed,          # FEAT-221
    REQ_PARTY_LEADER: _eval_party_leader,  # FEAT-221 (virtual)
    REQ_WORLD_QUEST_CLOSED: _eval_world_quest_closed,    # FEAT-227
    REQ_WORLD_QUEST_ENDING: _eval_world_quest_ending,    # FEAT-227
    REQ_UNIQUE_MOB_DEAD: _eval_unique_mob_dead,          # FEAT-227
    REQ_CHAR_SEX: _eval_char_sex,        # FEAT-251
    REQ_CHAR_CLASS: _eval_char_class,    # FEAT-251
    REQ_CHAR_RACE: _eval_char_race,      # FEAT-251
    REQ_HAS_TITLE: _eval_has_title,      # FEAT-251
}


async def prefetch(ctx: RequirementContext, requirements: Iterable[Requirement]) -> None:
    """Warm the context for many requirement lists at once (a whole dialogue node): one query per kind of
    read (quest titles, stages, item names, bag counts)."""
    quest_ids, stage_ids, item_ids, npc_ids = set(), set(), set(), set()
    world_ids, mob_ids = set(), set()
    class_ids, race_ids, subrace_ids, title_ids = set(), set(), set(), set()  # FEAT-251
    for r in requirements:
        if r.kind == REQ_CHAR_CLASS:
            class_ids.update(_int_list(r.params.get("class_ids")) or [])
        if r.kind == REQ_CHAR_RACE:
            race_ids.update(_int_list(r.params.get("race_ids")) or [])
            subrace_ids.update(_int_list(r.params.get("subrace_ids")) or [])
        if r.kind == REQ_HAS_TITLE and _int(r.params.get("title_id")) is not None:
            title_ids.add(_int(r.params.get("title_id")))
        if r.kind in (REQ_WORLD_QUEST_CLOSED, REQ_WORLD_QUEST_ENDING) and _int(r.params.get("quest_id")) is not None:
            world_ids.add(_int(r.params.get("quest_id")))
        if r.kind == REQ_UNIQUE_MOB_DEAD and _int(r.params.get("mob_template_id")) is not None:
            mob_ids.add(_int(r.params.get("mob_template_id")))
        if r.kind == REQ_NPC_DEAD and _int(r.params.get("npc_id")) is not None:
            npc_ids.add(_int(r.params.get("npc_id")))
        if r.kind in QUEST_KINDS and _int(r.params.get("quest_id")) is not None:
            quest_ids.add(_int(r.params.get("quest_id")))
        if r.kind in STAGE_KINDS and _int(r.params.get("stage_id")) is not None:
            stage_ids.add(_int(r.params.get("stage_id")))
        if r.kind == REQ_HAS_ITEM and _int(r.params.get("item_id")) is not None:
            item_ids.add(_int(r.params.get("item_id")))
    if quest_ids:
        await ctx.quest_infos(quest_ids)
    if stage_ids:
        await ctx.stages(stage_ids)
    if item_ids:
        await ctx.item_names(item_ids)
        await ctx.held(item_ids)
    if npc_ids:
        await ctx.npc_states(npc_ids)
    if world_ids:
        await ctx.world_states(world_ids)
    if mob_ids:
        await ctx.mob_states(mob_ids)
    if class_ids:
        await ctx.class_names(class_ids)
    if race_ids:
        await ctx.race_names(race_ids)
    if subrace_ids:
        await ctx.subrace_names(subrace_ids)
    if title_ids:
        await ctx.title_names(title_ids)


def hint_quest_ids(requirements: Iterable[Requirement]) -> List[Optional[int]]:
    """FEAT-245: the quest ids whose «Где взять: …» a requirement list may show (non-negated `quest_completed`)."""
    return [_int(r.params.get("quest_id")) for r in requirements
            if r.kind == REQ_QUEST_COMPLETED and not _negated(r.params)]


async def prefetch_source_hints(ctx: RequirementContext, quest_ids: Iterable[Optional[int]]) -> None:
    """FEAT-245: warm the «Где взять: …» hints of the required quests the character has NOT completed yet (a
    completed one never shows a hint) — one query for a whole list (callers pass every prerequisite at once)."""
    ids = {q for q in quest_ids if q is not None}
    if not ids:
        return
    pending = ids - await ctx.completed_quest_ids()
    if pending:
        await ctx.source_hints(pending)


async def evaluate(
    ctx: RequirementContext, requirements: Sequence[Requirement], dialogue: bool = False,
    source_hints: bool = True,
) -> List[RequirementResult]:
    """Results in the given order; open / not applicable requirements (see module doc) are left out.
    `dialogue` = dialogue-option texts (state named: «… выполнено»); ``not`` is honoured for every kind.
    FEAT-245 `source_hints=False`: callers that only need the verdict / «Нужно: …» string (dialogue options,
    unlock notices) skip the «Где взять» read; list callers warm it for the whole list first
    (`prefetch_source_hints`), so this list's own read finds everything cached."""
    await prefetch(ctx, requirements)
    if source_hints:
        await prefetch_source_hints(ctx, hint_quest_ids(requirements))
    results: List[RequirementResult] = []
    for requirement in requirements:
        evaluator = _EVALUATORS.get(requirement.kind)
        if evaluator is None:
            continue
        outcome = await evaluator(ctx, requirement.params, dialogue)
        if outcome is None:
            continue
        negate = _negated(requirement.params)
        text_ = (outcome.text_not or outcome.text) if negate else outcome.text
        met = False if outcome.broken else (outcome.met != negate)
        hint = None
        if source_hints and requirement.kind == REQ_QUEST_COMPLETED and not negate and not met \
                and not outcome.broken:
            # FEAT-245: where the required quest is given (already prefetched above, None = hidden / none)
            quest_id = _int(requirement.params.get("quest_id"))
            hint = (await ctx.source_hints([quest_id])).get(quest_id) if quest_id is not None else None
        results.append(RequirementResult(requirement.kind, text_, met, hint))
    return results


def quest_requirements(quest, prerequisite_ids: Sequence[int]) -> List[Requirement]:
    """Adapter: a quest's own requirements — level, previous quests, reputation in the quest giver's region,
    fame. (The faction gate and the NPC-level reputation gate stay separate: they come first and keep their
    texts.)"""
    requirements = [Requirement(REQ_MIN_LEVEL, {"level": quest.min_level or MIN_LEVEL_FLOOR})]
    requirements += [Requirement(REQ_QUEST_COMPLETED, {"quest_id": int(q)}) for q in prerequisite_ids]
    if quest.min_reputation_tier:
        # FEAT-223 D15: the anchor of every source (npc / board params unchanged)
        anchor = quest_anchor.ref_params(quest_anchor.anchor_ref(quest))
        requirements.append(Requirement(REQ_REPUTATION_TIER, {"tier": quest.min_reputation_tier,
                                                              "npc_id": quest.npc_id,
                                                              "board_id": getattr(quest, "board_id", None),
                                                              **{k: v for k, v in anchor.items()
                                                                 if k not in ("npc_id", "board_id")}}))
    if quest.min_fame_tier:
        requirements.append(Requirement(REQ_FAME_TIER, {"tier": quest.min_fame_tier}))
    return requirements


def take_requirements(quest) -> List[Requirement]:
    """FEAT-227: a quest's stored take conditions (all-of dialogue-condition records) as requirements — evaluated
    with dialogue texts; a reputation record without its own region judges the quest anchor's region (like the
    quest's own reputation gate)."""
    raw = getattr(quest, "take_conditions", None)
    if isinstance(raw, (str, bytes)):
        try:
            import json
            raw = json.loads(raw)
        except (TypeError, ValueError):
            raw = None
    if not isinstance(raw, list):
        return []
    anchor = None
    out: List[Requirement] = []
    for record in raw:
        requirement = requirement_from_dict(record, DIALOGUE_CONDITION_KINDS)
        if requirement is None:
            continue
        if requirement.kind == REQ_REPUTATION_TIER and not requirement.params.get("region_id"):
            if anchor is None:
                anchor = quest_anchor.ref_params(quest_anchor.anchor_ref(quest))
            requirement = Requirement(requirement.kind, {
                **requirement.params, "npc_id": getattr(quest, "npc_id", None),
                "board_id": getattr(quest, "board_id", None),
                **{k: v for k, v in anchor.items() if k not in ("npc_id", "board_id")}})
        out.append(requirement)
    return out


def party_leader_requirement() -> Requirement:
    """FEAT-221 §3.4.2: the virtual take requirement of a party quest (board `requirements` / `locked_reason`)."""
    return Requirement(REQ_PARTY_LEADER, {})


def locked_reason(results: Sequence[RequirementResult]) -> Optional[str]:
    """«Нужно: уровень 5; задание «Знак Скитальцев»» from the unmet results, None when all are met."""
    unmet = [r.text for r in results if not r.met]
    return LOCKED_PREFIX + LOCKED_SEPARATOR.join(unmet) if unmet else None
