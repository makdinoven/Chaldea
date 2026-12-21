"""FEAT-257 QA task #8 — what the answer to a decision hands over, and the rest of that conversation (§3.5).

A gift (item / gold / experience) is given exactly once whoever delivers it — the post, the sweep, the button — and
survives an inventory outage and a tree re-save; teleport / heal / fight / quest are never automatic; a dialogue
action runs only at a node the character can really reach (the bug of §2.11)."""

import os
import sys
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import activity_lock  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import quest_choices  # noqa: E402
from feat257_helpers import (  # noqa: E402
    ANSWER_SELL, SELL, Net, at_fork, build, choice_body, count, execute, in_app, open_dialogue, open_gate, publish, resave_tree,
    row_of, run_action, talk_gate,
)
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, HERB, LOC_A, LOC_B, NPC, NPC_B, OTHER_CHAR, OTHER_USER, START_XP, SWORD, event_loop, gold, scalar, user, xp,
)
from stage220_helpers import cond, create_tree, effect  # noqa: E402

ITEM = ("give_item", {"item_id": SWORD, "quantity": 2})
GOLD = ("give_gold", {"amount": 70})
XP = ("give_xp", {"amount": 40})
TELEPORT = ("teleport", {"location_id": LOC_B})


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "gift.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        yield s
    await engine.dispose()


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _decide(db, action, *, route="move", net=None, **kw):
    w = await at_fork(db, sell_action=action, **kw)
    data, _ai, net = await publish(db, route=route, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()],
                                   net=net)
    return w, data, net


async def _sweep(db, net=None):
    """The sweep step in its own session, as `quest_failure.sweep_once` runs it. -> spies"""
    async def _run():
        async with db.info["sessionmaker"]() as s:
            return await quest_choices.sweep_step(s)
    result, spies = await in_app(db, _run, net)
    assert result == []
    return spies


async def _due(db):
    await execute(db, "UPDATE post_quest_choices SET action_next_at = :t",
                  t=str(crud._utcnow() - timedelta(seconds=5)))


async def _after(db, char=CHAR, uid=None):
    return (await in_app(db, lambda: main.get_after_choice_dialogue(
        NPC, character_id=char, session=db, current_user=user(uid) if uid else user())))[0]


# ------------------------------------------------------------------------------------------------- with the post

class TestInline:

    @pytest.mark.parametrize("route", ["create", "move"])
    async def test_item(self, db, route):
        w, data, net = await _decide(db, ITEM, route=route)
        [body] = net.items()
        assert (body["item_id"], body["quantity"]) == (SWORD, 2) and body["operation_key"]
        assert data["choice_gift"] == {"message": "Вы получили: Меч ×2", "pending": False}
        assert (await row_of(db, data["id"]))["action_state"] == "done"
        assert await scalar(db, "SELECT status FROM dialogue_node_claims WHERE character_id = :c", c=CHAR) == "done"

    async def test_gold_once(self, db):
        w, data, _net = await _decide(db, GOLD)
        assert await gold(db) == 70 and data["choice_gift"]["pending"] is False
        await _due(db)
        await _sweep(db)
        assert (await _refused(run_action(db, w.nodes[1])))[0] == 409
        assert await gold(db) == 70

    async def test_xp_once(self, db):
        w, data, _net = await _decide(db, XP)
        assert await xp(db) == START_XP + 40 and data["choice_gift"]["message"] == "Вы получили 40 опыта"
        await _due(db)
        await _sweep(db)
        assert (await _refused(run_action(db, w.nodes[1])))[0] == 409
        assert await xp(db) == START_XP + 40

    async def test_only_the_author_gets_it(self, db):
        _w, _data, net = await _decide(db, ITEM)
        assert all(f"/{CHAR}/" in u for u in net.urls("/inventory/internal/"))
        assert await count(db, "dialogue_node_claims", "character_id <> :c", c=CHAR) == 0

    async def test_no_answer_node_no_gift(self, db):
        _w, data, net = await _decide(db, None)
        assert data["choice_gift"] is None and net.items() == []

    @pytest.mark.parametrize("action", [TELEPORT, ("heal", {"amount": 10, "price": 0}), ("open_shop", {})])
    async def test_other_actions_are_never_automatic(self, db, action):
        _w, data, net = await _decide(db, action)
        assert (await row_of(db, data["id"]))["action_state"] == "manual" and data["choice_gift"] is None
        assert net.urls("npc-teleport") == [] and net.urls("/recover") == []

    async def test_a_misconfigured_action_does_not_break_the_decision(self, db):
        w = await at_fork(db, sell_action=ITEM)
        await execute(db, "UPDATE dialogue_nodes SET action_data = '{}' WHERE action_type = 'give_item'")
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert (await row_of(db, data["id"]))["action_state"] == "failed"


