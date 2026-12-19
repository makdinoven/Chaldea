"""
Fixtures for locations-service tests.

Adds the app directory to sys.path so bare imports work.
Patches the async engine/session so tests don't need a real MySQL connection.
"""

import sys
import os
from unittest.mock import MagicMock, AsyncMock

# Add the app directory to sys.path so bare imports work
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

# Set DB env vars BEFORE importing config/database — Pydantic BaseSettings
# requires DB_HOST, DB_USERNAME, DB_PASSWORD, DB_DATABASE (no defaults).
# The actual MySQL URL is never used because we patch database.engine below.
os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USERNAME", "testuser")
os.environ.setdefault("DB_PASSWORD", "testpass")
os.environ.setdefault("DB_DATABASE", "testdb")

# Patch the async engine before importing main to avoid MySQL connection on startup
import database  # noqa: E402

_orig_engine = database.engine

# Create a mock engine whose begin() returns an async context manager
_mock_engine = MagicMock()
_mock_conn = AsyncMock()
_mock_conn.run_sync = AsyncMock()

_mock_cm = AsyncMock()
_mock_cm.__aenter__ = AsyncMock(return_value=_mock_conn)
_mock_cm.__aexit__ = AsyncMock(return_value=False)
_mock_engine.begin = MagicMock(return_value=_mock_cm)

database.engine = _mock_engine

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from main import app  # noqa: E402
from database import get_db  # noqa: E402


async def _fake_get_db():
    # Routes commit / roll back explicitly (FEAT-181: money helpers never commit),
    # so those must be awaitable on the mock session.
    db = MagicMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.flush = AsyncMock()
    yield db


@pytest.fixture()
def client():
    """FastAPI TestClient with async DB overridden to a mock."""
    app.dependency_overrides[get_db] = _fake_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# FEAT-175 activity lock. The lock lives in two `characters` columns owned by
# character-service; most tests here run against mocked DBs or hand-written
# table mirrors that don't carry them. Default: "not locked". Tests that
# exercise the real query opt out with @pytest.mark.real_activity_lock
# (see test_activity_lock.py).
# ---------------------------------------------------------------------------

import activity_lock as _activity_lock  # noqa: E402


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "real_activity_lock: run the real FEAT-175 activity-lock query",
    )
    config.addinivalue_line(
        "markers", "real_reputation: run the real FEAT-197 reputation reads (tables from reputation_sqlite.py)",
    )
    config.addinivalue_line(
        "markers", "real_quest_notify: run the real FEAT-219 quest notifications (quest_notify)",
    )
    config.addinivalue_line(
        "markers", "real_quest_emit: run the real FEAT-219 in-process quest events of the post routes",
    )
    config.addinivalue_line(
        "markers", "real_quest_leads: run the real FEAT-249 view hooks (quest leads, sources 1 and 7)",
    )
    config.addinivalue_line(
        "markers", "real_lead_notify: run the real FEAT-249 batched notification scheduler (quest_lead_notify)",
    )


# ---------------------------------------------------------------------------
# FEAT-197 region reputation. The reputation tables and characters.reputation_min_tier
# belong to character-service; mocked DBs and hand-written table mirrors here don't
# carry them. Default: every character is «Скиталец» everywhere (value 0, default
# tiers, no NPC gate, no region for the quest reputation call) — the pre-FEAT-197
# behaviour. Tests of the real reads opt out with @pytest.mark.real_reputation and
# create the tables with tests/reputation_sqlite.py.
# ---------------------------------------------------------------------------
import reputation_core as _reputation_core  # noqa: E402
import reputation_read as _reputation_read  # noqa: E402


