"""
Tests for PUT /{character_id}/passive_experience endpoint (FEAT-095, Task #11).

Covers:
  - Adding positive amount
  - Subtracting (negative amount)
  - Subtracting more than available (400)
  - Non-existent character (404)
  - Zero amount (no change)
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# ---------------------------------------------------------------------------
# SQLite test engine — must be configured before importing app modules
# ---------------------------------------------------------------------------

_test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)


@event.listens_for(_test_engine, "connect")
def _set_sqlite_pragma(dbapi_conn, connection_record):
    cursor = dbapi_conn.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


_TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_test_engine)

import database  # noqa: E402

database.engine = _test_engine
database.SessionLocal = _TestSessionLocal

import auth_http  # noqa: E402
import models  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from main import app, get_db  # noqa: E402

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _setup_tables():
    """Create all tables before each test and drop them after."""
    models.Base.metadata.create_all(bind=_test_engine)
    yield
    models.Base.metadata.drop_all(bind=_test_engine)


@pytest.fixture()
def db_session():
    """Yield a fresh DB session, rolled back after test."""
    session = _TestSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db_session):
    """TestClient with overridden get_db dependency."""

    def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _seed_attributes(db_session, character_id=1, passive_experience=0):
    """Insert a CharacterAttributes row directly for testing."""
    row = models.CharacterAttributes(
        character_id=character_id,
        passive_experience=passive_experience,
    )
    db_session.add(row)
    db_session.commit()
    db_session.refresh(row)
    return row


# ---------------------------------------------------------------------------
# PUT /attributes/{character_id}/passive_experience
# ---------------------------------------------------------------------------


# FEAT-167: the mutating /attributes/ endpoints require the internal token.
INTERNAL_TOKEN = "test-internal-token"
INTERNAL_HEADERS = {"X-Internal-Token": INTERNAL_TOKEN}


@pytest.fixture(autouse=True)
def _token_is_configured(monkeypatch):
    """`auth_http` resolves the secret into a module-level constant at import
    time, so the constant is what must be pinned — `monkeypatch.setenv` alone
    would have no effect (the trap documented in FEAT-167 §2.0). conftest only
    `setdefault`s the env var, so inside a service container the real token wins
    and every request below would answer 401 without this fixture."""
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", INTERNAL_TOKEN)


class TestUpdatePassiveExperience:
    """Tests for the PUT passive_experience endpoint."""

    def test_add_positive_amount(self, client, db_session):
        """A) Adding a positive amount should increase passive_experience."""
        _seed_attributes(db_session, character_id=10, passive_experience=0)

        resp = client.put(
            "/attributes/10/passive_experience",
            json={"amount": 3},
            headers=INTERNAL_HEADERS,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["passive_experience"] == 3

    def test_add_negative_amount_subtract(self, client, db_session):
        """B) Adding a negative amount should decrease passive_experience."""
        _seed_attributes(db_session, character_id=20, passive_experience=10)

        resp = client.put(
            "/attributes/20/passive_experience",
            json={"amount": -2},
            headers=INTERNAL_HEADERS,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["passive_experience"] == 8

    def test_subtract_more_than_available_returns_400(self, client, db_session):
        """C) Subtracting more than available should return 400."""
        _seed_attributes(db_session, character_id=30, passive_experience=5)

        resp = client.put(
            "/attributes/30/passive_experience",
            json={"amount": -10},
            headers=INTERNAL_HEADERS,
        )

        assert resp.status_code == 400
        assert "negative" in resp.json()["detail"].lower()

    def test_nonexistent_character_returns_404(self, client):
        """D) PUT for a non-existent character_id should return 404."""
        resp = client.put(
            "/attributes/99999/passive_experience",
            json={"amount": 5},
            headers=INTERNAL_HEADERS,
        )

        assert resp.status_code == 404

    def test_zero_amount_no_change(self, client, db_session):
        """E) Zero amount should return 200 with value unchanged."""
        _seed_attributes(db_session, character_id=40, passive_experience=7)

        resp = client.put(
            "/attributes/40/passive_experience",
            json={"amount": 0},
            headers=INTERNAL_HEADERS,
        )

        assert resp.status_code == 200
        data = resp.json()
        assert data["passive_experience"] == 7


# ---------------------------------------------------------------------------
# FEAT-241: active XP mirrors every passive XP gain (1:1)
# ---------------------------------------------------------------------------


def _active(db_session, character_id):
    db_session.expire_all()
    row = db_session.query(models.CharacterAttributes).filter_by(character_id=character_id).one()
    return row.active_experience, row.passive_experience


class TestActiveXpMirrorsPassive:

    def test_positive_gain_adds_same_active(self, client, db_session):
        row = _seed_attributes(db_session, character_id=50, passive_experience=100)
        row.active_experience = 7
        db_session.commit()

        resp = client.put("/attributes/50/passive_experience", json={"amount": 40}, headers=INTERNAL_HEADERS)

        assert resp.status_code == 200
        assert resp.json()["passive_experience"] == 140
        assert resp.json()["active_experience"] == 47
        assert _active(db_session, 50) == (47, 140)

    def test_negative_delta_leaves_active_alone(self, client, db_session):
        row = _seed_attributes(db_session, character_id=51, passive_experience=100)
        row.active_experience = 30
        db_session.commit()

        resp = client.put("/attributes/51/passive_experience", json={"amount": -60}, headers=INTERNAL_HEADERS)

        assert resp.status_code == 200
        assert _active(db_session, 51) == (30, 40)

    def test_zero_delta_leaves_active_alone(self, client, db_session):
        row = _seed_attributes(db_session, character_id=52, passive_experience=5)
        row.active_experience = 3
        db_session.commit()

        client.put("/attributes/52/passive_experience", json={"amount": 0}, headers=INTERNAL_HEADERS)

        assert _active(db_session, 52) == (3, 5)

    def test_refused_deduction_changes_nothing(self, client, db_session):
        row = _seed_attributes(db_session, character_id=53, passive_experience=5)
        row.active_experience = 9
        db_session.commit()

        resp = client.put("/attributes/53/passive_experience", json={"amount": -10}, headers=INTERNAL_HEADERS)

        assert resp.status_code == 400
        assert _active(db_session, 53) == (9, 5)

    def test_null_active_counts_as_zero(self, client, db_session):
        row = _seed_attributes(db_session, character_id=54, passive_experience=0)
        row.active_experience = None
        db_session.commit()

        client.put("/attributes/54/passive_experience", json={"amount": 12}, headers=INTERNAL_HEADERS)

        assert _active(db_session, 54) == (12, 12)


class TestActiveXpBackfillMigration:
    """010_active_xp_backfill: active += passive once, for every row."""

    def _run_upgrade(self, monkeypatch):
        import importlib.util
        from alembic import op as alembic_op
        from sqlalchemy import text as sa_text

        path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "010_active_xp_backfill.py")
        spec = importlib.util.spec_from_file_location("mig_010_active_xp_backfill", path)
        mig = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mig)

        def _execute(sql):
            with _test_engine.begin() as conn:
                conn.execute(sa_text(sql))

        monkeypatch.setattr(alembic_op, "execute", _execute, raising=False)
        mig.upgrade()
        mig.downgrade()  # no-op, must not raise or undo
        return mig

    def test_upgrade_adds_passive_to_active(self, db_session, monkeypatch):
        for cid, passive, active in ((60, 500, 0), (61, 1200, 300), (62, 0, 15), (63, 80, None)):
            row = _seed_attributes(db_session, character_id=cid, passive_experience=passive)
            row.active_experience = active
            db_session.commit()

        mig = self._run_upgrade(monkeypatch)

        assert mig.revision == "010_active_xp_backfill"
        assert len(mig.revision) <= 32
        assert mig.down_revision == "009_add_stealth"
        assert _active(db_session, 60) == (500, 500)
        assert _active(db_session, 61) == (1500, 1200)
        assert _active(db_session, 62) == (15, 0)
        assert _active(db_session, 63) == (80, 80)


class TestActiveXpGrantLeavesLevelAndPassiveAlone:
    """FEAT-241 (owner, 2026-12-16): granting active XP — admin or service — changes ONLY
    active_experience: no passive XP, hence no level-up (level is derived from passive)."""

    @pytest.fixture()
    def admin_client(self, client):
        from unittest.mock import patch
        admin = auth_http.UserRead(id=1, username="admin", role="admin", permissions=["characters:update"])
        app.dependency_overrides[auth_http.get_current_user_via_http] = lambda: admin
        # The only outgoing call is the fire-and-forget admin log; capture it so we can
        # assert nothing else (e.g. a level check in character-service) is requested.
        with patch("main.httpx.post") as post:
            yield client, post

    def test_admin_grant_changes_only_active(self, admin_client, db_session):
        client, post = admin_client
        row = _seed_attributes(db_session, character_id=70, passive_experience=500)
        row.active_experience = 20
        db_session.commit()

        resp = client.post("/attributes/admin/70/grant_active_xp", json={"delta": 5000})

        assert resp.status_code == 200, resp.text
        assert resp.json()["active_experience"] == 5020
        assert _active(db_session, 70) == (5020, 500)
        urls = [c.args[0] for c in post.call_args_list]
        assert all("/logs" in u for u in urls), urls  # only the admin log, no level check

    def test_admin_deduct_changes_only_active(self, admin_client, db_session):
        client, _post = admin_client
        row = _seed_attributes(db_session, character_id=71, passive_experience=300)
        row.active_experience = 50
        db_session.commit()

        resp = client.post("/attributes/admin/71/grant_active_xp", json={"delta": -80})

        assert resp.status_code == 200, resp.text
        assert _active(db_session, 71) == (0, 300)  # clamped at 0, passive untouched

    def test_service_put_active_changes_only_active(self, client, db_session):
        row = _seed_attributes(db_session, character_id=72, passive_experience=900)
        row.active_experience = 10
        db_session.commit()

        resp = client.put("/attributes/72/active_experience", json={"amount": 40}, headers=INTERNAL_HEADERS)

        assert resp.status_code == 200, resp.text
        assert _active(db_session, 72) == (50, 900)
