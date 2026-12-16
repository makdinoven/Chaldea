"""FEAT-230 — quest pools: a board / an NPC shows N of its M daily (weekly) quests, the same subset for everyone,
rotating at 03:00 МСК (daily) / Monday 03:00 МСК (weekly); pinned quests always shown; a holder keeps, does and
turns in a rotated-out quest; a new take of a rotated-out quest is refused (409).

Runs on the FEAT-219 real-aiosqlite fixture (+ boards / action gates like the FEAT-222 player tests). The clock
is `crud._utcnow` (patched per test).
"""

import importlib.util
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_notify  # noqa: E402
import quest_pools  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, NPC, NPC_B, OTHER_CHAR, OTHER_USER, Network, db, event_loop, quest, route_patches, scalar, user,
)

BOARD = 70
WOLF = 4
MONDAY = datetime(2026, 12, 14, 12, 0)          # a Monday (quest week 2026-12-14)
DAILIES = (1, 2, 3, 4, 5, 6)                    # NPC dailies
POOL_N = 2


# ═══════════════════════════════════════════════════════════════════════════════ helpers

async def _world(db):
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    await conn.run_sync(models.ActionGate.__table__.create)
    await db.execute(text("DROP TABLE mob_templates"))
    await db.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, tier TEXT)"))
    await db.execute(text("INSERT INTO mob_templates VALUES (:m, 'Волк', NULL, 'normal')"), {"m": WOLF})
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True, sort_order=0))
    db.add(models.ActionGate(character_id=CHAR, location_id=LOC_A, action_type="board", target_ref=None,
                             status="open"))
    db.add(models.ActionGate(character_id=OTHER_CHAR, location_id=LOC_A, action_type="board", target_ref=None,
                             status="open"))
    await db.commit()


async def _npc_dailies(db, ids=DAILIES, npc_id=NPC, quest_type="daily", **cols):
    for qid in ids:
        await quest(db, qid, [(qid * 10, "kill_mob", WOLF, 1, True)], npc_id=npc_id, active=False,
                    quest_type=quest_type, **cols)


async def _board_quest(db, qid, quest_type="daily", active=False, **cols):
    cols.setdefault("turn_in_mode", "board")
    await quest(db, qid, [(qid * 10, "kill_mob", WOLF, 1, True)], npc_id=None, active=active,
                source_type="board", board_id=BOARD, quest_type=quest_type, **cols)


async def _pool(db, kind, source_id, daily=None, weekly=None):
    await quest_pools.save(db, kind, source_id, daily, weekly, MONDAY)


class _Clock:
    def __init__(self, now):
        self.patch = patch.object(crud, "_utcnow", MagicMock(return_value=now))

    def __enter__(self):
        self.patch.start()

    def __exit__(self, *exc):
        self.patch.stop()


def at(now):
    return _Clock(now)


async def _npc_ids(db, char=CHAR, now=MONDAY):
    with at(now):
        return [c["id"] for c in await crud.get_available_quests_for_npc(db, NPC, char)]


async def _board_ids(db, char=CHAR, now=MONDAY):
    with at(now):
        return [c["id"] for c in (await crud.get_board_quests(db, BOARD, char))["quests"]]


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _accept(db, qid, board_id=None, char=CHAR, uid=None, now=MONDAY):
    with at(now):
        return await main.accept_quest(
            quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char, board_id=board_id), session=db,
            current_user=user(uid) if uid else user())


def _expected(kind, source_id, quest_type, now, ids, n):
    return quest_pools.pick(kind, source_id, quest_type, now, ids, n)


def _find_day(kind, source_id, ids, n, qid, shown, start=MONDAY, days=60):
    """The first quest day from `start` where `qid` is (shown=True) / is not (False) in the daily subset."""
    for d in range(days):
        now = start + timedelta(days=d)
        if (qid in _expected(kind, source_id, "daily", now, ids, n)) == shown:
            return now
    raise AssertionError("no such day")  # pragma: no cover


