"""FEAT-237 stage 1 — quests through gates: a post counts only for the `rp_post` objectives chosen in it.

Covers, on a real aiosqlite session (only network / side calls are patched):
* the pure budget `required_symbols_for_post` and the event builder (one `rp_post` per selected objective with
  `rpq:{post}:{objective}`, none without a selection);
* eligibility (`eligible_post_quest_objectives`): stage, overdue, location NULL / other, completed, inactive,
  another character; the composer endpoint (owner / admin only, intent target name);
* the engine's strict mode: no selection advances nothing, a selected objective advances alone, replay and
  in-batch duplicates are skipped, a party run mirrors only the selected objective;
* both post paths (`POST /locations/posts/` and `move_and_post`, destination objectives): two chips sum their
  minimums, dedupe, required intent missing -> 400, ineligible / unknown objective -> 400, old payload still OK,
  `post_quest_objectives` rows + `quest_marks`;
* migration 079 shape (head, revision id length, idempotent create).
"""

import asyncio
import importlib.util
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


CHAR, CHAR2, OTHER, USER, USER2 = 100, 101, 102, 5, 6
NPC, MOB = 9, 77
LOC_A, LOC_B = 1, 2
# objectives
PATROL, SCOUT, FAR, ANYWHERE, NEEDS_MOB, DONE_OBJ, STAGED, OVERDUE_OBJ, FOREIGN = 11, 12, 13, 14, 15, 16, 17, 18, 19

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0, "
    "npc_status TEXT NOT NULL DEFAULT 'alive', unconscious_until TIMESTAMP)",
    "CREATE TABLE active_mobs (character_id INTEGER PRIMARY KEY, status TEXT)",
)
_MODELS = (models.Location, models.LocationNeighbor, models.Post, models.ActionGate, models.PostQuestObjective,
           models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest,
           models.CharacterQuestProgress, models.QuestEventReceipt, models.QuestPrerequisite,
           models.QuestRewardOption, models.QuestStage, models.CharacterQuestStage, models.DialogueTree,
           models.DialogueNode, models.DialogueOption,
           models.CharacterPostCounter, models.PostSkillUse)  # FEAT-238: written posts bump the counter

TEXT_1000 = "ж" * 1000


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'pqo.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.execute(text(
            "INSERT INTO characters (id, name, user_id, current_location_id) VALUES "
            "(:c, 'Ашари', :u, :la), (:c2, 'Ариэль', :u2, :la), (:o, 'Чужак', 7, :la)"),
            {"c": CHAR, "u": USER, "c2": CHAR2, "u2": USER2, "o": OTHER, "la": LOC_A})
        await conn.execute(text(
            "INSERT INTO characters (id, name, is_npc, current_location_id) VALUES "
            "(:n, 'Наставник', 1, :la), (:m, 'Волк', 1, :la)"), {"n": NPC, "m": MOB, "la": LOC_A})
        await conn.execute(text("INSERT INTO active_mobs VALUES (:m, 'alive')"), {"m": MOB})
        await conn.execute(text(
            "INSERT INTO Locations (id, name, type, description, recommended_level, quick_travel_marker, "
            "marker_type, sort_order) VALUES (1, 'Река', 'location', '', 1, 0, 'safe', 0), "
            "(2, 'Брод', 'location', '', 1, 0, 'safe', 0)"))
        await conn.execute(text(
            "INSERT INTO LocationNeighbors (location_id, neighbor_id, energy_cost, is_auto_arrow) "
            "VALUES (1, 2, 0, 0), (2, 1, 0, 0)"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


@pytest.fixture(autouse=True)
def _no_regions(monkeypatch):
    async def _resolve(session, location_id):
        return None, None
    monkeypatch.setattr(crud.econ_ledger, "resolve_location", _resolve)


async def _quest(db, qid, title, objectives, character_id=CHAR, cq_id=None, run_id=None, status="active",
                 deadline=None, current_stage_id=None, add_quest=True):
    """objectives = [(oid, target_location, count, params, stage_id, completed)]"""
    if add_quest:
        db.add(models.Quest(id=qid, npc_id=NPC, title=title, description="", quest_type="standard",
                            min_level=1, reward_currency=0, reward_exp=0, is_active=True, turn_in_mode="journal"))
        for i, (oid, target, count, params, stage_id, _done) in enumerate(objectives):
            db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Цель {oid}",
                                         objective_type="rp_post", target_id=target, target_count=count,
                                         sort_order=i, params=params, stage_id=stage_id))
        await db.flush()
    cq_id = cq_id or qid
    db.add(models.CharacterQuest(id=cq_id, character_id=character_id, quest_id=qid, status=status,
                                 party_run_id=run_id, deadline_at=deadline, current_stage_id=current_stage_id))
    for oid, _t, _c, _p, _s, done in objectives:
        db.add(models.CharacterQuestProgress(character_quest_id=cq_id, objective_id=oid,
                                             current_count=0, is_completed=bool(done)))
    await db.commit()


