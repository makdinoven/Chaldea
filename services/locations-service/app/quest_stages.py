"""FEAT-220 §3.2 — quest stages: graph resolution, stage transitions, reconciliation after admin edits.

A quest "has stages" iff it has ``quest_stages`` rows; then every objective carries a ``stage_id`` and every
active holder a ``character_quests.current_stage_id``. Stageless quests (no rows) keep both NULL — one
implicit stage, behaviour unchanged.

Stage kinds are derived (no column):
    ending  — ``is_ending``: the quest becomes turn-in-able once its objectives are done;
    fork    — not an ending and no objectives: waits for a dialogue choice (``quest_set_stage``);
    normal  — otherwise: when its stored objectives are done the holder moves to ``next_stage_id``, else to
              the next stage by (sort_order, id).

Transitions are claims (``UPDATE character_quests SET current_stage_id = :to ... WHERE current_stage_id =
:from``): rowcount 1 = this request moved the holder, so concurrent batches / double clicks apply once and
write one history row. Nothing here commits — callers run it inside their own transaction and hand the
returned transitions to ``quest_notify`` after their commit.

Self-contained raw SQL (no ``crud`` import: crud imports this module).
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

VIA_START = "start"
VIA_OBJECTIVES = "objectives"
VIA_DIALOGUE = "dialogue"
VIA_ADMIN = "admin"
VIA_EDIT = "edit"

TRANSITION_KIND_STAGE = "stage"
RECONCILE_PAGE_SIZE = 500
CHOICE_TEXT_MAX = 500

# §3.0: the one predicate that scopes objectives to the holder's current stage (stageless objectives have
# stage_id NULL and always count). Needs the aliases `qo` (quest_objectives) and `cq` (character_quests).
STAGE_SCOPE_SQL = "(qo.stage_id IS NULL OR qo.stage_id = cq.current_stage_id)"

# FEAT-221 §3.1: an overdue row (deadline passed, not formally failed yet) is NOT active for any read or write.
# Needs the bind parameter `:deadline_now` (naive UTC). `not_overdue_sql("")` = the same without an alias.
DEADLINE_NOW_PARAM = "deadline_now"


def not_overdue_sql(alias: str = "cq") -> str:
    prefix = f"{alias}." if alias else ""
    return f"({prefix}deadline_at IS NULL OR {prefix}deadline_at > :{DEADLINE_NOW_PARAM})"


NOT_OVERDUE_SQL = not_overdue_sql("cq")


def _utcnow() -> datetime:
    """Naive UTC now (same convention as ``crud._utcnow``). A seam for tests."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class Stage:
    id: int
    title: str
    sort_order: int
    is_ending: bool
    next_stage_id: Optional[int]
    ending_title: Optional[str]
    objective_ids: List[int] = field(default_factory=list)
    objectives: List[dict] = field(default_factory=list)  # FEAT-258: [{description, target_count}], player-safe

    @property
    def is_fork(self) -> bool:
        return not self.is_ending and not self.objective_ids


@dataclass
class StageGraph:
    quest_id: int
    stages: List[Stage]  # ordered by (sort_order, id)

    def __post_init__(self):
        self.by_id: Dict[int, Stage] = {s.id: s for s in self.stages}

    @property
    def first(self) -> Stage:
        return self.stages[0]

    def next_of(self, stage: Stage) -> Optional[Stage]:
        """Explicit `next_stage_id` (when it still exists in this quest), else the next stage by order."""
        if stage.next_stage_id is not None and int(stage.next_stage_id) in self.by_id:
            return self.by_id[int(stage.next_stage_id)]
        idx = self.stages.index(stage)
        return self.stages[idx + 1] if idx + 1 < len(self.stages) else None