# ═══════════════════════════════════════════════════════════════════════════════ the pick itself

class TestPick:

    def test_same_period_same_subset(self):
        a = quest_pools.pick("board", 1, "daily", MONDAY, DAILIES, 3)
        for hour in (0, 5, 23):
            assert quest_pools.pick("board", 1, "daily", MONDAY.replace(hour=hour), DAILIES, 3) == a
        assert len(a) == 3 and a <= set(DAILIES)

    def test_different_days_differ(self):
        subsets = {frozenset(quest_pools.pick("board", 1, "daily", MONDAY + timedelta(days=d), DAILIES, 3))
                   for d in range(14)}
        assert len(subsets) > 3  # it really rotates

    def test_source_matters_order_does_not(self):
        days = [MONDAY + timedelta(days=d) for d in range(10)]
        board = [quest_pools.pick("board", 1, "daily", d, DAILIES, 2) for d in days]
        other = [quest_pools.pick("board", 2, "daily", d, DAILIES, 2) for d in days]
        assert board != other  # two boards with the same quest ids do not rotate in lockstep
        assert quest_pools.pick("npc", 9, "daily", MONDAY, [6, 5, 4, 3, 2, 1, 1], 2) == \
            quest_pools.pick("npc", 9, "daily", MONDAY, DAILIES, 2)

    @pytest.mark.parametrize("n", [None, 0, 6, 7, 50])
    def test_no_pool_or_n_at_least_m_shows_everything(self, n):
        assert quest_pools.pick("npc", 9, "daily", MONDAY, DAILIES, n) == set(DAILIES)

    def test_weekly_changes_only_at_monday_0000_utc(self):
        # the whole quest week (Mon 00:00 .. Sun 23:59:59 UTC) has one subset; the next week starts at Monday 00:00
        # UTC = 03:00 МСК
        ids = list(range(1, 9))
        for week in range(8):
            monday = datetime(2026, 12, 14) + timedelta(weeks=week)
            subset = quest_pools.pick("board", 5, "weekly", monday, ids, 2)
            assert quest_pools.pick("board", 5, "weekly", monday + timedelta(days=6, hours=23, minutes=59), ids,
                                    2) == subset
            assert quest_pools.period_key("weekly", monday - timedelta(seconds=1)) == \
                (monday - timedelta(days=7)).date().isoformat()
            assert quest_pools.period_key("weekly", monday) == monday.date().isoformat()
        weeks = {frozenset(quest_pools.pick("board", 5, "weekly", datetime(2026, 12, 14) + timedelta(weeks=w), ids, 2))
                 for w in range(8)}
        assert len(weeks) > 2

    def test_daily_changes_at_0000_utc(self):
        assert quest_pools.period_key("daily", datetime(2026, 12, 14, 23, 59, 59)) == "2026-12-14"
        assert quest_pools.period_key("daily", datetime(2026, 12, 15, 0, 0)) == "2026-12-15"

    def test_day_and_week_helpers_agree_with_crud(self):
        for d in range(10):
            now = MONDAY + timedelta(days=d, hours=d)
            assert quest_pools.day_start(now) == crud.quest_day_start(now)
            assert quest_pools.week_start(now) == crud.quest_week_start(now)
        assert quest_pools.next_change("daily", MONDAY).isoformat() == "2026-12-15T00:00:00+00:00"
        assert quest_pools.next_change("weekly", MONDAY).isoformat() == "2026-12-21T00:00:00+00:00"

    def test_which_quests_may_rotate(self):
        q = lambda **kw: SimpleNamespace(**{"id": 1, "quest_type": "daily", "pool_pinned": False,  # noqa: E731
                                            "source_type": "npc", "npc_id": 9, "board_id": None, **kw})
        assert quest_pools.may_rotate(q())
        assert quest_pools.may_rotate(q(quest_type="weekly", source_type="board", board_id=3, npc_id=None))
        assert quest_pools.may_rotate(q(source_type=None))  # legacy NULL source = NPC
        assert not quest_pools.may_rotate(q(quest_type="standard"))
        assert not quest_pools.may_rotate(q(quest_type="repeatable"))
        assert not quest_pools.may_rotate(q(pool_pinned=True))
        assert not quest_pools.may_rotate(q(source_type="item"))
        assert not quest_pools.may_rotate(q(source_type="board", board_id=None))  # an orphan
        assert not quest_pools.may_rotate(MagicMock())  # a test double never rotates


