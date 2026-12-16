"""FEAT-218 QA task #15 — gaps on top of test_quest_rework_core.py (developer tests).

* progress engine: the full event -> objective-type matrix (single route and batch), exactly N/N for
  every counting type, no movement of finished / foreign / non-active rows, the SET-order guard and an
  optional MySQL run of SQL_ADVANCE_PROGRESS (MYSQL_TEST_URL, skipped otherwise);
* batch: one transaction (a failing event rolls back the receipt too), internal token, schema bounds;
* admin save diff: reorder by id, foreign / repeated ids, target and recipient changes, raised count
  reopens, history rows untouched, partially matching legacy payload;
* lifecycle: abandoned history, legacy daily rows, the DB-level one-active-row key, consumers of
  `status='completed'` while a repeatable is active again;
* collect / turn-in: other bags and items ignored, two objectives on one item add up, stored objectives
  first, take network error; a pinned bug (items taken, completion failed -> turn-in blocked forever);
* reward grants: mixed outcomes, network error, foreign retry, no secrets in last_error;
* custom manual completion over HTTP (RBAC), talk_to probes, unauthenticated player routes;
* migration 064 repair cases + idempotency, 063 static checks.
"""

import importlib.util
import inspect
import os
import re
import sys
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead  # noqa: E402
from database import get_db  # noqa: E402

# the developers' fixtures (real aiosqlite session with the quest tables) and helpers
from test_quest_rework_core import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, NPC, ORE, OTHER_NPC, PELT, USER, WOLF_TEMPLATE,
    _Gates, _Inventory, _bag, _complete, _progress, _quest, _rows, _run, _status, _user,
    db, event_loop,
)

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CHAIN_QUEST = 77
INJECTION = "x' OR '1'='1'; DROP TABLE character_quest_progress; --"


# ═══════════════════════════════════════════════════════════════════════════
# Progress engine — the full matrix
# ═══════════════════════════════════════════════════════════════════════════

# one objective of every type the admin can create (count 2 so a single event never finishes it)
_ALL_OBJECTIVES = [
    (101, "kill_mob", WOLF_TEMPLATE, 2),
    (102, "kill_mob_any", None, 2),
    (103, "kill_mob_tier", 2, 2),          # elite
    (104, "defeat_npc", NPC, 2),
    (105, "defeat_any", None, 2),
    (106, "visit_location", 1, 2),
    (107, "write_posts", None, 2),
    (108, "write_post_in_location", 1, 2),
    (109, "write_chars", None, 2),
    (110, "write_chars_in_location", 1, 2),
    (111, "talk_to", NPC, 2),
    (112, "complete_quest", CHAIN_QUEST, 2),
    (113, "collect", PELT, 2),
    (114, "deliver", PELT, 2),
    (115, "custom", None, 2),
]
_OID = {otype: oid for oid, otype, _t, _c in _ALL_OBJECTIVES}
# FEAT-237 stage 1b: the meta of a post-counter event whose chip selected that objective
_SEL = {otype: {"quest_objective_ids": [_OID[otype]]}
        for otype in ("write_posts", "write_post_in_location", "write_chars", "write_chars_in_location")}
SEL_11 = {"quest_objective_ids": [11]}

KILL_SET = {"kill_mob", "kill_mob_any", "defeat_any"}

_MATRIX = [
    # (event_type, target_id, meta, objective types advanced by exactly one)
    ("kill_mob", WOLF_TEMPLATE, {"tier": "elite"}, KILL_SET | {"kill_mob_tier"}),
    ("kill_mob", WOLF_TEMPLATE, {"tier": "normal"}, KILL_SET),
    ("kill_mob", WOLF_TEMPLATE, None, KILL_SET),
    ("kill_mob", 99, {"tier": "elite"}, {"kill_mob_any", "defeat_any", "kill_mob_tier"}),
    ("defeat_npc", NPC, None, {"defeat_npc", "defeat_any"}),
    ("defeat_npc", OTHER_NPC, None, {"defeat_any"}),
    ("defeat_any", None, None, {"defeat_any"}),
    ("kill_mob_any", None, None, {"kill_mob_any"}),               # legacy event, kept compatible
    ("visit_location", 1, None, {"visit_location"}),
    ("visit_location", 2, None, set()),
    # FEAT-237 stage 1b: a post counter advances only the objective selected in the post (`quest_objective_ids`)
    ("write_posts", None, _SEL["write_posts"], {"write_posts"}),
    ("write_posts", None, None, set()),                            # no chip -> nothing
    ("write_post_in_location", 1, _SEL["write_post_in_location"], {"write_post_in_location"}),
    ("write_post_in_location", 2, _SEL["write_post_in_location"], set()),
    ("write_chars", None, _SEL["write_chars"], {"write_chars"}),
    ("write_chars", None, _SEL["write_posts"], set()),             # a chip of another objective
    ("write_chars_in_location", 1, _SEL["write_chars_in_location"], {"write_chars_in_location"}),
    ("write_chars_in_location", 2, _SEL["write_chars_in_location"], set()),
    ("talk_to", NPC, None, {"talk_to"}),
    ("talk_to", OTHER_NPC, None, set()),
    ("complete_quest", CHAIN_QUEST, None, {"complete_quest"}),
    ("complete_quest", CHAIN_QUEST + 1, None, set()),
    ("collect", PELT, None, set()),
    ("deliver", PELT, None, set()),
    ("custom", None, None, set()),
    ("kill", WOLF_TEMPLATE, None, set()),                         # removed type
    ("no_such_event", None, None, set()),
    (INJECTION, WOLF_TEMPLATE, None, set()),                      # injection-like event name
]


async def _all_progress(db):
    rows = (await db.execute(text(
        "SELECT objective_id, current_count, is_completed FROM character_quest_progress"))).fetchall()
    return {int(r[0]): (int(r[1]), bool(r[2])) for r in rows}