async def _count(db, oid, cq_id=None):
    sql = "SELECT current_count FROM character_quest_progress WHERE objective_id = :o"
    params = {"o": oid}
    if cq_id is not None:
        sql += " AND character_quest_id = :cq"
        params["cq"] = cq_id
    return int((await db.execute(text(sql), params)).scalar())


async def _two_river_quests(db):
    await _quest(db, 1, "Патруль на реке", [(PATROL, LOC_A, 2, {"min_chars": 1000}, None, False)])
    await _quest(db, 2, "Разведать реку", [(SCOUT, LOC_A, 1, {"min_chars": 1000}, None, False)])


def _rp(objective_ids=None, chars=1200, intents=None, key=None, character_id=CHAR):
    meta = {"chars": chars, "intents": intents or []}
    if objective_ids is not None:
        meta["quest_objective_ids"] = objective_ids
    ev = {"character_id": character_id, "event_type": "rp_post", "target_id": LOC_A, "meta": meta}
    if key:
        ev["source_key"] = key
    return ev


# ------------------------------------------------------------------------------------------------ pure

class TestPureHelpers:

    @pytest.mark.parametrize("gates, quest_chars, required", [
        ([], 0, 300),
        ([], 1000, 1000),
        ([], 2000, 2000),                                                  # two chips x 1000
        ([{"action_type": "combat", "targets": [MOB]}], 1000, 1200),       # chip 1000 + one mob 200
        ([{"action_type": "combat", "targets": [MOB]}], 0, 300),           # floor
        ([{"action_type": "npc_dialogue", "targets": [NPC]}], 300, 800),
    ])
    def test_required_symbols_for_post(self, gates, quest_chars, required):
        assert crud.required_symbols_for_post(gates, quest_chars) == required

    def test_gates_only_budget_unchanged(self):
        gates = [{"action_type": "combat", "targets": [1, 2]}]
        assert crud.required_symbols_for_gates(gates) == crud.required_symbols_for_post(gates) == 400

    def test_events_without_selection_have_no_rp_post(self):
        # stage 1b: and no post counters either (they go through chips too)
        events = main._post_quest_events(LOC_A, 900, [{"action_type": "combat", "targets": [MOB]}], 55, [])
        assert events == []

    def test_one_rp_post_per_selected_objective(self):
        events = main._post_quest_events(LOC_A, 900, [{"action_type": "combat", "targets": [MOB]}], 55,
                                         [PATROL, SCOUT])
        rp = [e for e in events if e["event_type"] == "rp_post"]
        assert [e["source_key"] for e in rp] == [f"rpq:55:{PATROL}", f"rpq:55:{SCOUT}"]
        assert [e["meta"]["quest_objective_ids"] for e in rp] == [[PATROL], [SCOUT]]
        assert all(e["target_id"] == LOC_A and e["meta"]["chars"] == 900 for e in rp)
        assert rp[0]["meta"]["intents"] == [{"action_type": "combat", "targets": [MOB]}]

    def test_schema_limits(self):
        assert schemas.PostCreate(character_id=1, location_id=1, content="x").quest_objective_ids == []
        with pytest.raises(Exception):
            schemas.PostCreate(character_id=1, location_id=1, content="x", quest_objective_ids=[0])
        with pytest.raises(Exception):
            schemas.MovementPostRequest(character_id=1, content="x", quest_objective_ids=list(range(1, 22)))


