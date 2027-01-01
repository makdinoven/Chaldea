"""FEAT-257 — a quest decision is made by a post («Решение: <житель>»).

A dialogue answer that moves (`quest_set_stage`) or fails (`quest_fail`) a quest is never applied by a click: the
click puts a chip into the post composer, and the post applies it.

* ``walk_tree`` — what this character can reach in the NPC's active tree without making a decision, and the decisions
  offered there. Read only: node actions are never executed, effect answers are never walked through.
* ``option_key`` — identity of an answer by its effect and words; it survives a tree re-save (node / option ids do not).
* ``check_for_post`` — the early check of a post with a decision, before anything is spent.
* ``deliver_gift`` — the item / gold / experience of the answer node, given exactly once (claim + operation key shared
  with the dialogue button); an undelivered one stays ``pending`` and the quest sweep retries it (``sweep_step``).
* ``after_choice`` / ``reachable_node`` — the rest of the conversation about the newest decision.
* ``ChoiceApplier`` — the ``crud.create_post(before_commit=…)`` hook: the stage claim (or the failure), the pinned
  memory line and the ``post_quest_choices`` row commit or roll back together with the post.

Option texts are private: they go only to the author (and staff) and never into a log or a public payload.
"""

import hashlib
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Tuple

import httpx
from fastapi import HTTPException
from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import copies_limit  # FEAT-277
import econ_core
import econ_ledger
import models
import npc_ai_prompts
import npc_fates
import quest_requirements
import reputation_read
import schemas
from config import settings
from database import async_session
from rabbitmq_publisher import publish_notification

logger = logging.getLogger(__name__)

QUEST_CHOICE_SYMBOL_COST = 300        # «Решение»: the same price as «Вскрыть письмо»
FACT_TITLE_MAX = 80
OPTION_TEXT_MAX = 500
GIFT_GRACE = timedelta(minutes=1)     # the inline delivery goes first; the sweep takes over after it

GIFT_ACTIONS = ("give_item", "give_gold", "give_xp")
ACTION_NONE, ACTION_PENDING, ACTION_MANUAL = "none", "pending", "manual"
ACTION_DONE, ACTION_FAILED = "done", "failed"
REACTION_PENDING, REACTION_AI, REACTION_READY, REACTION_NONE = "pending", "ai", "ready", "none"

MSG_NOT_HERE = "Решение можно принять, только когда вы рядом с жителем"
MSG_NPC_CANNOT_LISTEN = "Житель сейчас не может вас выслушать"
MSG_ADDRESS_NPC = "Обратитесь к жителю в этом же посте: отметьте «Диалог с НПС»"
MSG_NOTHING_TO_CONTINUE = "Продолжать нечего — начните разговор заново"
MSG_GIFT_LATER_ITEM = "Предмет будет выдан чуть позже"
MSG_GIFT_LATER = "Награда будет выдана чуть позже"
MSG_GIFT_FAILED = "Предмет больше не существует — сообщите администрации"
MSG_GIFT_LATE = "Задание «{title}»: {message}"
AFTER_CHOICE_TTL = timedelta(hours=24)
GIFT_TIMEOUT_S = 5.0
GIFT_RETRY_MAX_MINUTES = 60
SWEEP_LIMIT = 50
REACTION_STALE_AFTER = timedelta(minutes=5)   # an AI reply takes up to ~2 minutes; older = it will not come
REACTION_GIVE_UP_AFTER = timedelta(hours=24)   # a ready line that still fails: the answer goes to the author personally
MSG_READY_REPLY = "{npc} отвечает вам в «{location}»"
MSG_ANSWER_PERSONAL = "Ответ «{npc}» на ваше решение по делу «{title}»: {text}"
FACT_TEMPLATE = "Решение по делу «{title}»: {text}"


# ------------------------------------------------------------------------------------------------- the tree

@dataclass
class TreeOption:
    id: int
    node_id: int
    text: str
    next_node_id: Optional[int]
    sort_order: int
    conditions: Optional[list]
    quest_effect: Optional[dict]
    show_locked: bool


@dataclass
class TreeNode:
    """The columns of a dialogue node `crud._build_node_response` reads (plain values, no ORM state)."""
    id: int
    npc_text: str
    is_root: bool
    sort_order: int
    action_type: Optional[str]
    action_data: Optional[dict]
    claim_key: str
    options: List[TreeOption] = field(default_factory=list)


@dataclass(frozen=True)
class Choice:
    option_key: str
    quest_id: int
    quest_title: str
    text: str
    effect: dict
    answer: Optional[TreeNode]


@dataclass
class DialogueWalk:
    start: TreeNode
    tree: Dict[int, TreeNode]                                  # every node of the active tree
    nodes: Dict[int, TreeNode]                                 # reachable without a decision
    choices: List[Choice]
    quest_texts: Dict[int, List[str]]                          # quest id -> answers written for that quest
    ctx: "quest_requirements.RequirementContext"

    def find(self, key: str) -> Optional[Choice]:
        return next((c for c in self.choices if c.option_key == key), None)


def option_key(effect: dict, option_text: str) -> str:
    """sha1 of the effect and the words (whitespace collapsed) — no node / option id inside."""
    quest_id, to_id, _froms = crud._effect_ids(effect)
    words = " ".join((option_text or "").split())
    return hashlib.sha1(f"{effect.get('type')}|{quest_id}|{to_id or 0}|{words}".encode("utf-8")).hexdigest()


