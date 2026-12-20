"""FEAT-231 — «Требует внимания»: auto-computed problems of the quests of a region (and of the whole world).

Every item has a STABLE ``key`` that embeds the underlying fact (the closure time, a hash of the reasons, the pool
sizes …): a changed fact is a new key, i.e. a new item, so an admin's «Принято» never hides a NEW problem.

=====================  ========  ===========================================================================
rule                   severity  fires when
=====================  ========  ===========================================================================
``no_continuation``    red       a closed world quest that nothing references: no ``quest_prerequisites`` row, no
                                 take condition of another quest, no board access condition and no option of an
                                 ACTIVE dialogue tree names it (any record kind with ``quest_id`` = it)
``unreachable``        orange    a record that can never be met again: a positive ``world_quest_ending`` /
                                 ``quest_ending`` on a world quest closed with another ending (or without one), a
                                 negated ``world_quest_closed`` on a closed quest, a negated ``world_quest_ending``
                                 on its actual ending, a negated ``unique_mob_dead`` on a dead mob — in take
                                 conditions of a live quest or in an option of an active dialogue tree; and a live
                                 quest whose ``kill_mob`` targets a dead unique mob
``blocked``            orange    a live quest nobody can take or finish: the giver / turn-in NPC missing, dead or
                                 not placed; the source / turn-in board deleted or switched off; an item missing;
                                 a kill template missing or placed nowhere (no enabled chance spawn, no live or
                                 respawning pack / non-dungeon mob, no room / corridor of an active dungeon, no sea
                                 pirates, no dialogue ``start_battle``; scoped to the objective's location / region); a ``deliver`` receiver missing, dead or without an
                                 active dialogue tree; FEAT-233: a reward title (quest / ending) deleted
``pool_pointless``     yellow    a source pool shows N of M rotating quests with N >= M
``fence``              yellow    a region with live courier quests that have stolen versions has no fence, or its
                                 fence is dead / switched off / out of cash
``treasury_negative``  yellow    the region treasury balance is below zero
``npc_fate``           red       FEAT-252: a «судьба жителя» waits for the admin's confirmation or failed to apply
=====================  ========  ===========================================================================

«Live quest» = switched on, not closed for the world, not gone. A read of a table another service owns that fails
(not migrated / test DB) skips its rule — never a false alarm.

Marks (``quest_attention_acks``): ``accepted`` («Принято»), ``in_progress`` («В работе»), ``open`` (reopened —
keeps the note). An item without a live mark is ``new``. A whole-world computation stamps ``resolved_at`` on the
marks whose key disappeared; a resolved mark whose key comes back reads as ``new`` again (e.g. a treasury that went
negative once more).
"""

import hashlib
import logging
import re
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import quest_failure
import quest_pools
import quest_world
import region_quests as rq

logger = logging.getLogger(__name__)

SEV_RED = "red"
SEV_ORANGE = "orange"
SEV_YELLOW = "yellow"
SEVERITY_ORDER = {SEV_RED: 0, SEV_ORANGE: 1, SEV_YELLOW: 2}

RULE_NO_CONTINUATION = "no_continuation"
RULE_UNREACHABLE = "unreachable"
RULE_BLOCKED = "blocked"
RULE_POOL = "pool_pointless"
RULE_FENCE = "fence"
RULE_TREASURY = "treasury_negative"
RULE_NPC_FATE = "npc_fate"  # FEAT-252

STATE_NEW = "new"
STATE_ACCEPTED = "accepted"
STATE_IN_PROGRESS = "in_progress"
STATE_OPEN = "open"  # reopened by an admin: counts as new, keeps the note
ACK_STATUSES = (STATE_ACCEPTED, STATE_IN_PROGRESS, STATE_OPEN)
KEY_MAX = 191
KEY_PATTERN = re.compile(r"^[a-z_]+:[A-Za-z0-9:_.\-]+$")
NOTE_MAX = 2000
HASH_LEN = 10
FENCE_ROLE = "fence"
TREASURY_KIND = "region_treasury"

MSG_BAD_KEY = "Неизвестный пункт"
MSG_BAD_STATUS = "Неизвестное состояние пункта"

TYPE_WORD = {"daily": "ежедневных", "weekly": "еженедельных"}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _hash(parts: Iterable[str]) -> str:
    return hashlib.sha1("|".join(sorted(parts)).encode("utf-8")).hexdigest()[:HASH_LEN]


def _stamp(value: Optional[datetime]) -> str:
    return value.strftime("%Y%m%d%H%M%S") if value is not None else "0"


def _int(value) -> Optional[int]:
    return rq._int(value)


def _item(rule: str, severity: str, key: str, message: str, region_id: Optional[int],
          quest_id: Optional[int] = None, quest_title: Optional[str] = None) -> dict:
    return {"key": key[:KEY_MAX], "rule": rule, "severity": severity, "message": message,
            "region_id": region_id, "quest_id": quest_id, "quest_title": quest_title}


def _conditions(raw) -> List[dict]:
    value = quest_world._json(raw)
    return [c for c in value if isinstance(c, dict)] if isinstance(value, list) else []


