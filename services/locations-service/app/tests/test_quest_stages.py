"""FEAT-220 QA task #6 — stage engine on every progress path, endings payout, journal / history / NPC reads,
notifications and stageless compatibility (extends the developer tests in `test_quest_stage_engine.py`).

Quests are built through the admin create (`stage220_helpers.create_amulet`): Находка (2 × kill_mob_any) ->
Развилка (fork) -> Верность (ending: custom «Рассказать старосте», +120 XP, +RING) / Выгода (ending without
objectives, +150 gold); base reward 40 gold.
"""

import json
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
import quest_notify  # noqa: E402
import quest_stages  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, MOB, NPC, NPC_B, OTHER_CHAR, RING, START_XP, SWORD, USER, Network, bag, db, event_loop, gold,
    option, scalar, status, turn_in, user, xp,
)
from feat257_helpers import decide  # noqa: E402
from stage220_helpers import (  # noqa: E402
    accept, amulet_objectives, amulet_stages, batch, choose, cond, create_amulet, create_quest, create_tree,
    current, edit, effect, history, journal, kill, obj, path, progress, refused, stage, staged_ids,
    stages_payload_of, tick_custom,
)


async def _amulet_at_fork(db, **kw):
    qid = await create_amulet(db, **kw)
    sids, oids = await staged_ids(db, qid)
    cq = await accept(db, qid)
    await batch(db, [kill(), kill()])
    assert await current(db, cq) == sids["Развилка"]
    return qid, cq, sids, oids


# ══════════════════════════════════════════════════════════════════════════ engine: every progress path

