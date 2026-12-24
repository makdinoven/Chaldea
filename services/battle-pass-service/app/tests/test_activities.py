"""FEAT-265 — login calendar («Активности») + shared helpers; «Карты Таро» are in test_tarot.py.

Covers: one claim per Kyiv day per account (incl. a lost race on the unique constraint), the Kyiv day
boundary (winter and summer time), the calendar sequence (one slot per claim, max 20, month reset, a skipped
day skips nothing), grant failure -> pending -> idempotent retry, admin-only routes (403), validation
(422/400) and the no-active-character case.
"""
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import activities
import crud
from auth_http import UserRead
from conftest import TEST_USER, Character, ItemMirror
from models import ActCalendarClaim, ActCalendarSlot

# 2026-12-24 12:00 UTC = 14:00 Kyiv (winter, UTC+2)
NOON = datetime(2026, 12, 24, 12, 0, 0)


@pytest.fixture()
def deliveries(monkeypatch):
    item = AsyncMock(return_value=None)
    marks = AsyncMock(return_value=None)
    monkeypatch.setattr(crud, "_deliver_item", item)
    monkeypatch.setattr(crud, "_deliver_gold_xp", marks)
    return item, marks


@pytest.fixture()
async def world(db_session):
    db_session.add_all([
        Character(id=100, user_id=1, name="Клавдия"),
        Character(id=101, user_id=1, name="Второй"),
        ItemMirror(id=7, name="Зелье здоровья", image="potion.png", item_rarity="common"),
        ItemMirror(id=8, name="Кольцо", image="ring.png", item_rarity="rare"),
    ])
    await db_session.commit()
    return db_session


async def _set_month(db, month_key, slots=activities.CALENDAR_SLOTS, item_id=7):
    for n in range(1, slots + 1):
        db.add(ActCalendarSlot(month_key=month_key, slot=n, item_id=item_id if n % 2 else None,
                               quantity=1 if n % 2 else 0, marks=n))
    await db.commit()


def _user(**kw):
    data = TEST_USER.dict()
    data.update(kw)
    return UserRead(**data)


# ---------------------------------------------------------------------------
# Kyiv day boundary
# ---------------------------------------------------------------------------

class TestKyivDay:
    def test_winter_midnight_is_22_utc(self):
        assert activities.day_key(datetime(2026, 12, 24, 21, 59, 59)) == date(2026, 12, 24)
        assert activities.day_key(datetime(2026, 12, 24, 22, 0, 0)) == date(2026, 12, 25)

    def test_summer_midnight_is_21_utc(self):
        assert activities.day_key(datetime(2026, 7, 1, 20, 59, 59)) == date(2026, 7, 1)
        assert activities.day_key(datetime(2026, 7, 1, 21, 0, 0)) == date(2026, 7, 2)

    def test_next_reset(self):
        reset_at, seconds = activities.next_reset(datetime(2026, 12, 24, 21, 59, 0))
        assert reset_at.isoformat() == "2026-12-24T22:00:00+00:00"
        assert seconds == 60

    def test_next_reset_across_dst_change(self):
        # Kyiv switches to summer time on 2026-03-29 at 03:00; the next midnight is 21:00 UTC.
        reset_at, _ = activities.next_reset(datetime(2026, 3, 29, 10, 0, 0))
        assert reset_at.isoformat() == "2026-03-29T21:00:00+00:00"

    def test_month_helpers(self):
        assert activities.previous_month_key("2027-01") == "2026-12"
        assert activities.previous_month_key("2026-12") == "2026-11"
        assert activities.days_left_in_month(date(2026, 12, 24)) == 8
        assert activities.days_left_in_month(date(2027, 2, 28)) == 1


# ---------------------------------------------------------------------------
# Calendar
# ---------------------------------------------------------------------------

def _day(d):
    """Noon Kyiv of 2026-12-d."""
    return datetime(2026, 12, d, 10, 0, 0)