async def load_active_tree(session: AsyncSession, npc_id: int) -> Dict[int, TreeNode]:
    """{node id: node} of the NPC's active tree (the same tree as `crud.get_active_dialogue_for_npc`), {} without
    one. Plain column reads: inside a post's transaction the ORM identity map must not answer with stale nodes."""
    tree_id = (await session.execute(
        select(models.DialogueTree.id)
        .where(models.DialogueTree.npc_id == int(npc_id), models.DialogueTree.is_active == True)  # noqa: E712
        .order_by(models.DialogueTree.id).limit(1))).scalar()
    if tree_id is None:
        return {}
    n = models.DialogueNode
    nodes = {int(r[0]): TreeNode(int(r[0]), r[1], bool(r[2]), int(r[3] or 0), r[4], crud._parse_json(r[5]), str(r[6]))
             for r in (await session.execute(
                 select(n.id, n.npc_text, n.is_root, n.sort_order, n.action_type, n.action_data, n.claim_key)
                 .where(n.tree_id == tree_id).order_by(n.sort_order, n.id))).fetchall()}
    if not nodes:
        return {}
    o = models.DialogueOption
    rows = (await session.execute(
        select(o.id, o.node_id, o.text, o.next_node_id, o.sort_order, o.conditions, o.quest_effect, o.show_locked)
        .where(o.node_id.in_(list(nodes))).order_by(o.sort_order, o.id))).fetchall()
    for r in rows:
        nodes[int(r[1])].options.append(TreeOption(
            int(r[0]), int(r[1]), r[2], int(r[3]) if r[3] is not None else None, int(r[4] or 0), r[5], r[6],
            bool(r[7])))
    return nodes


def _root(nodes: Dict[int, TreeNode]) -> TreeNode:
    """The flagged root, else the first node (the rule of `crud.get_active_dialogue_for_npc`)."""
    return next((n for n in nodes.values() if n.is_root), None) or next(iter(nodes.values()))


def _positive_quest_ids(conditions: Iterable[dict]) -> List[int]:
    out = []
    for c in conditions:
        if c.get("kind") in quest_requirements.QUEST_KINDS and not quest_requirements._negated(c):
            quest_id = crud._int_or_none(c.get("quest_id"))
            if quest_id is not None and quest_id not in out:
                out.append(quest_id)
    return out


async def walk_tree(session: AsyncSession, npc_id: int, character_id: int,
                    start_claim_key: Optional[str] = None) -> Optional[DialogueWalk]:
    """Breadth-first over the NPC's active tree from the root (or from the node with `start_claim_key`), through the
    answers whose conditions hold. An applicable effect answer becomes a `Choice` and is not walked through; a
    locked one is neither. None = no active tree / no such start node."""
    tree = await load_active_tree(session, npc_id)
    if not tree:
        return None
    if start_claim_key is None:
        start = _root(tree)
    else:
        start = next((n for n in tree.values() if n.claim_key == str(start_claim_key)), None)
        if start is None:
            return None
    ctx = quest_requirements.RequirementContext(session, int(character_id), crud._utcnow())
    logics = {o.id: crud.option_logic(o) for n in tree.values() for o in n.options}
    requirements, stage_ids = [], []
    for logic in logics.values():
        if logic is None:
            continue
        requirements += crud._condition_requirements(logic["conditions"], npc_id)
        if logic["effect"] is not None and crud._effect_ids(logic["effect"])[1] is not None:
            stage_ids.append(crud._effect_ids(logic["effect"])[1])
    await quest_requirements.prefetch(ctx, requirements)
    if stage_ids:
        await ctx.stages(stage_ids)

    walk = DialogueWalk(start=start, tree=tree, nodes={start.id: start}, choices=[], quest_texts={}, ctx=ctx)
    queue = deque([start])
    while queue:
        node = queue.popleft()
        for option in node.options:
            logic = logics[option.id]
            answer = tree.get(option.next_node_id) if option.next_node_id is not None else None
            if logic is not None:
                effect = logic["effect"]
                if effect is not None and not await crud._effect_applicable(ctx, effect):
                    continue
                if logic["conditions"]:
                    results = await quest_requirements.evaluate(
                        ctx, crud._condition_requirements(logic["conditions"], npc_id), dialogue=True,
                        source_hints=False)
                    if quest_requirements.locked_reason(results) is not None:
                        continue
                if effect is not None:
                    key = option_key(effect, option.text)
                    if walk.find(key) is None:
                        quest_id = crud._effect_ids(effect)[0]
                        title = (await ctx.quest_infos([quest_id]))[quest_id][0] or ""
                        walk.choices.append(Choice(key, quest_id, title, option.text, effect, answer))
                    continue
                if answer is not None and (answer.npc_text or "").strip():
                    for quest_id in _positive_quest_ids(logic["conditions"]):
                        texts = walk.quest_texts.setdefault(quest_id, [])
                        if answer.npc_text not in texts:
                            texts.append(answer.npc_text)
            if answer is not None and answer.id not in walk.nodes:
                walk.nodes[answer.id] = answer
                queue.append(answer)
    return walk


# ------------------------------------------------------------------------------------------------- checks

async def npc_state(session: AsyncSession, npc_id: int) -> Optional[dict]:
    """{name, location_id, listens} of an NPC, None when the character is not an NPC. `listens` = alive and
    conscious."""
    row = (await session.execute(text(
        "SELECT name, current_location_id, npc_status, unconscious_until FROM characters "
        "WHERE id = :id AND is_npc = 1"), {"id": int(npc_id)})).first()
    if row is None:
        return None
    until = crud._as_datetime(row[3])
    return {"name": row[0], "location_id": int(row[1]) if row[1] is not None else None,
            "listens": (row[2] or "alive") == "alive" and (until is None or until <= crud._utcnow())}


