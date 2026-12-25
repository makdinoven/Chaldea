"""Header search — GET /locations/search and GET /rules/search (public, light).

Runs the real routes and queries against a small aiosqlite world: matching (contains, case, prefix first),
escaping of the LIKE wildcards, the result cap, hidden-country locations / sea zones / orphan locations excluded,
sub-locations resolved through their parent, no `content` in the rule hits, and query validation (422).
"""

import asyncio
import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import models  # noqa: E402
from database import get_db  # noqa: E402
from main import app  # noqa: E402

TABLES = (models.Area, models.Country, models.Region, models.District, models.Location)
# `game_rules.content` is MySQL MEDIUMTEXT, which SQLite cannot render — mirror the table by hand.
GAME_RULES_DDL = (
    "CREATE TABLE game_rules (id INTEGER PRIMARY KEY, title VARCHAR(255) NOT NULL, "
    "section VARCHAR(20) NOT NULL DEFAULT 'site', image_url VARCHAR(512), content TEXT, "
    "sort_order INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, "
    "updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)"
)

VISIBLE_COUNTRY, HIDDEN_COUNTRY = 1, 2
REGION, SEA_REGION = 10, 20
DISTRICT, SEA_DISTRICT = 100, 200


async def _build(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)
    async with engine.begin() as conn:
        for model in TABLES:
            await conn.run_sync(model.__table__.create)
        await conn.execute(text(GAME_RULES_DDL))
        await conn.execute(insert(models.Country), [
            dict(id=VISIBLE_COUNTRY, name="Орос", description="", is_hidden=False),
            dict(id=HIDDEN_COUNTRY, name="Моря", description="", is_hidden=True),
        ])
        await conn.execute(insert(models.Region), [
            dict(id=REGION, name="Хопфенау", country_id=VISIBLE_COUNTRY, description=""),
            dict(id=SEA_REGION, name="Открытое море", country_id=HIDDEN_COUNTRY, description=""),
        ])
        await conn.execute(insert(models.District), [
            dict(id=DISTRICT, name="Окрестности", region_id=REGION, description=""),
            dict(id=SEA_DISTRICT, name="Воды", region_id=SEA_REGION, description=""),
        ])
    return engine


@pytest.fixture
def world():
    path = os.path.join(tempfile.mkdtemp(prefix="header_search_"), "world.db")
    engine = asyncio.run(_build(path))
    factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_get_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    ids = iter(range(1000, 100000))

    def add_location(name, **kw):
        row = dict(id=next(ids), name=name, type="location", recommended_level=1, quick_travel_marker=False,
                   description="", marker_type="safe", district_id=DISTRICT, image_url="https://example.com/l.webp")
        row.update(kw)

        async def _go():
            async with engine.begin() as conn:
                await conn.execute(insert(models.Location), [row])
        asyncio.run(_go())
        return row["id"]

    def add_rule(title, section="technobook", content="Длинный текст статьи"):
        async def _go():
            async with engine.begin() as conn:
                await conn.execute(insert(models.GameRule), [
                    dict(id=next(ids), title=title, section=section, content=content, sort_order=0),
                ])
        asyncio.run(_go())

    client = TestClient(app)
    client.add_location = add_location
    client.add_rule = add_rule
    yield client
    app.dependency_overrides.clear()
    asyncio.run(engine.dispose())


def _names(response, key="name"):
    assert response.status_code == 200, response.text
    return [row[key] for row in response.json()]


# SQLite folds case for ASCII only; MySQL (the real database) folds Cyrillic too, so Cyrillic queries here keep
# the stored case and the case-insensitivity checks use Latin names.
class TestLocationMatching:
    def test_contains_match_and_public_fields(self, world):
        world.add_location("Таверна «Хмель»")
        world.add_location("Кузница")
        rows = world.get("/locations/search", params={"q": "Хмел"}).json()
        assert [r["name"] for r in rows] == ["Таверна «Хмель»"]
        assert set(rows[0]) == {"id", "name", "image_url", "region_name", "country_name"}
        assert rows[0]["region_name"] == "Хопфенау"
        assert rows[0]["country_name"] == "Орос"

    def test_case_insensitive_and_prefix_first(self, world):
        world.add_location("Old Mill")
        world.add_location("Millbrook")
        world.add_location("Ashmill")
        assert _names(world.get("/locations/search", params={"q": "MILL"})) == ["Millbrook", "Ashmill", "Old Mill"]

    def test_region_level_location_resolves(self, world):
        world.add_location("Gate of Region", district_id=None, region_id=REGION)
        assert _names(world.get("/locations/search", params={"q": "gate"})) == ["Gate of Region"]

    def test_sub_location_resolves_through_parent(self, world):
        parent = world.add_location("Castle", type="subdistrict")
        world.add_location("Castle Hall", district_id=None, parent_id=parent)
        assert _names(world.get("/locations/search", params={"q": "castle"})) == ["Castle", "Castle Hall"]