# ------------------------------------------------------------------------------------------------ engine

class TestEngineStrict:

    @pytest.mark.asyncio
    async def test_no_selection_advances_nothing(self, db):
        await _two_river_quests(db)
        await crud.process_quest_event_batch(db, None, [_rp(None, 5000)])
        await crud.process_quest_event_batch(db, None, [_rp([], 5000)])
        assert await _count(db, PATROL) == 0 and await _count(db, SCOUT) == 0

    @pytest.mark.asyncio
    async def test_selected_objective_advances_alone(self, db):
        await _two_river_quests(db)
        await crud.process_quest_event_batch(db, None, [_rp([PATROL], 5000, key="rpq:1:11")])
        assert await _count(db, PATROL) == 1 and await _count(db, SCOUT) == 0

    @pytest.mark.asyncio
    async def test_both_selected_both_advance(self, db):
        await _two_river_quests(db)
        events = main._post_quest_events(LOC_A, 2000, [], 7, [PATROL, SCOUT])
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, PATROL) == 1 and await _count(db, SCOUT) == 1

    @pytest.mark.asyncio
    async def test_replay_and_in_batch_duplicate_counted_once(self, db):
        await _two_river_quests(db)
        res = await crud.process_quest_event_batch(
            db, None, [_rp([PATROL], key="rpq:9:11"), _rp([PATROL], key="rpq:9:11")])
        assert res["skipped"] == 1
        res = await crud.process_quest_event_batch(db, None, [_rp([PATROL], key="rpq:9:11")])
        assert res["skipped"] == 1
        assert await _count(db, PATROL) == 1

    @pytest.mark.asyncio
    async def test_selection_does_not_bypass_length_or_intent(self, db):
        await _quest(db, 1, "Патруль на реке", [(PATROL, LOC_A, 3, {"min_chars": 1000}, None, False)])
        await _quest(db, 3, "Охота", [(NEEDS_MOB, LOC_A, 3, {"min_chars": 300, "intent": "combat",
                                                             "intent_target_id": MOB}, None, False)])
        await crud.process_quest_event_batch(db, None, [_rp([PATROL], 999), _rp([NEEDS_MOB], 900)])
        assert await _count(db, PATROL) == 0 and await _count(db, NEEDS_MOB) == 0
        await crud.process_quest_event_batch(
            db, None, [_rp([NEEDS_MOB], 900, intents=[{"action_type": "combat", "targets": [MOB]}])])
        assert await _count(db, NEEDS_MOB) == 1

    @pytest.mark.asyncio
    async def test_party_mirrors_only_the_selected_objective(self, db, monkeypatch):
        monkeypatch.setattr(crud.quest_party, "sync_run", AsyncMock(return_value=[]))
        objectives = [(PATROL, LOC_A, 3, {"min_chars": 300}, None, False),
                      (SCOUT, LOC_A, 3, {"min_chars": 300}, None, False)]
        await _quest(db, 1, "Отрядный дозор", objectives, character_id=CHAR, cq_id=1, run_id=1)
        await _quest(db, 1, "Отрядный дозор", objectives, character_id=CHAR2, cq_id=2, run_id=1, add_quest=False)
        await crud.process_quest_event_batch(db, None, [_rp([PATROL], 500, key="rpq:3:11")])
        assert await _count(db, PATROL, 1) == 1 and await _count(db, PATROL, 2) == 1
        assert await _count(db, SCOUT, 1) == 0 and await _count(db, SCOUT, 2) == 0
        # an unselected post of the other member mirrors nothing
        await crud.process_quest_event_batch(db, None, [_rp(None, 500, character_id=CHAR2)])
        assert await _count(db, PATROL, 1) == 1 and await _count(db, SCOUT, 2) == 0


# ------------------------------------------------------------------------------------------------ eligibility

