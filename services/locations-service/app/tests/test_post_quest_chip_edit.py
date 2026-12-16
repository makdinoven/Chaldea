"""FEAT-243 — a forgotten quest chip added by editing the post.

`crud.edit_post(quest_objective_ids=...)` on a real aiosqlite session (only `NOW() - INTERVAL ? HOUR` and
`FOR UPDATE` are translated at the cursor level, as in `test_post_editing.py`):
* add-only: recorded chips cannot be dropped or replaced (400);
* the author only, within POST_QUEST_CHIP_ADD_WINDOW_HOURS of publication (admins too — 403 outside);
* eligibility as at publication (`select_post_quest_objectives`) + the quest taken no later than the post;
* the publication budget over the whole post (gates + all chips + 300 per skill);
* crediting in the same commit, with the publication events (rp_post / write_posts / write_chars share);
  a double submit credits once;
* house posts refuse chips; the edit options endpoint drops recorded chips and quests taken after the post.
"""

import asyncio
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import houses  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402

from tests.test_post_quest_objectives import (  # noqa: E402,F401 - DDL hooks, data, fixtures
    CHAR, CHAR2, LOC_A, LOC_B, MOB, NPC, USER, USER2, _DDL, _MODELS, _count, _no_regions, _rows,
)

ADMIN_USER = 99
# objectives
PATROL, SCOUT, NEEDS_MOB, POSTS, CHARS, CHARS2, FAR = 51, 52, 53, 54, 55, 56, 57

_INTERVAL_RE = re.compile(r"NOW\(\)\s*-\s*INTERVAL\s*\?\s*HOUR", re.IGNORECASE)
_FOR_UPDATE_RE = re.compile(r"\s+FOR\s+UPDATE\s*$", re.IGNORECASE)


def _sqlite_translate(statement: str) -> str:
    statement = _INTERVAL_RE.sub("datetime('now', '-' || ? || ' hours')", statement)
    return _FOR_UPDATE_RE.sub("", statement)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'chip_edit.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: _utcnow().strftime("%Y-%m-%d %H:%M:%S"))

    @event.listens_for(engine.sync_engine, "before_cursor_execute", retval=True)
    def _translate(conn, cursor, statement, parameters, context, executemany):  # pragma: no cover - hook
        return _sqlite_translate(statement), parameters

    async with engine.begin() as conn:
        for m in _MODELS + (models.PostGateRequest, models.PostVersion):
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.execute(text(
            "INSERT INTO characters (id, name, user_id, current_location_id) VALUES "
            "(:c, 'Ашари', :u, :la), (:c2, 'Ариэль', :u2, :la)"),
            {"c": CHAR, "u": USER, "c2": CHAR2, "u2": USER2, "la": LOC_A})
        await conn.execute(text(
            "INSERT INTO characters (id, name, is_npc, current_location_id) VALUES "
            "(:n, 'Наставник', 1, :la), (:m, 'Волк', 1, :la)"), {"n": NPC, "m": MOB, "la": LOC_A})
        await conn.execute(text("INSERT INTO active_mobs VALUES (:m, 'alive')"), {"m": MOB})
        await conn.execute(text(
            "INSERT INTO Locations (id, name, type, description, recommended_level, quick_travel_marker, "
            "marker_type, sort_order) VALUES (1, 'Река', 'location', '', 1, 0, 'safe', 0), "
            "(2, 'Брод', 'location', '', 1, 0, 'safe', 0)"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


async def _quest(db, qid, title, objectives, accepted_minutes_ago=30, character_id=CHAR):
    """objectives = [(oid, type, target_location, count, params)]"""
    db.add(models.Quest(id=qid, npc_id=NPC, title=title, description="", quest_type="standard",
                        min_level=1, reward_currency=0, reward_exp=0, is_active=True, turn_in_mode="journal"))
    for i, (oid, otype, target, count, params) in enumerate(objectives):
        db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Цель {oid}", objective_type=otype,
                                     target_id=target, target_count=count, sort_order=i, params=params))
    await db.flush()
    db.add(models.CharacterQuest(id=qid, character_id=character_id, quest_id=qid, status="active",
                                 accepted_at=_utcnow() - timedelta(minutes=accepted_minutes_ago)))
    for oid, *_rest in objectives:
        db.add(models.CharacterQuestProgress(character_quest_id=qid, objective_id=oid, current_count=0,
                                             is_completed=False))
    await db.commit()


