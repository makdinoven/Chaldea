"""
FEAT-266: GET /locations/posts/feed — the full «Живая лента» page.

Covers:
A) Endpoint: public (no auth), defaults, bounds validation (422) for days / limit / before_id / author,
   and that the route is not shadowed by the ``/{location_id}/...`` routes.
B) crud.get_posts_feed against a real SQLite database (``posts`` + ``Locations`` + ``characters`` +
   ``house_posts`` mirrors): the N-day window, newest-first order, cursor pagination without duplicates or
   gaps (also when a new post arrives between two page loads), the author filter, and visibility parity with
   crud.get_latest_posts_details (house posts and posts of a missing location never surface).
"""

from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import crud

NOW = datetime(2026, 12, 24, 12, 0, 0)
LOC_A, LOC_B, LOC_MISSING = 1, 2, 99
PLAYER, PLAYER2, NPC = 100, 101, 9

DDL = (
    "CREATE TABLE Locations (id INTEGER PRIMARY KEY, name TEXT NOT NULL)",
    "CREATE TABLE posts (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
    "location_id INTEGER NOT NULL, content TEXT NOT NULL, post_type TEXT NOT NULL DEFAULT 'regular', "
    "created_at TIMESTAMP NOT NULL, edited_at TIMESTAMP, edited_by_user_id INTEGER)",
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, is_npc INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE house_posts (id INTEGER PRIMARY KEY AUTOINCREMENT, room_id INTEGER, character_id INTEGER, "
    "content TEXT, created_at TIMESTAMP)",
)


async def _fake_enrich(session, rows):
    """Stand-in for the Character-service enrichment: keep id / location / author so order can be asserted."""
    return [
        {"post_id": int(p.id), "character_id": p.character_id, "location_id": p.location_id, "location_name": name}
        for p, name in rows
    ]


@pytest.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'feed.db'}", poolclass=NullPool)
    async with engine.begin() as conn:
        for stmt in DDL:
            await conn.execute(text(stmt))
        await conn.execute(text("INSERT INTO Locations (id, name) VALUES (1, 'Таверна'), (2, 'Площадь')"))
        await conn.execute(text("INSERT INTO characters (id, is_npc) VALUES (100, 0), (101, 0), (9, 1)"))
    factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        yield session
    await engine.dispose()


async def _add_post(session, *, hours_ago, char=PLAYER, loc=LOC_A):
    await session.execute(
        text("INSERT INTO posts (character_id, location_id, content, created_at) VALUES (:c, :l, 'текст', :t)"),
        {"c": char, "l": loc, "t": NOW - timedelta(hours=hours_ago)},
    )
    await session.commit()
    return (await session.execute(text("SELECT MAX(id) FROM posts"))).scalar()


async def _feed(session, **kw):
    with patch("crud._enrich_public_post_rows", new=_fake_enrich):
        return await crud.get_posts_feed(session, now=NOW, **kw)


async def _all_pages(session, **kw):
    ids, before, pages = [], None, 0
    while True:
        page = await _feed(session, before_id=before, **kw)
        ids += [p["post_id"] for p in page["items"]]
        pages += 1
        if not page["has_more"]:
            assert page["next_before_id"] is None
            return ids, pages
        before = page["next_before_id"]
        assert before == page["items"][-1]["post_id"]


# ---------------------------------------------------------------------------
# A) Endpoint
# ---------------------------------------------------------------------------
class TestFeedEndpoint:
    @patch("crud.get_posts_feed", new_callable=AsyncMock)
    def test_public_defaults_and_not_shadowed(self, mock_feed, client):
        mock_feed.return_value = {"items": [], "has_more": False, "next_before_id": None}
        resp = client.get("/locations/posts/feed")  # no Authorization header
        assert resp.status_code == 200
        assert resp.json() == {"items": [], "has_more": False, "next_before_id": None}
        kw = mock_feed.call_args.kwargs
        assert kw == {"days": 7, "before_id": None, "limit": 20, "author": "all"}

    @patch("crud.get_posts_feed", new_callable=AsyncMock)
    def test_passes_params(self, mock_feed, client):
        mock_feed.return_value = {"items": [], "has_more": False, "next_before_id": None}
        resp = client.get("/locations/posts/feed?days=3&before_id=40&limit=20&author=npc")
        assert resp.status_code == 200
        assert mock_feed.call_args.kwargs == {"days": 3, "before_id": 40, "limit": 20, "author": "npc"}

    @pytest.mark.parametrize("query", [
        "days=0", "days=8", "days=-1", "limit=0", "limit=21", "before_id=0", "author=mobs", "days=abc",
    ])
    @patch("crud.get_posts_feed", new_callable=AsyncMock)
    def test_bounds_rejected(self, mock_feed, client, query):
        resp = client.get(f"/locations/posts/feed?{query}")
        assert resp.status_code == 422
        mock_feed.assert_not_called()

    @patch("crud.get_posts_feed", new_callable=AsyncMock)
    def test_enriched_items_serialized(self, mock_feed, client):
        mock_feed.return_value = {
            "items": [{
                "post_id": 4, "character_id": 1, "character_photo": "", "character_title": "",
                "character_name": "Убийца", "user_id": 1, "user_nickname": "admin", "content": "текст",
                "length": 5, "created_at": datetime(2026, 12, 24, 10, 0), "location_id": 7,
                "location_name": "Таверна", "likes_count": 0, "liked_by": [],
            }],
            "has_more": True, "next_before_id": 4,
        }
        data = client.get("/locations/posts/feed?limit=1").json()
        assert data["has_more"] is True and data["next_before_id"] == 4
        assert data["items"][0]["location_name"] == "Таверна"
        assert data["items"][0]["character_name"] == "Убийца"


