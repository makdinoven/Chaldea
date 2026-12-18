"""FEAT-246 QA (Q1): NPC fields for AI replies — ``npc_ai_enabled`` («Отвечает сам») and ``npc_romance``
(«Отношение к романам»).

Covers:
- create (POST /characters/admin/npcs) stores both fields; defaults are off / not set
- detail (GET /characters/admin/npcs/{id}) returns both fields
- update (PUT /characters/admin/npcs/{id}): set / change / clear; explicit null for the toggle -> false;
  empty string (and whitespace) for the romance -> NULL; absent fields stay untouched
- list item (GET /characters/admin/npcs) carries ``npc_ai_enabled``
- validation: only open | shy | closed | taken; anything else -> 422 with a Russian message, nothing written
- security: SQL-injection-ish / XSS strings and over-long values are rejected, the table survives
- schema: the ORM columns match migration 060 (fixture-schema drift guard)
"""

import importlib.util
import os
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect as sa_inspect

import database
import models
import schemas
from auth_http import OAUTH2_SCHEME, UserRead, get_admin_user, get_current_user_via_http
from main import app, get_db

_ADMIN_USER = UserRead(
    id=1, username="admin", role="admin",
    permissions=["npcs:read", "npcs:create", "npcs:update", "npcs:delete"],
)
NPC_BODY = {"name": "Трактирщица Марта", "id_class": 1, "id_race": 1, "id_subrace": 1, "current_location_id": 1}
ROMANCE_ERROR = "Отношение к романам: open, shy, closed или taken"
_MIGRATION_PATH = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "060_npc_ai_fields.py")


# ---------------------------------------------------------------------------------------------------- fixtures

@pytest.fixture
def db_session(test_engine, seed_fk_data):
    models.Base.metadata.create_all(bind=test_engine)
    session = database.SessionLocal()
    seed_fk_data(session)
    try:
        yield session
    finally:
        session.close()
        models.Base.metadata.drop_all(bind=test_engine)


@pytest.fixture
def client(db_session):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_admin_user] = lambda: _ADMIN_USER
    app.dependency_overrides[get_current_user_via_http] = lambda: _ADMIN_USER
    app.dependency_overrides[OAUTH2_SCHEME] = lambda: "fake-admin-token"
    with patch("crud.send_attributes_request", new_callable=AsyncMock, return_value=None):
        yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


@pytest.fixture
def npc(db_session):
    """An NPC inserted directly; the AI fields are left to their defaults."""
    row = models.Character(name="Кузнец Хорст", id_race=1, id_subrace=1, id_class=1, appearance="-",
                           avatar="-", is_npc=True, npc_role="smith", npc_status="alive",
                           current_location_id=1, level=1, stat_points=0, currency_balance=0)
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


def _row(db_session, npc_id):
    db_session.expire_all()
    return db_session.query(models.Character).filter(models.Character.id == npc_id).first()


def _detail(client, npc_id):
    r = client.get(f"/characters/admin/npcs/{npc_id}")
    assert r.status_code == 200, r.text
    return r.json()


def _messages(resp):
    return " ".join(str(e.get("msg", "")) for e in resp.json().get("detail", []))


# ------------------------------------------------------------------------------------------------------ schema

class TestSchema:

    def test_orm_columns_match_migration_060(self, test_engine, db_session):
        cols = {c["name"]: c for c in sa_inspect(test_engine).get_columns("characters")}
        assert cols["npc_ai_enabled"]["nullable"] is False
        assert cols["npc_romance"]["nullable"] is True
        assert getattr(cols["npc_romance"]["type"], "length", None) == 10

    def test_migration_060_chain(self):
        spec = importlib.util.spec_from_file_location("migration_060_npc_ai_fields", _MIGRATION_PATH)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)
        assert mig.revision == "060_npc_ai_fields"
        assert mig.down_revision == "059_mob_avatar_backfill"
        assert len(mig.revision) <= 32  # MySQL alembic_version limit
        assert os.path.exists(os.path.join(os.path.dirname(_MIGRATION_PATH), "059_mob_avatar_backfill.py"))

    def test_romance_values_constant(self):
        assert schemas.NPC_ROMANCE_VALUES == ("open", "shy", "closed", "taken")


# ------------------------------------------------------------------------------------------------------ create

class TestCreate:

    def test_defaults_off_and_not_set(self, client, db_session):
        r = client.post("/characters/admin/npcs", json=NPC_BODY)
        assert r.status_code == 200, r.text
        npc_id = r.json()["id"]
        row = _row(db_session, npc_id)
        assert row.npc_ai_enabled is False and row.npc_romance is None
        body = _detail(client, npc_id)
        assert body["npc_ai_enabled"] is False and body["npc_romance"] is None

    @pytest.mark.parametrize("romance", ["open", "shy", "closed", "taken"])
    def test_create_with_fields(self, client, db_session, romance):
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_ai_enabled": True, "npc_romance": romance})
        assert r.status_code == 200, r.text
        npc_id = r.json()["id"]
        row = _row(db_session, npc_id)
        assert row.npc_ai_enabled is True and row.npc_romance == romance
        body = _detail(client, npc_id)
        assert body["npc_ai_enabled"] is True and body["npc_romance"] == romance

    def test_create_null_toggle_is_off(self, client, db_session):
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_ai_enabled": None, "npc_romance": None})
        assert r.status_code == 200, r.text
        row = _row(db_session, r.json()["id"])
        assert row.npc_ai_enabled is False and row.npc_romance is None

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_create_blank_romance_is_null(self, client, db_session, blank):
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_romance": blank})
        assert r.status_code == 200, r.text
        assert _row(db_session, r.json()["id"]).npc_romance is None

    def test_create_romance_is_trimmed(self, client, db_session):
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_romance": "  shy "})
        assert r.status_code == 200, r.text
        assert _row(db_session, r.json()["id"]).npc_romance == "shy"

    @pytest.mark.parametrize("bad", ["OPEN", "flirty", "married", "открыт", 5, ["open"]])
    def test_create_invalid_romance_422_nothing_written(self, client, db_session, bad):
        before = db_session.query(models.Character).count()
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_romance": bad})
        assert r.status_code == 422, r.text
        assert "Отношение к романам" in _messages(r)
        db_session.expire_all()
        assert db_session.query(models.Character).count() == before


