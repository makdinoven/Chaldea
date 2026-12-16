"""FEAT-237 stage 1b — the post counters go through the composer chips (strict mode).

`write_posts`, `write_post_in_location`, `write_chars`, `write_chars_in_location` advance ONLY when the author
selected the objective as a chip in the post:
* eligibility: offered next to rp_post (same scope), the location-bound ones only in their location
  (move_and_post: the destination);
* budget: each counter chip reserves 300 -> max(300, Σgates + Σrp_min_chars + 300 × counter chips), 400 below;
* credit: write_posts* +1; write_chars* share the free characters (floor, evenly);
* events: one per selected objective (`rpc:{post}:{objective}`), a replay is skipped; no chip — no event;
* party: the selected counter mirrors to the run, an unselected one never.
Reuses the aiosqlite fixture of `test_post_quest_objectives`.
"""

import os
import sys
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402

from tests.test_post_quest_objectives import (  # noqa: E402,F401 - fixtures
    CHAR, CHAR2, LOC_A, LOC_B, MOB, NPC, _count, _create_post, _no_regions, _quest_events_of,
    _rows, db, event_loop,
)
from tests.test_post_quest_objectives import TestMoveAndPost as _StageOneMove  # noqa: E402 - its _move helper

# objectives
POSTS, POSTS_HERE, CHARS, CHARS_HERE, POSTS_THERE, CHARS_THERE, RP, POSTS2, CHARS2 = (
    31, 32, 33, 34, 35, 36, 37, 38, 39)


async def _quest(db, qid, title, objectives, character_id=CHAR, cq_id=None, run_id=None, add_quest=True):
    """objectives = [(oid, type, target_location, count, params)]"""
    if add_quest:
        db.add(models.Quest(id=qid, npc_id=NPC, title=title, description="", quest_type="standard",
                            min_level=1, reward_currency=0, reward_exp=0, is_active=True, turn_in_mode="journal"))
        for i, (oid, otype, target, count, params) in enumerate(objectives):
            db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Цель {oid}", objective_type=otype,
                                         target_id=target, target_count=count, sort_order=i, params=params))
        await db.flush()
    cq_id = cq_id or qid
    db.add(models.CharacterQuest(id=cq_id, character_id=character_id, quest_id=qid, status="active",
                                 party_run_id=run_id))
    for oid, *_rest in objectives:
        db.add(models.CharacterQuestProgress(character_quest_id=cq_id, objective_id=oid, current_count=0,
                                             is_completed=False))
    await db.commit()


async def _counters(db):
    """Quests: posts anywhere, posts here (A), posts there (B), chars anywhere, chars here (A), chars there (B)."""
    await _quest(db, 1, "А. Посты", [(POSTS, "write_posts", None, 5, None)])
    await _quest(db, 2, "Б. Посты на реке", [(POSTS_HERE, "write_post_in_location", LOC_A, 5, None)])
    await _quest(db, 3, "В. Посты на броде", [(POSTS_THERE, "write_post_in_location", LOC_B, 5, None)])
    await _quest(db, 4, "Г. Символы", [(CHARS, "write_chars", None, 50000, None)])
    await _quest(db, 5, "Д. Символы на реке", [(CHARS_HERE, "write_chars_in_location", LOC_A, 50000, None)])
    await _quest(db, 6, "Е. Символы на броде", [(CHARS_THERE, "write_chars_in_location", LOC_B, 50000, None)])


async def _apply(db, events):
    return await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])


async def _all(db, ids):
    return {i: await _count(db, i) for i in ids}


ALL = (POSTS, POSTS_HERE, POSTS_THERE, CHARS, CHARS_HERE, CHARS_THERE)


# ------------------------------------------------------------------------------------------------ pure

