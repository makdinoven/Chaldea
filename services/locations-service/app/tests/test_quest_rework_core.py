"""FEAT-218 tasks #3-#5 — the core fixes of the quest rework, on a real aiosqlite session.

Progress engine (N/N, one kill = one count, batch + receipts, ignored events), admin save keeps
progress (diff by id + legacy payload), history / daily rules, live `collect`, turn-in take,
reward grants (pending -> granted / failed / failed_permanent, retry), custom manual ticks and
the `talk_to` emit. Only the network (inventory-service) and the region/fame/faction reads are mocked.
QA task #15 extends this.
"""

import asyncio
import os
import re
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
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


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


CHAR, USER, NPC, OTHER_NPC = 100, 5, 9, 10
WOLF_TEMPLATE, PELT, ORE = 4, 31, 32

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, currency_balance BIGINT NOT NULL DEFAULT 0, "
    "current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, "
    "passive_experience INTEGER NOT NULL DEFAULT 0, active_experience INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE character_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, "
    "item_id INTEGER, quantity INTEGER)",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, image TEXT)",
    "CREATE TABLE mob_templates (id INTEGER PRIMARY KEY)",
    "CREATE TABLE Locations (id INTEGER PRIMARY KEY)",
)

_MODELS = (models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest, models.CharacterQuestProgress,
           models.QuestRewardGrant, models.QuestEventReceipt,
           # FEAT-219: read by the player quest crud (requirements, reward options)
           models.QuestPrerequisite, models.QuestRewardOption,
           # FEAT-220: stages / stage path; dialogue options are scanned for quest references
           models.QuestStage, models.CharacterQuestStage, models.DialogueTree, models.DialogueNode, models.DialogueOption,
           models.PostQuestChoice)  # FEAT-257: read by every dialogue


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'quests.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.execute(text("INSERT INTO characters (id, name, user_id, level) VALUES (:c, 'Ашари', :u, 10)"),
                           {"c": CHAR, "u": USER})
        for npc in (NPC, OTHER_NPC):
            await conn.execute(text("INSERT INTO characters (id, name, is_npc) VALUES (:n, 'НПС', 1)"), {"n": npc})
        await conn.execute(text("INSERT INTO character_attributes VALUES (:c, 0, 0)"), {"c": CHAR})
        await conn.execute(text("INSERT INTO items VALUES (31, 'Шкура волка', 'pelt.png'), (32, 'Руда', NULL)"))
        await conn.execute(text("INSERT INTO mob_templates VALUES (4)"))
        await conn.execute(text("INSERT INTO Locations VALUES (1), (2)"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


async def _quest(db, qid, objectives, quest_type="standard", reward_items=None, active_cq=True):
    """A quest of NPC with objectives [(oid, type, target, count, current, done)] and an active row."""
    db.add(models.Quest(id=qid, npc_id=NPC, title=f"Квест {qid}", description="", quest_type=quest_type,
                        min_level=1, reward_currency=0, reward_exp=0, reward_items=reward_items, is_active=True))
    for i, (oid, otype, target, count, *_rest) in enumerate(objectives):
        db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Задача {oid}", objective_type=otype,
                                     target_id=target, target_count=count, sort_order=i))
    if active_cq:
        db.add(models.CharacterQuest(id=qid, character_id=CHAR, quest_id=qid, status="active"))
        for oid, _t, _g, _c, *rest in objectives:
            current, done = (rest + [0, False])[:2]
            db.add(models.CharacterQuestProgress(character_quest_id=qid, objective_id=oid,
                                                 current_count=current, is_completed=done))
    await db.commit()


async def _progress(db, oid, cq=None):
    sql = "SELECT current_count, is_completed FROM character_quest_progress WHERE objective_id = :o"
    params = {"o": oid}
    if cq is not None:
        sql += " AND character_quest_id = :cq"
        params["cq"] = cq
    row = (await db.execute(text(sql), params)).first()
    return None if row is None else (int(row[0]), bool(row[1]))


