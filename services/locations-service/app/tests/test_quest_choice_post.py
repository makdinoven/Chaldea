"""FEAT-257 QA task #8 — a quest decision is made by a post, on both publishing routes.

Post + decision + letter commit or roll back together; every refusal of §3.2 leaves nothing behind (and refunds the
skills when it comes after the cast); the key survives a tree re-save; prison, party, `quest_fail`; an in-place post
calls neither `update_location` nor `consume_stamina`; the option text never leaves for anybody but the author; the
walk ends on looped trees and never enters a decision; migration 091 shape."""

import importlib.util
import json
import os
import sys
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import activity_lock  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import post_skills  # noqa: E402
import quest_choices  # noqa: E402
import quest_letters  # noqa: E402
import reputation_read  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import (  # noqa: E402
    ANSWER_SELL, BYE, RETURN, SELL, SKILL, Net, at_fork, build, choice_body, count, execute, fork_tree, in_app,
    key_of, open_dialogue, open_gate, publish, resave_tree, row_of, talk_gate,
)
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, OTHER_CHAR, OTHER_USER, SWORD, USER, event_loop, scalar, user,
)
from stage220_helpers import (  # noqa: E402
    INJECTION, accept, amulet_objectives, amulet_stages, batch, cond, create_quest, create_tree, current, effect,
    history, kill, staged_ids,
)

ROUTES = ("create", "move")
KEY = "a" * 40


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "choice.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        yield s
    await engine.dispose()


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _untouched(db, w):
    """Nothing of a refused decision stayed."""
    await db.rollback()
    assert await count(db, "posts") == 0 and await count(db, "post_quest_choices") == 0
    assert await count(db, "npc_ai_pinned_facts") == 0
    assert await current(db, w.cq) == w.stages["Развилка"]
    assert (await history(db, w.cq))[-1][0] == w.stages["Развилка"]


async def _one_option(db, w, option):
    """A tree whose root holds this single answer."""
    return await create_tree(db, [{"npc_text": "?", "is_root": True, "sort_order": 0,
                                   "options": [{"sort_order": 0, **option}]}])


# ------------------------------------------------------------------------------------------------- the effect

@pytest.mark.parametrize("route", ROUTES)
class TestDecisionWithThePost:

    async def test_post_and_choice_together(self, db, route):
        w = await at_fork(db)
        spies = []
        data, ai, _net = await publish(db, route=route, choice=await choice_body(db, SELL, w.qid),
                                       gates=[talk_gate()], spies_out=spies)
        assert await current(db, w.cq) == w.stages["Выгода"]
        assert (await history(db, w.cq))[-1] == (w.stages["Выгода"], "dialogue", SELL, NPC)
        row = await row_of(db, data["id"])
        assert (row["character_id"], row["npc_id"], row["quest_id"], row["character_quest_id"]) == (
            CHAR, NPC, w.qid, w.cq)
        assert (row["effect"], row["from_stage_id"], row["to_stage_id"]) == (
            "quest_set_stage", w.stages["Развилка"], w.stages["Выгода"])
        assert (row["option_text"], row["answer_text"]) == (SELL, ANSWER_SELL)
        assert (row["action_state"], row["reaction_state"]) == ("none", "pending")
        assert data["choice_mark"] == {"npc_id": NPC, "npc_name": "Наставник"}
        assert data["choice_gift"] is None
        assert data["quest_update"]["message"] == "Задание «Амулет у дороги»: новый этап — «Выгода»"
        assert data["quest_update"]["ready"] is True
        (transitions,), _ = spies[0].transitions.await_args
        assert [(t["kind"], t["stage_id"], t["via"]) for t in transitions] == [("stage", w.stages["Выгода"], "dialogue")]
        fact = await scalar(db, "SELECT fact FROM npc_ai_pinned_facts WHERE character_id = :c AND npc_id = :n "
                                "AND source = 'choice'", c=CHAR, n=NPC)
        assert fact == f"Решение по делу «Амулет у дороги»: {SELL}"
        assert len(ai) == 1 and ai[0]["choice_post_id"] == ai[0]["post_id"] == data["id"] and ai[0]["npc_ids"] == [NPC]

    async def test_ending_with_objectives_is_not_ready(self, db, route):
        w = await at_fork(db)
        data, _ai, _n = await publish(db, route=route, choice=await choice_body(db, RETURN, w.qid), gates=[talk_gate()])
        assert await current(db, w.cq) == w.stages["Верность"] and data["quest_update"]["ready"] is False

    async def test_the_same_and_the_other_branch_afterwards_409(self, db, route):
        w = await at_fork(db)
        sell, back = await choice_body(db, SELL, w.qid), await choice_body(db, RETURN, w.qid)
        await publish(db, route=route, choice=sell, gates=[talk_gate()])
        rows = len(await history(db, w.cq))
        for again in (sell, back):
            assert await _refused(publish(db, route=route, choice=again, gates=[talk_gate()])) == (
                409, "Выбор уже сделан")
        assert await count(db, "posts") == 1 and await current(db, w.cq) == w.stages["Выгода"]
        assert len(await history(db, w.cq)) == rows

    async def test_quest_fail_is_a_decision_too(self, db, route):
        w = await at_fork(db, tree=False)
        await _one_option(db, w, {"text": "Украсть", "quest_effect": {
            "type": "quest_fail", "quest_id": w.qid, "fail_text": "Вы украли амулет"}})
        spies = []
        choice = await choice_body(db, "Украсть", w.qid)
        data, _ai, _n = await publish(db, route=route, choice=choice, gates=[talk_gate()], spies_out=spies)
        assert tuple((await db.execute(text("SELECT status, fail_reason FROM character_quests WHERE id = :i"),
                                       {"i": w.cq})).first()) == ("failed", "dialogue")
        assert data["quest_update"]["failed"] is True and "Вы украли амулет" in data["quest_update"]["message"]
        assert (await row_of(db, data["id"]))["effect"] == "quest_fail"
        spies[0].failures.assert_awaited()
        assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (409, "Задание не взято")

    async def test_the_budget(self, db, route):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        code, detail = await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()], chars=799))
        assert code == 400 and "800" in detail
        await _untouched(db, w)
        await open_gate(db)
        assert (await _refused(publish(db, route=route, choice=choice, chars=299)))[0] == 400
        await _untouched(db, w)
        data, ai, _n = await publish(db, route=route, choice=choice, chars=300)  # the dialogue is open already
        assert data["choice_mark"]["npc_id"] == NPC and await current(db, w.cq) == w.stages["Выгода"]
        assert ai[0]["npc_ids"] == [NPC]  # the chosen NPC answers although the post has no dialogue gate


