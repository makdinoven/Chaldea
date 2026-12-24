"""FEAT-265 — login-calendar upgrades: milestone days, the month theme, and the /home daily hints.

Covers: milestone defaults (5/10/15/20) and explicit toggles, «copy previous month» keeps the flags; the theme
PUT (create / update / clear), validation (lengths, image URL whitelist `/calendar_images/`, month_key format),
the theme in the player status and the admin view; `daily-hints` (calendar gift / Tarot pick waiting) and that
it never deals the Tarot six; 403 for non-admins is in test_activities.py::ADMIN_ROUTES.
"""
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

import activities
import crud
from conftest import TEST_USER, Character, CharacterAttributesMirror
from models import (
    ActCalendarSlot, ActTarotCard, ActTarotDraw, ActTarotReward, BpLevel, BpMission, BpReward, BpSeason,
    BpUserMissionProgress, BpUserProgress, BpUserReward,
)

NOON = datetime(2026, 12, 24, 12, 0, 0)
ADMIN = "/battle-pass/admin/activities/calendar"
IMG = "https://s3.example/bucket/calendar_images/frost.webp"


@pytest.fixture()
def deliveries(monkeypatch):
    item, marks = AsyncMock(), AsyncMock()
    monkeypatch.setattr(crud, "_deliver_item", item)
    monkeypatch.setattr(crud, "_deliver_gold_xp", marks)
    return item, marks


@pytest.fixture()
async def world(db_session):
    db_session.add_all([
        Character(id=100, user_id=1, name="Клавдия"),
        CharacterAttributesMirror(character_id=100, active_experience=0),
    ])
    await db_session.commit()
    return db_session


def _month(per_slot=None):
    per_slot = per_slot or {}
    return {"slots": [{"slot": n, "marks": n, **per_slot.get(n, {})} for n in range(1, 21)]}


async def _seed_month(db, month_key):
    for n in range(1, 21):
        db.add(ActCalendarSlot(month_key=month_key, slot=n, marks=n, quantity=0,
                               is_milestone=n in activities.CALENDAR_DEFAULT_MILESTONES))
    await db.commit()


async def _seed_tarot(db, eligible=6):
    for i in range(22):
        card = ActTarotCard(id=i, name=f"Карта {i}", weight=1 if i < eligible else 0)
        card.rewards.append(ActTarotReward(sort_order=0, kind="marks", amount=1))
        db.add(card)
    await db.commit()


class TestMilestones:
    async def test_defaults_when_omitted(self, admin_client, world):
        resp = await admin_client.put(f"{ADMIN}/2026-12", json=_month())
        assert resp.status_code == 200
        flags = {s["slot"] for s in resp.json()["slots"] if s["is_milestone"]}
        assert flags == {5, 10, 15, 20}

    async def test_explicit_toggles(self, admin_client, world):
        body = _month({3: {"is_milestone": True}, 5: {"is_milestone": False}})
        resp = await admin_client.put(f"{ADMIN}/2026-12", json=body)
        flags = {s["slot"] for s in resp.json()["slots"] if s["is_milestone"]}
        assert flags == {3, 10, 15, 20}

    async def test_copy_previous_keeps_flags(self, admin_client, world):
        body = _month({7: {"is_milestone": True}, 20: {"is_milestone": False}})
        assert (await admin_client.put(f"{ADMIN}/2026-11", json=body)).status_code == 200
        resp = await admin_client.post(f"{ADMIN}/2026-12/copy-previous")
        assert resp.status_code == 200
        flags = {s["slot"] for s in resp.json()["slots"] if s["is_milestone"]}
        assert flags == {5, 7, 10, 15}

    async def test_player_status_carries_the_flag(self, world, deliveries):
        await _seed_month(world, "2026-12")
        st = await activities.calendar_status(world, TEST_USER, now=NOON)
        assert [s["slot"] for s in st["slots"] if s["is_milestone"]] == [5, 10, 15, 20]


