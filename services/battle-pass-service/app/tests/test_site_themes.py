"""FEAT-263 — seasonal site themes and the theme gift («Зимний свёрток»).

Covers: the active-theme window (half-open, Kyiv ↔ UTC incl. DST), the public endpoint, admin-only routes
(403 for a moderator without `themes:manage`), validation (window, slug, quantities, unknown item/title,
overlapping enabled themes), the gift once per CHARACTER (a second character of the same account gets its own),
a lost race on the unique constraint, failed delivery -> pending -> idempotent retry of all three parts,
no gift outside the theme window and a clear error when the gift has no contents.
"""
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

import activities
import crud
import site_themes
from auth_http import UserRead, get_current_user_via_http
from conftest import TEST_USER, Character, ItemMirror, TitleMirror
from models import SiteTheme, SiteThemeGiftClaim

# 2026-12-24 00:00 Kyiv (UTC+2) = 2026-12-23 22:00 UTC; 2027-01-14 23:59 Kyiv = 21:59 UTC
START = datetime(2026, 12, 23, 22, 0, 0)
END = datetime(2027, 1, 14, 21, 59, 0)
INSIDE = datetime(2026, 12, 31, 12, 0, 0)

MODERATOR = UserRead(id=5, username="mod", role="moderator",
                     permissions=["activities:read", "battlepass:read"], current_character_id=100)


@pytest.fixture()
def deliveries(monkeypatch):
    title = AsyncMock(return_value=None)
    item = AsyncMock(return_value=None)
    marks = AsyncMock(return_value=None)
    monkeypatch.setattr(site_themes, "_deliver_title", title)
    monkeypatch.setattr(crud, "_deliver_item", item)
    monkeypatch.setattr(crud, "_deliver_gold_xp", marks)
    return title, item, marks


@pytest.fixture()
async def world(db_session):
    db_session.add_all([
        Character(id=100, user_id=1, name="Клавдия"),
        Character(id=101, user_id=1, name="Второй"),
        ItemMirror(id=7, name="Снежный шар", image="ball.png", item_rarity="rare"),
        TitleMirror(id_title=3, name="Хранитель зимы", rarity="rare"),
    ])
    await db_session.commit()
    return db_session


async def _theme(db, enabled=True, start=START, end=END, title_id=3, item_id=7, qty=2, marks=150, slug="winter"):
    theme = SiteTheme(slug=slug, name="Новый год", enabled=enabled, starts_at=start, ends_at=end,
                      gift_title_id=title_id, gift_item_id=item_id, gift_item_quantity=qty, gift_marks=marks)
    db.add(theme)
    await db.commit()
    await db.refresh(theme)
    return theme


def _user(**kw):
    data = TEST_USER.dict()
    data.update(kw)
    return UserRead(**data)


def _form(**kw):
    body = {
        "slug": "winter", "name": "Новый год", "enabled": True,
        "starts_at_kyiv": "2026-12-24T00:00", "ends_at_kyiv": "2027-01-14T23:59",
        "gift_title_id": 3, "gift_item_id": 7, "gift_item_quantity": 1, "gift_marks": 100,
    }
    body.update(kw)
    return body


# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------

class TestWindow:
    async def test_half_open_boundaries(self, world):
        theme = await _theme(world)
        assert await site_themes.active_theme(world, datetime(2026, 12, 23, 21, 59, 59)) is None
        assert (await site_themes.active_theme(world, START)).id == theme.id
        assert (await site_themes.active_theme(world, datetime(2027, 1, 14, 21, 58, 59))).id == theme.id
        assert await site_themes.active_theme(world, END) is None

    async def test_disabled_is_never_active(self, world):
        theme = await _theme(world, enabled=False)
        assert await site_themes.active_theme(world, INSIDE) is None
        assert site_themes.theme_state(theme, INSIDE) == "off"

    async def test_states(self, world):
        theme = await _theme(world)
        assert site_themes.theme_state(theme, datetime(2026, 12, 1)) == "upcoming"
        assert site_themes.theme_state(theme, INSIDE) == "active"
        assert site_themes.theme_state(theme, datetime(2027, 2, 1)) == "ended"

    def test_kyiv_conversion_winter_and_summer(self):
        assert site_themes.kyiv_to_utc(datetime(2026, 12, 24, 0, 0)) == START
        assert site_themes.kyiv_to_utc(datetime(2027, 7, 1, 0, 0)) == datetime(2027, 6, 30, 21, 0)
        assert site_themes.utc_to_kyiv(END) == datetime(2027, 1, 14, 23, 59)

    async def test_public_endpoint(self, client, world, monkeypatch):
        resp = await client.get("/battle-pass/site-theme/active")
        assert resp.status_code == 200 and resp.json() == {"theme": None, "starts_at": None, "ends_at": None}
        assert "max-age" in resp.headers["cache-control"]
        await _theme(world, start=datetime(2020, 1, 1), end=datetime(2099, 1, 1))
        data = (await client.get("/battle-pass/site-theme/active")).json()
        assert data["theme"] == "winter" and data["starts_at"].startswith("2020-01-01T00:00:00")
        assert data["ends_at"].endswith("Z")

    async def test_public_endpoint_needs_no_auth(self, db_session):
        from httpx import AsyncClient, ASGITransport
        from database import get_db
        from main import app

        async def override_get_db():
            yield db_session

        async def no_auth():
            raise AssertionError("auth must not be called")

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user_via_http] = no_auth
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                assert (await ac.get("/battle-pass/site-theme/active")).status_code == 200
        finally:
            app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Admin