async def require_near_npc(session: AsyncSession, character_id: int, npc_id: int,
                           location_id: Optional[int] = None) -> int:
    """The NPC can listen, and the character stands next to it (and at `location_id`, where the post is written) —
    409 otherwise. Returns the NPC's location."""
    npc = await npc_state(session, npc_id)
    if npc is None or not npc["listens"]:
        raise HTTPException(status_code=409, detail=MSG_NPC_CANNOT_LISTEN)
    here = await crud.get_character_location(session, character_id)
    if npc["location_id"] is None or here is None or int(here) != npc["location_id"] \
            or (location_id is not None and int(location_id) != npc["location_id"]):
        raise HTTPException(status_code=409, detail=MSG_NOT_HERE)
    return npc["location_id"]


async def _missing_error(session: AsyncSession, walk: Optional[DialogueWalk], character_id: int, quest_id: int,
                         key: str) -> HTTPException:
    """Why the answer with this key is not among the character's choices now."""
    ctx = walk.ctx if walk is not None else quest_requirements.RequirementContext(
        session, int(character_id), crud._utcnow())
    effects = []
    for node in (walk.tree.values() if walk is not None else ()):
        for option in node.options:
            logic = crud.option_logic(option)
            if logic is not None and logic["effect"] is not None:
                effects.append((option_key(logic["effect"], option.text), logic["effect"]))
    named = next((e for k, e in effects if k == key), None)
    if named is not None:
        quest_id = crud._effect_ids(named)[0]
    active = (await ctx.active_quests()).get(int(quest_id))
    if active is None:
        return HTTPException(status_code=409, detail=crud.MSG_CHOICE_QUEST_NOT_TAKEN)
    if named is not None:
        left_fork = not await crud._effect_applicable(ctx, named) and not await crud.effect_target_missing(ctx, named)
    else:  # the tree was edited: the stage is still decided here, or the last step was a decision already
        same_quest = [e for _k, e in effects if crud._effect_ids(e)[0] == int(quest_id)]
        still_open = any([await crud._effect_applicable(ctx, e) for e in same_quest])
        via = (await session.execute(text(
            "SELECT via FROM character_quest_stages WHERE character_quest_id = :cq "
            "ORDER BY id DESC LIMIT 1"), {"cq": active[0]})).scalar()
        left_fork = not still_open and via == crud.quest_stages.VIA_DIALOGUE
    return HTTPException(status_code=409,
                         detail=crud.MSG_CHOICE_ALREADY_MADE if left_fork else crud.MSG_CHOICE_CHANGED)


async def resolve(session: AsyncSession, character_id: int, choice: "schemas.QuestChoiceIn") -> Choice:
    """The character's available answer with this key, or 409 with the reason."""
    walk = await walk_tree(session, choice.npc_id, character_id)
    found = walk.find(choice.option_key) if walk is not None else None
    if found is None:
        raise await _missing_error(session, walk, character_id, choice.quest_id, choice.option_key)
    return found


async def check_for_post(session: AsyncSession, character_id: int, location_id: int,
                         choice: "schemas.QuestChoiceIn", addressed_npc_ids: Iterable[int]) -> Choice:
    """Every check of a decision before the post spends anything (§3.2 errors). The route also checks the activity
    lock. `addressed_npc_ids` = the `npc_dialogue` targets of this very post: they open the dialogue themselves.
    Returns the answer found (its quest is the real one, `choice.quest_id` is only the client's word)."""
    npc_id = int(choice.npc_id)
    npc_location = await require_near_npc(session, character_id, npc_id, location_id)
    if npc_id not in {int(i) for i in addressed_npc_ids} and not await crud.check_action_gate(
            session, character_id, npc_location, "npc_dialogue", npc_id):
        raise HTTPException(status_code=403, detail=MSG_ADDRESS_NPC)
    await reputation_read.require_npc_tier(session, character_id, npc_id)
    return await resolve(session, character_id, choice)


# ------------------------------------------------------------------------------------------------- talk_to

@dataclass(frozen=True)
class Talk:
    """An open objective about a talk to an NPC (`talk_to`, or the `rp_post` of a quest chip) — with the stage as it was
    BEFORE the conversation counted."""
    npc_id: int
    npc_name: str
    character_quest_id: int
    objective_id: int
    quest_id: int
    quest_title: str
    objective_text: str
    stage_title: Optional[str]
    stage_description: Optional[str]


async def open_talks(session: AsyncSession, character_id: int, npc_id: int, npc_name: str = "") -> List[Talk]:
    """The unfinished `talk_to` objectives of the character's current stages this NPC closes. Read only."""
    rows = (await session.execute(text(
        "SELECT cq.id, qo.id, cq.quest_id, q.title, qo.description, s.title, s.description "
        "FROM character_quest_progress cqp "
        "JOIN character_quests cq ON cq.id = cqp.character_quest_id "
        "JOIN quest_objectives qo ON qo.id = cqp.objective_id "
        "JOIN quests q ON q.id = cq.quest_id LEFT JOIN quest_stages s ON s.id = cq.current_stage_id "
        "WHERE cq.character_id = :c AND cq.status = 'active' AND cqp.is_completed = 0 "
        "AND qo.objective_type = 'talk_to' AND (qo.target_id IS NULL OR qo.target_id = :n) "
        f"AND {crud.quest_stages.STAGE_SCOPE_SQL} AND {crud.quest_stages.NOT_OVERDUE_SQL} ORDER BY cq.id, qo.id"),
        {"c": int(character_id), "n": int(npc_id),
         crud.quest_stages.DEADLINE_NOW_PARAM: crud._utcnow()})).fetchall()
    return [Talk(int(npc_id), npc_name or "", int(r[0]), int(r[1]), int(r[2]), r[3] or "", r[4] or "", r[5], r[6])
            for r in rows]


