"""FEAT-221 task #2 — time limits and failure: deadline at accept, overdue = inactive on every path, the lazy
refresh (expiry + fail conditions), the turn-in reservation, retake cooldown / final failure (accept + NPC
board), abandon semantics, the `quest_fail` dialogue effect, the admin fail route, «Проваленные», the sweep.

Real aiosqlite harness (`quest219_sqlite` / `stage220_helpers`); only the network and the notifications are
patched. Party-specific behaviour is task #3.
"""

import os
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import quest_stages  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, MOB, NPC, NPC_B, OTHER_CHAR, Network, bag, completed, db, event_loop, scalar, status, turn_in,
    user,
)
from stage220_helpers import (  # noqa: E402
    amulet_objectives, amulet_stages, batch, choose, cond, create_quest, create_tree, get_dialogue, kill, obj,
    refused, staged_ids, texts,
)


def _past(minutes=1):
    return crud._utcnow() - timedelta(minutes=minutes)


async def _timed(db, limit=5, objectives=None, **kw):
    return await create_quest(db, None, objectives or [obj("kill_mob_any", count=2, description="Убить")],
                              time_limit_minutes=limit, **kw)


async def _expire(db, cq_id, minutes=1):
    await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                     {"d": _past(minutes), "c": cq_id})
    await db.commit()


async def _row(db, cq_id):
    return tuple((await db.execute(text(
        "SELECT status, fail_reason, fail_text FROM character_quests WHERE id = :c"), {"c": cq_id})).first())


def _route_patches(stack, notify=None):
    notify = notify or AsyncMock(return_value=None)
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_failures", notify))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    return notify


async def _journal_route(db, notify=None):
    with ExitStack() as stack:
        notify = _route_patches(stack, notify)
        return await main.get_active_quests(character_id=CHAR, session=db, current_user=user())


async def _board_route(db, npc=NPC):
    with ExitStack() as stack:
        _route_patches(stack)
        return {q["id"]: q for q in await main.get_npc_quests(npc, character_id=CHAR, session=db,
                                                               current_user=user())}


async def _accept_route(db, qid, notify=None):
    with ExitStack() as stack:
        _route_patches(stack, notify)
        return await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=CHAR),
                                       session=db, current_user=user())


async def _abandon_route(db, qid):
    with ExitStack() as stack:
        _route_patches(stack)
        return await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=CHAR),
                                        session=db, current_user=user())


# ------------------------------------------------------------------------------------------------- deadline