class TestEventMatrix:

    @pytest.mark.parametrize("path", ["single", "batch"])
    @pytest.mark.parametrize("event_type, target, meta, advanced", _MATRIX,
                             ids=[f"{m[0][:24]}-{m[1]}-{(m[2] or {}).get('tier')}" for m in _MATRIX])
    async def test_one_event_advances_exactly_the_matching_types(self, db, path, event_type, target, meta,
                                                                 advanced):
        await _quest(db, 1, _ALL_OBJECTIVES)
        if path == "single":
            await crud.auto_progress_quests(db, CHAR, event_type, 1, target, meta)
        else:
            await crud.process_quest_event_batch(db, None, [
                {"character_id": CHAR, "event_type": event_type, "target_id": target, "meta": meta}])
        state = await _all_progress(db)
        for otype, oid in _OID.items():
            expected = (1, False) if otype in advanced else (0, False)
            assert state[oid] == expected, otype

    async def test_null_target_means_any(self, db):
        await _quest(db, 1, [(11, "defeat_npc", None, 5), (12, "visit_location", None, 5),
                             (13, "talk_to", None, 5)])
        await crud.auto_progress_quests(db, CHAR, "defeat_npc", 1, OTHER_NPC)
        await crud.auto_progress_quests(db, CHAR, "visit_location", 1, 2)
        await crud.auto_progress_quests(db, CHAR, "talk_to", 1, OTHER_NPC)
        assert await _all_progress(db) == {11: (1, False), 12: (1, False), 13: (1, False)}


# objective type -> one event that advances it by 1
_COUNTING = [
    ("kill_mob", WOLF_TEMPLATE, ("kill_mob", WOLF_TEMPLATE, {"tier": "normal"})),
    ("kill_mob_any", None, ("kill_mob", WOLF_TEMPLATE, {"tier": "normal"})),
    ("kill_mob_tier", 3, ("kill_mob", WOLF_TEMPLATE, {"tier": "boss"})),
    ("defeat_npc", NPC, ("defeat_npc", NPC, None)),
    ("defeat_any", None, ("defeat_any", None, None)),
    ("visit_location", 1, ("visit_location", 1, None)),
    # FEAT-237 stage 1b: counters only with the objective selected in the post
    ("write_posts", None, ("write_posts", None, {"quest_objective_ids": [11]})),
    ("write_post_in_location", 1, ("write_post_in_location", 1, {"quest_objective_ids": [11]})),
    ("write_chars", None, ("write_chars", None, {"quest_objective_ids": [11]})),
    ("write_chars_in_location", 1, ("write_chars_in_location", 1, {"quest_objective_ids": [11]})),
    ("talk_to", NPC, ("talk_to", NPC, None)),
    ("complete_quest", CHAIN_QUEST, ("complete_quest", CHAIN_QUEST, None)),
]


class TestExactlyNofN:

    @pytest.mark.parametrize("otype, target, ev", _COUNTING, ids=[c[0] for c in _COUNTING])
    async def test_every_counting_type_reaches_n_of_n(self, db, otype, target, ev):
        await _quest(db, 1, [(11, otype, target, 3)])
        event_type, ev_target, meta = ev
        for expected in ((1, False), (2, False), (3, True), (3, True)):
            await crud.auto_progress_quests(db, CHAR, event_type, 1, ev_target, meta)
            assert await _progress(db, 11) == expected

    async def test_write_chars_window_below_target_is_not_flagged(self, db):
        """The old bug: a post ending in [target-inc, target-1] flagged the objective done below target."""
        await _quest(db, 1, [(11, "write_chars", None, 100, 40, False)])
        await crud.auto_progress_quests(db, CHAR, "write_chars", 50, meta=SEL_11)
        assert await _progress(db, 11) == (90, False)
        await crud.auto_progress_quests(db, CHAR, "write_chars", 9, meta=SEL_11)
        assert await _progress(db, 11) == (99, False)
        await crud.auto_progress_quests(db, CHAR, "write_chars", 1, meta=SEL_11)
        assert await _progress(db, 11) == (100, True)

    async def test_returned_updates_match_the_stored_rows(self, db):
        await _quest(db, 1, [(11, "kill_mob_any", None, 2, 1, False)])
        updated = await crud.auto_progress_quests(db, CHAR, "kill_mob", 1, WOLF_TEMPLATE, {"tier": "normal"})
        assert updated == [{"objective_id": 11, "objective_type": "kill_mob_any", "current_count": 2,
                            "target_count": 2, "is_completed": True,
                            # FEAT-219 notification collector fields
                            "character_id": CHAR, "character_quest_id": 1, "quest_id": 1,
                            "description": "Задача 11", "just_completed": True}]

    async def test_finished_foreign_and_inactive_rows_never_move(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 3)])
        await _quest(db, 2, [(21, "write_posts", None, 3)])
        await _quest(db, 3, [(31, "write_posts", None, 3)])
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 2"))
        await db.execute(text("UPDATE character_quests SET status = 'abandoned' WHERE id = 3"))
        # an active quest of ANOTHER character
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (9, 555, 1, 'active')"))
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, "
                              "current_count, is_completed) VALUES (9, 11, 0, 0)"))
        await db.commit()
        await crud.auto_progress_quests(db, CHAR, "write_posts", 1, meta={"quest_objective_ids": [11, 21, 31]})
        assert await _progress(db, 11, cq=1) == (1, False)
        assert await _progress(db, 21) == (0, False)
        assert await _progress(db, 31) == (0, False)
        assert await _progress(db, 11, cq=9) == (0, False), "another character's row"

    async def test_zero_or_negative_increment_does_nothing(self, db):
        await _quest(db, 1, [(11, "write_chars", None, 10)])
        assert await crud.auto_progress_quests(db, CHAR, "write_chars", 0, meta=SEL_11) == []
        assert await crud.auto_progress_quests(db, CHAR, "write_chars", -5, meta=SEL_11) == []
        assert await _progress(db, 11) == (0, False)


# ═══════════════════════════════════════════════════════════════════════════
# SQL_ADVANCE_PROGRESS order guard + optional MySQL run
# ═══════════════════════════════════════════════════════════════════════════

def _set_assignment_order(sql: str):
    set_clause = re.split(r"\bWHERE\b", re.split(r"\bSET\b", sql, maxsplit=1)[1], maxsplit=1)[0]
    return re.findall(r"(?m)^\s*(?:SET\s+)?(\w+)\s*=", "SET " + set_clause)


class TestOrderGuard:

    def test_advance_assigns_is_completed_first_and_both_columns_exactly_once(self):
        assert _set_assignment_order(str(crud.SQL_ADVANCE_PROGRESS.text)) == ["is_completed", "current_count"]

    def test_advance_is_portable_and_guarded(self):
        sql = str(crud.SQL_ADVANCE_PROGRESS.text)
        assert "LEAST" not in sql.upper(), "LEAST() is not portable to SQLite"
        where = sql.split("WHERE", 1)[1]
        assert "id = :pid" in where and "is_completed = 0" in where

    def test_admin_clamp_assigns_is_completed_first_too(self):
        src = inspect.getsource(crud._sync_quest_objectives)
        clamp = src[src.index("for oid, target_count in clamps"):]
        assert clamp.index("is_completed  = CASE") < clamp.index("current_count = CASE")

    def test_every_progress_write_uses_the_shared_statement(self):
        for fn in (crud.update_quest_progress, crud._advance_matching_objectives):
            src = inspect.getsource(fn)
            assert "SQL_ADVANCE_PROGRESS" in src, fn.__name__
            assert "UPDATE character_quest_progress" not in src, fn.__name__