class TestCalendar:
    async def test_claim_advances_one_slot_per_day(self, world, deliveries):
        item, marks = deliveries
        await _set_month(world, "2026-12")
        out = await activities.claim(world, TEST_USER, now=_day(1))
        assert out["slot"] == 1 and out["claimed_count"] == 1
        assert out["reward"]["item_name"] == "Зелье здоровья" and out["reward"]["marks"] == 1
        item.assert_awaited_once_with(100, 7, 1, operation_key="activity_calendar:u:1:m:2026-12:s:1:item")
        marks.assert_awaited_once_with(100, xp=0, gold=1,
                                       idempotency_key="activity_calendar:u:1:m:2026-12:s:1:marks")
        with pytest.raises(activities.ActivityError) as exc:
            await activities.claim(world, TEST_USER, now=_day(1))
        assert exc.value.status_code == 409
        out = await activities.claim(world, TEST_USER, now=_day(2))
        assert out["slot"] == 2 and out["reward"]["item_id"] is None and out["reward"]["marks"] == 2

    async def test_skipped_days_do_not_skip_slots(self, world, deliveries):
        await _set_month(world, "2026-12")
        await activities.claim(world, TEST_USER, now=_day(1))
        out = await activities.claim(world, TEST_USER, now=_day(9))
        assert out["slot"] == 2

    async def test_max_20_per_month(self, world, deliveries):
        await _set_month(world, "2026-12")
        for d in range(1, 21):
            assert (await activities.claim(world, TEST_USER, now=_day(d)))["slot"] == d
        with pytest.raises(activities.ActivityError) as exc:
            await activities.claim(world, TEST_USER, now=_day(21))
        assert exc.value.status_code == 409 and "Все награды" in exc.value.detail
        status = await activities.calendar_status(world, TEST_USER, now=_day(21))
        assert status["claimed_count"] == 20 and status["can_claim"] is False
        assert status["next_slot"] is None

    async def test_month_reset_starts_from_slot_1(self, world, deliveries):
        await _set_month(world, "2026-12")
        await _set_month(world, "2027-01")
        for d in (30, 31):
            await activities.claim(world, TEST_USER, now=_day(d))
        # 2026-12-31 22:30 UTC = 2027-01-01 00:30 Kyiv
        out = await activities.claim(world, TEST_USER, now=datetime(2026, 12, 31, 22, 30))
        assert out["month_key"] == "2027-01" and out["slot"] == 1

    async def test_status_states(self, world, deliveries):
        await _set_month(world, "2026-12")
        await activities.claim(world, TEST_USER, now=_day(1))
        st = await activities.calendar_status(world, TEST_USER, now=_day(2))
        states = [s["state"] for s in st["slots"]]
        assert states[:3] == ["claimed", "available", "upcoming"]
        assert st["can_claim"] is True and st["claimed_count"] == 1 and st["next_slot"] == 2
        st = await activities.calendar_status(world, TEST_USER, now=_day(1))
        assert st["can_claim"] is False and st["claimed_today"] is True
        assert [s["state"] for s in st["slots"]][:2] == ["claimed", "upcoming"]

    async def test_not_configured(self, client, world, deliveries):
        resp = await client.post("/battle-pass/activities/calendar/claim")
        assert resp.status_code == 404 and resp.json()["detail"] == "Призы ещё не настроены"
        data = (await client.get("/battle-pass/activities/calendar")).json()
        assert data["configured"] is False and data["can_claim"] is False

    async def test_no_active_character(self, no_char_client, world, deliveries):
        await _set_month(world, activities.month_key_of(activities.day_key()))
        resp = await no_char_client.post("/battle-pass/activities/calendar/claim")
        assert resp.status_code == 400

    async def test_claim_via_http(self, client, world, deliveries):
        await _set_month(world, activities.month_key_of(activities.day_key()))
        resp = await client.post("/battle-pass/activities/calendar/claim")
        assert resp.status_code == 200 and resp.json()["slot"] == 1
        resp = await client.post("/battle-pass/activities/calendar/claim")
        assert resp.status_code == 409

    async def test_lost_race_does_not_grant_twice(self, world, deliveries, monkeypatch):
        item, _ = deliveries
        await _set_month(world, "2026-12")
        await activities.claim(world, TEST_USER, now=_day(1))
        real = activities._claim_of_day
        calls = {"n": 0}

        async def stale_first_read(db, user_id, day):
            calls["n"] += 1
            return None if calls["n"] == 1 else await real(db, user_id, day)

        monkeypatch.setattr(activities, "_claim_of_day", stale_first_read)
        with pytest.raises(activities.ActivityError) as exc:
            await activities.claim(world, TEST_USER, now=_day(1))
        assert exc.value.status_code == 409
        assert item.await_count == 1

    async def test_db_rejects_the_same_slot_twice(self, world):
        for d in (1, 2):
            world.add(ActCalendarClaim(user_id=1, month_key="2026-12", slot=1, day_key=date(2026, 12, d),
                                       character_id=100, marks=1))
        with pytest.raises(IntegrityError):
            await world.commit()
        await world.rollback()

    async def test_partial_failure_retries_with_the_same_keys(self, world, deliveries):
        item, marks = deliveries
        await _set_month(world, "2026-12")
        marks.side_effect = RuntimeError("ledger down")
        with pytest.raises(activities.ActivityError) as exc:
            await activities.claim(world, TEST_USER, now=_day(1))
        assert exc.value.status_code == 502
        st = await activities.calendar_status(world, TEST_USER, now=_day(1))
        assert st["slots"][0]["state"] == "pending" and st["can_claim"] is True
        marks.side_effect = None
        out = await activities.claim(world, TEST_USER, now=_day(1))
        assert out["slot"] == 1
        assert [c.kwargs["operation_key"] for c in item.await_args_list] == [
            "activity_calendar:u:1:m:2026-12:s:1:item"] * 2
        assert [c.kwargs["idempotency_key"] for c in marks.await_args_list] == [
            "activity_calendar:u:1:m:2026-12:s:1:marks"] * 2
        row = (await world.execute(select(ActCalendarClaim))).scalars().one()
        assert row.status == "granted"

    async def test_unconfigured_next_slot(self, world, deliveries):
        await _set_month(world, "2026-12", slots=1)
        await activities.claim(world, TEST_USER, now=_day(1))
        with pytest.raises(activities.ActivityError) as exc:
            await activities.claim(world, TEST_USER, now=_day(2))
        assert exc.value.status_code == 404


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

