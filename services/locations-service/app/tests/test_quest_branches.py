"""FEAT-220 QA task #6 — branches (`quest_set_stage`, §3.4) and the races around them, extending
`test_dialogue_branch_choose.py`.

* the claim: history row (via 'dialogue', the answer text verbatim, the NPC), `advance_stages` after the
  jump, one commit, `quest_update`, notification of the transitions (stage / ready);
* effect without `from_stage_ids`, a backwards jump («retry»), a target whose objectives are already done,
  an effect on a stageless quest, a deleted target;
* conditions + effect on one answer;
* races on REAL sessions (file-backed aiosqlite, a second independent session): branch vs admin move, branch
  vs turn-in (both orders), collect take + branch switch, a stale read losing the claim;
* `quest_ending` conditions after the turn-in (epilogue answers).
"""

import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_notify  # noqa: E402
import quest_requirements as qr  # noqa: E402
import quest_stages  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, NPC, NPC_B, Network, bag, db, event_loop, gold, scalar, status, turn_in, xp,
)
from feat257_helpers import decide  # noqa: E402
from stage220_helpers import (  # noqa: E402
    INJECTION, accept, batch, cond, create_amulet, create_quest, create_tree, current, effect, get_dialogue,
    history, journal, kill, obj, path, refused, stage, staged_ids, texts, tick_custom,
)

TITLE = "Амулет у дороги"


async def _setup(db, *, at_fork=True, **kw):
    qid = await create_amulet(db, **kw)
    sids, oids = await staged_ids(db, qid)
    cq = await accept(db, qid)
    if at_fork:
        await batch(db, [kill(), kill()])
    return qid, cq, sids, oids