def _kill(target=WOLF_TEMPLATE, tier="normal", char=CHAR):
    return {"character_id": char, "event_type": "kill_mob", "target_id": target, "meta": {"tier": tier}}


# ═══════════════════════════════════════════════════════════════════════════
# R1 / R2 — the progress engine
# ═══════════════════════════════════════════════════════════════════════════

class TestProgressEngine:

    def test_is_completed_is_assigned_before_current_count(self):
        """MySQL evaluates SET left to right; SQLite cannot reproduce the N-1 bug, so pin the order."""
        sql = str(crud.SQL_ADVANCE_PROGRESS.text)
        assert sql.index("is_completed  =") < sql.index("current_count =")
        assert "is_completed = 0" in sql.split("WHERE")[1]

    async def test_kill_objective_reaches_exactly_n_of_n_through_the_batch(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 3)])
        for expected in ((1, False), (2, False), (3, True)):
            await crud.process_quest_event_batch(db, None, [_kill()])
            assert await _progress(db, 11) == expected
        await crud.process_quest_event_batch(db, None, [_kill()])
        assert await _progress(db, 11) == (3, True), "a finished objective never moves again"

    async def test_one_kill_counts_once_for_any_mob_and_any_enemy(self, db):
        await _quest(db, 1, [(11, "kill_mob_any", None, 5), (12, "defeat_any", None, 5),
                             (13, "kill_mob_tier", 2, 5), (14, "kill_mob", 99, 5)])
        await crud.process_quest_event_batch(db, None, [_kill(tier="elite")])
        assert await _progress(db, 11) == (1, False)
        assert await _progress(db, 12) == (1, False)
        assert await _progress(db, 13) == (1, False)
        assert await _progress(db, 14) == (0, False), "another mob template does not count"

    async def test_big_increment_is_clamped_to_the_target(self, db):
        await _quest(db, 1, [(11, "write_chars", None, 1000)])
        await crud.auto_progress_quests(db, CHAR, "write_chars", 5000, meta={"quest_objective_ids": [11]})
        assert await _progress(db, 11) == (1000, True)

    async def test_duplicate_source_key_is_a_noop(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 3)])
        first = await crud.process_quest_event_batch(db, "battle:7", [_kill(), _kill()])
        second = await crud.process_quest_event_batch(db, "battle:7", [_kill(), _kill()])
        assert first == {"duplicate": False, "updated": 2, "skipped": 0}
        assert second == {"duplicate": True, "updated": 0, "skipped": 0}
        assert await _progress(db, 11) == (2, False)

    @pytest.mark.parametrize("event_type", ["collect", "deliver", "custom", "kill"])
    async def test_collect_deliver_custom_and_unknown_events_are_ignored(self, db, event_type):
        await _quest(db, 1, [(11, "collect", PELT, 2), (12, "deliver", PELT, 1), (13, "custom", None, 1)])
        assert await crud.auto_progress_quests(db, CHAR, event_type, 1, PELT) == []
        for oid in (11, 12, 13):
            assert await _progress(db, oid) == (0, False)

    async def test_internal_objective_update_uses_the_same_formula(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 2)])
        await crud.update_quest_progress(db, CHAR, 1, 11, 1)
        result = await crud.update_quest_progress(db, CHAR, 1, 11, 1)
        assert result["current_count"] == 2 and result["is_completed"] is True

    def test_batch_and_increment_bounds(self):
        with pytest.raises(ValidationError):
            schemas.QuestAutoProgressRequest(character_id=1, event_type="write_chars", increment=0)
        with pytest.raises(ValidationError):
            schemas.QuestProgressBatchRequest(events=[])
        with pytest.raises(ValidationError):
            schemas.QuestProgressBatchRequest(
                events=[{"character_id": 1, "event_type": "write_posts"}] * (schemas.QUEST_EVENT_BATCH_MAX + 1))
        with pytest.raises(ValidationError):
            schemas.QuestProgressBatchRequest(source_key="x" * 129, events=[{"character_id": 1, "event_type": "a"}])