MYSQL_TEST_URL = os.environ.get("MYSQL_TEST_URL")

# the pre-FEAT-218 statement, to prove the MySQL run would catch a regression
_OLD_ADVANCE = text("""
    UPDATE character_quest_progress
    SET current_count = LEAST(current_count + :inc, :target),
        is_completed  = CASE WHEN current_count + :inc >= :target THEN 1 ELSE 0 END
    WHERE id = :pid AND is_completed = 0
""")


@pytest.mark.skipif(not MYSQL_TEST_URL, reason="MYSQL_TEST_URL not set (optional MySQL run)")
class TestMySQLOrder:
    """Runs against a real MySQL in ONE connection on a TEMPORARY table that shadows the real
    character_quest_progress for that connection only — no real row is read or written; the
    temporary table disappears with the connection (and is dropped explicitly)."""

    async def _run(self, statement, rows, inc, target):
        from sqlalchemy.ext.asyncio import create_async_engine
        from sqlalchemy.pool import NullPool
        engine = create_async_engine(MYSQL_TEST_URL, poolclass=NullPool)
        try:
            async with engine.connect() as conn:
                await conn.execute(text(
                    "CREATE TEMPORARY TABLE character_quest_progress "
                    "(id INT PRIMARY KEY, current_count INT NOT NULL, is_completed TINYINT NOT NULL)"))
                try:
                    for pid, (count, done) in rows.items():
                        await conn.execute(text("INSERT INTO character_quest_progress VALUES (:i, :c, :d)"),
                                           {"i": pid, "c": count, "d": int(done)})
                    for pid in rows:
                        await conn.execute(statement, {"inc": inc, "target": target, "pid": pid})
                    out = (await conn.execute(text(
                        "SELECT id, current_count, is_completed FROM character_quest_progress ORDER BY id"))).fetchall()
                    return {int(r[0]): (int(r[1]), bool(r[2])) for r in out}
                finally:
                    await conn.execute(text("DROP TEMPORARY TABLE IF EXISTS character_quest_progress"))
                    await conn.rollback()
        finally:
            await engine.dispose()

    async def test_new_statement_is_exact_on_mysql(self):
        result = await self._run(crud.SQL_ADVANCE_PROGRESS,
                                 {1: (0, False), 2: (3, False), 3: (4, False), 4: (5, True)}, 1, 5)
        assert result == {1: (1, False), 2: (4, False), 3: (5, True), 4: (5, True)}

    async def test_old_statement_reproduces_the_n_minus_1_bug_on_mysql(self):
        """Sanity check of the harness: the pre-fix order flags 4/5 done on MySQL."""
        result = await self._run(_OLD_ADVANCE, {1: (3, False)}, 1, 5)
        assert result == {1: (4, True)}

    async def test_big_increment_clamps_on_mysql(self):
        assert await self._run(crud.SQL_ADVANCE_PROGRESS, {1: (40, False)}, 50, 100) == {1: (90, False)}
        assert await self._run(crud.SQL_ADVANCE_PROGRESS, {1: (90, False)}, 5000, 100) == {1: (100, True)}


# ═══════════════════════════════════════════════════════════════════════════
# Batch + receipts
# ═══════════════════════════════════════════════════════════════════════════