async def _optional(session: AsyncSession, sql: str, params: Optional[dict] = None):
    """Rows of a read of another service's table; None = unavailable (the rule is skipped)."""
    try:
        return (await session.execute(text(sql), params or {})).fetchall()
    except SQLAlchemyError as exc:
        logger.debug("quest attention: optional read skipped (%s)", exc)
        try:
            await session.rollback()
        except Exception:
            pass
        return None


# ------------------------------------------------------------------------------------------ references

class References:
    """Who names which quest: prerequisites, take conditions, board access conditions, dialogue options."""

    def __init__(self):
        self.prereq_owner: Dict[int, set] = {}          # required quest -> quests that require it
        self.take: Dict[int, set] = {}                  # quest -> quests whose take conditions name it
        self.boards: Dict[int, set] = {}                # quest -> boards whose access conditions name it
        self.dialogue: Dict[int, set] = {}              # quest -> active trees whose option conditions name it
        self.options: List[dict] = []                   # options of active trees with conditions

    def continued(self, quest_id: int) -> bool:
        return bool(self.prereq_owner.get(quest_id, set()) - {quest_id}
                    or self.take.get(quest_id, set()) - {quest_id}
                    or self.boards.get(quest_id) or self.dialogue.get(quest_id))


async def load_references(session: AsyncSession, snap: rq.Snapshot) -> References:
    refs = References()
    for r in (await session.execute(text("SELECT quest_id, required_quest_id FROM quest_prerequisites"))).fetchall():
        refs.prereq_owner.setdefault(int(r[1]), set()).add(int(r[0]))
    for q in snap.quests.values():
        for c in _conditions(q.take_conditions):
            if _int(c.get("quest_id")) is not None:
                refs.take.setdefault(_int(c.get("quest_id")), set()).add(q.id)
    for b in snap.boards.values():
        for c in _conditions(b.access_conditions):
            if _int(c.get("quest_id")) is not None:
                refs.boards.setdefault(_int(c.get("quest_id")), set()).add(b.id)
    rows = (await session.execute(text(
        "SELECT o.id, o.text, o.conditions, t.id, t.npc_id, t.title FROM dialogue_options o "
        "JOIN dialogue_nodes n ON n.id = o.node_id JOIN dialogue_trees t ON t.id = n.tree_id "
        "WHERE o.conditions IS NOT NULL AND t.is_active = 1 ORDER BY t.id, o.id"))).fetchall()
    for r in rows:
        conds = _conditions(r[2])
        if not conds:
            continue
        refs.options.append({"option_id": int(r[0]), "text": r[1] or "", "conditions": conds, "tree_id": int(r[3]),
                             "npc_id": _int(r[4]), "tree_title": r[5]})
        for c in conds:
            if _int(c.get("quest_id")) is not None:
                refs.dialogue.setdefault(_int(c.get("quest_id")), set()).add(int(r[3]))
    return refs


def has_continuation(refs: References, quest_id: int) -> bool:
    return refs.continued(int(quest_id))


# ---------------------------------------------------------------------------------------------- texts

def _quest_label(snap: rq.Snapshot, quest_id) -> str:
    q = snap.quests.get(_int(quest_id))
    return f"«{q.title}»" if q is not None else f"#{quest_id}"


def _stage_label(snap: rq.Snapshot, stage_id) -> str:
    sid = _int(stage_id)
    for stages in snap.stages.values():
        for s in stages:
            if s.id == sid:
                return f"«{s.ending_title or s.title}»"
    return f"#{stage_id}"


def _mob_label(mobs: Dict[int, Optional[str]], template_id) -> str:
    name = mobs.get(_int(template_id))
    return f"«{name}»" if name else f"#{template_id}"


def never_fact(snap: rq.Snapshot, cond: dict, mobs: Dict[int, Optional[str]]) -> Optional[Tuple[str, str]]:
    """(fact code, Russian text) when the record can never be met again; None otherwise."""
    kind, negated = cond.get("kind"), bool(cond.get("not"))
    qid, sid = _int(cond.get("quest_id")), _int(cond.get("stage_id"))
    if kind == "quest_ending" and not negated and qid in snap.quests and snap.quests[qid].is_world:
        kind = "world_quest_ending"  # only the winner of a closed world quest has any ending of it
        if not snap.is_closed(qid):
            return None
    status = rq.world_condition(snap, {**cond, "kind": kind})
    if status != rq.COND_NEVER:
        return None
    state = snap.world_states.get(qid) or {}
    closed_at = _stamp(state.get("closed_at") or (snap.quests[qid].world_closed_at if qid in snap.quests else None))
    if kind == "unique_mob_dead":
        death = snap.deaths.get(_int(cond.get("mob_template_id"))) or {}
        return (f"alive:{cond.get('mob_template_id')}:{death.get('death_id')}",
                f"нужно, чтобы {_mob_label(mobs, cond.get('mob_template_id'))} был жив, а он убит")
    if kind == "world_quest_closed":
        return (f"notclosed:{qid}:{closed_at}",
                f"нужно, чтобы {_quest_label(snap, qid)} ещё не свершилось, а оно закрыто")
    if negated:
        return (f"notending:{qid}:{sid}:{closed_at}",
                f"нужно, чтобы {_quest_label(snap, qid)} закончилось не концовкой {_stage_label(snap, sid)}, "
                f"а закрыто именно ею")
    actual = state.get("ending_title")
    tail = f"закрыто концовкой «{actual}»" if actual else "закрыто без концовки"
    return (f"ending:{qid}:{sid}:{closed_at}",
            f"нужна концовка {_stage_label(snap, sid)} задания {_quest_label(snap, qid)}, а оно {tail}")


