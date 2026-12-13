"""FEAT-220 task #2 — stage engine + player quest side (backend developer's focused tests).

Real `crud` / route functions on the FEAT-219 aiosqlite harness (`quest219_sqlite`): accept seats the first
stage, events count only the current stage's objectives and spill into the next stage inside one batch, a
fork stops, endings are turned in with base + option + ending bonus in one payout, a branch switch racing the
turn-in is refused (409, nothing paid), journal / history / NPC board / turn-in offers expose stages, and
`quest_notify` sends «новый этап» (ready > stage > objective). Stageless quests keep their old shape.
"""

import json
import os
import sys
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_notify  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, MOB, NPC, RING, START_XP, USER, Network, db, event_loop, gold, option, quest, scalar, status, turn_in,
    xp,
)

Q = 1
S_FIND, S_CHASE, S_FORK, S_LOYAL, S_PROFIT = 51, 52, 53, 54, 55
O_KILLS, O_BOSS, O_TELL = 11, 12, 14


async def _staged_quest(db, qid=Q, **cols):
    """Находка (2 kills) -> Погоня (1 kill of MOB) -> Развилка (fork) -> endings Верность (custom, +120 XP,
    +RING) / Выгода (no objectives, +150 gold). Base reward 40 gold. Not taken yet."""
    cols.setdefault("reward_currency", 40)
    await quest(db, qid, active=False, **cols)
    stages = [
        (S_FIND, 0, "Находка", False, None, 0, 0, None),
        (S_CHASE, 1, "Погоня", False, None, 0, 0, None),
        (S_FORK, 2, "Развилка", False, None, 0, 0, None),
        (S_LOYAL, 3, "Верность", True, "Амулет возвращён старосте", 0, 120, [{"item_id": RING, "quantity": 1}]),
        (S_PROFIT, 4, "Выгода", True, "Амулет продан скупщику", 150, 0, None),
    ]
    for sid, sort, title, ending, ending_title, cur, exp, items in stages:
        db.add(models.QuestStage(id=sid, quest_id=qid, sort_order=sort, title=title, is_ending=ending,
                                 ending_title=ending_title, reward_currency=cur, reward_exp=exp,
                                 reward_items=items))
    for i, (oid, sid, otype, target, count) in enumerate([
            (O_KILLS, S_FIND, "kill_mob_any", None, 2),
            (O_BOSS, S_CHASE, "kill_mob", MOB, 1),
            (O_TELL, S_LOYAL, "custom", None, 1)]):
        db.add(models.QuestObjective(id=oid, quest_id=qid, stage_id=sid, description=f"Цель {oid}",
                                     objective_type=otype, target_id=target, target_count=count, sort_order=i))
    await db.commit()


async def _accept(db, qid=Q):
    return (await crud.accept_quest(db, qid, CHAR)).id


def _kill(target=MOB):
    return {"character_id": CHAR, "event_type": "kill_mob", "target_id": target, "increment": 1, "meta": {}}


async def _batch(db, events):
    transitions = []
    await crud.process_quest_event_batch(db, None, events, transitions)
    return transitions


async def _stage_of(db, cq_id):
    return await scalar(db, "SELECT current_stage_id FROM character_quests WHERE id = :i", i=cq_id)


async def _progress(db, cq_id, oid):
    row = (await db.execute(text(
        "SELECT current_count, is_completed FROM character_quest_progress "
        "WHERE character_quest_id = :c AND objective_id = :o"), {"c": cq_id, "o": oid})).first()
    return (int(row[0]), bool(row[1]))


async def _path(db, cq_id):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT stage_id, via, completed_at IS NOT NULL FROM character_quest_stages "
        "WHERE character_quest_id = :c ORDER BY entered_at, id"), {"c": cq_id})).fetchall()]


async def _journal(db):
    return {q["quest_id"]: q for q in await crud.get_active_quests(db, CHAR)}


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _to_fork(db):
    await _staged_quest(db)
    cq = await _accept(db)
    await _batch(db, [_kill(), _kill(), _kill()])
    return cq