# ═══════════════════════════════════════════════════════════════════════════════ NPC lists

class TestNpcPool:

    async def test_backward_compatible_without_a_pool(self, db):
        await _npc_dailies(db)
        cards = None
        with at(MONDAY):
            cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert [c["id"] for c in cards] == list(DAILIES)
        assert {c["rotates"] for c in cards} == {None}
        assert (await _accept(db, 1))["detail"] == "Квест принят"

    async def test_n_of_m_same_for_everyone_and_stable(self, db):
        await _npc_dailies(db)
        await quest(db, 20, [(200, "kill_mob", WOLF, 1, True)], active=False)                 # standard
        await quest(db, 21, [(210, "kill_mob", WOLF, 1, True)], active=False, quest_type="repeatable")
        await quest(db, 22, [(220, "kill_mob", WOLF, 1, True)], active=False, quest_type="daily", pool_pinned=True)
        await _pool(db, "npc", NPC, daily=POOL_N)
        expected = _expected("npc", NPC, "daily", MONDAY, DAILIES, POOL_N)
        mine = await _npc_ids(db)
        assert mine == sorted(expected) + [20, 21, 22]   # pinned / standard / repeatable always shown
        assert await _npc_ids(db) == mine                # no reroll on refresh
        assert await _npc_ids(db, char=OTHER_CHAR) == mine  # character-independent
        with at(MONDAY):
            cards = {c["id"]: c for c in await crud.get_available_quests_for_npc(db, NPC, CHAR)}
        assert cards[sorted(expected)[0]]["rotates"] == "daily"
        assert (cards[20]["rotates"], cards[21]["rotates"], cards[22]["rotates"]) == (None, None, None)

    async def test_rotates_with_the_day(self, db):
        await _npc_dailies(db)
        await _pool(db, "npc", NPC, daily=POOL_N)
        seen = {tuple(await _npc_ids(db, now=MONDAY + timedelta(days=d))) for d in range(10)}
        assert len(seen) > 2
        for d in range(5):
            now = MONDAY + timedelta(days=d)
            assert set(await _npc_ids(db, now=now)) == _expected("npc", NPC, "daily", now, DAILIES, POOL_N)

    async def test_pinned_always_shown(self, db):
        await _npc_dailies(db)
        await _npc_dailies(db, ids=(30,), pool_pinned=True)
        await _pool(db, "npc", NPC, daily=1)
        for d in range(10):
            ids = await _npc_ids(db, now=MONDAY + timedelta(days=d))
            assert 30 in ids and len(ids) == 2

    async def test_n_at_least_m_shows_all(self, db):
        await _npc_dailies(db, ids=(1, 2))
        await _pool(db, "npc", NPC, daily=5)
        assert await _npc_ids(db) == [1, 2]

    async def test_switched_off_quest_is_not_a_candidate(self, db):
        await _npc_dailies(db, ids=(1, 2))
        await _npc_dailies(db, ids=(3,), is_active=False)
        await _pool(db, "npc", NPC, daily=1)
        cands = await quest_pools.candidates(db, ("npc", NPC))
        assert [q for q, _t in cands["daily"]] == [1, 2]

    async def test_locks_apply_after_the_rotation(self, db):
        """A locked quest of today's subset is shown with its padlock (not replaced by another one)."""
        await _npc_dailies(db, ids=(1, 2, 3, 4), min_level=99)
        await _pool(db, "npc", NPC, daily=2)
        with at(MONDAY):
            cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert {c["id"] for c in cards} == _expected("npc", NPC, "daily", MONDAY, (1, 2, 3, 4), 2)
        assert all(c["locked_reason"] for c in cards)

    async def test_take_refused_when_rotated_out(self, db):
        await _npc_dailies(db)
        await _pool(db, "npc", NPC, daily=POOL_N)
        hidden_day = _find_day("npc", NPC, DAILIES, POOL_N, 1, shown=False)
        assert await _refused(_accept(db, 1, now=hidden_day)) == (409, quest_pools.MSG_NOT_TODAY)
        shown_day = _find_day("npc", NPC, DAILIES, POOL_N, 1, shown=True)
        assert (await _accept(db, 1, now=shown_day))["detail"] == "Квест принят"

    async def test_dialogue_give_quest_refused_when_rotated_out(self, db):
        await _npc_dailies(db)
        await _pool(db, "npc", NPC, daily=POOL_N)
        hidden_day = _find_day("npc", NPC, DAILIES, POOL_N, 1, shown=False)
        with at(hidden_day):
            assert await _refused(main._action_give_quest(db, CHAR, NPC, {"quest_id": 1})) == \
                (409, quest_pools.MSG_NOT_TODAY)

    async def test_holder_keeps_and_turns_in_at_the_npc(self, db):
        await _npc_dailies(db, turn_in_mode="npc")
        await _pool(db, "npc", NPC, daily=POOL_N)
        shown_day = _find_day("npc", NPC, DAILIES, POOL_N, 1, shown=True)
        await _accept(db, 1, now=shown_day)
        hidden_day = _find_day("npc", NPC, DAILIES, POOL_N, 1, shown=False, start=shown_day)
        with at(hidden_day):
            mine = {c["id"]: c for c in await crud.get_available_quests_for_npc(db, NPC, CHAR)}
            theirs = [c["id"] for c in await crud.get_available_quests_for_npc(db, NPC, OTHER_CHAR)]
            offers = await crud.get_npc_turn_in_offers(db, CHAR, NPC)
        assert mine[1]["player_status"] == "active" and 1 not in theirs  # hidden ≠ broken
        assert [o["quest_id"] for o in offers] == [1]
        # a second take is «already accepted», not «not today»
        assert await _refused(_accept(db, 1, now=hidden_day)) == (400, crud.MSG_QUEST_ALREADY_ACCEPTED)
        await db.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await db.commit()
        net = Network()
        patches = route_patches(net)
        for p in patches:
            p.start()
        try:
            with at(hidden_day):
                await main.complete_quest(quest_id=1, body=schemas.QuestCompleteRequest(character_id=CHAR, npc_id=NPC),
                                          request=MagicMock(), session=db, current_user=user())
        finally:
            for p in reversed(patches):
                p.stop()
        assert await scalar(db, "SELECT status FROM character_quests WHERE quest_id = 1") == "completed"
        # the turn-in stamps the real clock; pin it to the simulated day
        await db.execute(text("UPDATE character_quests SET completed_at = :at WHERE quest_id = 1"),
                         {"at": hidden_day})
        await db.commit()
        with at(hidden_day):
            done = {c["id"]: c for c in await crud.get_available_quests_for_npc(db, NPC, CHAR)}
        assert done[1]["player_status"] == "completed"  # «Выполнено» stays visible today


