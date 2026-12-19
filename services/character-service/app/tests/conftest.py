import sys
import os

# Add the app directory to sys.path so that bare imports (models, crud, etc.) work
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Set DB env vars BEFORE importing config/database — Pydantic BaseSettings
# requires DB_HOST, DB_USERNAME, DB_PASSWORD, DB_DATABASE (no defaults).
# The actual MySQL URL is never used because we patch database.engine below.
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USERNAME", "testuser")
os.environ.setdefault("DB_PASSWORD", "testpass")
os.environ.setdefault("DB_DATABASE", "testdb")

# ---------------------------------------------------------------------------
# Patch database.engine BEFORE importing main.py
# main.py calls models.Base.metadata.create_all(bind=engine) at module level,
# which would try to connect to MySQL. We replace the engine with a SQLite
# in-memory engine so tests can run without a real database.
# ---------------------------------------------------------------------------
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from sqlalchemy.pool import StaticPool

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

# NOW it is safe to import main — create_all will use the SQLite engine
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from unittest.mock import MagicMock  # noqa: E402

import models  # noqa: E402
from tests.econ_contract_cases import SQLITE_DDL as _ECON_SQLITE_DDL  # noqa: E402


# FEAT-181: the ledger resolves location -> region -> country through the locations-service
# tables (Locations / Districts / Regions / Countries), which have no ORM model here. Every
# SQLite create_all() of the character-service metadata also creates their portable DDL,
# so money flows that touch a location work in any test database.
_HIERARCHY_DDL = [ddl for ddl in _ECON_SQLITE_DDL
                  if any(f"EXISTS {name} " in ddl for name in ("Countries", "Regions", "Districts", "Locations"))]