# ---------------------------------------------------------------------------
# B) crud.get_posts_feed on SQLite
# ---------------------------------------------------------------------------
class TestFeedQuery:
    async def test_window_excludes_older_posts(self, db):
        await _add_post(db, hours_ago=7 * 24 + 1)  # outside the 7-day window
        edge = await _add_post(db, hours_ago=7 * 24 - 1)
        fresh = await _add_post(db, hours_ago=1)
        page = await _feed(db, limit=50)
        assert [p["post_id"] for p in page["items"]] == [fresh, edge]
        page3 = await _feed(db, days=1, limit=50)
        assert [p["post_id"] for p in page3["items"]] == [fresh]

    async def test_newest_first(self, db):
        ids = [await _add_post(db, hours_ago=h) for h in (50, 40, 30, 20, 10)]
        page = await _feed(db, limit=50)
        assert [p["post_id"] for p in page["items"]] == sorted(ids, reverse=True)
        assert page["has_more"] is False and page["next_before_id"] is None

    async def test_pagination_no_duplicates_or_gaps(self, db):
        ids = [await _add_post(db, hours_ago=100 - i) for i in range(23)]
        got, pages = await _all_pages(db, limit=5)
        assert got == sorted(ids, reverse=True)
        assert len(set(got)) == len(got) == 23
        assert pages == 5

    async def test_exact_page_boundary_has_no_empty_extra_page(self, db):
        for i in range(10):
            await _add_post(db, hours_ago=20 - i)
        page = await _feed(db, limit=5)
        assert page["has_more"] is True
        page2 = await _feed(db, limit=5, before_id=page["next_before_id"])
        assert len(page2["items"]) == 5 and page2["has_more"] is False

    async def test_new_post_between_pages_does_not_shift_cursor(self, db):
        ids = [await _add_post(db, hours_ago=30 - i) for i in range(9)]
        first = await _feed(db, limit=4)
        new_id = await _add_post(db, hours_ago=0)  # arrives while the reader is on page 1
        seen = [p["post_id"] for p in first["items"]]
        before = first["next_before_id"]
        while before is not None:
            page = await _feed(db, limit=4, before_id=before)
            seen += [p["post_id"] for p in page["items"]]
            before = page["next_before_id"]
        assert seen == sorted(ids, reverse=True)  # every old post exactly once
        assert new_id not in seen  # the new one waits at the top for a refresh
        fresh = await _feed(db, limit=4)
        assert fresh["items"][0]["post_id"] == new_id

    async def test_author_filter(self, db):
        p1 = await _add_post(db, hours_ago=3, char=PLAYER)
        n1 = await _add_post(db, hours_ago=2, char=NPC)
        p2 = await _add_post(db, hours_ago=1, char=PLAYER2)
        ids = lambda page: [p["post_id"] for p in page["items"]]  # noqa: E731
        assert ids(await _feed(db, limit=50)) == [p2, n1, p1]
        assert ids(await _feed(db, limit=50, author="players")) == [p2, p1]
        assert ids(await _feed(db, limit=50, author="npc")) == [n1]

    async def test_visibility_parity_with_latest(self, db):
        a = await _add_post(db, hours_ago=5, loc=LOC_A)
        b = await _add_post(db, hours_ago=4, loc=LOC_B)
        await _add_post(db, hours_ago=3, loc=LOC_MISSING)  # its location is gone -> never public
        c = await _add_post(db, hours_ago=2, char=NPC)
        await db.execute(text(
            "INSERT INTO house_posts (room_id, character_id, content, created_at) VALUES (1, 100, 'дома', :t)"),
            {"t": NOW})
        await db.commit()
        feed_ids, _ = await _all_pages(db, limit=2)
        with patch("crud._enrich_public_post_rows", new=_fake_enrich):
            latest = await crud.get_latest_posts_details(db, 20)
        assert feed_ids == [p["post_id"] for p in latest] == [c, b, a]
        assert {p["location_name"] for p in latest} == {"Таверна", "Площадь"}

    async def test_items_go_through_the_shared_enrichment(self, db):
        await _add_post(db, hours_ago=1)
        enriched = [{"post_id": 1, "marker": "shared"}]
        with patch("crud._enrich_public_post_rows", new=AsyncMock(return_value=enriched)) as enrich:
            page = await crud.get_posts_feed(db, now=NOW)
        assert page["items"] is enriched
        rows = enrich.call_args.args[1]
        assert len(rows) == 1 and rows[0][1] == "Таверна"