# ═══════════════════════════════════════════════════════════════════════════════ boards

class TestBoardPool:

    async def test_board_daily_and_weekly_with_pinned(self, db):
        await _world(db)
        for qid in (1, 2, 3, 4):
            await _board_quest(db, qid)
        for qid in (5, 6, 7):
            await _board_quest(db, qid, quest_type="weekly")
        await _board_quest(db, 8, quest_type="weekly", pool_pinned=True)  # «Розыск» P1
        await _board_quest(db, 9)                                         # a one-time note
        await db.execute(text("UPDATE quests SET quest_type = 'standard' WHERE id = 9"))
        await db.commit()
        await _pool(db, "board", BOARD, daily=2, weekly=1)
        expected = sorted(_expected("board", BOARD, "daily", MONDAY, (1, 2, 3, 4), 2)
                          | _expected("board", BOARD, "weekly", MONDAY, (5, 6, 7), 1) | {8, 9})
        assert await _board_ids(db) == expected
        assert await _board_ids(db, char=OTHER_CHAR) == expected
        with at(MONDAY):
            view = await crud.get_board_quests(db, BOARD, CHAR)
            listing = await crud.get_location_boards(db, LOC_A, CHAR)
        assert view["board"]["notes_count"] == len(expected) == listing["boards"][0]["notes_count"]

    async def test_weekly_rotation_at_the_monday_boundary(self, db):
        await _world(db)
        ids = tuple(range(1, 9))
        for qid in ids:
            await _board_quest(db, qid, quest_type="weekly")
        await _pool(db, "board", BOARD, weekly=2)
        for week in range(6):
            monday = datetime(2026, 12, 14) + timedelta(weeks=week)
            subset = await _board_ids(db, now=monday)
            assert set(subset) == _expected("board", BOARD, "weekly", monday, ids, 2)
            assert await _board_ids(db, now=monday + timedelta(days=6, hours=23, minutes=59)) == subset
            before = await _board_ids(db, now=monday - timedelta(seconds=1))
            assert set(before) == _expected("board", BOARD, "weekly", monday - timedelta(days=7), ids, 2)

    async def test_weekly_take_refusal_message(self, db):
        await _world(db)
        for qid in (1, 2, 3):
            await _board_quest(db, qid, quest_type="weekly")
        await _pool(db, "board", BOARD, weekly=1)
        out = sorted({1, 2, 3} - _expected("board", BOARD, "weekly", MONDAY, (1, 2, 3), 1))[0]
        assert await _refused(_accept(db, out, BOARD)) == (409, quest_pools.MSG_NOT_THIS_WEEK)

    async def test_active_rotated_out_board_quest_is_turned_in_at_the_board(self, db):
        await _world(db)
        for qid in (1, 2, 3, 4):
            await _board_quest(db, qid)
        await _pool(db, "board", BOARD, daily=1)
        shown_day = _find_day("board", BOARD, (1, 2, 3, 4), 1, 1, shown=True)
        assert (await _accept(db, 1, BOARD, now=shown_day))["detail"] == "Квест принят"
        hidden_day = _find_day("board", BOARD, (1, 2, 3, 4), 1, 1, shown=False, start=shown_day)
        # FEAT-242: a daily expires 24 h after accept — keep the held row alive until the hidden day
        await db.execute(text("UPDATE character_quests SET deadline_at = :d"), {"d": hidden_day + timedelta(days=1)})
        await db.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await db.commit()
        assert 1 in await _board_ids(db, now=hidden_day)                     # the holder still sees it
        assert 1 not in await _board_ids(db, char=OTHER_CHAR, now=hidden_day)  # nobody else does
        assert await _refused(_accept(db, 1, BOARD, char=OTHER_CHAR, uid=OTHER_USER, now=hidden_day)) == \
            (409, quest_pools.MSG_NOT_TODAY)
        with at(hidden_day):
            offers = (await crud.get_board_turn_in_offers(db, CHAR, [BOARD]))[BOARD]
        assert [(o["quest_id"], o["ready"]) for o in offers] == [(1, True)]
        patches = route_patches(Network())
        for p in patches:
            p.start()
        try:
            with at(hidden_day):
                await main.complete_quest(
                    quest_id=1, body=schemas.QuestCompleteRequest(character_id=CHAR, board_id=BOARD),
                    request=MagicMock(), session=db, current_user=user())
        finally:
            for p in reversed(patches):
                p.stop()
        assert await scalar(db, "SELECT status FROM character_quests WHERE quest_id = 1") == "completed"

    async def test_board_delete_removes_its_pool(self, db):
        await _world(db)
        await _pool(db, "board", BOARD, daily=2)
        await crud.delete_board(db, BOARD)
        assert await scalar(db, "SELECT COUNT(*) FROM quest_source_pools") == 0