class TestLocationVisibility:
    def test_hidden_country_excluded(self, world):
        world.add_location("Deck of Wave", district_id=SEA_DISTRICT)
        world.add_location("Wave Inn")
        assert _names(world.get("/locations/search", params={"q": "wave"})) == ["Wave Inn"]

    def test_hidden_country_sub_location_excluded(self, world):
        parent = world.add_location("Ship Hold", district_id=SEA_DISTRICT, type="subdistrict")
        world.add_location("Ship Cabin", district_id=None, parent_id=parent)
        assert _names(world.get("/locations/search", params={"q": "ship"})) == []

    def test_sea_zone_excluded_even_in_a_visible_country(self, world):
        world.add_location("Bay Zone", is_sea_zone=True)
        assert _names(world.get("/locations/search", params={"q": "bay"})) == []

    def test_orphan_location_excluded(self, world):
        world.add_location("Lost Place", district_id=None, region_id=None)
        assert _names(world.get("/locations/search", params={"q": "lost"})) == []


class TestWildcardsAndLimits:
    def test_percent_and_underscore_are_literal(self, world):
        world.add_location("Ab")
        world.add_location("A_b")
        world.add_location("50% off")
        assert _names(world.get("/locations/search", params={"q": "a_"})) == ["A_b"]
        assert _names(world.get("/locations/search", params={"q": "%%"})) == []
        assert _names(world.get("/locations/search", params={"q": "0%"})) == ["50% off"]

    def test_escape_char_is_literal(self, world):
        world.add_location("Hey!")
        world.add_location("Heyday")
        assert _names(world.get("/locations/search", params={"q": "y!"})) == ["Hey!"]

    def test_like_patterns_escape(self):
        assert crud.search_like_patterns("a%b_c!") == ("a!%b!_c!!%", "%a!%b!_c!!%")

    def test_at_most_eight(self, world):
        for i in range(11):
            world.add_location(f"Camp {i:02d}")
        assert len(world.get("/locations/search", params={"q": "camp"}).json()) == crud.SEARCH_RESULT_LIMIT == 8


class TestRules:
    def test_title_match_without_content(self, world):
        world.add_rule("Гейты и счётчики")
        world.add_rule("Правила сайта", section="site")
        rows = world.get("/rules/search", params={"q": "Гейт"}).json()
        assert [r["title"] for r in rows] == ["Гейты и счётчики"]
        assert set(rows[0]) == {"id", "title", "section"}
        assert rows[0]["section"] == "technobook"

    def test_rule_wildcards_and_limit(self, world):
        for i in range(10):
            world.add_rule(f"Guide {i}")
        world.add_rule("100% guide")
        assert _names(world.get("/rules/search", params={"q": "0%"}), "title") == ["100% guide"]
        assert len(world.get("/rules/search", params={"q": "guide"}).json()) == 8

    def test_rule_by_id_route_still_works(self, world):
        world.add_rule("Some rule")
        assert world.get("/rules/999999").status_code == 404


class TestValidation:
    @pytest.mark.parametrize("path", ["/locations/search", "/rules/search"])
    @pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "a"}, {"q": "   "}, {"q": " a "}, {"q": "x" * 51}])
    def test_rejected(self, world, path, params):
        assert world.get(path, params=params).status_code == 422

    @pytest.mark.parametrize("path", ["/locations/search", "/rules/search"])
    def test_fifty_chars_and_injection_are_plain_text(self, world, path):
        world.add_location("Valley")
        assert world.get(path, params={"q": "x" * 50}).status_code == 200
        response = world.get(path, params={"q": "' OR 1=1 --"})
        assert response.status_code == 200
        assert response.json() == []