class TestBatch:

    async def test_mixed_characters_in_one_batch(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 3)])
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (9, 555, 1, 'active')"))
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, "
                              "current_count, is_completed) VALUES (9, 11, 0, 0)"))
        await db.commit()
        result = await crud.process_quest_event_batch(db, "battle:1", [
            {"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11},
            {"character_id": 555, "event_type": "write_posts", "meta": SEL_11},
            {"character_id": 555, "event_type": "write_posts", "meta": SEL_11},
            {"character_id": 777, "event_type": "write_posts", "meta": SEL_11},   # no quests at all
        ])
        assert result == {"duplicate": False, "updated": 3, "skipped": 0}
        assert await _progress(db, 11, cq=1) == (1, False)
        assert await _progress(db, 11, cq=9) == (2, False)

    async def test_a_failing_event_rolls_back_the_whole_batch_and_its_receipt(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 5)])
        real = crud._advance_matching_objectives
        calls = {"n": 0}

        async def _flaky(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("db gone")
            return await real(*a, **kw)

        with patch.object(crud, "_advance_matching_objectives", _flaky), pytest.raises(RuntimeError):
            await crud.process_quest_event_batch(db, "battle:5", [
                {"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11},
                {"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11}])
        await db.rollback()   # what the request session does on the way out
        assert await _progress(db, 11) == (0, False)
        assert (await db.execute(text("SELECT COUNT(*) FROM quest_event_receipts"))).scalar() == 0
        retry = await crud.process_quest_event_batch(db, "battle:5", [
            {"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11},
            {"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11}])
        assert retry == {"duplicate": False, "updated": 2, "skipped": 0}
        assert await _progress(db, 11) == (2, False)

    async def test_without_a_source_key_nothing_is_deduplicated(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 5)])
        for _ in range(2):
            await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11}])
        assert await _progress(db, 11) == (2, False)
        assert (await db.execute(text("SELECT COUNT(*) FROM quest_event_receipts"))).scalar() == 0

    async def test_injection_like_source_key_is_stored_verbatim(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 5)])
        key = "battle:1'); DELETE FROM quest_event_receipts; --"
        await crud.process_quest_event_batch(db, key, [{"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11}])
        again = await crud.process_quest_event_batch(db, key, [{"character_id": CHAR, "event_type": "write_posts", "meta": SEL_11}])
        assert again["duplicate"] is True
        assert (await db.execute(text("SELECT source_key FROM quest_event_receipts"))).scalar() == key

    def test_schema_bounds(self):
        ok = schemas.QuestProgressBatchRequest(
            events=[{"character_id": 1, "event_type": "write_posts"}] * schemas.QUEST_EVENT_BATCH_MAX)
        assert len(ok.events) == 500 == schemas.QUEST_EVENT_BATCH_MAX
        schemas.QuestAutoProgressRequest(character_id=1, event_type="write_chars", increment=1_000_000)
        for bad in (-1, 1_000_001):
            with pytest.raises(ValidationError):
                schemas.QuestAutoProgressRequest(character_id=1, event_type="write_chars", increment=bad)
        with pytest.raises(ValidationError):
            schemas.QuestProgressBatchRequest(source_key="", events=[{"character_id": 1, "event_type": "a"}])


# ── the internal routes over HTTP ────────────────────────────────────────────

TOKEN = "qa-internal-token"
BATCH_URL = "/locations/quests/internal/auto-progress/batch"
_BATCH_BODY = {"source_key": "battle:9", "events": [{"character_id": CHAR, "event_type": "kill_mob",
                                                    "target_id": WOLF_TEMPLATE, "meta": {"tier": "normal"}}]}


async def _fake_db():
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    yield session


@pytest.fixture()
def http(monkeypatch):
    monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", TOKEN)
    main.app.dependency_overrides[get_db] = _fake_db
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


class TestBatchRoute:

    @pytest.mark.parametrize("headers, env, status", [
        ({}, TOKEN, 401), ({"X-Internal-Token": "wrong"}, TOKEN, 401),
        ({"X-Internal-Token": TOKEN + "x"}, TOKEN, 401), ({"X-Internal-Token": ""}, "", 503),
    ])
    def test_rejected_without_the_token_and_nothing_runs(self, http, monkeypatch, headers, env, status):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", env)
        batch = AsyncMock(return_value={"duplicate": False, "updated": 0})
        with patch.object(main.crud, "process_quest_event_batch", batch):
            resp = http.post(BATCH_URL, json=_BATCH_BODY, headers=headers)
        assert resp.status_code == status
        batch.assert_not_awaited()

    def test_accepted_with_the_token(self, http):
        batch = AsyncMock(return_value={"duplicate": True, "updated": 0})
        with patch.object(main.crud, "process_quest_event_batch", batch):
            resp = http.post(BATCH_URL, json=_BATCH_BODY, headers={"X-Internal-Token": TOKEN})
        assert resp.status_code == 200 and resp.json() == {"duplicate": True, "updated": 0, "skipped": 0}
        assert batch.await_args.args[1] == "battle:9"

    @pytest.mark.parametrize("body", [
        {"events": []},
        {"events": [{"character_id": 1, "event_type": "write_posts"}] * 501},
        {"source_key": "k" * 129, "events": [{"character_id": 1, "event_type": "write_posts"}]},
        {"events": [{"character_id": 1, "event_type": "write_posts", "increment": 0}]},
        {"events": [{"character_id": "1; DROP TABLE quests", "event_type": "write_posts"}]},
    ])
    def test_bad_bodies_are_422(self, http, body):
        batch = AsyncMock()
        with patch.object(main.crud, "process_quest_event_batch", batch):
            resp = http.post(BATCH_URL, json=body, headers={"X-Internal-Token": TOKEN})
        assert resp.status_code == 422
        batch.assert_not_awaited()


# ═══════════════════════════════════════════════════════════════════════════
# Admin save — diff edge cases
# ═══════════════════════════════════════════════════════════════════════════

def _obj(oid, otype, target, count, npc=None, sort=0):
    payload = {"description": f"Задача {oid}", "objective_type": otype, "target_id": target,
               "target_npc_id": npc, "target_count": count, "sort_order": sort}
    if oid is not None:
        payload["id"] = oid
    return payload


async def _add_history_row(db, qid, oid, count, done, cq_id=900, status="completed"):
    await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                          "VALUES (:id, :c, :q, :s)"), {"id": cq_id, "c": CHAR, "q": qid, "s": status})
    await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, "
                          "current_count, is_completed) VALUES (:cq, :o, :n, :d)"),
                     {"cq": cq_id, "o": oid, "n": count, "d": int(done)})
    await db.commit()


class TestAdminDiff:

    async def test_reordered_payload_keeps_progress_by_id(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False), (12, "write_posts", None, 4, 2, False)])
        await crud.update_quest(db, 1, {"objectives": [_obj(12, "write_posts", None, 4, sort=0),
                                                       _obj(11, "kill_mob", WOLF_TEMPLATE, 5, sort=1)]})
        assert await _progress(db, 11) == (3, False)
        assert await _progress(db, 12) == (2, False)

    async def test_target_change_resets_only_that_objective(self, db):
        await db.execute(text("INSERT INTO mob_templates VALUES (5)"))
        await db.commit()
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False), (12, "write_posts", None, 4, 2, False)])
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob", 5, 5), _obj(12, "write_posts", None, 4)]})
        assert await _progress(db, 11) == (0, False)
        assert await _progress(db, 12) == (2, False)

    async def test_deliver_recipient_change_resets(self, db):
        await _quest(db, 1, [(11, "deliver", PELT, 2, 2, True)])
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "deliver", PELT, 2, npc=OTHER_NPC)]})
        assert await _progress(db, 11) == (0, False)

    async def test_raised_count_reopens_a_finished_objective(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 5, True)])
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob", WOLF_TEMPLATE, 8)]})
        assert await _progress(db, 11) == (5, False)
        await crud.auto_progress_quests(db, CHAR, "kill_mob", 3, WOLF_TEMPLATE, {"tier": "normal"})
        assert await _progress(db, 11) == (8, True)

    async def test_history_rows_are_never_rewritten(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False)])
        await _add_history_row(db, 1, 11, 5, True)
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob", WOLF_TEMPLATE, 2)]})
        assert await _progress(db, 11, cq=900) == (5, True), "a completed quest keeps its record"
        assert await _progress(db, 11, cq=1) == (2, True)
        await crud.update_quest(db, 1, {"objectives": [_obj(11, "kill_mob_any", None, 2)]})
        assert await _progress(db, 11, cq=900) == (5, True)
        assert await _progress(db, 11, cq=1) == (0, False)

    async def test_new_objective_rows_only_for_active_holders(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)])
        await _add_history_row(db, 1, 11, 1, True, cq_id=900, status="completed")
        await _add_history_row(db, 1, 11, 0, False, cq_id=901, status="abandoned")
        quest = await crud.update_quest(db, 1, {"objectives": [_obj(11, "write_posts", None, 1),
                                                               _obj(None, "write_chars", None, 100)]})
        new_id = [o.id for o in quest.objectives if o.objective_type == "write_chars"][0]
        rows = (await db.execute(text("SELECT character_quest_id FROM character_quest_progress "
                                      "WHERE objective_id = :o"), {"o": new_id})).fetchall()
        assert [r[0] for r in rows] == [1]

    async def test_ids_of_another_quest_or_repeated_ids_are_new_objectives(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 4, 2, False)])
        await _quest(db, 2, [(21, "write_posts", None, 4, 3, False)])
        quest = await crud.update_quest(db, 1, {"objectives": [
            _obj(11, "write_posts", None, 4), _obj(11, "write_posts", None, 4), _obj(21, "write_posts", None, 4)]})
        assert len(quest.objectives) == 3
        assert await _progress(db, 11) == (2, False)
        assert await _progress(db, 21) == (3, False), "the other quest's objective is untouched"
        other = (await db.execute(text("SELECT quest_id FROM quest_objectives WHERE id = 21"))).scalar()
        assert other == 2

    async def test_legacy_payload_partial_match(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False), (12, "write_posts", None, 4, 2, False)])
        legacy = [_obj(None, "write_posts", None, 4), _obj(None, "write_chars", None, 10)]
        quest = await crud.update_quest(db, 1, {"objectives": legacy})
        assert sorted(o.objective_type for o in quest.objectives) == ["write_chars", "write_posts"]
        assert await _progress(db, 12) == (2, False), "matched by (type, target)"
        assert await _progress(db, 11) is None, "unmatched existing objective removed"

    async def test_objectives_absent_or_null_are_untouched(self, db):
        await _quest(db, 1, [(11, "kill_mob", WOLF_TEMPLATE, 5, 3, False)])
        await crud.update_quest(db, 1, {"objectives": None, "reward_exp": 50})
        await crud.update_quest(db, 1, {"title": "Другое"})
        assert await _progress(db, 11) == (3, False)

    async def test_injection_like_description_is_stored_verbatim(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 4, 2, False)])
        obj = _obj(11, "write_posts", None, 4)
        obj["description"] = INJECTION + " <script>alert(1)</script>"
        await crud.update_quest(db, 1, {"objectives": [obj]})
        stored = (await db.execute(text("SELECT description FROM quest_objectives WHERE id = 11"))).scalar()
        assert stored == obj["description"]
        assert await _progress(db, 11) == (2, False)

    def test_count_bounds_and_whitelist(self):
        for count in (0, 100_001):
            with pytest.raises(ValidationError):
                schemas.QuestObjectiveCreate(description="d", objective_type="write_posts", target_count=count)
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(description="d", objective_type=INJECTION, target_count=1)
        assert schemas.QuestObjectiveCreate(description="d", objective_type="write_posts",
                                            target_count=100_000).target_count == 100_000