# ═══════════════════════════════════════════════════════════════════════════════ notifications

class TestUnlockNotifications:

    async def test_rotated_out_dependents_are_not_announced(self, db):
        await _npc_dailies(db)
        await _pool(db, "npc", NPC, daily=POOL_N)
        shown = _expected("npc", NPC, "daily", MONDAY, DAILIES, POOL_N)
        rows = [(qid, f"Квест {qid}", NPC, 1, None, None, None, None, "npc", None, None, None, "daily", 0)
                for qid in DAILIES]
        rows.append((40, "Разовое", NPC, 1, None, None, None, None, "npc", None, None, None, "standard", 0))
        with at(MONDAY):
            hidden = await quest_notify._rotated_out(db, rows)
        assert hidden == set(DAILIES) - shown
        assert await quest_notify._rotated_out(db, [r[:12] for r in rows]) == set()  # short rows: no rotation info

    async def test_build_unlock_messages_skips_rotated_out(self, db):
        await quest(db, 50, active=False)  # the prerequisite, completed once below
        await _npc_dailies(db)
        for qid in DAILIES:
            db.add(models.QuestPrerequisite(quest_id=qid, required_quest_id=50))
        await db.commit()
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status, completed_at) "
                              "VALUES (500, :c, 50, 'completed', '2026-12-14 10:00:00')"), {"c": CHAR})
        await db.commit()
        await _pool(db, "npc", NPC, daily=POOL_N)
        await db.execute(text("UPDATE characters SET user_id = 5 WHERE id = :c"), {"c": CHAR})
        await db.commit()
        with at(MONDAY), patch.object(quest_notify.faction_read, "in_any_faction", AsyncMock(return_value=False)):
            messages = await quest_notify.build_unlock_messages(db, CHAR, 50)
        assert {m["quest_id"] for m in messages} == _expected("npc", NPC, "daily", MONDAY, DAILIES, POOL_N)