class TestTheme:
    async def test_default_is_none(self, world, deliveries):
        await _seed_month(world, "2026-12")
        st = await activities.calendar_status(world, TEST_USER, now=NOON)
        assert st["theme"] is None

    async def test_create_update_clear(self, admin_client, world):
        url = f"{ADMIN}/2026-12/theme"
        resp = await admin_client.put(url, json={"title": "  Месяц Инея ", "flavor": "Иней на страницах.",
                                                 "image_url": IMG})
        assert resp.status_code == 200
        assert resp.json()["theme"] == {"title": "Месяц Инея", "flavor": "Иней на страницах.", "image_url": IMG}
        resp = await admin_client.put(url, json={"title": "Месяц Метелей"})
        assert resp.json()["theme"] == {"title": "Месяц Метелей", "flavor": None, "image_url": None}
        got = (await admin_client.get(f"{ADMIN}/2026-12")).json()
        assert got["theme"]["title"] == "Месяц Метелей"
        # another month is untouched
        assert (await admin_client.get(f"{ADMIN}/2027-01")).json()["theme"] is None
        resp = await admin_client.put(url, json={"title": " ", "flavor": "", "image_url": None})
        assert resp.status_code == 200 and resp.json()["theme"] is None
        assert (await admin_client.get(f"{ADMIN}/2026-12")).json()["theme"] is None

    async def test_theme_in_player_status(self, admin_client, world, deliveries):
        await _seed_month(world, "2026-12")
        await admin_client.put(f"{ADMIN}/2026-12/theme", json={"title": "Месяц Инея"})
        st = await activities.calendar_status(world, TEST_USER, now=NOON)
        assert st["theme"]["title"] == "Месяц Инея"

    async def test_copy_previous_does_not_copy_the_theme(self, admin_client, world):
        await admin_client.put(f"{ADMIN}/2026-11", json=_month())
        await admin_client.put(f"{ADMIN}/2026-11/theme", json={"title": "Листопад"})
        resp = await admin_client.post(f"{ADMIN}/2026-12/copy-previous")
        assert resp.json()["theme"] is None

    @pytest.mark.parametrize("body", [
        {"title": "x" * 65},
        {"flavor": "x" * 201},
        {"image_url": "https://evil.example/x.webp"},
        {"image_url": "https://s3.example/bucket/tarot_images/x.webp"},
        {"image_url": "javascript:alert(1)//calendar_images/"},
        {"image_url": "https://s3.example/calendar_images/" + "x" * 512},
    ])
    async def test_validation(self, admin_client, world, body):
        assert (await admin_client.put(f"{ADMIN}/2026-12/theme", json=body)).status_code == 422

    @pytest.mark.parametrize("month", ["2026-13", "2026-1", "26-12", "abcd-ef"])
    async def test_bad_month_key(self, admin_client, world, month):
        assert (await admin_client.put(f"{ADMIN}/{month}/theme", json={"title": "x"})).status_code == 400

    async def test_title_at_the_limit_is_ok(self, admin_client, world):
        resp = await admin_client.put(f"{ADMIN}/2026-12/theme", json={"title": "x" * 64, "flavor": "y" * 200})
        assert resp.status_code == 200


class TestDailyHints:
    async def test_both_waiting(self, world, deliveries):
        await _seed_month(world, "2026-12")
        await _seed_tarot(world)
        hints = await activities.daily_hints(world, TEST_USER, now=NOON)
        assert hints == {"calendar_available": True, "tarot_available": True, "battle_pass_claimable": False}
        # read-only: the Tarot six are not dealt by the hint
        assert (await world.execute(select(ActTarotDraw))).scalars().all() == []

    async def test_nothing_configured(self, world, deliveries):
        await _seed_tarot(world, eligible=5)
        hints = await activities.daily_hints(world, TEST_USER, now=NOON)
        assert hints == {"calendar_available": False, "tarot_available": False, "battle_pass_claimable": False}

    async def test_disappear_after_claim_and_pick(self, world, deliveries):
        await _seed_month(world, "2026-12")
        await _seed_tarot(world)
        await activities.claim(world, TEST_USER, now=NOON)
        await activities.tarot_pick(world, TEST_USER, 0, now=NOON)
        hints = await activities.daily_hints(world, TEST_USER, now=NOON)
        assert hints == {"calendar_available": False, "tarot_available": False, "battle_pass_claimable": False}

    async def test_pending_tarot_still_hints(self, world, deliveries):
        await _seed_tarot(world)
        _, marks = deliveries
        marks.side_effect = RuntimeError("down")
        with pytest.raises(activities.ActivityError):
            await activities.tarot_pick(world, TEST_USER, 0, now=NOON)
        assert (await activities.daily_hints(world, TEST_USER, now=NOON))["tarot_available"] is True

    async def test_dealt_but_not_picked_hints(self, world, deliveries):
        await _seed_tarot(world)
        await activities.tarot_status(world, TEST_USER, now=NOON)
        assert (await activities.daily_hints(world, TEST_USER, now=NOON))["tarot_available"] is True

    async def test_no_active_character(self, no_char_client, world):
        resp = await no_char_client.get("/battle-pass/activities/daily-hints")
        assert resp.status_code == 200
        assert resp.json() == {"calendar_available": False, "tarot_available": False, "battle_pass_claimable": False}

    async def test_http_shape(self, client, world):
        resp = await client.get("/battle-pass/activities/daily-hints")
        assert resp.status_code == 200 and set(resp.json()) == {"calendar_available", "tarot_available", "battle_pass_claimable"}


