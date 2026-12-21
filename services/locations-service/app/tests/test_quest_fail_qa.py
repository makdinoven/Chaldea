"""FEAT-221 QA (task #7) — time limits and failure: the gaps left by the developers' tests
(`test_quest_fail_party_foundation.py`, `test_quest_time_failure.py`).

* migration 067: up -> down -> up with data, half-applied downgrade, FK / backing index order;
* admin validation: bound values that must pass, `collect` inside a stage of a party quest;
* the overdue predicate on the remaining read / write paths (custom tick, dialogue conditions, branch effect,
  admin stage move) and the turn-in reservation racing the sweep on TWO real sessions (both orders, stale
  reservation, retry inside the window, fail conditions skip a reserved row);
* the sweep: kill switch / period, batch limits, oldest-first ordering, round robin of the fail-condition
  step, per-step commit (a broken step does not stop the next ones), notifications after the commit, the
  loop surviving an error, the startup hook;
* fail conditions: every kind at the STAGE level, `reputation_tier` with `not`, any-of order, open records;
* `quest_fail` dialogue effect: wrong stage, overdue row, injection-like text stored verbatim;
* admin fail scopes / 404s, abandon rules (cooldown-only, final-only, foreign character), cooldown counted
  from the latest failure, «Проваленные» paging and privacy;
* solo / untimed / stageless regression.

Real aiosqlite harness (`quest219_sqlite` / `stage220_helpers`); only the network and notifications patched.
"""

import asyncio
import importlib.util
import os
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine, inspect as sa_inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import quest_party  # noqa: E402
import reputation_core  # noqa: E402
import reputation_read  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, LOC_A, LOC_B, NPC, NPC_B, OTHER_CHAR, OTHER_USER, REGION_A, REGION_B, USER, Network, bag,
    completed, db, event_loop, gold, scalar, status, turn_in, user,
)
from feat257_helpers import decide  # noqa: E402
from stage220_helpers import (  # noqa: E402
    INJECTION, amulet_objectives, amulet_stages, batch, choose, cond, create_quest, create_tree, current, edit,
    get_dialogue, kill, obj, refused, staged_ids, texts, tick_custom,
)

VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
REV = "067_quest_fail_party_c"


# ------------------------------------------------------------------------------------------------- helpers

def _past(minutes=1):
    return crud._utcnow() - timedelta(minutes=minutes)


async def _timed(db, limit=5, objectives=None, **kw):
    return await create_quest(db, None, objectives or [obj("kill_mob_any", count=2, description="Убить")],
                              time_limit_minutes=limit, **kw)


async def _set(db, sql, **params):
    await db.execute(text(sql), params)
    await db.commit()


async def _expire(db, cq_id, minutes=1):
    await _set(db, "UPDATE character_quests SET deadline_at = :d WHERE id = :c", d=_past(minutes), c=cq_id)


async def _row(db, cq_id):
    return tuple((await db.execute(text(
        "SELECT status, fail_reason, fail_text FROM character_quests WHERE id = :c"), {"c": cq_id})).first())


async def _done(db, cq_id):
    """Every objective of the row done (stored)."""
    await _set(db, "UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                   "WHERE character_quest_id = :c", c=cq_id)


def _route_patches(stack, notify=None):
    notify = notify or AsyncMock(return_value=None)
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(quest_notify, "notify_failures", notify))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    return notify


async def _abandon(db, qid, char=CHAR, uid=USER):
    with ExitStack() as stack:
        _route_patches(stack)
        return await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=char),
                                        session=db, current_user=user(uid))


async def _board(db, char=CHAR):
    with ExitStack() as stack:
        _route_patches(stack)
        return {q["id"]: q for q in await main.get_npc_quests(NPC, character_id=char, session=db,
                                                               current_user=user())}