# ═══════════════════════════════════════════════════════════════════════════════ admin

class TestAdmin:

    def test_write_validation(self):
        assert schemas.QuestPoolWrite(daily_size=3, weekly_size=None).daily_size == 3
        assert schemas.QuestPoolWrite().dict() == {"daily_size": None, "weekly_size": None}
        for bad in ({"daily_size": -1}, {"weekly_size": 51}, {"daily_size": "много"}):
            with pytest.raises(ValidationError):
                schemas.QuestPoolWrite(**bad)

    async def test_unknown_source(self, db):
        await _world(db)
        assert await _refused(quest_pools.admin_view(db, "item", 1)) == (422, quest_pools.MSG_UNKNOWN_SOURCE)
        assert await _refused(quest_pools.admin_view(db, "board", 999)) == (404, quest_pools.MSG_BOARD_NOT_FOUND)
        assert await _refused(quest_pools.save(db, "npc", CHAR, 1, None)) == (404, quest_pools.MSG_NPC_NOT_FOUND)

    async def test_save_upsert_and_clear(self, db):
        await quest_pools.save(db, "npc", NPC, 2, None, MONDAY)
        await quest_pools.save(db, "npc", NPC, 3, 1, MONDAY)
        assert (await quest_pools.pool_settings(db, [("npc", NPC)])) == {("npc", NPC): (3, 1)}
        await quest_pools.save(db, "npc", NPC, 0, None, MONDAY)  # 0 = no pool -> the row is gone
        assert await scalar(db, "SELECT COUNT(*) FROM quest_source_pools") == 0

    async def test_preview_endpoint(self, db):
        await _npc_dailies(db)
        await _npc_dailies(db, ids=(30,), quest_type="weekly", pool_pinned=True)
        with at(MONDAY):
            view = await main.admin_put_quest_pool(
                source_kind="npc", source_id=NPC, body=schemas.QuestPoolWrite(daily_size=2), session=db,
                admin=user(role="admin"))
        view = schemas.QuestPoolView(**view)
        assert (view.daily_size, view.weekly_size, view.daily_total, view.weekly_total) == (2, None, 6, 0)
        assert [p.id for p in view.pinned] == [30]
        today, tomorrow = view.days
        assert (today.label, today.date, tomorrow.label, tomorrow.date) == \
            ("today", "2026-12-14", "tomorrow", "2026-12-15")
        assert {q.id for q in today.daily} == _expected("npc", NPC, "daily", MONDAY, DAILIES, 2)
        assert {q.id for q in tomorrow.daily} == \
            _expected("npc", NPC, "daily", MONDAY + timedelta(days=1), DAILIES, 2)
        assert set(await _npc_ids(db)) == {q.id for q in today.daily} | {30}  # the preview = the player view
        other = await main.admin_get_quest_pool(source_kind="npc", source_id=NPC, on=date(2026, 12, 20), session=db,
                                                admin=user(role="admin"))
        assert other["days"][0]["date"] == "2026-12-20"
        assert {q["id"] for q in other["days"][0]["daily"]} == \
            _expected("npc", NPC, "daily", datetime(2026, 12, 20, 12), DAILIES, 2)

    async def test_pinned_flag_on_quest_admin(self, db):
        created = await crud.create_quest(db, {
            "npc_id": NPC, "title": "Дрова", "quest_type": "daily", "pool_pinned": True, "objectives": []})
        assert bool(created.pool_pinned) is True
        assert schemas.QuestRead(id=1, title="Дрова", pool_pinned=None).pool_pinned is False
        assert schemas.QuestRead(id=1, title="Дрова", pool_pinned=1).pool_pinned is True
        assert schemas.QuestUpdate(pool_pinned=False).pool_pinned is False