# ------------------------------------------------------------------------------------------------- outage, recovery

class TestRecovery:

    @pytest.mark.parametrize("outage", [httpx.ConnectError("down"), 500, 503])
    async def test_an_inventory_outage_keeps_it_owed_and_the_sweep_gives_it(self, db, outage):
        w, data, net = await _decide(db, ITEM, net=Net(inventory=outage))
        assert data["choice_gift"] == {"message": quest_choices.MSG_GIFT_LATER_ITEM, "pending": True}
        row = await row_of(db, data["id"])
        assert (row["action_state"], row["action_attempts"]) == ("pending", 1) and row["action_next_at"]
        key = net.items()[0]["operation_key"]

        net2 = Net()
        await _sweep(db, net2)
        assert net2.items() == []  # not due yet: the backoff is respected
        await _due(db)
        spies = await _sweep(db, net2)
        assert [b["operation_key"] for b in net2.items()] == [key]  # the same key: the inventory gives it once
        assert (await row_of(db, data["id"]))["action_state"] == "done"
        [call] = [c for c in spies.publish.await_args_list if "Меч" in c.args[1]]
        assert call.args[0] == 5 and "Амулет у дороги" in call.args[1]
        await _due(db)
        await _sweep(db, net2)
        assert len(net2.items()) == 1

    async def test_the_button_gives_an_owed_gift(self, db):
        w, data, _net = await _decide(db, ITEM, net=Net(inventory=500))
        node = await _after(db)
        assert node["action_type"] == "give_item"
        assert (await _refused(run_action(db, w.nodes[1], net=Net(inventory=500))))[0] == 502
        net = Net()
        result = await run_action(db, w.nodes[1], net=net)
        assert result["success"] and result["item"]["item_id"] == SWORD and len(net.items()) == 1
        assert (await _refused(run_action(db, w.nodes[1], net=net)))[0] == 409 and len(net.items()) == 1
        assert (await _after(db))["action_type"] is None

    async def test_the_backoff_grows_and_stops_at_an_hour(self, db):
        _w, data, _net = await _decide(db, ITEM, net=Net(inventory=500))
        for attempts, minutes in ((1, 4), (4, 32), (5, 60), (50, 60)):
            await execute(db, "UPDATE post_quest_choices SET action_attempts = :a", a=attempts)
            await _due(db)
            before = crud._utcnow()
            await _sweep(db, Net(inventory=500))
            row = await quest_choices.load_row(db, data["id"])
            assert row.action_attempts == attempts + 1 and row.action_state == "pending"
            due = await scalar(db, "SELECT action_next_at FROM post_quest_choices")
            wait = quest_choices.crud._as_datetime(due) - before
            assert timedelta(minutes=minutes) - timedelta(seconds=5) <= wait <= timedelta(minutes=minutes, seconds=20)
            await db.commit()

    async def test_gifts_that_always_fail_never_hold_back_another(self, db, monkeypatch):
        """A failure moves a gift back, so with a full queue the healthy one is reached in the next passes."""
        await _decide(db, ITEM, net=Net(inventory=500))
        cols = [r[1] for r in (await db.execute(text("PRAGMA table_info(post_quest_choices)"))).fetchall()]
        rest = ", ".join(c for c in cols if c not in ("post_id", "action_next_at"))
        for i in range(6):
            await execute(db, f"INSERT INTO post_quest_choices (post_id, action_next_at, {rest}) "
                              f"SELECT :n, :t, {rest} FROM post_quest_choices WHERE post_id < 900",
                          n=900 + i, t=str(crud._utcnow() - timedelta(minutes=60 - i)))
        monkeypatch.setattr(quest_choices, "SWEEP_LIMIT", 3)
        tried = []

        async def _fail(_session, row):
            tried.append(row.post_id)
            raise RuntimeError("broken")
        with patch.object(quest_choices, "_deliver", _fail):
            await _sweep(db)
            await _sweep(db)
            await _sweep(db)
        assert sorted(tried) == [900, 901, 902, 903, 904, 905]  # each once: nobody is starved
        assert await scalar(db, "SELECT COUNT(*) FROM post_quest_choices WHERE action_state = 'pending'") == 7

    async def test_a_vanished_item_ends_as_failed(self, db):
        w, data, _net = await _decide(db, ITEM, net=Net(inventory=404))
        assert data["choice_gift"] == {"message": quest_choices.MSG_GIFT_FAILED, "pending": False}
        assert (await row_of(db, data["id"]))["action_state"] == "failed"
        net = Net()
        await _due(db)
        await _sweep(db, net)
        assert net.items() == []

    async def test_a_parallel_delivery_gives_one(self, db):
        """The sweep wakes up while the inline call is still talking to the inventory: the same operation key."""
        w = await at_fork(db, sell_action=ITEM)
        net, inner = Net(), Net()
        original = net._answer

        def _answer(method, url, body):
            return original(method, url, body)
        net._answer = _answer
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()], net=net)
        # rewind to «the inventory answered, our commit was lost»
        await execute(db, "UPDATE post_quest_choices SET action_state = 'pending'")
        await execute(db, "UPDATE dialogue_node_claims SET status = 'pending'")
        await _due(db)
        await _sweep(db, inner)
        assert [b["operation_key"] for b in inner.items()] == [net.items()[0]["operation_key"]]
        assert (await row_of(db, data["id"]))["action_state"] == "done"

    async def test_taken_earlier_by_a_click_is_not_given_again(self, db):
        w = await at_fork(db, sell_action=GOLD)
        claim_key = await scalar(db, "SELECT claim_key FROM dialogue_nodes WHERE id = :i", i=w.nodes[1])
        await execute(db, "INSERT INTO dialogue_node_claims (character_id, claim_key, action_type, status, updated_at) "
                          "VALUES (:c, :k, 'give_gold', 'done', :t)", c=CHAR, k=claim_key, t=str(crud._utcnow()))
        data, _ai, _n = await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert (await row_of(db, data["id"]))["action_state"] == "done" and await gold(db) == 0
        assert data["choice_gift"] is None

    async def test_the_gift_survives_a_tree_save(self, db):
        w, data, _net = await _decide(db, ITEM, net=Net(inventory=500))
        await resave_tree(db, w.tree_id, [
            {"npc_text": "Новое дерево.", "is_root": True, "sort_order": 0, "options": []}])
        await _due(db)
        net = Net()
        await _sweep(db, net)
        assert net.items()[0]["item_id"] == SWORD

    async def test_deliver_gift_never_raises(self, db):
        _w, data, _net = await _decide(db, ITEM, net=Net(inventory=500))
        with patch.object(quest_choices, "load_row", AsyncMock(side_effect=RuntimeError("db down"))):
            result, _s = await in_app(db, lambda: quest_choices.deliver_gift(data["id"]))
        assert result.state == "pending"
        assert (await in_app(db, lambda: quest_choices.deliver_gift(987654)))[0].state == "none"

    async def test_the_sweep_runs_it(self):
        import quest_failure
        assert "_sweep_quest_choices" in quest_failure.sweep_once.__code__.co_names


