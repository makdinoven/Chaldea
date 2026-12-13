"""FEAT-220 QA (task #6) — shared helpers for the stage-B tests (stages, reconcile, dialogue conditions,
branches). Built on the FEAT-219 aiosqlite harness (`quest219_sqlite`): real `crud` / `quest_stages` /
`quest_requirements` / route functions, only the network and after-commit side calls patched.

Quests here are created the way the admin creates them (schema-validated payload -> `crud.create_quest`),
so stage / objective ids are the real ones; `staged_ids` maps titles to ids.
"""

import os
import sys
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import CHAR, MOB, NPC, RING, scalar, user  # noqa: E402

INJECTION = "x' OR '1'='1'; DROP TABLE quest_stages; --"


def obj(otype="kill_mob_any", stage_index=None, target=None, count=1, description=None, **extra):
    data = {"description": description or f"{otype} #{stage_index}", "objective_type": otype,
            "target_id": target, "target_count": count, "stage_index": stage_index}
    data.update(extra)
    return data


def stage(title, ending=False, next_index=None, **extra):
    data = {"title": title, "is_ending": ending, "next_stage_index": next_index}
    data.update(extra)
    return data


def amulet_stages():
    """Находка (normal: 2 kills) -> Развилка (fork) -> Верность (ending: custom, +120 XP, +RING) /
    Выгода (ending, no objectives, +150 gold)."""
    return [
        stage("Находка", sort_order=0),
        stage("Развилка", sort_order=1),
        stage("Верность", True, sort_order=2, ending_title="Амулет возвращён старосте", reward_exp=120,
              reward_items=[{"item_id": RING, "quantity": 1}]),
        stage("Выгода", True, sort_order=3, ending_title="Амулет продан скупщику", reward_currency=150),
    ]


def amulet_objectives():
    return [obj("kill_mob_any", 0, count=2, description="Отбить амулет"),
            obj("custom", 2, description="Рассказать старосте")]


def create_payload(stages=None, objectives=None, **kw):
    kw.setdefault("title", "Амулет у дороги")
    kw.setdefault("reward_currency", 40)
    body = schemas.QuestCreate(npc_id=kw.pop("npc_id", NPC), stages=stages, objectives=objectives or [], **kw)
    data = body.dict()
    data["objectives"] = [o.dict() for o in body.objectives]
    if body.stages is not None:
        data["stages"] = [s.dict() for s in body.stages]
    return data


def update_payload(**kw):
    body = schemas.QuestUpdate(**kw)
    data = body.dict(exclude_unset=True)
    if data.get("objectives") is not None:
        data["objectives"] = [o.dict() for o in body.objectives]
    if data.get("stages") is not None:
        data["stages"] = [s.dict() for s in body.stages]
    return data


async def create_quest(db, stages=None, objectives=None, **kw):
    quest = await crud.create_quest(db, create_payload(stages, objectives, **kw))
    return quest.id


async def create_amulet(db, **kw):
    return await create_quest(db, amulet_stages(), amulet_objectives(), **kw)


async def staged_ids(db, quest_id):
    """({stage title: id}, {objective description: id})."""
    stages = {r[0]: int(r[1]) for r in (await db.execute(text(
        "SELECT title, id FROM quest_stages WHERE quest_id = :q"), {"q": quest_id})).fetchall()}
    objectives = {r[0]: int(r[1]) for r in (await db.execute(text(
        "SELECT description, id FROM quest_objectives WHERE quest_id = :q"), {"q": quest_id})).fetchall()}
    return stages, objectives


async def stage_rows(db, quest_id):
    """[(id, title, sort_order, is_ending, next_stage_id)] by (sort_order, id)."""
    return [tuple(r) for r in (await db.execute(text(
        "SELECT id, title, sort_order, is_ending, next_stage_id FROM quest_stages WHERE quest_id = :q "
        "ORDER BY sort_order, id"), {"q": quest_id})).fetchall()]


async def edit(db, quest_id, **kw):
    """Admin save through crud.update_quest; returns the stage transitions of the reconcile."""
    out = []
    await crud.update_quest(db, quest_id, update_payload(**kw), transitions_out=out)
    db.expunge_all()
    return out


def stages_payload_of(rows_by_title, stages):
    """Attach the stored ids (by title) to a stage payload — an edit of existing stages."""
    out = []
    for s in stages:
        s = dict(s)
        if s["title"] in rows_by_title:
            s["id"] = rows_by_title[s["title"]]
        out.append(s)
    return out