class TestPure:

    def test_no_selection_no_events(self):
        assert main._post_quest_events(LOC_A, 5000, [], 9, []) == []
        assert main._post_quest_events(LOC_A, 5000, [], 9, None) == []

    def test_counter_events_shape(self):
        sel = [{"objective_id": POSTS, "objective_type": "write_posts", "min_chars": 300},
               {"objective_id": POSTS_HERE, "objective_type": "write_post_in_location", "min_chars": 300},
               {"objective_id": CHARS, "objective_type": "write_chars", "min_chars": 300},
               {"objective_id": CHARS_HERE, "objective_type": "write_chars_in_location", "min_chars": 300}]
        events = main._post_quest_events(LOC_A, 1600, [], 9, sel)
        assert [(e["event_type"], e.get("target_id"), e["increment"], e["source_key"],
                 e["meta"]["quest_objective_ids"]) for e in events] == [
            ("write_posts", None, 1, f"rpc:9:{POSTS}", [POSTS]),
            ("write_post_in_location", LOC_A, 1, f"rpc:9:{POSTS_HERE}", [POSTS_HERE]),
            ("write_chars", None, 500, f"rpc:9:{CHARS}", [CHARS]),          # (1600 - 2×300) / 2
            ("write_chars_in_location", LOC_A, 500, f"rpc:9:{CHARS_HERE}", [CHARS_HERE]),
        ]

    @pytest.mark.parametrize("chars, gates, rp_min, n_posts, n_chars, share", [
        (1000, [], 0, 0, 1, 1000),
        (1000, [], 0, 0, 2, 500),
        (1001, [], 0, 0, 2, 500),                                            # floor
        (2000, [{"action_type": "combat", "targets": [MOB]}], 1000, 1, 1, 500),  # 2000-200-1000-300
        (900, [], 0, 2, 1, 300),
        (5000, [], 0, 1, 0, 0),                                              # no char chips
    ])
    def test_char_share(self, chars, gates, rp_min, n_posts, n_chars, share):
        sel = ([{"objective_id": 1, "objective_type": "rp_post", "min_chars": rp_min}] if rp_min else [])
        sel += [{"objective_id": 10 + i, "objective_type": "write_posts", "min_chars": 300} for i in range(n_posts)]
        sel += [{"objective_id": 20 + i, "objective_type": "write_chars", "min_chars": 300} for i in range(n_chars)]
        assert crud.post_char_counter_share(chars, gates, sel) == share

    def test_option_schema_has_type(self):
        opt = schemas.PostQuestOption(objective_id=1, character_quest_id=1, quest_id=1, quest_title="т",
                                      min_chars=300, current_count=0, target_count=1, objective_type="write_chars")
        assert opt.objective_type == "write_chars"
        assert schemas.PostQuestOption(objective_id=1, character_quest_id=1, quest_id=1, quest_title="т",
                                       min_chars=300, current_count=0, target_count=1).objective_type == "rp_post"


# ------------------------------------------------------------------------------------------------ engine

class TestEngine:

    @pytest.mark.asyncio
    async def test_unselected_counter_events_advance_nothing(self, db):
        await _counters(db)
        await crud.process_quest_event_batch(db, None, [
            {"character_id": CHAR, "event_type": "write_posts"},
            {"character_id": CHAR, "event_type": "write_post_in_location", "target_id": LOC_A},
            {"character_id": CHAR, "event_type": "write_chars", "increment": 900},
            {"character_id": CHAR, "event_type": "write_chars_in_location", "increment": 900, "target_id": LOC_A},
            {"character_id": CHAR, "event_type": "write_posts", "meta": {"quest_objective_ids": [999]}},
        ])
        assert set((await _all(db, ALL)).values()) == {0}

    @pytest.mark.asyncio
    async def test_selected_counter_advances_alone(self, db):
        await _counters(db)
        await crud.process_quest_event_batch(db, None, [
            {"character_id": CHAR, "event_type": "write_chars", "increment": 700,
             "meta": {"quest_objective_ids": [CHARS]}}])
        assert await _all(db, ALL) == {POSTS: 0, POSTS_HERE: 0, POSTS_THERE: 0, CHARS: 700, CHARS_HERE: 0,
                                       CHARS_THERE: 0}

    @pytest.mark.asyncio
    async def test_selected_but_other_location_does_not_count(self, db):
        await _counters(db)
        await crud.process_quest_event_batch(db, None, [
            {"character_id": CHAR, "event_type": "write_post_in_location", "target_id": LOC_A,
             "meta": {"quest_objective_ids": [POSTS_THERE]}}])
        assert await _count(db, POSTS_THERE) == 0

    @pytest.mark.asyncio
    async def test_party_mirror_only_selected(self, db, monkeypatch):
        monkeypatch.setattr(crud.quest_party, "sync_run", AsyncMock(return_value=[]))
        objectives = [(POSTS, "write_posts", None, 5, None), (CHARS, "write_chars", None, 5000, None)]
        await _quest(db, 1, "Отрядная летопись", objectives, character_id=CHAR, cq_id=1, run_id=1)
        await _quest(db, 1, "Отрядная летопись", objectives, character_id=CHAR2, cq_id=2, run_id=1,
                     add_quest=False)
        sel = [{"objective_id": POSTS, "objective_type": "write_posts", "min_chars": 300}]
        await _apply(db, main._post_quest_events(LOC_A, 1000, [], 41, sel))
        assert await _count(db, POSTS, 1) == 1 and await _count(db, POSTS, 2) == 1
        assert await _count(db, CHARS, 1) == 0 and await _count(db, CHARS, 2) == 0
        # the other member's post without chips mirrors nothing
        await crud.process_quest_event_batch(db, None, [
            {"character_id": CHAR2, "event_type": "write_posts"},
            {"character_id": CHAR2, "event_type": "write_chars", "increment": 800}])
        assert await _count(db, POSTS, 1) == 1 and await _count(db, CHARS, 2) == 0