@event.listens_for(models.Base.metadata, "after_create")
def _create_world_hierarchy(target, connection, **kw):
    if connection.dialect.name != "sqlite":
        return
    for ddl in _HIERARCHY_DDL:
        connection.exec_driver_sql(ddl)
    # FEAT-198: Regions.jail_location_id (locations-service migration 055) is read by the law module.
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(Regions)").fetchall()}
    if "jail_location_id" not in columns:
        connection.exec_driver_sql("ALTER TABLE Regions ADD COLUMN jail_location_id INTEGER NULL")
    # FEAT-202: the country prison (locations-service migration 057 + the existing district / location columns
    # the prison subtree query reads).
    for table, column, ddl in (("Countries", "prison_district_id", "INTEGER NULL"),
                               ("Districts", "parent_district_id", "INTEGER NULL"),
                               ("Districts", "entrance_location_id", "INTEGER NULL"),
                               ("Districts", "sort_order", "INTEGER NOT NULL DEFAULT 0"),
                               ("Locations", "sort_order", "INTEGER NOT NULL DEFAULT 0")):
        existing = {row[1] for row in connection.exec_driver_sql(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


@event.listens_for(models.Base.metadata, "after_drop")
def _drop_world_hierarchy(target, connection, **kw):
    # Dropped with the metadata so the next create_all() gets the full shape even if a test
    # created a reduced copy of one of these tables in between.
    if connection.dialect.name != "sqlite":
        return
    for name in ("Locations", "Districts", "Regions", "Countries"):
        connection.exec_driver_sql(f'DROP TABLE IF EXISTS "{name}"')


from auth_http import get_admin_user, get_current_user_via_http, OAUTH2_SCHEME, UserRead  # noqa: E402
from main import app, get_db  # noqa: E402


# ---------------------------------------------------------------------------
# Shared helper: seed FK reference data (races, subraces, classes)
# ---------------------------------------------------------------------------

def _seed_reference_data(session):
    """Insert minimal races, subraces and classes required by FK constraints.

    Must be called AFTER ``Base.metadata.create_all()`` and BEFORE any test
    that inserts into ``character_requests`` or ``characters``.
    Idempotent: skips rows that already exist.
    """
    # Races
    for rid, name in [(1, "Человек"), (2, "Эльф"), (3, "Драконид"),
                      (4, "Дворф"), (5, "Демон"), (6, "Бистмен"), (7, "Урук")]:
        if not session.query(models.Race).filter_by(id_race=rid).first():
            session.add(models.Race(id_race=rid, name=name))
    session.flush()

    # Subraces
    subraces = [
        (1, 1, "Норд"), (2, 1, "Ост"), (3, 1, "Ориентал"),
        (4, 2, "Лесной"), (5, 2, "Темный"), (6, 2, "Малах"),
        (7, 3, "Равагарт"), (8, 3, "Рорис"),
        (9, 4, "Золотой"), (10, 4, "Ониксовый"),
        (11, 5, "Левиаан"), (12, 5, "Альб"),
        (13, 6, "Зверолюд"), (14, 6, "Полукровка"),
        (15, 7, "Северные"), (16, 7, "Темный урук"),
    ]
    for sid, rid, name in subraces:
        if not session.query(models.Subrace).filter_by(id_subrace=sid).first():
            session.add(models.Subrace(id_subrace=sid, id_race=rid, name=name))
    session.flush()

    # Classes
    for cid, name in [(1, "Воин"), (2, "Плут"), (3, "Маг")]:
        if not session.query(models.Class).filter_by(id_class=cid).first():
            session.add(models.Class(id_class=cid, name=name))
    session.commit()


@pytest.fixture
def seed_fk_data():
    """Return the seed function so test files can call it on their own session."""
    return _seed_reference_data


# ---------------------------------------------------------------------------
# Shared admin user constant for test fixtures
# ---------------------------------------------------------------------------

_ADMIN_USER = UserRead(
    id=1, username="admin", role="admin",
    permissions=[
        "characters:create", "characters:read", "characters:update",
        "characters:delete", "characters:approve",
    ],
)


@pytest.fixture
def test_engine():
    """Expose the in-memory SQLite engine for tests that need direct access."""
    return _test_engine


@pytest.fixture
def test_session_factory():
    """Expose the test SessionLocal factory for tests that need direct access."""
    return _TestSessionLocal


@pytest.fixture
def mock_db_session():
    """Create a mock DB session to avoid real database connections."""
    session = MagicMock()
    # Default: character count check returns 0 (under limit)
    session.execute.return_value.scalar.return_value = 0
    return session


@pytest.fixture
def client(mock_db_session):
    """
    FastAPI TestClient with overridden get_db dependency.
    Uses a mock session so no real DB is needed.
    Does NOT override auth — used by tests that verify auth behaviour.
    """
    def override_get_db():
        yield mock_db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture
def admin_mock_client(mock_db_session):
    """
    FastAPI TestClient with overridden get_db AND admin auth.
    Uses a mock session. Suitable for tests that need to bypass auth.
    """
    def override_get_db():
        yield mock_db_session

    def override_admin():
        return _ADMIN_USER

    def override_token():
        return "fake-admin-token"

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_admin_user] = override_admin
    app.dependency_overrides[get_current_user_via_http] = override_admin
    app.dependency_overrides[OAUTH2_SCHEME] = override_token
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# FEAT-196: keep the "level/class changed" notification off the network
# ---------------------------------------------------------------------------
# `crud.notify_level_changed` posts to character-attributes-service after every
# level-up / admin level change / NPC level|class change. Inside the dev
# container that hostname resolves to the REAL attributes service, so an
# unpatched call from an unrelated test would touch the dev database. Every
# test gets a recording stub; test_level_resource_sync.py keeps a reference to
# the real function (captured at import time) to test the helper itself.
import crud as _crud  # noqa: E402

REAL_NOTIFY_LEVEL_CHANGED = _crud.notify_level_changed


@pytest.fixture(autouse=True)
def stub_notify_level_changed(monkeypatch):
    stub = MagicMock(return_value=True)
    monkeypatch.setattr(_crud, "notify_level_changed", stub)
    return stub


# ---------------------------------------------------------------------------
# FEAT-198: keep the law notifications off the dev RabbitMQ
# ---------------------------------------------------------------------------
import law_notify as _law_notify  # noqa: E402


@pytest.fixture(autouse=True)
def stub_law_notify_send(monkeypatch):
    stub = MagicMock(name="law_notify._send")
    monkeypatch.setattr(_law_notify, "_send", stub)
    return stub


# ---------------------------------------------------------------------------
# FEAT-218 R10: the visit_location hook never posts to locations-service from tests.
# `location_arrivals` is the list of event batches that would have been posted (one list per commit).
# ---------------------------------------------------------------------------
import location_events as _location_events  # noqa: E402


@pytest.fixture(autouse=True)
def location_arrivals(monkeypatch):
    sent = []
    monkeypatch.setattr(_location_events, "_dispatch", sent.append)
    return sent


# FEAT-250: the movement-feed report never posts to locations-service from tests either.
# `location_moves` is the list of move batches that would have been posted (one list per commit).
@pytest.fixture(autouse=True)
def location_moves(monkeypatch):
    sent = []
    monkeypatch.setattr(_location_events, "_dispatch_moves", sent.append)
    return sent
