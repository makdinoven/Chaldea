"""FEAT-253 QA (task #11): an NPC on a quest escort («Сопроводить жителя») cannot be attacked.

Covers:
  * `_ensure_npc_available`: `characters.npc_follow_character_id` set -> 409 «Житель сейчас в пути под охраной»;
    NULL -> passes; a dead / KO NPC keeps the old 409 text (checked first); players / unknown ids pass;
  * deploy skew: the column is missing (character-service 061 not applied) -> the check is skipped (MySQL and
    SQLite error texts); any other DB error is re-raised;
  * POST /battles/npc-attack on an escorted NPC -> 409, the `npc_attack` gate is NOT consumed, no battle;
  * the same text as locations-service (`crud.ESCORTED_NPC_MESSAGE`), checked against the source file.
"""

from __future__ import annotations

import os
import re
import sqlite3
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

os.environ.setdefault("DB_HOST", "localhost")
os.environ.setdefault("DB_USERNAME", "testuser")
os.environ.setdefault("DB_PASSWORD", "testpass")
os.environ.setdefault("DB_DATABASE", "testdb")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("MONGO_URI", "mongodb://localhost:27017")
os.environ.setdefault("CELERY_BROKER_URL", "amqp://guest:guest@localhost:5672//")
os.environ.setdefault("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")

APP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP_DIR)

import database  # noqa: E402

database.engine = MagicMock()

sys.modules.setdefault("motor", MagicMock())
sys.modules.setdefault("motor.motor_asyncio", MagicMock())
sys.modules.setdefault("aioredis", MagicMock())
sys.modules.setdefault("celery", MagicMock())
for _mod in ("mongo_client", "mongo_helpers", "tasks", "inventory_client",
             "character_client", "skills_client", "rabbitmq_publisher"):
    if _mod not in sys.modules:
        sys.modules[_mod] = MagicMock()
_tasks = sys.modules["tasks"]
if isinstance(_tasks, MagicMock):
    _tasks.save_log = MagicMock()
    _tasks.save_log.delay = MagicMock()

import main  # noqa: E402
from main import app  # noqa: E402
from database import get_db  # noqa: E402
from auth_http import get_current_user_via_http, UserRead  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

app.router.on_startup.clear()

PLAYER = 1
NPC = 900
LEADER = 2
LOCATION = 100
USER = UserRead(id=10, username="u", role="user", permissions=[])
ESCORTED = "Житель сейчас в пути под охраной"


def _sqlite_missing_column_error() -> OperationalError:
    """The real error text SQLite gives for an unknown column."""
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE characters (id INTEGER PRIMARY KEY)")
    try:
        conn.execute("SELECT npc_follow_character_id FROM characters WHERE id = 1")
    except sqlite3.OperationalError as e:
        return OperationalError("SELECT npc_follow_character_id FROM characters", {}, e)
    finally:
        conn.close()
    raise AssertionError("sqlite did not fail")


MYSQL_MISSING = OperationalError(
    "SELECT npc_follow_character_id FROM characters", {},
    Exception("(1054, \"Unknown column 'npc_follow_character_id' in 'field list'\")"))


def _res(row):
    r = MagicMock()
    r.fetchone.return_value = row
    r.fetchall.return_value = [row] if row is not None else []
    r.scalars.return_value.first.return_value = None
    return r


class _DB:
    """`characters` + `character_attributes` answering the queries of `/npc-attack` and `_ensure_npc_available`.
    `follow_error` = what the pointer read raises (deploy skew / a DB failure)."""

    def __init__(self, chars, follow_error=None):
        self.chars = chars
        self.follow_error = follow_error
        self.queries = []
        self.db = AsyncMock()
        self.db.execute = AsyncMock(side_effect=self._execute)
        self.db.add = MagicMock()
        self.db.commit = AsyncMock()

    async def _execute(self, query, params=None):
        q = str(query)
        p = params or {}
        self.queries.append(q)
        c = self.chars.get(p.get("cid"))
        if "SELECT id, user_id, current_location_id, level FROM characters" in q:
            return _res((p["cid"], c["user_id"], c["location"], 5) if c else None)
        if "SELECT is_npc, npc_role, current_location_id FROM characters" in q:
            return _res((c["is_npc"], c.get("role"), c["location"]) if c else None)
        if "SELECT is_npc, npc_status, unconscious_until FROM characters" in q:
            return _res((c["is_npc"], c.get("status", "alive"), c.get("unconscious")) if c else None)
        if "npc_follow_character_id" in q:
            if self.follow_error is not None:
                raise self.follow_error
            return _res((c.get("follow"),) if c else None)
        if "current_health" in q:
            return _res((c["hp"],) if c and "hp" in c else None)
        return _res(None)


def _chars(follow=LEADER, **npc):
    data = {"user_id": None, "location": LOCATION, "is_npc": 1, "role": "ruler", "status": "alive",
            "follow": follow}
    data.update(npc)
    return {PLAYER: {"user_id": 10, "location": LOCATION, "is_npc": 0}, NPC: data}