# ---------------------------------------------------------------------------

@pytest.fixture()
async def moderator_client(db_session):
    from httpx import AsyncClient, ASGITransport
    from database import get_db
    from main import app

    async def override_get_db():
        yield db_session

    async def override_auth():
        return MODERATOR

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user_via_http] = override_auth
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


ADMIN_ROUTES = [
    ("get", "/battle-pass/admin/site-themes", None),
    ("post", "/battle-pass/admin/site-themes", _form()),
    ("put", "/battle-pass/admin/site-themes/1", _form()),
    ("delete", "/battle-pass/admin/site-themes/1", None),
]


class TestAdmin:
    @pytest.mark.parametrize("method,url,body", ADMIN_ROUTES)
    async def test_moderator_gets_403(self, moderator_client, world, method, url, body):
        kwargs = {"json": body} if body is not None else {}
        resp = await getattr(moderator_client, method)(url, **kwargs)
        assert resp.status_code == 403

    async def test_create_list_update_delete(self, admin_client, world):
        resp = await admin_client.post("/battle-pass/admin/site-themes", json=_form(enabled=False))
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["starts_at"] == "2026-12-23T22:00:00Z" and data["ends_at_kyiv"] == "2027-01-14T23:59"
        assert data["gift_title_name"] == "Хранитель зимы" and data["gift_item_name"] == "Снежный шар"
        assert data["state"] == "off" and data["has_gift"] is True

        theme_id = data["id"]
        resp = await admin_client.put(f"/battle-pass/admin/site-themes/{theme_id}",
                                      json=_form(gift_item_id=None, gift_item_quantity=0, gift_title_id=None))
        assert resp.status_code == 200
        assert resp.json()["gift_item_id"] is None and resp.json()["gift_marks"] == 100

        listed = (await admin_client.get("/battle-pass/admin/site-themes")).json()
        assert [t["id"] for t in listed["themes"]] == [theme_id]
        assert listed["known_slugs"][0]["slug"] == "winter"

        assert (await admin_client.delete(f"/battle-pass/admin/site-themes/{theme_id}")).status_code == 204
        assert (await admin_client.delete(f"/battle-pass/admin/site-themes/{theme_id}")).status_code == 404

    async def test_delete_refused_when_gifts_were_claimed(self, admin_client, world, deliveries):
        theme = await _theme(world, start=datetime(2020, 1, 1), end=datetime(2099, 1, 1))
        await site_themes.claim_gift(world, TEST_USER)
        assert (await admin_client.delete(f"/battle-pass/admin/site-themes/{theme.id}")).status_code == 409

    @pytest.mark.parametrize("override", [
        {"ends_at_kyiv": "2026-12-24T00:00"},                 # end == start
        {"ends_at_kyiv": "2026-12-01T00:00"},                 # end before start
        {"slug": "summer"},                                   # unknown theme
        {"slug": "Winter"},
        {"name": ""},
        {"gift_item_quantity": 0},                            # item without quantity
        {"gift_item_quantity": 100},
        {"gift_marks": -1},
        {"gift_marks": 100_001},
        {"gift_title_id": 0},
    ])
    async def test_validation_422(self, admin_client, world, override):
        resp = await admin_client.post("/battle-pass/admin/site-themes", json=_form(**override))
        assert resp.status_code == 422

    async def test_unknown_item_or_title_400(self, admin_client, world):
        assert (await admin_client.post("/battle-pass/admin/site-themes",
                                        json=_form(gift_item_id=999))).status_code == 400
        assert (await admin_client.post("/battle-pass/admin/site-themes",
                                        json=_form(gift_title_id=999))).status_code == 400

    async def test_overlapping_enabled_themes_409(self, admin_client, world):
        assert (await admin_client.post("/battle-pass/admin/site-themes", json=_form())).status_code == 201
        resp = await admin_client.post("/battle-pass/admin/site-themes",
                                       json=_form(starts_at_kyiv="2027-01-10T00:00", ends_at_kyiv="2027-01-20T00:00"))
        assert resp.status_code == 409
        # a disabled overlapping draft is fine, and so is a later window
        assert (await admin_client.post("/battle-pass/admin/site-themes", json=_form(enabled=False))).status_code == 201
        assert (await admin_client.post("/battle-pass/admin/site-themes",
                                        json=_form(starts_at_kyiv="2027-12-24T00:00",
                                                   ends_at_kyiv="2028-01-14T23:59"))).status_code == 201

    async def test_update_does_not_clash_with_itself(self, admin_client, world):
        theme_id = (await admin_client.post("/battle-pass/admin/site-themes", json=_form())).json()["id"]
        assert (await admin_client.put(f"/battle-pass/admin/site-themes/{theme_id}",
                                       json=_form(gift_marks=5))).status_code == 200
        assert (await admin_client.put("/battle-pass/admin/site-themes/999", json=_form())).status_code == 404