# ------------------------------------------------------------------------------------------------- refusals

@pytest.mark.parametrize("route", ROUTES)
class TestRefusals:

    async def test_no_gate_and_not_addressed(self, db, route):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        assert await _refused(publish(db, route=route, choice=choice)) == (403, quest_choices.MSG_ADDRESS_NPC)
        assert (await _refused(publish(db, route=route, choice=choice, gates=[talk_gate(NPC_DEAD)])))[0] == 403
        await _untouched(db, w)

    async def test_npc_elsewhere_dead_or_unconscious(self, db, route):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        await execute(db, "UPDATE characters SET current_location_id = :l WHERE id = :n", l=LOC_B, n=NPC)
        assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (
            409, quest_choices.MSG_NOT_HERE)
        await execute(db, "UPDATE characters SET current_location_id = :l, npc_status = 'dead' WHERE id = :n",
                      l=LOC_A, n=NPC)
        assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (
            409, quest_choices.MSG_NPC_CANNOT_LISTEN)
        await execute(db, "UPDATE characters SET npc_status = 'alive', unconscious_until = :t WHERE id = :n",
                      t=str(crud._utcnow() + timedelta(hours=1)), n=NPC)
        assert (await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])))[0] == 409
        await _untouched(db, w)
        await execute(db, "UPDATE characters SET unconscious_until = :t WHERE id = :n",
                      t=str(crud._utcnow() - timedelta(hours=1)), n=NPC)
        await publish(db, route=route, choice=choice, gates=[talk_gate()])

    async def test_a_player_as_the_npc(self, db, route):
        w = await at_fork(db)
        choice = {**await choice_body(db, SELL, w.qid), "npc_id": OTHER_CHAR}
        assert (await _refused(publish(db, route=route, choice=choice, gates=[talk_gate(OTHER_CHAR)])))[0] == 409
        await _untouched(db, w)

    async def test_failed_quest(self, db, route):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        await execute(db, "UPDATE character_quests SET status = 'failed' WHERE id = :i", i=w.cq)
        assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (409, "Задание не взято")
        assert await count(db, "posts") == 0

    async def test_overdue_quest(self, db, route):
        w = await at_fork(db)
        await db.execute(models.CharacterQuest.__table__.update().values(
            deadline_at=crud._utcnow() - timedelta(minutes=1)))
        await db.commit()
        choice = await choice_body(db, SELL, w.qid)
        assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (409, "Задание не взято")
        assert await count(db, "posts") == 0

    async def test_not_on_the_fork_yet(self, db, route):
        qid = await create_quest(db, amulet_stages(), amulet_objectives())
        stages, _o = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await fork_tree(db, qid, stages)
        code, _d = await _refused(publish(db, route=route, choice=await choice_body(db, SELL, qid),
                                          gates=[talk_gate()]))
        assert code == 409 and await current(db, cq) == stages["Находка"] and await count(db, "posts") == 0

    async def test_reputation_tier(self, db, route):
        w = await at_fork(db)
        with patch.object(reputation_read, "require_npc_tier",
                          AsyncMock(side_effect=HTTPException(status_code=403, detail="Вам не рады"))):
            assert await _refused(publish(db, route=route, choice=await choice_body(db, SELL, w.qid),
                                          gates=[talk_gate()])) == (403, "Вам не рады")
        await _untouched(db, w)

    async def test_unknown_key_and_unmet_condition(self, db, route):
        w = await at_fork(db, tree=False)
        await _one_option(db, w, {
            "text": "Обменять на меч", "conditions": [cond("has_item", item_id=SWORD, quantity=1)],
            "show_locked": True, "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])})
        for choice in (await choice_body(db, "Обменять на меч", w.qid),
                       {"npc_id": NPC, "quest_id": w.qid, "option_key": KEY}):
            assert await _refused(publish(db, route=route, choice=choice, gates=[talk_gate()])) == (
                409, crud.MSG_CHOICE_CHANGED)
        await _untouched(db, w)

    async def test_a_strangers_character(self, db, route):
        w = await at_fork(db)
        code, _d = await _refused(publish(db, route=route, choice=await choice_body(db, SELL, w.qid),
                                          gates=[talk_gate()], uid=OTHER_USER))
        assert code == 403
        await _untouched(db, w)

    async def test_another_characters_quest_stays_put(self, db, route):
        """The quest of CHAR is on the fork; the other player's post cannot decide it."""
        w = await at_fork(db)
        assert await _refused(publish(db, route=route, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()],
                                      char=OTHER_CHAR, uid=OTHER_USER)) == (409, "Задание не взято")
        await _untouched(db, w)


class TestSchema:

    @pytest.mark.parametrize("bad", [
        {"npc_id": 0, "quest_id": 1, "option_key": KEY}, {"npc_id": 1, "quest_id": 1, "option_key": INJECTION},
        {"npc_id": 1, "quest_id": 1, "option_key": KEY + "0"}, {"npc_id": 1, "quest_id": 1, "option_key": "A" * 40},
        {"npc_id": 1, "option_key": KEY}, [{"npc_id": 1, "quest_id": 1, "option_key": KEY}]])
    def test_bad_shapes(self, bad):
        with pytest.raises(ValidationError):
            schemas.PostCreate(character_id=1, location_id=1, content="x", quest_choice=bad)
        with pytest.raises(ValidationError):
            schemas.MovementPostRequest(character_id=1, content="x", quest_choice=bad)

    def test_optional(self):
        assert schemas.PostCreate(character_id=1, location_id=1, content="x").quest_choice is None


# ------------------------------------------------------------------------------------------------- moving

class TestInPlaceAndMoving:

    async def test_in_place_makes_no_location_or_stamina_call(self, db):
        w = await at_fork(db)
        spies, net = [], Net(consume=500)  # would fail the request if it were called
        data, _ai, net = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()], net=net,
                                       spies_out=spies)
        assert data["id"] and await current(db, w.cq) == w.stages["Выгода"]
        spies[0].move.assert_not_awaited()
        assert net.urls("consume_stamina") == []

    async def test_a_plain_in_place_post_too(self, db):
        spies, net = [], Net(consume=500)
        data, ai, net = await publish(db, net=net, spies_out=spies)
        spies[0].move.assert_not_awaited()
        assert data["choice_mark"] is None and data["talk_progress"] == [] and data["quest_update"] is None
        assert ai == [] and net.urls("consume_stamina") == []

    async def test_a_moving_post_still_moves_and_pays(self, db):
        spies = []
        _data, _ai, net = await publish(db, loc=LOC_B, frm=LOC_A, spies_out=spies)
        spies[0].move.assert_awaited_once()
        assert spies[0].move.await_args.args[:2] == (CHAR, LOC_B)
        assert [b for _m, u, b in net.calls if u.endswith("consume_stamina")] == [{"amount": 5}]

    async def test_a_failed_payment_of_a_move_still_answers_500(self, db):
        assert (await _refused(publish(db, loc=LOC_B, frm=LOC_A, net=Net(consume=503))))[0] == 500

    async def test_a_decision_cannot_travel(self, db):
        """The NPC stands at the destination, the character does not yet: come first, decide then."""
        w = await at_fork(db, npc_id=NPC_B)
        choice = await choice_body(db, SELL, w.qid, npc_id=NPC_B)
        spies = []
        assert await _refused(publish(db, choice=choice, gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A,
                                      spies_out=spies)) == (409, quest_choices.MSG_NOT_HERE)
        spies[0].move.assert_not_awaited()
        await _untouched(db, w)