ADMIN_ROUTES = [
    ("get", "/battle-pass/admin/activities/tarot", None),
    ("put", "/battle-pass/admin/activities/tarot/cards/0", {"name": "Шут", "weight": 1, "rewards": []}),
    ("put", "/battle-pass/admin/activities/tarot/back", {"image_url": None}),
    ("get", "/battle-pass/admin/activities/calendar/2026-12", None),
    ("put", "/battle-pass/admin/activities/calendar/2026-12",
     {"slots": [{"slot": n, "marks": 1} for n in range(1, 21)]}),
    ("post", "/battle-pass/admin/activities/calendar/2026-12/copy-previous", None),
    ("put", "/battle-pass/admin/activities/calendar/2026-12/theme", {"title": "Месяц Инея"}),
]


def _full_month(**override):
    slots = [{"slot": n, "marks": n} for n in range(1, 21)]
    slots[0] = {"slot": 1, "item_id": 7, "quantity": 3, "marks": 0}
    return {"slots": slots, **override}


class TestAdmin:
    @pytest.mark.parametrize("method,url,body", ADMIN_ROUTES)
    async def test_requires_permission(self, unauthorized_client, method, url, body):
        kwargs = {"json": body} if body is not None else {}
        resp = await getattr(unauthorized_client, method)(url, **kwargs)
        assert resp.status_code == 403

    async def test_calendar_put_and_get(self, admin_client, world):
        resp = await admin_client.put("/battle-pass/admin/activities/calendar/2026-12", json=_full_month())
        assert resp.status_code == 200
        data = resp.json()
        assert len(data["slots"]) == 20 and data["slots"][0]["item_name"] == "Зелье здоровья"
        assert data["previous_month_key"] == "2026-11"
        # a second PUT replaces, not appends
        resp = await admin_client.put("/battle-pass/admin/activities/calendar/2026-12", json=_full_month())
        assert len(resp.json()["slots"]) == 20

    @pytest.mark.parametrize("body", [
        {"slots": [{"slot": n, "marks": 1} for n in range(1, 20)]},  # 19 slots
        {"slots": [{"slot": 1, "marks": 1} for _ in range(20)]},  # duplicates
        {"slots": [{"slot": n, "marks": 0} for n in range(1, 21)]},  # empty reward
        {"slots": [{"slot": n, "marks": 1001} for n in range(1, 21)]},  # too many marks
        {"slots": [{"slot": n, "marks": 1} for n in range(1, 20)] + [{"slot": 21, "marks": 1}]},
    ])
    async def test_calendar_validation(self, admin_client, world, body):
        resp = await admin_client.put("/battle-pass/admin/activities/calendar/2026-12", json=body)
        assert resp.status_code == 422

    async def test_calendar_bad_month_and_unknown_item(self, admin_client, world):
        assert (await admin_client.get("/battle-pass/admin/activities/calendar/2026-13")).status_code == 400
        body = _full_month()
        body["slots"][0]["item_id"] = 999
        resp = await admin_client.put("/battle-pass/admin/activities/calendar/2026-12", json=body)
        assert resp.status_code == 400

    async def test_copy_previous_month(self, admin_client, world):
        url = "/battle-pass/admin/activities/calendar/2027-01/copy-previous"
        assert (await admin_client.post(url)).status_code == 404
        await admin_client.put("/battle-pass/admin/activities/calendar/2026-12", json=_full_month())
        resp = await admin_client.post(url)
        assert resp.status_code == 200
        slots = resp.json()["slots"]
        assert len(slots) == 20 and slots[0]["item_id"] == 7 and slots[0]["quantity"] == 3
        assert resp.json()["month_key"] == "2027-01"


def test_item_grant_body_carries_the_operation_key_only_when_given():
    assert crud._item_body(7, 2, None) == {"item_id": 7, "quantity": 2}
    assert crud._item_body(7, 2, "k") == {"item_id": 7, "quantity": 2, "operation_key": "k"}