async def stage_graphs(session: AsyncSession, quest_ids: Iterable[int]) -> Dict[int, StageGraph]:
    """{quest_id: StageGraph} for the quests that have stages (stageless quests are absent). Two queries."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders = ", ".join(f":sq{i}" for i in range(len(ids)))
    params = {f"sq{i}": q for i, q in enumerate(ids)}
    rows = (await session.execute(
        text(f"SELECT id, quest_id, title, sort_order, is_ending, next_stage_id, ending_title "
             f"FROM quest_stages WHERE quest_id IN ({placeholders}) ORDER BY quest_id, sort_order, id"),
        params,
    )).fetchall()
    if not rows:
        return {}
    stages: Dict[int, List[Stage]] = {}
    by_id: Dict[int, Stage] = {}
    for r in rows:
        stage = Stage(id=int(r[0]), title=r[2], sort_order=int(r[3] or 0), is_ending=bool(r[4]),
                      next_stage_id=int(r[5]) if r[5] is not None else None, ending_title=r[6])
        stages.setdefault(int(r[1]), []).append(stage)
        by_id[stage.id] = stage
    obj_rows = (await session.execute(
        text(f"SELECT id, stage_id, description, target_count FROM quest_objectives WHERE quest_id IN ({placeholders}) "
             f"AND stage_id IS NOT NULL ORDER BY sort_order, id"),
        params,
    )).fetchall()
    for oid, sid, description, target_count in obj_rows:
        stage = by_id.get(int(sid))
        if stage is not None:
            stage.objective_ids.append(int(oid))
            stage.objectives.append({"description": description or "", "target_count": int(target_count or 1)})
    return {qid: StageGraph(qid, lst) for qid, lst in stages.items()}


def visible_path(graph: StageGraph, start: Optional[Stage]) -> Optional[dict]:
    """FEAT-258: the stages a player may see from `start` (the first stage on a card, the current one in the
    journal) up to and including the first fork: {"stages": [{title, objectives}], "decision_ahead"}.

    A whitelist of fields: endings (as such), branches, descriptions, rewards, fail conditions, riddle params and
    ids never get in; a last stage looks like any other step. Quests without a fork stage but with several endings
    branch right from a normal stage (escort outcomes): the walk stops before the ending, which is not certain."""
    if start is None:
        return None
    forkless = not any(s.is_fork for s in graph.stages) and sum(1 for s in graph.stages if s.is_ending) > 1
    steps: List[dict] = []
    decision_ahead = False
    seen = set()  # old bad data may loop
    current: Optional[Stage] = start
    while current is not None and current.id not in seen:
        seen.add(current.id)
        steps.append({"title": current.title, "objectives": [dict(o) for o in current.objectives]})
        if current.is_ending:
            break
        if current.is_fork:
            decision_ahead = True
            break
        following = graph.next_of(current)
        if following is not None and following.is_ending and forkless:
            decision_ahead = True
            break
        current = following
    return {"stages": steps, "decision_ahead": decision_ahead}


async def stage_graph(session: AsyncSession, quest_id: int) -> Optional[StageGraph]:
    """The quest's stage graph, None = stageless."""
    return (await stage_graphs(session, [quest_id])).get(int(quest_id))


async def _stage_title(session: AsyncSession, stage_id: int) -> str:
    row = (await session.execute(text("SELECT title FROM quest_stages WHERE id = :s"), {"s": int(stage_id)})).first()
    return row[0] if row is not None and row[0] else ""