# ═══════════════════════════════════════════════════════════════════════════
# Lifecycle: history, daily, repeatable, the DB-level active key
# ═══════════════════════════════════════════════════════════════════════════

class TestLifecycle:

    async def test_db_key_allows_history_but_one_active_row(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], active_cq=False)
        for status in ("completed", "completed", "abandoned", "active"):
            db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status=status))
            await db.commit()
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="active"))
        with pytest.raises(IntegrityError):
            await db.commit()
        await db.rollback()
        # another character may hold the same quest active
        db.add(models.CharacterQuest(character_id=555, quest_id=1, status="active"))
        await db.commit()

    async def test_abandoned_standard_quest_can_be_retaken_and_keeps_the_row(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)])
        assert await crud.abandon_quest(db, CHAR, 1) is True
        with _Gates():
            await crud.accept_quest(db, 1, CHAR)
        assert await _rows(db, 1) == [("abandoned",), ("active",)]

    async def test_daily_legacy_row_without_completed_at_and_abandoned_today_do_not_block(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="daily", active_cq=False)
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed", completed_at=None))
        await db.commit()
        with _Gates(), patch.object(crud, "_utcnow", return_value=datetime(2026, 12, 13, 12, 0)):
            await crud.accept_quest(db, 1, CHAR)
            await crud.abandon_quest(db, CHAR, 1)
            await crud.accept_quest(db, 1, CHAR)
        assert await _rows(db, 1) == [("completed",), ("abandoned",), ("active",)]

    async def test_daily_boundary_is_utc_midnight(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="daily", active_cq=False)
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                     completed_at=datetime(2026, 12, 12, 23, 59, 59)))
        await db.commit()
        with _Gates(), patch.object(crud, "_utcnow", return_value=datetime(2026, 12, 13, 0, 0, 0)):
            await crud.accept_quest(db, 1, CHAR)
        assert await _rows(db, 1) == [("completed",), ("active",)]

    async def test_reaccepted_repeatable_starts_from_zero_and_keeps_old_progress(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 2, 2, True)], quest_type="repeatable")
        await db.execute(text("UPDATE character_quests SET status = 'completed', completed_at = '2026-01-01' "
                              "WHERE id = 1"))
        await db.commit()
        with _Gates():
            cq = await crud.accept_quest(db, 1, CHAR)
        assert await _progress(db, 11, cq=1) == (2, True)
        assert await _progress(db, 11, cq=cq.id) == (0, False)
        await crud.auto_progress_quests(db, CHAR, "write_posts", 1, meta=SEL_11)
        assert await _progress(db, 11, cq=1) == (2, True), "history never advances"
        assert await _progress(db, 11, cq=cq.id) == (1, False)

    async def test_completion_consumers_stay_true_while_a_repeatable_is_active_again(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], quest_type="repeatable", active_cq=False)
        for _ in range(2):
            db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="completed",
                                         completed_at=datetime(2026, 1, 1)))
        db.add(models.CharacterQuest(character_id=CHAR, quest_id=1, status="active"))
        await db.commit()
        assert await main.check_quest_completed_internal(character_id=CHAR, quest_id=1, session=db) == \
            {"completed": True}
        assert await main.get_completed_quest_count_internal(character_id=CHAR, session=db) == {"count": 2}
        listing_status = None
        with _Gates():
            listing_status = (await crud.get_available_quests_for_npc(db, NPC, CHAR))[0]["player_status"]
        assert listing_status == "active"

    async def test_inactive_or_unknown_quest_cannot_be_accepted(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1)], active_cq=False)
        await db.execute(text("UPDATE quests SET is_active = 0"))
        await db.commit()
        with _Gates():
            for qid in (1, 999):
                with pytest.raises(HTTPException) as exc:
                    await crud.accept_quest(db, qid, CHAR)
                assert exc.value.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════
# Collect / turn-in
# ═══════════════════════════════════════════════════════════════════════════

class _BrokenTake(_Inventory):
    async def post(self, url, json=None, headers=None):
        if url.endswith("/items/take"):
            self.calls.append((url, json))
            raise httpx.ConnectError("down")
        return await super().post(url, json=json, headers=headers)


