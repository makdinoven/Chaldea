"""FEAT-222 task #1 — backend foundation of quest boards: the quest anchor (board location / region), null-giver
safety (journal, history, admin views, notifications), the `board` turn-in mode with its journal fallback, quest
source cross-validation (D1 / D2 / D6 / D11 / D13) and the board admin CRUD (D12 delete detaches quests).

Runs on the FEAT-219 real-aiosqlite fixture (+ the `quest_boards` table). The full QA set is task #5.
"""

import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import models  # noqa: E402
import quest_anchor  # noqa: E402
import quest_notify  # noqa: E402
import reputation_read  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, MOB, NPC, NPC_B, REGION_A, REGION_B, completed, db, event_loop, prereq, quest, scalar,
)

BOARD, BOARD_OFF = 70, 71


async def _boards(db):
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_B, name="Доска старосты", is_active=True))
    db.add(models.QuestBoard(id=BOARD_OFF, location_id=LOC_B, name="Старая доска", is_active=False))
    await db.commit()


async def _board_quest(db, qid, board_id=BOARD, objectives=((1, "kill_mob", MOB, 1, True),), **cols):
    cols.setdefault("turn_in_mode", "board")
    await quest(db, qid, [(qid * 10 + o[0], *o[1:]) for o in objectives], npc_id=None,
                source_type="board", board_id=board_id, customer_text="Жители", **cols)


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


def _payload(**kw):
    data = {"title": "Волки", "objectives": [], "turn_in_mode": "journal"}
    data.update(kw)
    return data


# ═══════════════════════════════════════════════════════════════════════════════ anchor

class TestQuestAnchor:

    async def test_board_quest_anchor_is_the_board_location(self, db):
        await _boards(db)
        assert await quest_anchor.anchor_location_id(db, None, BOARD) == LOC_B
        assert await quest_anchor.anchor_location_id(db, None, BOARD_OFF) == LOC_B  # switched off: still there
        assert await quest_anchor.anchor_region_id(db, None, BOARD) == REGION_B

    async def test_npc_wins_and_orphan_is_none(self, db):
        await _boards(db)
        assert await quest_anchor.anchor_location_id(db, NPC, BOARD) == LOC_A
        assert await quest_anchor.anchor_location_id(db, None, None) is None
        assert await quest_anchor.anchor_location_id(db, None, 999) is None

    @pytest.mark.real_reputation
    async def test_reputation_reward_region_of_a_board_quest(self, db):
        await _boards(db)
        # the character stands in LOC_A (REGION_A); the board is in LOC_B (REGION_B)
        assert await reputation_read.quest_reward_region(db, None, CHAR, board_id=BOARD) == REGION_B
        assert await reputation_read.quest_reward_region(db, None, CHAR, board_id=None) == REGION_A
        assert await reputation_read.quest_reward_region(db, NPC, CHAR) == REGION_A


# ═══════════════════════════════════════════════════════════════════════════════ turn-in resolution

class TestBoardTurnIn:

    async def test_board_mode_and_fallbacks(self, db):
        await _boards(db)
        await _board_quest(db, 1)
        await _board_quest(db, 2, board_id=BOARD_OFF)
        await _board_quest(db, 3, board_id=None)
        await _board_quest(db, 4, turn_in_mode="npc")  # no turn_in_npc_id, no giver -> journal, never int(None)
        quests = (await db.execute(text("SELECT id, turn_in_mode, turn_in_npc_id, npc_id, board_id FROM quests"
                                        " ORDER BY id"))).fetchall()
        turn_ins = await crud.resolve_turn_ins(db, [crud._TurnInRef(*r) for r in quests])
        assert turn_ins[1]["mode"] == "board" and turn_ins[1]["board_name"] == "Доска старосты"
        assert turn_ins[1]["location_id"] == LOC_B and turn_ins[1]["location_name"] == "Перекрёсток"
        for qid in (2, 3, 4):
            assert turn_ins[qid]["mode"] == "journal" and turn_ins[qid]["available"] is False
        assert crud.turn_in_wrong_place_message(turn_ins[1]) == \
            "Сдать это задание можно на доске «Доска старосты» (Перекрёсток)"
        fields = crud.journal_turn_in_fields(turn_ins[1])
        assert fields["turn_in_board_id"] == BOARD and fields["can_turn_in_from_journal"] is False

    async def test_journal_and_history_do_not_raise(self, db):
        await _boards(db)
        await _board_quest(db, 1, fail_conditions=[{"kind": "reputation_tier", "tier": "hated"}])
        await _board_quest(db, 2, active=False)
        await completed(db, 50, 2)
        active = await crud.get_active_quests(db, CHAR)
        row = schemas.ActiveQuestRead(**active[0])
        assert row.npc_id is None and row.source_type == "board"
        assert (row.board_name, row.board_location_id, row.customer_text) == ("Доска старосты", LOC_B, "Жители")
        assert (row.turn_in_mode, row.turn_in_board_name) == ("board", "Доска старосты")
        history = await crud.get_completed_quests(db, CHAR)
        item = schemas.CompletedQuestRead(**history["items"][0])
        assert (item.npc_name, item.board_name, item.source_type) == (None, "Доска старосты", "board")


