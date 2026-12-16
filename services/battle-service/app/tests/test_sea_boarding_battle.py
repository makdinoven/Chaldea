"""FEAT-217 QA (task 14): boarding battles in battle-service.

Covers:
  * POST /battles/internal/sea-boarding: internal token (missing / wrong / user JWT / unset),
    body validation (1..5 attackers, 0..5 defenders / guards, group id >= 1, required ids,
    injection strings), defenders + guards > 5 -> 400 (after dedupe), guard checks via
    `_ensure_caravan_guards` with the boarding message, attackers checked on the PIRATE deck
    (`attacker_location_id`) and defenders on the VICTIM deck (`location_id`) — two different
    locations; silent skips (NPC, missing, wrong deck, in battle, locked, HP <= 0, dedupe,
    id on both sides, guard id as a player), no attackers -> 409, no defenders and no guards
    -> 409, guards only / defenders only are fine, team layout (attackers 0, defenders +
    guards 1), `pve` at the victim deck, `sea_boarding_id` tag, response shape;
  * `_assemble_battle` / `crud.create_battle` / model forward and store `sea_boarding_id`;
  * `_notify_sea_boarding_end` payload / aborted / untagged / lookup errors,
    `_post_sea_boarding_callback` URL + token + retries, the callback inside
    `_finalize_battle` and `_force_finish_battle`;
  * GET /battles/internal/{id}/result carries `sea_boarding_id`;
  * POST /battles/{id}/join-request into a boarding battle -> 400 for both teams;
  * migration 012 chain, head, idempotent up / down.

Harness modelled on test_sea_raid_battle.py (FEAT-214).
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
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
import activity_lock  # noqa: E402
import auth_http  # noqa: E402
from main import app  # noqa: E402
from database import get_db  # noqa: E402
from auth_http import get_current_user_via_http, UserRead  # noqa: E402
from fastapi import HTTPException  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from _feat163_harness import (  # noqa: E402
    FakeDB, FakeRedis, FakeResult, make_participant, patch_main, seed_battle, utc_now,
)

app.router.on_startup.clear()

TOKEN = "test-internal-token"
HDR = {"X-Internal-Token": TOKEN}
A1, A2, A3, A4, A5 = 1, 2, 3, 4, 5          # boarding party (pirate deck)
D1, D2, D3, D4, D5 = 11, 12, 13, 14, 15     # victim crew (victim deck)
G1, G2, G3 = 901, 902, 903                  # guard mobs (victim deck)
GROUP = 77
VICTIM_DECK = 300
PIRATE_DECK = 400
SOON = datetime.utcnow() + timedelta(hours=2)
PAST = datetime.utcnow() - timedelta(minutes=5)
USER = UserRead(id=10, username="u", role="user", permissions=[])
URL = "/battles/internal/sea-boarding"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _res(row):
    r = MagicMock()
    r.fetchone.return_value = row
    r.fetchall.return_value = [row] if row is not None else []
    return r


class _Chars:
    """Mock AsyncSession over a tiny `characters` (+ `character_attributes.current_health`) table."""

    def __init__(self, chars):
        self.chars = chars
        self.queries = []
        self.db = AsyncMock()
        self.db.execute = AsyncMock(side_effect=self._execute)

    async def _execute(self, query, params=None):
        q = str(query)
        self.queries.append((q, dict(params or {})))
        p = params or {}
        c = self.chars.get(p.get("cid", p.get("gid")))
        if "SELECT is_npc, npc_status, unconscious_until, current_location_id" in q:
            if c is None:
                return _res(None)
            return _res((c.get("is_npc", 0), c.get("status", "alive"), c.get("unconscious"),
                         c.get("location")))
        if "SELECT is_npc, current_location_id FROM characters" in q:
            return _res((c.get("is_npc", 0), c.get("location")) if c else None)
        if "SELECT current_health FROM character_attributes" in q:
            return _res((c["hp"],) if c and "hp" in c else None)
        return _res(None)


def _attacker(**kw):
    base = {"is_npc": 0, "location": PIRATE_DECK, "hp": 50}
    base.update(kw)
    return base


def _defender(**kw):
    base = {"is_npc": 0, "location": VICTIM_DECK, "hp": 50}
    base.update(kw)
    return base


def _guard(**kw):
    base = {"is_npc": 1, "status": "alive", "location": VICTIM_DECK}
    base.update(kw)
    return base


def _world(**overrides):
    chars = {}
    for cid in (A1, A2, A3, A4, A5):
        chars[cid] = _attacker()
    for cid in (D1, D2, D3, D4, D5):
        chars[cid] = _defender()
    for cid in (G1, G2, G3):
        chars[cid] = _guard()
    for k, v in overrides.items():
        cid = int(k[1:])
        if v is None:
            chars.pop(cid, None)
        else:
            chars[cid] = v
    return chars


def _client(db, user=None):
    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    if user is not None:
        app.dependency_overrides[get_current_user_via_http] = lambda: user
    return TestClient(app)


def _assembled(n):
    battle = MagicMock()
    battle.id = 999
    parts = []
    for i in range(n):
        p = MagicMock()
        p.id = 51 + i
        parts.append(p)
    return battle, parts, 51, datetime.utcnow() + timedelta(hours=1)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _locks(monkeypatch, locked=(), escorts=()):
    locked, escorts = set(locked), set(escorts)

    async def get_lock(db, cid):
        return activity_lock.compute_lock(7 if cid in locked else None, None,
                                          escort_caravan_id=42 if cid in escorts else None)

    monkeypatch.setattr(activity_lock, "get_activity_lock", get_lock)


def _payload(**kw):
    body = {"sea_boarding_group_id": GROUP, "location_id": VICTIM_DECK,
            "attacker_location_id": PIRATE_DECK,
            "attacker_character_ids": [A1, A2], "defender_character_ids": [D1, D2],
            "guard_mob_ids": [G1]}
    body.update(kw)
    return body


def _post(monkeypatch, chars=None, body=None, busy=(), locked=(), headers=HDR, escorts=()):
    _locks(monkeypatch, locked, escorts)
    holder = _Chars(_world() if chars is None else chars)
    body = _payload() if body is None else body

    async def active(_db, cid):
        return MagicMock() if cid in busy else None

    http = MagicMock(side_effect=AssertionError("no HTTP expected"))
    with patch("main.get_active_battle_for_character", side_effect=active), \
            patch("main.httpx.AsyncClient", http), \
            patch("main._assemble_battle", new_callable=AsyncMock, return_value=_assembled(10)) as assemble:
        r = _client(holder.db).post(URL, json=body, headers=headers)
    return r, assemble, holder


# ===========================================================================
# 1. Auth & body validation
# ===========================================================================

class TestBoardingAuth:
    @pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "nope"},
                                         {"X-Internal-Token": ""},
                                         {"Authorization": "Bearer x"}],
                             ids=["none", "wrong", "empty", "user-jwt"])
    def test_requires_internal_token(self, monkeypatch, headers):
        r, assemble, holder = _post(monkeypatch, headers=headers)
        assert r.status_code == 401
        assemble.assert_not_called()
        assert holder.queries == []

    def test_unset_token_fails_closed(self, monkeypatch):
        monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", "")
        r, assemble, _ = _post(monkeypatch)
        assert r.status_code == 503
        assemble.assert_not_called()

    def test_token_checked_before_body(self, monkeypatch):
        r, _, _ = _post(monkeypatch, body={"junk": 1}, headers={})
        assert r.status_code == 401


def _without(key):
    return {k: v for k, v in _payload().items() if k != key}


class TestBoardingBodyValidation:
    @pytest.mark.parametrize("body", [
        _payload(attacker_character_ids=[]),
        _payload(attacker_character_ids=[1, 2, 3, 4, 5, 6]),
        _payload(defender_character_ids=[11, 12, 13, 14, 15, 16]),
        _payload(guard_mob_ids=[901, 902, 903, 904, 905, 906]),
        _payload(sea_boarding_group_id=0),
        _payload(sea_boarding_group_id=-5),
        _without("sea_boarding_group_id"),
        _without("location_id"),
        _without("attacker_location_id"),
        _without("attacker_character_ids"),
        _payload(sea_boarding_group_id="'; DROP TABLE battles --"),
        _payload(location_id="1 OR 1=1"),
        _payload(attacker_location_id="<script>alert(1)</script>"),
        _payload(attacker_character_ids=["1; DELETE FROM characters"]),
        _payload(defender_character_ids=["x"]),
        _payload(guard_mob_ids=[None]),
    ], ids=["no-attackers", "six-attackers", "six-defenders", "six-guards", "group-0",
            "group-negative", "no-group", "no-location", "no-attacker-location",
            "no-attacker-key", "sql-group", "sql-location", "xss-attacker-location",
            "sql-attacker", "bad-defender", "null-guard"])
    def test_422(self, monkeypatch, body):
        r, assemble, holder = _post(monkeypatch, body=body)
        assert r.status_code == 422, r.text
        assemble.assert_not_called()
        assert holder.queries == []

    def test_defenders_and_guards_are_optional(self, monkeypatch):
        body = _without("defender_character_ids")
        r, assemble, _ = _post(monkeypatch, body=body)
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == []
        assert assemble.call_args.args[1] == [A1, A2, G1]


class TestBoardingTeamSize:
    @pytest.mark.parametrize("defenders,guards", [
        ([D1, D2, D3], [G1, G2, G3]),
        ([D1, D2, D3, D4, D5], [G1]),
        ([D1], [G1, G2, 904, 905, 906]),
    ], ids=["3+3", "5+1", "1+5"])
    def test_more_than_five_on_team_1_is_400(self, monkeypatch, defenders, guards):
        r, assemble, holder = _post(monkeypatch, body=_payload(
            defender_character_ids=defenders, guard_mob_ids=guards))
        assert r.status_code == 400, r.text
        assert r.json()["detail"] == "В одной команде не может быть больше 5 участников"
        assemble.assert_not_called()
        assert holder.queries == []  # rejected before any DB read

    def test_exactly_five_is_fine(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(
            defender_character_ids=[D1, D2, D3], guard_mob_ids=[G1, G2]))
        assert r.status_code == 201, r.text
        assert assemble.call_args.args[2] == [0, 0, 1, 1, 1, 1, 1]

    def test_duplicate_defenders_count_once(self, monkeypatch):
        r, _, _ = _post(monkeypatch, body=_payload(
            defender_character_ids=[D1, D1, D1, D2], guard_mob_ids=[G1, G2, G3]))
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == [D1, D2]

    def test_limit_follows_setting(self, monkeypatch):
        monkeypatch.setattr(main.settings, "BATTLE_MAX_TEAM_SIZE", 2)
        r, assemble, _ = _post(monkeypatch, body=_payload(
            defender_character_ids=[D1, D2], guard_mob_ids=[G1]))
        assert r.status_code == 400
        assert "2" in r.json()["detail"]
        assemble.assert_not_called()


# ===========================================================================
# 2. Happy path — two locations, team layout, tag
# ===========================================================================

class TestBoardingHappyPath:
    def test_creates_tagged_pve_battle(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch)
        assert r.status_code == 201, r.text
        body = r.json()
        assert set(body) == {"battle_id", "participants", "next_actor", "deadline_at",
                             "attacker_character_ids", "defender_character_ids"}
        assert body["battle_id"] == 999
        assert body["next_actor"] == 51
        assert body["attacker_character_ids"] == [A1, A2]
        assert body["defender_character_ids"] == [D1, D2]
        args, kwargs = assemble.call_args
        assert args[1] == [A1, A2, D1, D2, G1]
        assert args[2] == [main.BOARDING_ATTACKER_TEAM] * 2 + [main.BOARDING_DEFENDER_TEAM] * 3
        assert args[2] == [0, 0, 1, 1, 1]
        assert args[3] == "pve"
        assert args[4] == VICTIM_DECK           # the battle stands on the victim deck
        assert kwargs == {"sea_boarding_id": GROUP}

    def test_attackers_and_defenders_checked_on_their_own_decks(self, monkeypatch):
        r, _, holder = _post(monkeypatch)
        assert r.status_code == 201, r.text
        guard_reads = [p["gid"] if "gid" in p else p.get("cid") for q, p in holder.queries
                       if "npc_status, unconscious_until" in q]
        assert guard_reads == [G1]
        reads = [p["cid"] for q, p in holder.queries
                 if "SELECT is_npc, current_location_id FROM characters" in q]
        assert reads == [A1, A2, D1, D2]

    def test_attacker_on_victim_deck_is_skipped(self, monkeypatch):
        """An attacker must stand on the PIRATE deck — being on the victim deck is 'elsewhere'."""
        chars = _world(c2=_attacker(location=VICTIM_DECK))
        r, assemble, _ = _post(monkeypatch, chars=chars)
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert assemble.call_args.args[1] == [A1, D1, D2, G1]

    def test_defender_on_pirate_deck_is_skipped(self, monkeypatch):
        chars = _world(c12=_defender(location=PIRATE_DECK))
        r, assemble, _ = _post(monkeypatch, chars=chars)
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == [D1]
        assert assemble.call_args.args[1] == [A1, A2, D1, G1]

    def test_guards_must_be_on_victim_deck(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, chars=_world(c901=_guard(location=PIRATE_DECK)))
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_GUARDS_UNAVAILABLE
        assemble.assert_not_called()

    def test_same_location_for_both_works_too(self, monkeypatch):
        chars = _world(c1=_attacker(location=VICTIM_DECK))
        r, assemble, _ = _post(monkeypatch, chars=chars, body=_payload(
            attacker_location_id=VICTIM_DECK, attacker_character_ids=[A1]))
        assert r.status_code == 201, r.text
        assert assemble.call_args.args[1] == [A1, D1, D2, G1]

    def test_five_by_five(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(
            attacker_character_ids=[A1, A2, A3, A4, A5],
            defender_character_ids=[D1, D2, D3], guard_mob_ids=[G1, G2]))
        assert r.status_code == 201, r.text
        assert assemble.call_args.args[1] == [A1, A2, A3, A4, A5, D1, D2, D3, G1, G2]
        assert assemble.call_args.args[2] == [0] * 5 + [1] * 5

    def test_guards_only(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(defender_character_ids=[]))
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == []
        assert assemble.call_args.args[1] == [A1, A2, G1]
        assert assemble.call_args.args[2] == [0, 0, 1]

    def test_defenders_only(self, monkeypatch):
        r, assemble, holder = _post(monkeypatch, body=_payload(guard_mob_ids=[]))
        assert r.status_code == 201, r.text
        assert assemble.call_args.args[1] == [A1, A2, D1, D2]
        assert not any("npc_status, unconscious_until" in q for q, _ in holder.queries)

    def test_order_is_kept(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(
            attacker_character_ids=[A3, A1], defender_character_ids=[D4, D2]))
        assert r.status_code == 201
        assert r.json()["attacker_character_ids"] == [A3, A1]
        assert r.json()["defender_character_ids"] == [D4, D2]
        assert assemble.call_args.args[1] == [A3, A1, D4, D2, G1]

    def test_group_id_forwarded_verbatim(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(sea_boarding_group_id=123456))
        assert r.status_code == 201
        assert assemble.call_args.kwargs == {"sea_boarding_id": 123456}

    def test_no_http_calls(self, monkeypatch):
        """Server-initiated: no post gate, no party lookup (httpx patched to explode)."""
        r, _, _ = _post(monkeypatch)
        assert r.status_code == 201, r.text


# ===========================================================================
# 3. Silent skips
# ===========================================================================

UNAVAILABLE = [
    None,
    {"is_npc": 1},
    {"location": 999},
    {"location": None},
    {"hp": 0},
    {"hp": -3},
    {"hp": None},
    "no-attrs",
]
UNAVAILABLE_IDS = ["missing", "npc", "elsewhere", "nowhere", "hp-0", "hp-negative", "hp-null", "no-attrs"]


def _variant(factory, spec):
    if spec is None:
        return None
    if spec == "no-attrs":
        c = factory()
        c.pop("hp")
        return c
    return factory(**spec)


class TestBoardingSkips:
    @pytest.mark.parametrize("spec", UNAVAILABLE, ids=UNAVAILABLE_IDS)
    def test_unavailable_attacker_is_skipped(self, monkeypatch, spec):
        r, assemble, _ = _post(monkeypatch, chars=_world(c2=_variant(_attacker, spec)))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert assemble.call_args.args[1] == [A1, D1, D2, G1]
        assert assemble.call_args.args[2] == [0, 1, 1, 1]

    @pytest.mark.parametrize("spec", UNAVAILABLE, ids=UNAVAILABLE_IDS)
    def test_unavailable_defender_is_skipped(self, monkeypatch, spec):
        r, assemble, _ = _post(monkeypatch, chars=_world(c12=_variant(_defender, spec)))
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == [D1]
        assert assemble.call_args.args[1] == [A1, A2, D1, G1]
        assert assemble.call_args.args[2] == [0, 0, 1, 1]

    def test_busy_players_are_skipped(self, monkeypatch):
        r, _, _ = _post(monkeypatch, busy={A1, D2})
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A2]
        assert r.json()["defender_character_ids"] == [D1]

    def test_locked_players_are_skipped(self, monkeypatch):
        r, _, _ = _post(monkeypatch, locked={A2, D1})
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert r.json()["defender_character_ids"] == [D2]

    def test_caravan_escort_lock_is_exempt(self, monkeypatch):
        r, _, _ = _post(monkeypatch, escorts={D1}, locked={D2})
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == [D1]

    def test_hp_one_is_enough(self, monkeypatch):
        r, _, _ = _post(monkeypatch, chars=_world(c1=_attacker(hp=1), c11=_defender(hp=1)))
        assert r.status_code == 201
        assert r.json()["attacker_character_ids"] == [A1, A2]
        assert r.json()["defender_character_ids"] == [D1, D2]

    def test_duplicates_removed(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(
            attacker_character_ids=[A1, A2, A1, A2, A1], defender_character_ids=[D1, D1, D2]))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1, A2]
        assert r.json()["defender_character_ids"] == [D1, D2]
        assert assemble.call_args.args[1] == [A1, A2, D1, D2, G1]

    def test_guard_id_as_player_is_skipped(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(
            attacker_character_ids=[G1, A1], defender_character_ids=[G1, D1]))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert r.json()["defender_character_ids"] == [D1]
        assert assemble.call_args.args[1] == [A1, D1, G1]

    def test_id_on_both_sides_stays_an_attacker(self, monkeypatch):
        """A character can never fight on both teams: an id already placed as attacker is
        skipped on the defender side."""
        chars = _world(c1=_attacker(location=VICTIM_DECK))
        r, assemble, _ = _post(monkeypatch, chars=chars, body=_payload(
            attacker_location_id=VICTIM_DECK, attacker_character_ids=[A1],
            defender_character_ids=[A1, D1]))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert r.json()["defender_character_ids"] == [D1]
        ids = assemble.call_args.args[1]
        assert len(ids) == len(set(ids))

    def test_skipped_attacker_may_still_defend(self, monkeypatch):
        """An attacker id that is unavailable on the pirate deck is not 'taken' — if it stands
        on the victim deck it is a valid defender (no double placement either way)."""
        chars = _world(c11=_defender())
        r, assemble, _ = _post(monkeypatch, chars=chars, body=_payload(
            attacker_character_ids=[D1, A1], defender_character_ids=[D1]))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert r.json()["defender_character_ids"] == [D1]

    def test_mixed_skips(self, monkeypatch):
        chars = _world(c3=_attacker(hp=0), c4=_attacker(location=VICTIM_DECK),
                       c13=_defender(is_npc=1))
        r, assemble, _ = _post(monkeypatch, chars=chars, busy={A5, D1}, locked={A2},
                               body=_payload(attacker_character_ids=[A1, A2, A3, A4, A5],
                                             defender_character_ids=[D1, D2, D3]))
        assert r.status_code == 201, r.text
        assert r.json()["attacker_character_ids"] == [A1]
        assert r.json()["defender_character_ids"] == [D2]
        assert assemble.call_args.args[2] == [0, 1, 1]

    def test_queries_are_parameterised(self, monkeypatch):
        r, _, holder = _post(monkeypatch)
        assert r.status_code == 201
        sel = [(q, p) for q, p in holder.queries
               if "SELECT is_npc, current_location_id FROM characters" in q]
        assert sel and all(":cid" in q and "cid" in p for q, p in sel)


# ===========================================================================
# 4. Nobody left -> 409
# ===========================================================================

class TestBoardingNoAttackers:
    @pytest.mark.parametrize("kw", [
        {"chars": _world(c1=_attacker(hp=0), c2=_attacker(hp=0))},
        {"busy": {A1, A2}},
        {"locked": {A1, A2}},
        {"chars": _world(c1=None, c2=_attacker(is_npc=1))},
        {"chars": _world(c1=_attacker(location=VICTIM_DECK), c2=_attacker(location=None))},
    ], ids=["all-0hp", "all-busy", "all-locked", "missing-npc", "wrong-deck"])
    def test_409(self, monkeypatch, kw):
        r, assemble, holder = _post(monkeypatch, **kw)
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == main.BOARDING_NO_ATTACKERS
        assert r.json()["detail"] == "Абордажной команде некому идти в бой"
        assemble.assert_not_called()
        # defenders are not even read once the boarding party is empty
        reads = [p["cid"] for q, p in holder.queries
                 if "SELECT is_npc, current_location_id FROM characters" in q]
        assert D1 not in reads and D2 not in reads

    def test_only_guard_ids_as_attackers(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(attacker_character_ids=[G1]))
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_NO_ATTACKERS
        assemble.assert_not_called()

    def test_no_attackers_wins_over_no_defenders(self, monkeypatch):
        r, _, _ = _post(monkeypatch, busy={A1, A2, D1, D2}, body=_payload(guard_mob_ids=[]))
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_NO_ATTACKERS


class TestBoardingNoDefenders:
    @pytest.mark.parametrize("kw", [
        {"chars": _world(c11=_defender(hp=0), c12=_defender(hp=0))},
        {"busy": {D1, D2}},
        {"locked": {D1, D2}},
        {"chars": _world(c11=None, c12=_defender(is_npc=1))},
        {"chars": _world(c11=_defender(location=PIRATE_DECK), c12=_defender(location=None))},
    ], ids=["all-0hp", "all-busy", "all-locked", "missing-npc", "wrong-deck"])
    def test_409_without_guards(self, monkeypatch, kw):
        r, assemble, _ = _post(monkeypatch, body=_payload(guard_mob_ids=[]), **kw)
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == main.BOARDING_NO_DEFENDERS
        assert r.json()["detail"] == "Палубу некому защищать"
        assemble.assert_not_called()

    def test_empty_defenders_and_guards(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(defender_character_ids=[],
                                                          guard_mob_ids=[]))
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_NO_DEFENDERS
        assemble.assert_not_called()

    def test_guards_save_the_fight(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, busy={D1, D2})
        assert r.status_code == 201, r.text
        assert r.json()["defender_character_ids"] == []
        assert assemble.call_args.args[1] == [A1, A2, G1]


# ===========================================================================
# 5. Guard checks (reuse of _ensure_caravan_guards with the boarding text)
# ===========================================================================

class TestBoardingGuards:
    @pytest.mark.parametrize("guard", [
        None,
        _defender(),
        _guard(status="dead"),
        _guard(unconscious=SOON),
        _guard(location=VICTIM_DECK + 1),
        _guard(location=None),
    ], ids=["missing", "player", "dead", "ko", "elsewhere", "nowhere"])
    def test_unavailable_guard_409(self, monkeypatch, guard):
        r, assemble, _ = _post(monkeypatch, chars=_world(c902=guard),
                               body=_payload(guard_mob_ids=[G1, G2]))
        assert r.status_code == 409, r.text
        assert r.json()["detail"] == main.BOARDING_GUARDS_UNAVAILABLE
        assert r.json()["detail"] == "Охрана корабля недоступна"
        assemble.assert_not_called()

    def test_ko_expired_guard_is_fine(self, monkeypatch):
        r, _, _ = _post(monkeypatch, chars=_world(c901=_guard(unconscious=PAST)))
        assert r.status_code == 201, r.text

    def test_duplicate_guard_ids_409(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, body=_payload(guard_mob_ids=[G1, G1]))
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_GUARDS_UNAVAILABLE
        assemble.assert_not_called()

    def test_busy_guard_409(self, monkeypatch):
        r, assemble, _ = _post(monkeypatch, busy={G1})
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_GUARDS_UNAVAILABLE
        assemble.assert_not_called()

    def test_guards_checked_before_players(self, monkeypatch):
        chars = _world(c901=None, c1=_attacker(hp=0), c2=_attacker(hp=0))
        r, _, holder = _post(monkeypatch, chars=chars)
        assert r.status_code == 409
        assert r.json()["detail"] == main.BOARDING_GUARDS_UNAVAILABLE
        assert not any("SELECT is_npc, current_location_id" in q for q, _ in holder.queries)


# ===========================================================================
# 6. _assemble_battle / crud.create_battle / model
# ===========================================================================

class TestAssembleBattleBoardingTag:
    @pytest.mark.asyncio
    async def test_tag_only_when_set(self, monkeypatch):
        seen = []

        async def fake_create(db, ids, teams, **kw):
            seen.append(kw)
            raise RuntimeError("stop")

        monkeypatch.setattr(main, "create_battle", fake_create)
        for tag in (None, GROUP):
            with pytest.raises(RuntimeError):
                await main._assemble_battle(AsyncMock(), [1, 2], [0, 1], "pve", 5, sea_boarding_id=tag)
        with pytest.raises(RuntimeError):
            await main._assemble_battle(AsyncMock(), [1, 2], [0, 1], "pve", 5)
        assert "sea_boarding_id" not in seen[0]
        assert seen[1]["sea_boarding_id"] == GROUP
        assert "sea_raid_id" not in seen[1] and "caravan_raid_id" not in seen[1]
        assert "sea_boarding_id" not in seen[2]

    @pytest.mark.asyncio
    async def test_crud_create_battle_stores_the_tag(self):
        import crud
        db = MagicMock()
        db.flush = AsyncMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()
        db.add = MagicMock()
        # FEAT-239: create_battle reads the account keys first (no player rows here)
        db.execute = AsyncMock(return_value=MagicMock(fetchall=MagicMock(return_value=[])))
        try:
            await crud.create_battle(db, [1, 2], [0, 1], battle_type="pve", location_id=5,
                                     sea_boarding_id=GROUP)
        except Exception:
            pass  # only the Battle row matters here
        battle = db.add.call_args_list[0].args[0]
        assert battle.sea_boarding_id == GROUP
        assert battle.sea_raid_id is None
        assert battle.caravan_raid_id is None

    @pytest.mark.asyncio
    async def test_crud_create_battle_defaults_to_null(self):
        import crud
        db = MagicMock()
        db.flush = AsyncMock()
        db.commit = AsyncMock()
        db.refresh = AsyncMock()
        db.add = MagicMock()
        # FEAT-239: create_battle reads the account keys first (no player rows here)
        db.execute = AsyncMock(return_value=MagicMock(fetchall=MagicMock(return_value=[])))
        try:
            await crud.create_battle(db, [1, 2], [0, 1], battle_type="pve", location_id=5)
        except Exception:
            pass
        assert db.add.call_args_list[0].args[0].sea_boarding_id is None

    def test_model_column(self):
        import models
        col = models.Battle.__table__.c.sea_boarding_id
        assert col.nullable is True
        assert col.index is True


# ===========================================================================
# 7. The boarding-result callback
# ===========================================================================

def _tag_db(group_id):
    db = AsyncMock()

    async def execute(query, params=None):
        if "SELECT sea_boarding_id FROM battles" in str(query):
            return _res((group_id,) if group_id is not None else None)
        return _res(None)

    db.execute = AsyncMock(side_effect=execute)
    return db


class TestNotifySeaBoardingEnd:
    @pytest.mark.asyncio
    async def test_tagged_battle_posts_payload(self):
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(_tag_db(GROUP), 701, 0)
            await asyncio.sleep(0)
        post.assert_awaited_once()
        assert post.call_args.args[0] == {
            "battle_id": 701, "sea_boarding_group_id": GROUP, "winner_team": 0, "aborted": False,
        }

    @pytest.mark.asyncio
    async def test_defenders_won(self):
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(_tag_db(GROUP), 702, 1)
            await asyncio.sleep(0)
        assert post.call_args.args[0]["winner_team"] == 1
        assert post.call_args.args[0]["aborted"] is False

    @pytest.mark.asyncio
    async def test_aborted_flag(self):
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(_tag_db(GROUP), 703, None, aborted=True)
            await asyncio.sleep(0)
        assert post.call_args.args[0] == {
            "battle_id": 703, "sea_boarding_group_id": GROUP, "winner_team": None, "aborted": True,
        }

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", [None, "7", MagicMock()], ids=["null", "string", "mock"])
    async def test_untagged_battle_posts_nothing(self, value):
        db = AsyncMock()
        db.execute = AsyncMock(return_value=_res((value,)))
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(db, 704, 1)
            await asyncio.sleep(0)
        post.assert_not_called()

    @pytest.mark.asyncio
    async def test_missing_battle_posts_nothing(self):
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(_tag_db(None), 705, 1)
            await asyncio.sleep(0)
        post.assert_not_called()

    @pytest.mark.asyncio
    async def test_lookup_error_never_breaks_the_ending(self):
        db = AsyncMock()
        db.execute = AsyncMock(side_effect=RuntimeError("Unknown column 'sea_boarding_id'"))
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post:
            await main._notify_sea_boarding_end(db, 706, 1)
            await asyncio.sleep(0)
        post.assert_not_called()

    @pytest.mark.asyncio
    async def test_sea_raid_tag_does_not_trigger_boarding(self):
        db = AsyncMock()

        async def execute(query, params=None):
            if "SELECT sea_raid_id FROM battles" in str(query):
                return _res((66,))
            return _res((None,))

        db.execute = AsyncMock(side_effect=execute)
        with patch("main._post_sea_boarding_callback", new_callable=AsyncMock) as post, \
                patch("main._post_sea_callback", new_callable=AsyncMock) as post_raid:
            await main._notify_sea_boarding_end(db, 707, 0)
            await asyncio.sleep(0)
        post.assert_not_called()
        post_raid.assert_not_called()


def _cm(client):
    cm = AsyncMock()
    cm.__aenter__.return_value = client
    return cm


class TestPostSeaBoardingCallback:
    @pytest.mark.asyncio
    async def test_url_token_and_stop_on_2xx(self, monkeypatch):
        monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
        client = AsyncMock()
        client.post = AsyncMock(return_value=MagicMock(status_code=200, text=""))
        payload = {"battle_id": 1, "sea_boarding_group_id": 2, "winner_team": 0, "aborted": False}
        with patch("main.httpx.AsyncClient", return_value=_cm(client)):
            await main._post_sea_boarding_callback(payload)
        assert client.post.await_count == 1
        call = client.post.await_args
        assert call.args[0] == (f"{main.settings.CHARACTER_SERVICE_URL}"
                                "/characters/internal/sea/boarding-result")
        assert call.kwargs["json"] == payload
        assert "X-Internal-Token" in call.kwargs["headers"]

    @pytest.mark.asyncio
    async def test_retries_on_5xx_then_stops(self, monkeypatch):
        monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
        client = AsyncMock()
        client.post = AsyncMock(side_effect=[MagicMock(status_code=502, text=""),
                                             MagicMock(status_code=200, text="")])
        with patch("main.httpx.AsyncClient", return_value=_cm(client)):
            await main._post_sea_boarding_callback({"battle_id": 1})
        assert client.post.await_count == 2

    @pytest.mark.asyncio
    async def test_4xx_is_final(self, monkeypatch):
        monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
        client = AsyncMock()
        client.post = AsyncMock(return_value=MagicMock(status_code=404, text="unknown"))
        with patch("main.httpx.AsyncClient", return_value=_cm(client)):
            await main._post_sea_boarding_callback({"battle_id": 1})
        assert client.post.await_count == 1

    @pytest.mark.asyncio
    async def test_gives_up_after_three_network_errors(self, monkeypatch):
        import httpx
        monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
        client = AsyncMock()
        client.post = AsyncMock(side_effect=httpx.ConnectError("down"))
        with patch("main.httpx.AsyncClient", return_value=_cm(client)):
            await main._post_sea_boarding_callback({"battle_id": 1})     # no exception
        assert client.post.await_count == 3

    @pytest.mark.asyncio
    async def test_gives_up_after_three_5xx(self, monkeypatch):
        monkeypatch.setattr(main.asyncio, "sleep", AsyncMock())
        client = AsyncMock()
        client.post = AsyncMock(return_value=MagicMock(status_code=500, text=""))
        with patch("main.httpx.AsyncClient", return_value=_cm(client)):
            await main._post_sea_boarding_callback({"battle_id": 1})
        assert client.post.await_count == 3


# --- the callback inside the real endings (FEAT-163 harness) ----------------

BATTLE_ID = 8181


class _BoardingFakeDB(FakeDB):
    def __init__(self, group_id=None, fail_lookup=False):
        super().__init__()
        self.group_id = group_id
        self.fail_lookup = fail_lookup

    def _dispatch(self, q, p):
        if q.startswith("select sea_boarding_id from battles"):
            if self.fail_lookup:
                raise RuntimeError("db gone")
            return FakeResult([(self.group_id,)] if p.get("bid") in self.battles else [])
        for col in ("sea_raid_id", "caravan_raid_id", "law_encounter_id"):
            if q.startswith(f"select {col} from battles"):
                return FakeResult([(None,)] if p.get("bid") in self.battles else [])
        if q.startswith("select is_npc, npc_role from characters"):
            c = self.characters.get(p.get("cid"))
            if c and c["is_npc"]:
                return FakeResult([(1, c.get("npc_role"))])
            return FakeResult([])
        return super()._dispatch(q, p)


@pytest.fixture
def rds():
    return FakeRedis()


def _boarding_fight(db, rds, attacker_hp=40, defender_hp=0):
    parts = {
        1: make_participant(A1, team=0, hp=attacker_hp),
        2: make_participant(D1, team=1, hp=defender_hp),
    }
    return seed_battle(db, rds, BATTLE_ID, parts, next_actor=1,
                       deadline_at=utc_now() + timedelta(hours=1), battle_type="pve")


def _quiet_other_callbacks(monkeypatch):
    for name in ("_notify_law_battle_end", "_notify_faction_battle_end",
                 "_post_caravan_callback", "_post_sea_callback", "_post_law_callback",
                 "_notify_dungeon_battle_end"):
        monkeypatch.setattr(main, name, AsyncMock())


async def _finalize(monkeypatch, db, state, winner_team):
    post = AsyncMock()
    _quiet_other_callbacks(monkeypatch)
    monkeypatch.setattr(main, "_post_sea_boarding_callback", post)
    with patch.object(main.httpx, "AsyncClient") as client_cls:
        client = client_cls.return_value.__aenter__.return_value
        client.put = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
        client.post = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
        await main._finalize_battle(db_session=db, battle_id=BATTLE_ID, battle_state=state,
                                    winner_team=winner_team, turn_events=[], turn_number=5)
        await asyncio.sleep(0)
    return post


class TestBoardingCallbackInEndings:
    @pytest.mark.asyncio
    async def test_attackers_won(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=GROUP)
        spies = patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds)
        post = await _finalize(monkeypatch, db, state, 0)
        post.assert_awaited_once()
        assert post.call_args.args[0] == {
            "battle_id": BATTLE_ID, "sea_boarding_group_id": GROUP, "winner_team": 0, "aborted": False,
        }
        assert BATTLE_ID in spies.finish_battle_calls

    @pytest.mark.asyncio
    async def test_defenders_won(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=GROUP)
        patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds, attacker_hp=0, defender_hp=50)
        post = await _finalize(monkeypatch, db, state, 1)
        assert post.call_args.args[0]["winner_team"] == 1
        assert post.call_args.args[0]["aborted"] is False

    @pytest.mark.asyncio
    async def test_untagged_battle_sends_nothing(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=None)
        patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds)
        post = await _finalize(monkeypatch, db, state, 0)
        post.assert_not_called()

    @pytest.mark.asyncio
    async def test_lookup_failure_does_not_break_the_ending(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=GROUP, fail_lookup=True)
        spies = patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds)
        post = await _finalize(monkeypatch, db, state, 0)
        post.assert_not_called()
        assert BATTLE_ID in spies.finish_battle_calls

    @pytest.mark.asyncio
    async def test_failing_callback_does_not_break_the_ending(self, monkeypatch, rds):
        import httpx
        db = _BoardingFakeDB(group_id=GROUP)
        spies = patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds)
        _quiet_other_callbacks(monkeypatch)
        crashing = AsyncMock(side_effect=httpx.ConnectError("character-service down"))
        monkeypatch.setattr(main, "_post_sea_boarding_callback", crashing)
        with patch.object(main.httpx, "AsyncClient") as client_cls:
            client = client_cls.return_value.__aenter__.return_value
            client.put = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
            client.post = AsyncMock(return_value=MagicMock(status_code=200, text="ok"))
            await main._finalize_battle(db_session=db, battle_id=BATTLE_ID, battle_state=state,
                                        winner_team=0, turn_events=[], turn_number=5)
            await asyncio.sleep(0)
        crashing.assert_awaited_once()
        assert BATTLE_ID in spies.finish_battle_calls

    @pytest.mark.asyncio
    async def test_force_finish_reports_aborted(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=GROUP)
        patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds, defender_hp=50)
        _quiet_other_callbacks(monkeypatch)
        post = AsyncMock()
        monkeypatch.setattr(main, "_post_sea_boarding_callback", post)
        await main._force_finish_battle(db, BATTLE_ID, state, reason="Админ")
        await asyncio.sleep(0)
        assert db.battles[BATTLE_ID]["status"] == "finished"
        post.assert_awaited_once()
        assert post.call_args.args[0] == {
            "battle_id": BATTLE_ID, "sea_boarding_group_id": GROUP, "winner_team": None, "aborted": True,
        }

    @pytest.mark.asyncio
    async def test_force_finish_untagged_sends_nothing(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=None)
        patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds, defender_hp=50)
        _quiet_other_callbacks(monkeypatch)
        post = AsyncMock()
        monkeypatch.setattr(main, "_post_sea_boarding_callback", post)
        await main._force_finish_battle(db, BATTLE_ID, state, reason="Админ")
        await asyncio.sleep(0)
        post.assert_not_called()

    @pytest.mark.asyncio
    async def test_force_finish_survives_a_lookup_failure(self, monkeypatch, rds):
        db = _BoardingFakeDB(group_id=GROUP, fail_lookup=True)
        patch_main(monkeypatch, main, db, rds, rewards=None)
        state = _boarding_fight(db, rds, defender_hp=50)
        _quiet_other_callbacks(monkeypatch)
        post = AsyncMock()
        monkeypatch.setattr(main, "_post_sea_boarding_callback", post)
        await main._force_finish_battle(db, BATTLE_ID, state, reason="Админ")
        await asyncio.sleep(0)
        assert db.battles[BATTLE_ID]["status"] == "finished"
        post.assert_not_called()


# ===========================================================================
# 8. GET /battles/internal/{id}/result
# ===========================================================================

class TestInternalResultBoarding:
    def _get(self, sea_boarding_id, status="finished", rows=((0, "victory"), (1, "defeat")),
             headers=HDR, battle_id=701):
        battle = SimpleNamespace(id=battle_id, status=SimpleNamespace(value=status),
                                 dungeon_session_id=None, law_encounter_id=None,
                                 caravan_raid_id=None, sea_raid_id=None,
                                 sea_boarding_id=sea_boarding_id)
        db = AsyncMock()
        res = MagicMock()
        res.fetchall.return_value = [tuple(r) for r in rows]
        db.execute = AsyncMock(return_value=res)
        with patch("main.get_battle", new_callable=AsyncMock, return_value=battle):
            return _client(db).get(f"/battles/internal/{battle_id}/result", headers=headers)

    def test_carries_sea_boarding_id(self):
        r = self._get(GROUP)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["sea_boarding_id"] == GROUP
        assert body["sea_raid_id"] is None
        assert body["winner_team"] == 0
        assert body["aborted"] is False

    def test_untagged_is_null(self):
        assert self._get(None).json()["sea_boarding_id"] is None

    def test_non_int_tag_is_null(self):
        assert self._get(MagicMock()).json()["sea_boarding_id"] is None

    def test_old_battle_object_without_attribute(self):
        battle = SimpleNamespace(id=701, status=SimpleNamespace(value="finished"),
                                 dungeon_session_id=None, law_encounter_id=None,
                                 caravan_raid_id=None, sea_raid_id=None)
        db = AsyncMock()
        res = MagicMock()
        res.fetchall.return_value = [(0, "victory")]
        db.execute = AsyncMock(return_value=res)
        with patch("main.get_battle", new_callable=AsyncMock, return_value=battle):
            r = _client(db).get("/battles/internal/701/result", headers=HDR)
        assert r.status_code == 200, r.text
        assert r.json()["sea_boarding_id"] is None

    def test_force_finished_is_aborted(self):
        body = self._get(GROUP, rows=()).json()
        assert body["aborted"] is True
        assert body["winner_team"] is None
        assert body["sea_boarding_id"] == GROUP

    def test_defenders_won(self):
        body = self._get(GROUP, rows=((0, "defeat"), (1, "victory"))).json()
        assert body["winner_team"] == 1

    def test_in_progress(self):
        body = self._get(GROUP, status="in_progress").json()
        assert body["status"] == "in_progress"
        assert body["aborted"] is False
        assert body["sea_boarding_id"] == GROUP

    @pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "nope"}], ids=["none", "wrong"])
    def test_requires_token(self, headers):
        assert self._get(GROUP, headers=headers).status_code == 401

    @pytest.mark.parametrize("bid", ["abc", "1;DROP TABLE battles", "1.5"])
    def test_invalid_battle_id_is_422(self, bid):
        r = _client(AsyncMock()).get(f"/battles/internal/{bid}/result", headers=HDR)
        assert r.status_code == 422

    def test_unknown_battle_is_404(self):
        with patch("main.get_battle", new_callable=AsyncMock, return_value=None):
            r = _client(AsyncMock()).get("/battles/internal/424242/result", headers=HDR)
        assert r.status_code == 404


# ===========================================================================
# 9. POST /battles/{id}/join-request into a boarding battle
# ===========================================================================

class TestJoinRequestBoarding:
    def _join(self, sea_boarding_id, status="in_progress", team=0):
        battle = SimpleNamespace(id=701, status=SimpleNamespace(value=status),
                                 location_id=VICTIM_DECK, caravan_raid_id=None,
                                 sea_raid_id=None, sea_boarding_id=sea_boarding_id)
        stop = HTTPException(403, "stop-after-boarding-check")
        with patch("main.get_battle", new_callable=AsyncMock, return_value=battle), \
                patch("main.verify_character_ownership", new_callable=AsyncMock,
                      side_effect=stop) as owner:
            r = _client(AsyncMock(), USER).post("/battles/701/join-request",
                                                json={"character_id": A1, "team": team})
        return r, owner

    @pytest.mark.parametrize("team", [0, 1])
    @pytest.mark.parametrize("status", ["in_progress", "pending"])
    def test_refused_for_both_teams(self, team, status):
        r, owner = self._join(GROUP, status=status, team=team)
        assert r.status_code == 400
        assert r.json()["detail"] == main.BOARDING_JOIN_FORBIDDEN
        assert r.json()["detail"] == "К абордажному бою нельзя присоединиться"
        owner.assert_not_called()

    def test_finished_is_inactive_first(self):
        r, owner = self._join(GROUP, status="finished")
        assert r.status_code == 404
        assert r.json()["detail"] == "Бой не активен"
        owner.assert_not_called()

    def test_invalid_team_rejected_first(self):
        r, owner = self._join(GROUP, team=2)
        assert r.status_code == 400
        assert r.json()["detail"] == "Команда должна быть 0 или 1"
        owner.assert_not_called()

    @pytest.mark.parametrize("tag", [None, MagicMock(), "77"], ids=["null", "mock", "string"])
    def test_untagged_battle_goes_on(self, tag):
        r, owner = self._join(tag, team=1)
        assert r.status_code == 403
        assert r.json()["detail"] == "stop-after-boarding-check"
        owner.assert_awaited_once()


# ===========================================================================
# 10. Migration 012
# ===========================================================================

VERSIONS_DIR = os.path.join(APP_DIR, "alembic", "versions")


def _load_migration(filename):
    spec = importlib.util.spec_from_file_location(f"_mig_{filename[:-3]}", os.path.join(VERSIONS_DIR, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _revisions():
    out = {}
    for name in os.listdir(VERSIONS_DIR):
        if not name.endswith(".py") or name.startswith("__"):
            continue
        src = open(os.path.join(VERSIONS_DIR, name), encoding="utf-8").read()
        rev = re.search(r"^revision\s*=\s*['\"]([^'\"]+)['\"]", src, re.M).group(1)
        down = re.search(r"^down_revision\s*=\s*(?:['\"]([^'\"]+)['\"]|None)", src, re.M)
        out[rev] = down.group(1) if down else None
    return out


class TestMigration012:
    def test_chain(self):
        mig = _load_migration("012_battle_sea_boarding.py")
        assert mig.revision == "012_battle_sea_boarding"
        assert mig.down_revision == "011_battle_sea_raid"
        assert len(mig.revision) <= 32

    def test_single_head_is_012(self):
        revs = _revisions()
        parents = {d for d in revs.values() if d}
        heads = [r for r in revs if r not in parents]
        assert heads == ["012_battle_sea_boarding"]
        assert [r for r, d in revs.items() if d == "011_battle_sea_raid"] == ["012_battle_sea_boarding"]
        assert all(len(r) <= 32 for r in revs)

    def _run(self, fn, columns, indexes):
        mig = _load_migration("012_battle_sea_boarding.py")
        op = MagicMock()
        mig.op = op
        mig._battle_columns = lambda: list(columns)
        mig._battle_indexes = lambda: list(indexes)
        getattr(mig, fn)()
        return op

    def test_upgrade_adds_nullable_column_and_index(self):
        op = self._run("upgrade", ["id", "sea_raid_id"], ["ix_battles_sea_raid_id"])
        table, column = op.add_column.call_args.args
        assert table == "battles"
        assert column.name == "sea_boarding_id"
        assert column.nullable is True
        op.create_index.assert_called_once_with("ix_battles_sea_boarding_id", "battles",
                                                ["sea_boarding_id"])
        op.create_foreign_key.assert_not_called()

    def test_upgrade_is_idempotent(self):
        op = self._run("upgrade", ["id", "sea_boarding_id"], ["ix_battles_sea_boarding_id"])
        op.add_column.assert_not_called()
        op.create_index.assert_not_called()

    def test_upgrade_adds_missing_index_only(self):
        op = self._run("upgrade", ["id", "sea_boarding_id"], [])
        op.add_column.assert_not_called()
        op.create_index.assert_called_once()

    def test_downgrade_drops_index_then_column(self):
        op = self._run("downgrade", ["id", "sea_boarding_id"], ["ix_battles_sea_boarding_id"])
        op.drop_index.assert_called_once_with("ix_battles_sea_boarding_id", table_name="battles")
        op.drop_column.assert_called_once_with("battles", "sea_boarding_id")
        names = [c[0] for c in op.method_calls]
        assert names.index("drop_index") < names.index("drop_column")

    def test_downgrade_is_idempotent(self):
        op = self._run("downgrade", ["id"], [])
        op.drop_index.assert_not_called()
        op.drop_column.assert_not_called()
