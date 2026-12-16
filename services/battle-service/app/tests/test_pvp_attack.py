"""
Tests for the removed instant PvP attack endpoint in battle-service.

FEAT-237 stage 3: `POST /battles/pvp/attack` started a battle with no post gate
(a back door around the `pvp` gate). It is gone; «Напасть» files an admin-approved
request through `POST /battles/pvp/forced-request`, which spends the `pvp` gate.
"""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from unittest.mock import patch, MagicMock, AsyncMock
from datetime import datetime, timedelta

import pytest

# Patch heavy external modules BEFORE importing main
sys.modules.setdefault("motor", MagicMock())
sys.modules.setdefault("motor.motor_asyncio", MagicMock())
sys.modules.setdefault("aioredis", MagicMock())
sys.modules.setdefault("celery", MagicMock())

import database  # noqa: E402

database.engine = MagicMock()

# Mock all external client modules to prevent actual connections
for mod_name in [
    "redis_state",
    "mongo_client",
    "mongo_helpers",
    "tasks",
    "inventory_client",
    "character_client",
    "skills_client",
    "buffs",
    "battle_engine",
    "rabbitmq_publisher",
]:
    if mod_name not in sys.modules:
        sys.modules[mod_name] = MagicMock()

# Ensure redis_state has the required constants/functions
redis_state_mock = sys.modules["redis_state"]
redis_state_mock.ZSET_DEADLINES = "battle:deadlines"
redis_state_mock.KEY_BATTLE_TURNS = "battle:{id}:turns"
redis_state_mock.init_battle_state = AsyncMock()
redis_state_mock.load_state = AsyncMock(return_value=None)
redis_state_mock.save_state = AsyncMock()
redis_state_mock.get_redis_client = AsyncMock(return_value=AsyncMock())
redis_state_mock.cache_snapshot = AsyncMock()
redis_state_mock.get_cached_snapshot = AsyncMock(return_value=None)
redis_state_mock.state_key = MagicMock(return_value="battle:1:state")

# Ensure tasks has save_log
tasks_mock = sys.modules["tasks"]
tasks_mock.save_log = MagicMock()
tasks_mock.save_log.delay = MagicMock()

# Ensure battle_engine has the required functions
engine_mock = sys.modules["battle_engine"]
engine_mock.decrement_cooldowns = MagicMock()
engine_mock.set_cooldown = MagicMock()
engine_mock.fetch_full_attributes = AsyncMock(return_value={})
engine_mock.apply_flat_modifiers = MagicMock(return_value={})
engine_mock.fetch_main_weapon = AsyncMock(return_value={})
engine_mock.compute_damage_with_rolls = AsyncMock(return_value=(0, {}))
engine_mock.roll_dodge = MagicMock(return_value=False)  # FEAT-143: deterministic no-dodge

# Ensure buffs has the required functions
buffs_mock = sys.modules["buffs"]
buffs_mock.decrement_durations = MagicMock()
buffs_mock.aggregate_modifiers = MagicMock(return_value={})
buffs_mock.apply_new_effects = MagicMock()
buffs_mock.evaluate_control = MagicMock(return_value=(None, set()))  # FEAT-143: no control by defaultbuffs_mock.build_percent_damage_buffs = MagicMock(return_value={})
buffs_mock.build_percent_resist_buffs = MagicMock(return_value={})

# Ensure skills_client has the required functions
skills_mock = sys.modules["skills_client"]
skills_mock.character_has_skill = AsyncMock(return_value=True)
skills_mock.get_resolved_skill = AsyncMock(return_value={})
skills_mock.get_item = AsyncMock(return_value={})
skills_mock.character_skills = AsyncMock(return_value=[])

# Ensure mongo_helpers
mongo_mock = sys.modules["mongo_helpers"]
mongo_mock.save_snapshot = AsyncMock()
mongo_mock.load_snapshot = AsyncMock(return_value=None)

# Ensure rabbitmq_publisher
rmq_mock = sys.modules["rabbitmq_publisher"]
rmq_mock.publish_notification = AsyncMock()

# Now import main safely
import main  # noqa: E402
from main import app  # noqa: E402
from database import get_db  # noqa: E402
from auth_http import get_current_user_via_http, UserRead  # noqa: E402

# Clear startup handlers to avoid connection attempts
app.router.on_startup.clear()

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(autouse=True)
def _ensure_async_redis():
    """`main` binds `get_redis_client` by name at import (main.py:45), so once
    another test module imports main first with a non-async redis mock, that
    binding sticks and `await rds.zadd(...)` breaks here. Rebind per test to a
    proper AsyncMock so these tests are immune to import/collection order."""
    main.get_redis_client = AsyncMock(return_value=AsyncMock())
    yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _make_user(user_id=1, username="testuser", role="user"):
    return UserRead(id=user_id, username=username, role=role, permissions=[])


def _row(*values):
    """Create a mock row that supports index access."""
    row = MagicMock()
    row.__getitem__ = lambda self, i: values[i]
    row.__len__ = lambda self: len(values)
    return row


def _result_with_row(row_data):
    result = MagicMock()
    result.fetchone.return_value = row_data
    return result


def _result_empty():
    result = MagicMock()
    result.fetchone.return_value = None
    return result


# Character rows: id, user_id, current_location, level
CHAR_ATTACKER = _row(1, 10, 100, 5)   # char 1, user 10, loc 100
CHAR_VICTIM = _row(2, 20, 100, 5)     # char 2, user 20, loc 100
CHAR_VICTIM_DIFF_LOC = _row(2, 20, 200, 5)  # different location
CHAR_NAME_ATTACKER = _row("Воин",)
LOC_DANGEROUS = _row("dangerous",)
LOC_SAFE = _row("safe",)

ATTACK_PAYLOAD = {
    "attacker_character_id": 1,
    "victim_character_id": 2,
}


def _get_client_with_mocks(user, mock_db):
    def override_auth():
        return user

    async def override_get_db():
        yield mock_db

    app.dependency_overrides[get_current_user_via_http] = override_auth
    app.dependency_overrides[get_db] = override_get_db
    return TestClient(app)


class TestPvpAttackRemoved:
    def teardown_method(self):
        app.dependency_overrides.clear()

    def test_route_is_gone(self):
        """No handler answers any more: the router returns 404/405, never a battle."""
        mock_db = AsyncMock()
        client = _get_client_with_mocks(_make_user(user_id=10), mock_db)
        response = client.post("/battles/pvp/attack", json=ATTACK_PAYLOAD)
        assert response.status_code in (404, 405)
        mock_db.execute.assert_not_called()

    def test_no_route_registered(self):
        paths = {(getattr(r, "path", None), m) for r in app.routes for m in (getattr(r, "methods", None) or [])}
        assert ("/battles/pvp/attack", "POST") not in paths
        assert ("/battles/pvp/forced-request", "POST") in paths

    def test_schema_removed(self):
        import schemas
        assert not hasattr(schemas, "PvpAttackResponse")
        assert not hasattr(main, "pvp_attack")