class TestEligibility:

    @pytest.mark.asyncio
    async def test_filters(self, db):
        past = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
        await _quest(db, 1, "Патруль на реке", [
            (PATROL, LOC_A, 2, {"min_chars": 1000}, None, False),
            (FAR, LOC_B, 1, {"min_chars": 300}, None, False),          # other location
            (ANYWHERE, None, 1, None, None, False),                     # no location -> any; default 300
            (DONE_OBJ, LOC_A, 1, None, None, True),                     # completed
        ])
        await _quest(db, 4, "Поэтапное", [(STAGED, LOC_A, 1, None, 999, False)], current_stage_id=998)
        await _quest(db, 5, "Просроченное", [(OVERDUE_OBJ, LOC_A, 1, None, None, False)], deadline=past)
        await _quest(db, 6, "Брошенное", [(SCOUT, LOC_A, 1, None, None, False)], status="abandoned")
        await _quest(db, 7, "Чужое", [(FOREIGN, LOC_A, 1, None, None, False)], character_id=OTHER)
        rows = await crud.eligible_post_quest_objectives(db, CHAR, LOC_A)
        assert [r["objective_id"] for r in rows] == [PATROL, ANYWHERE]
        patrol, anywhere = rows
        assert patrol["min_chars"] == 1000 and patrol["quest_title"] == "Патруль на реке"
        assert patrol["target_count"] == 2 and patrol["current_count"] == 0 and patrol["party"] is False
        assert anywhere["min_chars"] == 300 and anywhere["intent"] is None
        assert [r["objective_id"] for r in await crud.eligible_post_quest_objectives(db, CHAR, LOC_B)] == [
            FAR, ANYWHERE]

    @pytest.mark.asyncio
    async def test_options_resolve_intent_target_name(self, db):
        await _quest(db, 3, "Охота", [(NEEDS_MOB, LOC_A, 1, {"min_chars": 300, "intent": "combat",
                                                             "intent_target_id": MOB}, None, False)])
        opts = await crud.post_quest_options(db, CHAR, LOC_A)
        assert opts[0]["intent"] == "combat" and opts[0]["intent_target_id"] == MOB
        assert opts[0]["intent_target_name"] == "Волк"

    @pytest.mark.asyncio
    async def test_endpoint_owner_only(self, db):
        await _two_river_quests(db)
        owner = UserRead(id=USER, username="o", role="user", permissions=[])
        res = await main.post_quest_options(LOC_A, CHAR, session=db, current_user=owner)
        assert [o["objective_id"] for o in res["options"]] == [PATROL, SCOUT]
        schemas.PostQuestOptionsResponse(**res)  # the response model accepts it
        stranger = UserRead(id=USER2, username="s", role="user", permissions=[])
        for user in (stranger, None):
            with pytest.raises(HTTPException) as e:
                await main.post_quest_options(LOC_A, CHAR, session=db, current_user=user)
            assert e.value.status_code == 403


# ------------------------------------------------------------------------------------------------ post paths

def _quest_events_of(bg: BackgroundTasks) -> list:
    for task in bg.tasks:
        if task.func is main._emit_quest_events:
            return task.args[1]
    raise AssertionError("no quest events scheduled")


async def _create_post(db, quest_ids=None, content=TEXT_1000, gates=None):
    body = {"character_id": CHAR, "location_id": LOC_A, "content": content, "gates": gates or []}
    if quest_ids is not None:
        body["quest_objective_ids"] = quest_ids
    bg = BackgroundTasks()
    user = SimpleNamespace(id=USER, role="user")
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
         patch("main.check_not_locked_for_post", new_callable=AsyncMock), \
         patch("main.check_not_in_battle", new_callable=AsyncMock), \
         patch("main.check_not_gathering", new_callable=AsyncMock):
        result = await main.create_new_post(schemas.PostCreate(**body), bg, session=db, current_user=user)
    return result, bg


async def _rows(db):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT post_id, objective_id, character_quest_id FROM post_quest_objectives ORDER BY id"))).fetchall()]


