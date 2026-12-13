"""FEAT-219 QA task #9 — requirements and chains (§3.1).

* the reusable evaluator `quest_requirements` (every kind met / unmet / not applicable, all-of prerequisites,
  reputation in the quest giver's region, fame, faction-quest wording, text format, caching);
* the NPC quest board: higher-level quests listed locked, `requirements`, `locked_reason` priority
  (faction gate > NPC reputation gate > «Нужно: …»), turn-in fields, reward options, no faction-title leak;
* accept: 403 «Нужно: …» for every unmet kind (also through the dialogue action `give_quest`), the order
  faction -> NPC tier -> requirements, and a taken quest stays taken when a requirement stops being met.
"""

import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import event, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud
import fame_read
import main
import quest_requirements as qr
import reputation_core as rc
import reputation_read
from quest219_sqlite import (  # noqa: F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, REGION_A, REGION_B, RING,
    completed, db, event_loop, option, prereq, quest, status, turn_in,
)


@pytest.fixture()
def fame(monkeypatch):
    """Fame of the character (default 60 = «Знакомое имя»); the seed ladder."""
    state = {"value": 60}

    async def _value(session, character_id):
        return state["value"]

    async def _tiers(session):
        return list(fame_read.DEFAULT_FAME_TIERS)

    monkeypatch.setattr(fame_read, "fame_value", _value)
    monkeypatch.setattr(fame_read, "load_fame_tiers", _tiers)
    return state


@pytest.fixture()
def reputation(monkeypatch):
    """NPC -> location -> region as seeded; reputation value per region (default 0 = «Скиталец»)."""
    values = {REGION_A: 0, REGION_B: 0}
    npc_locations = {NPC: LOC_A, NPC_B: LOC_B}
    regions = {LOC_A: REGION_A, LOC_B: REGION_B}

    async def _npc_gate(session, npc_id):
        return None, npc_locations.get(int(npc_id))

    async def _region(session, location_id):
        return regions.get(location_id)

    async def _value(session, character_id, region_id, *, now=None):
        return values.get(int(region_id), 0)

    monkeypatch.setattr(reputation_read, "npc_gate", _npc_gate)
    monkeypatch.setattr(reputation_read, "location_region", _region)
    monkeypatch.setattr(reputation_read, "effective_value", _value)
    return values


async def _eval(db, requirements, char=CHAR):
    return await qr.evaluate(qr.RequirementContext(db, char), requirements)


def _r(kind, **params):
    return qr.Requirement(kind, params)


# ════════════════════════════════════════════════════════════════════════════════════ evaluator