# ---------------------------------------------------------------------------------------------- rules

def rule_no_continuation(snap: rq.Snapshot, refs: References, regions_of: Dict[int, Optional[int]]) -> List[dict]:
    out = []
    for q in snap.quests.values():
        if not q.is_world or not snap.is_closed(q.id) or refs.continued(q.id):
            continue
        state = snap.world_states.get(q.id) or {}
        closed_at = state.get("closed_at") or q.world_closed_at
        out.append(_item(RULE_NO_CONTINUATION, SEV_RED, f"cont:q{q.id}:{_stamp(closed_at)}",
                         f"Мировое событие «{q.title}» закрыто — продолжения нет, пора писать продолжение",
                         regions_of.get(q.id), q.id, q.title))
    return out


def _live(snap: rq.Snapshot, q) -> bool:
    return q.is_active and not snap.is_closed(q.id) and not rq.is_gone(snap, q.id)


def rule_unreachable(snap: rq.Snapshot, refs: References, regions_of: Dict[int, Optional[int]],
                     mobs: Dict[int, Optional[str]]) -> List[dict]:
    out = []
    for q in snap.quests.values():
        if not q.is_active or snap.is_closed(q.id):
            continue
        facts: List[Tuple[str, str]] = []
        for c in _conditions(q.take_conditions):
            found = never_fact(snap, c, mobs)
            if found:
                facts.append((found[0], f"условие взятия: {found[1]}"))
        stages = snap.stages.get(q.id, [])
        first = stages[0].id if stages else None
        for o in snap.objectives.get(q.id, []):
            if o.objective_type != quest_world.KILL_MOB or o.target_id not in snap.deaths:
                continue
            death = snap.deaths[o.target_id]
            if o.stage_id is None or o.stage_id == first:
                facts.append((f"kill:{o.target_id}:{death.get('death_id')}",
                              f"цель {_mob_label(mobs, o.target_id)} убита — задание исчезло у игроков"))
            else:
                facts.append((f"killstage:{o.stage_id}:{o.target_id}:{death.get('death_id')}",
                              f"этап {_stage_label(snap, o.stage_id)} требует убить {_mob_label(mobs, o.target_id)}, "
                              f"а он убит"))
        if facts:
            out.append(_item(RULE_UNREACHABLE, SEV_ORANGE, f"unreach:q{q.id}:{_hash(f for f, _t in facts)}",
                             f"«{q.title}»: недостижимо — " + "; ".join(t for _f, t in facts),
                             regions_of.get(q.id), q.id, q.title))
    for opt in refs.options:
        facts = []
        for c in opt["conditions"]:
            found = never_fact(snap, c, mobs)
            if found:
                facts.append(found)
        if not facts:
            continue
        npc_name = snap.person_name(opt["npc_id"]) or f"НПС #{opt['npc_id']}"
        region = snap.location_region(snap.npc_location(opt["npc_id"]))
        short = (opt["text"] or "")[:60]
        out.append(_item(RULE_UNREACHABLE, SEV_ORANGE,
                         f"unreach:t{opt['tree_id']}:{_hash([opt['text'] or ''] + [f for f, _t in facts])}",
                         f"Диалог «{opt['tree_title'] or npc_name}» ({npc_name}): ветка «{short}» недостижима — "
                         + "; ".join(t for _f, t in facts), region))
    return out


class Placement:
    """Where kill templates can appear: chance spawns, live / respawning packs and non-dungeon mobs, dialogue
    ``start_battle`` (at the NPC's location), rooms / corridors of active dungeons (at the dungeon's location), sea
    pirates (anywhere in their sea region). ``known`` False = a source table is missing -> skip the rule."""

    def __init__(self):
        self.known = True
        self.templates: Dict[int, Optional[str]] = {}
        self.locations: Dict[int, set] = {}
        self.regions: Dict[int, set] = {}

    def add(self, template_id, location_id) -> None:
        t = _int(template_id)
        if t is not None:
            self.locations.setdefault(t, set()).add(_int(location_id))

    def add_region(self, template_id, region_id) -> None:
        """A template that can appear anywhere in a region (sea pirates): matches no single location."""
        t, r = _int(template_id), _int(region_id)
        if t is not None and r is not None:
            self.regions.setdefault(t, set()).add(r)

    def placed(self, snap: rq.Snapshot, template_id: int, params: dict) -> bool:
        locs = self.locations.get(int(template_id), set())
        regions = self.regions.get(int(template_id), set())
        if params.get("location_id") is not None:
            return _int(params.get("location_id")) in locs
        if params.get("region_id") is not None:
            want = _int(params.get("region_id"))
            return want in regions or any(snap.location_region(loc) == want for loc in locs if loc is not None)
        return bool(locs or regions)