class TestEnginePaths:

    async def test_talk_to_auto_progress_advances(self, db):
        qid = await create_quest(db, [stage("Разговор"), stage("Финал", True)],
                                 [obj("talk_to", 0, target=NPC_B), obj("custom", 1, description="c")])
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        out = []
        rows = await crud.auto_progress_quests(db, CHAR, "talk_to", 1, NPC_B, {}, transitions_out=out)
        assert [r["just_completed"] for r in rows] == [True]
        assert [(t["stage_id"], t["via"]) for t in out] == [(sids["Финал"], "objectives")]
        assert await current(db, cq) == sids["Финал"]

    async def test_talk_to_of_a_later_stage_does_not_count(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Разговор", True)],
                                 [obj("kill_mob_any", 0), obj("talk_to", 1, target=NPC_B)])
        _, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        assert await crud.auto_progress_quests(db, CHAR, "talk_to", 1, NPC_B, {}) == []
        assert await progress(db, cq, oids["talk_to #1"]) == (0, False)

    async def test_deliver_route_advances_inside_the_delivery_commit(self, db):
        qid = await create_quest(db, [stage("Посылка"), stage("Финал", True)],
                                 [obj("deliver", 0, target=HERB, count=2, target_npc_id=NPC),
                                  obj("custom", 1, description="c")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                               "AND objective_id = :o", c=cq, o=oids["deliver #0"])
        net = Network()
        notify = AsyncMock(return_value=None)
        with ExitStack() as stack:
            stack.enter_context(patch.object(main.httpx, "AsyncClient", net.factory()))
            stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main, "check_not_in_battle", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)))
            stack.enter_context(patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)))
            stack.enter_context(patch.object(main.quest_notify, "notify_transitions", notify))
            result = await main.deliver_to_npc(NPC, schemas.DeliverRequest(character_id=CHAR, progress_id=pid),
                                               session=db, current_user=user())
        assert result["is_completed"] is True and await current(db, cq) == sids["Финал"]
        (sent,), _ = notify.await_args
        assert [t.get("kind") for t in sent] == [None, "stage"]
        assert [b["items"] for b in net.takes()] == [[{"item_id": HERB, "quantity": 2}]]

    async def test_custom_tick_route_advances_and_notifies(self, db):
        qid, cq, sids, oids = await _amulet_at_fork(db)
        await crud.admin_move_to_stage(db, cq, sids["Находка"])  # kills done -> straight back to the fork
        assert await current(db, cq) == sids["Развилка"]
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                               "AND objective_id = :o", c=cq, o=oids["Рассказать старосте"])
        notify = AsyncMock(return_value=None)
        with patch.object(main.quest_notify, "notify_transitions", notify):
            await main.set_quest_custom_progress_admin(pid, schemas.AdminProgressToggleRequest(completed=True),
                                                       session=db, admin=user(1, "moderator", ["quests:progress"]))
        (sent,), _ = notify.await_args
        assert [t["objective_id"] for t in sent] == [oids["Рассказать старосте"]]  # ending: no stage move
        assert (await crud.check_quest_completable(db, CHAR, qid))["all_completed"] is True

    async def test_custom_tick_on_a_future_stage_is_stored_and_counts_later(self, db):
        qid, sids, oids = None, None, None
        qid = await create_quest(db, [stage("Бой"), stage("Особое"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("custom", 1, description="особое"),
                                  obj("custom", 2, description="финал")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        out = []
        await tick_custom(db, cq, oids["особое"], out)
        assert out == [] and await current(db, cq) == sids["Бой"]
        await batch(db, [kill()])
        assert await current(db, cq) == sids["Финал"]  # Особое was already done -> walked through

    async def test_untick_never_moves_back(self, db):
        qid = await create_quest(db, [stage("Особое"), stage("Финал", True)],
                                 [obj("custom", 0, description="о"), obj("custom", 1, description="ф")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["о"])
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                               "AND objective_id = :o", c=cq, o=oids["о"])
        await crud.set_custom_objective_progress(db, pid, False)
        assert await current(db, cq) == sids["Финал"]

    async def test_internal_single_route(self, db):
        qid = await create_amulet(db)
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        body = schemas.QuestProgressUpdateRequest(character_id=CHAR, quest_id=qid,
                                                  objective_id=oids["Рассказать старосте"], increment=1)
        with pytest.raises(HTTPException) as exc:
            await main.update_quest_progress(body, session=db)
        assert exc.value.status_code == 404  # an objective of a stage not reached
        body = schemas.QuestProgressUpdateRequest(character_id=CHAR, quest_id=qid,
                                                  objective_id=oids["Отбить амулет"], increment=5)
        result = await main.update_quest_progress(body, session=db)
        assert (result["current_count"], result["is_completed"]) == (2, True)
        assert await current(db, cq) == sids["Развилка"]
        # the stage is passed: its objective is out of scope now (same 404 as any other stage)
        with pytest.raises(HTTPException) as exc:
            await main.update_quest_progress(body, session=db)
        assert exc.value.status_code == 404 and await current(db, cq) == sids["Развилка"]

    async def test_events_for_future_objectives_cannot_skip_a_stage(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Охота"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, count=3), obj("kill_mob", 1, target=MOB),
                                  obj("custom", 2, description="c")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await batch(db, [kill(target=999)])  # any kill: counts for stage 1 only
        assert await progress(db, cq, oids["kill_mob #1"]) == (0, False)
        assert await current(db, cq) == sids["Бой"]

    async def test_spill_over_counts_one_event_per_kill(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Охота"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, count=2), obj("kill_mob_any", 1, count=3),
                                  obj("custom", 2, description="c")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        transitions = await batch(db, [kill()] * 4, source_key="battle:1")
        assert await progress(db, cq, oids["kill_mob_any #0"]) == (2, True)
        assert await progress(db, cq, oids["kill_mob_any #1"]) == (2, False)
        assert await current(db, cq) == sids["Охота"]
        assert [t["stage_id"] for t in transitions if t.get("kind") == "stage"] == [sids["Охота"]]
        # the replay of the same battle changes nothing (receipt), no second transition
        assert await batch(db, [kill()] * 4, source_key="battle:1") == []
        assert await progress(db, cq, oids["kill_mob_any #1"]) == (2, False)

    async def test_one_aggregated_event_does_not_spill(self, db):
        """Characterisation: spill-over works per event (battle-service sends one event per defeated enemy);
        the surplus of ONE event with a big increment is clamped by the objective and is not carried over."""
        qid = await create_quest(db, [stage("Бой"), stage("Охота"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, count=2), obj("kill_mob_any", 1, count=3),
                                  obj("custom", 2, description="c")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await batch(db, [kill(inc=5)])
        assert await current(db, cq) == sids["Охота"]
        assert await progress(db, cq, oids["kill_mob_any #1"]) == (0, False)

    async def test_per_event_keys_inside_a_batch(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, count=2), obj("custom", 1, description="c")])
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        ev = dict(kill(), source_key="kill:1")
        await batch(db, [ev, ev])  # the same event twice -> counted once
        assert await current(db, cq) == sids["Бой"]
        await batch(db, [dict(kill(), source_key="kill:2")])
        assert await current(db, cq) == sids["Финал"]

    async def test_two_characters_in_one_batch(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        mine, theirs = await accept(db, qid), await accept(db, qid, OTHER_CHAR)
        transitions = await batch(db, [kill(), kill(OTHER_CHAR), kill(), kill(OTHER_CHAR)])
        assert await current(db, mine) == await current(db, theirs) == sids["Развилка"]
        assert sorted(t["character_id"] for t in transitions if t.get("kind") == "stage") == [CHAR, OTHER_CHAR]

    async def test_explicit_next_skips_the_stage_in_between(self, db):
        qid = await create_quest(db, [stage("Начало", next_index=2), stage("Обход", True), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("custom", 1, description="b"),
                                  obj("custom", 2, description="c")])
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await batch(db, [kill()])
        assert await current(db, cq) == sids["Финал"]
        assert [p[0] for p in await path(db, cq)] == [sids["Начало"], sids["Финал"]]

    async def test_first_stage_fork_and_first_stage_empty_ending(self, db):
        fork_first = await create_quest(db, [stage("Выбор"), stage("Финал", True)], [obj("custom", 1)],
                                        title="Сразу выбор")
        ready_first = await create_quest(db, [stage("Готово", True)], [], title="Сразу готово")
        a, b = await accept(db, fork_first), await accept(db, ready_first)
        entries = await journal(db)
        assert entries[fork_first]["current_stage"]["awaiting_choice"] is True
        assert entries[ready_first]["at_ending"] is True
        assert (await crud.check_quest_completable(db, CHAR, ready_first))["all_completed"] is True
        assert await path(db, a) == [((await staged_ids(db, fork_first))[0]["Выбор"], "start", False)]
        assert len(await path(db, b)) == 1

    async def test_stage_claim_is_idempotent(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        assert await quest_stages.enter_stage(db, cq, sids["Находка"], sids["Развилка"], "admin") is True
        assert await quest_stages.enter_stage(db, cq, sids["Находка"], sids["Развилка"], "admin") is False
        await db.commit()
        assert len(await path(db, cq)) == 2
        await db.execute(text("UPDATE character_quests SET status = 'abandoned' WHERE id = :c"), {"c": cq})
        assert await quest_stages.enter_stage(db, cq, sids["Развилка"], sids["Выгода"], "admin") is False
        assert await quest_stages.advance_stages(db, [cq]) == []

    async def test_choice_text_is_truncated_to_500(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await quest_stages.enter_stage(db, cq, sids["Находка"], sids["Развилка"], "dialogue", choice_text="я" * 700)
        await db.commit()
        assert len((await history(db, cq))[-1][2]) == 500

    async def test_repeatable_quest_gets_a_fresh_path(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)], [obj("kill_mob_any", 0)],
                                 quest_type="repeatable")
        sids, _ = await staged_ids(db, qid)
        first = await accept(db, qid)
        await batch(db, [kill()])
        await turn_in(db, qid)
        second = await accept(db, qid)
        assert second != first and await current(db, second) == sids["Бой"]
        assert await path(db, second) == [(sids["Бой"], "start", False)]
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=first) == sids["Финал"]


# ══════════════════════════════════════════════════════════════════════════════ completion / endings

class TestEndings:

    async def test_not_at_an_ending(self, db):
        qid = await create_amulet(db)
        await accept(db, qid)
        assert await refused(turn_in(db, qid)) == (400, "Задание ещё не завершено: текущий этап «Находка»")

    async def test_at_an_ending_with_open_objectives(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db)
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        assert await refused(turn_in(db, qid)) == (400, "Не все задачи выполнены")
        assert await gold(db) == 0

    async def test_objectives_of_skipped_stages_are_irrelevant(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])  # kills never done
        result = await turn_in(db, qid)
        assert result["reward_currency"] == 190 and await status(db, cq) == "completed"

    async def test_bonus_xp_with_a_multiplier_option_and_items_once(self, db):
        qid, cq, sids, oids = await _amulet_at_fork(db, reward_exp=10, reward_items=[{"item_id": RING, "quantity": 1}])
        await option(db, 7, qid, title="Опыт", exp=30, items=[{"item_id": RING, "quantity": 2}])
        await option(db, 8, qid, title="Кошель", currency=5)
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        await tick_custom(db, cq, oids["Рассказать старосте"])
        net = Network(multiplier=1.5)
        result = await turn_in(db, qid, option_id=7, net=net)
        # (10 base + 30 option + 120 ending) × 1.5
        assert result["reward_exp"] == 240 and await xp(db) == START_XP + 240
        assert result["reward_currency"] == 40 and await gold(db) == 40
        assert result["ending"] == {"stage_id": sids["Верность"], "title": "Амулет возвращён старосте"}
        assert sorted((a["item_id"], a["quantity"]) for a in net.adds()) == [(RING, 1), (RING, 1), (RING, 2)]
        grants = (await db.execute(text("SELECT item_id, quantity FROM quest_reward_grants "
                                        "WHERE character_quest_id = :c ORDER BY id"), {"c": cq})).fetchall()
        assert [tuple(g) for g in grants] == [(RING, 1), (RING, 2), (RING, 1)]
        snap = json.loads(await scalar(db, "SELECT reward_snapshot FROM character_quests WHERE id = :c", c=cq))
        assert (snap["exp"], snap["currency"], snap["option"]["id"]) == (240, 40, 7)
        assert snap["items"] == [{"item_id": RING, "quantity": 1}, {"item_id": RING, "quantity": 2},
                                 {"item_id": RING, "quantity": 1}]
        assert snap["ending"] == {"stage_id": sids["Верность"], "title": "Амулет возвращён старосте"}
        ops = (await db.execute(text("SELECT idempotency_key FROM econ_operations"))).fetchall()
        assert [r[0] for r in ops] == [f"quest_reward:cq:{cq}"]
        # a second turn-in pays nothing
        assert await refused(turn_in(db, qid, option_id=7)) == (404, "Активный квест не найден")
        assert await xp(db) == START_XP + 240

    async def test_ending_title_defaults_to_the_stage_title(self, db):
        qid = await create_quest(db, [stage("Тихий финал", True)], [obj("kill_mob_any", 0)])
        sids, _ = await staged_ids(db, qid)
        await accept(db, qid)
        await batch(db, [kill()])
        result = await turn_in(db, qid)
        assert result["ending"] == {"stage_id": sids["Тихий финал"], "title": "Тихий финал"}

    async def test_npc_mode_turn_in_at_the_ending(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])
        status_code, _detail = await refused(turn_in(db, qid))
        assert status_code == 409  # wrong place
        result = await turn_in(db, qid, npc_id=NPC_B)
        assert result["reward_currency"] == 190 and await gold(db) == 190

    async def test_collect_in_an_ending_takes_per_stage(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Сбор", True)],
                                 [obj("kill_mob_any", 0), obj("collect", 1, target=HERB, count=2)])
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await bag(db, HERB, 2)
        # collect of a stage not reached yet is not asked for
        assert (await crud.check_quest_completable(db, CHAR, qid))["collect_items"] == []
        await batch(db, [kill()])
        check = await crud.check_quest_completable(db, CHAR, qid)
        assert check["all_completed"] is True and check["collect_items"] == [{"item_id": HERB, "quantity": 2}]
        net = Network()
        await turn_in(db, qid, net=net)
        (take,) = net.takes()
        assert take["operation_key"].startswith(f"quest_collect:{CHAR}:{cq}:")
        assert take["operation_key"].endswith(f":s{sids['Сбор']}")

    async def test_choice_after_the_turn_in_is_refused(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db)
        _tree, ids, opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "Продать", "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])},
            {"text": "Вернуть", "quest_effect": effect(qid, sids["Верность"], [sids["Развилка"], sids["Выгода"]])}]}])
        await decide(db, opts["Продать"])
        await turn_in(db, qid)
        assert await refused(decide(db, opts["Вернуть"])) == (409, "Задание не взято")
        assert await status(db, cq) == "completed"
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=cq) == sids["Выгода"]