async def talks_for_post(session: AsyncSession, character_id: int, location_id: int,
                         npc_ids: Iterable[int]) -> List[Talk]:
    """What a post addressing these NPCs will count (§3.7), collected before the post is created: only NPCs that
    stand at the post's location, are alive and conscious and whose reputation tier lets the character in."""
    out: List[Talk] = []
    for npc_id in npc_ids:
        npc = await npc_state(session, npc_id)
        if npc is None or not npc["listens"] or npc["location_id"] != int(location_id):
            continue
        talks = await open_talks(session, character_id, npc_id, npc["name"])
        if talks and not await reputation_read.npc_gate_failure(session, character_id, npc_id):
            out += talks
    return out


async def chips_for_post(session: AsyncSession, selected: List[dict], npc_ids: Iterable[int]) -> List[Talk]:
    """The quest chips of a post that are written TO an addressed NPC (`rp_post` with the intent `npc_dialogue`; without
    a target — to every addressed one), with the stage as it is now: call it before the post counts. ``selected`` =
    `crud.select_post_quest_objectives` rows. Read only."""
    chips = [o for o in selected if o.get("intent") == "npc_dialogue"]
    npc_ids = [int(n) for n in npc_ids]
    if not chips or not npc_ids:
        return []
    stages = {int(r[0]): (r[1], r[2]) for r in (await session.execute(text(
        "SELECT cq.id, s.title, s.description FROM character_quests cq "
        "LEFT JOIN quest_stages s ON s.id = cq.current_stage_id WHERE cq.id IN :ids").bindparams(
            bindparam("ids", expanding=True)), {"ids": sorted({o["character_quest_id"] for o in chips})})).fetchall()}
    return [Talk(npc_id, "", o["character_quest_id"], o["objective_id"], o["quest_id"], o["quest_title"] or "",
                 o["description"] or "", *stages.get(o["character_quest_id"], (None, None)))
            for npc_id in npc_ids for o in chips if o["intent_target_id"] in (None, npc_id)]


async def talk_gate_id(session: AsyncSession, character_id: int, npc_id: int, location_id: int) -> Optional[int]:
    """The newest open `npc_dialogue` gate for this NPC — a conversation counts once per gate."""
    value = (await session.execute(
        crud._gate_match_clause(character_id, location_id, "npc_dialogue", npc_id)
        .with_only_columns(models.ActionGate.id).order_by(models.ActionGate.id.desc()).limit(1))).scalar()
    return int(value) if isinstance(value, int) else None


async def count_talks(session: AsyncSession, character_id: int, location_id: int, talks: Iterable[Talk],
                      transitions: list) -> List[Talk]:
    """Count the conversations, each once per gate (a receipt shared by the post and the dialogue window), in the
    given order. Commits per objective. Returns those THIS call counted; `transitions` go to `quest_notify`."""
    counted: List[Talk] = []
    for talk in talks:
        gate_id = await talk_gate_id(session, character_id, talk.npc_id, location_id)
        if gate_id is None:
            continue
        result = await crud.process_quest_event_batch(session, None, [{
            "character_id": int(character_id), "event_type": "talk_to", "increment": 1, "target_id": talk.npc_id,
            "meta": {"quest_objective_ids": [talk.objective_id]},
            "source_key": f"talk:{gate_id}:{talk.character_quest_id}:{talk.objective_id}"}], transitions)
        if result["updated"]:
            counted.append(talk)
    return counted


# ------------------------------------------------------------------------------------------------- applying

def _action_snapshot(answer: Optional[TreeNode]) -> tuple:
    """(action_type, action_data, action_state) of the answer node at the moment of the decision."""
    if answer is None or not answer.action_type:
        return None, None, ACTION_NONE
    try:
        action, data = schemas.normalize_dialogue_action(answer.action_type, answer.action_data)
    except ValueError:
        logger.error("FEAT-257: the action of dialogue node %s is misconfigured", answer.id)
        return str(answer.action_type)[:30], None, ACTION_FAILED
    return action, data, ACTION_PENDING if action in GIFT_ACTIONS else ACTION_MANUAL