# ═══════════════════════════════════════════════════════════════════════════════ migration 075

def _load_075():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "075_quest_pools.py")
    spec = importlib.util.spec_from_file_location("mig075", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_075_chain():
    mod = _load_075()
    assert mod.revision == "075_quest_pools" and len(mod.revision) <= 32
    assert mod.down_revision == "074_courier_quests"


def test_migration_075_rerunnable(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_075()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("INSERT INTO quests (id, title) VALUES (1, 'Дрова')"))
        for _ in range(2):  # the second run is a no-op
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        assert "pool_pinned" in {c["name"] for c in inspect(conn).get_columns("quests")}
        assert conn.execute(text("SELECT pool_pinned FROM quests WHERE id = 1")).scalar() == 0
        assert "quest_source_pools" in inspect(conn).get_table_names()
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
            mod.downgrade()  # re-runnable both ways
        assert "quest_source_pools" not in inspect(conn).get_table_names()
        assert {c["name"] for c in inspect(conn).get_columns("quests")} == {"id", "title"}
    engine.dispose()


def test_model_matches_the_migration():
    t = models.QuestSourcePool.__table__
    assert {c.name for c in t.columns} == {"id", "source_kind", "source_id", "daily_size", "weekly_size", "updated_at"}
    assert "uq_quest_source_pools_source" in {c.name for c in t.constraints}
    assert not t.foreign_keys  # polymorphic source: no FK (so no FK index needed)
    assert not models.Quest.__table__.c.pool_pinned.nullable