def _load_migration():
    spec = importlib.util.spec_from_file_location("mig_067_qa", os.path.join(VERSIONS_DIR, f"{REV}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _migrate(conn, mod, direction="upgrade"):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


_PRE067_DDL = (
    "CREATE TABLE quests (id INTEGER PRIMARY KEY, npc_id INTEGER, title TEXT)",
    "CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER, title TEXT)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, "
    "status TEXT)",
)


def _cols(conn, table):
    return {c["name"] for c in sa_inspect(conn).get_columns(table)}


# ----------------------------------------------------------------------------------------------- migration

class TestMigrationCycle:
    def test_up_down_up_keeps_the_old_rows(self, tmp_path):
        mod = _load_migration()
        engine = create_engine(f"sqlite:///{tmp_path / 'm067qa.db'}")
        with engine.begin() as conn:
            for ddl in _PRE067_DDL:
                conn.execute(text(ddl))
            conn.execute(text("INSERT INTO quests VALUES (1, 9, 'Старый')"))
            conn.execute(text("INSERT INTO quest_stages VALUES (5, 1, 'Этап')"))
            conn.execute(text("INSERT INTO character_quests VALUES (1, 100, 1, 'active'), (2, 100, 1, 'completed')"))
            _migrate(conn, mod)
            conn.execute(text("UPDATE character_quests SET status = 'failed', fail_reason = 'timeout' WHERE id = 1"))
            conn.execute(text("INSERT INTO quest_party_runs (quest_id, party_id, leader_character_id, created_at) "
                              "VALUES (1, 3, 100, '2026-12-14 10:00:00')"))
            _migrate(conn, mod, "downgrade")
            assert "quest_party_runs" not in sa_inspect(conn).get_table_names()
            assert "deadline_at" not in _cols(conn, "character_quests")
            assert "fail_conditions" not in _cols(conn, "quest_stages")
            _migrate(conn, mod)  # up again on a downgraded schema
            assert {"time_limit_minutes", "is_party", "fail_is_final"} <= _cols(conn, "quests")
            assert {"deadline_at", "party_run_id", "turn_in_started_at"} <= _cols(conn, "character_quests")
            rows = conn.execute(text("SELECT id, status, deadline_at, party_run_id, fail_reason "
                                     "FROM character_quests ORDER BY id")).fetchall()
            assert [tuple(r) for r in rows] == [(1, "abandoned", None, None, None), (2, "completed", None, None, None)]
            assert conn.execute(text("SELECT title FROM quest_stages")).scalar() == "Этап"
            assert conn.execute(text("SELECT COUNT(*) FROM quest_party_runs")).scalar() == 0
            # a quest without the new settings reads as before (defaults)
            assert tuple(conn.execute(text("SELECT time_limit_minutes, retry_cooldown_minutes, fail_is_final, "
                                           "fail_conditions, is_party FROM quests")).first()) == (None, None, 0, None, 0)
        engine.dispose()

    def test_downgrade_of_a_half_applied_schema(self, tmp_path):
        """A run that stopped midway (MySQL DDL is not transactional) can be rolled back too."""
        mod = _load_migration()
        engine = create_engine(f"sqlite:///{tmp_path / 'm067qh.db'}")
        with engine.begin() as conn:
            for ddl in _PRE067_DDL:
                conn.execute(text(ddl))
            conn.execute(text("ALTER TABLE quests ADD COLUMN time_limit_minutes INTEGER"))
            conn.execute(text("ALTER TABLE character_quests ADD COLUMN deadline_at DATETIME"))
            _migrate(conn, mod, "downgrade")
            assert _cols(conn, "quests") == {"id", "npc_id", "title"}
            assert _cols(conn, "character_quests") == {"id", "character_id", "quest_id", "status"}
            _migrate(conn, mod, "downgrade")  # a second downgrade is a no-op
        engine.dispose()

    def test_runs_table_keys(self, tmp_path):
        mod = _load_migration()
        engine = create_engine(f"sqlite:///{tmp_path / 'm067qk.db'}")
        with engine.begin() as conn:
            for ddl in _PRE067_DDL:
                conn.execute(text(ddl))
            _migrate(conn, mod)
            insp = sa_inspect(conn)
            fks = insp.get_foreign_keys("quest_party_runs")
            assert [(fk["referred_table"], fk["constrained_columns"], fk["options"].get("ondelete")) for fk in fks] == [
                ("quests", ["quest_id"], "CASCADE")]
            # the FK column is backed by its own index (MySQL would otherwise create an implicit one)
            indexes = {i["name"]: i["column_names"] for i in insp.get_indexes("quest_party_runs")}
            assert indexes["ix_qpr_quest"] == ["quest_id"]
            assert indexes["ix_qpr_status_checked"] == ["status", "checked_at"]
            cq_indexes = {i["name"]: i["column_names"] for i in insp.get_indexes("character_quests")}
            assert cq_indexes["ix_cq_party_run"] == ["party_run_id"]
            assert cq_indexes["ix_cq_char_status_failed"] == ["character_id", "status", "failed_at"]
            assert cq_indexes["ix_cq_status_deadline"] == ["status", "deadline_at"]
        engine.dispose()

    def test_fk_on_character_quests_comes_after_its_index_and_only_on_mysql(self):
        import inspect
        src = inspect.getsource(_load_migration().upgrade)
        assert src.index("create_index(CQ_RUN_INDEX") < src.index("create_foreign_key(CQ_RUN_FK")
        assert "is_mysql and CQ_RUN_FK not in" in src
        assert "ondelete='SET NULL'" in src


# -------------------------------------------------------------------------------------- admin validation

class TestAdminBounds:
    @pytest.mark.parametrize("field,value", [("time_limit_minutes", 1), ("time_limit_minutes", 43200),
                                             ("retry_cooldown_minutes", 0), ("retry_cooldown_minutes", 43200)])
    def test_bound_values_pass(self, field, value):
        assert getattr(schemas.QuestCreate(npc_id=NPC, title="Т", **{field: value}), field) == value

    @pytest.mark.parametrize("field,value", [("retry_cooldown_minutes", 43201), ("time_limit_minutes", -5)])
    def test_out_of_bounds_rejected(self, field, value):
        with pytest.raises(Exception):
            schemas.QuestCreate(npc_id=NPC, title="Т", **{field: value})

    async def test_final_without_cooldown_is_fine(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_is_final=True, retry_cooldown_minutes=0)
        assert bool(await scalar(db, "SELECT fail_is_final FROM quests WHERE id = :q", q=qid))

    async def test_collect_on_a_stage_of_a_party_quest_is_422(self, db):
        objectives = [obj("kill_mob_any", 0, count=2, description="Отбить"), obj("collect", 2, target=HERB)]
        code, detail = await refused(create_quest(db, amulet_stages(), objectives, is_party=True))
        assert code == 422 and detail[0]["msg"] == crud.MSG_PARTY_COLLECT

    async def test_party_flag_off_again_allows_collect(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], is_party=True)
        await edit(db, qid, is_party=False, objectives=[obj("collect", target=HERB, description="Трава")])
        assert not bool(await scalar(db, "SELECT is_party FROM quests WHERE id = :q", q=qid))

    async def test_new_limit_applies_to_new_accepts_only(self, db):
        qid = await _timed(db, limit=60)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        before = await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=cq)
        await edit(db, qid, time_limit_minutes=5)
        assert await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=cq) == before
        await edit(db, qid, time_limit_minutes=None)
        assert await scalar(db, "SELECT deadline_at FROM character_quests WHERE id = :c", c=cq) == before


# --------------------------------------------------------------------------------- overdue on every path