# ------------------------------------------------------------------------------------------------- atomicity

async def _seal_letter(db, qid):
    await execute(db, "INSERT INTO quest_letters_sent (character_id, quest_id, seal_name, sent_at) "
                      "VALUES (:c, :q, 'Наставник', :t)", c=CHAR, q=qid, t=crud._utcnow())
    await execute(db, "UPDATE quests SET lead_letter = 'Тайный текст' WHERE id = :q", q=qid)


async def _letter_open(db):
    return bool(await scalar(db, "SELECT opened_at IS NOT NULL FROM quest_letters_sent"))


def _lost_claim():
    """The hook still sees the fork, but its conditional UPDATE finds nothing (somebody was first)."""
    return patch.object(crud.quest_stages, "enter_stage", AsyncMock(return_value=False))


@pytest.mark.parametrize("route", ROUTES)
class TestAtomicity:

    async def test_letter_and_choice_in_one_post(self, db, route):
        w = await at_fork(db)
        await _seal_letter(db, w.qid)
        choice = await choice_body(db, SELL, w.qid)
        assert (await _refused(publish(db, route=route, choice=choice, letter=w.qid, gates=[talk_gate()],
                                       chars=1099)))[0] == 400  # 500 + 300 + 300
        data, _ai, _n = await publish(db, route=route, choice=choice, letter=w.qid, gates=[talk_gate()], chars=1100)
        assert await _letter_open(db) and data["letter_marks"] and data["choice_mark"]
        assert await current(db, w.cq) == w.stages["Выгода"]

    async def test_a_lost_claim_takes_post_letter_and_fact_with_it(self, db, route):
        w = await at_fork(db)
        await _seal_letter(db, w.qid)
        choice = await choice_body(db, SELL, w.qid)
        spies = []
        with _lost_claim():
            assert await _refused(publish(db, route=route, choice=choice, letter=w.qid, gates=[talk_gate()],
                                          skills=[SKILL], chars=1700, spies_out=spies)) == (409, "Выбор уже сделан")
        await _untouched(db, w)
        assert not await _letter_open(db)
        assert await count(db, "post_skill_uses") == 0 and await count(db, "action_gates") == 0
        assert not await scalar(db, "SELECT post_seq FROM character_post_counters WHERE character_id = :c", c=CHAR)
        spies[0].cast.assert_awaited_once()
        spies[0].refund.assert_awaited_once_with(CHAR, 7, 3)  # the cast is paid back
        spies[0].transitions.assert_not_awaited()
        # nothing is stuck: the same post goes through now
        await publish(db, route=route, choice=choice, letter=w.qid, gates=[talk_gate()], skills=[SKILL], chars=1700)
        assert await _letter_open(db) and await current(db, w.cq) == w.stages["Выгода"]
        assert await count(db, "post_skill_uses") == 1

    async def test_a_letter_opened_meanwhile_keeps_the_fork(self, db, route):
        w = await at_fork(db)
        await _seal_letter(db, w.qid)

        async def _boom(session, post_id):
            raise HTTPException(status_code=409, detail=quest_letters.MSG_LETTER_ALREADY_OPENED)
        with patch.object(quest_letters, "opener", lambda c, q: _boom):
            assert (await _refused(publish(db, route=route, choice=await choice_body(db, SELL, w.qid), letter=w.qid,
                                           gates=[talk_gate()])))[0] == 409
        await _untouched(db, w)

    async def test_a_failed_cast_leaves_no_post_and_no_decision(self, db, route):
        """The commit of the read-only transaction happens BEFORE the cast: a refused cast must still leave nothing."""
        w = await at_fork(db)
        await _seal_letter(db, w.qid)
        choice = await choice_body(db, SELL, w.qid)
        cast = AsyncMock(side_effect=HTTPException(status_code=400, detail="Не хватает маны"))
        real, spies = post_skills.execute_plan, []

        async def _execute(session, plan):
            with patch.object(post_skills, "cast", cast):
                return await real(session, plan)
        with patch.object(post_skills, "execute_plan", _execute):
            assert await _refused(publish(db, route=route, choice=choice, letter=w.qid, gates=[talk_gate()],
                                          skills=[SKILL], chars=1700, spies_out=spies)) == (400, "Не хватает маны")
        cast.assert_awaited_once()
        await _untouched(db, w)
        assert not await _letter_open(db)
        spies[0].refund.assert_not_awaited()  # nothing was paid
        await publish(db, route=route, choice=choice, gates=[talk_gate()], skills=[SKILL], chars=1700)
        assert await current(db, w.cq) == w.stages["Выгода"]

    async def test_an_early_refusal_spends_nothing(self, db, route):
        w = await at_fork(db)
        spies = []
        code, _d = await _refused(publish(db, route=route, choice={"npc_id": NPC, "quest_id": w.qid, "option_key": KEY},
                                          gates=[talk_gate()], skills=[SKILL], chars=1700, spies_out=spies))
        assert code == 409
        spies[0].cast.assert_not_awaited()

    async def test_failures_after_the_commit_do_not_fail_the_request(self, db, route):
        w = await at_fork(db)
        choice, boom = await choice_body(db, SELL, w.qid), AsyncMock(side_effect=RuntimeError("boom"))
        with patch.object(crud, "create_action_gates", boom), patch.object(crud, "option_effect_notice", boom):
            data, ai, _n = await publish(db, route=route, choice=choice, gates=[talk_gate()])
        assert data["id"] and await current(db, w.cq) == w.stages["Выгода"] and ai[0]["choice_post_id"] == data["id"]

    async def test_a_failing_quest_refresh_keeps_the_post(self, db, route):
        w = await at_fork(db)
        with patch.object(main, "_refresh_quests", AsyncMock(side_effect=RuntimeError("boom"))):
            data, _ai, _n = await publish(db, route=route, choice=await choice_body(db, SELL, w.qid),
                                          gates=[talk_gate()])
        assert data["choice_mark"] and await current(db, w.cq) == w.stages["Выгода"]