async def _river(db, scout_accepted_minutes_ago=30):
    await _quest(db, 1, "Патруль на реке", [(PATROL, "rp_post", LOC_A, 2, {"min_chars": 1000})])
    await _quest(db, 2, "Разведать реку", [(SCOUT, "rp_post", LOC_A, 1, {"min_chars": 1000})],
                 accepted_minutes_ago=scout_accepted_minutes_ago)


async def _post(db, post_id=500, minutes_ago=5, content="ж" * 1000, character_id=CHAR, location_id=LOC_A,
                recorded=()):
    db.add(models.Post(id=post_id, character_id=character_id, location_id=location_id, content=content,
                       post_type="regular", created_at=_utcnow() - timedelta(minutes=minutes_ago)))
    for oid, cq in recorded:
        db.add(models.PostQuestObjective(post_id=post_id, character_id=character_id, character_quest_id=cq,
                                         objective_id=oid))
    await db.commit()
    return post_id


async def _edit(db, ids, content="ж" * 1000, post_id=500, user_id=USER, is_admin=False, transitions=None):
    return await crud.edit_post(db, post_id=post_id, content=content, user_id=user_id, is_admin=is_admin,
                                quest_objective_ids=ids, transitions_out=transitions)


class TestAddChip:

    @pytest.mark.asyncio
    async def test_add_within_window_credits_once(self, db):
        await _river(db)
        await _post(db)
        transitions: list = []
        result = await _edit(db, [SCOUT], content="ж" * 1001, transitions=transitions)
        assert result["quest_objectives_added"] == [SCOUT]
        assert await _rows(db) == [(500, SCOUT, 2)]
        assert await _count(db, SCOUT) == 1 and await _count(db, PATROL) == 0
        assert any(t.get("objective_id") == SCOUT for t in transitions)  # «выполнено» goes out after the commit
        assert (await db.execute(text(
            "SELECT 1 FROM quest_event_receipts WHERE source_key = :k"), {"k": f"rpq:500:{SCOUT}"})).first()
        # the edit itself landed in the same commit
        assert (await db.execute(text("SELECT content FROM posts WHERE id = 500"))).scalar() == "ж" * 1001

    @pytest.mark.asyncio
    async def test_double_submit_is_idempotent(self, db):
        await _river(db)
        await _post(db)
        assert (await _edit(db, [PATROL]))["quest_objectives_added"] == [PATROL]
        again = await _edit(db, [PATROL])
        assert again["quest_objectives_added"] == []
        assert await _count(db, PATROL) == 1
        assert await _rows(db) == [(500, PATROL, 1)]

    @pytest.mark.asyncio
    async def test_none_keeps_old_behaviour(self, db):
        await _river(db)
        await _post(db, recorded=[(PATROL, 1)])
        result = await _edit(db, None, content="з" * 1000)
        assert result["quest_objectives_added"] == []
        assert await _count(db, PATROL) == 0