class TestOverdueEverywhere:
    async def test_custom_tick_of_an_overdue_row_is_404(self, db):
        qid = await _timed(db, objectives=[obj("custom", description="Особое")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        oid = await scalar(db, "SELECT id FROM quest_objectives WHERE quest_id = :q", q=qid)
        await _expire(db, cq)
        code, _ = await refused(tick_custom(db, cq, oid))
        assert code == 404
        assert await scalar(db, "SELECT is_completed FROM character_quest_progress WHERE character_quest_id = :c",
                            c=cq) == 0

    async def test_dialogue_condition_quest_active_is_unmet_on_an_overdue_row(self, db):
        qid = await _timed(db, title="Гонец")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await create_tree(db, [{"npc_text": "Ну?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Я по заданию", "next_node_id": None, "sort_order": 0,
             "conditions": [cond("quest_active", quest_id=qid)]},
            {"text": "Пока", "next_node_id": None, "sort_order": 1}]}])
        assert "Я по заданию" in texts(await get_dialogue(db))
        await _expire(db, cq)
        ctx_node = await crud.filter_dialogue_options(
            db, {"options": [{"id": 1, "text": "Я по заданию", crud.OPTION_LOGIC_KEY: {
                "conditions": [cond("quest_active", quest_id=qid)], "effect": None, "show_locked": False}}]},
            CHAR, NPC)
        assert ctx_node["options"] == []  # the predicate alone hides it (before any refresh)

    async def test_branch_effect_on_an_overdue_row_is_refused(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), time_limit_minutes=5)
        stages, _ = await staged_ids(db, qid)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await batch(db, [kill(), kill()])  # -> «Развилка»
        root, _ids, options = await create_tree(db, [{"npc_text": "Кому?", "is_root": True, "sort_order": 0,
                                                      "options": [{"text": "Продать", "next_node_id": None,
                                                                   "sort_order": 0, "quest_effect": {
                                                                       "type": "quest_set_stage", "quest_id": qid,
                                                                       "to_stage_id": stages["Выгода"]}}]}])
        await _expire(db, cq)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert await refused(decide(db, options["Продать"], click=False)) == (409, "Задание не взято")
        assert await current(db, cq) == stages["Развилка"]
        assert (await _row(db, cq))[:2] == ("failed", "timeout")

    async def test_admin_stage_move_of_an_overdue_row_moves_nothing(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives(), time_limit_minutes=5)
        stages, _ = await staged_ids(db, qid)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        with pytest.raises(Exception):
            await crud.admin_move_to_stage(db, cq, stages["Развилка"])
        await db.rollback()
        assert await current(db, cq) == stages["Находка"]

    async def test_overdue_row_never_reaches_the_board_as_active(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        board = await _board(db)
        assert board[qid]["player_status"] == "available" and await status(db, cq) == "failed"


# ------------------------------------------------------------------------- reservation vs expiry (2 sessions)

class TestReservationRace:
    async def _ready(self, db, **kw):
        qid = await _timed(db, objectives=[obj("collect", target=HERB, count=1, description="Трава")],
                           reward_currency=25, **kw)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await bag(db, HERB, 1)
        return qid, cq

    async def test_reserved_turn_in_finishes_while_the_sweep_runs_in_another_session(self, db):
        qid, cq = await self._ready(db)
        Session = db.info["sessionmaker"]
        original, swept = crud.reserve_turn_in, []

        async def reserve_then_sweep(session, cq_id):
            reserved = await original(session, cq_id)
            async with Session() as other:  # the deadline passes right after the reservation
                await other.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                                    {"d": _past(), "c": cq_id})
                await other.commit()
            swept.extend(await quest_failure.sweep_once(Session))
            return reserved

        gold0, net = await gold(db), Network()
        with patch.object(crud, "reserve_turn_in", reserve_then_sweep), \
                patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            result = await turn_in(db, qid, net=net)
        assert result["success"] and swept == []
        assert await status(db, cq) == "completed" and len(net.takes()) == 1
        assert await gold(db) - gold0 == 25

    async def test_sweep_first_then_turn_in_is_409_and_takes_nothing(self, db):
        qid, cq = await self._ready(db)
        Session = db.info["sessionmaker"]
        original, swept = crud.reserve_turn_in, []

        async def sweep_then_reserve(session, cq_id):
            async with Session() as other:
                await other.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                                    {"d": _past(), "c": cq_id})
                await other.commit()
            swept.extend(await quest_failure.sweep_once(Session))
            return await original(session, cq_id)

        gold0, net = await gold(db), Network()
        with patch.object(crud, "reserve_turn_in", sweep_then_reserve), \
                patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert await refused(turn_in(db, qid, net=net)) == (409, "Время на задание вышло")
        assert [f["character_quest_id"] for f in swept] == [cq]
        assert net.takes() == [] and await gold(db) == gold0
        assert await _row(db, cq) == ("failed", "timeout", "Время вышло")

    async def test_stale_reservation_expires_and_a_retry_is_refused(self, db):
        qid, cq = await self._ready(db)
        await _set(db, "UPDATE character_quests SET turn_in_started_at = :t, deadline_at = :d WHERE id = :c",
                   t=_past(quest_failure.TURN_IN_RESERVATION_MINUTES + 1), d=_past(), c=cq)
        failures = await quest_failure.expire_due(db)
        await db.commit()
        assert [f["character_quest_id"] for f in failures] == [cq]
        assert not await crud.reserve_turn_in(db, cq)

    async def test_retry_inside_the_window_after_the_deadline_is_allowed(self, db):
        """A crashed turn-in (reserved in time) may be repeated after the deadline within the window."""
        qid, cq = await self._ready(db)
        await _set(db, "UPDATE character_quests SET turn_in_started_at = :t, deadline_at = :d WHERE id = :c",
                   t=_past(2), d=_past(), c=cq)
        net = Network()
        assert (await turn_in(db, qid, net=net))["success"]
        assert await status(db, cq) == "completed"

    async def test_failure_claim_and_completion_claim_exclude_each_other(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await crud.complete_quest_record(db, cq, None)
        await db.commit()
        assert await quest_failure.fail_rows(db, [cq], quest_failure.REASON_TIMEOUT, "x") == []
        qid2 = await _timed(db, title="Второй")
        cq2 = (await crud.accept_quest(db, qid2, CHAR)).id
        assert len(await quest_failure.fail_rows(db, [cq2], quest_failure.REASON_ADMIN, "x")) == 1
        await db.commit()
        assert not await crud.complete_quest_record(db, cq2, None)

    async def test_fail_conditions_skip_a_freshly_reserved_row(self, db):
        qid = await create_quest(db, None, [obj("custom", description="Особое")],
                                 fail_conditions=[cond("npc_dead", npc_id=NPC_B)], time_limit_minutes=30)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await crud.reserve_turn_in(db, cq)
        await _set(db, "UPDATE characters SET npc_status = 'dead' WHERE id = :n", n=NPC_B)
        assert await quest_failure.check_fail_conditions(db, now=crud._utcnow(), stamp=True) == []
        assert await status(db, cq) == "active"


# --------------------------------------------------------------------------------------------- the sweep

class _Settings:
    def __init__(self, enabled=True, seconds=60):
        self.QUEST_SWEEP_ENABLED, self.QUEST_SWEEP_SECONDS = enabled, seconds


class TestSweep:
    def test_kill_switch_and_period(self):
        import config
        with patch.dict(sys.modules), patch.object(config, "settings", _Settings(enabled=False)):
            sys.modules.pop("pytest", None)
            assert quest_failure.sweep_enabled() is False
        with patch.dict(sys.modules), patch.object(config, "settings", _Settings(enabled=True)):
            sys.modules.pop("pytest", None)
            assert quest_failure.sweep_enabled() is True
        for seconds, expected in ((5, 15), (0, 60), (None, 60), (120, 120)):
            with patch.object(config, "settings", _Settings(seconds=seconds)):
                assert quest_failure.sweep_period() == expected

    def test_compose_files_carry_the_switch(self):
        root = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..")
        for name in ("docker-compose.yml", "docker-compose.prod.yml"):
            path = os.path.join(root, name)
            if not os.path.exists(path):
                pytest.skip("compose files are not mounted in this container")
            with open(path, encoding="utf-8") as fh:
                body = fh.read()
            assert "QUEST_SWEEP_ENABLED" in body and "QUEST_SWEEP_SECONDS" in body

    async def test_startup_hook_respects_the_switch(self):
        loop_mock = AsyncMock(return_value=None)
        with patch.object(quest_failure, "sweep_enabled", return_value=False), \
                patch.object(quest_failure, "sweep_loop", loop_mock):
            main.app.state.quest_sweep_task = None
            await main._start_quest_sweep()
            assert main.app.state.quest_sweep_task is None
        with patch.object(quest_failure, "sweep_enabled", return_value=True), \
                patch.object(quest_failure, "sweep_loop", loop_mock):
            await main._start_quest_sweep()
            task = main.app.state.quest_sweep_task
            await task
            loop_mock.assert_awaited_once()
            await main._stop_quest_sweep()
        main.app.state.quest_sweep_task = None

    async def test_loop_survives_a_failing_pass_and_stops_on_cancel(self):
        sleeps = AsyncMock(side_effect=[None, None, None, asyncio.CancelledError()])
        once = AsyncMock(side_effect=[RuntimeError("db down"), [{"character_quest_id": 1}], []])
        with patch.object(quest_failure.asyncio, "sleep", sleeps), patch.object(quest_failure, "sweep_once", once), \
                patch.object(quest_failure, "sweep_period", return_value=15):
            with pytest.raises(asyncio.CancelledError):
                await quest_failure.sweep_loop()
        assert once.await_count == 3
        assert sleeps.await_args_list[0].args == (quest_failure.SWEEP_FIRST_DELAY_SECONDS,)
        assert sleeps.await_args_list[1].args == (15,)

    async def test_expiry_batch_limit_takes_the_oldest_deadline_first(self, db):
        a = await _timed(db, title="А")
        b = await _timed(db, title="Б")
        cq_a = (await crud.accept_quest(db, a, CHAR)).id
        cq_b = (await crud.accept_quest(db, b, CHAR)).id
        await _expire(db, cq_a, minutes=1)
        await _expire(db, cq_b, minutes=10)  # older deadline
        with patch.object(quest_failure, "EXPIRE_BATCH_LIMIT", 1), \
                patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            first = await quest_failure.sweep_once(db.info["sessionmaker"])
            assert [f["character_quest_id"] for f in first] == [cq_b]
            second = await quest_failure.sweep_once(db.info["sessionmaker"])
            assert [f["character_quest_id"] for f in second] == [cq_a]

    async def test_expiry_keeps_the_real_moment(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        deadline = _past(30).replace(microsecond=0)
        await _set(db, "UPDATE character_quests SET deadline_at = :d WHERE id = :c", d=deadline, c=cq)
        await quest_failure.expire_due(db)
        await db.commit()
        failed_at = crud._as_datetime(await scalar(db, "SELECT failed_at FROM character_quests WHERE id = :c", c=cq))
        assert failed_at == deadline

    async def test_fail_condition_step_is_a_round_robin(self, db):
        q1 = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")], title="Один")
        q2 = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")], title="Два")
        cq1 = (await crud.accept_quest(db, q1, CHAR)).id
        cq2 = (await crud.accept_quest(db, q2, CHAR)).id
        Session = db.info["sessionmaker"]
        t0 = crud._utcnow()

        async def stamps():
            return {c: await scalar(db, "SELECT fail_checked_at FROM character_quests WHERE id = :c", c=c)
                    for c in (cq1, cq2)}

        with patch.object(quest_failure, "FAIL_CHECK_BATCH_LIMIT", 1):
            await quest_failure.sweep_once(Session, now=t0)
            s = await stamps()
            assert s[cq1] is not None and s[cq2] is None  # never checked go first, then by id
            await quest_failure.sweep_once(Session, now=t0 + timedelta(seconds=60))
            s = await stamps()
            assert s[cq2] is not None
            await quest_failure.sweep_once(Session, now=t0 + timedelta(seconds=120))
            s2 = await stamps()
            assert crud._as_datetime(s2[cq1]) == t0 + timedelta(seconds=120)  # the oldest stamp again
            assert s2[cq2] == s[cq2]

    async def test_party_sync_step_limit_and_order(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any", count=3)], is_party=True, title="Облава")
        # two runs by hand (the accept path is covered elsewhere): party 1 and party 2
        for pid in (1, 2):
            await _set(db, "INSERT INTO parties (id, name, leader_character_id) VALUES (:p, 'О', :l)", p=pid, l=CHAR)
        runs = []
        for pid in (1, 2):
            runs.append((await db.execute(text(
                "INSERT INTO quest_party_runs (quest_id, party_id, leader_character_id, status, created_at) "
                "VALUES (:q, :p, :l, 'active', :t)"), {"q": qid, "p": pid, "l": CHAR, "t": crud._utcnow()})).lastrowid)
        await db.commit()
        with patch.object(quest_party, "SYNC_BATCH_LIMIT", 1):
            await quest_failure.sweep_once(db.info["sessionmaker"])
            checked = [await scalar(db, "SELECT checked_at FROM quest_party_runs WHERE id = :r", r=r) for r in runs]
            assert checked[0] is not None and checked[1] is None

    async def test_a_broken_step_does_not_stop_the_next_ones(self, db):
        doomed = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")])
        cq = (await crud.accept_quest(db, doomed, CHAR)).id
        await _set(db, "UPDATE characters SET jailed_until = :t WHERE id = :c",
                   t=crud._utcnow() + timedelta(hours=1), c=CHAR)
        notify = AsyncMock(return_value=None)
        with patch.object(quest_failure, "expire_due", AsyncMock(side_effect=RuntimeError("boom"))), \
                patch.object(quest_notify, "notify_failures", notify):
            failures = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert [f["character_quest_id"] for f in failures] == [cq]
        assert await status(db, cq) == "failed"
        notify.assert_awaited_once()

    async def test_notifications_go_out_after_the_commit(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        Session = db.info["sessionmaker"]
        seen = []

        async def _notify(failures):
            async with Session() as fresh:  # a separate connection sees the committed status
                seen.append((await fresh.execute(text("SELECT status FROM character_quests WHERE id = :c"),
                                                 {"c": cq})).scalar())

        with patch.object(quest_notify, "notify_failures", _notify):
            await quest_failure.sweep_once(Session)
        assert seen == ["failed"]

    async def test_offline_party_run_expires_together(self, db):
        """The sweep expires a party run as a whole (all rows share one deadline)."""
        qid = await create_quest(db, None, [obj("kill_mob_any", count=3)], is_party=True, time_limit_minutes=5)
        await _set(db, "INSERT INTO parties (id, name, leader_character_id) VALUES (7, 'О', :l)", l=CHAR)
        for cid in (CHAR, OTHER_CHAR):
            await _set(db, "INSERT INTO party_members (party_id, character_id, status) VALUES (7, :c, 'accepted')", c=cid)
        with ExitStack() as stack:
            _route_patches(stack)
            stack.enter_context(patch.object(quest_notify, "notify_party_accepted", AsyncMock(return_value=None)))
            await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                                    current_user=user())
        await _set(db, "UPDATE character_quests SET deadline_at = :d WHERE quest_id = :q", d=_past(), q=qid)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            failures = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert sorted(f["character_id"] for f in failures) == [CHAR, OTHER_CHAR]
        assert {f["reason"] for f in failures} == {"timeout"}
        assert await scalar(db, "SELECT status FROM quest_party_runs WHERE quest_id = :q", q=qid) == "failed"


# ------------------------------------------------------------------------------------------ fail conditions

@pytest.fixture()
def reputation(monkeypatch):
    values = {REGION_A: 0, REGION_B: 0}
    npc_locations = {NPC: LOC_A, NPC_B: LOC_B}
    regions = {LOC_A: REGION_A, LOC_B: REGION_B}

    async def _tiers(session):
        return list(reputation_core.DEFAULT_TIERS)

    async def _npc_gate(session, npc_id):
        return None, npc_locations.get(int(npc_id))

    async def _region(session, location_id):
        return regions.get(location_id)

    async def _value(session, character_id, region_id, *, now=None):
        return values.get(int(region_id), 0)

    monkeypatch.setattr(reputation_read, "load_tiers", _tiers)
    monkeypatch.setattr(reputation_read, "npc_gate", _npc_gate)
    monkeypatch.setattr(reputation_read, "location_region", _region)
    monkeypatch.setattr(reputation_read, "effective_value", _value)
    return values


async def _make_dead(db):
    await _set(db, "UPDATE characters SET npc_status = 'dead' WHERE id = :n", n=NPC_B)


async def _make_jailed(db):
    await _set(db, "UPDATE characters SET jailed_until = :t WHERE id = :c", t=crud._utcnow() + timedelta(hours=1),
               c=CHAR)


async def _lose_item(db):
    await _set(db, "DELETE FROM character_inventory WHERE character_id = :c", c=CHAR)


class TestFailConditionsAtStageLevel:
    @pytest.mark.parametrize("record,trigger,text_", [
        (cond("npc_dead", npc_id=NPC_B), _make_dead, "Провал: погиб «Хранитель тропы»"),
        (cond("jailed"), _make_jailed, "Провал: вы попали в тюрьму"),
        (cond("has_item", True, item_id=HERB), _lose_item, "Провал: нет предмета «Трава»"),
    ])
    async def test_each_kind_only_on_its_stage(self, db, record, trigger, text_):
        await bag(db, HERB, 1)
        stages = amulet_stages()
        stages[1]["fail_conditions"] = [record]  # only on «Развилка»
        qid = await create_quest(db, stages, amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await trigger(db)
        assert await quest_failure.refresh_character(db, CHAR) == []  # «Находка»: not checked
        await batch(db, [kill(), kill()])  # -> «Развилка»
        failures = await quest_failure.refresh_character(db, CHAR)
        assert [f["character_quest_id"] for f in failures] == [cq]
        assert await _row(db, cq) == ("failed", "condition", text_)

    async def test_stage_condition_ends_with_the_stage(self, db):
        stages = amulet_stages()
        stages[0]["fail_conditions"] = [cond("jailed")]  # only on «Находка»
        qid = await create_quest(db, stages, amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await batch(db, [kill(), kill()])  # left «Находка»
        await _make_jailed(db)
        assert await quest_failure.refresh_character(db, CHAR) == []
        assert await status(db, cq) == "active"

    async def test_rival_quest_completed_at_stage_level(self, db):
        rival = await create_quest(db, None, [obj("kill_mob_any")], title="Соперник")
        stages = amulet_stages()
        stages[1]["fail_conditions"] = [cond("quest_completed", quest_id=rival)]
        qid = await create_quest(db, stages, amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await completed(db, 950, rival)
        assert await quest_failure.refresh_character(db, CHAR) == []
        await batch(db, [kill(), kill()])
        await quest_failure.refresh_character(db, CHAR)
        assert await _row(db, cq) == ("failed", "condition", "Провал: задание «Соперник» выполнено")


class TestFailConditionKinds:
    async def test_reputation_dropped_below_the_tier(self, db, reputation):
        reputation[REGION_A] = 400  # «Свой человек»
        qid = await create_quest(db, None, [obj("kill_mob_any")],
                                 fail_conditions=[cond("reputation_tier", True, tier="trusted")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await quest_failure.refresh_character(db, CHAR) == []
        reputation[REGION_A] = 50
        await quest_failure.refresh_character(db, CHAR)
        assert await _row(db, cq) == ("failed", "condition", "Провал: репутация в крае ниже: Свой человек")

    async def test_reputation_of_an_explicit_region(self, db, reputation):
        reputation[REGION_B] = 400
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[
            cond("reputation_tier", True, tier="trusted", region_id=REGION_B)])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        reputation[REGION_A] = -1000  # the giver's region does not matter here
        assert await quest_failure.refresh_character(db, CHAR) == []
        reputation[REGION_B] = 0
        await quest_failure.refresh_character(db, CHAR)
        assert await status(db, cq) == "failed"

    async def test_giver_without_a_region_never_fails(self, db, reputation, monkeypatch):
        async def _nowhere(session, npc_id):
            return None, None

        monkeypatch.setattr(reputation_read, "npc_gate", _nowhere)
        qid = await create_quest(db, None, [obj("kill_mob_any")],
                                 fail_conditions=[cond("reputation_tier", True, tier="legend")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await quest_failure.refresh_character(db, CHAR) == []
        assert await status(db, cq) == "active"

    async def test_any_of_reports_the_first_met_condition(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[
            cond("npc_dead", npc_id=NPC_B), cond("jailed")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _make_jailed(db)
        await quest_failure.refresh_character(db, CHAR)
        assert await _row(db, cq) == ("failed", "condition", "Провал: вы попали в тюрьму")

    async def test_deleted_rival_quest_never_fails(self, db):
        rival = await create_quest(db, None, [obj("kill_mob_any")], title="Соперник")
        qid = await create_quest(db, None, [obj("kill_mob_any")],
                                 fail_conditions=[cond("quest_completed", quest_id=rival)])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _set(db, "DELETE FROM quests WHERE id = :q", q=rival)
        assert await quest_failure.refresh_character(db, CHAR) == []
        assert await status(db, cq) == "active"

    async def test_broken_json_never_fails(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _set(db, "UPDATE quests SET fail_conditions = :c WHERE id = :q", c="{not json", q=qid)
        await _make_jailed(db)
        assert await quest_failure.refresh_character(db, CHAR) == []
        assert await status(db, cq) == "active"

    async def test_a_condition_failing_one_character_leaves_others(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[cond("jailed")])
        mine = (await crud.accept_quest(db, qid, CHAR)).id
        theirs = (await crud.accept_quest(db, qid, OTHER_CHAR)).id
        await _make_jailed(db)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            failures = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert [f["character_quest_id"] for f in failures] == [mine]
        assert await status(db, theirs) == "active"


# ---------------------------------------------------------------------------------- quest_fail effect

def _fail_tree(qid, fail_text=None, frm=()):
    effect = {"type": "quest_fail", "quest_id": qid}
    if fail_text:
        effect["fail_text"] = fail_text
    if frm:
        effect["from_stage_ids"] = list(frm)
    return [{"npc_text": "Отдашь?", "is_root": True, "sort_order": 0, "options": [
        {"text": "Оставить себе", "next_node_id": None, "sort_order": 0, "quest_effect": effect},
        {"text": "Пока", "next_node_id": None, "sort_order": 1}]}]


class TestQuestFailEffect:
    async def test_wrong_stage_is_hidden_and_refused(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives())
        stages, _ = await staged_ids(db, qid)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await create_tree(db, _fail_tree(qid, frm=[stages["Развилка"]]))
        assert "Оставить себе" not in texts(await get_dialogue(db))
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            code, _detail = await refused(decide(db, options["Оставить себе"]))
        assert code == 409 and await status(db, cq) == "active"

    async def test_not_taken_is_409(self, db):
        qid = await _timed(db)
        root, _ids, options = await create_tree(db, _fail_tree(qid))
        assert await refused(decide(db, options["Оставить себе"])) == (409, "Задание не взято")

    async def test_overdue_row_reports_the_timeout_not_the_dialogue(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await create_tree(db, _fail_tree(qid, "Украл"))
        await _expire(db, cq)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert await refused(decide(db, options["Оставить себе"], click=False)) == (409, "Задание не взято")
        assert (await _row(db, cq))[:2] == ("failed", "timeout")

    async def test_injection_like_text_is_stored_verbatim(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await create_tree(db, _fail_tree(qid, INJECTION))
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            node = await decide(db, options["Оставить себе"])
        assert node["quest_update"]["failed"] is True
        assert await _row(db, cq) == ("failed", "dialogue", INJECTION)
        assert await scalar(db, "SELECT COUNT(*) FROM quest_stages") == 0  # nothing dropped / executed

    async def test_a_click_without_character_id_is_refused(self, db):
        qid = await _timed(db)
        await crud.accept_quest(db, qid, CHAR)
        root, _ids, options = await create_tree(db, _fail_tree(qid))
        assert await refused(main.choose_dialogue_option(
            NPC, root, schemas.DialogueChooseRequest(option_id=options["Оставить себе"]), session=db,
            current_user=user())) == (409, main.MSG_CHOICE_BY_POST)

    async def test_foreign_character_is_403(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        root, _ids, options = await create_tree(db, _fail_tree(qid))
        code, _ = await refused(decide(db, options["Оставить себе"], uid=OTHER_USER, click=False))
        assert code == 403 and await status(db, cq) == "active"


# ------------------------------------------------------------------------------------------- admin fail

class TestAdminFail:
    async def _fail(self, db, cq, reason=None, scope="party"):
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)) as notify:
            out = await main.fail_quest_holder_admin(
                cq, schemas.AdminQuestFailRequest(reason=reason, scope=scope), session=db, admin=user(role="admin"))
        return out, notify

    async def test_party_scope_on_a_solo_row_fails_only_it(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        other = (await crud.accept_quest(db, qid, OTHER_CHAR)).id
        out, _ = await self._fail(db, cq)
        assert out == {"failed_character_quest_ids": [cq]} and await status(db, other) == "active"

    async def test_completed_or_unknown_row_is_404(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await crud.complete_quest_record(db, cq, None)
        await db.commit()
        assert (await refused(self._fail(db, cq)))[0] == 404
        assert (await refused(self._fail(db, 999999)))[0] == 404

    async def test_injection_like_reason_is_stored_verbatim(self, db):
        qid = await _timed(db)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await self._fail(db, cq, reason=INJECTION, scope="character")
        assert await _row(db, cq) == ("failed", "admin", INJECTION)

    async def test_admin_failure_penalises(self, db):
        qid = await _timed(db, retry_cooldown_minutes=60)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await self._fail(db, cq)
        assert (await refused(crud.accept_quest(db, qid, CHAR)))[0] == 400

    async def test_route_is_guarded_by_the_progress_permission(self):
        import inspect
        dep = inspect.signature(main.fail_quest_holder_admin).parameters["admin"].default.dependency
        with pytest.raises(Exception) as exc:
            dep(user(role="editor", permissions=["quests:read"]))
        assert getattr(exc.value, "status_code", None) == 403
        assert dep(user(role="moderator", permissions=["quests:progress"])).role == "moderator"


# ---------------------------------------------------------------------------------- abandon / retake

class TestAbandonAndRetake:
    async def test_cooldown_only_quest_abandon_is_a_failure(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], retry_cooldown_minutes=20)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert await _abandon(db, qid) == {"detail": "Задание провалено (вы отказались)", "failed": True}
        assert (await _row(db, cq))[:2] == ("failed", "abandoned")
        assert (await _board(db))[qid]["player_status"] == "cooldown"

    async def test_final_only_quest_abandon_closes_it(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_is_final=True)
        await crud.accept_quest(db, qid, CHAR)
        assert (await _abandon(db, qid))["failed"] is True
        assert (await _board(db))[qid]["player_status"] == "failed_final"
        assert await refused(crud.accept_quest(db, qid, CHAR)) == (400, "Задание провалено — взять его снова нельзя")

    async def test_abandon_not_taken_or_foreign_character(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], retry_cooldown_minutes=20)
        assert (await refused(_abandon(db, qid)))[0] == 404
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        assert (await refused(_abandon(db, qid, char=CHAR, uid=OTHER_USER)))[0] == 403
        assert await status(db, cq) == "active"

    async def test_abandoned_twice_reports_404_the_second_time(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], retry_cooldown_minutes=20)
        await crud.accept_quest(db, qid, CHAR)
        await _abandon(db, qid)
        assert (await refused(_abandon(db, qid)))[0] == 404

    async def test_cooldown_counts_from_the_latest_failure(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30)
        first = (await crud.accept_quest(db, qid, CHAR)).id
        await _set(db, "UPDATE character_quests SET status = 'failed', fail_reason = 'timeout', failed_at = :t "
                       "WHERE id = :c", t=_past(120), c=first)
        second = (await crud.accept_quest(db, qid, CHAR)).id  # the old one is long over
        recent = _past(5).replace(microsecond=0)
        await _set(db, "UPDATE character_quests SET status = 'failed', fail_reason = 'admin', failed_at = :t "
                       "WHERE id = :c", t=recent, c=second)
        item = (await _board(db))[qid]
        assert item["player_status"] == "cooldown"
        assert item["available_again_at"] == (recent + timedelta(minutes=30)).replace(tzinfo=timezone.utc)

    async def test_failure_does_not_block_a_non_repeatable_quest(self, db):
        qid = await _timed(db)  # standard, no cooldown
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        await quest_failure.refresh_character(db, CHAR)
        assert (await _board(db))[qid]["player_status"] == "available"
        assert (await crud.accept_quest(db, qid, CHAR)).id != cq


# ------------------------------------------------------------------------------------ failed history

class TestFailedHistory:
    async def _many(self, db, n):
        qid = await create_quest(db, None, [obj("kill_mob_any")], title="Многократное")
        base = datetime(2026, 12, 1, 12, 0, 0)
        for i in range(n):
            await _set(db, "INSERT INTO character_quests (character_id, quest_id, status, accepted_at, failed_at, "
                           "fail_reason, fail_text) VALUES (:c, :q, 'failed', :a, :f, 'admin', :t)",
                       c=CHAR, q=qid, a=base, f=base + timedelta(minutes=i), t=f"#{i}")
        return qid

    async def test_paging_newest_first_without_overlap(self, db):
        await self._many(db, 12)
        pages = [await crud.get_failed_quests(db, CHAR, page=p, page_size=5) for p in (1, 2, 3, 4)]
        assert [p["total"] for p in pages] == [12] * 4
        assert [len(p["items"]) for p in pages] == [5, 5, 2, 0]
        texts_ = [i["fail_text"] for p in pages for i in p["items"]]
        assert texts_ == [f"#{i}" for i in range(11, -1, -1)]
        schemas.FailedQuestPage(**pages[0])

    async def test_active_and_completed_rows_are_not_listed(self, db):
        qid = await _timed(db)
        await crud.accept_quest(db, qid, CHAR)
        await completed(db, 960, qid)
        assert (await crud.get_failed_quests(db, CHAR))["total"] == 0

    async def test_party_drop_entry_has_no_retake_rule(self, db):
        qid = await _timed(db, retry_cooldown_minutes=60)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await quest_failure.fail_rows(db, [cq], quest_failure.REASON_PARTY_LEFT, quest_failure.TEXT_PARTY_LEFT)
        await db.commit()
        item = (await crud.get_failed_quests(db, CHAR))["items"][0]
        assert (item["fail_reason"], item["available_again_at"], item["final"]) == ("party_left", None, False)

    async def test_foreign_and_anonymous_viewers_are_403(self, db):
        await self._many(db, 1)
        for viewer in (user(OTHER_USER), None):
            code, _ = await refused(main.get_failed_quests(character_id=CHAR, page=1, page_size=20, session=db,
                                                           current_user=viewer))
            assert code == 403
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            own = await main.get_failed_quests(character_id=CHAR, page=1, page_size=20, session=db,
                                               current_user=user())
        assert own["total"] == 1


# ------------------------------------------------------------------------------------- notification text

class TestFailureMessageText:
    async def test_reason_and_retake_rule_are_separate_sentences(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30, title="Гонец")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        failures = await quest_failure.refresh_character(db, CHAR)
        message = (await quest_notify.build_failure_messages(db, failures))[0]["message"]
        assert "Время вышло. Взять снова можно после " in message

    async def test_reason_with_own_punctuation_gets_no_extra_period(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30, title="Гонец")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        failures = await quest_failure.fail_rows(db, [cq], quest_failure.REASON_DIALOGUE, "Вы утаили письмо!")
        await db.commit()
        message = (await quest_notify.build_failure_messages(db, failures))[0]["message"]
        assert message.startswith("Задание «Гонец» провалено: Вы утаили письмо! Взять снова можно после ")

    async def test_party_drop_message_has_no_retake_rule(self, db):
        qid = await _timed(db, retry_cooldown_minutes=30, title="Гонец")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        failures = await quest_failure.fail_rows(db, [cq], quest_failure.REASON_PARTY_DISBANDED,
                                                 quest_failure.TEXT_PARTY_DISBANDED)
        await db.commit()
        messages = await quest_notify.build_failure_messages(db, failures)
        assert [m["message"] for m in messages] == ["Задание «Гонец» провалено: Отряд распался"]

    async def test_npc_rows_get_no_message(self, db):
        qid = await _timed(db)
        await _set(db, "INSERT INTO character_quests (id, character_id, quest_id, status) VALUES (970, :n, :q, 'active')",
                   n=NPC, q=qid)
        failures = await quest_failure.fail_rows(db, [970], quest_failure.REASON_ADMIN, "x")
        assert await quest_notify.build_failure_messages(db, failures) == []


# --------------------------------------------------------------------------------- solo regression

class TestSoloRegression:
    async def test_untimed_stageless_quest_flows_as_before(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any", count=2, description="Убить")], reward_currency=15)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        row = (await db.execute(text("SELECT deadline_at, party_run_id, failed_at, fail_reason, turn_in_started_at "
                                     "FROM character_quests WHERE id = :c"), {"c": cq})).first()
        assert tuple(row) == (None, None, None, None, None)
        await batch(db, [kill(), kill()])
        assert await quest_failure.refresh_character(db, CHAR) == []
        gold0 = await gold(db)
        result = await turn_in(db, qid)
        assert result["success"] and result.get("party_rewards") is None
        assert await gold(db) - gold0 == 15 and await status(db, cq) == "completed"
        assert await scalar(db, "SELECT turn_in_started_at FROM character_quests WHERE id = :c", c=cq) is None
        assert await scalar(db, "SELECT COUNT(*) FROM quest_party_runs") == 0

    async def test_plain_staged_quest_untouched_by_the_sweep(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            assert await quest_failure.sweep_once(db.info["sessionmaker"]) == []
        assert await status(db, cq) == "active"
        assert await scalar(db, "SELECT fail_checked_at FROM character_quests WHERE id = :c", c=cq) is None

    async def test_accept_of_a_foreign_character_is_403(self, db):
        qid = await _timed(db)
        with ExitStack() as stack:
            _route_patches(stack)
            code, _ = await refused(main.accept_quest(
                quest_id=qid, body=schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                current_user=user(OTHER_USER)))
        assert code == 403
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests WHERE quest_id = :q", q=qid) == 0
