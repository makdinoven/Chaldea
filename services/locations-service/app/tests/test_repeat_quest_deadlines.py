"""FEAT-242 — deadlines of daily / weekly quests: 24 h / 7 d from accept (an own shorter limit wins), a missed
deadline removes the quest QUIETLY (status 'expired', no failure, no penalty, no retake block, a neutral notice),
the character takes it again by the normal repeat rules; non-repeatable and courier quests are unchanged; the
back-fill migration 082.

Real aiosqlite harness (`quest219_sqlite` / `stage220_helpers`); only the network and the notifications are
patched.
"""

import importlib.util
import os
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import CHAR, NPC, OTHER_CHAR, USER, db, event_loop, scalar, status, user  # noqa: E402,F401
from stage220_helpers import create_quest, obj  # noqa: E402

DAY = 24 * 60
WEEK = 7 * DAY


def _patches(stack, notify=None):
    notify = notify or AsyncMock(return_value=None)
    stack.enter_context(patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.quest_notify, "notify_failures", notify))
    stack.enter_context(patch.object(main.quest_notify, "notify_party_accepted", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)))
    return notify


async def _journal(db, notify=None):
    with ExitStack() as stack:
        _patches(stack, notify)
        return await main.get_active_quests(character_id=CHAR, session=db, current_user=user())


async def _accept_route(db, qid):
    with ExitStack() as stack:
        _patches(stack)
        return await main.accept_quest(quest_id=qid, body=schemas.QuestAcceptRequest(character_id=CHAR),
                                       session=db, current_user=user(USER))


async def _abandon_route(db, qid):
    with ExitStack() as stack:
        _patches(stack)
        return await main.abandon_quest(quest_id=qid, body=schemas.QuestAbandonRequest(character_id=CHAR),
                                        session=db, current_user=user(USER))


async def _quest(db, quest_type, title=None, **kw):
    return await create_quest(db, None, [obj("kill_mob_any", count=2, description="Убить")],
                              quest_type=quest_type, title=title or f"Задание {quest_type}", **kw)


async def _row(db, cq_id):
    return tuple((await db.execute(text(
        "SELECT status, fail_reason, fail_text, quiet_expiry, deadline_at FROM character_quests WHERE id = :c"),
        {"c": cq_id})).first())


async def _expire(db, cq_id, minutes=1):
    await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :c"),
                     {"d": crud._utcnow() - timedelta(minutes=minutes), "c": cq_id})
    await db.commit()


def _deadline(row):
    return crud._as_datetime(row[4])


# ------------------------------------------------------------------------------------------- accept_deadline

class TestAcceptDeadline:
    NOW = datetime(2026, 12, 16, 12, 0)

    def test_daily_and_weekly_get_the_repeat_limit_quietly(self):
        assert quest_failure.accept_deadline("daily", None, None, self.NOW) == (self.NOW + timedelta(days=1), True)
        assert quest_failure.accept_deadline("weekly", None, None, self.NOW) == (self.NOW + timedelta(days=7), True)

    def test_own_shorter_or_equal_limit_wins_and_stays_a_timeout(self):
        assert quest_failure.accept_deadline("daily", 90, None, self.NOW) == (self.NOW + timedelta(minutes=90), False)
        assert quest_failure.accept_deadline("daily", DAY, None, self.NOW) == (self.NOW + timedelta(days=1), False)
        assert quest_failure.accept_deadline("weekly", 3 * DAY, None, self.NOW) == (
            self.NOW + timedelta(days=3), False)

    def test_own_longer_limit_loses_to_the_repeat_limit(self):
        assert quest_failure.accept_deadline("daily", 3 * DAY, None, self.NOW) == (
            self.NOW + timedelta(days=1), True)
        assert quest_failure.accept_deadline("weekly", 30 * DAY, None, self.NOW) == (
            self.NOW + timedelta(days=7), True)

    def test_non_repeating_types_unchanged(self):
        for quest_type in ("standard", "repeatable", None):
            assert quest_failure.accept_deadline(quest_type, None, None, self.NOW) == (None, False)
            assert quest_failure.accept_deadline(quest_type, 60, None, self.NOW) == (
                self.NOW + timedelta(minutes=60), False)

    def test_courier_daily_keeps_its_own_rules(self):
        items = [{"item_id": 5, "quantity": 1}]
        assert quest_failure.accept_deadline("daily", 60, items, self.NOW) == (self.NOW + timedelta(minutes=60), False)
        assert quest_failure.accept_deadline("daily", None, items, self.NOW) == (None, False)
        assert quest_failure.accept_deadline("weekly", 3 * WEEK, '[{"item_id": 5}]', self.NOW) == (
            self.NOW + timedelta(weeks=3), False)
        # an empty / broken list is not a courier quest
        assert quest_failure.accept_deadline("daily", None, [], self.NOW)[1] is True