# ------------------------------------------------------------------------------------------------- the key, the walk

class TestTreeAndKey:

    async def test_a_harmless_resave_keeps_the_key(self, db):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        await resave_tree(db, w.tree_id, [
            {"npc_text": "Ну, решай.", "is_root": True, "sort_order": 0, "options": [
                {"text": BYE, "sort_order": 0},
                {"text": SELL.replace(" ", "  "), "sort_order": 1,
                 "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])}]}])
        data, _ai, _n = await publish(db, choice=choice, gates=[talk_gate()])
        assert data["choice_mark"] and await current(db, w.cq) == w.stages["Выгода"]
        assert (await row_of(db, data["id"]))["answer_text"] is None  # the new answer has no node

    @pytest.mark.parametrize("change", ["text", "target"])
    async def test_a_changed_answer_is_refused_with_a_clear_text(self, db, change):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        await resave_tree(db, w.tree_id, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {"text": "Продам дорого" if change == "text" else SELL, "sort_order": 0,
                 "quest_effect": effect(w.qid, w.stages["Выгода" if change == "text" else "Верность"],
                                        [w.stages["Развилка"]])}]}])
        assert await _refused(publish(db, choice=choice, gates=[talk_gate()])) == (409, crud.MSG_CHOICE_CHANGED)
        await _untouched(db, w)

    async def test_a_switched_off_tree(self, db):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        await execute(db, "UPDATE dialogue_trees SET is_active = 0")
        assert await _refused(publish(db, choice=choice, gates=[talk_gate()])) == (409, crud.MSG_CHOICE_CHANGED)
        await _untouched(db, w)

    async def test_loops_end_and_decisions_are_not_walked_through(self, db):
        w = await at_fork(db)
        walk = await quest_choices.walk_tree(db, NPC, CHAR)
        assert set(walk.nodes) == {w.nodes[0]}  # both answers are behind a decision
        assert [c.text for c in walk.choices] == [RETURN, SELL]
        after = await quest_choices.walk_tree(db, NPC, CHAR, walk.tree[w.nodes[1]].claim_key)
        assert set(after.nodes) == {w.nodes[0], w.nodes[1]}  # «Спросить о другом» goes back to the root and stops

    async def test_a_locked_plain_answer_hides_the_decision_behind_it(self, db):
        w = await at_fork(db, tree=False)
        await create_tree(db, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {"text": "Показать меч", "sort_order": 0, "next_node_index": 1, "show_locked": True,
                 "conditions": [cond("has_item", item_id=SWORD, quantity=1)]}]},
            {"npc_text": "Ого.", "sort_order": 1, "options": [
                {"text": SELL, "sort_order": 0,
                 "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])}]}])
        choice = await choice_body(db, SELL, w.qid)
        assert (await quest_choices.walk_tree(db, NPC, CHAR)).choices == []
        assert (await _refused(publish(db, choice=choice, gates=[talk_gate()])))[0] == 409
        await execute(db, "INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 1)",
                      c=CHAR, i=SWORD)
        await publish(db, choice=choice, gates=[talk_gate()])
        assert await current(db, w.cq) == w.stages["Выгода"]

    async def test_identical_answers_give_one_choice(self, db):
        w = await at_fork(db, tree=False)
        same = {"text": SELL, "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])}
        await create_tree(db, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {**same, "sort_order": 0, "next_node_index": 1}, {**same, "sort_order": 1, "next_node_index": 2}]},
            {"npc_text": "Первый", "sort_order": 1, "options": []}, {"npc_text": "Второй", "sort_order": 2, "options": []}])
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert (await row_of(db, data["id"]))["answer_text"] == "Первый"

    async def test_no_tree(self, db):
        assert await quest_choices.walk_tree(db, NPC, CHAR) is None

    def test_key_reads_words_not_spaces(self):
        e = effect(1, 2, [3])
        assert quest_choices.option_key(e, " а  б\n") == quest_choices.option_key({**e, "from_stage_ids": [9]}, "а б")
        assert len({quest_choices.option_key(x, "а б") for x in (e, effect(1, 3), effect(2, 2),
                                                                 {"type": "quest_fail", "quest_id": 1})}) == 4


# ------------------------------------------------------------------------------------------------- the window

class TestDialogueWindow:

    async def test_a_decision_is_marked_and_hides_its_node(self, db):
        w = await at_fork(db)
        await open_gate(db)
        options = {o["text"]: o for o in (await open_dialogue(db))["options"]}
        sell = options[SELL]
        assert sell["by_post"] is True and sell["next_node_id"] is None
        assert sell["option_key"] == await key_of(db, SELL)
        assert (sell["quest_id"], sell["quest_title"]) == (w.qid, "Амулет у дороги")
        assert not options[BYE].get("by_post") and options[BYE].get("option_key") is None

    async def test_choose_applies_nothing(self, db):
        w = await at_fork(db)
        await open_gate(db)
        assert await _refused(in_app(db, lambda: main.choose_dialogue_option(
            NPC, w.nodes[0], schemas.DialogueChooseRequest(option_id=w.options[SELL], character_id=CHAR),
            session=db, current_user=user()))) == (409, main.MSG_CHOICE_BY_POST)
        await _untouched(db, w)


# ------------------------------------------------------------------------------------------------- prison

@pytest.mark.parametrize("route", ROUTES)
class TestPrison:

    @pytest.fixture(autouse=True)
    def _jailed(self, monkeypatch):
        jailed = activity_lock.compute_lock(None, None)
        jailed = {**jailed, "locked": True, "reason": activity_lock.REASON_JAIL, "message": "Вы в тюрьме"}
        monkeypatch.setattr(activity_lock, "get_activity_lock", AsyncMock(return_value=jailed))
        monkeypatch.setattr(main, "_prison_locations", AsyncMock(return_value={LOC_A}))

    async def test_an_npc_of_the_prison(self, db, route):
        w = await at_fork(db)
        await publish(db, route=route, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert await current(db, w.cq) == w.stages["Выгода"]

    async def test_an_npc_outside(self, db, route):
        w = await at_fork(db, npc_id=NPC_B)
        choice = await choice_body(db, SELL, w.qid, npc_id=NPC_B)
        code, detail = await _refused(publish(db, route=route, choice=choice, gates=[talk_gate(NPC_B)]))
        assert code == 409 and detail != quest_choices.MSG_NOT_HERE  # the lock speaks first
        await _untouched(db, w)


# ------------------------------------------------------------------------------------------------- party

class TestParty:

    async def _run(self, db, tree=True):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), is_party=True)
        stages, _o = await staged_ids(db, qid)
        pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                                {"l": CHAR})).lastrowid
        for cid in (CHAR, OTHER_CHAR):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) VALUES "
                                  "(:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(cid == CHAR)})
        await db.commit()
        await accept(db, qid)
        await batch(db, [kill(), kill()])
        if tree:
            await fork_tree(db, qid, stages)
        cqs = {int(c): int(i) for c, i in (await db.execute(text(
            "SELECT character_id, id FROM character_quests"))).fetchall()}
        assert set(cqs) == {CHAR, OTHER_CHAR}
        return qid, stages, cqs

    async def test_one_member_decides_for_all_and_the_second_gets_409(self, db):
        qid, stages, cqs = await self._run(db)
        await publish(db, choice=await choice_body(db, SELL, qid), gates=[talk_gate()], char=OTHER_CHAR, uid=OTHER_USER)
        assert {await current(db, c) for c in cqs.values()} == {stages["Выгода"]}
        for option in (SELL, RETURN):
            assert await _refused(publish(db, choice=await choice_body(db, option, qid), gates=[talk_gate()])) == (
                409, "Выбор уже сделан")
        assert await count(db, "posts") == 1

    async def test_a_partly_claimed_run_moves_nobody(self, db):
        """The second row of the run is lost after the first was claimed: all of it rolls back."""
        qid, stages, cqs = await self._run(db)
        real, last = crud.quest_stages.enter_stage, max(cqs.values())

        async def _enter(session, cq_id, *a, **kw):
            return False if cq_id == last else await real(session, cq_id, *a, **kw)
        with patch.object(crud.quest_stages, "enter_stage", _enter):
            assert (await _refused(publish(db, choice=await choice_body(db, SELL, qid), gates=[talk_gate()])))[0] == 409
        await db.rollback()
        assert {await current(db, c) for c in cqs.values()} == {stages["Развилка"]}
        assert await count(db, "posts") == 0

    async def test_quest_fail_fails_the_run(self, db):
        qid, _stages, cqs = await self._run(db, tree=False)
        await _one_option(db, None, {"text": "Украсть", "quest_effect": {"type": "quest_fail", "quest_id": qid}})
        data, _ai, _n = await publish(db, choice=await choice_body(db, "Украсть", qid), gates=[talk_gate()],
                                      char=OTHER_CHAR, uid=OTHER_USER)
        assert data["quest_update"]["failed"] is True
        assert await count(db, "character_quests", "status = 'failed' AND fail_reason = 'dialogue'") == 2
        assert await scalar(db, "SELECT status FROM quest_party_runs") == "failed"