class TestAcceptAndEngine:

    async def test_accept_seats_the_first_stage(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        assert await _stage_of(db, cq) == S_FIND
        assert await _path(db, cq) == [(S_FIND, "start", 0)]
        entry = (await _journal(db))[Q]
        assert (entry["has_stages"], entry["at_ending"], entry["past_stages"]) == (True, False, [])
        assert entry["current_stage"]["id"] == S_FIND and entry["current_stage"]["number"] == 1
        assert entry["current_stage"]["awaiting_choice"] is False
        assert [o["objective_id"] for o in entry["objectives"]] == [O_KILLS]  # future stages hidden

    async def test_events_count_only_the_current_stage(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        await _batch(db, [_kill()])  # also matches O_BOSS (kill_mob of MOB) — but that stage is not current
        assert await _progress(db, cq, O_KILLS) == (1, False)
        assert await _progress(db, cq, O_BOSS) == (0, False)
        assert await _stage_of(db, cq) == S_FIND

    async def test_one_batch_spills_into_the_next_stage_and_stops_on_the_fork(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        transitions = await _batch(db, [_kill(), _kill(), _kill()])
        assert await _progress(db, cq, O_KILLS) == (2, True)
        assert await _progress(db, cq, O_BOSS) == (1, True)  # the third kill went to stage 2
        assert await _stage_of(db, cq) == S_FORK
        assert [(t["stage_id"], t["via"]) for t in transitions if t.get("kind") == "stage"] == [
            (S_CHASE, "objectives"), (S_FORK, "objectives")]
        assert await _path(db, cq) == [(S_FIND, "start", 1), (S_CHASE, "objectives", 1), (S_FORK, "objectives", 0)]
        entry = (await _journal(db))[Q]
        assert entry["current_stage"]["awaiting_choice"] is True and entry["current_stage"]["number"] == 3
        assert [p["title"] for p in entry["past_stages"]] == ["Находка", "Погоня"]
        assert entry["objectives"] == [] and entry["at_ending"] is False
        await _batch(db, [_kill()])  # a fork never auto-advances
        assert await _stage_of(db, cq) == S_FORK

    async def test_auto_progress_route_advances_and_reports_transitions(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        out = []
        await crud.auto_progress_quests(db, CHAR, "kill_mob", 1, MOB, {}, transitions_out=out)
        assert out == []
        rows = await crud.auto_progress_quests(db, CHAR, "kill_mob", 1, MOB, {}, transitions_out=out)
        assert [r["objective_id"] for r in rows] == [O_KILLS]  # the return contract: objective rows only
        assert [t["stage_id"] for t in out] == [S_CHASE] and await _stage_of(db, cq) == S_CHASE

    async def test_internal_single_progress_ignores_other_stages_and_advances(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        assert await crud.update_quest_progress(db, CHAR, Q, O_BOSS, 1) is None
        await crud.update_quest_progress(db, CHAR, Q, O_KILLS, 2)
        assert await _stage_of(db, cq) == S_CHASE

    async def test_custom_tick_on_an_ending_keeps_it_and_makes_it_ready(self, db):
        cq = await _to_fork(db)
        await crud.admin_move_to_stage(db, cq, S_LOYAL)
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = :c "
                               "AND objective_id = :o", c=cq, o=O_TELL)
        out = []
        await crud.set_custom_objective_progress(db, pid, True, out)
        assert out == [] and await _stage_of(db, cq) == S_LOYAL
        check = await crud.check_quest_completable(db, CHAR, Q)
        assert (check["all_completed"], check["at_ending"], check["stage_id"]) == (True, True, S_LOYAL)


class TestCompletion:

    async def test_fork_is_not_turn_in_able(self, db):
        await _to_fork(db)
        assert await _refused(turn_in(db, Q)) == (400, "Задание ещё не завершено: текущий этап «Развилка»")
        assert await status(db, 1) == "active" and await gold(db) == 0

    async def test_ending_pays_base_option_and_bonus_once(self, db):
        cq = await _to_fork(db)
        await option(db, 7, Q, title="Кошель", currency=5)
        await option(db, 8, Q, title="Опыт", exp=10)
        await crud.admin_move_to_stage(db, cq, S_PROFIT)  # an ending without objectives -> ready at once
        result = await turn_in(db, Q, option_id=7)
        assert result["reward_currency"] == 40 + 5 + 150
        assert result["ending"] == {"stage_id": S_PROFIT, "title": "Амулет продан скупщику"}
        assert await gold(db) == 195 and await status(db, cq) == "completed"
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :i", i=cq) == S_PROFIT
        ops = (await db.execute(text("SELECT idempotency_key FROM econ_operations"))).fetchall()
        assert [r[0] for r in ops] == [f"quest_reward:cq:{cq}"]
        raw = await scalar(db, "SELECT reward_snapshot FROM character_quests WHERE id = :i", i=cq)
        snap = json.loads(raw) if isinstance(raw, str) else raw
        assert snap["ending"] == {"stage_id": S_PROFIT, "title": "Амулет продан скупщику"}
        assert snap["currency"] == 195 and snap["option"]["id"] == 7
        assert all(p[2] for p in await _path(db, cq))  # the ending's history row is closed
        assert await _refused(turn_in(db, Q, option_id=7)) == (404, "Активный квест не найден")
        assert await gold(db) == 195

    async def test_ending_bonus_xp_and_items(self, db):
        cq = await _to_fork(db)
        await crud.admin_move_to_stage(db, cq, S_LOYAL)
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                              "WHERE character_quest_id = :c AND objective_id = :o"), {"c": cq, "o": O_TELL})
        await db.commit()
        net = Network()
        result = await turn_in(db, Q, net=net)
        assert result["reward_exp"] == 120 and await xp(db) == START_XP + 120
        assert [(a["item_id"], a["quantity"]) for a in net.adds()] == [(RING, 1)]

    async def test_branch_switch_racing_the_turn_in_is_409_and_pays_nothing(self, db):
        cq = await _to_fork(db)
        await crud.admin_move_to_stage(db, cq, S_PROFIT)
        original = crud.check_quest_completable
        Session = db.info["sessionmaker"]

        async def check_then_switch(session, character_id, quest_id):
            result = await original(session, character_id, quest_id)
            async with Session() as other:  # the other tab picks the other branch meanwhile
                await other.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                                    {"s": S_LOYAL, "c": cq})
                await other.commit()
            return result

        with patch.object(crud, "check_quest_completable", check_then_switch):
            assert await _refused(turn_in(db, Q)) == (409, "Задание изменилось — откройте журнал снова")
        assert await status(db, cq) == "active" and await gold(db) == 0
        assert (await db.execute(text("SELECT COUNT(*) FROM econ_operations"))).scalar() == 0

    async def test_history_shows_the_ending_and_the_path_with_choices(self, db):
        cq = await _to_fork(db)
        await db.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                         {"s": S_PROFIT, "c": cq})
        await db.execute(text("UPDATE character_quest_stages SET completed_at = '2026-12-14 10:00:00' "
                              "WHERE character_quest_id = :c"), {"c": cq})
        await db.execute(text(
            "INSERT INTO character_quest_stages (character_quest_id, stage_id, stage_title, via, choice_text, "
            "npc_id, entered_at) VALUES (:c, :s, 'Выгода', 'dialogue', 'Хочу продать амулет', :n, "
            "'2026-12-14 10:00:01')"), {"c": cq, "s": S_PROFIT, "n": NPC})
        await db.commit()
        await turn_in(db, Q)
        page = await crud.get_completed_quests(db, CHAR)
        item = page["items"][0]
        assert item["ending"] == {"stage_id": S_PROFIT, "title": "Амулет продан скупщику"}
        assert [(s["title"], s["choice_text"]) for s in item["stages"]] == [
            ("Находка", None), ("Погоня", None), ("Развилка", "Хочу продать амулет"), ("Выгода", None)]