async def load_placement(session: AsyncSession, snap: rq.Snapshot, template_ids: Iterable[int]) -> Placement:
    pl = Placement()
    ids = sorted({int(t) for t in template_ids if t is not None})
    names = await _optional(session, "SELECT id, name FROM mob_templates")
    if names is None:
        names = await _optional(session, "SELECT id, NULL FROM mob_templates")
    if names is None:
        pl.known = False
        return pl
    pl.templates = {int(r[0]): r[1] for r in names}
    if not ids:
        return pl
    placeholders, params = quest_world._in("pm", ids)
    reads = (
        f"SELECT mob_template_id, location_id FROM location_mob_spawns WHERE is_enabled = 1 "
        f"AND mob_template_id IN ({placeholders})",
        f"SELECT m.mob_template_id, a.location_id FROM mob_pack_members m JOIN active_mob_packs a "
        f"ON a.pack_id = m.pack_id WHERE m.mob_template_id IN ({placeholders}) "
        f"AND (a.status <> 'dead' OR a.respawn_at IS NOT NULL)",
        f"SELECT mob_template_id, location_id FROM active_mobs WHERE mob_template_id IN ({placeholders}) "
        f"AND spawn_type <> 'dungeon' AND (status <> 'dead' OR respawn_at IS NOT NULL)",
    )
    for sql in reads:
        rows = await _optional(session, sql, params)
        if rows is None:
            pl.known = False
            return pl
        for r in rows:
            pl.add(r[0], r[1])
    # Dungeon battles (dungeon-service) are fought at the dungeon's location: room / corridor mob lists of active
    # dungeons. Sea pirates (character-service) attack anywhere in their sea (a region). Additive sources: a missing
    # table only means «no such placements» (the base reads above already decide whether the rule runs).
    wanted = set(ids)
    rows = await _optional(session,
                           "SELECT d.location_id, r.room_config FROM dungeon_rooms r JOIN dungeons d "
                           "ON d.id = r.dungeon_id WHERE d.is_active = 1")
    for loc, cfg in rows or []:
        cfg = quest_world._json(cfg)
        for t in (cfg.get("mob_template_ids") or []) if isinstance(cfg, dict) else []:
            if _int(t) in wanted:
                pl.add(t, loc)
    rows = await _optional(session,
                           "SELECT d.location_id, c.random_battle_mob_ids FROM dungeon_corridors c JOIN dungeons d "
                           "ON d.id = c.dungeon_id WHERE d.is_active = 1 AND c.random_battle_chance > 0")
    for loc, mob_ids in rows or []:
        mob_ids = quest_world._json(mob_ids)
        for t in mob_ids if isinstance(mob_ids, list) else []:
            if _int(t) in wanted:
                pl.add(t, loc)
    rows = await _optional(session, "SELECT region_id, mob_template_ids FROM sea_pirate_seas WHERE is_enabled = 1")
    for region_id, mob_ids in rows or []:
        mob_ids = quest_world._json(mob_ids)
        for t in mob_ids if isinstance(mob_ids, list) else []:
            if _int(t) in wanted:
                pl.add_region(t, region_id)
    rows = await _optional(session,
                           "SELECT n.action_data, t.npc_id FROM dialogue_nodes n JOIN dialogue_trees t "
                           "ON t.id = n.tree_id WHERE n.action_type = 'start_battle' AND t.is_active = 1")
    npc_ids = set()
    battles = []
    for r in rows or []:
        data = quest_world._json(r[0])
        if isinstance(data, dict) and _int(data.get("mob_template_id")) is not None:
            battles.append((_int(data.get("mob_template_id")), _int(r[1])))
            npc_ids.add(_int(r[1]))
    locs = await _npc_locations(session, snap, npc_ids)
    for template_id, npc_id in battles:
        pl.add(template_id, locs.get(npc_id))
    return pl


async def _npc_locations(session: AsyncSession, snap: rq.Snapshot, npc_ids: Iterable[int]) -> Dict[int, Optional[int]]:
    out, missing = {}, []
    for n in npc_ids:
        if n is None:
            continue
        if n in snap.people:
            out[n] = snap.people[n].current_location_id
        else:
            missing.append(n)
    if missing:
        placeholders, params = quest_world._in("nl", sorted(set(missing)))
        for r in (await session.execute(text(
                f"SELECT id, current_location_id FROM characters WHERE id IN ({placeholders})"), params)).fetchall():
            out[int(r[0])] = _int(r[1])
    return out


