"""FEAT-220 task #3 — dialogue conditions + branches (backend developer's focused tests).

Real `quest_requirements` / `crud` / route functions on the FEAT-219 aiosqlite harness (`quest219_sqlite`) with
the staged quest of `test_quest_stage_engine` (Находка -> Погоня -> Развилка -> Верность / Выгода):
the new condition kinds + `not` + texts, per-character option visibility (hidden / locked, none without a
character, made choices disappear, `is_end` over visible options), and `choose`: 400 without a character, NPC
gate, condition re-check 403, `quest_set_stage` (claim, advance, commit, notification, `quest_update`, next node
sees the new stage), double click no-op, 409s, a lost claim told apart from an identical concurrent click.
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
import quest_requirements as qr  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import decide  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, NPC, OTHER_CHAR, SWORD, USER, bag, completed, db, event_loop, quest, scalar, user,
)
from test_quest_stage_engine import (  # noqa: E402
    Q, S_FORK, S_LOYAL, S_PROFIT, _accept, _batch, _kill, _staged_quest, _to_fork,
)

QUEST_TITLE = f"Квест {Q}"


def _effect(to, frm=(S_FORK,)):
    return {"type": "quest_set_stage", "quest_id": Q, "to_stage_id": to, "from_stage_ids": list(frm)}


def _cond(kind, **params):
    return {"kind": kind, "not": params.pop("not_", False), **params}


async def _tree(db):
    """Root: two branches, a locked item answer, a secret answer, a plain answer, a «fork» answer.
    Node 1 (after «продать»): the epilogue (quest_ending) and a stage-dependent answer."""
    tree = await crud.create_dialogue_tree(db, {"npc_id": NPC, "title": "Амулет", "is_active": True, "nodes": [
        {"npc_text": "Что скажешь?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Я принёс амулет", "sort_order": 0, "quest_effect": _effect(S_LOYAL)},
            {"text": "Хочу продать амулет", "sort_order": 1, "next_node_index": 1,
             "quest_effect": _effect(S_PROFIT)},
            {"text": "Покажу меч", "sort_order": 2, "show_locked": True,
             "conditions": [_cond("has_item", item_id=SWORD, quantity=1)]},
            {"text": "Ты меня не знаешь", "sort_order": 3, "conditions": [_cond("quest_active", quest_id=Q, not_=True)]},
            {"text": "Прощай", "sort_order": 4},
            {"text": "Что делать с амулетом?", "sort_order": 5,
             "conditions": [_cond("quest_stage", quest_id=Q, stage_id=S_FORK)]},
        ]},
        {"npc_text": "По рукам.", "sort_order": 1, "options": [
            {"text": "Слышал, ты продал амулет…", "sort_order": 0,
             "conditions": [_cond("quest_ending", quest_id=Q, stage_id=S_PROFIT)]},
            {"text": "Сколько дашь?", "sort_order": 1,
             "conditions": [_cond("quest_stage", quest_id=Q, stage_id=S_PROFIT)]},
        ]},
    ]})
    nodes = sorted(tree.nodes, key=lambda n: n.sort_order)
    options = {o.text: o.id for n in nodes for o in n.options}
    root_id, next_id = nodes[0].id, nodes[1].id
    db.expunge_all()
    return root_id, next_id, options


def _texts(node):
    return [o["text"] for o in node["options"]]


def _patches(stack, gate=True, notify=None):
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.crud, "check_action_gate", AsyncMock(return_value=gate)))
    stack.enter_context(patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "_auto_progress_quest", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_transitions", notify or AsyncMock(return_value=None)))


async def _get(db, character_id=CHAR):
    with ExitStack() as stack:
        _patches(stack)
        return await main.get_npc_dialogue(NPC, character_id=character_id, session=db, current_user=user())


async def _choose(db, node_id, option_id, character_id=CHAR, gate=True, notify=None):
    with ExitStack() as stack:
        _patches(stack, gate=gate, notify=notify)
        return await main.choose_dialogue_option(
            NPC, node_id, schemas.DialogueChooseRequest(option_id=option_id, character_id=character_id),
            session=db, current_user=user())


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _stage(db, cq):
    return await scalar(db, "SELECT current_stage_id FROM character_quests WHERE id = :i", i=cq)


async def _history(db, cq):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT stage_id, via, choice_text, npc_id FROM character_quest_stages WHERE character_quest_id = :c "
        "ORDER BY id"), {"c": cq})).fetchall()]


async def _eval(db, *conditions, character_id=CHAR):
    ctx = qr.RequirementContext(db, character_id)
    reqs = [qr.requirement_from_dict(c, qr.DIALOGUE_CONDITION_KINDS) for c in conditions]
    return [(r.text, r.met) for r in await qr.evaluate(ctx, reqs, dialogue=True)]


class TestConditionKinds:

    async def test_quest_active_and_stage_with_not(self, db):
        await _staged_quest(db)
        assert await _eval(db, _cond("quest_active", quest_id=Q), _cond("quest_active", quest_id=Q, not_=True)) == [
            (f"взято задание «{QUEST_TITLE}»", False), (f"задание «{QUEST_TITLE}» не взято", True)]
        await _accept(db)
        await _batch(db, [_kill(), _kill(), _kill()])  # -> the fork
        assert await _eval(db, _cond("quest_stage", quest_id=Q, stage_id=S_FORK),
                           _cond("quest_stage", quest_id=Q, stage_id=S_LOYAL, not_=True)) == [
            (f"задание «{QUEST_TITLE}»: этап «Развилка»", True),
            (f"задание «{QUEST_TITLE}» не на этапе «Верность»", True)]

    async def test_quest_ending_and_completed(self, db):
        await _staged_quest(db)
        await completed(db, 70, Q)
        await db.execute(text("UPDATE character_quests SET ending_stage_id = :s WHERE id = 70"), {"s": S_PROFIT})
        await db.commit()
        assert await _eval(db, _cond("quest_ending", quest_id=Q, stage_id=S_PROFIT),
                           _cond("quest_ending", quest_id=Q, stage_id=S_LOYAL),
                           _cond("quest_completed", quest_id=Q, not_=True)) == [
            (f"задание «{QUEST_TITLE}» завершено: «Амулет продан скупщику»", True),
            (f"задание «{QUEST_TITLE}» завершено: «Амулет возвращён старосте»", False),
            (f"задание «{QUEST_TITLE}» ещё не выполнено", False)]

    async def test_has_item_counts_the_bag_only(self, db):
        await bag(db, SWORD, 2)
        assert await _eval(db, _cond("has_item", item_id=SWORD, quantity=2),
                           _cond("has_item", item_id=SWORD, quantity=3),
                           _cond("has_item", item_id=SWORD, quantity=3, not_=True),
                           _cond("has_item", item_id=SWORD, quantity=1, not_=True)) == [
            ("предмет «Меч» ×2", True), ("предмет «Меч» ×3", False), ("предмета «Меч» меньше 3", True),
            ("нет предмета «Меч»", False)]

    async def test_min_level_negated(self, db):
        assert await _eval(db, _cond("min_level", level=5, not_=True), _cond("min_level", level=20, not_=True)) == [
            ("уровень ниже 5", False), ("уровень ниже 20", True)]

    async def test_dangling_references_are_unmet_even_with_not(self, db):
        await _staged_quest(db)
        results = await _eval(db, _cond("quest_active", quest_id=999, not_=True),
                              _cond("quest_stage", quest_id=Q, stage_id=999, not_=True),
                              _cond("has_item", item_id=999, quantity=1, not_=True))
        assert [met for _t, met in results] == [False, False, False]
        assert {t for t, _m in results} == {qr.TEXT_UNAVAILABLE}

    async def test_faction_quest_is_masked(self, db):
        await quest(db, 5, faction_id=3, title="Тайный приказ")
        await db.execute(text("INSERT INTO quest_stages (id, quest_id, sort_order, title, is_ending, "
                              "reward_currency, reward_exp) VALUES (90, 5, 0, 'Тайный этап', 1, 0, 0)"))
        await db.commit()
        results = await _eval(db, _cond("quest_active", quest_id=5), _cond("quest_stage", quest_id=5, stage_id=90))
        assert results == [("взято секретное задание", True), ("секретное задание: нужный этап", False)]

    async def test_take_requirement_texts_are_unchanged(self, db):
        await _staged_quest(db)
        ctx = qr.RequirementContext(db, CHAR)
        results = await qr.evaluate(ctx, [qr.Requirement(qr.REQ_QUEST_COMPLETED, {"quest_id": Q})])
        assert [(r.text, r.met) for r in results] == [(f"задание «{QUEST_TITLE}»", False)]


class TestVisibility:

    async def test_without_character_conditional_options_are_omitted(self, db):
        await _staged_quest(db)
        await _tree(db)
        node = await main.get_npc_dialogue(NPC, character_id=None, session=db, current_user=None)
        assert _texts(node) == ["Прощай"]
        assert node["options"][0]["locked"] is False and "_logic" not in node["options"][0]

    async def test_before_the_fork(self, db):
        await _staged_quest(db)
        await _accept(db)
        await _tree(db)
        node = await _get(db)
        # branches hidden (not on the fork), item answer locked with a reason, secret hidden (quest active)
        assert _texts(node) == ["Покажу меч", "Прощай"]
        locked = node["options"][0]
        assert (locked["locked"], locked["locked_reason"]) == (True, "Нужно: предмет «Меч»")

    async def test_on_the_fork_branches_appear(self, db):
        await _to_fork(db)
        await bag(db, SWORD, 1)
        await _tree(db)
        node = await _get(db)
        assert _texts(node) == ["Я принёс амулет", "Хочу продать амулет", "Покажу меч", "Прощай",
                                "Что делать с амулетом?"]
        assert not any(o["locked"] for o in node["options"])

    async def test_is_end_is_computed_over_visible_options(self, db):
        await _staged_quest(db)
        await _tree(db)
        node = await main.get_npc_dialogue(NPC, character_id=None, session=db, current_user=None)
        assert node["is_end"] is True  # «Хочу продать» (the only answer with a next node) is hidden

    async def test_secret_answer_without_the_quest(self, db):
        await _staged_quest(db)
        await _tree(db)
        assert "Ты меня не знаешь" in _texts(await _get(db))


class TestChooseBranch:

    async def test_branch_moves_the_stage_once_and_the_next_node_sees_it(self, db):
        cq = await _to_fork(db)
        root, nxt, opts = await _tree(db)
        spies = []
        result = await decide(db, opts["Хочу продать амулет"], spies_out=spies)
        assert await _stage(db, cq) == S_PROFIT
        assert (await _history(db, cq))[-1] == (S_PROFIT, "dialogue", "Хочу продать амулет", NPC)
        after = await main.get_after_choice_dialogue(NPC, character_id=CHAR, session=db, current_user=user())
        assert after["id"] == nxt and _texts(after) == ["Сколько дашь?"]  # the conversation goes on from the answer
        assert result["quest_update"] == {
            "quest_id": Q, "quest_title": QUEST_TITLE, "stage_id": S_PROFIT, "stage_title": "Выгода",
            "ready": True, "message": f"Задание «{QUEST_TITLE}»: новый этап — «Выгода»"}
        (transitions,), _ = spies[0].transitions.await_args
        assert [(t["kind"], t["stage_id"], t["via"]) for t in transitions] == [("stage", S_PROFIT, "dialogue")]
        # the made choice disappears from the root
        assert "Я принёс амулет" not in _texts(await _get(db))
        assert "Хочу продать амулет" not in _texts(await _get(db))

    async def test_the_same_decision_twice_is_409_and_moves_nothing(self, db):
        cq = await _to_fork(db)
        root, nxt, opts = await _tree(db)
        await decide(db, opts["Хочу продать амулет"])
        rows = len(await _history(db, cq))
        spies = []
        with pytest.raises(HTTPException) as exc:
            await decide(db, opts["Хочу продать амулет"], spies_out=spies)
        assert (exc.value.status_code, exc.value.detail) == (409, "Выбор уже сделан")
        assert len(await _history(db, cq)) == rows and await _stage(db, cq) == S_PROFIT
        spies[0].transitions.assert_not_awaited()

    async def test_the_other_branch_after_a_choice_is_409(self, db):
        cq = await _to_fork(db)
        root, _nxt, opts = await _tree(db)
        await decide(db, opts["Хочу продать амулет"])
        assert await _refused(decide(db, opts["Я принёс амулет"])) == (409, "Выбор уже сделан")
        assert await _stage(db, cq) == S_PROFIT

    async def test_branch_ending_with_objectives_is_not_ready(self, db):
        cq = await _to_fork(db)
        root, _nxt, opts = await _tree(db)
        result = await decide(db, opts["Я принёс амулет"])
        assert result["quest_update"]["ready"] is False and await _stage(db, cq) == S_LOYAL

    async def test_quest_not_taken_is_409(self, db):
        await _staged_quest(db)
        root, _nxt, opts = await _tree(db)
        assert await _refused(decide(db, opts["Я принёс амулет"])) == (409, "Задание не взято")

    async def test_not_on_the_from_stage_is_409(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        root, _nxt, opts = await _tree(db)
        assert await _refused(decide(db, opts["Я принёс амулет"])) == (409, "Выбор уже сделан")
        assert await _history(db, cq) == [(51, "start", None, None)]

    async def test_lost_claim_of_a_stale_read(self, db):
        cq = await _to_fork(db)
        root, nxt, opts = await _tree(db)
        stale = AsyncMock(return_value={Q: (cq, S_FORK)})  # this request read the fork before the other won
        await db.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                         {"s": S_LOYAL, "c": cq})
        await db.commit()
        with patch.object(qr.RequirementContext, "active_quests", stale):
            assert await _refused(decide(db, opts["Хочу продать амулет"])) == (409, "Выбор уже сделан")
            assert await _refused(decide(db, opts["Я принёс амулет"])) == (409, "Выбор уже сделан")
        assert await _stage(db, cq) == S_LOYAL


class TestChooseChecks:

    async def test_conditional_answer_needs_a_character(self, db):
        await _to_fork(db)
        root, _nxt, opts = await _tree(db)
        # a decision never happens by a click, with or without a character
        assert await _refused(_choose(db, root, opts["Хочу продать амулет"], character_id=None)) == (
            409, main.MSG_CHOICE_BY_POST)
        await db.execute(text("UPDATE dialogue_options SET show_locked = 0 WHERE id = :o"), {"o": opts["Покажу меч"]})
        assert await _refused(_choose(db, root, opts["Покажу меч"], character_id=None)) == (400, "Выберите персонажа")

    async def test_conditional_answer_needs_the_npc_gate(self, db):
        cq = await _to_fork(db)
        root, _nxt, opts = await _tree(db)
        status, _detail = await _refused(_choose(db, root, opts["Что делать с амулетом?"], gate=False))
        assert status == 403 and await _stage(db, cq) == S_FORK

    async def test_plain_answer_keeps_no_gate(self, db):
        await _staged_quest(db)
        root, _nxt, opts = await _tree(db)
        result = await _choose(db, root, opts["Прощай"], gate=False)
        assert result["is_end"] is True and result["quest_update"] is None

    async def test_unmet_conditions_are_rechecked(self, db):
        await _staged_quest(db)
        await _accept(db)
        root, _nxt, opts = await _tree(db)
        assert await _refused(_choose(db, root, opts["Покажу меч"])) == (
            403, "Этот ответ сейчас недоступен — Нужно: предмет «Меч»")
        assert await _refused(_choose(db, root, opts["Ты меня не знаешь"])) == (403, "Этот ответ сейчас недоступен")

    async def test_foreign_character_is_403(self, db):
        await _to_fork(db)
        root, _nxt, opts = await _tree(db)
        status, _detail = await _refused(_choose(db, root, opts["Хочу продать амулет"], character_id=OTHER_CHAR))
        assert status == 403
