"""FEAT-244 — a gate that a selected quest chip REQUIRES is inside that chip's minimum, not on top of it.

* pure: `crud.quest_gate_overlap` / `crud.required_symbols_for_post(..., quest_chips)` — chip 500 + its dialogue
  gate 500 -> 500; chip 800 -> 800; + an independent trade gate -> 1200; several chips on one gate (covered once,
  by the largest minimum); other targets of the same intent, counters, skills stay additive; «any target» chips;
* crediting: the `write_chars*` share subtracts the same combined cost (`post_char_counter_share`);
* the publication path (`POST /locations/posts/`): a 500-character hand-in post is accepted and credited, the
  minimum of each objective is still enforced by the engine.
The edit path (FEAT-243) is covered in `test_post_quest_chip_edit.py::TestGateInsideChip`.
"""

import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402

import schemas  # noqa: E402
from tests import test_post_quest_objectives as objectives_suite  # noqa: E402 - its move_and_post driver
from tests.test_post_quest_objectives import (  # noqa: E402,F401 - DDL hooks, data, fixtures
    CHAR, CHAR2, LOC_A, LOC_B, MOB, NPC, _count, _create_post, _no_regions, _quest, _quest_events_of, _rows, db,
    event_loop,
)

NPC2 = 777
HAND_IN, HAND_IN_LONG, SECOND_ON_NPC = 61, 62, 63


def _chip(min_chars, intent=None, target=None, otype="rp_post"):
    return {"objective_type": otype, "min_chars": min_chars, "intent": intent, "intent_target_id": target}


def _budget(gates, chips, extra=0):
    return crud.required_symbols_for_post(gates, sum(c["min_chars"] for c in chips) + extra, chips)


DIALOGUE = {"action_type": "npc_dialogue", "targets": [NPC]}
TRADE = {"action_type": "trade", "targets": [CHAR2]}


class TestPureBudget:

    def test_chip_equal_to_its_gate(self):
        assert _budget([DIALOGUE], [_chip(500, "npc_dialogue", NPC)]) == 500

    def test_chip_larger_than_its_gate(self):
        assert _budget([DIALOGUE], [_chip(800, "npc_dialogue", NPC)]) == 800

    def test_gate_larger_than_the_chip(self):
        assert _budget([DIALOGUE], [_chip(300, "npc_dialogue", NPC)]) == 500

    def test_independent_gate_stays_additive(self):
        assert _budget([DIALOGUE, TRADE], [_chip(800, "npc_dialogue", NPC)]) == 1200

    def test_other_target_of_the_same_intent_stays_additive(self):
        gates = [{"action_type": "npc_dialogue", "targets": [NPC, NPC2]}]
        assert _budget(gates, [_chip(500, "npc_dialogue", NPC)]) == 1000

    def test_two_chips_on_one_gate_cover_it_once(self):
        # the gate is inside the larger chip; the other chip's minimum stays: 800 + 500
        chips = [_chip(500, "npc_dialogue", NPC), _chip(800, "npc_dialogue", NPC)]
        assert _budget([DIALOGUE], chips) == 1300
        assert crud.quest_gate_overlap([DIALOGUE], chips) == 500

    def test_two_chips_on_two_targets(self):
        gates = [{"action_type": "npc_dialogue", "targets": [NPC, NPC2]}]
        chips = [_chip(500, "npc_dialogue", NPC), _chip(500, "npc_dialogue", NPC2)]
        assert _budget(gates, chips) == 1000

    def test_chip_without_intent_and_counters_are_additive(self):
        assert _budget([DIALOGUE], [_chip(500)]) == 1000
        assert _budget([DIALOGUE], [_chip(300, otype="write_posts")]) == 800

    def test_skills_stay_additive(self):
        assert _budget([DIALOGUE], [_chip(500, "npc_dialogue", NPC)], extra=300) == 800

    def test_chip_whose_gate_is_missing_covers_nothing(self):
        assert _budget([TRADE], [_chip(500, "npc_dialogue", NPC)]) == 900
        assert _budget([{"action_type": "npc_dialogue", "targets": [NPC2]}],
                       [_chip(500, "npc_dialogue", NPC)]) == 1000

    def test_any_target_chip(self):
        # one mob's worth (200) is inside the chip; the second mob stays: 300 + 200
        gates = [{"action_type": "combat", "targets": [MOB, NPC]}]
        assert _budget(gates, [_chip(300, "combat", None)]) == 500

    def test_any_target_chip_joins_when_every_target_is_claimed(self):
        gates = [{"action_type": "combat", "targets": [MOB]}]
        chips = [_chip(300, "combat", MOB), _chip(600, "combat", None)]
        assert crud.quest_gate_overlap(gates, chips) == 200
        assert _budget(gates, chips) == 900

    def test_targetless_intent(self):
        gates = [{"action_type": "board", "targets": []}]
        assert _budget(gates, [_chip(500, "board", None)]) == max(500, crud.GATE_SYMBOL_COST["board"])

    def test_old_signature_unchanged(self):
        assert crud.required_symbols_for_post([DIALOGUE], 500) == 1000