# ═════════════════════════════════════════════════════════════════════════════════ journal / history

class TestJournalAndHistory:

    async def test_future_stages_of_a_hidden_quest_are_never_sent(self, db):
        qid = await create_amulet(db, show_stages=False)  # FEAT-258: the display switched off
        await accept(db, qid)
        entry = (await journal(db))[qid]
        dumped = json.dumps(schemas.ActiveQuestRead(**entry).dict(), ensure_ascii=False, default=str)
        for secret in ("Развилка", "Верность", "Выгода", "Амулет продан", "Рассказать старосте"):
            assert secret not in dumped, secret
        assert entry["current_stage"]["reward_currency"] == 0 and entry["current_stage"]["ending_title"] is None

    async def test_a_shown_quest_sends_the_fork_but_no_branch(self, db):
        """FEAT-258: with the display on the fork is visible, what lies behind it is not."""
        qid = await create_amulet(db)
        await accept(db, qid)
        entry = (await journal(db))[qid]
        dumped = json.dumps(schemas.ActiveQuestRead(**entry).dict(), ensure_ascii=False, default=str)
        assert "Развилка" in dumped
        for secret in ("Верность", "Выгода", "Амулет продан", "Рассказать старосте"):
            assert secret not in dumped, secret
        assert entry["current_stage"]["reward_currency"] == 0 and entry["current_stage"]["ending_title"] is None

    async def test_current_ending_shows_its_bonus(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db)
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        current_stage = (await journal(db))[qid]["current_stage"]
        assert (current_stage["is_ending"], current_stage["ending_title"], current_stage["reward_exp"]) == (
            True, "Амулет возвращён старосте", 120)
        assert current_stage["reward_items"][0]["item_name"] == "Кольцо"
        schemas.QuestCurrentStageRead(**current_stage)

    async def test_choice_text_belongs_to_the_stage_it_was_given_on(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db)
        _tree, ids, opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "Хочу продать амулет", "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])}]}])
        await decide(db, opts["Хочу продать амулет"])
        entry = (await journal(db))[qid]
        assert [(p["title"], p["choice_text"]) for p in entry["past_stages"]] == [
            ("Находка", None), ("Развилка", "Хочу продать амулет")]
        assert entry["current_stage"]["title"] == "Выгода" and entry["current_stage"]["number"] == 3
        await turn_in(db, qid)
        item = (await crud.get_completed_quests(db, CHAR))["items"][0]
        assert [(s["title"], s["choice_text"]) for s in item["stages"]] == [
            ("Находка", None), ("Развилка", "Хочу продать амулет"), ("Выгода", None)]
        schemas.CompletedQuestPage(**await crud.get_completed_quests(db, CHAR))

    async def test_history_keeps_the_ending_after_the_stage_is_deleted(self, db):
        qid, cq, sids, oids = await _amulet_at_fork(db)
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])
        await turn_in(db, qid)
        await edit(db, qid, stages=stages_payload_of(sids, amulet_stages()[:3]))  # Выгода deleted
        item = (await crud.get_completed_quests(db, CHAR))["items"][0]
        assert item["ending"] == {"stage_id": sids["Выгода"], "title": "Амулет продан скупщику"}
        assert item["rewards"]["currency"] == 190
        assert [s["title"] for s in item["stages"]][-1] == "Выгода"

    async def test_npc_board_and_offers(self, db):
        qid = await create_amulet(db, turn_in_mode="npc", turn_in_npc_id=NPC)
        plain = await create_quest(db, None, [obj("custom", None, description="простая")], title="Простой")
        board = {q["id"]: q for q in await crud.get_available_quests_for_npc(db, NPC, CHAR)}
        assert board[qid]["has_stages"] is True and [o["description"] for o in board[qid]["objectives"]] == [
            "Отбить амулет"]
        assert board[plain]["has_stages"] is False and len(board[plain]["objectives"]) == 1
        cq = await accept(db, qid)
        sids, _ = await staged_ids(db, qid)
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        offer = (await crud.get_npc_turn_in_offers(db, CHAR, NPC))[0]
        assert offer["ready"] is False and offer["missing"] == ["Рассказать старосте: 0/1"]
        assert offer["reward_exp"] == 120 and [i["item_id"] for i in offer["reward_items"]] == [RING]
        schemas.TurnInOffer(**offer)