class TestCollect:

    async def test_only_own_bag_and_the_target_item_count(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 3)])
        await _bag(db, ORE, 10)
        await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) "
                              "VALUES (555, :i, 10)"), {"i": PELT})
        await db.commit()
        await _bag(db, PELT, 1)
        objective = (await crud.get_active_quests(db, CHAR))[0]["objectives"][0]
        assert (objective["current_count"], objective["is_completed"], objective["held"]) == (1, False, 1)

    async def test_two_collect_objectives_on_one_item_add_up(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 2), (12, "collect", PELT, 3)])
        await _bag(db, PELT, 4)
        check = await crud.check_quest_completable(db, CHAR, 1)
        assert check["all_completed"] is False
        assert check["shortages"] == [{"item_id": PELT, "required": 5, "held": 4}]
        await _bag(db, PELT, 1)
        check = await crud.check_quest_completable(db, CHAR, 1)
        assert check["all_completed"] is True
        assert check["collect_items"] == [{"item_id": PELT, "quantity": 5}]

    async def test_collect_events_never_touch_the_stored_row(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 2)])
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, "event_type": "collect",
                                                         "target_id": PELT, "increment": 5}])
        assert await _progress(db, 11) == (0, False)

    async def test_unfinished_stored_objectives_refuse_before_any_take(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 1), (12, "write_posts", None, 2, 1, False)])
        await _bag(db, PELT, 5)
        inv = _Inventory()
        with pytest.raises(HTTPException) as exc:
            await _complete(db, inv)
        assert (exc.value.status_code, exc.value.detail) == (400, "Не все задачи выполнены")
        assert inv.calls == []

    async def test_take_network_error_is_502_and_the_quest_stays_active(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 2)])
        await _bag(db, PELT, 2)
        inv = _BrokenTake()
        with pytest.raises(HTTPException) as exc:
            await _complete(db, inv)
        assert exc.value.status_code == 502
        assert await _status(db) == "active"

    async def test_take_refused_without_shortages_is_502(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 2)])
        await _bag(db, PELT, 2)
        with pytest.raises(HTTPException) as exc:
            await _complete(db, _Inventory(take_status=500))
        assert exc.value.status_code == 502
        assert await _status(db) == "active"

    async def test_no_active_quest_is_404(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], active_cq=False)
        with pytest.raises(HTTPException) as exc:
            await _complete(db, _Inventory())
        assert exc.value.status_code == 404

    async def test_foreign_character_cannot_turn_in(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)])
        inv = _Inventory()
        with pytest.raises(HTTPException) as exc:
            await _run(inv, lambda: main.complete_quest(
                quest_id=1, body=schemas.QuestCompleteRequest(character_id=CHAR), request=MagicMock(),
                session=db, current_user=_user(USER + 1)))
        assert exc.value.status_code == 403
        assert await _status(db) == "active"

    # FEAT-218 fix: a "take sent" marker is committed before the take; a retry skips the bag pre-check and
    # replays the take with the same key (inventory-service gives back the original result, nothing taken twice).
    async def test_failure_after_the_take_does_not_lock_the_quest_forever(self, db):
        await _quest(db, 1, [(11, "collect", PELT, 2)])
        await db.execute(text("UPDATE quests SET reward_currency = 10"))
        await db.commit()
        await _bag(db, PELT, 2)
        first = _Inventory()
        with patch.object(main.crud, "pay_character", AsyncMock(side_effect=RuntimeError("db gone"))), \
                pytest.raises(RuntimeError):
            await _complete(db, first)
        await db.rollback()
        (take,) = first.takes()
        assert take["operation_key"].startswith(f"quest_collect:{CHAR}:1:")
        assert take["items"] == [{"item_id": PELT, "quantity": 2}]
        assert await _status(db) == "active"
        # inventory-service did take the items (its receipt for that collect key exists)
        await db.execute(text("DELETE FROM character_inventory"))
        await db.commit()
        result, refusal = None, None
        with patch.object(main.crud, "pay_character", AsyncMock(return_value=10)), \
                patch.object(main.crud, "format_gold", AsyncMock(return_value="10")):
            try:
                result = await _complete(db, _Inventory())   # inventory would replay the take (200)
            except HTTPException as exc:
                refusal = exc.detail
        assert result is not None, f"turn-in blocked after the items were taken: {refusal}"


# ═══════════════════════════════════════════════════════════════════════════
# Reward grants
# ═══════════════════════════════════════════════════════════════════════════

class _PerItemInventory(_Inventory):
    """add: 503 for `fail_items`, a network error for `drop_items`, 200 otherwise."""

    def __init__(self, fail_items=(), drop_items=()):
        super().__init__()
        self.fail_items, self.drop_items = set(fail_items), set(drop_items)

    async def post(self, url, json=None, headers=None):
        if url.endswith("/items") and json and json.get("item_id") in self.drop_items:
            self.calls.append((url, json))
            raise httpx.ReadTimeout("slow")
        resp = await super().post(url, json=json, headers=headers)
        if url.endswith("/items") and json and json.get("item_id") in self.fail_items:
            resp.status_code = 503
        return resp


async def _grants(db):
    rows = (await db.execute(text(
        "SELECT item_id, status, attempts, last_error FROM quest_reward_grants ORDER BY id"))).fetchall()
    return [tuple(r) for r in rows]