class TestEvaluatorKinds:

    @pytest.mark.parametrize("level, expected", [
        (1, []),                                            # floor: «уровень 1» is never listed
        (None, []),
        (5, [("min_level", "уровень 5", True)]),
        (10, [("min_level", "уровень 10", True)]),          # the character is level 10
        (11, [("min_level", "уровень 11", False)]),
    ])
    async def test_min_level(self, db, level, expected):
        results = await _eval(db, [_r(qr.REQ_MIN_LEVEL, level=level)])
        assert [(r.kind, r.text, r.met) for r in results] == expected

    async def test_missing_character_counts_as_level_one(self, db):
        results = await _eval(db, [_r(qr.REQ_MIN_LEVEL, level=2)], char=999)
        assert [(r.text, r.met) for r in results] == [("уровень 2", False)]

    async def test_quest_completed_met_and_unmet(self, db):
        await quest(db, 1, active=False, title="Знак Скитальца")
        await quest(db, 2, active=False, title="Ремесло дороги")
        await completed(db, 50, 1)
        results = await _eval(db, [_r(qr.REQ_QUEST_COMPLETED, quest_id=1), _r(qr.REQ_QUEST_COMPLETED, quest_id=2)])
        assert [(r.text, r.met) for r in results] == [("задание «Знак Скитальца»", True),
                                                      ("задание «Ремесло дороги»", False)]

    async def test_only_completed_rows_count(self, db):
        await quest(db, 1, active=False)
        for cq_id, st in ((50, "active"), (51, "abandoned")):
            await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                                  "VALUES (:i, :c, 1, :s)"), {"i": cq_id, "c": CHAR, "s": st})
        await db.commit()
        results = await _eval(db, [_r(qr.REQ_QUEST_COMPLETED, quest_id=1)])
        assert results[0].met is False

    async def test_another_characters_completion_does_not_count(self, db):
        from quest219_sqlite import OTHER_CHAR
        await quest(db, 1, active=False)
        await completed(db, 50, 1, char=OTHER_CHAR)
        assert (await _eval(db, [_r(qr.REQ_QUEST_COMPLETED, quest_id=1)]))[0].met is False

    async def test_faction_prerequisite_is_masked(self, db):
        await quest(db, 1, active=False, title="Тайный обряд Ордена", faction_id=7)
        results = await _eval(db, [_r(qr.REQ_QUEST_COMPLETED, quest_id=1)])
        assert [(r.text, r.met) for r in results] == [("предыдущее задание", False)]

    async def test_deleted_prerequisite_reads_as_previous_quest(self, db):
        results = await _eval(db, [_r(qr.REQ_QUEST_COMPLETED, quest_id=999)])
        assert [(r.text, r.met) for r in results] == [("предыдущее задание", False)]

    @pytest.mark.parametrize("value, met", [(99, False), (100, True), (5000, True)])
    async def test_reputation_tier_in_the_givers_region(self, db, reputation, value, met):
        reputation[REGION_B] = value          # the giver NPC_B stands in region B
        reputation[REGION_A] = 10_000         # another region must not matter
        results = await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier="familiar", npc_id=NPC_B)])
        assert [(r.kind, r.text, r.met) for r in results] == [
            ("reputation_tier", "репутация в крае: Знакомое лицо", met)]

    async def test_reputation_with_an_explicit_region(self, db, reputation):
        reputation[REGION_A] = 300
        results = await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier="trusted", region_id=REGION_A)])
        assert [(r.text, r.met) for r in results] == [("репутация в крае: Свой человек", True)]

    async def test_reputation_not_applicable_without_region_or_with_unknown_tier(self, db, reputation):
        assert await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier="familiar", npc_id=NPC_DEAD)]) == []
        assert await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier="familiar")]) == []
        assert await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier="no_such", npc_id=NPC)]) == []
        assert await _eval(db, [_r(qr.REQ_REPUTATION_TIER, tier=None, npc_id=NPC)]) == []

    @pytest.mark.parametrize("value, code, met, name", [
        (60, "familiar", True, "Знакомое имя"),
        (49, "familiar", False, "Знакомое имя"),
        (60, "known", False, "Известный"),
        (1500, "legend", True, "Легенда"),
    ])
    async def test_fame_tier(self, db, fame, value, code, met, name):
        fame["value"] = value
        results = await _eval(db, [_r(qr.REQ_FAME_TIER, tier=code)])
        assert [(r.kind, r.text, r.met) for r in results] == [("fame_tier", f"слава: {name}", met)]

    async def test_fame_unknown_code_is_open(self, db, fame):
        assert await _eval(db, [_r(qr.REQ_FAME_TIER, tier="emperor")]) == []

    async def test_unknown_kind_is_ignored(self, db):
        # FEAT-220 made `has_item` a real (dialogue) kind — an unknown kind is still ignored
        assert await _eval(db, [qr.Requirement("no_such_kind", {"item_id": 1})]) == []

    def test_requirement_from_dict(self):
        assert qr.requirement_from_dict({"kind": "min_level", "level": 3}) == qr.Requirement("min_level", {"level": 3})
        assert qr.requirement_from_dict({"kind": "nope"}) is None
        assert qr.requirement_from_dict(["min_level"]) is None