@pytest.fixture(autouse=True)
def _reputation_default_neutral(request, monkeypatch):
    if request.node.get_closest_marker("real_reputation"):
        return

    async def _settings(session):
        return _reputation_core.DEFAULT_SETTINGS

    async def _tiers(session):
        return list(_reputation_core.DEFAULT_TIERS)

    async def _value(session, character_id, region_id, *, now=None):
        return 0

    async def _npc_gate(session, npc_id):
        return None, None

    async def _region(session, location_id):
        return None

    monkeypatch.setattr(_reputation_read, "load_settings", _settings)
    monkeypatch.setattr(_reputation_read, "load_tiers", _tiers)
    monkeypatch.setattr(_reputation_read, "effective_value", _value)
    monkeypatch.setattr(_reputation_read, "npc_gate", _npc_gate)
    monkeypatch.setattr(_reputation_read, "location_region", _region)

    async def _quest_region(session, npc_id, character_id, board_id=None, anchor=None):  # FEAT-223: + anchor
        return None

    monkeypatch.setattr(_reputation_read, "quest_reward_region", _quest_region)


@pytest.fixture(autouse=True)
def _activity_lock_default_unlocked(request, monkeypatch):
    if request.node.get_closest_marker("real_activity_lock"):
        return

    async def _unlocked(db, character_id):
        return _activity_lock.compute_lock(None, None)

    monkeypatch.setattr(_activity_lock, "get_activity_lock", _unlocked)


# ---------------------------------------------------------------------------
# FEAT-219 quest notifications and in-process post quest events open their OWN
# session (database.async_session = the real MySQL of the container) and publish
# to RabbitMQ. Default: no-ops. Tests of the real code opt out with
# @pytest.mark.real_quest_notify / @pytest.mark.real_quest_emit.
# ---------------------------------------------------------------------------
import sys as _sys  # noqa: E402
import quest_notify as _quest_notify  # noqa: E402


@pytest.fixture(autouse=True)
def _quest_side_effects_off(request, monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    if not request.node.get_closest_marker("real_quest_notify"):
        monkeypatch.setattr(_quest_notify, "notify_transitions", _noop)
        monkeypatch.setattr(_quest_notify, "notify_unlocks", _noop)
    main_module = _sys.modules.get("main")
    if main_module is not None and not request.node.get_closest_marker("real_quest_emit"):
        monkeypatch.setattr(main_module, "_emit_quest_events", _noop)
    # FEAT-249: the inline post hook opens its OWN session (the container's MySQL) — off unless a test opts in
    if main_module is not None and not request.node.get_closest_marker("real_quest_leads"):
        monkeypatch.setattr(main_module, "_record_seen_lead", _noop)
        monkeypatch.setattr(main_module, "_record_hint_leads", _noop)  # source 7 (NPC list / boards)
    # FEAT-249: the batched «В записной книжке…» opens a minute-long task and its OWN session — recorded, not run
    if not request.node.get_closest_marker("real_lead_notify"):
        import quest_lead_notify as _lead_notify
        scheduled = []
        monkeypatch.setattr(_lead_notify, "schedule", lambda ids: scheduled.extend(int(i) for i in ids))
        request.node.lead_notify_scheduled = scheduled


# ---------------------------------------------------------------------------
# FEAT-246 AI replies. The dev container has a real ANTHROPIC_API_KEY and the pipeline opens its OWN session
# (database.async_session = the container's MySQL). Every test runs with the key cleared and the client
# factory disabled, so a post with an `npc_dialogue` gate can never reach the real API. Tests of the pipeline
# set a fake key and patch `npc_ai.get_client` / `npc_ai.async_session` themselves (tests/npc_ai_helpers.py).
# ---------------------------------------------------------------------------
import npc_ai as _npc_ai  # noqa: E402
from config import settings as _settings  # noqa: E402


@pytest.fixture(autouse=True)
def _npc_ai_offline(monkeypatch):
    def _no_real_client():
        raise RuntimeError("FEAT-246: tests must never create the real Anthropic client")

    def _no_real_openrouter():
        raise RuntimeError("FEAT-247: tests must never create the real OpenRouter client")

    monkeypatch.setattr(_settings, "ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(_settings, "OPENROUTER_API_KEY", "")
    monkeypatch.setattr(_npc_ai, "get_client", _no_real_client)
    monkeypatch.setattr(_npc_ai, "get_openrouter_client", _no_real_openrouter)