# ------------------------------------------------------------------------------------------------- reading, privacy

class TestReading:

    async def _talk_state(self, db, npc_id=NPC, char=CHAR, uid=USER):
        return (await in_app(db, lambda: main.get_npc_talk_state(
            npc_id, character_id=char, session=db, current_user=user(uid))))[0]

    async def test_talk_state(self, db):
        w = await at_fork(db)
        state = await self._talk_state(db)
        assert [(c["text"], c["quest_id"], c["quest_title"]) for c in state["choices"]] == [
            (RETURN, w.qid, "Амулет у дороги"), (SELL, w.qid, "Амулет у дороги")]
        assert state["choices"][1]["option_key"] == await key_of(db, SELL)
        assert state["choices_blocked_reason"] is None and state["offer"].mode == "open"

    async def test_blocked_but_still_listed(self, db):
        await at_fork(db)
        await execute(db, "UPDATE characters SET current_location_id = :l WHERE id = :c", l=LOC_B, c=CHAR)
        state = await self._talk_state(db)
        assert len(state["choices"]) == 2 and state["choices_blocked_reason"] == quest_choices.MSG_NOT_HERE

    async def test_after_the_decision_nothing_waits(self, db):
        w = await at_fork(db)
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        state = await self._talk_state(db)
        assert state["choices"] == [] and state["choices_blocked_reason"] is None

    async def test_unknown_npc_404(self, db):
        assert (await _refused(self._talk_state(db, npc_id=OTHER_CHAR)))[0] == 404

    async def test_strangers_are_refused_on_every_private_route(self, db):
        w = await at_fork(db)
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        alien = user(OTHER_USER)
        for call in (
                lambda: main.get_npc_talk_state(NPC, character_id=CHAR, session=db, current_user=alien),
                lambda: main.get_own_quest_choices(character_id=CHAR, post_ids=str(data["id"]), session=db,
                                                   current_user=alien),
                lambda: main.get_after_choice_dialogue(NPC, character_id=CHAR, session=db, current_user=alien)):
            assert (await _refused(in_app(db, call)))[0] == 403

    async def test_own_choices(self, db):
        w = await at_fork(db)
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])

        async def _read(ids, char=CHAR, uid=USER):
            return (await in_app(db, lambda: main.get_own_quest_choices(
                character_id=char, post_ids=ids, session=db, current_user=user(uid))))[0]
        assert await _read(f"{data['id']},999") == [
            {"post_id": data["id"], "quest_title": "Амулет у дороги", "text": SELL}]
        # my character + somebody else's post -> nothing
        assert await _read(str(data["id"]), char=OTHER_CHAR, uid=OTHER_USER) == []
        assert (await _refused(_read(INJECTION)))[0] == 422
        assert (await _refused(_read(",".join(str(i) for i in range(1, 102)))))[0] == 422

    async def test_the_option_text_is_in_no_public_payload(self, db, monkeypatch):
        w = await at_fork(db)
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        latest = (await in_app(db, lambda: crud.get_latest_posts_details(db, 5)))[0]
        monkeypatch.setattr(crud, "get_location_loot", AsyncMock(return_value=[]))
        details = (await in_app(db, lambda: crud.get_client_location_details(db, LOC_A)))[0]
        plain = (await in_app(db, lambda: crud.get_posts_by_location(db, LOC_A)))[0]
        mark = {"npc_id": NPC, "npc_name": "Наставник"}
        assert latest[0]["choice_mark"] == mark and details["posts"][0]["choice_mark"] == mark
        for payload in (data, latest, details, [schemas.PostResponse.from_orm(p).dict() for p in plain]):
            dump = json.dumps(payload, ensure_ascii=False, default=str)
            assert SELL not in dump and ANSWER_SELL not in dump and "option_key" not in dump
        assert schemas.ChoiceMark(**mark, text=SELL).dict() == mark  # the schema has no place for it

    async def test_no_option_text_in_the_log(self, db, caplog):
        w = await at_fork(db)
        choice = await choice_body(db, SELL, w.qid)
        caplog.set_level("DEBUG")
        await publish(db, choice=choice, gates=[talk_gate()])
        own = [r.getMessage() for r in caplog.records if not r.name.startswith(("sqlalchemy", "aiosqlite"))]
        assert not any(SELL in m for m in own)