def _npc_problem(snap: rq.Snapshot, npc_id, role: str) -> Optional[Tuple[str, str]]:
    """(code, text) when the NPC in `role` is missing / not an NPC / dead / not placed."""
    nid = _int(npc_id)
    person = snap.people.get(nid) if nid is not None else None
    if person is None or not person.is_npc:
        return f"{role}missing:{npc_id}", f"{ROLE_TEXT[role]} (НПС #{npc_id}) не найден"
    if person.npc_status == "dead":
        return f"{role}dead:{nid}", f"{ROLE_TEXT[role]} «{person.name}» мёртв"
    if person.current_location_id is None:
        return f"{role}unplaced:{nid}", f"{ROLE_TEXT[role]} «{person.name}» не размещён ни на одной локации"
    return None


ROLE_TEXT = {"giver": "квестодатель", "turnin": "НПС сдачи", "receiver": "получатель доставки"}


def _quest_item_ids(snap: rq.Snapshot, q, option_items: Dict[int, List[int]]) -> List[int]:
    ids: List[int] = []

    def take(raw, *keys):
        for row in raw if isinstance(raw, list) else []:
            if isinstance(row, dict):
                for k in keys:
                    if _int(row.get(k)) is not None:
                        ids.append(_int(row.get(k)))

    take(q.reward_items, "item_id")
    take(q.issue_items, "item_id", "stolen_item_id")
    for s in snap.stages.get(q.id, []):
        take(s.reward_items, "item_id")
    ids += option_items.get(q.id, [])
    ids += snap.source_items.get(q.id, [])
    for o in snap.objectives.get(q.id, []):
        if o.objective_type in ("collect", "deliver") and o.target_id is not None:
            ids.append(o.target_id)
    return ids


def _quest_title_ids(snap: rq.Snapshot, q) -> List[int]:
    """FEAT-233: the reward titles of a quest (its own + its endings')."""
    ids = [getattr(q, "reward_title_id", None)]
    ids += [getattr(s, "reward_title_id", None) for s in snap.stages.get(q.id, []) if s.is_ending]
    return [i for i in ids if i is not None]


def rule_blocked(snap: rq.Snapshot, regions_of: Dict[int, Optional[int]], existing_items: Optional[set],
                 option_items: Dict[int, List[int]], placement: Placement, tree_npcs: Optional[set],
                 existing_titles: Optional[set] = None) -> List[dict]:
    out = []
    for q in snap.quests.values():
        if not _live(snap, q):
            continue
        reasons: List[Tuple[str, str]] = []
        if q.source_type == rq.SOURCE_NPC:
            if q.npc_id is None:
                reasons.append(("givernone", "у задания нет квестодателя"))
            else:
                found = _npc_problem(snap, q.npc_id, "giver")
                if found:
                    reasons.append(found)
        if q.source_type == rq.SOURCE_BOARD:
            board = snap.boards.get(q.board_id) if q.board_id is not None else None
            if board is None:
                reasons.append(("boardgone", "доска задания удалена"))
            elif not board.is_active:
                reasons.append((f"boardoff:{board.id}", f"доска «{board.name}» выключена"))
        if q.turn_in_mode == "npc":
            target = q.turn_in_npc_id or q.npc_id
            if target is None:
                reasons.append(("turninnone", "сдача у НПС, но НПС не выбран"))
            elif target != q.npc_id or q.source_type != rq.SOURCE_NPC:
                found = _npc_problem(snap, target, "turnin")
                if found:
                    reasons.append(found)
        elif q.turn_in_mode == "board":
            target = q.turn_in_board_id or q.board_id
            board = snap.boards.get(target) if target is not None else None
            if board is None:
                reasons.append(("turninboardgone", "доски сдачи нет"))
            elif not board.is_active and target != q.board_id:
                reasons.append((f"turninboardoff:{board.id}", f"доска сдачи «{board.name}» выключена"))
        if existing_items is not None:
            for item_id in sorted(set(_quest_item_ids(snap, q, option_items)) - existing_items):
                reasons.append((f"item:{item_id}", f"предмета #{item_id} больше нет"))
        if existing_titles is not None:  # FEAT-233: the title is silently not granted at the turn-in
            for title_id in sorted(set(_quest_title_ids(snap, q)) - existing_titles):
                reasons.append((f"title:{title_id}", f"титула-награды #{title_id} больше нет"))
        for o in snap.objectives.get(q.id, []):
            if o.objective_type == quest_world.KILL_MOB and o.target_id is not None and placement.known:
                if o.target_id not in placement.templates:
                    reasons.append((f"mobgone:{o.target_id}", f"шаблона моба #{o.target_id} больше нет"))
                elif o.target_id not in snap.deaths and not placement.placed(snap, o.target_id, o.params):
                    scope = ""
                    if o.params.get("location_id") is not None:
                        scope = f" в локации «{snap.location_name(o.params.get('location_id')) or o.params.get('location_id')}»"
                    elif o.params.get("region_id") is not None:
                        scope = f" в крае «{snap.region_name(o.params.get('region_id')) or o.params.get('region_id')}»"
                    name = placement.templates.get(o.target_id)
                    reasons.append((f"mobunplaced:{o.target_id}:{o.params.get('location_id')}:"
                                    f"{o.params.get('region_id')}",
                                    f"моб «{name or o.target_id}» нигде не появляется{scope} (нет стаи, шанса "
                                    f"появления, живого моба, подземелья или вызова в диалоге)"))
            if o.objective_type == "deliver":
                receiver = o.target_npc_id or q.npc_id
                if receiver is None:
                    reasons.append(("receivernone", "у доставки нет получателя"))
                    continue
                found = _npc_problem(snap, receiver, "receiver")
                if found:
                    reasons.append(found)
                elif tree_npcs is not None and receiver not in tree_npcs:
                    reasons.append((f"notree:{receiver}",
                                    f"у получателя доставки «{snap.person_name(receiver)}» нет активного диалога"))
        reasons = list(dict(reasons).items())  # de-duplicate by code, keep order
        if reasons:
            out.append(_item(RULE_BLOCKED, SEV_ORANGE, f"block:q{q.id}:{_hash(code for code, _t in reasons)}",
                             f"«{q.title}»: нельзя взять или выполнить — " + "; ".join(t for _c, t in reasons),
                             regions_of.get(q.id), q.id, q.title))
    return out