def _clip(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


async def _pin_decision(session: AsyncSession, character_id: int, npc_id: int, choice: Choice,
                        stage_id: Optional[int]) -> None:
    """The decision as a durable line of the NPC's memory (one per quest: a later decision replaces it)."""
    await session.execute(text(
        "DELETE FROM npc_ai_pinned_facts WHERE character_id = :c AND npc_id = :n AND source = :src AND quest_id = :q"),
        {"c": int(character_id), "n": int(npc_id), "src": npc_fates.PIN_SOURCE_CHOICE, "q": choice.quest_id})
    fact = _clip(FACT_TEMPLATE.format(title=_clip(choice.quest_title, FACT_TITLE_MAX),
                                      text=" ".join(choice.text.split())), schemas.NPC_PINNED_FACT_MAX)
    await npc_fates.pin_fact(session, character_id=character_id, npc_id=npc_id, fact=fact,
                             source=npc_fates.PIN_SOURCE_CHOICE, quest_id=choice.quest_id, stage_id=stage_id)


class ChoiceApplier:
    """The `before_commit` hook of a decision post. The answer is resolved again on the fresh snapshot; any
    exception rolls back the post, the letter and the decision together. After the commit `effect` holds what
    happened (for the notifications and the response)."""

    def __init__(self, character_id: int, choice: "schemas.QuestChoiceIn"):
        self.character_id = int(character_id)
        self.choice = choice
        self.effect: Optional["crud.EffectResult"] = None

    async def __call__(self, session: AsyncSession, post_id: int) -> None:
        npc_id = int(self.choice.npc_id)
        found = await resolve(session, self.character_id, self.choice)
        effect = await crud.apply_option_effect(session, self.character_id, npc_id, found.text, found.effect)
        await _pin_decision(session, self.character_id, npc_id, found, effect.to_stage_id)
        action, data, state = _action_snapshot(found.answer)
        now: datetime = crud._utcnow()
        session.add(models.PostQuestChoice(
            post_id=int(post_id), character_id=self.character_id, npc_id=npc_id, quest_id=effect.quest_id,
            character_quest_id=effect.cq_id, effect=found.effect["type"], from_stage_id=effect.from_stage_id,
            to_stage_id=effect.to_stage_id, option_text=found.text[:OPTION_TEXT_MAX],
            answer_text=found.answer.npc_text if found.answer is not None else None,
            answer_claim_key=found.answer.claim_key if found.answer is not None else None,
            action_type=action, action_data=data, action_state=state, action_attempts=0,
            action_next_at=now + GIFT_GRACE if state == ACTION_PENDING else None,
            reaction_state=REACTION_PENDING, created_at=now))
        await session.flush()
        self.effect = effect


def choice_applier(character_id: int, choice: Optional["schemas.QuestChoiceIn"]) -> Optional[ChoiceApplier]:
    return ChoiceApplier(character_id, choice) if choice is not None else None


def compose_hooks(*hooks):
    """One `before_commit` callable out of several (None ones skipped), None when there is nothing to run."""
    active = [h for h in hooks if h is not None]
    if not active:
        return None

    async def _run(session: AsyncSession, post_id: int) -> None:
        for hook in active:
            await hook(session, post_id)
    return _run


# ------------------------------------------------------------------------------------------------- reading

async def choice_marks_for_posts(session: AsyncSession, post_ids: Iterable[int]) -> Dict[int, dict]:
    """{post_id: {npc_id, npc_name}} — public: only whom the decision was told to. Best effort (none on error)."""
    ids = sorted({int(p) for p in post_ids or [] if p})
    if not ids:
        return {}
    try:
        rows = (await session.execute(text(
            "SELECT pqc.post_id, pqc.npc_id, c.name FROM post_quest_choices pqc "
            "LEFT JOIN characters c ON c.id = pqc.npc_id WHERE pqc.post_id IN :ids")
            .bindparams(bindparam("ids", expanding=True)), {"ids": ids})).fetchall()
    except Exception as exc:
        logger.warning("choice_marks_for_posts failed: %s", type(exc).__name__)
        return {}
    return {int(r[0]): {"npc_id": int(r[1]), "npc_name": r[2]} for r in rows}


async def own_choices(session: AsyncSession, character_id: int, post_ids: Iterable[int]) -> List[dict]:
    """The exact decisions of this character's own posts (the route checks the ownership)."""
    ids = sorted({int(p) for p in post_ids})
    if not ids:
        return []
    rows = (await session.execute(text(
        "SELECT pqc.post_id, q.title, pqc.option_text FROM post_quest_choices pqc "
        "LEFT JOIN quests q ON q.id = pqc.quest_id "
        "WHERE pqc.character_id = :c AND pqc.post_id IN :ids ORDER BY pqc.post_id")
        .bindparams(bindparam("ids", expanding=True)), {"c": int(character_id), "ids": ids})).fetchall()
    return [{"post_id": int(r[0]), "quest_title": r[1] or "", "text": r[2]} for r in rows]


@dataclass
class ChoiceRow:
    """A stored decision (plain values)."""
    post_id: int
    character_id: int
    npc_id: int
    quest_id: int
    character_quest_id: int
    effect: str
    from_stage_id: Optional[int]
    to_stage_id: Optional[int]
    option_text: str
    answer_text: Optional[str]
    answer_claim_key: Optional[str]
    action_type: Optional[str]
    action_data: Optional[dict]
    action_state: str
    action_attempts: int
    reaction_state: str
    created_at: datetime

    @property
    def has_answer(self) -> bool:
        return bool((self.answer_text or "").strip())


_ROW_COLUMNS = [getattr(models.PostQuestChoice, name) for name in ChoiceRow.__dataclass_fields__]


async def load_row(session: AsyncSession, post_id: int) -> Optional[ChoiceRow]:
    row = (await session.execute(
        select(*_ROW_COLUMNS).where(models.PostQuestChoice.post_id == int(post_id)))).first()
    return ChoiceRow(*row) if row is not None else None


async def after_choice(session: AsyncSession, character_id: int, npc_id: int) -> Optional[ChoiceRow]:
    """The newest decision of this pair whose conversation can still be continued: it has an answer, and its quest
    is active or the decision is under 24 hours old. None otherwise."""
    pqc = models.PostQuestChoice
    row = (await session.execute(
        select(*_ROW_COLUMNS).where(pqc.character_id == int(character_id), pqc.npc_id == int(npc_id))
        .order_by(pqc.post_id.desc()).limit(1))).first()
    if row is None:
        return None
    choice = ChoiceRow(*row)
    if choice.answer_claim_key is None and not choice.has_answer:
        return None
    if crud._utcnow() - choice.created_at < AFTER_CHOICE_TTL:
        return choice
    return choice if await quest_is_active(session, choice.character_quest_id) else None


async def quest_is_active(session: AsyncSession, character_quest_id: int) -> bool:
    return (await session.execute(text("SELECT status FROM character_quests WHERE id = :cq"),
                                  {"cq": int(character_quest_id)})).scalar() == "active"


async def quest_title(session: AsyncSession, quest_id: int) -> str:
    return (await session.execute(text("SELECT title FROM quests WHERE id = :q"), {"q": int(quest_id)})).scalar() or ""


async def after_choice_node(session: AsyncSession, character_id: int, npc_id: int) -> dict:
    """The answer node of the newest decision as `DialogueNodeResponse`: the node of the tree with its plain answers
    and — while it is still owed / allowed — its action. The node is gone -> the stored text alone. 404 when there
    is nothing to continue."""
    row = await after_choice(session, character_id, npc_id)
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_NOTHING_TO_CONTINUE)
    walk = await walk_tree(session, npc_id, character_id, row.answer_claim_key) if row.answer_claim_key else None
    if walk is None:
        if not row.has_answer:
            raise HTTPException(status_code=404, detail=MSG_NOTHING_TO_CONTINUE)
        return {"id": 0, "npc_text": row.answer_text, "action_type": None, "action_data": None, "options": [],
                "is_end": True}
    data = crud._build_node_response(walk.start, with_logic=True)
    if row.action_state not in (ACTION_PENDING, ACTION_MANUAL) or data["action_type"] != row.action_type:
        data["action_type"], data["action_data"] = None, None
    return await crud.filter_dialogue_options(session, data, character_id, npc_id)