class TestCharShare:

    def test_share_subtracts_the_combined_cost(self):
        rows = [_chip(800, "npc_dialogue", NPC) | {"objective_id": 1},
                _chip(300, otype="write_chars") | {"objective_id": 2}]
        assert _budget([DIALOGUE], rows) == 1100
        # 1100 = 800 (chip with its gate inside) + 300 free for the write_chars chip
        assert crud.post_char_counter_share(1100, [DIALOGUE], rows) == 300
        assert crud.post_char_counter_share(1500, [DIALOGUE], rows) == 700


class TestCreatePath:

    @pytest.mark.asyncio
    async def test_hand_in_post_of_500(self, db):
        await _quest(db, 1, "Отдать брёвна", [(HAND_IN, LOC_A, 1, {"min_chars": 500, "intent": "npc_dialogue",
                                                                  "intent_target_id": NPC}, None, False)])
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [HAND_IN], content="ж" * 499, gates=[DIALOGUE])
        assert e.value.status_code == 400 and "минимум 500 символов" in e.value.detail
        result, bg = await _create_post(db, [HAND_IN], content="ж" * 500, gates=[DIALOGUE])
        assert await _rows(db) == [(result["id"], HAND_IN, 1)]
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, HAND_IN) == 1

    @pytest.mark.asyncio
    @patch("crud.validate_character_gate_targets", new_callable=AsyncMock)  # trade target: not this test's subject
    async def test_long_objective_and_independent_trade(self, _targets, db):
        await _quest(db, 2, "Доклад", [(HAND_IN_LONG, LOC_A, 1, {"min_chars": 800, "intent": "npc_dialogue",
                                                                 "intent_target_id": NPC}, None, False)])
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [HAND_IN_LONG], content="ж" * 799, gates=[DIALOGUE])
        assert "минимум 800 символов" in e.value.detail
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [HAND_IN_LONG], content="ж" * 1199, gates=[DIALOGUE, TRADE])
        assert "минимум 1200 символов" in e.value.detail
        _result, bg = await _create_post(db, [HAND_IN_LONG], content="ж" * 1200, gates=[DIALOGUE, TRADE])
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, HAND_IN_LONG) == 1

    @pytest.mark.asyncio
    async def test_two_chips_one_gate_each_minimum_enforced(self, db):
        params = {"intent": "npc_dialogue", "intent_target_id": NPC}
        await _quest(db, 1, "Отдать брёвна", [(HAND_IN, LOC_A, 1, {"min_chars": 500, **params}, None, False)])
        await _quest(db, 3, "Расспросить", [(SECOND_ON_NPC, LOC_A, 1, {"min_chars": 800, **params}, None, False)])
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [HAND_IN, SECOND_ON_NPC], content="ж" * 1299, gates=[DIALOGUE])
        assert "минимум 1300 символов" in e.value.detail
        _result, bg = await _create_post(db, [HAND_IN, SECOND_ON_NPC], content="ж" * 1300, gates=[DIALOGUE])
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, HAND_IN) == 1 and await _count(db, SECOND_ON_NPC) == 1

    @pytest.mark.asyncio
    async def test_engine_still_checks_each_minimum(self, db):
        """The engine credits an rp_post objective only from a post at least its own `min_chars` long."""
        await _quest(db, 2, "Доклад", [(HAND_IN_LONG, LOC_A, 1, {"min_chars": 800, "intent": "npc_dialogue",
                                                                 "intent_target_id": NPC}, None, False)])
        short = crud.post_quest_events(LOC_A, 799, [DIALOGUE], 9001,
                                       [_chip(800, "npc_dialogue", NPC) | {"objective_id": HAND_IN_LONG}])
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in short])
        assert await _count(db, HAND_IN_LONG) == 0


class TestMoveAndPostPath:
    """Reviewer: `move_and_post` applies the same rule (destination objective with its dialogue gate)."""

    @pytest.mark.asyncio
    @patch("crud.validate_character_gate_targets", new_callable=AsyncMock)  # NPC placement: not this test's subject
    async def test_hand_in_on_arrival(self, _targets, db):
        await _quest(db, 1, "Отдать брёвна", [(HAND_IN, LOC_B, 1, {"min_chars": 500, "intent": "npc_dialogue",
                                                                  "intent_target_id": NPC}, None, False)])
        original = schemas.MovementPostRequest

        def with_gate(**kw):
            return original(**kw, gates=[DIALOGUE])

        with patch.object(schemas, "MovementPostRequest", with_gate):
            with pytest.raises(HTTPException) as e:
                await objectives_suite.TestMoveAndPost()._move(db, [HAND_IN], content="ж" * 499)
            assert e.value.status_code == 400 and "минимум 500 символов" in e.value.detail
            result, bg = await objectives_suite.TestMoveAndPost()._move(db, [HAND_IN], content="ж" * 500)
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, HAND_IN) == 1
