"""FEAT-232 — GET /characters/moderation-requests/count (the «Заявки» admin tile counter).

* access: 401 without a token, 403 without ``characters:approve`` (same rule as the list endpoint);
* the count: only ``pending`` requests, creation and claims alike, against a real SQLite session;
* a DB error is a 500 without driver details.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

import crud
import database
import models
from database import Base
from main import get_db
from main import app

URL = "/characters/moderation-requests/count"
AUTH = {"Authorization": "Bearer fake-token"}


def _me(payload: dict, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    return resp


ADMIN_ME = {"id": 1, "username": "admin", "role": "admin", "permissions": ["characters:approve", "characters:read"]}
READER_ME = {"id": 3, "username": "editor", "role": "editor", "permissions": ["characters:read"]}
PLAYER_ME = {"id": 4, "username": "player", "role": "user", "permissions": []}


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
def count_client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _seed(db, status: str, request_type: str = "creation", user_id: int = 42):
    req = models.CharacterRequest(
        user_id=user_id, name="Аэлис", id_race=2, id_subrace=4, id_class=1,
        biography="Био", personality="Характер", appearance="Высокая", background="Предыстория",
        sex="female", age=120, weight="52", height="168", avatar="", status=status,
        request_type=request_type,
    )
    db.add(req)
    db.commit()
    return req


class TestAccess:
    def test_no_token_is_401(self, count_client):
        assert count_client.get(URL).status_code == 401

    @patch("auth_http.requests.get")
    def test_player_is_403(self, mock_get, count_client):
        mock_get.return_value = _me(PLAYER_ME)
        assert count_client.get(URL, headers=AUTH).status_code == 403

    @patch("auth_http.requests.get")
    def test_read_without_approve_is_403(self, mock_get, count_client):
        mock_get.return_value = _me(READER_ME)
        assert count_client.get(URL, headers=AUTH).status_code == 403


class TestCount:
    @patch("auth_http.requests.get")
    def test_empty_is_zero(self, mock_get, count_client):
        mock_get.return_value = _me(ADMIN_ME)
        r = count_client.get(URL, headers=AUTH)
        assert r.status_code == 200
        assert r.json() == {"pending": 0}

    @patch("auth_http.requests.get")
    def test_counts_only_pending_of_every_type(self, mock_get, count_client, db_session):
        mock_get.return_value = _me(ADMIN_ME)
        _seed(db_session, "pending")
        _seed(db_session, "pending", request_type="claim", user_id=43)
        _seed(db_session, "approved")
        _seed(db_session, "rejected")
        r = count_client.get(URL, headers=AUTH)
        assert r.status_code == 200
        assert r.json() == {"pending": 2}

    def test_crud_matches_the_list(self, db_session):
        """The counter equals the number of pending rows the list endpoint returns."""
        _seed(db_session, "pending")
        _seed(db_session, "approved")
        listed = crud.get_moderation_requests(db_session)
        pending_in_list = sum(1 for r in listed.values() if r["status"] == "pending")
        assert crud.count_pending_moderation_requests(db_session) == pending_in_list == 1

    @patch("auth_http.requests.get")
    @patch("main.crud.count_pending_moderation_requests", side_effect=SQLAlchemyError("secret-dsn"))
    def test_db_error_is_500_without_details(self, _mock_crud, mock_get, count_client):
        mock_get.return_value = _me(ADMIN_ME)
        r = count_client.get(URL, headers=AUTH)
        assert r.status_code == 500
        assert "secret-dsn" not in r.text