class TestLockedReason:

    def test_all_met_is_none(self):
        assert qr.locked_reason([qr.RequirementResult("min_level", "уровень 5", True)]) is None
        assert qr.locked_reason([]) is None

    def test_only_unmet_in_order_with_prefix(self):
        results = [qr.RequirementResult("min_level", "уровень 5", False),
                   qr.RequirementResult("quest_completed", "задание «А»", True),
                   qr.RequirementResult("quest_completed", "задание «Б»", False),
                   qr.RequirementResult("fame_tier", "слава: Известный", False)]
        assert qr.locked_reason(results) == "Нужно: уровень 5; задание «Б»; слава: Известный"

    async def test_quest_adapter_order_and_all_of(self, db, fame, reputation):
        await quest(db, 1, active=False, title="Первый")
        await quest(db, 2, active=False, title="Второй")
        await quest(db, 3, active=False, min_level=20, min_reputation_tier="familiar", min_fame_tier="known")
        await prereq(db, 3, 1, 2)
        await completed(db, 50, 1)
        results = (await crud.quest_requirement_results(db, CHAR, [await crud.get_quest_by_id(db, 3)]))[3]
        assert [(r.kind, r.met) for r in results] == [
            ("min_level", False), ("quest_completed", True), ("quest_completed", False),
            ("reputation_tier", False), ("fame_tier", False)]
        assert qr.locked_reason(results) == (
            "Нужно: уровень 20; задание «Второй»; репутация в крае: Знакомое лицо; слава: Известный")