# ---------------------------------------------------------------------------
# Battle pass: something to claim right now
# ---------------------------------------------------------------------------

async def _season(db, *, ended=False, grace=False, level=2, premium=False, enrolled=True):
    now = datetime.utcnow()
    if ended:
        start, end, grace_end = now - timedelta(days=60), now - timedelta(days=20), now - timedelta(days=10)
    elif grace:
        start, end, grace_end = now - timedelta(days=30), now - timedelta(days=1), now + timedelta(days=5)
    else:
        start, end, grace_end = now - timedelta(days=3), now + timedelta(days=30), now + timedelta(days=37)
    season = BpSeason(name="Сезон", segment_name="winter", year=2026, start_date=start, end_date=end,
                      grace_end_date=grace_end, is_active=True)
    db.add(season)
    await db.flush()
    levels = []
    for n in (1, 2, 3):
        lvl = BpLevel(season_id=season.id, level_number=n, required_xp=100 * n)
        db.add(lvl)
        await db.flush()
        db.add(BpReward(level_id=lvl.id, track="free", reward_type="gold", reward_value=10))
        db.add(BpReward(level_id=lvl.id, track="premium", reward_type="gold", reward_value=20))
        levels.append(lvl)
    if enrolled:
        db.add(BpUserProgress(user_id=1, season_id=season.id, current_level=level, current_xp=0, is_premium=premium))
    await db.commit()
    return season, levels


async def _claim_all(db, season, levels, tracks=("free",)):
    for lvl in levels:
        for t in tracks:
            db.add(BpUserReward(user_id=1, season_id=season.id, level_id=lvl.id, track=t, delivered_to_character_id=100))
    await db.commit()


class TestBattlePassClaimable:
    async def test_reached_level_unclaimed(self, world):
        await _season(world, level=1)
        assert await activities.battle_pass_claimable(world, 1) is True

    async def test_all_reached_claimed(self, world):
        season, levels = await _season(world, level=2)
        await _claim_all(world, season, levels[:2])
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_premium_track_only_for_premium(self, world):
        season, levels = await _season(world, level=1, premium=True)
        await _claim_all(world, season, levels[:1], tracks=("free",))
        assert await activities.battle_pass_claimable(world, 1) is True  # premium reward of level 1 open
        await _claim_all(world, season, levels[:1], tracks=("premium",))
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_level_zero_nothing(self, world):
        await _season(world, level=0)
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_not_enrolled_or_no_season(self, world):
        assert await activities.battle_pass_claimable(world, 1) is False
        await _season(world, enrolled=False)
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_ended_season(self, world):
        await _season(world, ended=True, level=3)
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_grace_period_level_rewards_still_count(self, world):
        await _season(world, grace=True, level=1)
        assert await activities.battle_pass_claimable(world, 1) is True

    async def test_mission_ready_to_complete(self, world, monkeypatch):
        season, levels = await _season(world, level=0)
        world.add(BpMission(season_id=season.id, week_number=1, mission_type="write_posts",
                            description="Напиши 3 поста", target_count=3, xp_reward=50))
        await world.commit()
        monkeypatch.setattr(crud, "compute_mission_progress", AsyncMock(return_value=2))
        assert await activities.battle_pass_claimable(world, 1) is False
        monkeypatch.setattr(crud, "compute_mission_progress", AsyncMock(return_value=3))
        assert await activities.battle_pass_claimable(world, 1) is True

    async def test_completed_mission_and_future_week_ignored(self, world, monkeypatch):
        season, _ = await _season(world, level=0)
        done = BpMission(season_id=season.id, week_number=1, mission_type="write_posts",
                         description="a", target_count=1, xp_reward=5)
        future = BpMission(season_id=season.id, week_number=5, mission_type="write_posts",
                           description="b", target_count=1, xp_reward=5)
        world.add_all([done, future])
        await world.flush()
        world.add(BpUserMissionProgress(user_id=1, mission_id=done.id, current_count=1,
                                        completed_at=datetime.utcnow()))
        await world.commit()
        monkeypatch.setattr(crud, "compute_mission_progress", AsyncMock(return_value=99))
        assert await activities.battle_pass_claimable(world, 1) is False

    async def test_in_combined_hints_and_failsafe(self, world, deliveries, monkeypatch):
        await _season(world, level=1)
        hints = await activities.daily_hints(world, TEST_USER, now=NOON)
        assert hints["battle_pass_claimable"] is True
        monkeypatch.setattr(activities, "battle_pass_claimable", AsyncMock(side_effect=RuntimeError("boom")))
        await _seed_month(world, "2026-12")
        hints = await activities.daily_hints(world, TEST_USER, now=NOON)
        assert hints["battle_pass_claimable"] is False and hints["calendar_available"] is True