async def _tree(db, qid, sids, extra=()):
    return await create_tree(db, [
        {"npc_text": "Что с амулетом?", "is_root": True, "options": [
            {"text": "Я принёс амулет", "quest_effect": effect(qid, sids["Верность"], [sids["Развилка"]])},
            {"text": "Хочу продать амулет", "next_node_index": 1,
             "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])},
            {"text": "Передумал", "quest_effect": effect(qid, sids["Развилка"], [sids["Верность"], sids["Выгода"]])},
            {"text": "Слышал, ты продал амулет…", "conditions": [cond("quest_ending", quest_id=qid,
                                                                       stage_id=sids["Выгода"])]},
            *extra,
        ]},
        {"npc_text": "По рукам.", "options": [
            {"text": "Сколько дашь?", "conditions": [cond("quest_stage", quest_id=qid, stage_id=sids["Выгода"])]},
            {"text": "Прощай"},
        ]},
    ])


class TestBranchEffect:

    async def test_choice_is_recorded_with_the_answer_and_the_npc(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        spies = []
        result = await decide(db, opts["Я принёс амулет"], spies_out=spies)
        assert result["quest_update"] == {
            "quest_id": qid, "quest_title": TITLE, "stage_id": sids["Верность"], "stage_title": "Верность",
            "ready": False, "message": f"Задание «{TITLE}»: новый этап — «Верность»"}
        assert (await history(db, cq))[-1] == (sids["Верность"], "dialogue", "Я принёс амулет", NPC)
        assert await path(db, cq) == [(sids["Находка"], "start", True), (sids["Развилка"], "objectives", True),
                                      (sids["Верность"], "dialogue", False)]
        spies[0].transitions.assert_awaited_once()

    @pytest.mark.real_quest_notify
    async def test_jump_to_an_empty_ending_is_ready_and_announced_as_ready(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        spies = []
        result = await decide(db, opts["Хочу продать амулет"], spies_out=spies)
        assert result["quest_update"]["ready"] is True
        (sent,), _ = spies[0].transitions.await_args
        messages = await quest_notify.build_transition_messages(db, sent)
        assert [(m["kind"], m["message"]) for m in messages] == [("ready", f"Задание «{TITLE}» можно сдать")]
        assert (await crud.check_quest_completable(db, CHAR, qid))["all_completed"] is True

    async def test_jump_back_to_retry_and_choose_again(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        await decide(db, opts["Хочу продать амулет"])
        assert "Передумал" in texts(await get_dialogue(db))
        await decide(db, opts["Передумал"])
        assert await current(db, cq) == sids["Развилка"]
        await decide(db, opts["Я принёс амулет"])
        assert [h[0] for h in await history(db, cq)][-3:] == [sids["Выгода"], sids["Развилка"], sids["Верность"]]
        entry = (await journal(db))[qid]
        assert [p["choice_text"] for p in entry["past_stages"]] == [None, "Хочу продать амулет", "Передумал",
                                                                   "Я принёс амулет"]
        assert entry["current_stage"]["number"] == 5  # position on the own path, not in the stage list

    async def test_the_path_survives_a_clock_stepping_back(self, db, monkeypatch):
        """The host clock may be corrected backwards (seen: -1 s): the path is the order of entering, not of the clock."""
        times = iter(datetime(2026, 12, 21, 12, 0, 59) - timedelta(seconds=i) for i in range(1000))
        monkeypatch.setattr(quest_stages, "_utcnow", lambda: next(times))
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        await decide(db, opts["Хочу продать амулет"])
        assert await quest_stages._history_stage_ids(db, cq) == [sids["Выгода"], sids["Развилка"], sids["Находка"]]
        await decide(db, opts["Передумал"])
        await decide(db, opts["Я принёс амулет"])
        path_ = (await quest_stages.stage_paths(db, [cq]))[cq]
        assert [p["title"] for p in path_] == ["Находка", "Развилка", "Выгода", "Развилка", "Верность"]
        assert path_[0]["entered_at"] > path_[-1]["entered_at"]
        entry = (await journal(db))[qid]
        assert [p["choice_text"] for p in entry["past_stages"]] == [None, "Хочу продать амулет", "Передумал",
                                                                   "Я принёс амулет"]

    async def test_effect_without_from_stages_applies_from_any_stage(self, db):
        qid, cq, sids, _ = await _setup(db, at_fork=False)
        _t, ids, opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "Короткий путь", "quest_effect": effect(qid, sids["Выгода"])}]}])
        result = await decide(db, opts["Короткий путь"])
        assert result["quest_update"]["stage_title"] == "Выгода" and await current(db, cq) == sids["Выгода"]
        assert "Короткий путь" not in texts(await get_dialogue(db))  # current == target -> hidden

    async def test_target_with_done_objectives_walks_on(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Развилка"), stage("Сбор"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("custom", 2, description="сбор"),
                                  obj("custom", 3, description="финал")], title=TITLE)
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["сбор"])  # done ahead of time
        await batch(db, [kill()])
        assert await current(db, cq) == sids["Развилка"]
        _t, ids, opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "В путь", "quest_effect": effect(qid, sids["Сбор"], [sids["Развилка"]])}]}])
        result = await decide(db, opts["В путь"])
        assert await current(db, cq) == sids["Финал"]
        assert result["quest_update"]["stage_title"] == "Финал"  # where the player ended up
        assert [h[1] for h in await history(db, cq)][-2:] == ["dialogue", "objectives"]

    async def test_effect_on_a_stageless_quest(self, db):
        qid = await create_quest(db, None, [obj("custom", None)], title="Простой")
        stageless = await create_amulet(db, title="Другой")
        foreign = (await staged_ids(db, stageless))[0]["Выгода"]
        await accept(db, qid)
        # a stored effect that names a stage of another quest (legacy data; the save would refuse it)
        _t, ids, opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [{"text": "Ход"}]}])
        await db.execute(text("UPDATE dialogue_options SET quest_effect = :e"),
                         {"e": '{"type": "quest_set_stage", "quest_id": %d, "to_stage_id": %d}' % (qid, foreign)})
        await db.commit()
        assert "Ход" not in texts(await get_dialogue(db))
        assert await refused(decide(db, opts["Ход"])) == (409, crud.MSG_CHOICE_CHANGED)

    async def test_deleted_target_is_refused(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        await db.execute(text("DELETE FROM quest_stages WHERE id = :s"), {"s": sids["Верность"]})
        await db.commit()
        assert await refused(decide(db, opts["Я принёс амулет"])) == (409, crud.MSG_CHOICE_CHANGED)
        assert await current(db, cq) == sids["Развилка"]

    async def test_conditions_and_effect_on_one_answer(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids, extra=[
            {"text": "Отдать за меч", "show_locked": True, "conditions": [cond("has_item", item_id=HERB, quantity=3)],
             "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])}])
        node = await get_dialogue(db)
        locked = next(o for o in node["options"] if o["text"] == "Отдать за меч")
        assert (locked["locked"], locked["locked_reason"]) == (True, "Нужно: предмет «Трава» ×3")
        assert await refused(decide(db, opts["Отдать за меч"])) == (409, crud.MSG_CHOICE_CHANGED)
        assert await current(db, cq) == sids["Развилка"]
        await bag(db, HERB, 3)
        await decide(db, opts["Отдать за меч"])
        assert await current(db, cq) == sids["Выгода"]

    async def test_repeated_decision_after_the_condition_stopped_holding(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids, extra=[
            {"text": "Отдать траву", "conditions": [cond("has_item", item_id=HERB)],
             "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])}])
        await bag(db, HERB, 1)
        await decide(db, opts["Отдать траву"])
        await db.execute(text("DELETE FROM character_inventory"))
        await db.commit()
        assert await refused(decide(db, opts["Отдать траву"])) == (409, "Выбор уже сделан")
        assert await current(db, cq) == sids["Выгода"]

    async def test_injection_like_answer_text_is_stored_verbatim(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids, extra=[
            {"text": INJECTION, "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])}])
        await decide(db, opts[INJECTION])
        assert (await history(db, cq))[-1][2] == INJECTION
        assert await scalar(db, "SELECT COUNT(*) FROM quest_stages") == 4


class TestEpilogue:

    async def test_quest_ending_condition_after_the_turn_in(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        await decide(db, opts["Хочу продать амулет"])
        assert "Слышал, ты продал амулет…" not in texts(await get_dialogue(db))
        await turn_in(db, qid)
        root = await get_dialogue(db)
        assert "Слышал, ты продал амулет…" in texts(root)
        assert not {"Я принёс амулет", "Хочу продать амулет", "Передумал"} & set(texts(root))  # quest done


# ═══════════════════════════════════════════════════════════════════════════════════ races (real sessions)

def _after_the_first_read(action):
    """`RequirementContext.active_quests` that runs `action()` once, right after the early check of the post has read
    the quest: the post transaction meets a changed world. (SQLite has one writer; the race of two OPEN transactions
    was run on MySQL, a lost claim is forced in test_quest_choice_post.py.)"""
    original, fired = qr.RequirementContext.active_quests, []

    async def _read(ctx):
        result = await original(ctx)
        if not fired:
            fired.append(1)
            await action()
        return result
    return patch.object(qr.RequirementContext, "active_quests", _read), fired


class TestRaces:

    async def test_admin_move_between_read_and_claim(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        Session = db.info["sessionmaker"]

        async def admin_moves():
            async with Session() as other:
                await crud.admin_move_to_stage(other, cq, sids["Верность"])

        patched, fired = _after_the_first_read(admin_moves)
        with patched:
            assert await refused(decide(db, opts["Хочу продать амулет"], click=False)) == (409, "Выбор уже сделан")
        assert fired
        assert await current(db, cq) == sids["Верность"]
        assert [h[1] for h in await history(db, cq)].count("dialogue") == 0

    async def test_turn_in_wins_then_the_branch_is_refused(self, db):
        qid, cq, sids, _ = await _setup(db)
        _t, ids, opts = await _tree(db, qid, sids)
        await decide(db, opts["Хочу продать амулет"])
        Session = db.info["sessionmaker"]

        async def turned_in():
            async with Session() as other:
                await turn_in(other, qid)

        patched, fired = _after_the_first_read(turned_in)
        with patched:
            assert await refused(decide(db, opts["Передумал"], click=False)) == (409, "Задание не взято")
        assert fired
        assert await status(db, cq) == "completed" and await gold(db) == 190
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=cq) == sids["Выгода"]
        assert [h[1] for h in await history(db, cq)].count("dialogue") == 1

    async def test_branch_switch_after_the_collect_take_pays_nothing_and_replays(self, db):
        qid = await create_quest(db, [stage("Развилка"), stage("Травник", True, reward_currency=100),
                                      stage("Купец", True, reward_currency=1)],
                                 [obj("collect", 1, target=HERB, count=2)], title=TITLE, reward_currency=0)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await crud.admin_move_to_stage(db, cq, sids["Травник"])
        await bag(db, HERB, 2)
        Session = db.info["sessionmaker"]
        original = main._take_items_from_bag

        async def take_then_switch(session, character_id, key, items):
            await original(session, character_id, key, items)
            async with Session() as other:
                await other.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                                    {"s": sids["Купец"], "c": cq})
                await other.commit()

        net = Network()
        with patch.object(main, "_take_items_from_bag", take_then_switch):
            assert await refused(turn_in(db, qid, net=net)) == (409, "Задание изменилось — откройте журнал снова")
        assert await status(db, cq) == "active" and await gold(db) == 0
        (first_take,) = net.takes()
        assert first_take["operation_key"].endswith(f":s{sids['Травник']}")
        # back on Травник the same take key is sent again (inventory replays it — nothing taken twice)
        await crud.admin_move_to_stage(db, cq, sids["Травник"])
        net2 = Network()
        await turn_in(db, qid, net=net2)
        assert [t["operation_key"] for t in net2.takes()] == [first_take["operation_key"]]
        assert await gold(db) == 100

    async def test_branch_switch_before_the_collect_take_takes_nothing(self, db):
        """Review fix: the stage is re-read after the take marker commit — a switch since the completable
        check is refused with 409 before any item leaves the bag."""
        qid = await create_quest(db, [stage("Развилка"), stage("Травник", True, reward_currency=100),
                                      stage("Купец", True, reward_currency=1)],
                                 [obj("collect", 1, target=HERB, count=2)], title=TITLE, reward_currency=0)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await crud.admin_move_to_stage(db, cq, sids["Травник"])
        await bag(db, HERB, 2)
        Session = db.info["sessionmaker"]
        original = crud.mark_collect_take_started

        async def mark_then_switch(session, key):
            await original(session, key)
            async with Session() as other:
                await other.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                                    {"s": sids["Купец"], "c": cq})
                await other.commit()

        net = Network()
        with patch.object(crud, "mark_collect_take_started", mark_then_switch):
            assert await refused(turn_in(db, qid, net=net)) == (409, "Задание изменилось — откройте журнал снова")
        assert net.takes() == []
        assert await status(db, cq) == "active" and await gold(db) == 0

    async def test_admin_move_racing_a_turn_in_is_409(self, db):
        qid, cq, sids, _ = await _setup(db)
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])
        Session = db.info["sessionmaker"]
        original = crud.quest_stages.stage_graph

        async def graph_then_turn_in(session, quest_id):
            graph = await original(session, quest_id)
            async with Session() as other:
                await turn_in(other, qid)
            return graph

        with patch.object(crud.quest_stages, "stage_graph", graph_then_turn_in):
            assert await refused(crud.admin_move_to_stage(db, cq, sids["Развилка"])) == (
                409, crud.MSG_ADMIN_STAGE_CHANGED)
        assert await status(db, cq) == "completed" and await gold(db) == 190
        assert [h[0] for h in await history(db, cq)][-1] == sids["Выгода"]

    async def test_concurrent_stage_claims_on_two_sessions(self, db):
        qid, cq, sids, _ = await _setup(db)
        Session = db.info["sessionmaker"]
        async with Session() as a, Session() as b:
            won = await _claim(a, cq, sids)
            await a.commit()
            lost = await _claim(b, cq, sids)
            await b.commit()
        assert (won, lost) == (True, False)
        assert [h[0] for h in await history(db, cq)].count(sids["Выгода"]) == 1


async def _claim(session, cq, sids):
    import quest_stages
    return await quest_stages.enter_stage(session, cq, sids["Развилка"], sids["Выгода"], "dialogue",
                                          choice_text="Хочу продать амулет", npc_id=NPC)


@pytest.fixture()
def http():
    from fastapi.testclient import TestClient
    from database import get_db

    async def _fake_db():
        yield None
    main.app.dependency_overrides[get_db] = _fake_db
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


class TestHttpAuth:

    def test_choose_without_a_token_is_401(self, http):
        assert http.post("/locations/npcs/9/dialogue/1/choose", json={"option_id": 1, "character_id": CHAR}
                         ).status_code == 401

    def test_choose_body_is_validated(self, http):
        import auth_http
        main.app.dependency_overrides[auth_http.get_current_user_via_http] = \
            lambda: auth_http.UserRead(id=5, username="p", role="user", permissions=[])
        assert http.post("/locations/npcs/9/dialogue/1/choose", json={"option_id": "1 OR 1=1"}).status_code == 422