class TestRefusals:

    @pytest.mark.asyncio
    async def test_outside_window_refused_even_for_admin(self, db):
        await _river(db)
        await _post(db, minutes_ago=crud.POST_QUEST_CHIP_ADD_WINDOW_HOURS * 60 + 10)
        with pytest.raises(HTTPException) as e:  # the author: the edit window closes first
            await _edit(db, [SCOUT])
        assert e.value.status_code == 403
        # an admin who owns the post bypasses the edit window, not the chip window
        with pytest.raises(HTTPException) as e:
            await _edit(db, [SCOUT], is_admin=True)
        assert e.value.status_code == 403 and e.value.detail == crud.MSG_POST_QUEST_ADD_WINDOW
        assert await _rows(db) == [] and await _count(db, SCOUT) == 0

    @pytest.mark.asyncio
    async def test_admin_cannot_add_to_someone_elses_post(self, db):
        await _river(db)
        await _post(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [SCOUT], user_id=ADMIN_USER, is_admin=True)
        assert e.value.status_code == 403 and e.value.detail == crud.MSG_POST_QUEST_NOT_OWNER

    @pytest.mark.asyncio
    @pytest.mark.parametrize("ids", [[], [SCOUT]])
    async def test_removal_or_replacement_refused(self, db, ids):
        await _river(db)
        await _post(db, content="ж" * 2000, recorded=[(PATROL, 1)])
        with pytest.raises(HTTPException) as e:
            await _edit(db, ids, content="ж" * 2000)
        assert e.value.status_code == 400 and e.value.detail == crud.MSG_POST_QUEST_REMOVE
        assert await _rows(db) == [(500, PATROL, 1)]

    @pytest.mark.asyncio
    async def test_budget_covers_all_chips(self, db):
        await _river(db)
        await _post(db, recorded=[(PATROL, 1)])
        with pytest.raises(HTTPException) as e:  # 1000 (recorded) + 1000 (new) > 1000
            await _edit(db, [PATROL, SCOUT])
        assert e.value.status_code == 400
        assert e.value.detail == "Для всех действий и заданий этого поста нужно минимум 2000 символов (сейчас: 1000)"
        assert await _rows(db) == [(500, PATROL, 1)] and await _count(db, SCOUT) == 0
        result = await _edit(db, [PATROL, SCOUT], content="ж" * 2000)
        assert result["quest_objectives_added"] == [SCOUT]

    @pytest.mark.asyncio
    async def test_budget_counts_skills(self, db):
        await _river(db)
        await _post(db)
        db.add(models.PostSkillUse(post_id=500, character_id=CHAR, skill_id=1, post_seq=1, skill_name="Искра"))
        await db.commit()
        with pytest.raises(HTTPException) as e:  # 1000 (chip) + 300 (skill)
            await _edit(db, [SCOUT], content="ж" * 1299)
        assert "1300" in e.value.detail

    @pytest.mark.asyncio
    async def test_quest_taken_after_post_refused(self, db):
        await _river(db, scout_accepted_minutes_ago=1)
        await _post(db, minutes_ago=5)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [SCOUT])
        assert e.value.status_code == 400
        assert e.value.detail == crud.MSG_POST_QUEST_TAKEN_AFTER.format(title="Разведать реку")
        assert await _count(db, SCOUT) == 0

    @pytest.mark.asyncio
    async def test_other_location_objective_refused(self, db):
        await _quest(db, 3, "Брод", [(FAR, "rp_post", LOC_B, 1, None)])
        await _post(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [FAR])
        assert e.value.status_code == 400 and "Брод" in e.value.detail

    @pytest.mark.asyncio
    async def test_required_intent_uses_the_posts_gates(self, db):
        await _quest(db, 4, "Охота", [(NEEDS_MOB, "rp_post", LOC_A, 1,
                                        {"min_chars": 300, "intent": "combat", "intent_target_id": MOB})])
        await _post(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [NEEDS_MOB])
        assert e.value.status_code == 400 and "Нападение на мобов" in e.value.detail
        db.add(models.ActionGate(character_id=CHAR, location_id=LOC_A, post_id=500, action_type="combat",
                                 target_ref=MOB, status="consumed"))
        await db.commit()
        assert (await _edit(db, [NEEDS_MOB]))["quest_objectives_added"] == [NEEDS_MOB]
        assert await _count(db, NEEDS_MOB) == 1

    @pytest.mark.asyncio
    async def test_completed_objective_refused(self, db):
        await _river(db)
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1 WHERE objective_id = :o"),
                         {"o": SCOUT})
        await db.commit()
        await _post(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [SCOUT])
        assert e.value.status_code == 400

    @pytest.mark.asyncio
    async def test_house_post_refused(self):
        body = houses.PostEditIn(content="ж" * 400, quest_objective_ids=[SCOUT])
        with pytest.raises(HTTPException) as e:
            await houses.edit_post(1, body, db=None, user=SimpleNamespace(id=USER, role="user"))
        assert e.value.status_code == 400 and e.value.detail == houses.MSG_HOUSE_POST_NO_QUESTS