async def enter_stage(
    session: AsyncSession, cq_id: int, from_stage_id: Optional[int], to_stage_id: int, via: str,
    choice_text: Optional[str] = None, npc_id: Optional[int] = None, stage_title: Optional[str] = None,
) -> bool:
    """Claim the move `from -> to` of an ACTIVE, not overdue (FEAT-221) character quest (`from` None = not
    seated yet). On success
    the open history row is closed and a new one opened (title snapshot). `ready_notified_at` is reset (the
    «можно сдать» push belongs to a stage). No commit. False = someone else moved / finished it first."""
    now = _utcnow()
    params = {"to": int(to_stage_id), "cq": int(cq_id), DEADLINE_NOW_PARAM: now}
    if from_stage_id is None:
        where_from = "current_stage_id IS NULL"
    else:
        where_from = "current_stage_id = :frm"
        params["frm"] = int(from_stage_id)
    result = await session.execute(
        text(f"UPDATE character_quests SET current_stage_id = :to, ready_notified_at = NULL "
             f"WHERE id = :cq AND status = 'active' AND {where_from} AND {not_overdue_sql('')}"),
        params,
    )
    if result.rowcount != 1:
        return False
    await session.execute(
        text("UPDATE character_quest_stages SET completed_at = :now "
             "WHERE character_quest_id = :cq AND completed_at IS NULL"),
        {"now": now, "cq": int(cq_id)},
    )
    if stage_title is None:
        stage_title = await _stage_title(session, to_stage_id)
    await session.execute(
        text("INSERT INTO character_quest_stages "
             "(character_quest_id, stage_id, stage_title, via, choice_text, npc_id, entered_at, completed_at) "
             "VALUES (:cq, :s, :title, :via, :choice, :npc, :now, NULL)"),
        {"cq": int(cq_id), "s": int(to_stage_id), "title": stage_title or "", "via": via,
         "choice": (choice_text or None) and choice_text[:CHOICE_TEXT_MAX],
         "npc": int(npc_id) if npc_id is not None else None, "now": now},
    )
    return True


def stage_transition(character_id: int, cq_id: int, quest_id: int, stage: Stage, via: str) -> dict:
    return {
        "kind": TRANSITION_KIND_STAGE, "character_id": int(character_id), "character_quest_id": int(cq_id),
        "quest_id": int(quest_id), "stage_id": stage.id, "stage_title": stage.title,
        "is_ending": stage.is_ending, "via": via,
    }


async def _stage_done(session: AsyncSession, cq_id: int, stage: Stage) -> bool:
    """Every STORED objective of the stage is completed for this character quest (a missing progress row
    counts as unfinished). `collect` (live) objectives live only in endings, which never auto-advance."""
    if not stage.objective_ids:
        return False
    placeholders = ", ".join(f":so{i}" for i in range(len(stage.objective_ids)))
    params = {f"so{i}": oid for i, oid in enumerate(stage.objective_ids)}
    params["cq"] = int(cq_id)
    done = (await session.execute(
        text(f"SELECT COUNT(*) FROM character_quest_progress WHERE character_quest_id = :cq "
             f"AND objective_id IN ({placeholders}) AND is_completed = 1"),
        params,
    )).scalar() or 0
    return int(done) >= len(stage.objective_ids)


async def advance_stages(
    session: AsyncSession, cq_ids: Iterable[int], graphs: Optional[Dict[int, StageGraph]] = None,
) -> List[dict]:
    """Move each ACTIVE character quest through finished normal stages (stops on an ending, a fork, an
    unfinished stage or a lost claim; at most one pass over the stages). Returns the transitions. No commit."""
    ids = sorted({int(c) for c in cq_ids})
    if not ids:
        return []
    placeholders = ", ".join(f":ac{i}" for i in range(len(ids)))
    rows = (await session.execute(
        text(f"SELECT id, character_id, quest_id, current_stage_id FROM character_quests "
             f"WHERE id IN ({placeholders}) AND status = 'active' AND {not_overdue_sql('')}"),
        {**{f"ac{i}": c for i, c in enumerate(ids)}, DEADLINE_NOW_PARAM: _utcnow()},
    )).fetchall()
    if graphs is None:
        graphs = {}
    missing = {int(r[2]) for r in rows} - set(graphs)
    if missing:
        loaded = await stage_graphs(session, missing)
        graphs.update(loaded)
        for qid in missing - set(loaded):
            graphs[qid] = None  # stageless (cached)
    transitions: List[dict] = []
    for cq_id, character_id, quest_id, current_id in rows:
        graph = graphs.get(int(quest_id))
        if graph is None or current_id is None:
            continue
        current = graph.by_id.get(int(current_id))
        for _ in range(len(graph.stages)):
            if current is None or current.is_ending or current.is_fork:
                break
            if not await _stage_done(session, cq_id, current):
                break
            nxt = graph.next_of(current)
            if nxt is None or nxt.id == current.id:
                break
            if not await enter_stage(session, cq_id, current.id, nxt.id, VIA_OBJECTIVES, stage_title=nxt.title):
                break
            transitions.append(stage_transition(character_id, cq_id, quest_id, nxt, VIA_OBJECTIVES))
            current = nxt
    return transitions