# ═══════════════════════════════════════════════════════════════════════════
# R9 — objective validation
# ═══════════════════════════════════════════════════════════════════════════

class TestObjectiveValidation:

    @pytest.mark.parametrize("payload", [
        {"objective_type": "kill", "target_id": None},
        {"objective_type": "kill_mob", "target_id": None},
        {"objective_type": "kill_mob_tier", "target_id": 4},
        {"objective_type": "write_posts", "target_id": 3},
        {"objective_type": "collect", "target_id": 3, "target_npc_id": 9},
        {"objective_type": "collect", "target_id": 3, "target_count": 0},
    ])
    def test_schema_rejects(self, payload):
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(description="d", **payload)

    def test_deliver_takes_an_optional_recipient(self):
        obj = schemas.QuestObjectiveCreate(description="d", objective_type="deliver", target_id=3, target_npc_id=9)
        assert obj.target_npc_id == 9

    async def test_missing_target_is_a_422_pointing_at_the_objective(self, db):
        objectives = [{"objective_type": "kill_mob", "target_id": WOLF_TEMPLATE},
                      {"objective_type": "collect", "target_id": 999}]
        with pytest.raises(HTTPException) as exc:
            await crud.validate_quest_objective_targets(db, objectives)
        assert exc.value.status_code == 422
        assert exc.value.detail[0]["loc"] == ["body", "objectives", 1, "target_id"]


# ═══════════════════════════════════════════════════════════════════════════
# R4 — admin save keeps progress
# ═══════════════════════════════════════════════════════════════════════════

def _obj(oid, otype, target, count, desc=None):
    return {"id": oid, "description": desc or f"Задача {oid}", "objective_type": otype, "target_id": target,
            "target_npc_id": None, "target_count": count, "sort_order": 0}


class TestAdminSaveKeepsProgress:

    async def _seed(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False),
                             (12, "visit_location", 1, 1, 1, True)])

    async def test_title_edit_keeps_progress(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"title": "Новое имя"})
        assert await _progress(db, 11) == (3, False)

    async def test_objectives_resent_unchanged_keep_progress(self, db):
        await self._seed(db)
        quest = await crud.update_quest(db, 1, {"objectives": [
            _obj(11, "kill_mob", WOLF_TEMPLATE, 5, "Новое описание"), _obj(12, "visit_location", 1, 1)]})
        assert await _progress(db, 11) == (3, False)
        assert await _progress(db, 12) == (1, True)
        assert {o.description for o in quest.objectives} == {"Новое описание", "Задача 12"}

    async def test_lower_target_clamps_and_completes(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob", WOLF_TEMPLATE, 2),
                                                       _obj(12, "visit_location", 1, 1)]})
        assert await _progress(db, 11) == (2, True)

    async def test_type_change_resets_only_that_objective(self, db):
        await self._seed(db)
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob_any", None, 5),
                                                       _obj(12, "visit_location", 1, 1)]})
        assert await _progress(db, 11) == (0, False)
        assert await _progress(db, 12) == (1, True)

    async def test_added_objective_gets_rows_and_removed_one_loses_them(self, db):
        await self._seed(db)
        new = dict(_obj(None, "write_posts", None, 2))
        quest = await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob", WOLF_TEMPLATE, 5), new]})
        assert await _progress(db, 12) is None
        added = [o for o in quest.objectives if o.objective_type == "write_posts"][0]
        assert await _progress(db, added.id) == (0, False)
        assert await _progress(db, 11) == (3, False)

    async def test_legacy_payload_without_ids_is_matched_in_order(self, db):
        await self._seed(db)
        legacy = [{k: v for k, v in _obj(None, "kill_mob", WOLF_TEMPLATE, 5).items() if k != "id"},
                  {k: v for k, v in _obj(None, "visit_location", 1, 1).items() if k != "id"}]
        await crud.update_quest(db, 1, {"objectives": legacy})
        assert await _progress(db, 11) == (3, False)
        assert await _progress(db, 12) == (1, True)


# ═══════════════════════════════════════════════════════════════════════════
# R11 / R12 — history and daily quests
# ═══════════════════════════════════════════════════════════════════════════