# ===========================================================================
# _ensure_npc_available
# ===========================================================================

class TestEnsureNpcAvailable:

    @pytest.mark.asyncio
    async def test_escorted_npc_409(self):
        with pytest.raises(HTTPException) as exc:
            await main._ensure_npc_available(_DB(_chars()).db, NPC)
        assert (exc.value.status_code, exc.value.detail) == (409, ESCORTED)
        assert main.NPC_ESCORTED == ESCORTED

    @pytest.mark.asyncio
    async def test_free_npc_passes(self):
        await main._ensure_npc_available(_DB(_chars(follow=None)).db, NPC)

    @pytest.mark.asyncio
    async def test_dead_npc_keeps_the_old_text(self):
        db = _DB(_chars(status="dead"))
        with pytest.raises(HTTPException) as exc:
            await main._ensure_npc_available(db.db, NPC)
        assert exc.value.detail == main.NPC_UNAVAILABLE
        assert not any("npc_follow_character_id" in q for q in db.queries)  # checked first, no pointer read

    @pytest.mark.asyncio
    async def test_escorted_npc_with_no_health_is_still_the_escort_text(self):
        with pytest.raises(HTTPException) as exc:
            await main._ensure_npc_available(_DB(_chars(hp=0)).db, NPC)
        assert exc.value.detail == ESCORTED

    @pytest.mark.asyncio
    async def test_players_and_unknown_ids_skip_the_pointer_read(self):
        db = _DB({PLAYER: {"user_id": 10, "location": LOCATION, "is_npc": 0, "follow": LEADER}})
        await main._ensure_npc_available(db.db, PLAYER)
        await main._ensure_npc_available(db.db, 4242)
        assert not any("npc_follow_character_id" in q for q in db.queries)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error", [MYSQL_MISSING, _sqlite_missing_column_error()], ids=["mysql", "sqlite"])
    async def test_missing_column_is_skipped(self, error):
        await main._ensure_npc_available(_DB(_chars(), follow_error=error).db, NPC)
        assert await main._npc_escorted(_DB(_chars(), follow_error=error).db, NPC) is False

    @pytest.mark.asyncio
    async def test_other_db_errors_are_raised(self):
        err = OperationalError("SELECT npc_follow_character_id FROM characters", {},
                               Exception("(2013, 'Lost connection to MySQL server during query')"))
        with pytest.raises(OperationalError):
            await main._ensure_npc_available(_DB(_chars(), follow_error=err).db, NPC)

    @pytest.mark.asyncio
    async def test_parameterised_read(self):
        db = _DB(_chars())
        await main._npc_escorted(db.db, NPC)
        query, params = db.db.execute.await_args.args
        assert ":cid" in str(query) and params == {"cid": NPC}


# ===========================================================================
# POST /battles/npc-attack
# ===========================================================================

class TestNpcAttackRoute:

    def _post(self, chars, follow_error=None):
        async def override_get_db():
            yield _DB(chars, follow_error).db

        app.dependency_overrides[get_db] = override_get_db
        app.dependency_overrides[get_current_user_via_http] = lambda: USER
        try:
            with patch("main._consume_action_gate", new_callable=AsyncMock, return_value=True) as consume, \
                    patch("main._assemble_battle", new_callable=AsyncMock,
                          return_value=(MagicMock(id=501), [MagicMock(id=11), MagicMock(id=12)], 11,
                                        main.utc_now())) as assemble, \
                    patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                    patch("main._ensure_not_activity_locked", new_callable=AsyncMock):
                r = TestClient(app).post("/battles/npc-attack", json={"character_id": PLAYER, "npc_id": NPC})
        finally:
            app.dependency_overrides.clear()
        return r, consume, assemble

    def test_escorted_npc_refused_gate_kept(self):
        r, consume, assemble = self._post(_chars())
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == ESCORTED
        consume.assert_not_called()
        assemble.assert_not_called()

    def test_free_npc_attackable(self):
        r, consume, assemble = self._post(_chars(follow=None))
        assert r.status_code == 201, r.text
        consume.assert_awaited_once()
        assemble.assert_awaited_once()

    def test_deploy_skew_attackable(self):
        r, consume, _ = self._post(_chars(), follow_error=MYSQL_MISSING)
        assert r.status_code == 201, r.text
        consume.assert_awaited_once()

    def test_without_auth_401(self):
        app.dependency_overrides.clear()
        r = TestClient(app).post("/battles/npc-attack", json={"character_id": PLAYER, "npc_id": NPC})
        assert r.status_code == 401


def test_same_text_as_locations_service():
    path = os.path.join(APP_DIR, "..", "..", "locations-service", "app", "crud.py")
    if not os.path.exists(path):
        pytest.skip("locations-service source is not mounted in this container")
    with open(path, encoding="utf-8") as fh:
        m = re.search(r'ESCORTED_NPC_MESSAGE\s*=\s*"([^"]+)"', fh.read())
    assert m and m.group(1) == main.NPC_ESCORTED