async def reachable_node(session: AsyncSession, character_id: int, npc_id: int,
                         node_id: int) -> tuple:
    """(reachable, after-choice row | None): may this character stand at the node now — in the conversation from the
    root, or in the one that continues the newest decision. The row comes only when the node IS the answer node of
    that decision and is not an ordinary reachable node."""
    walk = await walk_tree(session, npc_id, character_id)
    if walk is None:
        return False, None
    ordinary = int(node_id) in walk.nodes
    row = await after_choice(session, character_id, npc_id)
    answer = next((n for n in walk.tree.values() if row is not None and n.claim_key == row.answer_claim_key), None)
    if answer is not None and answer.id == int(node_id):
        # a gift is owed by the decision even where the node can also be reached by plain answers
        return True, row if not ordinary or row.action_state == ACTION_PENDING else None
    if ordinary:
        return True, None
    if answer is None:
        return False, None
    rest = await walk_tree(session, npc_id, character_id, row.answer_claim_key)
    return rest is not None and int(node_id) in rest.nodes, None


# ------------------------------------------------------------------------------------------------- actions

@dataclass
class GiftResult:
    """`state` = the action state now; `given` = THIS call handed it over; the rest — for the texts."""
    state: str
    given: bool = False
    message: str = ""
    extra: dict = field(default_factory=dict)      # the action's own fields of `DialogueActionResponse`

    def as_choice_gift(self) -> Optional[dict]:
        """`ChoiceGift` of the create response (None: nothing to tell)."""
        if self.given or self.state in (ACTION_PENDING, ACTION_FAILED):
            return {"message": self.message, "pending": self.state == ACTION_PENDING}
        return None


async def claim_manual(session: AsyncSession, post_id: int) -> bool:
    """A teleport / heal after a decision works once: manual -> done. Commits. False = already used."""
    result = await session.execute(text(
        "UPDATE post_quest_choices SET action_state = :done WHERE post_id = :p AND action_state = :manual"),
        {"done": ACTION_DONE, "manual": ACTION_MANUAL, "p": int(post_id)})
    await session.commit()
    return result.rowcount == 1


async def release_manual(session: AsyncSession, post_id: int) -> None:
    """The action failed: it may be tried again. Commits."""
    await session.execute(text(
        "UPDATE post_quest_choices SET action_state = :manual WHERE post_id = :p AND action_state = :done"),
        {"done": ACTION_DONE, "manual": ACTION_MANUAL, "p": int(post_id)})
    await session.commit()


async def _set_gift_state(session: AsyncSession, post_id: int, state: str) -> None:
    await session.execute(text(
        "UPDATE post_quest_choices SET action_state = :s, action_next_at = NULL "
        "WHERE post_id = :p AND action_state = :pending"),
        {"s": state, "p": int(post_id), "pending": ACTION_PENDING})


async def _postpone_gift(post_id: int, attempts: int) -> None:
    """Still owed: the next try in 2^attempts minutes (at most an hour), without a limit on attempts."""
    minutes = min(2 ** min(attempts + 1, 10), GIFT_RETRY_MAX_MINUTES)
    async with async_session() as s:
        await s.execute(text(
            "UPDATE post_quest_choices SET action_attempts = action_attempts + 1, action_next_at = :at "
            "WHERE post_id = :p AND action_state = :pending"),
            {"at": crud._utcnow() + timedelta(minutes=minutes), "p": int(post_id), "pending": ACTION_PENDING})
        await s.commit()


async def _grant_item(session: AsyncSession, row: ChoiceRow, claim_id: int) -> GiftResult:
    item_id, quantity = int(row.action_data["item_id"]), int(row.action_data["quantity"])
    await session.commit()  # the claim is kept, no transaction across the call
    async with httpx.AsyncClient(timeout=GIFT_TIMEOUT_S) as client:
        resp = await client.post(
            f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{row.character_id}/items",
            json={"item_id": item_id, "quantity": quantity,
                  "operation_key": crud.dialogue_gift_key(row.character_id, row.answer_claim_key),
                  "check_copies": True},
            headers=crud._internal_token_headers())
    exhausted = copies_limit.exhausted_info(resp)
    if exhausted is not None:
        # FEAT-277: the gift is gone from the world — marks instead (NPC region treasury, claim done once)
        message = await copies_limit.compensate(
            session, row.character_id, exhausted, quantity, op_type=econ_core.OP_NPC_DIALOGUE_GIFT,
            location_id=await crud.get_npc_location(session, row.npc_id),
            idempotency_key=crud.dialogue_gift_key(row.character_id, row.answer_claim_key),
            metadata={"npc_id": row.npc_id, "post_id": row.post_id})
        await crud.finish_gift_claim(session, claim_id)
        await _set_gift_state(session, row.post_id, ACTION_DONE)
        await session.commit()
        return GiftResult(ACTION_DONE, True, message)
    if resp.status_code == 404:
        logger.error("FEAT-257: the gift of decision post %s cannot be given: item %s is gone", row.post_id, item_id)
        await _set_gift_state(session, row.post_id, ACTION_FAILED)
        await session.commit()
        return GiftResult(ACTION_FAILED, message=MSG_GIFT_FAILED)
    if resp.status_code != 200:
        raise RuntimeError(f"inventory http {resp.status_code}")
    await crud.finish_gift_claim(session, claim_id)
    await _set_gift_state(session, row.post_id, ACTION_DONE)
    await session.commit()
    name = None
    try:
        name = (await crud.get_item_infos(session, [item_id])).get(item_id, (None, None))[0]
    except Exception as exc:  # the item is given — only its name is unknown
        logger.warning("FEAT-257: the name of item %s was not read: %s", item_id, type(exc).__name__)
    message = f"Вы получили: {name or f'предмет #{item_id}'}" + (f" ×{quantity}" if quantity > 1 else "")
    return GiftResult(ACTION_DONE, True, message,
                      {"item": {"item_id": item_id, "item_name": name, "quantity": quantity}})