# ═════════════════════════════════════════════════════════════════════════════════════ notifications

@pytest.mark.real_quest_notify
class TestNotifications:

    async def _messages(self, db, transitions):
        return [(m["kind"], m["message"]) for m in await quest_notify.build_transition_messages(db, transitions)]

    async def test_stage_beats_objective_and_the_last_stage_wins(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Охота"), stage("Засада"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("kill_mob_any", 1), obj("kill_mob_any", 2, count=5),
                                  obj("custom", 3, description="c")], title="Охота")
        await accept(db, qid)
        transitions = await batch(db, [kill(), kill()])
        assert await self._messages(db, transitions) == [("stage", "Задание «Охота»: новый этап — «Засада»")]

    async def test_objective_message_without_a_stage_change(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, description="Первая"), obj("kill_mob_any", 0, count=3),
                                  obj("custom", 1, description="c")], title="Охота")
        await accept(db, qid)
        transitions = await batch(db, [kill()])
        assert await self._messages(db, transitions) == [("objective_done", "Цель выполнена: Первая — «Охота»")]

    async def test_ready_beats_stage_once_and_again_after_a_move_back(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)], [obj("kill_mob_any", 0)],
                                 title="Охота", turn_in_mode="npc", turn_in_npc_id=NPC_B)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        transitions = await batch(db, [kill()])
        assert await self._messages(db, transitions) == [
            ("ready", "Задание «Охота» можно сдать у НПС «Хранитель тропы» (Перекрёсток)")]
        assert await self._messages(db, transitions) == []  # claimed once
        _r, moved = await crud.admin_move_to_stage(db, cq, sids["Бой"])  # done again -> back on the ending
        assert [t["via"] for t in moved] == ["admin", "objectives"]
        assert await self._messages(db, moved) == [
            ("ready", "Задание «Охота» можно сдать у НПС «Хранитель тропы» (Перекрёсток)")]

    async def test_accept_sends_nothing(self, db):
        qid = await create_quest(db, [stage("Готово", True)], [], title="Сразу готово")
        publish = AsyncMock(return_value=None)
        with patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            await main.accept_quest(qid, schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                                    current_user=user())
        publish.assert_not_awaited()

    async def test_edit_and_admin_moves_are_announced(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        _r, moved = await crud.admin_move_to_stage(db, cq, sids["Развилка"])
        assert await self._messages(db, moved) == [
            ("stage", "Задание «Амулет у дороги»: новый этап — «Развилка»")]

    async def test_npc_characters_get_nothing(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("custom", 1, description="c")])
        cq = await accept(db, qid)
        await db.execute(text("UPDATE characters SET is_npc = 1 WHERE id = :c"), {"c": CHAR})
        await db.commit()
        transitions = await batch(db, [kill()])
        assert transitions and await self._messages(db, transitions) == []
        assert await current(db, cq) is not None


