"""FEAT-222 task #2 — the player flow of quest boards: the targetless «Изучить доску» intent (D7), board access
(D4), the board views (`_quest_cards` + notice / customer, D3 / D14), the place rules of accept (D8 / D9, solo and
party leader) and of the turn-in at a board, `boards` in the location page details.

Runs on the FEAT-219 real-aiosqlite fixture (+ `quest_boards`, `action_gates`, a richer `mob_templates`). The full
QA set is task #5.
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import faction_read  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, MOB, NPC, OTHER_CHAR, OTHER_USER, Network, db, event_loop, quest, route_patches, scalar,
    user,
)

BOARD, BOARD_2, BOARD_FAR, BOARD_OFF = 70, 72, 73, 71
WOLF = 4  # = MOB, the fixture's mob template


async def _world(db):
    """Boards: two switched-on ones in LOC_A (where CHAR stands), one in LOC_B, one switched off in LOC_A;
    the `action_gates` table; `mob_templates` with the poster columns."""
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    await conn.run_sync(models.ActionGate.__table__.create)
    await db.execute(text("DROP TABLE mob_templates"))
    await db.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, tier TEXT)"))
    await db.execute(text("INSERT INTO mob_templates VALUES (:m, 'Матёрый волк', 'wolf.png', 'elite')"), {"m": WOLF})
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", description="Объявления",
                             is_active=True, sort_order=0))
    db.add(models.QuestBoard(id=BOARD_2, location_id=LOC_A, name="Доска стражи", is_active=True, sort_order=1))
    db.add(models.QuestBoard(id=BOARD_FAR, location_id=LOC_B, name="Дальняя доска", is_active=True))
    db.add(models.QuestBoard(id=BOARD_OFF, location_id=LOC_A, name="Старая доска", is_active=False))
    await db.commit()


async def _gate(db, char=CHAR, location=LOC_A, action="board", target=None):
    db.add(models.ActionGate(character_id=char, location_id=location, action_type=action, target_ref=target,
                             status="open"))
    await db.commit()


async def _board_quest(db, qid, board_id=BOARD, objectives=((1, "kill_mob", WOLF, 1, True),), active=False,
                       **cols):
    cols.setdefault("turn_in_mode", "board")
    await quest(db, qid, [(qid * 10 + o[0], *o[1:]) for o in objectives], npc_id=None, active=active,
                source_type="board", board_id=board_id, **cols)


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _accept(db, qid, board_id=None, char=CHAR, uid=None):
    return await main.accept_quest(
        quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char, board_id=board_id), session=db,
        current_user=user(uid) if uid else user())


async def _complete(db, qid, *, board_id=None, gate=True):
    patches = route_patches(Network(), gate)
    for p in patches:
        p.start()
    try:
        return await main.complete_quest(
            quest_id=qid, body=schemas.QuestCompleteRequest(character_id=CHAR, board_id=board_id),
            request=MagicMock(), session=db, current_user=user())
    finally:
        for p in reversed(patches):
            p.stop()


# ═══════════════════════════════════════════════════════════════════════════════ intent «Изучить доску»

class TestBoardIntent:

    def test_targetless_gate_shape_and_cost(self):
        gates = crud.normalize_gates("regular", [], [{"action_type": "board", "targets": [5, 6]}])
        assert gates == [{"action_type": "board", "targets": []}]  # sent targets are dropped
        crud.validate_gate_shape(gates)  # no «выберите цель»
        assert crud.required_symbols_for_gates(gates) == 500
        assert crud.normalize_gates("board", [9], []) == [{"action_type": "board", "targets": []}]

    def test_post_length_499_refused_500_ok(self):
        gates = crud.normalize_gates("regular", [], [{"action_type": "board", "targets": []}])
        with pytest.raises(HTTPException) as exc:
            main._validate_intent_post(499, gates)
        assert exc.value.status_code == 400 and "500" in exc.value.detail
        main._validate_intent_post(500, gates)

    def test_targeted_intents_still_need_a_target(self):
        with pytest.raises(HTTPException) as exc:
            crud.validate_gate_shape([{"action_type": "npc_dialogue", "targets": []}])
        assert exc.value.detail == "Для диалога с НПС выберите цель в посте"

    async def test_one_open_gate_without_target(self, db):
        await _world(db)
        gates = crud.normalize_gates("regular", [], [{"action_type": "board", "targets": [1]}])
        assert await crud.create_action_gates(db, CHAR, LOC_A, None, gates) == 1
        rows = (await db.execute(text("SELECT action_type, target_ref, status FROM action_gates"))).fetchall()
        assert [tuple(r) for r in rows] == [("board", None, "open")]
        assert await crud.board_gate_open(db, CHAR, LOC_A) is True
        assert await crud.board_gate_open(db, CHAR, LOC_B) is False
        assert (await crud.open_gates_detail(db, CHAR, LOC_A)) == {"board": [None]}
        await crud.expire_action_gates(db, CHAR, LOC_A)  # leaving the location closes the boards
        assert await crud.board_gate_open(db, CHAR, LOC_A) is False

    def test_rp_post_objective_board_intent(self):
        assert schemas.validate_objective_params("rp_post", {"intent": "board"}) == \
            {"min_chars": 300, "intent": "board"}
        with pytest.raises(ValueError):
            schemas.validate_objective_params("rp_post", {"intent": "board", "intent_target_id": 3})

    async def test_moderation_queue_names_the_whole_location(self, db):
        items = [{"location_id": LOC_A, "gates": [{"action_type": "board", "targets": []}]}]
        await crud._resolve_gate_targets(db, items)
        assert items[0]["targets_resolved"] == {"board": [
            {"id": None, "name": crud.GATE_TARGETLESS_NAME, "state": crud.GATE_TARGETLESS_STATE}]}


# ═══════════════════════════════════════════════════════════════════════════════ board views

class TestBoardViews:

    async def test_notes_closed_without_the_gate(self, db):
        await _world(db)
        await _board_quest(db, 1)
        view = await crud.get_board_quests(db, BOARD, CHAR)
        assert (view["gate_open"], view["quests"], view["board"]["notes_count"]) == (False, [], 1)
        assert (view["location_id"], view["location_name"]) == (LOC_A, "Застава")

    async def test_cards_with_the_gate(self, db):
        await _world(db)
        await _board_quest(db, 1, customer_text="Староста", time_limit_minutes=60, is_party=True)
        await _board_quest(db, 2, objectives=((1, "visit_location", LOC_B, 1, True),), notice_style="seal",
                           customer_npc_id=NPC)
        await _board_quest(db, 3, board_id=BOARD_2)  # another board of the location
        await _gate(db)
        view = await crud.get_board_quests(db, BOARD, CHAR)
        assert view["gate_open"] is True and [q["id"] for q in view["quests"]] == [1, 2]
        wanted, sealed = view["quests"]
        assert wanted["notice"] == {"style": "wanted", "style_is_default": True, "seal_color": None,
                                    "wanted": {"mob_id": WOLF, "name": "Матёрый волк", "avatar": "wolf.png",
                                               "tier": "elite"}}
        assert wanted["customer"] == {"text": "Староста", "npc_id": None, "npc_name": None}
        assert (wanted["source_type"], wanted["board_id"], wanted["is_party"], wanted["time_limit_minutes"]) == \
            ("board", BOARD, True, 60)
        assert (wanted["turn_in_mode"], wanted["turn_in_board_id"], wanted["turn_in_location_name"]) == \
            ("board", BOARD, "Застава")
        assert sealed["notice"] == {"style": "seal", "style_is_default": False, "seal_color": "red", "wanted": None}
        assert sealed["customer"] == {"text": "Наставник", "npc_id": NPC, "npc_name": "Наставник"}
        assert wanted["player_status"] == "available"

    async def test_board_card_is_the_npc_card_plus_board_keys(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await quest(db, 2, [(21, "kill_mob", WOLF, 1)], active=False)  # an NPC quest of NPC
        await _gate(db)
        board_card = (await crud.get_board_quests(db, BOARD, CHAR))["quests"][0]
        npc_card = (await crud.get_available_quests_for_npc(db, NPC, CHAR))[0]
        assert set(npc_card) <= set(board_card)
        assert set(board_card) - set(npc_card) == {
            "source_type", "board_id", "customer", "notice", "turn_in_board_id", "turn_in_board_name",
            "turn_in_location_id", "turn_in_location_name"}
        assert "notice" not in npc_card and "customer" not in npc_card  # the NPC list keeps its shape

    async def test_board_quests_never_reach_npc_lists(self, db):
        await _world(db)
        await _board_quest(db, 1)
        assert await crud.get_available_quests_for_npc(db, NPC, CHAR) == []

    async def test_locked_board_hides_notes(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "min_level", "level": 50}]', "b": BOARD})
        await db.commit()
        await _board_quest(db, 1)
        await _gate(db)
        view = await crud.get_board_quests(db, BOARD, CHAR)
        assert view["board"]["locked"] is True and view["board"]["locked_reason"] == "Нужно: уровень 50"
        assert view["board"]["requirements"] == [{"kind": "min_level", "text": "уровень 50", "met": False}]
        assert view["quests"] == [] and view["board"]["notes_count"] == 1

    async def test_secret_faction_board_says_only_closed(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET faction_id = 3 WHERE id = :b"), {"b": BOARD})
        await db.commit()
        hidden = SimpleNamespace(gate=lambda f, r: faction_read.HIDDEN_GATE if f else faction_read.OPEN_GATE)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=hidden)):
            boards = (await crud.get_location_boards(db, LOC_A, CHAR))["boards"]
        assert boards[0]["locked"] is True and boards[0]["locked_reason"] == "Закрыто"
        assert boards[1]["locked"] is False

    async def test_location_list(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)  # taken, ready (objective done), turned in at BOARD
        await _board_quest(db, 2)
        await _board_quest(db, 3, board_id=BOARD_2, is_active=False)  # switched-off quest: no note
        listing = await crud.get_location_boards(db, LOC_A, CHAR)
        assert listing["gate_open"] is False
        assert [(b["id"], b["notes_count"], b["ready_turn_ins"]) for b in listing["boards"]] == \
            [(BOARD, 2, 1), (BOARD_2, 0, 0)]  # the switched-off board is not listed
        assert listing["boards"][0]["description"] == "Объявления"
        assert (await _refused(crud.get_location_boards(db, 999, CHAR)))[0] == 404

    async def test_unknown_or_switched_off_board_404(self, db):
        await _world(db)
        for board_id in (BOARD_OFF, 999):
            assert await _refused(crud.get_board_quests(db, board_id, CHAR)) == (404, "Доска не найдена")

    async def test_turn_in_offers(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        await _board_quest(db, 2, active=True, objectives=((1, "kill_mob", WOLF, 3, False),))
        await _board_quest(db, 3, active=True, turn_in_mode="journal")
        offers = (await crud.get_board_turn_in_offers(db, CHAR, [BOARD])).get(BOARD, [])
        assert [(o["quest_id"], o["ready"], o["board_id"], o["board_name"]) for o in offers] == \
            [(1, True, BOARD, "Доска старосты"), (2, False, BOARD, "Доска старосты")]
        assert [schemas.TurnInOffer(**o).board_id for o in offers] == [BOARD, BOARD]
        await db.execute(text("UPDATE quest_boards SET is_active = 0 WHERE id = :b"), {"b": BOARD})
        await db.commit()
        assert await crud.get_board_turn_in_offers(db, CHAR, [BOARD]) == {}  # journal fallback

    async def test_client_details_boards(self, db):
        await _world(db)
        assert await crud.client_location_boards(db, LOC_A) == [
            {"id": BOARD, "name": "Доска старосты", "description": "Объявления"},
            {"id": BOARD_2, "name": "Доска стражи", "description": None}]
        assert await crud.client_location_boards(db, 999) == []


# ═══════════════════════════════════════════════════════════════════════════════ accept

class TestAcceptAtBoard:

    async def test_accept_with_everything(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _gate(db)
        result = await _accept(db, 1, BOARD)
        assert result["detail"] == "Квест принят" and result["party"] is None
        assert await scalar(db, "SELECT status FROM character_quests WHERE quest_id = 1") == "active"

    async def test_refusals(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _board_quest(db, 2, board_id=BOARD_FAR)
        await _board_quest(db, 3, board_id=None)  # orphaned (board deleted)
        await _board_quest(db, 4, board_id=BOARD_OFF)
        await quest(db, 5, [(51, "kill_mob", WOLF, 1)], active=False)  # an NPC quest
        assert await _refused(_accept(db, 1)) == (409, "Это задание берут на доске «Доска старосты» (Застава)")
        assert (await _refused(_accept(db, 1, BOARD_2)))[0] == 409
        assert await _refused(_accept(db, 1, BOARD)) == (403, main.MSG_BOARD_GATE)  # no post
        assert await _refused(_accept(db, 2, BOARD_FAR)) == (403, main.MSG_BOARD_NOT_HERE)  # another location
        assert await _refused(_accept(db, 3, BOARD)) == (404, "Квест не найден или неактивен")
        assert await _refused(_accept(db, 4, BOARD_OFF)) == (404, "Квест не найден или неактивен")
        assert await _refused(_accept(db, 5, BOARD)) == (409, "Это задание выдаёт житель")
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_gate_of_another_location_does_not_count(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _gate(db, location=LOC_B)
        await _gate(db, action="npc_dialogue", target=NPC)
        assert await _refused(_accept(db, 1, BOARD)) == (403, main.MSG_BOARD_GATE)

    async def test_board_access_checked_on_accept(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "min_level", "level": 50}]', "b": BOARD})
        await db.commit()
        await _board_quest(db, 1)
        await _gate(db)
        assert await _refused(_accept(db, 1, BOARD)) == (403, "Нужно: уровень 50")

    async def test_npc_quest_accept_unchanged(self, db):
        await _world(db)
        await quest(db, 5, [(51, "kill_mob", WOLF, 1)], active=False)
        assert (await _accept(db, 5))["detail"] == "Квест принят"  # no board, no gate, as before

    async def _party(self, db, leader=CHAR, member=OTHER_CHAR):
        await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"),
                         {"l": leader})
        await db.execute(text(
            "INSERT INTO party_members (party_id, character_id, user_id, is_leader, status) VALUES "
            "(1, :l, 0, 1, 'accepted'), (1, :m, 0, 0, 'accepted')"), {"l": leader, "m": member})
        await db.commit()

    async def test_party_leader_takes_at_the_board(self, db):
        await _world(db)
        await self._party(db)
        await _board_quest(db, 1, is_party=True)
        await _gate(db)  # only the leader wrote the post; the member gets the quest anyway
        result = await _accept(db, 1, BOARD)
        assert sorted(p["character_id"] for p in result["party"]["participants"]) == [CHAR, OTHER_CHAR]

    async def test_party_member_cannot_take(self, db):
        await _world(db)
        await self._party(db)
        await _board_quest(db, 1, is_party=True)
        await _gate(db, char=OTHER_CHAR)
        status, detail = await _refused(_accept(db, 1, BOARD, char=OTHER_CHAR, uid=OTHER_USER))
        assert (status, detail) == (403, crud.MSG_PARTY_NOT_LEADER)


# ═══════════════════════════════════════════════════════════════════════════════ turn-in at a board

class TestTurnInAtBoard:

    async def test_at_the_board(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        await _complete(db, 1, board_id=BOARD)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_elsewhere_or_without_the_post(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        assert await _refused(_complete(db, 1)) == \
            (409, "Сдать это задание можно на доске «Доска старосты» (Застава)")
        assert (await _refused(_complete(db, 1, board_id=BOARD_2)))[0] == 409
        assert await _refused(_complete(db, 1, board_id=BOARD, gate=False)) == (403, main.MSG_BOARD_GATE)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "active"

    async def test_not_standing_there(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, board_id=BOARD_FAR)
        assert await _refused(_complete(db, 1, board_id=BOARD_FAR)) == (403, main.MSG_BOARD_NOT_HERE)

    async def test_board_gone_turns_in_from_the_journal(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, board_id=BOARD_OFF)
        await _complete(db, 1, gate=False)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"