async def _grant_gold(session: AsyncSession, row: ChoiceRow) -> GiftResult:
    amount = int(row.action_data["amount"])
    balance = await crud.pay_character(
        session, row.character_id, amount, op_type=econ_core.OP_NPC_DIALOGUE_GIFT,
        location_id=await crud.get_npc_location(session, row.npc_id),
        metadata={"npc_id": row.npc_id, "post_id": row.post_id, "claim_key": row.answer_claim_key},
        idempotency_key=crud.dialogue_gift_key(row.character_id, row.answer_claim_key))
    message = f"Вы получили {await crud.format_gold(session, amount)}"
    await _set_gift_state(session, row.post_id, ACTION_DONE)
    await session.commit()
    return GiftResult(ACTION_DONE, True, message, {"gold": amount, "new_balance": balance})


async def _grant_xp(session: AsyncSession, row: ChoiceRow) -> GiftResult:
    awarded = await crud.add_experience(session, row.character_id, int(row.action_data["amount"]), commit=False)
    await _set_gift_state(session, row.post_id, ACTION_DONE)
    await session.commit()
    return GiftResult(ACTION_DONE, True, f"Вы получили {awarded} опыта", {"xp": awarded})


async def _claim_is_done(session: AsyncSession, row: ChoiceRow) -> bool:
    claim = (await session.execute(text(
        "SELECT status FROM dialogue_node_claims WHERE character_id = :c AND claim_key = :k"),
        {"c": row.character_id, "k": row.answer_claim_key})).scalar()
    return claim == crud.CLAIM_DONE


async def _deliver(session: AsyncSession, row: ChoiceRow) -> GiftResult:
    try:
        claim_id, _status = await crud.take_gift_claim(
            session, row.character_id, row.answer_claim_key, None, row.action_type)
        if row.action_type == "give_item":
            return await _grant_item(session, row, claim_id)
        if row.action_type == "give_gold":
            return await _grant_gold(session, row)
        return await _grant_xp(session, row)
    except (HTTPException, econ_ledger.DuplicateOperation):
        # the claim is taken: given earlier (a dialogue click) — or a parallel call holds an unfinished one
        await session.rollback()
        if not await _claim_is_done(session, row):
            raise
        await _set_gift_state(session, row.post_id, ACTION_DONE)
        await session.commit()
        return GiftResult(ACTION_DONE)


async def deliver_gift(post_id: int) -> GiftResult:
    """Hand over the gift of a decision (item / gold / experience) — exactly once, whoever calls: the publishing
    route, the sweep or the button. Own session; never raises. A failure leaves it `pending` for the next try."""
    row = None
    try:
        async with async_session() as session:
            row = await load_row(session, post_id)
            if row is None or row.action_state != ACTION_PENDING:
                return GiftResult(row.action_state if row is not None else ACTION_NONE)
            return await _deliver(session, row)
    except Exception as exc:
        logger.warning("FEAT-257: the gift of decision post %s is postponed: %s", post_id, type(exc).__name__)
    try:
        await _postpone_gift(post_id, row.action_attempts if row is not None else 0)
    except Exception:
        logger.exception("FEAT-257: the gift of decision post %s could not be postponed", post_id)
    is_item = row is None or row.action_type == "give_item"
    return GiftResult(ACTION_PENDING, message=MSG_GIFT_LATER_ITEM if is_item else MSG_GIFT_LATER)


async def _notify_author(character_id: int, message: str, ws_type: Optional[str] = None,
                         ws_data: Optional[dict] = None) -> None:
    """A personal notification to the character's player (best effort)."""
    try:
        async with async_session() as session:
            user_id = (await session.execute(text("SELECT user_id FROM characters WHERE id = :c"),
                                             {"c": int(character_id)})).scalar()
        if user_id:
            await publish_notification(int(user_id), message, category="world", ws_type=ws_type, ws_data=ws_data)
    except Exception as exc:
        logger.warning("FEAT-257: a notification to character %s failed: %s", character_id, type(exc).__name__)


# ------------------------------------------------------------------------------------------------- reaction

class ReactionTaken(Exception):
    """The decision has its public answer already (the AI and the ready line race for one claim)."""


async def _claim_reaction(session: AsyncSession, post_id: int, state: str, reply_post_id: Optional[int]) -> None:
    result = await session.execute(text(
        "UPDATE post_quest_choices SET reaction_state = :s, reaction_post_id = :r "
        "WHERE post_id = :p AND reaction_state = :pending"),
        {"s": state, "r": reply_post_id, "p": int(post_id), "pending": REACTION_PENDING})
    if result.rowcount != 1:
        raise ReactionTaken()


def reaction_claim(post_id: int, state: str):
    """The `crud.create_post` hook of the NPC's answer: the only one that is published wins the claim with it."""
    async def _claim(session: AsyncSession, reply_post_id: int) -> None:
        await _claim_reaction(session, post_id, state, int(reply_post_id))
    return _claim


async def _finish_without_line(session: AsyncSession, post_id: int) -> None:
    await _claim_reaction(session, post_id, REACTION_NONE, None)
    await session.commit()