class TestRewardGrants:

    async def test_mixed_outcomes_only_the_failed_one_stays_open(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": PELT, "quantity": 1}, {"item_id": ORE, "quantity": 3}])
        result = await _complete(db, _PerItemInventory(fail_items={ORE}))
        assert result["message"] == main.MSG_REWARDS_PARTIAL
        assert [(g["item_id"], g["status"]) for g in result["pending_rewards"]] == [(ORE, "failed")]
        assert await _grants(db) == [(PELT, "granted", 1, None), (ORE, "failed", 1, "HTTP 503")]

    async def test_network_error_is_failed_with_the_exception_name_only(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete(db, _PerItemInventory(drop_items={PELT}))
        assert await _grants(db) == [(PELT, "failed", 1, "ReadTimeout")]
        # a second failing retry counts the attempt; a working one grants
        await _run(_PerItemInventory(fail_items={PELT}), lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert await _grants(db) == [(PELT, "failed", 2, "HTTP 503")]
        inv = _Inventory()
        out = await _run(inv, lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert out["still_pending"] == [] and len(out["granted"]) == 1
        assert (await _grants(db))[0][:3] == (PELT, "granted", 3)

    async def test_last_error_never_carries_the_internal_token(self, db, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "super-secret-token")
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete(db, _PerItemInventory(fail_items={PELT}))
        assert all("secret" not in (g[3] or "") for g in await _grants(db))

    async def test_mark_never_downgrades_a_granted_row(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete(db, _Inventory())
        gid = (await db.execute(text("SELECT id FROM quest_reward_grants"))).scalar()
        await crud.mark_reward_grant(db, gid, crud.REWARD_GRANT_FAILED, "late failure")
        await db.commit()
        assert (await _grants(db))[0][:2] == (PELT, "granted")

    async def test_retry_for_a_foreign_character_is_403_and_sends_nothing(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete(db, _Inventory(add_status=503))
        inv = _Inventory()
        with pytest.raises(HTTPException) as exc:
            await _run(inv, lambda: main.retry_quest_rewards(
                body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user(USER + 1)))
        assert exc.value.status_code == 403
        assert inv.adds() == []

    async def test_pending_list_is_private(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete(db, _Inventory(add_status=503))
        mine = await main.get_pending_quest_rewards(character_id=CHAR, session=db, current_user=_user())
        assert [g["status"] for g in mine] == ["failed"]
        for stranger in (None, _user(USER + 1)):
            with pytest.raises(HTTPException) as exc:
                await main.get_pending_quest_rewards(character_id=CHAR, session=db, current_user=stranger)
            assert exc.value.status_code == 403

    async def test_no_reward_items_no_grant_rows(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)])
        inv = _Inventory()
        result = await _complete(db, inv)
        assert result["pending_rewards"] == [] and inv.adds() == []
        assert await _grants(db) == []


# ═══════════════════════════════════════════════════════════════════════════
# custom (manual completion) — RBAC over HTTP; talk_to probes; unauthenticated routes
# ═══════════════════════════════════════════════════════════════════════════

def _as(user):
    main.app.dependency_overrides[main.get_current_user_via_http] = lambda: user


@pytest.fixture()
def player_http():
    main.app.dependency_overrides[get_db] = _fake_db
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


ADMIN_TOGGLE = "/locations/admin/quests/progress/345"
ADMIN_HOLDERS = "/locations/admin/quests/1/progress"


class TestCustomRBAC:

    def test_no_token_is_401(self, player_http):
        assert player_http.post(ADMIN_TOGGLE, json={"completed": True}).status_code == 401
        assert player_http.get(ADMIN_HOLDERS).status_code == 401

    @pytest.mark.parametrize("role, perms", [
        ("user", []), ("editor", []), ("moderator", []), ("admin", ["quests:read"]),
    ])
    def test_without_quests_progress_is_403_and_nothing_changes(self, player_http, role, perms):
        _as(UserRead(id=1, username="u", role=role, permissions=perms))
        toggle = AsyncMock()
        with patch.object(main.crud, "set_custom_objective_progress", toggle):
            assert player_http.post(ADMIN_TOGGLE, json={"completed": True}).status_code == 403
            assert player_http.get(ADMIN_HOLDERS).status_code == 403
        toggle.assert_not_awaited()

    @pytest.mark.parametrize("role", ["moderator", "admin"])
    def test_with_quests_progress_it_works(self, player_http, role):
        _as(UserRead(id=1, username="m", role=role, permissions=["quests:progress"]))
        row = {"progress_id": 345, "objective_id": 77, "description": "Отыгрыш", "objective_type": "custom",
               "current_count": 1, "target_count": 1, "is_completed": True}
        toggle = AsyncMock(return_value=row)
        with patch.object(main.crud, "set_custom_objective_progress", toggle):
            resp = player_http.post(ADMIN_TOGGLE, json={"completed": True})
        assert resp.status_code == 200 and resp.json()["is_completed"] is True
        assert toggle.await_args.args[1:] == (345, True)

    @pytest.mark.parametrize("query", ["page_size=101", "page=0", "search=" + "я" * 101])
    def test_holder_listing_bounds(self, player_http, query):
        _as(UserRead(id=1, username="m", role="moderator", permissions=["quests:progress"]))
        assert player_http.get(f"{ADMIN_HOLDERS}?{query}").status_code == 422

    def test_toggle_body_must_be_a_bool(self, player_http):
        _as(UserRead(id=1, username="m", role="moderator", permissions=["quests:progress"]))
        assert player_http.post(ADMIN_TOGGLE, json={"completed": "maybe"}).status_code == 422

    async def test_unknown_progress_is_404(self, db):
        with pytest.raises(HTTPException) as exc:
            await crud.set_custom_objective_progress(db, 99999, True)
        assert exc.value.status_code == 404

    async def test_custom_tick_makes_the_quest_completable(self, db):
        await _quest(db, 1, [(11, "custom", None, 1), (12, "write_posts", None, 1, 1, True)])
        assert (await crud.check_quest_completable(db, CHAR, 1))["all_completed"] is False
        pid = (await db.execute(text("SELECT id FROM character_quest_progress WHERE objective_id = 11"))).scalar()
        await crud.set_custom_objective_progress(db, pid, True)
        assert (await crud.check_quest_completable(db, CHAR, 1))["all_completed"] is True

    async def test_injection_like_search_is_harmless(self, db):
        await _quest(db, 1, [(11, "custom", None, 1)])
        page = await crud.get_quest_progress_holders(db, 1, INJECTION, 1, 20)
        assert page == {"total": 0, "items": []}
        assert (await crud.get_quest_progress_holders(db, 1, None, 1, 20))["total"] == 1
        assert (await crud.get_quest_progress_holders(db, 1, "  ", 2, 20)) == {"total": 1, "items": []}


class TestTalkToProbes:

    async def test_no_character_id_never_emits(self, db):
        progress = AsyncMock()
        with patch.object(main.crud, "get_active_dialogue_for_npc", AsyncMock(return_value={"id": 1})), \
                patch.object(main, "_auto_progress_quest", progress):
            await main.get_npc_dialogue(NPC, character_id=None, session=db, current_user=_user())
            await main.get_npc_dialogue(NPC, character_id=None, session=db, current_user=None)
        progress.assert_not_awaited()

    async def test_tier_refusal_never_emits(self, db):
        progress = AsyncMock()
        refuse = AsyncMock(side_effect=HTTPException(status_code=403, detail="Нужна репутация"))
        with patch.object(main.crud, "get_active_dialogue_for_npc", AsyncMock(return_value={"id": 1})), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)), \
                patch.object(main.reputation_read, "require_npc_tier", refuse), \
                patch.object(main, "_auto_progress_quest", progress):
            with pytest.raises(HTTPException):
                await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=_user())
        progress.assert_not_awaited()

    async def test_anonymous_reader_of_a_player_dialogue_is_403(self, db):
        progress = AsyncMock()
        with patch.object(main.crud, "get_active_dialogue_for_npc", AsyncMock(return_value={"id": 1})), \
                patch.object(main, "_auto_progress_quest", progress):
            with pytest.raises(HTTPException) as exc:
                await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=None)
        assert exc.value.status_code == 403
        progress.assert_not_awaited()

    async def test_talk_to_event_reaches_only_that_npc_objective(self, db):
        await _quest(db, 1, [(11, "talk_to", NPC, 1), (12, "talk_to", OTHER_NPC, 1)])
        await crud.auto_progress_quests(db, CHAR, "talk_to", 1, NPC)
        assert await _progress(db, 11) == (1, True)
        assert await _progress(db, 12) == (0, False)


class TestUnauthenticatedPlayerRoutes:

    @pytest.mark.parametrize("url, body", [
        ("/locations/quests/1/complete", {"character_id": CHAR}),
        ("/locations/quests/1/accept", {"character_id": CHAR}),
        ("/locations/quests/rewards/retry", {"character_id": CHAR}),
        (f"/locations/npcs/{NPC}/deliver", {"character_id": CHAR, "progress_id": 1}),
        (f"/locations/npcs/{NPC}/dialogue/1/action", {"character_id": CHAR}),
    ])
    def test_401_without_a_token(self, player_http, url, body):
        assert player_http.post(url, json=body).status_code == 401

    def test_garbage_bearer_token_is_401(self, player_http):
        fake = MagicMock(status_code=401)
        with patch("auth_http.requests.get", MagicMock(return_value=fake)):
            resp = player_http.post("/locations/quests/rewards/retry", json={"character_id": CHAR},
                                    headers={"Authorization": "Bearer not.a.jwt"})
        assert resp.status_code == 401


# ═══════════════════════════════════════════════════════════════════════════
# Migrations 063 / 064
# ═══════════════════════════════════════════════════════════════════════════

def _load(name):
    path = os.path.join(APP_DIR, "alembic", "versions", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"mig_{name}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_M064_DDL = (
    "CREATE TABLE quest_objectives (id INTEGER PRIMARY KEY, quest_id INTEGER, objective_type TEXT, "
    "target_id INTEGER, target_count INTEGER)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, status TEXT)",
    "CREATE TABLE character_quest_progress (id INTEGER PRIMARY KEY AUTOINCREMENT, character_quest_id INTEGER, "
    "objective_id INTEGER, current_count INTEGER, is_completed INTEGER)",
)


def _run_064(conn, mod):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        mod.upgrade()


class TestMigrations:

    def test_chain_and_revision_lengths(self):
        m063, m064 = _load("063_quest_rework_schema"), _load("064_quest_progress_repair")
        assert m063.down_revision == "062_pirate_havens"
        assert m064.down_revision == m063.revision == "063_quest_rework_schema"
        assert len(m063.revision) <= 32 and len(m064.revision) <= 32

    def test_063_secures_the_fk_index_before_dropping_the_old_key(self):
        src = inspect.getsource(_load("063_quest_rework_schema").upgrade)
        assert src.index("NEW_UNIQUE, CHAR_QUESTS") < src.index("drop_constraint(OLD_UNIQUE")
        assert src.index("_ensure_quest_id_index(bind)") < src.index("drop_constraint(OLD_UNIQUE")

    def test_064_repair_cases_and_idempotency(self, tmp_path, capsys):
        mod = _load("064_quest_progress_repair")
        engine = create_engine(f"sqlite:///{tmp_path / 'm064.db'}")
        with engine.begin() as conn:
            for ddl in _M064_DDL:
                conn.execute(text(ddl))
            conn.execute(text("INSERT INTO quest_objectives VALUES "
                              "(1, 1, 'kill', 4, 5), (2, 1, 'kill', NULL, 3), (3, 1, 'kill_mob', 4, 5), "
                              "(4, 1, 'write_posts', NULL, 4)"))
            conn.execute(text("INSERT INTO character_quests VALUES "
                              "(10, 100, 1, 'active'), (11, 101, 1, 'completed'), (12, 102, 1, 'abandoned'), "
                              "(13, 103, 1, 'active')"))
            conn.execute(text(
                "INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, is_completed) "
                "VALUES (10, 1, 4, 1), (10, 2, 1, 0), (10, 3, 5, 1), "      # cq10: obj4 missing
                "(11, 1, 4, 1), "                                           # completed: frozen + missing rows
                "(12, 3, 2, 1)"))                                           # abandoned: frozen
            _run_064(conn, mod)
            out = capsys.readouterr().out
            assert "kill objectives mapped: 2" in out
            assert "frozen active progress rows credited: 1" in out
            assert "missing progress rows inserted: 5" in out

            types = dict(conn.execute(text("SELECT id, objective_type FROM quest_objectives")).fetchall())
            assert types == {1: "kill_mob", 2: "kill_mob_any", 3: "kill_mob", 4: "write_posts"}
            rows = {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(text(
                "SELECT character_quest_id, objective_id, current_count, is_completed "
                "FROM character_quest_progress")).fetchall()}
            assert rows[(10, 1)] == (5, 1), "frozen N-1 on an active quest is credited"
            assert rows[(10, 2)] == (1, 0), "a normal row is untouched"
            assert rows[(10, 3)] == (5, 1)
            assert rows[(10, 4)] == (0, 0), "missing row inserted"
            assert rows[(11, 1)] == (4, 1), "completed quest untouched"
            assert (11, 2) not in rows, "no rows added to a completed quest"
            assert rows[(12, 3)] == (2, 1), "abandoned quest untouched"
            assert {k[1] for k in rows if k[0] == 13} == {1, 2, 3, 4}
            assert all(rows[(13, o)] == (0, 0) for o in (1, 2, 3, 4))
            before = sorted(rows.items())

            _run_064(conn, mod)
            again = capsys.readouterr().out
            assert "mapped: 0" in again and "credited: 0" in again and "inserted: 0" in again
            after = sorted({(r[0], r[1]): (r[2], r[3]) for r in conn.execute(text(
                "SELECT character_quest_id, objective_id, current_count, is_completed "
                "FROM character_quest_progress")).fetchall()}.items())
            assert after == before
            from alembic.migration import MigrationContext
            from alembic.operations import Operations
            with Operations.context(MigrationContext.configure(conn)):
                mod.downgrade()   # documented no-op
            assert conn.execute(text("SELECT COUNT(*) FROM character_quest_progress")).scalar() == len(before)
        engine.dispose()