class TestCounters:

    @pytest.mark.asyncio
    async def test_write_posts_and_write_chars(self, db):
        await _quest(db, 5, "Летопись", [(POSTS, "write_posts", None, 5, None),
                                          (CHARS, "write_chars", None, 50000, None)])
        await _post(db, content="ж" * 1600)
        result = await _edit(db, [POSTS, CHARS], content="ж" * 1600)
        assert sorted(result["quest_objectives_added"]) == [POSTS, CHARS]
        assert await _count(db, POSTS) == 1
        assert await _count(db, CHARS) == 1600 - 300   # the write_posts chip reserves 300
        # replay: nothing more
        await _edit(db, [POSTS, CHARS], content="ж" * 1600)
        assert await _count(db, POSTS) == 1 and await _count(db, CHARS) == 1300

    @pytest.mark.asyncio
    async def test_second_char_chip_refused_no_double_count(self, db):
        """Review fix (PM decision 2): the post's characters already went to the recorded write_chars chip —
        a later write_chars chip would count them twice, so it is refused and nothing is credited."""
        from fastapi import HTTPException
        await _quest(db, 6, "Символы", [(CHARS, "write_chars", None, 50000, None)])
        await _quest(db, 7, "Ещё символы", [(CHARS2, "write_chars", None, 50000, None)])
        await _post(db, content="ж" * 1600, recorded=[(CHARS, 6)])
        with pytest.raises(HTTPException) as exc:
            await _edit(db, [CHARS, CHARS2], content="ж" * 1600)
        assert exc.value.status_code == 400 and "Ещё символы" in exc.value.detail
        assert await _count(db, CHARS2) == 0 and await _count(db, CHARS) == 0
        assert await _rows(db) == [(500, CHARS, 6)]

    @pytest.mark.asyncio
    async def test_two_char_chips_added_together_split_the_post_once(self, db):
        """No write_chars chip at publication: chips added in one edit split the free characters evenly —
        their sum never exceeds the post's countable characters; a later third one is refused."""
        from fastapi import HTTPException
        await _quest(db, 6, "Символы", [(CHARS, "write_chars", None, 50000, None)])
        await _quest(db, 7, "Ещё символы", [(CHARS2, "write_chars", None, 50000, None)])
        await _quest(db, 5, "Летопись", [(POSTS, "write_posts", None, 5, None)])
        await _post(db, content="ж" * 1600)
        await _edit(db, [CHARS, CHARS2], content="ж" * 1600)
        assert await _count(db, CHARS) == 800 and await _count(db, CHARS2) == 800
        # a non-character chip may still be added later
        assert (await _edit(db, [CHARS, CHARS2, POSTS], content="ж" * 1600))["quest_objectives_added"] == [POSTS]
        assert await _count(db, CHARS) + await _count(db, CHARS2) == 1600

    @pytest.mark.asyncio
    async def test_char_chip_allowed_after_non_char_chips(self, db):
        await _quest(db, 5, "Летопись", [(POSTS, "write_posts", None, 5, None)])
        await _quest(db, 6, "Символы", [(CHARS, "write_chars", None, 50000, None)])
        await _post(db, content="ж" * 1600, recorded=[(POSTS, 5)])
        await _edit(db, [POSTS, CHARS], content="ж" * 1600)
        assert await _count(db, CHARS) == 1300   # as at publication: the write_posts chip reserves 300


class TestOptionsAndSchemas:

    @pytest.mark.asyncio
    async def test_edit_options_drop_recorded_and_late(self, db):
        await _river(db, scout_accepted_minutes_ago=1)
        await _quest(db, 5, "Летопись", [(POSTS, "write_posts", None, 5, None)])
        await _post(db, minutes_ago=5, recorded=[(PATROL, 1)])
        ids = [o["objective_id"] for o in await crud.post_quest_options_for_edit(db, CHAR, LOC_A, 500)]
        assert ids == [POSTS]
        with pytest.raises(HTTPException) as e:
            await crud.post_quest_options_for_edit(db, CHAR2, LOC_A, 500)
        assert e.value.status_code == 404

    @pytest.mark.asyncio
    async def test_marks_carry_budget(self, db):
        await _river(db)
        await _post(db, recorded=[(PATROL, 1)])
        marks = await crud.quest_marks_for_posts(db, [500])
        assert marks[500][0]["min_chars"] == 1000 and marks[500][0]["objective_type"] == "rp_post"

    def test_request_schema(self):
        assert schemas.PostEditRequest(content="x").quest_objective_ids is None
        assert schemas.PostEditRequest(content="x", quest_objective_ids=[1, 2]).quest_objective_ids == [1, 2]
        assert schemas.PostEditResponse(id=1, content="x", length=1,
                                        created_at=datetime(2026, 1, 1)).quest_objectives_added == []