class TestEvaluatorCaching:

    async def test_one_read_per_kind_for_a_whole_list(self, db, fame):
        for qid in (1, 2, 3):
            await quest(db, qid, active=False, title=f"Звено {qid}")
        for qid in (11, 12, 13):
            await quest(db, qid, active=False, min_level=5, min_fame_tier="known")
        await prereq(db, 11, 1)
        await prereq(db, 12, 2)
        await prereq(db, 13, 3)
        quests = [await crud.get_quest_by_id(db, q) for q in (11, 12, 13)]
        statements = []

        def _record(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db.bind.sync_engine
        event.listen(engine, "before_cursor_execute", _record)
        try:
            ctx = qr.RequirementContext(db, CHAR)
            await crud.quest_requirement_results(db, CHAR, quests, ctx)
        finally:
            event.remove(engine, "before_cursor_execute", _record)
        assert sum("SELECT level FROM characters" in s for s in statements) == 1
        assert sum("status = 'completed'" in s and "character_quests" in s for s in statements) == 1

    async def test_prerequisite_titles_read_once_for_a_whole_list(self, db):
        """§3.1: one NPC list = one title read for every prerequisite of every quest (fixed in review)."""
        for qid in (1, 2, 3):
            await quest(db, qid, active=False)
        for qid, req in ((11, 1), (12, 2), (13, 3)):
            await quest(db, qid, active=False)
            await prereq(db, qid, req)
        quests = [await crud.get_quest_by_id(db, q) for q in (11, 12, 13)]
        statements = []

        def _record(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db.bind.sync_engine
        event.listen(engine, "before_cursor_execute", _record)
        try:
            await crud.quest_requirement_results(db, CHAR, quests)
        finally:
            event.remove(engine, "before_cursor_execute", _record)
        assert sum("SELECT id, title, faction_id FROM quests" in s for s in statements) == 1


# ═══════════════════════════════════════════════════════════════════════════════════ NPC board

def _by_id(board):
    return {q["id"]: q for q in board}


class TestNpcBoard:

    async def test_higher_level_quest_is_listed_locked(self, db):
        await quest(db, 1, active=False, min_level=15)
        await quest(db, 2, active=False, min_level=10)
        board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert set(board) == {1, 2}
        assert board[1]["player_status"] == "available"
        assert board[1]["locked_reason"] == "Нужно: уровень 15"
        assert board[1]["requirements"] == [{"kind": "min_level", "text": "уровень 15", "met": False}]
        assert board[2]["locked_reason"] is None
        assert board[2]["requirements"] == [{"kind": "min_level", "text": "уровень 10", "met": True}]

    async def test_chain_lock_opens_after_the_previous_quest(self, db):
        await quest(db, 1, active=False, title="Знак Скитальца", npc_id=NPC_B)
        await quest(db, 2, active=False)
        await prereq(db, 2, 1)
        board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert board[2]["locked_reason"] == "Нужно: задание «Знак Скитальца»"
        await completed(db, 50, 1)
        board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert board[2]["locked_reason"] is None
        assert board[2]["requirements"] == [
            {"kind": "quest_completed", "text": "задание «Знак Скитальца»", "met": True}]

    async def test_faction_prerequisite_title_never_leaks(self, db):
        await quest(db, 1, active=False, title="Тайный обряд Ордена", faction_id=7, npc_id=NPC_B)
        await quest(db, 2, active=False)
        await prereq(db, 2, 1)
        board = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert board[0]["locked_reason"] == "Нужно: предыдущее задание"
        assert "Тайный обряд" not in json.dumps(board, ensure_ascii=False, default=str)

    async def test_locked_reason_priority_faction_then_npc_gate_then_requirements(self, db):
        await quest(db, 1, active=False, min_level=50, faction_id=7)
        await quest(db, 2, active=False, min_level=50)
        faction = MagicMock()
        faction.gate.side_effect = lambda fid, rank: SimpleNamespace(
            hidden=False, reason="Только для членов фракции «Орден»" if fid else None)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=faction)), \
                patch.object(crud.reputation_read, "npc_gate_failure",
                             AsyncMock(return_value="Нужна репутация: Знакомое лицо")):
            board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert board[1]["locked_reason"] == "Только для членов фракции «Орден»"
        assert board[2]["locked_reason"] == "Нужна репутация: Знакомое лицо"
        # the requirement list is still there for the UI
        assert board[2]["requirements"] == [{"kind": "min_level", "text": "уровень 50", "met": False}]

    async def test_hidden_faction_quest_is_not_listed(self, db):
        await quest(db, 1, active=False, faction_id=7)
        faction = MagicMock()
        faction.gate.return_value = SimpleNamespace(hidden=True, reason=None)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=faction)):
            assert await crud.get_available_quests_for_npc(db, NPC, CHAR) == []

    async def test_active_and_completed_quests_carry_no_lock(self, db):
        await quest(db, 1, [(11, "custom", None, 1, False)], min_level=50)      # taken earlier, level raised
        await quest(db, 2, active=False, min_level=50)
        await completed(db, 60, 2)
        board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert (board[1]["player_status"], board[1]["locked_reason"]) == ("active", None)
        assert (board[2]["player_status"], board[2]["locked_reason"]) == ("completed", None)

    async def test_turn_in_fields_and_reward_options(self, db):
        await quest(db, 1, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        await quest(db, 2, active=False, turn_in_mode="npc")                     # NULL = the giver
        await quest(db, 3, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_DEAD)   # falls back
        await quest(db, 4, active=False)
        await option(db, 7, 4, title="Кошель", currency=120)
        await option(db, 8, 4, title="Кольцо", items=[{"item_id": RING, "quantity": 1}], sort=1)
        board = _by_id(await crud.get_available_quests_for_npc(db, NPC, CHAR))
        assert (board[1]["turn_in_mode"], board[1]["turn_in_npc_id"], board[1]["turn_in_npc_name"]) == \
            ("npc", NPC_B, "Хранитель тропы")
        assert (board[2]["turn_in_mode"], board[2]["turn_in_npc_id"]) == ("npc", NPC)
        assert (board[3]["turn_in_mode"], board[3]["turn_in_npc_id"]) == ("journal", None)
        assert (board[4]["turn_in_mode"], board[4]["reward_options"][0]["title"]) == ("journal", "Кошель")
        assert board[4]["reward_options"][1]["reward_items"] == [
            {"item_id": RING, "quantity": 1, "item_name": "Кольцо", "item_image": "ring.png"}]

    async def test_inactive_quest_not_listed(self, db):
        await quest(db, 1, active=False, is_active=False)
        assert await crud.get_available_quests_for_npc(db, NPC, CHAR) == []


# ═════════════════════════════════════════════════════════════════════════════════════════ accept

async def _accept(db, qid, char=CHAR):
    return await crud.accept_quest(db, qid, char)


class TestAccept:

    async def test_level_failure_is_403_with_the_new_text(self, db):
        await quest(db, 1, active=False, min_level=15)
        with pytest.raises(HTTPException) as exc:
            await _accept(db, 1)
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужно: уровень 15")

    async def test_prerequisite_failure_then_success(self, db):
        await quest(db, 1, active=False, title="Знак Скитальца")
        await quest(db, 2, [(21, "custom", None, 1, False)], active=False)
        await prereq(db, 2, 1)
        with pytest.raises(HTTPException) as exc:
            await _accept(db, 2)
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужно: задание «Знак Скитальца»")
        await completed(db, 50, 1)
        cq = await _accept(db, 2)
        assert await status(db, cq.id) == "active"

    async def test_all_unmet_kinds_listed_in_one_403(self, db, fame, reputation):
        await quest(db, 1, active=False, title="Первый")
        await quest(db, 2, active=False, min_level=20, min_reputation_tier="familiar", min_fame_tier="known")
        await prereq(db, 2, 1)
        with pytest.raises(HTTPException) as exc:
            await _accept(db, 2)
        assert exc.value.status_code == 403
        assert exc.value.detail == ("Нужно: уровень 20; задание «Первый»; репутация в крае: Знакомое лицо; "
                                    "слава: Известный")

    async def test_fame_only(self, db, fame):
        await quest(db, 1, active=False, min_fame_tier="known")
        with pytest.raises(HTTPException) as exc:
            await _accept(db, 1)
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужно: слава: Известный")
        fame["value"] = 200
        assert (await _accept(db, 1)).id

    async def test_reputation_only(self, db, reputation):
        await quest(db, 1, active=False, min_reputation_tier="familiar")
        with pytest.raises(HTTPException) as exc:
            await _accept(db, 1)
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужно: репутация в крае: Знакомое лицо")
        reputation[REGION_A] = 100
        assert (await _accept(db, 1)).id

    async def test_npc_tier_gate_comes_before_requirements(self, db):
        await quest(db, 1, active=False, min_level=50)
        with patch.object(crud.reputation_read, "npc_gate_failure",
                          AsyncMock(return_value="Нужна репутация: Свой человек")):
            with pytest.raises(HTTPException) as exc:
                await _accept(db, 1)
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужна репутация: Свой человек")

    async def test_hidden_faction_quest_is_404_before_requirements(self, db):
        await quest(db, 1, active=False, min_level=50, faction_id=7)
        faction = MagicMock()
        faction.gate.return_value = SimpleNamespace(hidden=True, reason=None)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=faction)):
            with pytest.raises(HTTPException) as exc:
                await _accept(db, 1)
        assert exc.value.status_code == 404

    async def test_refused_accept_creates_no_rows(self, db):
        await quest(db, 1, [(11, "custom", None, 1, False)], active=False, min_level=50)
        with pytest.raises(HTTPException):
            await _accept(db, 1)
        assert (await db.execute(text("SELECT COUNT(*) FROM character_quests"))).scalar() == 0
        assert (await db.execute(text("SELECT COUNT(*) FROM character_quest_progress"))).scalar() == 0

    async def test_dialogue_give_quest_uses_the_same_requirements(self, db):
        await quest(db, 1, active=False, min_level=15)
        with pytest.raises(HTTPException) as exc:
            await main._action_give_quest(db, CHAR, NPC, {"quest_id": 1})
        assert (exc.value.status_code, exc.value.detail) == (403, "Нужно: уровень 15")

    async def test_taken_quest_stays_taken_when_a_requirement_drops(self, db, fame):
        await quest(db, 1, [(11, "custom", None, 1, False)], active=False, min_fame_tier="familiar")
        cq = await _accept(db, 1)
        fame["value"] = 0                                   # the requirement stops being met
        await db.execute(text("UPDATE quests SET min_level = 50 WHERE id = 1"))
        await db.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await db.commit()
        journal = await crud.get_active_quests(db, CHAR)
        assert [q["quest_id"] for q in journal] == [1]
        result = await turn_in(db, 1)
        assert result["success"] is True
        assert await status(db, cq.id) == "completed"