async def ready_reaction(post_id: int) -> None:
    """The answer of the chosen branch as an ordinary post of the NPC — when the AI does not reply (§3.6). Own
    sessions, never raises; at most one public answer whoever is first. The source post is gone or there is no
    answer text -> nothing; the NPC died or left -> the author gets the text personally."""
    try:
        async with async_session() as session:
            row = await load_row(session, post_id)
            if row is None or row.reaction_state != REACTION_PENDING:
                return
            place = (await session.execute(text(
                "SELECT p.location_id, l.name FROM posts p LEFT JOIN Locations l ON l.id = p.location_id "
                "WHERE p.id = :p"), {"p": int(post_id)})).first()
            if place is None or not row.has_answer:
                await _finish_without_line(session, post_id)
                return
            location_id = int(place[0])
            answer = npc_ai_prompts.post_plain_text(row.answer_text)
            npc = await npc_state(session, row.npc_id)
            if npc is None or not npc["listens"] or npc["location_id"] != location_id:
                await _finish_without_line(session, post_id)
                message = MSG_ANSWER_PERSONAL.format(
                    npc=npc["name"] if npc is not None else crud.DIALOGUE_NPC_FALLBACK_NAME,
                    title=await quest_title(session, row.quest_id), text=answer)
                ws: dict = {}
            else:
                reply = await crud.create_post(
                    session, schemas.PostCreate(character_id=row.npc_id, location_id=location_id,
                                                content=npc_ai_prompts.reply_to_html(answer), post_type="regular"),
                    count_as_written=False, before_commit=reaction_claim(post_id, REACTION_READY))
                message = MSG_READY_REPLY.format(npc=npc["name"], location=place[1] or f"локация #{location_id}")
                ws = {"ws_type": "npc_ai_reply",
                      "ws_data": {"location_id": location_id, "post_id": int(reply.id), "npc_id": row.npc_id}}
        await _notify_author(row.character_id, message, **ws)
    except ReactionTaken:
        return
    except Exception as exc:
        logger.warning("FEAT-257: the reaction to decision post %s is postponed: %s", post_id, type(exc).__name__)


async def _give_up_reaction(post_id: int) -> None:
    """The ready line kept failing for a day: close the reaction (the same claim, so nothing public can follow) and
    send the author the answer. The claim comes first and reads nothing else — a broken row always leaves the queue."""
    try:
        async with async_session() as session:
            await _finish_without_line(session, post_id)
            logger.error("FEAT-257: no public answer to decision post %s, given up", post_id)
            row = await load_row(session, post_id)
            if row is None or not row.has_answer:
                return
            npc = await npc_state(session, row.npc_id)
            message = MSG_ANSWER_PERSONAL.format(
                npc=npc["name"] if npc is not None else crud.DIALOGUE_NPC_FALLBACK_NAME,
                title=await quest_title(session, row.quest_id), text=npc_ai_prompts.post_plain_text(row.answer_text))
        await _notify_author(row.character_id, message)
    except ReactionTaken:
        return
    except Exception as exc:
        logger.warning("FEAT-257: giving up on decision post %s failed: %s", post_id, type(exc).__name__)


# ------------------------------------------------------------------------------------------------- sweep

async def _silent_posts(session: AsyncSession, now) -> Tuple[List[int], List[int]]:
    """(waiting, overdue) decisions without an answer. Waiting — the NEWEST first: rows that keep failing cannot hold
    back new ones. Overdue (a day old) — the oldest first, each leaves the queue in this pass."""
    stale, limit = now - REACTION_STALE_AFTER, now - REACTION_GIVE_UP_AFTER
    waiting = (await session.execute(text(
        "SELECT post_id FROM post_quest_choices WHERE reaction_state = :pending AND created_at < :stale "
        "AND created_at >= :limit ORDER BY created_at DESC, post_id DESC LIMIT :lim"),
        {"pending": REACTION_PENDING, "stale": stale, "limit": limit, "lim": SWEEP_LIMIT})).fetchall()
    overdue = (await session.execute(text(
        "SELECT post_id FROM post_quest_choices WHERE reaction_state = :pending AND created_at < :limit "
        "ORDER BY created_at, post_id LIMIT :lim"),
        {"pending": REACTION_PENDING, "limit": limit, "lim": SWEEP_LIMIT})).fetchall()
    return [int(r[0]) for r in waiting], [int(r[0]) for r in overdue]


async def sweep_step(session: AsyncSession) -> list:
    """Quest sweep step «quest choices»: gifts still owed, then decisions without an answer for 5 minutes (a restart,
    a stuck AI reply). Own sessions and commits per row. Returns [] (no quest failures).
    A gift is retried without an end and never dropped; each failure moves it back (up to an hour), so gifts that
    keep failing cannot hold back the others."""
    due = (await session.execute(text(
        "SELECT pqc.post_id, pqc.character_id, q.title FROM post_quest_choices pqc "
        "LEFT JOIN quests q ON q.id = pqc.quest_id WHERE pqc.action_state = :pending "
        "AND (pqc.action_next_at IS NULL OR pqc.action_next_at <= :now) "
        "ORDER BY pqc.action_next_at LIMIT :lim"),
        {"pending": ACTION_PENDING, "now": crud._utcnow(), "lim": SWEEP_LIMIT})).fetchall()
    await session.commit()
    for post_id, character_id, title in due:
        gift = await deliver_gift(int(post_id))
        if gift.given:
            await _notify_author(int(character_id), MSG_GIFT_LATE.format(title=title or "", message=gift.message))
    waiting, overdue = await _silent_posts(session, crud._utcnow())
    await session.commit()
    for post_id in waiting:
        await ready_reaction(post_id)
    for post_id in overdue:  # the last try: the service itself may have been down all this time
        await ready_reaction(post_id)
        await _give_up_reaction(post_id)
    return []