class TestGateInsideChip:
    """FEAT-244 on the edit path: the gate a chip requires is inside the chip's minimum (recorded and new chips)."""

    async def _dialogue_quest(self, db, oid=NEEDS_MOB, qid=8, min_chars=500):
        await _quest(db, qid, "Отдать брёвна", [(oid, "rp_post", LOC_A, 1,
                                                 {"min_chars": min_chars, "intent": "npc_dialogue",
                                                  "intent_target_id": NPC})])

    async def _held_dialogue(self, db, post_id=500):
        db.add(models.ActionGate(character_id=CHAR, location_id=LOC_A, post_id=post_id, action_type="npc_dialogue",
                                 target_ref=NPC, status="consumed"))
        await db.commit()

    @pytest.mark.asyncio
    async def test_recorded_chip_text_edit_keeps_500(self, db):
        await self._dialogue_quest(db)
        await _post(db, content="ж" * 500, recorded=[(NEEDS_MOB, 8)])
        await self._held_dialogue(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, None, content="ж" * 499)
        assert "минимум 500 символов" in e.value.detail
        assert (await _edit(db, None, content="я" * 500))["content"] == "я" * 500

    @pytest.mark.asyncio
    async def test_added_chip_uses_the_held_gate(self, db):
        await self._dialogue_quest(db, min_chars=800)
        await _post(db, content="ж" * 800)
        await self._held_dialogue(db)
        with pytest.raises(HTTPException) as e:
            await _edit(db, [NEEDS_MOB], content="ж" * 799)
        assert "минимум 800 символов" in e.value.detail
        assert (await _edit(db, [NEEDS_MOB], content="ж" * 800))["quest_objectives_added"] == [NEEDS_MOB]
        assert await _count(db, NEEDS_MOB) == 1

    @pytest.mark.asyncio
    async def test_char_chip_share_after_gate_inside_chip(self, db):
        await self._dialogue_quest(db, min_chars=800)
        await _quest(db, 6, "Символы", [(CHARS, "write_chars", None, 50000, None)])
        await _post(db, content="ж" * 1100, recorded=[(NEEDS_MOB, 8)])
        await self._held_dialogue(db)
        await _edit(db, [NEEDS_MOB, CHARS], content="ж" * 1100)
        assert await _count(db, CHARS) == 300   # 1100 - 800 (the chip, its 500 gate inside)

    @pytest.mark.asyncio
    async def test_marks_carry_the_intent(self, db):
        await self._dialogue_quest(db)
        await _post(db, recorded=[(NEEDS_MOB, 8)])
        mark = (await crud.quest_marks_for_posts(db, [500]))[500][0]
        assert mark["intent"] == "npc_dialogue" and mark["intent_target_id"] == NPC

    @pytest.mark.asyncio
    async def test_edit_options_say_whether_the_unit_is_held(self, db):
        """Review: the edit modal knows only gate counts — the options tell it whether the post holds the exact
        target the chip needs (else the modal would count a dialogue with another NPC as inside the chip)."""
        await self._dialogue_quest(db)
        await _quest(db, 5, "Летопись", [(POSTS, "write_posts", None, 5, None)])
        await _post(db, content="ж" * 1000)
        db.add(models.ActionGate(character_id=CHAR, location_id=LOC_A, post_id=500, action_type="npc_dialogue",
                                 target_ref=NPC + 1, status="consumed"))
        await db.commit()
        held = {o["objective_id"]: o["intent_held"] for o in await crud.post_quest_options_for_edit(db, CHAR, LOC_A, 500)}
        assert held == {NEEDS_MOB: False, POSTS: True}
        await self._held_dialogue(db)
        held = {o["objective_id"]: o["intent_held"] for o in await crud.post_quest_options_for_edit(db, CHAR, LOC_A, 500)}
        assert held[NEEDS_MOB] is True