class TestDeadline:
    async def test_deadline_fixed_at_accept_only_for_timed_quests(self, db):
        timed = await _timed(db, limit=90)
        plain = await create_quest(db, None, [obj("kill_mob_any")], title="Без срока")
        before = crud._utcnow()
        cq = (await crud.accept_quest(db, timed, CHAR)).id
        deadline = crud._as_datetime(await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=cq))
        assert before + timedelta(minutes=89) < deadline <= crud._utcnow() + timedelta(minutes=90)
        cq2 = (await crud.accept_quest(db, plain, CHAR)).id
        assert await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=cq2) is None

    async def test_event_after_the_deadline_does_not_count(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await batch(db, [kill()])
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        assert await scalar(db, "SELECT current_count FROM character_quest_progress WHERE character_quest_id = :c",
                            c=cq) == 1
        await _expire(db, cq)
        await batch(db, [kill()])  # not failed formally yet — still never progresses
        assert await crud.update_quest_progress(db, CHAR, qid, oid) is None
        assert await scalar(db, "SELECT current_count FROM character_quest_progress WHERE character_quest_id = :c",
                            c=cq) == 1
        assert await status(db, cq) == "active"
        assert await crud.check_quest_completable(db, CHAR, qid) is None

    async def test_overdue_row_takes_no_stage_move(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), time_limit_minutes=5)
        stages, _objs = await staged_ids(db, qid)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        assert not await quest_stages.enter_stage(db, cq, stages["Находка"], stages["Выгода"], "admin")
        assert await quest_stages.advance_stages(db, [cq]) == []

    async def test_journal_read_fails_the_overdue_quest_and_notifies_once(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        notify = AsyncMock(return_value=None)
        assert await _journal_route(db, notify) == []
        assert await _row(db, cq) == ("failed", "timeout", "Время вышло")
        assert [f["character_quest_id"] for f in notify.await_args.args[0]] == [cq]
        notify.reset_mock()
        await _journal_route(db, notify)
        notify.assert_not_awaited()

    async def test_journal_fields(self, db):
        qid = await _timed(db, limit=60, fail_conditions=[cond("npc_dead", npc_id=NPC_B)])
        plain = await create_quest(db, None, [obj("kill_mob_any")], title="Без срока")
        await crud.accept_quest(db, qid, CHAR)
        await crud.accept_quest(db, plain, CHAR)
        journal = {q["quest_id"]: q for q in await _journal_route(db)}
        timed = journal[qid]
        assert timed["deadline_at"].tzinfo == timezone.utc
        assert 3500 < timed["seconds_left"] <= 3600 and timed["time_limit_minutes"] == 60
        assert timed["fail_conditions"] == [{"kind": "npc_dead", "text": "погиб «Хранитель тропы»"}]
        assert timed["party"] is None
        untimed = journal[plain]
        assert (untimed["deadline_at"], untimed["seconds_left"], untimed["fail_conditions"]) == (None, None, [])
        schemas.ActiveQuestRead(**timed)  # the response model accepts it

    async def test_overdue_delivery_and_turn_in_offers_are_hidden(self, db):
        qid = await create_quest(db, None, [obj("deliver", target=HERB, count=1, description="Отнести траву")],
                                 time_limit_minutes=5, turn_in_mode="npc")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert len(await crud.get_npc_deliveries(db, CHAR, NPC)) == 1
        assert len(await crud.get_npc_turn_in_offers(db, CHAR, NPC)) == 1
        await _expire(db, cq)
        assert await crud.get_npc_deliveries(db, CHAR, NPC) == []
        assert await crud.get_npc_turn_in_offers(db, CHAR, NPC) == []


# ----------------------------------------------------------------------------------------------- turn-in

class TestTurnInReservation:
    async def test_turn_in_after_the_deadline_is_409_and_takes_nothing(self, db):
        qid = await _timed(db, objectives=[obj("collect", target=HERB, count=2, description="Трава")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await bag(db, HERB, 2)
        await _expire(db, cq)
        net = Network()
        with patch.object(main.quest_notify, "notify_failures", AsyncMock(return_value=None)):
            code, detail = await refused(turn_in(db, qid, net=net))
        assert (code, detail) == (409, "Время на задание вышло")
        assert net.takes() == [] and await status(db, cq) == "failed"
        # a second try (the row is failed now) — the same answer, still nothing taken
        assert await refused(turn_in(db, qid, net=net)) == (409, "Время на задание вышло")
        assert net.takes() == []

    async def test_turn_in_reserved_before_the_deadline_finishes_after_it(self, db):
        qid = await _timed(db, objectives=[obj("collect", target=HERB, count=2, description="Трава")],
                           reward_currency=30)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await bag(db, HERB, 2)
        assert await crud.reserve_turn_in(db, cq)  # a turn-in started in time ...
        await _expire(db, cq)                       # ... and the deadline passed meanwhile
        assert await quest_failure.expire_due(db, now=crud._utcnow()) == []  # the sweep skips it
        net = Network()
        result = await turn_in(db, qid, net=net)
        assert result["success"] and await status(db, cq) == "completed"
        assert len(net.takes()) == 1

    async def test_reservation_refused_after_the_deadline(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        assert not await crud.reserve_turn_in(db, cq)
        assert await scalar(db, "SELECT turn_in_started_at FROM character_quests WHERE id = :c", c=cq) is None

    async def test_untimed_turn_in_is_not_reserved(self, db):
        qid = await create_quest(db, None, [obj("custom", description="Особое")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                              "WHERE character_quest_id = :c"), {"c": cq})
        await db.commit()
        assert (await turn_in(db, qid))["success"]
        assert await scalar(db, "SELECT turn_in_started_at FROM character_quests WHERE id = :c", c=cq) is None


# --------------------------------------------------------------------------------------- cooldown / final

class TestRetake:
    async def test_cooldown_blocks_accept_and_shows_on_the_board(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        board = await _board_route(db)  # the board read fails it
        assert await status(db, cq) == "failed"
        assert board[qid]["player_status"] == "cooldown"
        assert board[qid]["available_again_at"].tzinfo == timezone.utc
        code, detail = await refused(crud.accept_quest(db, qid, CHAR))
        assert code == 400 and detail.startswith("Задание можно взять снова после ") and detail.endswith("(МСК)")
        # the cooldown is over -> available again
        await db.execute(text("UPDATE character_quests SET failed_at = :t WHERE id = :c"),
                         {"t": _past(31), "c": cq})
        await db.commit()
        assert (await _board_route(db))[qid]["player_status"] == "available"
        assert (await crud.accept_quest(db, qid, CHAR)).id != cq

    async def test_final_failure_closes_the_quest(self, db):
        qid = await _timed(db, fail_is_final=True)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        notify = AsyncMock(return_value=None)
        code, detail = await refused(_accept_route(db, qid, notify))
        assert (code, detail) == (400, "Задание провалено — взять его снова нельзя")
        assert [f["character_quest_id"] for f in notify.await_args.args[0]] == [cq]  # the refresh inside accept
        assert (await _board_route(db))[qid]["player_status"] == "failed_final"

    async def test_no_cooldown_means_retake_right_away(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        assert (await _accept_route(db, qid))["character_quest_id"] != cq

    async def test_party_drop_never_penalises(self, db):
        qid = await _timed(db, fail_is_final=True)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await quest_failure.fail_rows(db, [cq], quest_failure.REASON_PARTY_LEFT, quest_failure.TEXT_PARTY_LEFT)
        await db.commit()
        assert (await crud.accept_quest(db, qid, CHAR)).id != cq

    async def test_failure_is_not_a_completion(self, db):
        first = await _timed(db, title="Первое")
        second = await create_quest(db, None, [obj("kill_mob_any")], title="Второе")
        await db.execute(text("INSERT INTO quest_prerequisites (quest_id, required_quest_id) VALUES (:a, :b)"),
                         {"a": second, "b": first})
        await db.commit()
        cq = (await crud.accept_quest(db, first, CHAR)).id
        await _expire(db, cq)
        board = await _board_route(db)
        assert board[second]["locked_reason"] == "Нужно: задание «Первое»"


# -------------------------------------------------------------------------------------------- abandon

class TestAbandon:
    async def test_abandoning_a_timed_quest_is_a_failure_with_cooldown(self, db):
        qid = await _timed(db, retry_cooldown_minutes=10)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await _abandon_route(db, qid) == {"detail": "Задание провалено (вы отказались)", "failed": True}
        assert await _row(db, cq) == ("failed", "abandoned", "Вы отказались от задания")
        assert (await refused(crud.accept_quest(db, qid, CHAR)))[0] == 400

    async def test_abandoning_a_plain_quest_is_unchanged(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await _abandon_route(db, qid) == {"detail": "Квест отменён", "failed": False}
        assert await status(db, cq) == "abandoned"

    async def test_abandoning_a_quest_with_stage_fail_conditions_fails_it(self, db):
        stages = amulet_stages()
        stages[1]["fail_conditions"] = [cond("jailed")]
        qid = await create_quest(db, stages, amulet_objectives())
        await crud.accept_quest(db, qid, CHAR)
        assert (await _abandon_route(db, qid))["failed"] is True

    async def test_abandoning_an_overdue_quest_reports_the_timeout(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        assert await _abandon_route(db, qid) == {"detail": "Время на задание вышло", "failed": True}
        assert await _row(db, cq) == ("failed", "timeout", "Время вышло")


# ------------------------------------------------------------------------------------- fail conditions

class TestFailConditions:
    async def _take(self, db, conditions, **kw):
        qid = await create_quest(db, None, [obj("kill_mob_any", count=3)], fail_conditions=conditions, **kw)
        return qid, (await crud.accept_quest(db, qid, CHAR)).id

    async def _refresh(self, db):
        return await quest_failure.refresh_character(db, CHAR)

    async def test_npc_dead(self, db):
        qid, cq = await self._take(db, [cond("npc_dead", npc_id=NPC_B)])
        assert await self._refresh(db) == []
        await db.execute(text("UPDATE characters SET npc_status = 'dead' WHERE id = :n"), {"n": NPC_B})
        await db.commit()
        failures = await self._refresh(db)
        assert [f["character_quest_id"] for f in failures] == [cq]
        assert await _row(db, cq) == ("failed", "condition", "Провал: погиб «Хранитель тропы»")

    async def test_deleted_npc_never_fails(self, db):
        qid, cq = await self._take(db, [cond("npc_dead", npc_id=NPC_B)])
        await db.execute(text("DELETE FROM characters WHERE id = :n"), {"n": NPC_B})
        await db.commit()
        assert await self._refresh(db) == [] and await status(db, cq) == "active"

    async def test_jailed(self, db):
        qid, cq = await self._take(db, [cond("jailed")])
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow() + timedelta(hours=1), "c": CHAR})
        await db.commit()
        await self._refresh(db)
        assert await _row(db, cq) == ("failed", "condition", "Провал: вы попали в тюрьму")

    async def test_item_lost(self, db):
        await bag(db, HERB, 1)
        qid, cq = await self._take(db, [cond("has_item", True, item_id=HERB)])
        assert await self._refresh(db) == []
        await db.execute(text("DELETE FROM character_inventory WHERE character_id = :c"), {"c": CHAR})
        await db.commit()
        await self._refresh(db)
        assert await _row(db, cq) == ("failed", "condition", "Провал: нет предмета «Трава»")

    async def test_rival_quest_completed(self, db):
        rival = await create_quest(db, None, [obj("kill_mob_any")], title="Соперник")
        qid, cq = await self._take(db, [cond("quest_completed", quest_id=rival)])
        await completed(db, 900, rival)
        await self._refresh(db)
        assert await _row(db, cq) == ("failed", "condition", "Провал: задание «Соперник» выполнено")

    async def test_rival_ending_reached(self, db):
        rival = await create_quest(db, amulet_stages(), amulet_objectives(), title="Соперник")
        stages, _ = await staged_ids(db, rival)
        qid, cq = await self._take(db, [cond("quest_ending", quest_id=rival, stage_id=stages["Выгода"])])
        await completed(db, 900, rival)
        await db.execute(text("UPDATE character_quests SET ending_stage_id = :s WHERE id = 900"),
                         {"s": stages["Верность"]})
        await db.commit()
        assert await self._refresh(db) == []  # another ending — not met
        await db.execute(text("UPDATE character_quests SET ending_stage_id = :s WHERE id = 900"),
                         {"s": stages["Выгода"]})
        await db.commit()
        await self._refresh(db)
        assert (await _row(db, cq))[:2] == ("failed", "condition")

    async def test_stage_conditions_apply_only_on_their_stage(self, db):
        stages = amulet_stages()
        stages[1]["fail_conditions"] = [cond("jailed")]  # only on «Развилка»
        qid = await create_quest(db, stages, amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow() + timedelta(hours=1), "c": CHAR})
        await db.commit()
        assert await self._refresh(db) == []  # still on «Находка»
        journal = {q["quest_id"]: q for q in await crud.get_active_quests(db, CHAR)}
        assert journal[qid]["fail_conditions"] == []
        await batch(db, [kill(), kill()])  # -> «Развилка»
        await self._refresh(db)
        assert await status(db, cq) == "failed"

    async def test_turn_in_with_a_met_condition_is_409(self, db):
        qid = await create_quest(db, None, [obj("custom", description="Особое")],
                                 fail_conditions=[cond("npc_dead", npc_id=NPC_B)], reward_currency=10)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                              "WHERE character_quest_id = :c"), {"c": cq})
        await db.execute(text("UPDATE characters SET npc_status = 'dead' WHERE id = :n"), {"n": NPC_B})
        await db.commit()
        with patch.object(main.quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert await refused(turn_in(db, qid)) == (409, "Задание провалено: погиб «Хранитель тропы»")
        assert await status(db, cq) == "failed"

    async def test_board_shows_quest_level_conditions(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")],
                                 time_limit_minutes=120, retry_cooldown_minutes=15)
        item = (await _board_route(db))[qid]
        assert item["fail_conditions"] == [{"kind": "jailed", "text": "вы попали в тюрьму"}]
        assert (item["time_limit_minutes"], item["retry_cooldown_minutes"], item["fail_is_final"],
                item["is_party"]) == (120, 15, False, False)


# ------------------------------------------------------------------------------------- dialogue effect

def _fail_effect(quest_id, text_=None, frm=()):
    data = {"type": "quest_fail", "quest_id": quest_id}
    if text_:
        data["fail_text"] = text_
    if frm:
        data["from_stage_ids"] = list(frm)
    return data


class TestDialogueFail:
    async def _tree(self, db, effect):
        return await create_tree(db, [
            {"npc_text": "Отдашь письмо?", "is_root": True, "sort_order": 0, "options": [
                {"text": "Оставить письмо себе", "next_node_id": None, "sort_order": 0, "quest_effect": effect},
                {"text": "Пока", "next_node_id": None, "sort_order": 1}]},
        ])

    async def test_quest_fail_option(self, db):
        qid = await _timed(db, limit=60, retry_cooldown_minutes=5)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await self._tree(db, _fail_effect(qid, "Вы утаили письмо"))
        assert "Оставить письмо себе" in texts(await get_dialogue(db))
        notify = AsyncMock(return_value=None)
        with patch.object(main.quest_notify, "notify_failures", notify):
            node = await choose(db, root, options["Оставить письмо себе"])
        update = node["quest_update"]
        assert update["failed"] is True and update["message"].endswith("провалено: Вы утаили письмо")
        assert await _row(db, cq) == ("failed", "dialogue", "Вы утаили письмо")
        assert [f["character_quest_id"] for f in notify.await_args.args[0]] == [cq]
        assert "Оставить письмо себе" not in texts(await get_dialogue(db))  # hidden now
        assert await refused(choose(db, root, options["Оставить письмо себе"])) == (409, "Задание не взято")

    async def test_default_text_and_from_stages(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives())
        stages, _ = await staged_ids(db, qid)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await self._tree(db, _fail_effect(qid, frm=[stages["Развилка"]]))
        assert "Оставить письмо себе" not in texts(await get_dialogue(db))  # still on «Находка»
        await batch(db, [kill(), kill()])
        assert "Оставить письмо себе" in texts(await get_dialogue(db))
        with patch.object(main.quest_notify, "notify_failures", AsyncMock(return_value=None)):
            await choose(db, root, options["Оставить письмо себе"])
        assert await _row(db, cq) == ("failed", "dialogue", "Провалено в разговоре с «Наставник»")


# ------------------------------------------------------------------------------- admin / history / sweep

class TestAdminHistorySweep:
    async def test_admin_fail(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        notify = AsyncMock(return_value=None)
        with patch.object(main.quest_notify, "notify_failures", notify):
            out = await main.fail_quest_holder_admin(cq, schemas.AdminQuestFailRequest(reason="  Нарушение  "),
                                                     session=db, admin=user(role="admin"))
            assert out == {"failed_character_quest_ids": [cq]}
            assert await _row(db, cq) == ("failed", "admin", "Нарушение")
            assert await refused(main.fail_quest_holder_admin(
                cq, schemas.AdminQuestFailRequest(), session=db, admin=user(role="admin"))) == \
                (404, "Активное задание не найдено")
        notify.assert_awaited_once()

    async def test_admin_fail_default_text_and_scope_validation(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await crud.admin_fail_character_quest(db, cq, None, "character")
        assert await _row(db, cq) == ("failed", "admin", "Провалено администрацией")
        with pytest.raises(Exception):
            schemas.AdminQuestFailRequest(scope="everyone")
        with pytest.raises(Exception):
            schemas.AdminQuestFailRequest(reason="x" * 256)

    async def test_failed_history(self, db):
        qid = await _timed(db, retry_cooldown_minutes=60, title="Гонец")
        final = await _timed(db, fail_is_final=True, title="Последний шанс")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        cq2 = (await crud.accept_quest(db, final, CHAR)).id
        await _expire(db, cq)
        await crud.admin_fail_character_quest(db, cq2, "Нельзя", "party")
        with ExitStack() as stack:
            _route_patches(stack)
            page = await main.get_failed_quests(character_id=CHAR, page=1, page_size=20, session=db,
                                                current_user=user())
        schemas.FailedQuestPage(**page)
        assert page["total"] == 2
        by_quest = {i["quest_id"]: i for i in page["items"]}
        assert (by_quest[qid]["fail_reason"], by_quest[qid]["fail_text"], by_quest[qid]["final"]) == \
            ("timeout", "Время вышло", False)
        assert by_quest[qid]["available_again_at"] is not None and by_quest[qid]["party"] is False
        assert (by_quest[final]["final"], by_quest[final]["available_again_at"]) == (True, None)
        empty = await crud.get_failed_quests(db, OTHER_CHAR)
        assert (empty["total"], empty["items"]) == (0, [])

    async def test_sweep_once_expires_and_checks_conditions(self, db):
        timed = await _timed(db)
        doomed = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("npc_dead", npc_id=NPC_B)],
                                    title="Обречённое")
        safe = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")], title="Целое")
        cq1 = (await crud.accept_quest(db, timed, CHAR)).id
        cq2 = (await crud.accept_quest(db, doomed, CHAR)).id
        cq3 = (await crud.accept_quest(db, safe, CHAR)).id
        await _expire(db, cq1)
        await db.execute(text("UPDATE characters SET npc_status = 'dead' WHERE id = :n"), {"n": NPC_B})
        await db.commit()
        notify = AsyncMock(return_value=None)
        with patch.object(quest_notify, "notify_failures", notify):
            failures = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert sorted(f["character_quest_id"] for f in failures) == [cq1, cq2]
        assert notify.await_count == 2  # one per step
        assert [await status(db, c) for c in (cq1, cq2, cq3)] == ["failed", "failed", "active"]
        assert await scalar(db, "SELECT fail_checked_at FROM character_quests WHERE id = :c", c=cq3) is not None
        with patch.object(quest_notify, "notify_failures", notify):
            assert await quest_failure.sweep_once(db.info["sessionmaker"]) == []

    async def test_sweep_disabled_under_pytest(self):
        assert quest_failure.sweep_enabled() is False


class TestNotificationText:
    async def test_failure_message_with_retake_rule(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30, title="Гонец")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        failures = await quest_failure.refresh_character(db, CHAR)
        messages = await quest_notify.build_failure_messages(db, failures)
        assert len(messages) == 1 and messages[0]["kind"] == "failed"
        assert messages[0]["message"].startswith("Задание «Гонец» провалено: Время вышло. Взять снова можно после ")

    async def test_final_and_condition_text(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")],
                                 fail_is_final=True, title="Клятва")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow() + timedelta(hours=1), "c": CHAR})
        await db.commit()
        failures = await quest_failure.refresh_character(db, CHAR)
        messages = await quest_notify.build_failure_messages(db, failures)
        assert messages[0]["message"] == "Задание «Клятва» провалено: вы попали в тюрьму. Задание закрыто навсегда."