# ------------------------------------------------------------------------------------------------- accept

class TestAccept:
    async def test_daily_deadline_set_at_accept(self, db):
        qid = await _quest(db, "daily")
        before = crud._utcnow()
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        row = await _row(db, cq)
        assert row[0] == "active" and bool(row[3]) is True
        assert before + timedelta(days=1) <= _deadline(row) <= crud._utcnow() + timedelta(days=1)

    async def test_weekly_deadline_set_at_accept(self, db):
        qid = await _quest(db, "weekly")
        before = crud._utcnow()
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        row = await _row(db, cq)
        assert bool(row[3]) is True
        assert before + timedelta(days=7) <= _deadline(row) <= crud._utcnow() + timedelta(days=7)

    async def test_own_shorter_limit_wins(self, db):
        qid = await _quest(db, "daily", time_limit_minutes=30)
        before = crud._utcnow()
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        row = await _row(db, cq)
        assert bool(row[3]) is False
        assert before + timedelta(minutes=30) <= _deadline(row) <= crud._utcnow() + timedelta(minutes=30)

    async def test_standard_and_repeatable_unchanged(self, db):
        plain = await _quest(db, "standard")
        again = await _quest(db, "repeatable")
        for qid in (plain, again):
            cq = (await crud.accept_quest(db, qid, CHAR)).id
            row = await _row(db, cq)
            assert row[4] is None and bool(row[3]) is False

    async def test_journal_shows_the_timer_and_the_quiet_flag(self, db):
        daily = await _quest(db, "daily")
        timed = await _quest(db, "standard", time_limit_minutes=60)
        await crud.accept_quest(db, daily, CHAR)
        await crud.accept_quest(db, timed, CHAR)
        by_quest = {q["quest_id"]: q for q in await _journal(db)}
        assert by_quest[daily]["deadline_at"] is not None
        assert DAY * 60 - 120 < by_quest[daily]["seconds_left"] <= DAY * 60
        assert by_quest[daily]["expires_quietly"] is True
        assert by_quest[timed]["expires_quietly"] is False
        # the response schema carries the flag
        assert schemas.ActiveQuestRead(**by_quest[daily]).expires_quietly is True


# ------------------------------------------------------------------------------------------------- expiry