# ------------------------------------------------------------------------------------------------- the rest of the talk

class TestAfterChoice:

    async def test_nothing_to_continue(self, db):
        await at_fork(db)
        await open_gate(db)
        assert await _refused(_after(db)) == (404, quest_choices.MSG_NOTHING_TO_CONTINUE)
        assert (await open_dialogue(db)).get("after_choice") is None

    async def test_needs_the_gate(self, db):
        await _decide(db, None)
        await execute(db, "UPDATE action_gates SET status = 'expired'")
        assert (await _refused(_after(db)))[0] == 403

    async def test_the_exact_answer_with_its_options(self, db):
        w, _data, _net = await _decide(db, None)
        assert (await open_dialogue(db))["after_choice"] == {"quest_title": "Амулет у дороги"}
        node = await _after(db)
        assert node["npc_text"] == ANSWER_SELL and [o["text"] for o in node["options"]] == ["Спросить о другом"]

    async def test_the_node_is_gone_the_text_stays(self, db):
        w, _data, _net = await _decide(db, None)
        await resave_tree(db, w.tree_id, [
            {"npc_text": "Новое дерево.", "is_root": True, "sort_order": 0, "options": []}])
        node = await _after(db)
        assert node["npc_text"] == ANSWER_SELL and node["options"] == [] and node["is_end"] is True

    async def test_ends_with_the_quest_and_24_hours(self, db):
        await _decide(db, None)
        await execute(db, "UPDATE post_quest_choices SET created_at = :t", t=str(crud._utcnow() - timedelta(hours=30)))
        assert (await _after(db))["npc_text"] == ANSWER_SELL  # the quest is still active
        await execute(db, "UPDATE character_quests SET status = 'completed'")
        assert (await _refused(_after(db)))[0] == 404

    async def test_somebody_elses_decision_is_not_mine(self, db):
        await _decide(db, None)
        await open_gate(db, char=OTHER_CHAR)
        assert (await _refused(_after(db, char=OTHER_CHAR, uid=OTHER_USER)))[0] == 404