async def accept(db, quest_id, char=CHAR):
    return (await crud.accept_quest(db, quest_id, char)).id


def kill(char=CHAR, target=MOB, inc=1):
    return {"character_id": char, "event_type": "kill_mob", "target_id": target, "increment": inc, "meta": {}}


async def batch(db, events, source_key=None):
    out = []
    await crud.process_quest_event_batch(db, source_key, events, out)
    return out


async def current(db, cq_id):
    return await scalar(db, "SELECT current_stage_id FROM character_quests WHERE id = :i", i=cq_id)


async def progress(db, cq_id, objective_id):
    row = (await db.execute(text(
        "SELECT current_count, is_completed FROM character_quest_progress "
        "WHERE character_quest_id = :c AND objective_id = :o"), {"c": cq_id, "o": objective_id})).first()
    return None if row is None else (int(row[0]), bool(row[1]))


async def path(db, cq_id):
    """[(stage_id, via, closed)] oldest first."""
    return [(int(r[0]), r[1], bool(r[2])) for r in (await db.execute(text(
        "SELECT stage_id, via, completed_at IS NOT NULL FROM character_quest_stages "
        "WHERE character_quest_id = :c ORDER BY entered_at, id"), {"c": cq_id})).fetchall()]


async def history(db, cq_id):
    """[(stage_id, via, choice_text, npc_id)] oldest first."""
    return [tuple(r) for r in (await db.execute(text(
        "SELECT stage_id, via, choice_text, npc_id FROM character_quest_stages WHERE character_quest_id = :c "
        "ORDER BY entered_at, id"), {"c": cq_id})).fetchall()]


async def tick_custom(db, cq_id, objective_id, out=None):
    pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                           "AND objective_id = :o", c=cq_id, o=objective_id)
    return await crud.set_custom_objective_progress(db, pid, True, out)


async def refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def journal(db, char=CHAR):
    return {q["quest_id"]: q for q in await crud.get_active_quests(db, char)}


# ------------------------------------------------------------------------------------------ dialogue trees

def cond(kind, not_=False, **params):
    return {"kind": kind, "not": not_, **params}


def effect(quest_id, to, frm=()):
    data = {"type": "quest_set_stage", "quest_id": quest_id, "to_stage_id": to}
    if frm:
        data["from_stage_ids"] = list(frm)
    return data


def tree_payload(nodes, npc_id=NPC, title="Амулет", is_active=True):
    """Schema-normalised DialogueTreeCreate dict (the way the admin route hands it to crud)."""
    return schemas.DialogueTreeCreate(npc_id=npc_id, title=title, is_active=is_active, nodes=nodes).dict()


async def create_tree(db, nodes, **kw):
    """-> (root node id, [node ids by sort_order], {option text: option id})."""
    tree = await crud.create_dialogue_tree(db, tree_payload(nodes, **kw))
    ordered = sorted(tree.nodes, key=lambda n: n.sort_order)
    options = {o.text: o.id for n in ordered for o in n.options}
    ids = [n.id for n in ordered]
    tree_id = tree.id
    db.expunge_all()
    return tree_id, ids, options


def dialogue_patches(stack, gate=True, notify=None, tier=None):
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.crud, "check_action_gate", AsyncMock(return_value=gate)))
    stack.enter_context(patch.object(main.reputation_read, "require_npc_tier", tier or AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "_auto_progress_quest", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_transitions", notify or AsyncMock(return_value=None)))


async def get_dialogue(db, character_id=CHAR, npc_id=NPC, uid=None):
    with ExitStack() as stack:
        dialogue_patches(stack)
        return await main.get_npc_dialogue(npc_id, character_id=character_id, session=db,
                                           current_user=user(uid) if uid else user())


async def choose(db, node_id, option_id, character_id=CHAR, gate=True, notify=None, npc_id=NPC, uid=None):
    with ExitStack() as stack:
        dialogue_patches(stack, gate=gate, notify=notify)
        return await main.choose_dialogue_option(
            npc_id, node_id, schemas.DialogueChooseRequest(option_id=option_id, character_id=character_id),
            session=db, current_user=user(uid) if uid else user())


def texts(node):
    return [o["text"] for o in node["options"]]