# ═══════════════════════════════════════════════════════════════════════════════ admin: quests

class TestQuestSourceAdmin:

    async def test_create_board_quest(self, db):
        await _boards(db)
        created = await crud.create_quest(db, _payload(
            source_type="board", board_id=BOARD, npc_id=NPC, customer_text="Орден", customer_npc_id=NPC_B,
            turn_in_mode="board", objectives=[{"description": "Волк", "objective_type": "kill_mob",
                                               "target_id": MOB}]))
        assert (created.npc_id, created.board_id, created.source_type) == (None, BOARD, "board")  # giver forced off
        view = schemas.QuestRead(**await crud.quest_admin_view(db, created))
        assert (view.board_name, view.effective_notice_style, view.warnings) == ("Доска старосты", "wanted", [])
        listed = await crud.quest_admin_list_view(db, await crud.get_quests_admin(db, board_id=BOARD))
        assert [schemas.QuestListItem(**q).board_name for q in listed] == ["Доска старосты"]
        assert await crud.get_quests_admin(db, source="npc") == []

    @pytest.mark.parametrize("payload, message", [
        (dict(source_type="board"), crud.MSG_SOURCE_BOARD_REQUIRED),
        (dict(source_type="board", board_id=999), crud.MSG_SOURCE_BOARD_NOT_FOUND),
        (dict(source_type="board", board_id=BOARD, turn_in_mode="npc"), crud.MSG_TURN_IN_BOARD_NEEDS_NPC),
        (dict(source_type="board", board_id=BOARD, customer_npc_id=CHAR), crud.MSG_CUSTOMER_NPC_NOT_FOUND),
        (dict(source_type="board", board_id=BOARD, objectives=[
            {"description": "Письмо", "objective_type": "deliver", "target_id": 31}]), crud.MSG_DELIVER_NEEDS_TARGET),
        (dict(npc_id=NPC, board_id=BOARD), crud.MSG_SOURCE_NPC_NO_BOARD),
        (dict(npc_id=NPC, customer_text="Жители"), crud.MSG_CUSTOMER_ONLY_BOARD),
        (dict(npc_id=NPC, turn_in_mode="board"), crud.MSG_TURN_IN_BOARD_ONLY_BOARD),
        (dict(), crud.MSG_SOURCE_NPC_REQUIRED),
    ])
    async def test_create_cross_validation(self, db, payload, message):
        await _boards(db)
        assert await _refused(crud.create_quest(db, _payload(**payload))) == (400, message)

    async def test_move_npc_to_board_and_back(self, db):
        await _boards(db)
        await quest(db, 1, [(11, "kill_mob", MOB, 1)], active=True)
        # NPC quest -> board: the giver turn-in (npc mode, no explicit NPC) is refused, journal is fine
        assert (await _refused(crud.update_quest(db, 1, {"source_type": "board", "board_id": BOARD,
                                                         "turn_in_mode": "npc"})))[0] == 400
        moved = await crud.update_quest(db, 1, {"source_type": "board", "board_id": BOARD,
                                                "turn_in_mode": "board"})
        assert (moved.npc_id, moved.board_id, moved.turn_in_mode) == (None, BOARD, "board")
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "active"  # taken row kept
        # back to an NPC with a board turn-in left over -> 400 (D11), with journal -> fine
        assert await _refused(crud.update_quest(db, 1, {"source_type": "npc", "npc_id": NPC})) == \
            (400, crud.MSG_TURN_IN_BOARD_ONLY_BOARD)
        back = await crud.update_quest(db, 1, {"source_type": "npc", "npc_id": NPC_B, "turn_in_mode": "journal"})
        assert (back.npc_id, back.board_id, back.customer_text) == (NPC_B, None, None)

    async def test_admin_warnings_are_none_safe(self, db):
        await _boards(db)
        await _board_quest(db, 1, board_id=BOARD_OFF)
        await _board_quest(db, 2, board_id=None, turn_in_mode="journal")
        await _board_quest(db, 3, turn_in_mode="npc")
        await db.execute(text("INSERT INTO dialogue_trees (id, npc_id, title, is_active) VALUES (1, :n, 'Д', 1)"),
                         {"n": NPC})
        await db.execute(text("INSERT INTO dialogue_nodes (id, tree_id, npc_text, is_root, sort_order, action_type, "
                              "action_data, claim_key) VALUES (1, 1, 'т', 1, 0, 'give_quest', '{\"quest_id\": 3}', "
                              "'k1')"))
        await db.commit()
        quests = await crud.get_quests_admin(db)
        warnings = {q["id"]: q["warnings"] for q in await crud.quest_admin_list_view(db, quests)}
        assert warnings[1] == [crud.WARN_BOARD_INACTIVE_TURN_IN]
        assert warnings[2] == [crud.WARN_BOARD_DELETED]
        assert warnings[3] == [crud.WARN_TURN_IN_NPC_MISSING, crud.WARN_GIVE_QUEST_ON_BOARD]
        assert [q.id for q in await crud.get_quests_admin(db, source="none")] == [2]