# ------------------------------------------------------------------------------------------------- reachability

class TestActionReachability:

    async def _hidden_gift(self, db):
        """Root -> «Показать траву» (needs the herb) -> a gift; an orphan gift nobody leads to."""
        _t, nodes, _o = await create_tree(db, [
            {"npc_text": "Привет.", "is_root": True, "sort_order": 0, "options": [
                {"text": "Показать траву", "sort_order": 0, "next_node_index": 1,
                 "conditions": [cond("has_item", item_id=HERB, quantity=1)]}]},
            {"npc_text": "Держи.", "sort_order": 1, "action_type": "give_gold", "action_data": {"amount": 500}, "options": []},
            {"npc_text": "Забытый узел.", "sort_order": 2, "action_type": "give_gold", "action_data": {"amount": 900},
             "options": []}])
        await open_gate(db)
        return nodes

    async def test_a_node_behind_an_unmet_condition(self, db):
        nodes = await self._hidden_gift(db)
        assert await _refused(run_action(db, nodes[1])) == (409, main.MSG_NODE_UNREACHABLE)
        assert await gold(db) == 0
        await execute(db, "INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 1)",
                      c=CHAR, i=HERB)
        assert (await run_action(db, nodes[1]))["gold"] == 500
        assert (await _refused(run_action(db, nodes[2])))[0] == 409 and await gold(db) == 500

    async def test_a_node_behind_an_unmade_decision(self, db):
        w = await at_fork(db, sell_action=GOLD)
        await open_gate(db)
        assert (await _refused(run_action(db, w.nodes[1])))[0] == 409
        assert await gold(db) == 0 and await count(db, "dialogue_node_claims") == 0

    async def test_the_other_branchs_gift_stays_closed(self, db):
        w = await at_fork(db, tree=False)
        frm = [w.stages["Развилка"]]
        _t, nodes, _o = await create_tree(db, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {"text": SELL, "sort_order": 0, "next_node_index": 1, "quest_effect": effect(w.qid, w.stages["Выгода"], frm)},
                {"text": "Вернуть", "sort_order": 1, "next_node_index": 2,
                 "quest_effect": effect(w.qid, w.stages["Верность"], frm)}]},
            {"npc_text": "A", "sort_order": 1, "action_type": "give_gold", "action_data": {"amount": 10}, "options": []},
            {"npc_text": "B", "sort_order": 2, "action_type": "give_gold", "action_data": {"amount": 1000}, "options": []}])
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert await gold(db) == 10
        assert (await _refused(run_action(db, nodes[2])))[0] == 409 and await gold(db) == 10

    async def test_a_node_deeper_in_the_rest_of_the_talk(self, db):
        w = await at_fork(db, tree=False)
        _t, nodes, _o = await create_tree(db, [
            {"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
                {"text": SELL, "sort_order": 0, "next_node_index": 1,
                 "quest_effect": effect(w.qid, w.stages["Выгода"], [w.stages["Развилка"]])}]},
            {"npc_text": "A", "sort_order": 1, "options": [{"text": "А за труды?", "sort_order": 0, "next_node_index": 2}]},
            {"npc_text": "B", "sort_order": 2, "action_type": "give_gold", "action_data": {"amount": 25}, "options": []}])
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        assert await gold(db) == 0  # never automatic: it is not the answer itself
        assert (await run_action(db, nodes[2]))["gold"] == 25 and await gold(db) == 25

    async def test_teleport_works_once_and_a_failure_gives_it_back(self, db):
        w, data, _net = await _decide(db, TELEPORT)
        real = Net._answer

        def _down(self, method, url, body):
            resp = real(self, method, url, body)
            if "npc-teleport" in url:
                resp.status_code = 503
            return resp
        with patch.object(Net, "_answer", _down):
            assert (await _refused(run_action(db, w.nodes[1])))[0] in (502, 503)
        assert (await row_of(db, data["id"]))["action_state"] == "manual"
        await db.commit()
        assert (await run_action(db, w.nodes[1]))["success"]
        assert (await _refused(run_action(db, w.nodes[1])))[0] == 409

    async def test_a_fight_ends_with_the_quest(self, db):
        w = await at_fork(db)
        await execute(db, "UPDATE dialogue_nodes SET action_type = 'start_battle', "
                          "action_data = '{\"mob_template_id\": 4}' WHERE id = :i", i=w.nodes[1])
        await publish(db, choice=await choice_body(db, SELL, w.qid), gates=[talk_gate()])
        fight = AsyncMock(return_value={"message": "Бой начался!", "battle_id": 1, "location_id": LOC_A})
        with patch.object(main, "_action_start_battle", fight):
            for _ in range(2):  # a lost fight can be repeated
                assert (await run_action(db, w.nodes[1]))["battle_id"] == 1
            await execute(db, "UPDATE character_quests SET status = 'completed'")
            assert (await _refused(run_action(db, w.nodes[1])))[0] == 409
        assert fight.await_count == 2


class TestPrisoner:

    @pytest.fixture()
    def jail(self, monkeypatch):
        jailed = {**activity_lock.compute_lock(None, None), "locked": True, "reason": activity_lock.REASON_JAIL,
                  "message": "Вы в тюрьме"}
        monkeypatch.setattr(activity_lock, "get_activity_lock", AsyncMock(return_value=jailed))
        monkeypatch.setattr(main, "_prison_locations", AsyncMock(return_value={LOC_A}))

    async def test_the_gift_of_a_decision_reaches_a_prisoner(self, db, jail):
        w, data, net = await _decide(db, ITEM, net=Net(inventory=500))
        assert data["choice_gift"]["pending"] is True
        assert (await run_action(db, w.nodes[1]))["success"]

    async def test_teleport_does_not(self, db, jail):
        w, data, _net = await _decide(db, TELEPORT)
        assert (await _refused(run_action(db, w.nodes[1])))[0] == 409
        assert (await row_of(db, data["id"]))["action_state"] == "manual"