async def seat_first_stage(session: AsyncSession, cq_id: int, character_id: int, quest_id: int) -> List[dict]:
    """Accept (§3.1): seat a freshly accepted character quest on the quest's first stage (history row
    via 'start', no notification), then run the generic advance loop once. Stageless quest -> []. No commit."""
    graph = await stage_graph(session, quest_id)
    if graph is None:
        return []
    if not await enter_stage(session, cq_id, None, graph.first.id, VIA_START, stage_title=graph.first.title):
        return []
    return await advance_stages(session, [cq_id], {int(quest_id): graph})


async def stage_details(session: AsyncSession, stage_ids: Iterable[int]) -> Dict[int, dict]:
    """{stage_id: {id, quest_id, title, description, is_ending, ending_title, reward_currency, reward_exp,
    reward_items (raw), reward_reputation, reward_fame, reward_shadow, reward_title_id}} — one query. Missing ids are absent."""
    ids = sorted({int(s) for s in stage_ids if s is not None})
    if not ids:
        return {}
    placeholders = ", ".join(f":sd{i}" for i in range(len(ids)))
    rows = (await session.execute(
        text(f"SELECT id, quest_id, title, description, is_ending, ending_title, reward_currency, reward_exp, "
             f"reward_items, reward_reputation, reward_fame, reward_shadow, reward_title_id, "
             f"wanted_region_id, wanted_country_id, wanted_points FROM quest_stages WHERE id IN ({placeholders})"),
        {f"sd{i}": s for i, s in enumerate(ids)},
    )).fetchall()
    return {int(r[0]): {
        "id": int(r[0]), "quest_id": int(r[1]), "title": r[2], "description": r[3], "is_ending": bool(r[4]),
        "ending_title": r[5], "reward_currency": int(r[6] or 0), "reward_exp": int(r[7] or 0),
        "reward_items": r[8],
        # FEAT-227: the ending's own reputation / fame (None = the quest's values)
        "reward_reputation": int(r[9]) if r[9] is not None else None,
        "reward_fame": int(r[10]) if r[10] is not None else None,
        "reward_shadow": int(r[11]) if r[11] is not None else None,  # FEAT-228
        "reward_title_id": int(r[12]) if r[12] is not None else None,  # FEAT-233
        # FEAT-271: «розыск за концовку» (see crud.ending_wanted)
        "wanted_region_id": int(r[13]) if r[13] is not None else None,
        "wanted_country_id": int(r[14]) if r[14] is not None else None,
        "wanted_points": int(r[15]) if r[15] is not None else None,
    } for r in rows}


def ending_label(stage: Optional[dict]) -> Optional[str]:
    """What the player sees as the ending: `ending_title`, else the stage title."""
    if not stage:
        return None
    return stage.get("ending_title") or stage.get("title")


async def stage_paths(session: AsyncSession, cq_ids: Iterable[int]) -> Dict[int, List[dict]]:
    """{cq_id: [{stage_id, title, via, choice_text, npc_id, entered_at, completed_at}]} oldest first — the
    stage path (history rows) of several character quests in one query. The order is the insertion order (id): the
    server clock may step back, `entered_at` is only shown."""
    ids = sorted({int(c) for c in cq_ids})
    if not ids:
        return {}
    placeholders = ", ".join(f":sp{i}" for i in range(len(ids)))
    rows = (await session.execute(
        text(f"SELECT character_quest_id, stage_id, stage_title, via, choice_text, npc_id, entered_at, "
             f"completed_at FROM character_quest_stages WHERE character_quest_id IN ({placeholders}) "
             f"ORDER BY character_quest_id, id"),
        {f"sp{i}": c for i, c in enumerate(ids)},
    )).fetchall()
    out: Dict[int, List[dict]] = {}
    for r in rows:
        out.setdefault(int(r[0]), []).append({
            "stage_id": int(r[1]), "title": r[2], "via": r[3], "choice_text": r[4],
            "npc_id": r[5], "entered_at": r[6], "completed_at": r[7],
        })
    return out