# ═══════════════════════════════════════════════════════════════════════════════ admin: boards

class TestBoardAdmin:

    async def test_crud_and_delete_detaches(self, db):
        await _boards(db)
        body = schemas.QuestBoardWrite(name="  Доска стражи ", access_conditions=[
            {"kind": "min_level", "level": 5}, {"kind": "min_level", "level": 5}])
        board = await crud.create_board(db, LOC_A, body.dict())
        view = await crud.board_admin_view(db, board)
        assert (view["name"], view["access_conditions"], view["quests_count"]) == \
            ("Доска стражи", [{"kind": "min_level", "level": 5, "not": False}], 0)
        update = schemas.QuestBoardUpdate(is_active=False, access_conditions=[]).dict(exclude_unset=True)
        board = await crud.update_board(db, board.id, update)
        assert (board.is_active, board.access_conditions) == (False, None)
        await _board_quest(db, 1, board_id=board.id)
        assert [b["id"] for b in await crud.list_location_boards_admin(db, LOC_A)] == [board.id]
        assert await crud.delete_board(db, board.id) == 1
        assert await scalar(db, "SELECT board_id FROM quests WHERE id = 1") is None
        assert await scalar(db, "SELECT source_type FROM quests WHERE id = 1") == "board"
        assert (await _refused(crud.delete_board(db, board.id)))[0] == 404

    async def test_unknown_location_and_condition_refs(self, db):
        await _boards(db)
        assert (await _refused(crud.create_board(db, 999, {"name": "Д"})))[0] == 404
        status, _ = await _refused(crud.create_board(db, LOC_A, schemas.QuestBoardWrite(
            name="Д", access_conditions=[{"kind": "quest_completed", "quest_id": 999}]).dict()))
        assert status == 422


# ═══════════════════════════════════════════════════════════════════════════════ notifications

class TestBoardNotifications:

    async def test_ready_names_the_board(self, db):
        await _boards(db)
        await _board_quest(db, 1)
        with patch.object(crud, "check_quest_completable", AsyncMock(return_value={"all_completed": True})):
            messages = await quest_notify.build_transition_messages(
                db, [{"character_quest_id": 1, "description": "Волк"}])
        assert messages[0]["message"] == "Задание «Квест 1» можно сдать на доске «Доска старосты» (Перекрёсток)"

    async def test_unlock_names_the_board(self, db):
        await _boards(db)
        await quest(db, 1, active=False)
        await completed(db, 50, 1)
        await _board_quest(db, 2, active=False)
        await _board_quest(db, 3, board_id=BOARD_OFF, active=False)
        await prereq(db, 2, 1)
        await prereq(db, 3, 1)
        with patch.object(quest_notify.faction_read, "quest_faction_gates",
                          AsyncMock(return_value=_OpenGates())):
            messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["message"] for m in messages] == \
            ["Доступно новое задание «Квест 2» — на доске «Доска старосты» (Перекрёсток)"]


class _OpenGates:
    def gate(self, *_):
        return type("G", (), {"hidden": False, "reason": None})()