def _pool_candidates(snap: rq.Snapshot, kind: str, source_id: int, quest_type: str) -> int:
    """M of a pool counted like ``quest_pools.candidates`` (on the snapshot)."""
    n = 0
    for q in snap.quests.values():
        if q.quest_type != quest_type or not q.is_active or q.pool_pinned or snap.is_closed(q.id):
            continue
        if kind == quest_pools.SOURCE_BOARD and not (q.source_type == rq.SOURCE_BOARD and q.board_id == source_id):
            continue
        if kind == quest_pools.SOURCE_NPC and not (q.source_type == rq.SOURCE_NPC and q.npc_id == source_id):
            continue
        if rq.is_gone(snap, q.id):
            continue
        n += 1
    return n


async def rule_pools(session: AsyncSession, snap: rq.Snapshot) -> List[dict]:
    rows = await _optional(session, "SELECT source_kind, source_id, daily_size, weekly_size FROM quest_source_pools")
    out = []
    for kind, source_id, daily, weekly in rows or []:
        source_id = int(source_id)
        if kind == quest_pools.SOURCE_BOARD:
            board = snap.boards.get(source_id)
            name = f"доска «{board.name}»" if board is not None else f"доска #{source_id}"
            region = snap.location_region(board.location_id) if board is not None else None
        else:
            name = f"НПС «{snap.person_name(source_id) or source_id}»"
            region = snap.location_region(snap.npc_location(source_id))
        for quest_type, size in (("daily", daily), ("weekly", weekly)):
            size = _int(size) or 0
            if size <= 0:
                continue
            total = _pool_candidates(snap, kind, source_id, quest_type)
            if size >= total:
                out.append(_item(RULE_POOL, SEV_YELLOW, f"pool:{kind}{source_id}:{quest_type}:{size}:{total}",
                                 f"Пул: {name} показывает {size} из {total} {TYPE_WORD[quest_type]} — ротации нет "
                                 f"(N ≥ M)", region))
    return out


async def rule_fences(session: AsyncSession, snap: rq.Snapshot, regions_of: Dict[int, Optional[int]]) -> List[dict]:
    courier_regions = set()
    for q in snap.quests.values():
        if not _live(snap, q):
            continue
        if any(isinstance(i, dict) and _int(i.get("stolen_item_id")) is not None for i in q.issue_items or []):
            if regions_of.get(q.id) is not None:
                courier_regions.add(regions_of[q.id])
    if not courier_regions:
        return []
    rows = await _optional(session,
                           "SELECT c.id, c.name, c.npc_status, c.current_location_id, c.currency_balance, f.is_active "
                           "FROM characters c LEFT JOIN econ_fences f ON f.npc_id = c.id "
                           "WHERE c.is_npc = 1 AND c.npc_role = :role", {"role": FENCE_ROLE})
    if rows is None:
        return []
    by_region: Dict[int, list] = {}
    for r in rows:
        region = snap.location_region(r[3])
        if region is not None:
            by_region.setdefault(region, []).append(r)
    out = []
    for region in sorted(courier_regions):
        fences = by_region.get(region, [])
        if not fences:
            out.append(_item(RULE_FENCE, SEV_YELLOW, f"nofence:r{region}",
                             "В крае есть курьерские задания с «краденым», но нет ни одного скупщика", region))
            continue
        for fid, fname, status, _loc, balance, active in fences:
            why = None
            if status == "dead":
                why, text_ = "dead", f"скупщик «{fname}» мёртв"
            elif active is not None and not active:
                why, text_ = "off", f"скупщик «{fname}» выключен"
            elif int(balance or 0) <= 0:
                why, text_ = "nocash", f"у скупщика «{fname}» нет денег"
            if why:
                out.append(_item(RULE_FENCE, SEV_YELLOW, f"fence:n{int(fid)}:{why}",
                                 f"Курьерские задания с «краденым» в крае: {text_}", region))
    return out