# ------------------------------------------------------------------------------------------------ eligibility

class TestEligibility:

    @pytest.mark.asyncio
    async def test_counters_offered_with_location_filter(self, db):
        await _counters(db)
        await _quest(db, 7, "Ж. Ролевое", [(RP, "rp_post", LOC_A, 1, {"min_chars": 800})])
        here = await crud.eligible_post_quest_objectives(db, CHAR, LOC_A)
        assert [r["objective_id"] for r in here] == [POSTS, POSTS_HERE, CHARS, CHARS_HERE, RP]
        assert {r["objective_id"]: r["min_chars"] for r in here} == {
            POSTS: 300, POSTS_HERE: 300, CHARS: 300, CHARS_HERE: 300, RP: 800}
        assert [r["objective_type"] for r in here] == [
            "write_posts", "write_post_in_location", "write_chars", "write_chars_in_location", "rp_post"]
        assert all(r["intent"] is None for r in here[:4])
        there = await crud.eligible_post_quest_objectives(db, CHAR, LOC_B)
        assert [r["objective_id"] for r in there] == [POSTS, POSTS_THERE, CHARS, CHARS_THERE]

    @pytest.mark.asyncio
    async def test_completed_counter_not_offered(self, db):
        await _counters(db)
        await db.execute(models.CharacterQuestProgress.__table__.update()
                         .where(models.CharacterQuestProgress.objective_id == POSTS).values(is_completed=True))
        await db.commit()
        assert POSTS not in [r["objective_id"] for r in await crud.eligible_post_quest_objectives(db, CHAR, LOC_A)]

    @pytest.mark.asyncio
    async def test_options_endpoint_carries_type(self, db):
        await _counters(db)
        opts = await crud.post_quest_options(db, CHAR, LOC_A)
        schemas.PostQuestOptionsResponse(options=opts)
        assert {o["objective_id"]: o["objective_type"] for o in opts}[CHARS_HERE] == "write_chars_in_location"


# ------------------------------------------------------------------------------------------------ post paths