class TestQuietExpiry:
    async def test_journal_read_removes_it_quietly_with_a_neutral_notice(self, db):
        qid = await _quest(db, "daily")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        notify = AsyncMock(return_value=None)
        assert await _journal(db, notify) == []
        row = await _row(db, cq)
        assert (row[0], row[1], row[2]) == ("expired", "expired", None)
        sent = notify.await_args.args[0]
        assert [(f["character_quest_id"], f["reason"]) for f in sent] == [(cq, "expired")]
        # not a failure: «Проваленные» is empty, no penalty claimed, no retake block
        failed = await crud.get_failed_quests(db, CHAR)
        assert failed["total"] == 0
        assert await scalar(db, "SELECT fail_penalty_state FROM character_quests WHERE id = :c", c=cq) is None
        assert await quest_failure.last_failures(db, CHAR, [qid]) == {}
        notify.reset_mock()
        await _journal(db, notify)
        notify.assert_not_awaited()

    async def test_retake_after_expiry(self, db):
        qid = await _quest(db, "daily", retry_cooldown_minutes=600)  # a failure cooldown would block — expiry not
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        again = (await _accept_route(db, qid))
        cq2 = again["character_quest_id"]
        assert cq2 != cq
        assert await status(db, cq) == "expired" and await status(db, cq2) == "active"
        assert bool((await _row(db, cq2))[3]) is True

    async def test_weekly_retake_after_expiry(self, db):
        qid = await _quest(db, "weekly")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        cq2 = (await crud.accept_quest(db, qid, CHAR)).id
        assert await status(db, cq) == "expired" and await status(db, cq2) == "active"

    async def test_own_timeout_still_fails(self, db):
        qid = await _quest(db, "daily", time_limit_minutes=30)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        await _journal(db)
        assert (await _row(db, cq))[:2] == ("failed", "timeout")

    async def test_standard_timeout_unchanged(self, db):
        qid = await _quest(db, "standard", time_limit_minutes=30)
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        await _journal(db)
        assert (await _row(db, cq))[:3] == ("failed", "timeout", "Время вышло")

    async def test_turn_in_and_abandon_of_an_expired_daily(self, db):
        qid = await _quest(db, "daily")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        out = await _abandon_route(db, qid)
        assert out == {"detail": quest_failure.TEXT_EXPIRED, "failed": False}
        assert await status(db, cq) == "expired"
        # a later turn-in attempt answers why
        failure = await crud.latest_quest_failure(db, CHAR, qid)
        assert quest_failure.failure_detail(failure) == quest_failure.TEXT_EXPIRED

    async def test_abandon_of_a_live_daily_is_a_plain_abandon(self, db):
        qid = await _quest(db, "daily")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        out = await _abandon_route(db, qid)
        assert out.get("failed") in (False, None)
        assert await status(db, cq) == "abandoned"

    async def test_sweep_expires_quietly(self, db):
        daily = await _quest(db, "daily")
        timed = await _quest(db, "standard", time_limit_minutes=5)
        cq1 = (await crud.accept_quest(db, daily, CHAR)).id
        cq2 = (await crud.accept_quest(db, timed, CHAR)).id
        await _expire(db, cq1)
        await _expire(db, cq2)
        with patch.object(quest_notify, "notify_failures", AsyncMock(return_value=None)):
            out = await quest_failure.sweep_once(db.info["sessionmaker"])
        assert sorted((f["character_quest_id"], f["reason"]) for f in out) == [(cq1, "expired"), (cq2, "timeout")]
        assert [await status(db, c) for c in (cq1, cq2)] == ["expired", "failed"]

    async def test_party_daily_run_expires_quietly(self, db):
        pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                                {"l": CHAR})).lastrowid
        for i, cid in enumerate((CHAR, OTHER_CHAR)):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                                  "VALUES (:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(i == 0)})
        await db.commit()
        qid = await _quest(db, "daily", is_party=True)
        await _accept_route(db, qid)
        rows = (await db.execute(text("SELECT id, quiet_expiry FROM character_quests WHERE quest_id = :q"),
                                 {"q": qid})).fetchall()
        assert len(rows) == 2 and all(bool(r[1]) for r in rows)
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE quest_id = :q"),
                         {"d": crud._utcnow() - timedelta(minutes=1), "q": qid})
        await db.commit()
        await _journal(db)
        assert {await status(db, int(r[0])) for r in rows} == {"expired"}
        assert await scalar(db, "SELECT fail_reason FROM quest_party_runs WHERE quest_id = :q", q=qid) == "expired"


