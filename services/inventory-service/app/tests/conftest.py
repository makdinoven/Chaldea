"""
Fixtures for inventory-service tests.

Uses SQLite in-memory DB, patches config before main.py import.
"""

import sys
import os

import pytest
from sqlalchemy import create_engine, event, String, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

# Add the app directory to sys.path so bare imports work
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Set DB env vars BEFORE importing config/database — Pydantic BaseSettings
# requires DB_HOST, DB_USERNAME, DB_PASSWORD, DB_DATABASE (no defaults).
# The actual MySQL URL is never used because we patch database.engine below.
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USERNAME", "testuser")
os.environ.setdefault("DB_PASSWORD", "testpass")
os.environ.setdefault("DB_DATABASE", "testdb")

# ── SQLite in-memory engine ──────────────────────────────────────────────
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

# Patch the database module BEFORE importing main.py
import database  # noqa: E402
database.engine = _test_engine
database.SessionLocal = _TestSessionLocal

# Patch ENUM columns to String for SQLite compatibility
import models  # noqa: E402

# Remember the real ENUM values before they are replaced by String below, so
# tests can still compare the ORM enums with the Alembic migrations.
# Key: "<table>.<column>" -> tuple of enum values.
ORIGINAL_ENUM_VALUES = {}
for _table in (models.Items.__table__, models.EquipmentSlot.__table__,
               models.TradeOffer.__table__, models.GatheringSkill.__table__):
    for _col in _table.columns:
        if type(_col.type).__name__ == "Enum":
            ORIGINAL_ENUM_VALUES[f"{_table.name}.{_col.name}"] = tuple(_col.type.enums)

for col in models.Items.__table__.columns:
    col_type = type(col.type).__name__
    if col_type == "Enum":
        col.type = String(100)

for col in models.EquipmentSlot.__table__.columns:
    col_type = type(col.type).__name__
    if col_type == "Enum":
        col.type = String(100)

for col in models.TradeOffer.__table__.columns:
    col_type = type(col.type).__name__
    if col_type == "Enum":
        col.type = String(100)

from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402


def get_db():
    db = _TestSessionLocal()
    try:
        yield db
    finally:
        db.close()


# ── Cross-service shared tables ──────────────────────────────────────────
# These tables physically live in other services (locations-service, battle-service,
# user-service) but inventory-service queries them via raw SQL through the shared
# MySQL DB. They are NOT in inventory-service's Base.metadata, so we manage them
# manually here:
# - Created once per test (so any test path that calls is_character_gathering /
#   is_character_in_battle / verify_character_ownership doesn't fail with
#   "no such table"), regardless of whether the test seeds rows into them.
# - Dropped on teardown so leftover rows from one test never leak into the next
#   (e.g. test_battle_lock.py inserts a battle row that previously survived into
#   test_gathering.py and made the wrong "во время боя" check fire).
_CROSS_SERVICE_TABLE_DDL = [
    # gathering_sessions — owned by locations-service (FEAT-128)
    """CREATE TABLE gathering_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        character_id INTEGER NOT NULL,
        node_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'active',
        started_at TIMESTAMP,
        complete_at TIMESTAMP,
        stamina_paid INTEGER DEFAULT 0
    )""",
    # battles + battle_participants — owned by battle-service
    """CREATE TABLE battles (
        id INTEGER PRIMARY KEY,
        status TEXT DEFAULT 'in_progress'
    )""",
    """CREATE TABLE battle_participants (
        id INTEGER PRIMARY KEY,
        battle_id INTEGER,
        character_id INTEGER,
        dropped_out_at DATETIME
    )""",
]

# FEAT-181: world economy ledger (owned by character-service) + world hierarchy
# (owned by locations-service). Every gold change goes through econ_ledger, so
# money flows need these tables; the DDL is the shared portable copy from
# econ_contract_cases (minus `characters`, which each test file defines itself).
from tests.econ_contract_cases import SQLITE_DDL as _ECON_SQLITE_DDL  # noqa: E402

_CROSS_SERVICE_TABLE_DDL += [
    ddl for ddl in _ECON_SQLITE_DDL if "TABLE IF NOT EXISTS characters" not in ddl
]

_CROSS_SERVICE_TABLES = [
    "gathering_sessions", "battle_participants", "battles",
    "econ_postings", "econ_operations", "econ_accounts", "econ_settings",
    "Locations", "Districts", "Regions", "Countries",
]


def _create_cross_service_tables(conn):
    for ddl in _CROSS_SERVICE_TABLE_DDL:
        conn.execute(text(ddl))


def _drop_cross_service_tables(conn):
    for tbl in _CROSS_SERVICE_TABLES:
        conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))


@pytest.fixture()
def db_session():
    """Yield a clean DB session; tables are created/dropped per test."""
    database.Base.metadata.create_all(bind=_test_engine)
    with _test_engine.connect() as conn:
        # Drop first to clean any leftovers from previous (failed) test runs.
        _drop_cross_service_tables(conn)
        _create_cross_service_tables(conn)
        # Register NOW() UDF on this connection for the gathering_sessions raw SQL.
        # NOTE: the StaticPool keeps a single underlying SQLite connection alive,
        # so this UDF persists for all tests in the run.
        try:
            from datetime import datetime as _dt
            conn.connection.dbapi_connection.create_function(
                "NOW", 0,
                lambda: _dt.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
            )
        except Exception:
            # Older SQLAlchemy / pysqlite — fall back to .connection
            try:
                from datetime import datetime as _dt
                conn.connection.create_function(
                    "NOW", 0,
                    lambda: _dt.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
                )
            except Exception:
                pass
        conn.commit()
    session = _TestSessionLocal()
    try:
        yield session
    finally:
        session.close()
        # Disable FK checks before drop_all to avoid circular dependency errors
        # (items <-> recipes have mutual FKs via blueprint_recipe_id / result_item_id)
        with _test_engine.connect() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            _drop_cross_service_tables(conn)
            conn.commit()
        database.Base.metadata.drop_all(bind=_test_engine)
        with _test_engine.connect() as conn:
            conn.execute(text("PRAGMA foreign_keys=ON"))
            conn.commit()