class TestReadsAndCompat:

    async def test_stageless_journal_and_history_keep_their_shape(self, db):
        await quest(db, 2, [(21, "custom", None, 1)], reward_currency=10)
        entry = (await _journal(db))[2]
        assert (entry["has_stages"], entry["at_ending"], entry["current_stage"], entry["past_stages"]) == (
            False, True, None, [])
        check = await crud.check_quest_completable(db, CHAR, 2)
        assert (check["all_completed"], check["has_stages"], check["stage_id"]) == (True, False, None)
        result = await turn_in(db, 2)
        assert result["ending"] is None and await gold(db) == 10
        item = (await crud.get_completed_quests(db, CHAR))["items"][0]
        assert (item["ending"], item["stages"]) == (None, [])
        assert crud.collect_take_key(CHAR, 2, "2026-12-14 10:00:00") == f"quest_collect:{CHAR}:2:20261214100000"

    async def test_npc_board_previews_only_the_first_stage(self, db):
        await _staged_quest(db)
        board = {q["id"]: q for q in await crud.get_available_quests_for_npc(db, NPC, CHAR)}
        assert board[Q]["has_stages"] is True
        assert [o["id"] for o in board[Q]["objectives"]] == [O_KILLS]

    async def test_turn_in_offers_are_stage_aware(self, db):
        await _staged_quest(db, turn_in_mode="npc", turn_in_npc_id=NPC)
        cq = await _accept(db)
        await _batch(db, [_kill(), _kill(), _kill()])
        offer = (await crud.get_npc_turn_in_offers(db, CHAR, NPC))[0]
        assert offer["ready"] is False and offer["ending"] is None
        assert offer["missing"] == ["текущий этап «Развилка» ещё не финальный"]
        await crud.admin_move_to_stage(db, cq, S_PROFIT)
        offer = (await crud.get_npc_turn_in_offers(db, CHAR, NPC))[0]
        assert offer["ready"] is True and offer["reward_currency"] == 190
        assert offer["ending"] == {"stage_id": S_PROFIT, "title": "Амулет продан скупщику"}

    async def test_deliveries_only_of_the_current_stage(self, db):
        await quest(db, 3, active=False)
        db.add(models.QuestStage(id=61, quest_id=3, sort_order=0, title="Сбор", is_ending=False))
        db.add(models.QuestStage(id=62, quest_id=3, sort_order=1, title="Финал", is_ending=True))
        db.add(models.QuestObjective(id=31, quest_id=3, stage_id=61, description="Убить", objective_type="kill_mob_any",
                                     target_count=1, sort_order=0))
        db.add(models.QuestObjective(id=32, quest_id=3, stage_id=62, description="Отдать", objective_type="deliver",
                                     target_id=RING, target_count=1, sort_order=1))
        await db.commit()
        await _accept(db, 3)
        assert await crud.get_npc_deliveries(db, CHAR, NPC) == []
        await _batch(db, [_kill()])
        assert [d["objective_id"] for d in await crud.get_npc_deliveries(db, CHAR, NPC)] == [32]


@pytest.mark.real_quest_notify
class TestStageNotifications:

    async def test_new_stage_message_then_ready(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        transitions = await _batch(db, [_kill(), _kill(), _kill()])
        msgs = await quest_notify.build_transition_messages(db, transitions)
        assert [(m["kind"], m["message"], m["user_id"]) for m in msgs] == [
            ("stage", "Задание «Квест 1»: новый этап — «Развилка»", USER)]
        _result, moved = await crud.admin_move_to_stage(db, cq, S_PROFIT)
        msgs = await quest_notify.build_transition_messages(db, moved)
        assert [(m["kind"], m["message"]) for m in msgs] == [("ready", "Задание «Квест 1» можно сдать")]

    async def test_start_transition_is_silent(self, db):
        await _staged_quest(db)
        cq = await _accept(db)
        start = {"kind": "stage", "character_id": CHAR, "character_quest_id": cq, "quest_id": Q,
                 "stage_id": S_FIND, "stage_title": "Находка", "is_ending": False, "via": "start"}
        assert await quest_notify.build_transition_messages(db, [start]) == []