class TestCreatePost:

    @pytest.mark.asyncio
    async def test_old_payload_accepted_and_strict(self, db):
        await _two_river_quests(db)
        result, bg = await _create_post(db, None)
        events = _quest_events_of(bg)
        assert "rp_post" not in [e["event_type"] for e in events]
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, PATROL) == 0 and await _count(db, SCOUT) == 0
        assert await _rows(db) == []
        assert schemas.PostResponse.from_orm(result).quest_marks == []

    @pytest.mark.asyncio
    async def test_one_chip_advances_only_it(self, db):
        await _two_river_quests(db)
        result, bg = await _create_post(db, [PATROL])
        post_id = result["id"]
        assert result["quest_marks"] == [{"quest_title": "Патруль на реке", "objective_id": PATROL}]
        assert await _rows(db) == [(post_id, PATROL, 1)]
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, PATROL) == 1 and await _count(db, SCOUT) == 0
        # the feed batch-fill sees the same mark
        assert await crud.quest_marks_for_posts(db, [post_id]) == {
            post_id: [{"quest_title": "Патруль на реке", "objective_id": PATROL,
                       # FEAT-243: + type and characters (the edit modal's budget)
                       "objective_type": "rp_post", "min_chars": 1000,
                       # FEAT-244: + the gate the chip required (none here)
                       "intent": None, "intent_target_id": None}]}

    @pytest.mark.asyncio
    async def test_two_chips_sum_their_minimums(self, db):
        await _two_river_quests(db)
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [PATROL, SCOUT], content="ж" * 1999)
        assert e.value.status_code == 400
        assert e.value.detail == "Для выбранных действий и заданий нужно минимум 2000 символов (сейчас: 1999)"
        assert await _rows(db) == []
        result, bg = await _create_post(db, [PATROL, SCOUT], content="ж" * 2000)
        events = _quest_events_of(bg)
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, PATROL) == 1 and await _count(db, SCOUT) == 1
        assert len(result["quest_marks"]) == 2

    @pytest.mark.asyncio
    async def test_chip_plus_gate_budget(self, db):
        await _two_river_quests(db)
        gates = [{"action_type": "combat", "targets": [MOB]}]
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [PATROL], content="ж" * 1199, gates=gates)
        assert "минимум 1200 символов" in e.value.detail
        await _create_post(db, [PATROL], content="ж" * 1200, gates=gates)

    @pytest.mark.asyncio
    async def test_dedupe_counts_once(self, db):
        await _two_river_quests(db)
        result, bg = await _create_post(db, [PATROL, PATROL])   # budget 1000, not 2000
        assert await _rows(db) == [(result["id"], PATROL, 1)]
        events = _quest_events_of(bg)
        assert [e["event_type"] for e in events].count("rp_post") == 1
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])  # replay
        assert await _count(db, PATROL) == 1

    @pytest.mark.asyncio
    async def test_required_intent_missing(self, db):
        await _quest(db, 3, "Охота на волка", [(NEEDS_MOB, LOC_A, 1, {"min_chars": 300, "intent": "combat",
                                                                     "intent_target_id": MOB}, None, False)])
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [NEEDS_MOB])
        assert e.value.status_code == 400
        assert e.value.detail == ("Для задания «Охота на волка» отметьте в посте действие «Нападение на мобов» "
                                  "с целью «Волк»")
        with pytest.raises(HTTPException):   # the intent with another target is not enough
            await _create_post(db, [NEEDS_MOB], gates=[{"action_type": "combat", "targets": [NPC]}])
        result, _bg = await _create_post(db, [NEEDS_MOB], gates=[{"action_type": "combat", "targets": [MOB]}])
        assert result["quest_marks"][0]["objective_id"] == NEEDS_MOB

    @pytest.mark.asyncio
    async def test_ineligible_and_unknown_objective(self, db):
        await _quest(db, 1, "Патруль на реке", [(PATROL, LOC_A, 1, None, None, False),
                                               (FAR, LOC_B, 1, None, None, False)])
        await _quest(db, 7, "Чужое задание", [(FOREIGN, LOC_A, 1, None, None, False)], character_id=OTHER)
        with pytest.raises(HTTPException) as e:
            await _create_post(db, [PATROL, FAR])
        assert e.value.status_code == 400
        assert e.value.detail == "Задание «Патруль на реке» нельзя засчитать в этом посте"
        for bad in ([FOREIGN], [999999]):   # someone else's objective leaks no title
            with pytest.raises(HTTPException) as e:
                await _create_post(db, bad)
            assert e.value.status_code == 400 and e.value.detail == "Задание недоступно для этого поста"
        assert (await db.execute(text("SELECT COUNT(*) FROM posts"))).scalar() == 0