# ---------------------------------------------------------------------------
# The gift
# ---------------------------------------------------------------------------

class TestGift:
    async def test_claim_delivers_all_parts_with_keys(self, world, deliveries):
        title, item, marks = deliveries
        theme = await _theme(world)
        out = await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert out["contents"]["title_name"] == "Хранитель зимы"
        assert out["contents"]["item_name"] == "Снежный шар" and out["contents"]["quantity"] == 2
        assert out["contents"]["marks"] == 150 and out["character_name"] == "Клавдия"
        key = f"site_theme_gift:t:{theme.id}:c:100"
        title.assert_awaited_once_with(100, 3)
        item.assert_awaited_once_with(100, 7, 2, operation_key=f"{key}:item")
        marks.assert_awaited_once_with(100, xp=0, gold=150, idempotency_key=f"{key}:marks")

    async def test_once_per_character(self, world, deliveries):
        await _theme(world)
        await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        with pytest.raises(site_themes.ThemeError) as exc:
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert exc.value.status_code == 409
        status = await site_themes.gift_status(world, TEST_USER, now=INSIDE)
        assert status["claimed"] is True and status["available"] is False
        # the same account's other character gets its own gift
        other = _user(current_character_id=101)
        assert (await site_themes.gift_status(world, other, now=INSIDE))["available"] is True
        await site_themes.claim_gift(world, other, now=INSIDE)
        rows = (await world.execute(select(SiteThemeGiftClaim))).scalars().all()
        assert sorted(r.character_id for r in rows) == [100, 101]

    async def test_contents_snapshot_at_claim_time(self, world, deliveries):
        theme = await _theme(world)
        await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        theme.gift_marks = 9999
        await world.commit()
        row = (await world.execute(select(SiteThemeGiftClaim))).scalars().one()
        assert row.marks == 150

    async def test_lost_race_answers_409(self, world, deliveries, monkeypatch):
        await _theme(world)
        # another request committed the row first: our insert hits the unique key, the winner's row is granted
        real_commit = world.commit
        calls = {"n": 0}

        async def racing_commit():
            calls["n"] += 1
            if calls["n"] == 1:
                await world.rollback()
                theme = (await world.execute(select(SiteTheme))).scalars().one()
                world.add(SiteThemeGiftClaim(theme_id=theme.id, character_id=100, user_id=1, marks=150,
                                             status="granted", attempts=1))
                await real_commit()
                raise IntegrityError("insert", {}, Exception("Duplicate entry"))
            await real_commit()

        monkeypatch.setattr(world, "commit", racing_commit)
        with pytest.raises(site_themes.ThemeError) as exc:
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert exc.value.status_code == 409
        title, item, marks = deliveries
        title.assert_not_awaited()
        item.assert_not_awaited()
        marks.assert_not_awaited()

    async def test_failed_delivery_stays_pending_then_retries_idempotently(self, world, deliveries):
        title, item, marks = deliveries
        theme = await _theme(world)
        marks.side_effect = RuntimeError("character-service down")
        with pytest.raises(site_themes.ThemeError) as exc:
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert exc.value.status_code == 502
        row = (await world.execute(select(SiteThemeGiftClaim))).scalars().one()
        assert row.status == "pending" and "down" in row.last_error
        assert (await site_themes.gift_status(world, TEST_USER, now=INSIDE))["available"] is True

        marks.side_effect = None
        await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        await world.refresh(row)
        assert row.status == "granted" and row.attempts == 2
        key = f"site_theme_gift:t:{theme.id}:c:100"
        # every part was re-sent with the SAME key — the receivers drop the duplicates
        assert {c.kwargs["operation_key"] for c in item.await_args_list} == {f"{key}:item"}
        assert {c.kwargs["idempotency_key"] for c in marks.await_args_list} == {f"{key}:marks"}
        assert title.await_count == 2 and all(c.args == (100, 3) for c in title.await_args_list)

    async def test_no_gift_when_theme_inactive(self, world, deliveries):
        await _theme(world, enabled=False)
        with pytest.raises(site_themes.ThemeError) as exc:
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert exc.value.status_code == 404
        await _theme(world, start=datetime(2025, 12, 1), end=datetime(2026, 1, 1))  # ended
        with pytest.raises(site_themes.ThemeError):
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        status = await site_themes.gift_status(world, TEST_USER, now=INSIDE)
        assert status["theme"] is None and status["available"] is False

    async def test_no_contents_is_a_clear_error(self, world, deliveries):
        await _theme(world, title_id=None, item_id=None, qty=0, marks=0)
        status = await site_themes.gift_status(world, TEST_USER, now=INSIDE)
        assert status["has_gift"] is False and status["available"] is False
        assert status["reason"] == site_themes.MSG_NO_CONTENT
        with pytest.raises(site_themes.ThemeError) as exc:
            await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        assert exc.value.status_code == 404 and exc.value.detail == site_themes.MSG_NO_CONTENT

    async def test_partial_contents_only_send_what_is_set(self, world, deliveries):
        title, item, marks = deliveries
        await _theme(world, title_id=None, item_id=None, qty=0, marks=50)
        await site_themes.claim_gift(world, TEST_USER, now=INSIDE)
        title.assert_not_awaited()
        item.assert_not_awaited()
        marks.assert_awaited_once()

    async def test_no_character(self, world, deliveries):
        await _theme(world)
        with pytest.raises(activities.ActivityError) as exc:
            await site_themes.claim_gift(world, _user(current_character_id=None), now=INSIDE)
        assert exc.value.status_code == 400

    async def test_http_routes(self, client, world, deliveries):
        await _theme(world, start=datetime(2020, 1, 1), end=datetime(2099, 1, 1))
        assert (await client.get("/battle-pass/activities/gift")).json()["available"] is True
        resp = await client.post("/battle-pass/activities/gift/claim")
        assert resp.status_code == 200 and resp.json()["contents"]["marks"] == 150
        assert (await client.post("/battle-pass/activities/gift/claim")).status_code == 409
        assert (await client.get("/battle-pass/activities/gift")).json()["claimed"] is True

    async def test_title_grant_call_carries_the_internal_token(self, monkeypatch):
        sent = {}

        class FakeResp:
            def raise_for_status(self):
                return None

        class FakeClient:
            def __init__(self, *a, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None, headers=None):
                sent.update(url=url, json=json, headers=headers)
                return FakeResp()

        monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "tok")
        monkeypatch.setattr(site_themes.httpx, "AsyncClient", FakeClient)
        await site_themes._deliver_title(100, 3)
        assert sent["url"].endswith("/characters/internal/titles/grant")
        assert sent["json"] == {"character_id": 100, "title_id": 3}
        assert sent["headers"]["X-Internal-Token"] == "tok"


def test_migration_seed_is_disabled_winter_and_revision_short():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0006_site_themes.py"
    spec = importlib.util.spec_from_file_location("mig_0006", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "0006_site_themes" and mig.down_revision == "0005_calendar_milestones"
    assert len(mig.revision) <= 32
    assert mig.WINTER_SEED["slug"] == "winter"
    assert site_themes.kyiv_to_utc(datetime(2026, 12, 24)) == datetime.fromisoformat(mig.WINTER_SEED["starts_at"])
    assert site_themes.kyiv_to_utc(datetime(2027, 1, 14, 23, 59)) == datetime.fromisoformat(mig.WINTER_SEED["ends_at"])