# ═════════════════════════════════════════════════════════════════════════════ stageless compatibility

class TestStagelessCompatibility:

    async def test_full_flow_is_unchanged(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any", None, count=2, description="Бой"),
                                            obj("deliver", None, target=HERB, description="Трава"),
                                            obj("collect", None, target=SWORD, description="Меч")],
                                 title="Старый", reward_exp=10)
        _, oids = await staged_ids(db, qid)
        await option(db, 7, qid, title="Кошель", currency=5)
        await option(db, 8, qid, title="Опыт", exp=5)
        cq = await accept(db, qid)
        assert await path(db, cq) == [] and await current(db, cq) is None
        transitions = await batch(db, [kill(), kill(), kill()])
        assert [t.get("kind") for t in transitions] == [None]  # objective rows only, no stage transitions
        assert [d["objective_id"] for d in await crud.get_npc_deliveries(db, CHAR, NPC)] == [oids["Трава"]]
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                               "AND objective_id = :o", c=cq, o=oids["Трава"])
        out = []
        assert await crud.complete_delivery(db, pid, 1, out) is True and out == []
        entry = (await journal(db))[qid]
        assert (entry["has_stages"], entry["at_ending"], entry["current_stage"], entry["past_stages"]) == (
            False, True, None, [])
        assert len(entry["objectives"]) == 3
        assert (await crud.check_quest_completable(db, CHAR, qid))["all_completed"] is False  # no sword
        await bag(db, SWORD, 1)
        net = Network()
        result = await turn_in(db, qid, option_id=8, net=net)
        assert (result["reward_exp"], result["ending"]) == (15, None)
        (take,) = net.takes()
        assert ":s" not in take["operation_key"].split(":", 4)[-1]
        snap = json.loads(await scalar(db, "SELECT reward_snapshot FROM character_quests WHERE id = :c", c=cq))
        assert "ending" not in snap and snap["option"]["id"] == 8
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=cq) is None
        item = (await crud.get_completed_quests(db, CHAR))["items"][0]
        assert (item["ending"], item["stages"]) == (None, [])

    @pytest.mark.real_quest_notify
    async def test_notifications_unchanged(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any", None, description="Бой"),
                                            obj("custom", None, description="Особое")], title="Старый")
        await accept(db, qid)
        transitions = await batch(db, [kill()])
        msgs = await quest_notify.build_transition_messages(db, transitions)
        assert [(m["kind"], m["message"]) for m in msgs] == [("objective_done", "Цель выполнена: Бой — «Старый»")]

    async def test_legacy_rows_without_a_progress_row_for_a_new_objective(self, db):
        """A staged stage with an objective whose progress row is missing (legacy data) never auto-advances."""
        qid = await create_quest(db, [stage("Бой"), stage("Финал", True)],
                                 [obj("kill_mob_any", 0, description="a"), obj("custom", 0, description="b"),
                                  obj("custom", 1, description="c")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await db.execute(text("DELETE FROM character_quest_progress WHERE objective_id = :o"), {"o": oids["b"]})
        await db.commit()
        await batch(db, [kill()])
        assert await current(db, cq) == sids["Бой"]


# ═══════════════════════════════════════════════════════════════════════════════════════════ security

class TestPrivateReads:

    async def test_foreign_character_cannot_read_or_turn_in(self, db):
        qid, cq, sids, _ = await _amulet_at_fork(db)
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])
        stranger = user(6)  # OTHER_USER
        with pytest.raises(HTTPException) as exc:
            await main.get_active_quests(CHAR, session=db, current_user=stranger)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            await main.get_completed_quests(CHAR, page=1, page_size=20, session=db, current_user=stranger)
        assert exc.value.status_code == 403
        with pytest.raises(HTTPException) as exc:
            await main.get_active_quests(CHAR, session=db, current_user=None)
        assert exc.value.status_code in (401, 403)
        status_code, _detail = await refused(turn_in(db, qid, uid=6))
        assert status_code == 403 and await gold(db) == 0
        own = await main.get_active_quests(CHAR, session=db, current_user=user())
        assert own[0]["current_stage"]["title"] == "Выгода"