class TestMoveAndPost:

    async def _move(self, db, quest_ids, content=TEXT_1000):
        bg = BackgroundTasks()
        user = SimpleNamespace(id=USER, role="user")
        profile = MagicMock(status_code=200)
        profile.json.return_value = {"current_location_id": LOC_A, "travel_cooldown_until": None}
        ok = MagicMock(status_code=200)
        ok.json.return_value = {"current_stamina": 100}
        client = AsyncMock()
        client.__aenter__.return_value = client
        client.__aexit__.return_value = False
        client.get.return_value = ok
        client.post.return_value = ok
        body = schemas.MovementPostRequest(character_id=CHAR, content=content, quest_objective_ids=quest_ids)
        with patch("main.verify_character_ownership", new_callable=AsyncMock), \
             patch("main.check_not_locked_for_post", new=AsyncMock(return_value=main.POST_FREE)), \
             patch("main.check_not_in_battle", new_callable=AsyncMock), \
             patch("main.check_not_gathering", new_callable=AsyncMock), \
             patch("main._get_character_profile", new=AsyncMock(return_value=profile)), \
             patch("main._refuse_sea_zone_destination", new_callable=AsyncMock), \
             patch("main.faction_read.location_access", new=AsyncMock(return_value=None)), \
             patch("main.httpx.AsyncClient", return_value=client), \
             patch("main._update_character_location", new=AsyncMock(return_value=main.NO_LAW_ARRIVAL)), \
             patch("main.crud.archive_draft_on_post", new_callable=AsyncMock), \
             patch("main.crud.get_favorite_user_ids", new=AsyncMock(return_value=[])), \
             patch("main.crud.expire_action_gates", new_callable=AsyncMock), \
             patch("main.crud.expire_gate_requests", new_callable=AsyncMock), \
             patch("main._count_unique_locations", new=AsyncMock(return_value=0)):
            result = await main.move_and_post(LOC_B, body, bg, session=db, current_user=user)
        return result, bg

    @pytest.mark.asyncio
    async def test_destination_objectives(self, db):
        await _quest(db, 1, "Брод", [(FAR, LOC_B, 1, {"min_chars": 1000}, None, False),
                                    (PATROL, LOC_A, 1, None, None, False)])
        with pytest.raises(HTTPException) as e:   # objective of the location being left
            await self._move(db, [PATROL])
        assert e.value.status_code == 400
        result, bg = await self._move(db, [FAR])
        assert result["quest_marks"] == [{"quest_title": "Брод", "objective_id": FAR}]
        events = _quest_events_of(bg)
        rp = [e for e in events if e["event_type"] == "rp_post"]
        assert len(rp) == 1 and rp[0]["target_id"] == LOC_B
        assert rp[0]["source_key"] == f"rpq:{result['id']}:{FAR}"
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, **e} for e in events])
        assert await _count(db, FAR) == 1 and await _count(db, PATROL) == 0

    @pytest.mark.asyncio
    async def test_budget_and_no_selection(self, db):
        await _quest(db, 1, "Брод", [(FAR, LOC_B, 1, {"min_chars": 1000}, None, False)])
        with pytest.raises(HTTPException) as e:
            await self._move(db, [FAR], content="ж" * 999)
        assert "минимум 1000 символов" in e.value.detail
        result, bg = await self._move(db, [])
        assert "rp_post" not in [e["event_type"] for e in _quest_events_of(bg)]


# ------------------------------------------------------------------------------------------------ migration

def _migration():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "079_post_quest_objectives.py")
    spec = importlib.util.spec_from_file_location("m079", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_079_shape():
    mod = _migration()
    assert mod.revision == "079_post_quest_objectives" and len(mod.revision) <= 32
    assert mod.down_revision == "078_quest_title_reward"
    table = models.PostQuestObjective.__table__
    assert {c.name for c in table.columns} == {
        "id", "post_id", "character_id", "character_quest_id", "objective_id", "created_at"}
    assert not table.foreign_keys
    uniques = [c for c in table.constraints if c.__class__.__name__ == "UniqueConstraint"]
    assert [[col.name for col in u.columns] for u in uniques] == [["post_id", "objective_id"]]