def _open_gates():
    gates = MagicMock()
    gates.reason.return_value = None
    faction = MagicMock()
    faction.gate.return_value = SimpleNamespace(hidden=False, reason=None)
    return [patch.object(crud.reputation_read, "quest_gates", AsyncMock(return_value=gates)),
            patch.object(crud.fame_read, "quest_fame_gates", AsyncMock(return_value=gates)),
            patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=faction))]


class _Gates:
    def __enter__(self):
        self._p = _open_gates()
        for p in self._p:
            p.start()

    def __exit__(self, *exc):
        for p in reversed(self._p):
            p.stop()


async def _rows(db, qid):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT status FROM character_quests WHERE quest_id = :q ORDER BY id"), {"q": qid})).fetchall()]


class TestHistoryAndDaily:

    async def test_repeatable_reaccept_keeps_the_completed_row(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="repeatable", active_cq=False)
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                     completed_at=datetime(2026, 1, 1)))
        await db.commit()
        with _Gates():
            await crud.accept_quest(db, 1, CHAR)
        assert await _rows(db, 1) == [("completed",), ("active",)]

    async def test_second_active_row_is_refused(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="repeatable")
        with _Gates(), pytest.raises(HTTPException) as exc:
            await crud.accept_quest(db, 1, CHAR)
        assert exc.value.detail == "Квест уже принят"

    async def test_db_unique_key_catches_a_racing_accept(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="repeatable", active_cq=False)
        with _Gates():
            await crud.accept_quest(db, 1, CHAR)
            # the racing request passed its own "no active row" read before we committed
            with patch.object(crud, "_last_completions", AsyncMock(return_value={})):
                real_execute = db.execute

                async def _blind_execute(stmt, *a, **kw):
                    if "status = 'active' LIMIT 1" in str(stmt):
                        return MagicMock(first=MagicMock(return_value=None))
                    return await real_execute(stmt, *a, **kw)

                with patch.object(db, "execute", _blind_execute), pytest.raises(HTTPException) as exc:
                    await crud.accept_quest(db, 1, CHAR)
        assert exc.value.status_code == 400 and exc.value.detail == "Квест уже принят"
        assert await _rows(db, 1) == [("active",)]

    async def test_standard_quest_done_is_refused(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], active_cq=False)
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                     completed_at=datetime(2026, 1, 1)))
        await db.commit()
        with _Gates(), pytest.raises(HTTPException) as exc:
            await crud.accept_quest(db, 1, CHAR)
        assert exc.value.detail == "Квест уже выполнен"

    async def test_daily_refused_same_utc_day_allowed_after_midnight(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="daily", active_cq=False)
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                     completed_at=datetime(2026, 12, 13, 0, 30)))
        await db.commit()
        with _Gates():
            with patch.object(crud, "_utcnow", return_value=datetime(2026, 12, 13, 23, 59)):
                with pytest.raises(HTTPException) as exc:
                    await crud.accept_quest(db, 1, CHAR)
                assert "03:00 МСК" in exc.value.detail
                listing = await crud.get_available_quests_for_npc(db, NPC, CHAR)
                assert listing[0]["player_status"] == "completed"
                assert listing[0]["available_again_at"] == datetime(2026, 12, 14, tzinfo=timezone.utc)
            with patch.object(crud, "_utcnow", return_value=datetime(2026, 12, 14, 0, 1)):
                listing = await crud.get_available_quests_for_npc(db, NPC, CHAR)
                assert listing[0]["player_status"] == "available"
                assert listing[0]["available_again_at"] is None
                await crud.accept_quest(db, 1, CHAR)
        assert await _rows(db, 1) == [("completed",), ("active",)]

    async def test_npc_list_status_priority(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="repeatable",
                     reward_items=[{"item_id": PELT, "quantity": 2}])
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                     completed_at=datetime(2026, 1, 1)))
        await db.commit()
        with _Gates():
            listing = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert listing[0]["player_status"] == "active"
        assert listing[0]["reward_items"] == [
            {"item_id": PELT, "quantity": 2, "item_name": "Шкура волка", "item_image": "pelt.png"}]