# ------------------------------------------------------------------------------------------------------ update

class TestUpdate:

    def test_enable_and_set_romance(self, client, db_session, npc):
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True, "npc_romance": "taken"})
        assert r.status_code == 200, r.text
        row = _row(db_session, npc.id)
        assert row.npc_ai_enabled is True and row.npc_romance == "taken"
        body = _detail(client, npc.id)
        assert body["npc_ai_enabled"] is True and body["npc_romance"] == "taken"

    def test_change_romance(self, client, db_session, npc):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": "open"})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": "closed"})
        assert r.status_code == 200, r.text
        assert _row(db_session, npc.id).npc_romance == "closed"

    def test_explicit_null_toggle_turns_off(self, client, db_session, npc):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": None})
        assert r.status_code == 200, r.text
        assert _row(db_session, npc.id).npc_ai_enabled is False

    def test_false_toggle_turns_off(self, client, db_session, npc):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": False})
        assert r.status_code == 200, r.text
        assert _row(db_session, npc.id).npc_ai_enabled is False

    @pytest.mark.parametrize("clear", ["", "  ", None])
    def test_clear_romance(self, client, db_session, npc, clear):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": "shy"})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": clear})
        assert r.status_code == 200, r.text
        assert _row(db_session, npc.id).npc_romance is None

    def test_absent_fields_untouched(self, client, db_session, npc):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True, "npc_romance": "open"})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"name": "Кузнец Хорст Старший"})
        assert r.status_code == 200, r.text
        row = _row(db_session, npc.id)
        assert row.npc_ai_enabled is True and row.npc_romance == "open"
        assert row.name == "Кузнец Хорст Старший"

    @pytest.mark.parametrize("bad", ["Open", "single", "taken!", 1, {"v": "open"}])
    def test_invalid_romance_422_unchanged(self, client, db_session, npc, bad):
        client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": "shy"})
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True, "npc_romance": bad})
        assert r.status_code == 422, r.text
        assert "Отношение к романам" in _messages(r)
        row = _row(db_session, npc.id)
        assert row.npc_romance == "shy" and row.npc_ai_enabled is False

    def test_invalid_message_is_russian_with_allowed_values(self, client, npc):
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": "polyamorous"})
        assert r.status_code == 422
        assert ROMANCE_ERROR in _messages(r)

    def test_update_unknown_npc_404(self, client):
        r = client.put("/characters/admin/npcs/999999", json={"npc_ai_enabled": True})
        assert r.status_code == 404


# -------------------------------------------------------------------------------------------------------- list

class TestList:

    def test_list_item_carries_toggle(self, client, db_session, npc):
        other = models.Character(name="Стражник Ульф", id_race=1, id_subrace=1, id_class=1, appearance="-",
                                 avatar="-", is_npc=True, npc_role="guard", npc_status="alive",
                                 current_location_id=1, level=1, stat_points=0, currency_balance=0,
                                 npc_ai_enabled=True, npc_romance="closed")
        db_session.add(other)
        db_session.commit()
        r = client.get("/characters/admin/npcs", params={"page_size": 50})
        assert r.status_code == 200, r.text
        items = {i["id"]: i for i in r.json()["items"]}
        assert items[npc.id]["npc_ai_enabled"] is False
        assert items[other.id]["npc_ai_enabled"] is True


# ---------------------------------------------------------------------------------------------------- security

class TestSecurity:

    @pytest.mark.parametrize("evil", [
        "open'; DROP TABLE characters; --",
        "' OR '1'='1",
        "open\" OR 1=1 --",
        "<script>alert(1)</script>",
        "open\x00",
        "o" * 5000,
    ])
    def test_injection_strings_rejected_table_intact(self, client, db_session, npc, evil):
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_romance": evil})
        assert r.status_code == 422, r.text
        assert "Traceback" not in r.text and "sqlalchemy" not in r.text.lower()
        assert _row(db_session, npc.id).npc_romance is None
        assert db_session.query(models.Character).filter(models.Character.id == npc.id).count() == 1

    def test_create_injection_rejected(self, client, db_session):
        before = db_session.query(models.Character).count()
        r = client.post("/characters/admin/npcs", json={**NPC_BODY, "npc_romance": "taken' --"})
        assert r.status_code == 422
        db_session.expire_all()
        assert db_session.query(models.Character).count() == before

    def test_toggle_rejects_non_boolean_string(self, client, db_session, npc):
        r = client.put(f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": "maybe"})
        assert r.status_code == 422
        assert _row(db_session, npc.id).npc_ai_enabled is False

    def test_update_requires_permission(self, db_session, npc):
        reader = UserRead(id=5, username="reader", role="editor", permissions=["npcs:read"])

        def override_get_db():
            yield db_session

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user_via_http] = lambda: reader
        app.dependency_overrides[OAUTH2_SCHEME] = lambda: "fake-token"
        try:
            r = TestClient(app, raise_server_exceptions=False).put(
                f"/characters/admin/npcs/{npc.id}", json={"npc_ai_enabled": True})
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 403
        assert _row(db_session, npc.id).npc_ai_enabled is False
