"""FEAT-218 task #8 — battle-service quest emitter + internal dialogue battle.

Covers:
  * exactly ONE quest event per defeated enemy: mob -> `kill_mob` (+tier),
    plain NPC -> `defeat_npc`, player -> `defeat_any` (no redundant
    `kill_mob_any` / extra `defeat_any`, which the matcher already fans out);
  * quest credit for every PLAYER of the winning team, alive or fallen; NPC
    allies and the losing side get nothing; a draw sends nothing;
  * one batch call per battle with `source_key = "battle:{id}"`, token header;
    non-200 / transport errors logged at WARNING and never raised;
  * `_finalize_battle` resolves the defeated enemies BEFORE the despawning
    `_notify_*` callbacks and hands them to `_track_cumulative_stats`;
  * cumulative stats keep the alive-only winner rule;
  * POST /battles/internal/dialogue-battle: token, validations (mob-attack
    minus the combat-post gate), team layout.
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timedelta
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
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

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
import auth_http  # noqa: E402
from main import app  # noqa: E402
from database import get_db  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from _feat163_harness import (  # noqa: E402
    FakeDB, FakeRedis, make_participant, patch_main, seed_battle, utc_now,
)

app.router.on_startup.clear()

TOKEN = "test-internal-token"
BATCH_PATH = "/locations/quests/internal/auto-progress/batch"


# ---------------------------------------------------------------------------
# helpers — emitter
# ---------------------------------------------------------------------------

class _Resp:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.text = "body"

    def json(self):
        return self._payload


def _transport(monkeypatch, batch_status=200, batch_exc=None):
    calls = []

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            if BATCH_PATH in url:
                if batch_exc is not None:
                    raise batch_exc
                return _Resp(batch_status, {"duplicate": False, "updated": 1})
            return _Resp(200, {})

    monkeypatch.setattr(main.httpx, "AsyncClient", _Client)
    return calls


def _db(chars, mobs=None):
    """chars: id -> (is_npc, level); mobs: id -> (mob_template_id, tier)."""
    mobs = mobs or {}

    async def _execute(query, params=None):
        q = str(query)
        cid = (params or {}).get("cid")
        r = MagicMock()
        if "active_mobs" in q:
            r.fetchone = MagicMock(return_value=mobs.get(cid))
        elif "is_npc, level" in q:
            c = chars.get(cid)
            r.fetchone = MagicMock(return_value=(c[0], c[1]) if c else None)
        elif "is_npc" in q:
            c = chars.get(cid)
            r.fetchone = MagicMock(return_value=(c[0],) if c else None)
        else:
            r.fetchone = MagicMock(return_value=None)
        return r

    db = AsyncMock()
    db.execute = AsyncMock(side_effect=_execute)
    return db


def _p(cid, team, hp=100):
    return {"character_id": cid, "team": team, "hp": hp, "max_hp": 100,
            "total_damage_dealt": 10, "total_damage_received": 5}


def _state(*parts):
    return {"participants": {str(i + 1): p for i, p in enumerate(parts)}}


def _batches(calls):
    return [kw for url, kw in calls if BATCH_PATH in url]


def _stats(calls):
    return {kw["json"]["character_id"]: kw["json"]["increments"]
            for url, kw in calls if "cumulative_stats" in url}


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


# ===========================================================================
# 1. one event per defeated enemy
# ===========================================================================

class TestOneEventPerEnemy:
    @pytest.mark.asyncio
    async def test_mob_npc_and_player_each_one_event(self, monkeypatch):
        calls = _transport(monkeypatch)
        # 10 = winner player; 20 = mob, 30 = plain NPC, 40 = enemy player
        db = _db({10: (0, 5), 20: (1, 7), 30: (1, 9), 40: (0, 3)},
                 mobs={20: (4, "elite")})
        state = _state(_p(10, 0), _p(20, 1, 0), _p(30, 1, 0), _p(40, 1, 0))

        await main._track_cumulative_stats(state, 0, "pve", 3, db, battle_id=55)

        batches = _batches(calls)
        assert len(batches) == 1
        events = batches[0]["json"]["events"]
        assert events == [
            {"event_type": "kill_mob", "character_id": 10, "target_id": 4,
             "meta": {"tier": "elite"}},
            {"event_type": "defeat_npc", "character_id": 10, "target_id": 30},
            {"event_type": "defeat_any", "character_id": 10},
        ]
        types = [e["event_type"] for e in events]
        assert "kill_mob_any" not in types
        assert types.count("defeat_any") == 1  # only for the PvP enemy

    @pytest.mark.asyncio
    async def test_single_batch_with_source_key_and_token(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 11: (0, 5), 20: (1, 7), 21: (1, 7)},
                 mobs={20: (4, "normal"), 21: (5, "normal")})
        state = _state(_p(10, 0), _p(11, 0), _p(20, 1, 0), _p(21, 1, 0))

        await main._track_cumulative_stats(state, 0, "pve", 3, db, battle_id=123)

        batches = [(u, kw) for u, kw in calls if BATCH_PATH in u]
        assert len(batches) == 1, "квестовые события должны уйти одним запросом"
        url, kw = batches[0]
        assert url == f"{main.settings.LOCATIONS_SERVICE_URL}{BATCH_PATH}"
        assert kw["headers"]["X-Internal-Token"] == TOKEN
        assert kw["json"]["source_key"] == "battle:123"
        assert len(kw["json"]["events"]) == 4  # 2 winners x 2 mobs
        # the legacy single-event route is no longer used
        assert not [u for u, _ in calls if u.endswith("/quests/internal/auto-progress")]

    @pytest.mark.asyncio
    async def test_no_battle_id_sends_null_source_key(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 7)}, mobs={20: (4, "normal")})
        await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 1, db)
        assert _batches(calls)[0]["json"]["source_key"] is None

    @pytest.mark.asyncio
    async def test_draw_sends_no_quest_batch(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 7)}, mobs={20: (4, "normal")})
        await main._track_cumulative_stats(_state(_p(10, 0, 0), _p(20, 1, 0)), None, "pve", 1, db,
                                           battle_id=9)
        assert _batches(calls) == []

    @pytest.mark.asyncio
    async def test_chunks_above_route_limit(self, monkeypatch):
        calls = _transport(monkeypatch)
        monkeypatch.setattr(main, "QUEST_BATCH_MAX_EVENTS", 2)
        db = _db({10: (0, 5), 20: (1, 7), 21: (1, 7), 22: (1, 7)},
                 mobs={20: (4, "normal"), 21: (4, "normal"), 22: (4, "normal")})
        state = _state(_p(10, 0), _p(20, 1, 0), _p(21, 1, 0), _p(22, 1, 0))
        await main._track_cumulative_stats(state, 0, "pve", 1, db, battle_id=7)
        batches = _batches(calls)
        assert [b["json"]["source_key"] for b in batches] == ["battle:7", "battle:7:2"]
        assert [len(b["json"]["events"]) for b in batches] == [2, 1]


# ===========================================================================
# 2. who gets quest credit
# ===========================================================================

class TestQuestCredit:
    @pytest.mark.asyncio
    async def test_fallen_ally_credited_for_quests_but_not_for_stats_win(self, monkeypatch):
        calls = _transport(monkeypatch)
        # 10 alive winner, 11 fell on the winning side, 12 = NPC ally, 20 = mob
        db = _db({10: (0, 5), 11: (0, 5), 12: (1, 5), 20: (1, 7)},
                 mobs={20: (4, "normal")})
        state = _state(_p(10, 0), _p(11, 0, 0), _p(12, 0), _p(20, 1, 0))

        await main._track_cumulative_stats(state, 0, "pve", 3, db, battle_id=1)

        credited = {e["character_id"] for e in _batches(calls)[0]["json"]["events"]}
        assert credited == {10, 11}  # NPC ally 12 gets nothing
        stats = _stats(calls)
        assert stats[10].get("pve_kills") == 1
        assert "pve_kills" not in stats[11]  # stats keep the alive-only rule
        assert stats[11].get("current_win_streak") is None

    @pytest.mark.asyncio
    async def test_losing_side_gets_nothing(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (0, 5)})
        state = _state(_p(10, 0), _p(20, 1, 0))
        await main._track_cumulative_stats(state, 0, "pvp_training", 3, db, battle_id=2)
        events = _batches(calls)[0]["json"]["events"]
        assert events == [{"event_type": "defeat_any", "character_id": 10}]

    @pytest.mark.asyncio
    async def test_pve_points_still_level_weighted(self, monkeypatch):
        calls = _transport(monkeypatch)
        db = _db({10: (0, 5), 20: (1, 7), 30: (1, 9)}, mobs={20: (4, "normal")})
        state = _state(_p(10, 0), _p(20, 1, 0), _p(30, 1, 0))
        await main._track_cumulative_stats(state, 0, "pve", 3, db)
        assert _stats(calls)[10]["pve_kills"] == 2
        assert _stats(calls)[10]["pve_points"] == 16


# ===========================================================================
# 3. failures are logged at WARNING, never raised
# ===========================================================================

class TestFailures:
    @pytest.mark.asyncio
    async def test_non_200_logged_warning(self, monkeypatch, caplog):
        _transport(monkeypatch, batch_status=503)
        db = _db({10: (0, 5), 20: (1, 7)}, mobs={20: (4, "normal")})
        with caplog.at_level(logging.WARNING):
            await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 1, db,
                                               battle_id=77)
        warns = [r for r in caplog.records
                 if r.levelno == logging.WARNING and "[QUEST]" in r.getMessage()]
        assert warns and "503" in warns[0].getMessage() and "77" in warns[0].getMessage()

    @pytest.mark.asyncio
    async def test_transport_error_logged_warning(self, monkeypatch, caplog):
        import httpx
        _transport(monkeypatch, batch_exc=httpx.ConnectError("down"))
        db = _db({10: (0, 5), 20: (1, 7)}, mobs={20: (4, "normal")})
        with caplog.at_level(logging.WARNING):
            await main._track_cumulative_stats(_state(_p(10, 0), _p(20, 1, 0)), 0, "pve", 1, db,
                                               battle_id=78)
        assert any(r.levelno == logging.WARNING and "[QUEST]" in r.getMessage()
                   for r in caplog.records)

    @pytest.mark.asyncio
    async def test_lookup_failure_degrades_to_player_event(self, monkeypatch, caplog):
        calls = _transport(monkeypatch)
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=RuntimeError("db gone"))
        enemies = await main._resolve_defeated_enemies(_state(_p(10, 0), _p(20, 1, 0)), 0, db)
        assert enemies == [{"character_id": 20, "is_npc": False, "level": 0,
                            "mob_template_id": None, "tier": None}]
        assert calls == []


# ===========================================================================
# 4. resolution happens before the despawning callbacks
# ===========================================================================

class TestResolutionOrder:
    @pytest.mark.asyncio
    async def test_resolved_before_notify_and_passed_to_stats(self, monkeypatch):
        db, rds = FakeDB(), FakeRedis()
        spies = patch_main(monkeypatch, main, db, rds, rewards=None)
        parts = {1: make_participant(10, team=0, hp=40),
                 2: make_participant(20, team=1, hp=0)}
        state = seed_battle(db, rds, 1, parts, next_actor=1,
                            deadline_at=utc_now() + timedelta(hours=3))

        order = []
        resolved = [{"character_id": 20, "is_npc": True, "level": 3,
                     "mob_template_id": 4, "tier": "normal"}]

        async def resolve_spy(battle_state, winner_team, db_session):
            order.append("resolve")
            return resolved

        def mark(name):
            async def _spy(*a, **kw):
                order.append(name)
            return _spy

        monkeypatch.setattr(main, "_resolve_defeated_enemies", resolve_spy)
        for name in ("_notify_law_battle_end", "_notify_caravan_battle_end",
                     "_notify_sea_battle_end", "_notify_sea_boarding_end",
                     "_notify_faction_battle_end", "_notify_dungeon_battle_end"):
            monkeypatch.setattr(main, name, mark(name))

        with patch.object(main.httpx, "AsyncClient") as client_cls:
            client = client_cls.return_value.__aenter__.return_value
            client.put = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
            client.post = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
            await main._finalize_battle(db_session=db, battle_id=1, battle_state=state,
                                        winner_team=0, turn_events=[], turn_number=4)

        assert order[0] == "resolve"
        assert order.index("resolve") < order.index("_notify_sea_battle_end")
        assert order.index("resolve") < order.index("_notify_caravan_battle_end")
        assert order.index("resolve") < order.index("_notify_sea_boarding_end")
        kwargs = spies.track_cumulative.call_args.kwargs
        assert kwargs["defeated_enemies"] is resolved
        assert kwargs["battle_id"] == 1


# ===========================================================================
# 5. POST /battles/internal/dialogue-battle
# ===========================================================================

PLAYER, MOB, LOCATION = 12, 901, 10
PAYLOAD = {"character_id": PLAYER, "mob_character_id": MOB, "location_id": LOCATION}


class _Chars:
    def __init__(self, chars):
        self.chars = chars
        self.db = AsyncMock()
        self.db.execute = AsyncMock(side_effect=self._execute)

    async def _execute(self, query, params=None):
        q = str(query)
        c = self.chars.get((params or {}).get("cid"))
        r = MagicMock()
        if "SELECT id, user_id, current_location_id, level" in q:
            r.fetchone.return_value = (
                (c["id"], c.get("user_id"), c.get("location"), 1) if c else None)
        elif "SELECT current_location_id, is_npc" in q:
            r.fetchone.return_value = (c.get("location"), c.get("is_npc", 0)) if c else None
        elif "SELECT is_npc, npc_status, unconscious_until" in q:
            r.fetchone.return_value = (
                (c.get("is_npc", 0), c.get("status", "alive"), None) if c else None)
        elif "current_health FROM character_attributes" in q:
            r.fetchone.return_value = (c["hp"],) if c and "hp" in c else None
        else:
            r.fetchone.return_value = None
        return r


def _chars(**overrides):
    chars = {
        PLAYER: {"id": PLAYER, "user_id": 3, "location": LOCATION, "is_npc": 0},
        MOB: {"id": MOB, "user_id": None, "location": LOCATION, "is_npc": 1},
    }
    for cid, patch_ in overrides.items():
        chars[int(cid[1:])].update(patch_)
    return chars


def _assembled():
    battle = MagicMock()
    battle.id = 4242
    p1, p2 = MagicMock(), MagicMock()
    p1.id, p2.id = 71, 72
    return battle, [p1, p2], 71, datetime.utcnow() + timedelta(hours=1)


def _post(chars, busy=(), headers=None, payload=None):
    db = _Chars(chars).db

    async def override_get_db():
        yield db

    async def active(_db, cid):
        return MagicMock() if cid in busy else None

    app.dependency_overrides[get_db] = override_get_db
    gate = AsyncMock(return_value=False)
    with patch("main.get_active_battle_for_character", side_effect=active), \
            patch("main._consume_combat_gate", gate), \
            patch("main._assemble_battle", new_callable=AsyncMock,
                  return_value=_assembled()) as assemble:
        r = TestClient(app).post(
            "/battles/internal/dialogue-battle", json=payload or PAYLOAD,
            headers={"X-Internal-Token": TOKEN} if headers is None else headers)
    return r, assemble, gate


class TestDialogueBattle:
    def test_requires_internal_token(self):
        r, assemble, _ = _post(_chars(), headers={})
        assert r.status_code == 401
        assemble.assert_not_called()

    def test_wrong_token(self):
        r, assemble, _ = _post(_chars(), headers={"X-Internal-Token": "nope"})
        assert r.status_code == 401
        assemble.assert_not_called()

    def test_creates_pve_battle_without_combat_gate(self):
        r, assemble, gate = _post(_chars())
        assert r.status_code == 201, r.text
        assert r.json()["battle_id"] == 4242
        args = assemble.call_args.args
        assert args[1] == [PLAYER, MOB]
        assert args[2] == [0, 1]
        assert args[3] == "pve"
        assert args[4] == LOCATION
        gate.assert_not_called()

    def test_unknown_character(self):
        chars = _chars()
        del chars[PLAYER]
        r, assemble, _ = _post(chars)
        assert r.status_code == 404
        assemble.assert_not_called()

    def test_npc_cannot_be_the_attacker(self):
        r, assemble, _ = _post(_chars(c12={"user_id": None}))
        assert r.status_code == 400
        assemble.assert_not_called()

    def test_character_elsewhere(self):
        r, assemble, _ = _post(_chars(c12={"location": 99}))
        assert r.status_code == 400
        assemble.assert_not_called()

    def test_mob_elsewhere(self):
        r, assemble, _ = _post(_chars(c901={"location": 99}))
        assert r.status_code == 400
        assemble.assert_not_called()

    def test_target_not_a_mob(self):
        r, assemble, _ = _post(_chars(c901={"is_npc": 0}))
        assert r.status_code == 400
        assemble.assert_not_called()

    def test_dead_mob(self):
        r, assemble, _ = _post(_chars(c901={"status": "dead"}))
        assert r.status_code == 409
        assemble.assert_not_called()

    def test_character_in_battle(self):
        r, assemble, _ = _post(_chars(), busy={PLAYER})
        assert r.status_code == 409
        assert r.json()["detail"] == "Персонаж уже в бою"
        assemble.assert_not_called()

    def test_mob_in_battle(self):
        r, assemble, _ = _post(_chars(), busy={MOB})
        assert r.status_code == 409
        assert r.json()["detail"] == "Этот моб уже в бою"
        assemble.assert_not_called()

    def test_activity_locked(self, monkeypatch):
        monkeypatch.setattr(main, "_ensure_not_activity_locked",
                            AsyncMock(side_effect=HTTPException(409, "Персонаж в тюрьме")))
        r, assemble, _ = _post(_chars())
        assert r.status_code == 409
        assemble.assert_not_called()

    def test_validation_error(self):
        r, assemble, _ = _post(_chars(), payload={"character_id": PLAYER})
        assert r.status_code == 422
        assemble.assert_not_called()
