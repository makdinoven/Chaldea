"""Header search — GET /characters/search (public, light).

Covers: name matching (contains, case, prefix-first order), escaping of the LIKE wildcards `%` / `_`,
the result cap, NPCs and mobs never returned, only public card fields, and query validation (422).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import crud
import database
from database import Base
import models
from main import app, get_db

PUBLIC_KEYS = {"id", "name", "avatar", "level", "race_name", "subrace_name", "class_name"}


@pytest.fixture
def db_session(seed_fk_data):
    Base.metadata.create_all(bind=database.engine)
    session = database.SessionLocal()
    seed_fk_data(session)
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=database.engine)


@pytest.fixture
def client(db_session):
    """Public endpoint — no auth override on purpose."""

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _char(db, name, **overrides):
    fields = dict(
        name=name, id_race=2, id_subrace=4, id_class=1, avatar="https://example.com/a.webp",
        user_id=42, level=3, biography="Тайная биография", appearance="Высокая",
    )
    fields.update(overrides)
    ch = models.Character(**fields)
    db.add(ch)
    db.commit()
    db.refresh(ch)
    return ch


def _names(response):
    assert response.status_code == 200, response.text
    return [row["name"] for row in response.json()]


class TestMatching:
    def test_contains_match_returns_public_card_only(self, db_session, client):
        _char(db_session, "Аэлис")
        _char(db_session, "Борис")

        response = client.get("/characters/search", params={"q": "эли"})
        rows = response.json()
        assert response.status_code == 200
        assert [r["name"] for r in rows] == ["Аэлис"]
        assert set(rows[0]) == PUBLIC_KEYS
        assert rows[0]["race_name"] == "Эльф"
        assert rows[0]["subrace_name"] == "Лесной"
        assert rows[0]["class_name"] == "Воин"
        assert rows[0]["level"] == 3

    def test_case_insensitive(self, db_session, client):
        _char(db_session, "Valeria")
        assert _names(client.get("/characters/search", params={"q": "VAL"})) == ["Valeria"]

    def test_prefix_matches_come_first(self, db_session, client):
        _char(db_session, "Zara Mor")
        _char(db_session, "Morgana")
        _char(db_session, "Amora")
        assert _names(client.get("/characters/search", params={"q": "mor"})) == ["Morgana", "Amora", "Zara Mor"]

    def test_query_is_trimmed(self, db_session, client):
        _char(db_session, "Valeria")
        assert _names(client.get("/characters/search", params={"q": "  val  "})) == ["Valeria"]

    def test_no_match_is_an_empty_list(self, db_session, client):
        _char(db_session, "Valeria")
        assert _names(client.get("/characters/search", params={"q": "qqq"})) == []

    def test_no_outbound_calls(self, db_session, client):
        _char(db_session, "Valeria")
        with patch("main.httpx.get") as mock_get:
            client.get("/characters/search", params={"q": "val"})
        mock_get.assert_not_called()


class TestWildcards:
    def test_percent_is_literal(self, db_session, client):
        _char(db_session, "Valeria")
        _char(db_session, "100% Vasya")
        assert _names(client.get("/characters/search", params={"q": "%"* 2})) == []
        assert _names(client.get("/characters/search", params={"q": "0%"})) == ["100% Vasya"]

    def test_underscore_is_literal(self, db_session, client):
        _char(db_session, "Ab")
        _char(db_session, "A_b")
        assert _names(client.get("/characters/search", params={"q": "a_"})) == ["A_b"]

    def test_escape_char_is_literal(self, db_session, client):
        _char(db_session, "Wow!")
        _char(db_session, "Wowza")
        assert _names(client.get("/characters/search", params={"q": "w!"})) == ["Wow!"]

    def test_like_patterns_escape(self):
        assert crud.search_like_patterns("a%b_c!") == ("a!%b!_c!!%", "%a!%b!_c!!%")


class TestVisibilityAndLimits:
    def test_npcs_and_mobs_never_returned(self, db_session, client):
        _char(db_session, "Ромео игрок")
        _char(db_session, "Ромео житель", is_npc=True, user_id=None, npc_role="merchant")
        _char(db_session, "Ромео волк", is_npc=True, user_id=None, npc_role="mob")
        assert _names(client.get("/characters/search", params={"q": "Ромео"})) == ["Ромео игрок"]

    def test_at_most_eight_results(self, db_session, client):
        for i in range(12):
            _char(db_session, f"Hero {i:02d}")
        rows = client.get("/characters/search", params={"q": "hero"}).json()
        assert len(rows) == crud.CHARACTER_SEARCH_LIMIT == 8


class TestValidation:
    @pytest.mark.parametrize("params", [{}, {"q": ""}, {"q": "a"}, {"q": "   "}, {"q": " a "}, {"q": "x" * 51}])
    def test_rejected(self, db_session, client, params):
        assert client.get("/characters/search", params=params).status_code == 422

    def test_fifty_chars_accepted(self, db_session, client):
        assert client.get("/characters/search", params={"q": "x" * 50}).status_code == 200

    def test_sql_injection_is_just_text(self, db_session, client):
        _char(db_session, "Valeria")
        response = client.get("/characters/search", params={"q": "' OR 1=1 --"})
        assert response.status_code == 200
        assert response.json() == []