# ═══════════════════════════════════════════════════════════════════════════
# R5 / R13 — live collect, turn-in, reward grants
# ═══════════════════════════════════════════════════════════════════════════

class _Inventory:
    """inventory-service stand-in: the take route and the add route, by URL."""

    def __init__(self, take_status=200, add_status=200, shortages=None):
        self.take_status, self.add_status, self.shortages = take_status, add_status, shortages
        self.calls = []

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json))
        resp = MagicMock()
        if url.endswith("/items/take"):
            resp.status_code = self.take_status
            resp.json = MagicMock(return_value={"detail": "мало", "shortages": self.shortages or []})
        elif "/inventory/internal/characters/" in url:
            resp.status_code = self.add_status
        else:
            resp.status_code = 200
        return resp

    def factory(self):
        client = MagicMock()
        client.post = self.post
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)
        return MagicMock(return_value=cm)

    def takes(self):
        return [body for url, body in self.calls if url.endswith("/items/take")]

    def adds(self):
        return [body for url, body in self.calls if url.endswith("/items")]


def _route_patches(inv):
    factory = inv.factory()
    return [
        patch.object(main.httpx, "AsyncClient", factory),
        patch.object(crud.httpx, "AsyncClient", factory),
        patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)),
        patch.object(main, "_track_cumulative_stats", AsyncMock(return_value=None)),
        patch.object(main, "_auto_progress_quest", AsyncMock(return_value=None)),
        patch.object(main, "_apply_quest_fame", AsyncMock(return_value=True)),
        patch.object(main, "_apply_quest_faction", AsyncMock(return_value=True)),
        patch.object(main.reputation_read, "quest_reward_region", AsyncMock(return_value=None)),
        patch.object(main.faction_read, "in_any_faction", AsyncMock(return_value=False)),
    ]


async def _run(inv, coro_factory):
    patches = _route_patches(inv)
    for p in patches:
        p.start()
    try:
        return await coro_factory()
    finally:
        for p in reversed(patches):
            p.stop()


def _user(uid=USER):
    return SimpleNamespace(id=uid, role="user", permissions=[])


async def _complete(db, inv, qid=1):
    return await _run(inv, lambda: main.complete_quest(
        quest_id=qid, body=schemas.QuestCompleteRequest(character_id=CHAR), request=MagicMock(),
        session=db, current_user=_user()))


async def _bag(db, item_id, qty):
    await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, :q)"),
                     {"c": CHAR, "i": item_id, "q": qty})
    await db.commit()


async def _status(db, qid=1):
    return (await db.execute(text("SELECT status FROM character_quests WHERE id = :q"), {"q": qid})).scalar()