@pytest.fixture(scope="session")
def original_enum_values():
    """ORM ENUM values captured before the SQLite String patch (see above)."""
    return dict(ORIGINAL_ENUM_VALUES)


@pytest.fixture()
def client(db_session):
    """FastAPI TestClient with DB overridden to SQLite in-memory."""
    from main import get_db as main_get_db

    def override_get_db():
        yield db_session

    app.dependency_overrides[main_get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


# ── FEAT-171: reading a character's PRIVATE data ─────────────────────────
# `GET /inventory/{cid}/items` and `GET /inventory/{cid}/equipment` are gated by
# `visibility.require_private_access`, which needs (a) a row in the shared
# `characters` table and (b) a viewer that `get_optional_user` recognises.
# This fixture gives player-shaped tests both, so they keep exercising the real
# player route instead of drifting onto the internal twin.

@pytest.fixture()
def private_viewer(db_session):
    """Factory: seed `characters` and authenticate the client as a viewer.

    ``private_viewer(character_id=1, user_id=1)`` — the owner (the default).
    ``private_viewer(..., role="admin", permissions=["characters:read"])`` — staff.
    ``private_viewer(..., user_id=None)`` — an NPC/mob: public per FEAT-171 Q6.
    """
    from auth_http import UserRead, get_optional_user

    def _setup(character_id=1, user_id=1, role="user", permissions=(),
               viewer_id=None, extra_characters=()):
        db_session.execute(text("DROP TABLE IF EXISTS characters"))
        db_session.execute(text(
            """CREATE TABLE characters (
                id INTEGER PRIMARY KEY, level INTEGER DEFAULT 1,
                name TEXT NOT NULL DEFAULT 'TestChar',
                user_id INTEGER,
                current_location_id INTEGER DEFAULT 1,
                currency_balance INTEGER DEFAULT 0
            )"""
        ))
        rows = [(character_id, user_id)] + list(extra_characters)
        for cid, uid in rows:
            db_session.execute(
                text("INSERT INTO characters (id, name, user_id) VALUES (:cid, :name, :uid)"),
                {"cid": cid, "name": f"Char {cid}", "uid": uid},
            )
        db_session.commit()

        viewer = UserRead(
            id=viewer_id if viewer_id is not None else (user_id or 1),
            username="viewer",
            role=role,
            permissions=list(permissions),
        )
        app.dependency_overrides[get_optional_user] = lambda: viewer
        return viewer

    yield _setup
    app.dependency_overrides.pop(get_optional_user, None)
    with _test_engine.connect() as conn:
        conn.execute(text("DROP TABLE IF EXISTS characters"))
        conn.commit()


# ---------------------------------------------------------------------------
# FEAT-175 activity lock. The lock lives in two `characters` columns owned by
# character-service; the per-file `characters` mirrors in this suite don't
# carry them. Default: "not locked". Tests that exercise the real query opt
# out with @pytest.mark.real_activity_lock (see test_activity_lock.py).
# ---------------------------------------------------------------------------

import activity_lock as _activity_lock  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_activity_lock: run the real FEAT-175 activity-lock query",
    )


@pytest.fixture(autouse=True)
def _activity_lock_default_unlocked(request, monkeypatch):
    if request.node.get_closest_marker("real_activity_lock"):
        return
    monkeypatch.setattr(
        _activity_lock, "get_activity_lock",
        lambda db, character_id: _activity_lock.compute_lock(None, None),
    )


# FEAT-219: crafting / refining emit quest events to locations-service after
# the commit (background task). Tests must never reach the network: the
# sender is replaced by a no-op here; test_quest_craft_events.py installs its
# own recorder.
import quest_events as _quest_events  # noqa: E402


@pytest.fixture(autouse=True)
def _quest_events_no_network(monkeypatch):
    monkeypatch.setattr(_quest_events, "send_quest_events", lambda events: None)


# ---------------------------------------------------------------------------
# FEAT-237 stage 3: `POST /inventory/trade/propose` checks the initiator's `trade`
# post gate in locations-service over HTTP. Tests must never reach the network:
# by default the gate is open. test_trade_gate.py opts out with
# @pytest.mark.real_trade_gate and drives the real helper / a closed gate.
# ---------------------------------------------------------------------------
import main as _inventory_main  # noqa: E402


def _register_trade_gate_marker(config):
    config.addinivalue_line(
        "markers", "real_trade_gate: keep the real FEAT-237 trade-gate check (no default stub)",
    )


_previous_pytest_configure = pytest_configure


def pytest_configure(config):  # noqa: F811 — extends the hook defined above
    _previous_pytest_configure(config)
    _register_trade_gate_marker(config)


@pytest.fixture(autouse=True)
def _trade_gate_default_open(request, monkeypatch):
    if request.node.get_closest_marker("real_trade_gate"):
        return
    monkeypatch.setattr(_inventory_main, "_has_action_gate", lambda *args, **kwargs: True)