def choices_made_on(path: List[dict]) -> List[Optional[str]]:
    """The history stores on each row the dialogue answer that LED INTO that stage; the player sees the
    answer they gave ON a stage (the one that took them out of it): row i gets the choice of row i+1."""
    return [path[i + 1].get("choice_text") if i + 1 < len(path) else None for i in range(len(path))]


async def close_path(session: AsyncSession, cq_id: int) -> None:
    """Completion: close the open history row (the ending). No commit."""
    await session.execute(
        text("UPDATE character_quest_stages SET completed_at = :now "
             "WHERE character_quest_id = :cq AND completed_at IS NULL"),
        {"now": _utcnow(), "cq": int(cq_id)},
    )


async def _history_stage_ids(session: AsyncSession, cq_id: int) -> List[int]:
    """Stage ids of the character quest's path, latest first."""
    rows = (await session.execute(
        text("SELECT stage_id FROM character_quest_stages WHERE character_quest_id = :cq "
             "ORDER BY id DESC"),
        {"cq": int(cq_id)},
    )).fetchall()
    return [int(r[0]) for r in rows]


def _reseat_target(graph: StageGraph, history: Sequence[int]) -> Stage:
    for sid in history:
        if sid in graph.by_id:
            return graph.by_id[sid]
    return graph.first


async def reconcile_holders(session: AsyncSession, quest_id: int) -> List[dict]:
    """§3.2.4: bring every ACTIVE holder in line with the quest's (just saved) stages. No commit.

    * stageless now: `current_stage_id` cleared (open history rows closed, the path is kept);
    * not seated (the quest just got stages): seated on the first stage (via 'edit');
    * current stage deleted: back to the latest stage of the holder's path that still exists, else the first;
    * then `advance_stages` for everyone (stages whose objectives are already done are passed; a fork stops).
    Holders are processed in pages of 500. Returns the transitions (for the «Новый этап» notification)."""
    graph = await stage_graph(session, quest_id)
    if graph is None:
        await session.execute(
            text("UPDATE character_quest_stages SET completed_at = :now WHERE completed_at IS NULL "
                 "AND character_quest_id IN (SELECT id FROM character_quests "
                 "WHERE quest_id = :q AND status = 'active')"),
            {"now": _utcnow(), "q": int(quest_id)},
        )
        await session.execute(
            text("UPDATE character_quests SET current_stage_id = NULL "
                 "WHERE quest_id = :q AND status = 'active' AND current_stage_id IS NOT NULL"),
            {"q": int(quest_id)},
        )
        return []
    graphs = {int(quest_id): graph}
    transitions: List[dict] = []
    last_id = 0
    while True:
        holders = (await session.execute(
            text("SELECT id, character_id, current_stage_id FROM character_quests "
                 "WHERE quest_id = :q AND status = 'active' AND id > :last ORDER BY id LIMIT :lim"),
            {"q": int(quest_id), "last": last_id, "lim": RECONCILE_PAGE_SIZE},
        )).fetchall()
        if not holders:
            break
        for cq_id, character_id, current_id in holders:
            if current_id is not None and int(current_id) in graph.by_id:
                continue
            if current_id is None:
                target = graph.first
            else:
                target = _reseat_target(graph, await _history_stage_ids(session, cq_id))
            if await enter_stage(session, cq_id, current_id, target.id, VIA_EDIT, stage_title=target.title):
                transitions.append(stage_transition(character_id, cq_id, quest_id, target, VIA_EDIT))
        transitions += await advance_stages(session, [h[0] for h in holders], graphs)
        last_id = int(holders[-1][0])
        if len(holders) < RECONCILE_PAGE_SIZE:
            break
    return transitions
