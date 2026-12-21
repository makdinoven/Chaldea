"""FEAT-257 QA task #8 — «Поговорить с НПС» is counted by the post that addresses him (§3.7).

Counted before the response, once per dialogue gate (post + window share the receipt, `target_count` > 1 too); an
absent / dead / unconscious / tier-closed NPC counts nothing; one post closes at most one `talk_to` stage and never one
its own decision has just opened; the party mirror; `talk_progress`."""

import os
import sys
from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import npc_ai_state  # noqa: E402
import quest_choices  # noqa: E402
import reputation_read  # noqa: E402
from feat257_helpers import (  # noqa: E402
    Net, build, choice_body, count, execute, open_dialogue, open_gate, publish, talk_gate,
)
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, event_loop, scalar,
)
from stage220_helpers import (  # noqa: E402
    accept, create_quest, create_tree, current, effect, obj, progress, stage, staged_ids,
)


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine, Session = await build(tmp_path / "talk.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        yield s
    await engine.dispose()


async def _talk_quest(db, npc_id=NPC, times=1, **kw):
    """A plain quest «поговорить» -> (quest id, cq id, objective id)."""
    qid = await create_quest(db, None, [obj("talk_to", None, target=npc_id, count=times, description="Поговорить")], **kw)
    _s, objectives = await staged_ids(db, qid)
    return qid, await accept(db, qid), objectives["Поговорить"]


async def _tree(db, npc_id=NPC):
    return await create_tree(db, [{"npc_text": "Здравствуй.", "is_root": True, "sort_order": 0, "options": []}],
                             npc_id=npc_id)


class TestCounting:

    @pytest.mark.parametrize("route", ["create", "move"])
    async def test_a_post_counts_before_the_response(self, db, route):
        qid, cq, oid = await _talk_quest(db)
        data, ai, _n = await publish(db, route=route, gates=[talk_gate()])
        assert await progress(db, cq, oid) == (1, True)
        assert data["talk_progress"] == [{"npc_id": NPC, "npc_name": "Наставник", "quest_id": qid,
                                          "quest_title": "Амулет у дороги", "ai_replies": False}]
        assert [t.objective_id for t in ai[0]["talked"]] == [oid]

    async def test_post_and_window_count_once(self, db):
        _q, cq, oid = await _talk_quest(db, times=2)
        await _tree(db)
        await publish(db, gates=[talk_gate()])
        for _ in range(3):
            await open_dialogue(db)
        assert await progress(db, cq, oid) == (1, False)
        await publish(db, gates=[talk_gate()])  # a new post = a new conversation
        assert await progress(db, cq, oid) == (2, True)

    async def test_the_window_alone_counts_once_per_gate(self, db):
        _q, cq, oid = await _talk_quest(db, times=3)
        await _tree(db)
        await open_gate(db)
        await open_dialogue(db)
        await open_dialogue(db)
        assert await progress(db, cq, oid) == (1, False)
        await open_gate(db)
        await open_dialogue(db)
        assert await progress(db, cq, oid) == (2, False)

    async def test_an_npc_without_a_place_keeps_the_old_event(self, db):
        import main
        await _talk_quest(db, npc_id=NPC_UNPLACED)
        await _tree(db, NPC_UNPLACED)
        with patch.object(main, "_auto_progress_quest", AsyncMock()) as event:
            await open_dialogue(db, npc_id=NPC_UNPLACED)
        assert event.await_args.args[1:] == (CHAR, "talk_to", 1, NPC_UNPLACED)

    async def test_a_post_without_the_gate_counts_nothing(self, db):
        _q, cq, oid = await _talk_quest(db)
        data, ai, _n = await publish(db)
        assert await progress(db, cq, oid) == (0, False) and data["talk_progress"] == [] and ai == []

    async def test_two_npcs_in_one_post(self, db):
        await execute(db, "UPDATE characters SET current_location_id = :l WHERE id = :n", l=LOC_A, n=NPC_B)
        first = await _talk_quest(db)
        second = await _talk_quest(db, npc_id=NPC_B, title="Второй")
        data, _ai, _n = await publish(db, gates=[talk_gate(NPC_B, NPC)], chars=1500)
        assert await progress(db, *first[1:]) == (1, True) and await progress(db, *second[1:]) == (1, True)
        assert [t["npc_id"] for t in data["talk_progress"]] == [NPC_B, NPC]

    async def test_a_moving_post_counts_at_the_destination(self, db):
        _q, cq, oid = await _talk_quest(db, npc_id=NPC_B)
        spies = []
        data, _ai, _n = await publish(db, gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A, spies_out=spies)
        assert await progress(db, cq, oid) == (1, True) and data["talk_progress"]
        spies[0].move.assert_awaited_once()

    async def test_a_failed_move_does_not_count(self, db):
        _q, cq, oid = await _talk_quest(db, npc_id=NPC_B)
        with pytest.raises(HTTPException):
            await publish(db, gates=[talk_gate(NPC_B)], loc=LOC_B, frm=LOC_A, net=Net(consume=500))
        await db.rollback()
        assert await progress(db, cq, oid) == (0, False)

    async def test_the_ai_flag(self, db, monkeypatch):
        await _talk_quest(db)
        await execute(db, "UPDATE characters SET npc_ai_enabled = 1 WHERE id = :n", n=NPC)
        monkeypatch.setattr(npc_ai_state, "feature_available", AsyncMock(return_value=True))
        data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert data["talk_progress"][0]["ai_replies"] is True


class TestNotCounted:

    async def _nothing(self, db, npc_id, **kw):
        _q, cq, oid = await _talk_quest(db, npc_id=npc_id)
        data, ai, _n = await publish(db, gates=[talk_gate(npc_id)], **kw)
        assert data["id"] and await progress(db, cq, oid) == (0, False) and data["talk_progress"] == []
        assert not ai[0].get("talked")

    async def test_elsewhere(self, db):
        await self._nothing(db, NPC_B)

    async def test_dead(self, db):
        await self._nothing(db, NPC_DEAD)

    async def test_unconscious(self, db):
        await execute(db, "UPDATE characters SET unconscious_until = :t WHERE id = :n",
                      t=str(crud._utcnow() + timedelta(hours=1)), n=NPC)
        await self._nothing(db, NPC)

    async def test_a_closed_tier(self, db, monkeypatch):
        _q, cq, oid = await _talk_quest(db)
        monkeypatch.setattr(reputation_read, "npc_gate_failure", AsyncMock(return_value="Вам не рады"))
        data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert data["id"] and await progress(db, cq, oid) == (0, False) and data["talk_progress"] == []

    async def test_a_player_is_no_npc(self, db):
        """An objective about anybody (no target) is not closed by a post addressed to a player."""
        qid = await create_quest(db, None, [obj("talk_to", None, target=NPC, description="Поговорить")])
        await execute(db, "UPDATE quest_objectives SET target_id = NULL")
        cq = await accept(db, qid)
        data, _ai, _n = await publish(db, gates=[talk_gate(OTHER_CHAR)])
        assert data["talk_progress"] == []
        assert await scalar(db, "SELECT current_count FROM character_quest_progress WHERE character_quest_id = :c", c=cq) == 0

    async def test_an_overdue_quest(self, db):
        import models
        _q, cq, oid = await _talk_quest(db)
        await db.execute(models.CharacterQuest.__table__.update().values(
            deadline_at=crud._utcnow() - timedelta(minutes=1)))
        await db.commit()
        data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert await progress(db, cq, oid) == (0, False) and data["talk_progress"] == []

    async def test_a_counting_failure_keeps_the_post_and_the_window_counts(self, db):
        _q, cq, oid = await _talk_quest(db)
        await _tree(db)
        with patch.object(quest_choices, "count_talks", AsyncMock(side_effect=RuntimeError("boom"))):
            data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert data["id"] and data["talk_progress"] == []
        await open_dialogue(db)
        assert await progress(db, cq, oid) == (1, True)


class TestStages:

    async def _two_talk_stages(self, db):
        """«Спросить» -> «Переспросить» (the same NPC) -> the ending."""
        qid = await create_quest(db, [
            stage("Спросить", sort_order=0), stage("Переспросить", sort_order=1), stage("Конец", True, sort_order=2)],
            [obj("talk_to", 0, target=NPC, description="первый"), obj("talk_to", 1, target=NPC, description="второй")])
        stages, _o = await staged_ids(db, qid)
        return qid, await accept(db, qid), stages

    async def test_one_post_closes_one_stage(self, db):
        _q, cq, stages = await self._two_talk_stages(db)
        await _tree(db)
        data, ai, _n = await publish(db, gates=[talk_gate()])
        assert await current(db, cq) == stages["Переспросить"] and len(data["talk_progress"]) == 1
        assert ai[0]["talked"][0].stage_title == "Спросить"  # the stage as it was before
        data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert await current(db, cq) == stages["Конец"]

    async def test_the_talk_stage_opened_by_the_posts_own_decision_stays_open(self, db):
        qid = await create_quest(db, [
            stage("Развилка", sort_order=0, next_index=None), stage("Разговор", sort_order=1, next_index=2),
            stage("Конец", True, sort_order=2)], [obj("talk_to", 1, target=NPC, description="поговорить")])
        stages, _o = await staged_ids(db, qid)
        cq = await accept(db, qid)
        if await current(db, cq) != stages["Развилка"]:
            await execute(db, "UPDATE character_quests SET current_stage_id = :s WHERE id = :i",
                          s=stages["Развилка"], i=cq)
        await create_tree(db, [{"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Поговорим", "sort_order": 0,
             "quest_effect": effect(qid, stages["Разговор"], [stages["Развилка"]])}]}])
        data, _ai, _n = await publish(db, choice=await choice_body(db, "Поговорим", qid), gates=[talk_gate()])
        assert await current(db, cq) == stages["Разговор"] and data["talk_progress"] == []
        data, _ai, _n = await publish(db, gates=[talk_gate()])
        assert await current(db, cq) == stages["Конец"] and len(data["talk_progress"]) == 1

    async def test_the_fork_opened_by_a_talk_offers_its_choices_at_once(self, db):
        qid = await create_quest(db, [
            stage("Спросить", sort_order=0), stage("Развилка", sort_order=1), stage("Да", True, sort_order=2),
            stage("Нет", True, sort_order=3)], [obj("talk_to", 0, target=NPC, description="спросить")])
        stages, _o = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await create_tree(db, [{"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Да", "sort_order": 0, "quest_effect": effect(qid, stages["Да"], [stages["Развилка"]])}]}])
        # the decision of a stage this very post would open is not there yet
        with pytest.raises(HTTPException) as err:
            await publish(db, choice=await choice_body(db, "Да", qid), gates=[talk_gate()])
        assert err.value.status_code == 409 and await count(db, "posts") == 0
        await publish(db, gates=[talk_gate()])
        assert await current(db, cq) == stages["Развилка"]
        assert [c.text for c in (await quest_choices.walk_tree(db, NPC, CHAR)).choices] == ["Да"]

    async def test_party_mirror(self, db):
        qid = await create_quest(db, None, [obj("talk_to", None, target=NPC, count=2, description="Поговорить")],
                                 is_party=True)
        pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                                {"l": CHAR})).lastrowid
        for cid in (CHAR, OTHER_CHAR):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) VALUES "
                                  "(:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(cid == CHAR)})
        await db.commit()
        await accept(db, qid)
        await publish(db, gates=[talk_gate()])
        counts = [int(r[0]) for r in (await db.execute(text(
            "SELECT current_count FROM character_quest_progress"))).fetchall()]
        assert counts == [1, 1]