# ------------------------------------------------------------------------------------------------- memory line, 091

class TestPinnedDecision:

    async def test_a_later_decision_of_the_same_quest_replaces_the_line(self, db):
        w = await at_fork(db)
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        await execute(db, "UPDATE character_quests SET current_stage_id = :s", s=w.stages["Развилка"])
        await publish(db, choice=await choice_body(db, RETURN, w.qid), gates=[talk_gate()])
        facts = (await db.execute(text("SELECT fact, stage_id FROM npc_ai_pinned_facts"))).fetchall()
        assert [tuple(f) for f in facts] == [(f"Решение по делу «Амулет у дороги»: {RETURN}", w.stages["Верность"])]

    async def test_a_long_answer_is_cut_to_the_line(self, db):
        long = ("Слово " * 80).strip()  # 479 characters
        w = await at_fork(db, tree=False, title="Т" * 200)
        await _one_option(db, w, {"text": long,
                                  "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])})
        data, _ai, _n = await publish(db, choice=await choice_body(db, long, w.qid), gates=[talk_gate()])
        fact = await scalar(db, "SELECT fact FROM npc_ai_pinned_facts")
        assert len(fact) <= schemas.NPC_PINNED_FACT_MAX and fact.endswith("…")
        assert (await row_of(db, data["id"]))["option_text"] == long


def test_migration_091_matches_the_model():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "091_post_quest_choices.py")
    spec = importlib.util.spec_from_file_location("m091", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "091_post_quest_choices" and len(mod.revision) <= 32
    assert mod.down_revision == "090_quest_lead_letters"
    table = models.PostQuestChoice.__table__
    assert not table.foreign_keys and [c.name for c in table.primary_key] == ["post_id"]
    source = open(path, encoding="utf-8").read()
    for name in [c.name for c in table.columns] + [i.name for i in table.indexes] + ["ix_nair_char_npc"]:
        assert name in source