async def rule_treasury(session: AsyncSession, snap: rq.Snapshot) -> List[dict]:
    rows = await _optional(session, "SELECT ref_id, balance FROM econ_accounts WHERE kind = :k AND balance < 0",
                           {"k": TREASURY_KIND})
    out = []
    for ref_id, balance in rows or []:
        region = _int(ref_id)
        out.append(_item(RULE_TREASURY, SEV_YELLOW, f"treasury:r{region}",
                         f"Казна края «{snap.region_name(region) or region}» в минусе: {int(balance)}",
                         region if region in snap.regions else None))
    return out


async def rule_npc_fates(session: AsyncSession, regions_of: Dict[int, Optional[int]]) -> List[dict]:
    """FEAT-252: one red item per pending / failed «судьба жителя» (region = the quest's)."""
    import npc_fates  # lazy: npc_fates -> crud at call time
    out = []
    for row in await npc_fates.attention_rows(session):
        npc = row["npc_name"] or f"#{row['npc_id']}"
        if row["status"] == npc_fates.STATUS_FAILED:
            message = f"Судьба «{npc}» не применилась: {row['last_error'] or 'ошибка'}"
        else:
            message = f"Судьба «{npc}» ждёт подтверждения"
        out.append(_item(RULE_NPC_FATE, SEV_RED, f"npc_fate:{row['id']}:{row['status']}", message,
                         regions_of.get(row["quest_id"]) if row["quest_id"] is not None else None,
                         row["quest_id"], row["quest_title"]))
    return out


# --------------------------------------------------------------------------------------------- compute

async def compute(session: AsyncSession, snap: rq.Snapshot,
                  regions_of: Optional[Dict[int, Optional[int]]] = None) -> List[dict]:
    """Every attention item of the world (the caller filters by region), severity-ordered."""
    regions_of = regions_of if regions_of is not None else rq.quest_regions(snap)
    refs = await load_references(session, snap)
    kill_targets = {o.target_id for objs in snap.objectives.values() for o in objs
                    if o.objective_type == quest_world.KILL_MOB and o.target_id is not None}
    placement = await load_placement(session, snap, kill_targets)
    mobs = dict(placement.templates)

    option_items: Dict[int, List[int]] = {}
    for r in (await session.execute(text("SELECT quest_id, reward_items FROM quest_reward_options"))).fetchall():
        for row in quest_world._json(r[1]) or []:
            if isinstance(row, dict) and _int(row.get("item_id")) is not None:
                option_items.setdefault(int(r[0]), []).append(_int(row.get("item_id")))
    wanted = set()
    for q in snap.quests.values():
        wanted.update(_quest_item_ids(snap, q, option_items))
    existing_items: Optional[set] = set()
    if wanted:
        placeholders, params = quest_world._in("it", sorted(wanted))
        rows = await _optional(session, f"SELECT id FROM items WHERE id IN ({placeholders})", params)
        existing_items = {int(r[0]) for r in rows} if rows is not None else None
    # FEAT-233: reward titles (character-service `titles`); unreadable -> the check is skipped
    wanted_titles = {t for q in snap.quests.values() for t in _quest_title_ids(snap, q)}
    existing_titles: Optional[set] = set()
    if wanted_titles:
        placeholders, params = quest_world._in("ti", sorted(wanted_titles))
        rows = await _optional(session, f"SELECT id_title FROM titles WHERE id_title IN ({placeholders})", params)
        existing_titles = {int(r[0]) for r in rows} if rows is not None else None
    trees = await _optional(session, "SELECT DISTINCT npc_id FROM dialogue_trees WHERE is_active = 1")
    tree_npcs = {int(r[0]) for r in trees} if trees is not None else None

    items = (rule_no_continuation(snap, refs, regions_of)
             + rule_unreachable(snap, refs, regions_of, mobs)
             + rule_blocked(snap, regions_of, existing_items, option_items, placement, tree_npcs, existing_titles)
             + await rule_pools(session, snap)
             + await rule_fences(session, snap, regions_of)
             + await rule_treasury(session, snap)
             + await rule_npc_fates(session, regions_of))
    seen, unique = set(), []
    for it in items:
        if it["key"] not in seen:
            seen.add(it["key"])
            unique.append(it)
    unique.sort(key=lambda it: (SEVERITY_ORDER.get(it["severity"], 9), it["region_id"] or 0, it["key"]))
    return unique


# ------------------------------------------------------------------------------------------------ marks

async def load_acks(session: AsyncSession) -> Dict[str, dict]:
    rows = await _optional(session, "SELECT a.id, a.item_key, a.status, a.note, a.updated_at, a.updated_by_user_id, "
                                    "a.resolved_at FROM quest_attention_acks a")
    out = {}
    for r in rows or []:
        out[r[1]] = {"id": int(r[0]), "status": r[2], "note": r[3], "updated_at": quest_failure._as_datetime(r[4]),
                     "updated_by_user_id": _int(r[5]), "resolved_at": quest_failure._as_datetime(r[6])}
    return out


def item_state(ack: Optional[dict]) -> str:
    if ack is None or ack.get("resolved_at") is not None or ack.get("status") not in (STATE_ACCEPTED,
                                                                                       STATE_IN_PROGRESS):
        return STATE_NEW
    return ack["status"]