class TestCollectAndTurnIn:

    async def test_journal_counts_collect_live_from_the_bag(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 5), (12, "deliver", ORE, 2)],
                     reward_items=[{"item_id": ORE, "quantity": 1}])
        await _bag(db, PELT, 3)
        await _bag(db, PELT, 4)
        journal = await crud.get_active_quests(db, CHAR)
        collect, deliver = journal[0]["objectives"]
        assert (collect["current_count"], collect["is_completed"], collect["held"]) == (5, True, 7)
        assert (deliver["current_count"], deliver["is_completed"], deliver["held"]) == (0, False, 0)
        assert journal[0]["reward_items"][0]["item_name"] == "Руда"

    async def test_turn_in_short_of_items_is_400_and_takes_nothing(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 5)])
        await _bag(db, PELT, 2)
        inv = _Inventory()
        with pytest.raises(HTTPException) as exc:
            await _complete(db, inv)
        assert exc.value.status_code == 400
        assert exc.value.detail == "Не хватает предметов: Шкура волка (2 из 5)"
        assert inv.takes() == []
        assert await _status(db) == "active"

    async def test_turn_in_takes_the_items_with_a_per_quest_key(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 5)])
        await _bag(db, PELT, 5)
        inv = _Inventory()
        result = await _complete(db, inv)
        assert result["success"] is True
        (take,) = inv.takes()
        assert re.fullmatch(rf"quest_collect:{CHAR}:1:\d{{14}}", take["operation_key"])
        assert take["items"] == [{"item_id": PELT, "quantity": 5}]
        assert await _status(db) == "completed"

    async def test_inventory_shortage_at_take_time_keeps_the_quest_active(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 5)])
        await _bag(db, PELT, 5)
        inv = _Inventory(take_status=409, shortages=[{"item_id": PELT, "required": 5, "held": 4}])
        with pytest.raises(HTTPException) as exc:
            await _complete(db, inv)
        assert exc.value.status_code == 400 and "4 из 5" in exc.value.detail
        assert await _status(db) == "active"

    async def test_reward_items_are_granted_once_with_an_operation_key(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": PELT, "quantity": 2}])
        inv = _Inventory()
        result = await _complete(db, inv)
        assert result["pending_rewards"] == []
        assert result["message"] == "Квест выполнен! Награды получены."
        assert result["reward_items"][0]["item_name"] == "Шкура волка"
        grant_key = (await db.execute(text("SELECT grant_key FROM quest_reward_grants"))).scalar()
        assert len(grant_key) == 36, "a UUID, not the AUTO_INCREMENT id"
        assert inv.adds() == [{"item_id": PELT, "quantity": 2, "operation_key": f"quest_reward:grant:{grant_key}",
                               "check_copies": True}]  # FEAT-277: a reward is a new copy
        assert (await db.execute(text("SELECT status FROM quest_reward_grants"))).scalar() == "granted"

    async def test_failed_grant_stays_pending_and_retry_delivers_it(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": PELT, "quantity": 2}])
        result = await _complete(db, _Inventory(add_status=503))
        assert await _status(db) == "completed", "the quest is turned in even if an item is not delivered"
        assert result["message"] == main.MSG_REWARDS_PARTIAL
        assert [(g["status"], g["attempts"]) for g in result["pending_rewards"]] == [("failed", 1)]

        pending = await crud.list_reward_grants(db, CHAR)
        assert pending[0]["quest_title"] == "Квест 1" and pending[0]["item_name"] == "Шкура волка"

        inv = _Inventory()
        retry = await _run(inv, lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert retry == {"granted": [pending[0]["grant_id"]], "still_pending": []}
        assert inv.adds()[0]["operation_key"] == f"quest_reward:grant:{pending[0]['grant_key']}"

        again = _Inventory()
        await _run(again, lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert again.adds() == [], "a granted reward is never sent again"

    async def test_vanished_item_is_failed_permanent(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": 777, "quantity": 1}])
        result = await _complete(db, _Inventory(add_status=404))
        assert result["pending_rewards"][0]["status"] == "failed_permanent"
        inv = _Inventory()
        await _run(inv, lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert inv.adds() == []

    async def test_only_a_failed_permanent_grant_can_be_dismissed(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": 777, "quantity": 1}, {"item_id": PELT, "quantity": 1}])
        inv = _Inventory(add_status=404)
        result = await _complete(db, inv)
        gone, alive = result["pending_rewards"]
        await db.execute(text("UPDATE quest_reward_grants SET status = 'failed' WHERE id = :id"),
                         {"id": alive["grant_id"]})
        await db.commit()
        body = schemas.RewardRetryRequest(character_id=CHAR)
        with pytest.raises(HTTPException) as exc:
            await main.dismiss_quest_reward(alive["grant_id"], body, session=db, current_user=_user())
        assert exc.value.status_code == 409
        with pytest.raises(HTTPException) as exc:
            await main.dismiss_quest_reward(gone["grant_id"], body, session=db, current_user=_user(USER + 1))
        assert exc.value.status_code == 403
        out = await main.dismiss_quest_reward(gone["grant_id"], body, session=db, current_user=_user())
        assert out == {"grant_id": gone["grant_id"], "status": "dismissed"}
        assert [g["grant_id"] for g in await crud.list_reward_grants(db, CHAR)] == [alive["grant_id"]]
        with pytest.raises(HTTPException) as exc:
            await main.dismiss_quest_reward(999, body, session=db, current_user=_user())
        assert exc.value.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════
# R8 — custom objectives; R6 — talk_to
# ═══════════════════════════════════════════════════════════════════════════

class TestCustomAndTalkTo:

    async def test_custom_objective_toggle(self, db):
        await _quest(db, 1, [(11, "custom", None, 1), (12, "write_posts", None, 1)])
        pid = (await db.execute(text("SELECT id FROM character_quest_progress WHERE objective_id = 11"))).scalar()
        done = await crud.set_custom_objective_progress(db, pid, True)
        assert (done["is_completed"], done["current_count"]) == (True, 1)
        undone = await crud.set_custom_objective_progress(db, pid, False)
        assert (undone["is_completed"], undone["current_count"]) == (False, 0)

        other = (await db.execute(text("SELECT id FROM character_quest_progress WHERE objective_id = 12"))).scalar()
        with pytest.raises(HTTPException) as exc:
            await crud.set_custom_objective_progress(db, other, True)
        assert exc.value.status_code == 400

        await db.execute(text("UPDATE character_quests SET status = 'completed'"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await crud.set_custom_objective_progress(db, pid, True)
        assert exc.value.status_code == 404

    async def test_holders_listing(self, db):
        await _quest(db, 1, [(11, "custom", None, 1)])
        page = await crud.get_quest_progress_holders(db, 1, "Аша", 1, 20)
        assert page["total"] == 1
        assert page["items"][0]["character_name"] == "Ашари"
        assert page["items"][0]["objectives"][0]["objective_type"] == "custom"
        assert (await crud.get_quest_progress_holders(db, 1, "Никто", 1, 20))["total"] == 0

    async def test_holders_listing_counts_collect_live(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 3), (12, "custom", None, 1)])
        await _bag(db, PELT, 5)
        collect, custom = (await crud.get_quest_progress_holders(db, 1, None, 1, 20))["items"][0]["objectives"]
        assert (collect["current_count"], collect["is_completed"], collect["held"]) == (3, True, 5)
        assert (custom["current_count"], custom["is_completed"], custom["held"]) == (0, False, None)

    def test_custom_routes_require_the_quests_progress_permission(self):
        for route in main.router.routes:
            if route.path in ("/locations/admin/quests/{quest_id}/progress",
                              "/locations/admin/quests/progress/{progress_id}"):
                deps = [d.call for d in route.dependant.dependencies]
                assert any(getattr(d, "__qualname__", "").startswith("require_permission") for d in deps), route.path

    @pytest.mark.parametrize("owner, emitted", [(USER, True), (USER + 1, False)])
    async def test_talk_to_is_emitted_only_for_the_owner(self, db, owner, emitted):
        progress = AsyncMock(return_value=None)
        with patch.object(main.crud, "get_active_dialogue_for_npc", AsyncMock(return_value={"id": 1})), \
                patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)), \
                patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)), \
                patch.object(main, "_auto_progress_quest", progress):
            await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=_user(owner))
        if emitted:
            progress.assert_awaited_once_with(db, CHAR, "talk_to", 1, NPC)
        else:
            progress.assert_not_awaited()

    async def test_talk_to_is_not_emitted_when_the_gate_refuses(self, db):
        await db.execute(text("UPDATE characters SET current_location_id = 1 WHERE id = :n"), {"n": NPC})
        await db.commit()
        progress = AsyncMock(return_value=None)
        with patch.object(main.crud, "get_active_dialogue_for_npc", AsyncMock(return_value={"id": 1})), \
                patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=False)), \
                patch.object(main, "_auto_progress_quest", progress):
            with pytest.raises(HTTPException):
                await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=_user())
        progress.assert_not_awaited()

    def test_moves_no_longer_emit_visit_location(self):
        import inspect
        for fn in (main.move_and_post, main.quick_move):
            assert '"visit_location"' not in inspect.getsource(fn)