class TestCreatePost:

    @pytest.mark.asyncio
    async def test_no_chip_advances_no_counter(self, db):
        await _counters(db)
        _result, bg = await _create_post(db, None, content="ж" * 3000)
        assert _quest_events_of(bg) == []
        await _apply(db, _quest_events_of(bg))
        assert set((await _all(db, ALL)).values()) == {0}

    @pytest.mark.asyncio
    async def test_one_chip_only_that_quest(self, db):
        await _counters(db)
        result, bg = await _create_post(db, [POSTS_HERE], content="ж" * 1000)
        assert result["quest_marks"] == [{"quest_title": "Б. Посты на реке", "objective_id": POSTS_HERE}]
        assert await _rows(db) == [(result["id"], POSTS_HERE, 2)]
        await _apply(db, _quest_events_of(bg))
        assert await _all(db, ALL) == {POSTS: 0, POSTS_HERE: 1, POSTS_THERE: 0, CHARS: 0, CHARS_HERE: 0,
                                       CHARS_THERE: 0}

    @pytest.mark.asyncio
    async def test_two_char_chips_split(self, db):
        await _counters(db)
        _result, bg = await _create_post(db, [CHARS, CHARS_HERE], content="ж" * 1000)
        await _apply(db, _quest_events_of(bg))
        assert await _count(db, CHARS) == 500 and await _count(db, CHARS_HERE) == 500
        assert await _count(db, POSTS) == 0

    @pytest.mark.asyncio
    async def test_mixed_chips_credit(self, db):
        await _counters(db)
        await _quest(db, 7, "Ж. Ролевое", [(RP, "rp_post", LOC_A, 3, {"min_chars": 800})])
        gates = [{"action_type": "combat", "targets": [MOB]}]                # 200
        # budget 200 + 800 + 300 (posts) + 300 (chars) = 1600
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [RP, POSTS, CHARS], content="ж" * 1599, gates=gates)
        assert e.value.status_code == 400
        assert e.value.detail == "Для выбранных действий и заданий нужно минимум 1600 символов (сейчас: 1599)"
        _result, bg = await _create_post(db, [RP, POSTS, CHARS], content="ж" * 2000, gates=gates)
        await _apply(db, _quest_events_of(bg))
        assert await _count(db, RP) == 1 and await _count(db, POSTS) == 1
        assert await _count(db, CHARS) == 2000 - 200 - 800 - 300

    @pytest.mark.asyncio
    async def test_budget_counter_chips(self, db):
        await _counters(db)
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [POSTS, CHARS], content="ж" * 599)
        assert e.value.status_code == 400 and "минимум 600 символов" in e.value.detail
        assert await _rows(db) == []
        await _create_post(db, [POSTS, CHARS], content="ж" * 600)
        # a single counter chip: max(300, 300) — the general minimum is enough
        await _create_post(db, [POSTS], content="ж" * 300)

    @pytest.mark.asyncio
    async def test_location_bound_counter_elsewhere_rejected(self, db):
        await _counters(db)
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [POSTS_THERE])
        assert e.value.status_code == 400
        assert e.value.detail == "Задание «В. Посты на броде» нельзя засчитать в этом посте"

    @pytest.mark.asyncio
    async def test_replay_idempotent(self, db):
        await _counters(db)
        _result, bg = await _create_post(db, [POSTS, CHARS], content="ж" * 1000)
        events = _quest_events_of(bg)
        await _apply(db, events)
        res = await _apply(db, events)
        assert res["skipped"] == 2
        assert await _count(db, POSTS) == 1 and await _count(db, CHARS) == 700


class TestMoveAndPost:

    @pytest.mark.asyncio
    async def test_destination_counters(self, db):
        await _counters(db)
        mover = _StageOneMove()
        with pytest.raises(HTTPException) as e:   # the location being left
            await mover._move(db, [CHARS_HERE])
        assert e.value.status_code == 400
        result, bg = await mover._move(db, [POSTS_THERE, CHARS_THERE], content="ж" * 1000)
        events = _quest_events_of(bg)
        assert {e["event_type"]: e["target_id"] for e in events} == {
            "write_post_in_location": LOC_B, "write_chars_in_location": LOC_B}
        assert {e["source_key"] for e in events} == {f"rpc:{result['id']}:{POSTS_THERE}",
                                                    f"rpc:{result['id']}:{CHARS_THERE}"}
        await _apply(db, events)
        assert await _count(db, POSTS_THERE) == 1 and await _count(db, CHARS_THERE) == 700
        assert await _count(db, POSTS_HERE) == 0 and await _count(db, CHARS) == 0

    @pytest.mark.asyncio
    async def test_no_selection_no_counters(self, db):
        await _counters(db)
        _result, bg = await _StageOneMove()._move(db, [], content="ж" * 1000)
        assert _quest_events_of(bg) == []