async def _user_names(session: AsyncSession, ids: Iterable[int]) -> Dict[int, str]:
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        return {}
    placeholders, params = quest_world._in("un", ids)
    rows = await _optional(session, f"SELECT id, username FROM users WHERE id IN ({placeholders})", params)
    return {int(r[0]): r[1] for r in rows or []}


async def annotate(session: AsyncSession, snap: rq.Snapshot, items: List[dict], acks: Dict[str, dict]) -> List[dict]:
    names = await _user_names(session, [a.get("updated_by_user_id") for a in acks.values()])
    out = []
    for it in items:
        ack = acks.get(it["key"])
        out.append({**it, "region_name": snap.region_name(it["region_id"]),
                    "state": item_state(ack), "note": ack.get("note") if ack else None,
                    "updated_at": quest_failure.as_utc(ack.get("updated_at")) if ack else None,
                    "updated_by": names.get(ack.get("updated_by_user_id")) if ack else None})
    return out


async def sync_resolved(session: AsyncSession, items: List[dict], acks: Dict[str, dict],
                        now: Optional[datetime] = None) -> None:
    """Whole-world housekeeping: marks whose key disappeared get ``resolved_at`` (their item comes back as new
    if the key reappears). Commits only when something changed; never raises."""
    keys = {it["key"] for it in items}
    gone = [a["id"] for k, a in acks.items() if k not in keys and a.get("resolved_at") is None]
    if not gone:
        return
    try:
        placeholders, params = quest_world._in("ak", gone)
        await session.execute(text(f"UPDATE quest_attention_acks SET resolved_at = :now WHERE id IN ({placeholders})"),
                              {**params, "now": now or _utcnow()})
        await session.commit()
        for k, a in acks.items():
            if a["id"] in gone:
                a["resolved_at"] = now or _utcnow()
    except SQLAlchemyError:
        logger.exception("quest attention: could not stamp resolved marks")
        await session.rollback()


def validate_key(key: str) -> str:
    key = (key or "").strip()
    if not key or len(key) > KEY_MAX or not KEY_PATTERN.match(key):
        raise HTTPException(status_code=422, detail=MSG_BAD_KEY)
    return key


async def save_ack(session: AsyncSession, key: str, status: str, note: Optional[str], region_id: Optional[int],
                   user_id: int, now: Optional[datetime] = None) -> dict:
    """Upsert the mark of an item. COMMITS."""
    key = validate_key(key)
    if status not in ACK_STATUSES:
        raise HTTPException(status_code=422, detail=MSG_BAD_STATUS)
    now = now or _utcnow()
    note = (note or "").strip()[:NOTE_MAX] or None
    params = {"k": key, "s": status, "n": note, "r": region_id, "u": int(user_id), "at": now}
    update = text("UPDATE quest_attention_acks SET status = :s, note = :n, region_id = COALESCE(:r, region_id), "
                  "updated_by_user_id = :u, updated_at = :at, resolved_at = NULL WHERE item_key = :k")
    result = await session.execute(update, params)
    if result.rowcount == 0:
        try:
            await session.execute(text(
                "INSERT INTO quest_attention_acks (item_key, status, note, region_id, updated_by_user_id, updated_at) "
                "VALUES (:k, :s, :n, :r, :u, :at)"), params)
        except IntegrityError:  # a concurrent first mark of the same key
            await session.rollback()
            await session.execute(update, params)
    await session.commit()
    return {"key": key, "state": STATE_NEW if status == STATE_OPEN else status, "note": note,
            "updated_at": quest_failure.as_utc(now)}


def filter_region(items: List[dict], selector: str) -> List[dict]:
    return [it for it in items if rq.region_matches(it["region_id"], selector)]


def counts(items: List[dict]) -> Dict[str, int]:
    out = {STATE_NEW: 0, STATE_IN_PROGRESS: 0, STATE_ACCEPTED: 0}
    for it in items:
        out[it["state"]] = out.get(it["state"], 0) + 1
    return out


def per_quest(items: List[dict]) -> Dict[int, int]:
    out: Dict[int, int] = {}
    for it in items:
        if it.get("quest_id") is not None and it["state"] != STATE_ACCEPTED:
            out[it["quest_id"]] = out.get(it["quest_id"], 0) + 1
    return out


def new_by_region(items: List[dict]) -> Dict[Optional[int], int]:
    out: Dict[Optional[int], int] = {}
    for it in items:
        if it["state"] == STATE_NEW:
            out[it["region_id"]] = out.get(it["region_id"], 0) + 1
    return out


async def world_view(session: AsyncSession, now: Optional[datetime] = None) -> Tuple[rq.Snapshot, Dict, List[dict]]:
    """(snapshot, regions_of, annotated items of the WHOLE world) + the resolved-marks housekeeping."""
    snap = await rq.load_snapshot(session)
    regions_of = rq.quest_regions(snap)
    items = await compute(session, snap, regions_of)
    acks = await load_acks(session)
    await sync_resolved(session, items, acks, now)
    return snap, regions_of, await annotate(session, snap, items, acks)