class TestNotice:
    async def test_expired_notice_is_neutral(self, db):
        qid = await _quest(db, "daily", title="Патруль")
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await _expire(db, cq)
        failures = await quest_failure.refresh_character(db, CHAR)
        messages = await quest_notify.build_failure_messages(db, failures)
        assert [(m["kind"], m["message"]) for m in messages] == [
            (quest_notify.KIND_EXPIRED, "Срок задания «Патруль» истёк — оно снято без штрафа")]
        assert "провал" not in messages[0]["message"].lower()


# ------------------------------------------------------------------------------------------------ migration

def _load_082():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "082_repeat_quest_deadlines.py")
    spec = importlib.util.spec_from_file_location("mig082", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration:
    NOW = datetime(2026, 12, 16, 12, 0)

    def test_backfill_math(self):
        mod = _load_082()
        accepted = datetime(2026, 12, 10, 8, 30)
        assert mod.backfill_deadline("daily", None, accepted, self.NOW) == accepted + timedelta(days=1)
        assert mod.backfill_deadline("weekly", None, accepted, self.NOW) == accepted + timedelta(days=7)
        assert mod.backfill_deadline("weekly", None, "2026-12-10 08:30:00", self.NOW) == accepted + timedelta(days=7)
        assert mod.backfill_deadline("daily", None, None, self.NOW) == self.NOW + timedelta(days=1)
        assert mod.backfill_deadline("standard", None, accepted, self.NOW) is None
        assert mod.backfill_deadline("repeatable", None, accepted, self.NOW) is None
        assert mod.backfill_deadline("daily", '[{"item_id": 3, "quantity": 1}]', accepted, self.NOW) is None
        assert mod.REPEAT_LIMIT_MINUTES == quest_failure.REPEAT_LIMIT_MINUTES

    def test_upgrade_on_sqlite(self, tmp_path):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        mod = _load_082()
        engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, quest_type TEXT, issue_items TEXT)"))
            conn.execute(text("CREATE TABLE character_quests (id INTEGER PRIMARY KEY, quest_id INTEGER, "
                              "status TEXT, accepted_at DATETIME, deadline_at DATETIME)"))
            conn.execute(text("INSERT INTO quests VALUES (1, 'daily', NULL), (2, 'weekly', NULL), "
                              "(3, 'standard', NULL), (4, 'daily', '[{\"item_id\": 7}]')"))
            conn.execute(text(
                "INSERT INTO character_quests VALUES "
                "(1, 1, 'active', '2026-12-15 10:00:00', NULL), "   # daily -> +1 d, quiet
                "(2, 2, 'active', '2026-12-15 10:00:00', NULL), "   # weekly -> +7 d, quiet
                "(3, 3, 'active', '2026-12-15 10:00:00', NULL), "   # standard -> untouched
                "(4, 4, 'active', '2026-12-15 10:00:00', NULL), "   # courier daily -> untouched
                "(5, 1, 'completed', '2026-12-15 10:00:00', NULL), "  # not active -> untouched
                "(6, 1, 'active', '2026-12-15 10:00:00', '2026-12-15 11:00:00')"))  # own deadline kept
            for _ in range(2):  # idempotent
                with Operations.context(MigrationContext.configure(conn)):
                    mod.upgrade()
            rows = {int(r[0]): (r[1], int(r[2])) for r in conn.execute(text(
                "SELECT id, deadline_at, quiet_expiry FROM character_quests")).fetchall()}
        assert crud._as_datetime(rows[1][0]) == datetime(2026, 12, 16, 10, 0) and rows[1][1] == 1
        assert crud._as_datetime(rows[2][0]) == datetime(2026, 12, 22, 10, 0) and rows[2][1] == 1
        assert rows[3] == (None, 0) and rows[4] == (None, 0) and rows[5] == (None, 0)
        assert crud._as_datetime(rows[6][0]) == datetime(2026, 12, 15, 11, 0) and rows[6][1] == 0
