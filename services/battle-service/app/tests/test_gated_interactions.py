"""FEAT-237 stage 3 (QA task #14): player / NPC interactions through post gates in battle-service.

Covers:
  * POST /battles/npc-attack — new gated NPC attack: happy path (gate `npc_attack` consumed with the
    right args, `pvp_attack` battle), 403 without the gate, mob / player / other location / unknown,
    foreign character, KO NPC, busy sides, no attacker location;
  * POST /battles/pvp/invite — the `duel` gate is consumed (training and death), 403 without it,
    nothing inserted;
  * POST /battles/pvp/party/{id}/invite — the lobby invite spends the leader's `duel` gate (Q4);
  * POST /battles/pvp/forced-request — consumes the `pvp` gate, new Russian message;
  * POST /battles/ — admin-only (`battles:manage`), 403 for a player before any DB work;
  * `_consume_action_gate` fails closed on transport errors / non-200.
"""

from __future__ import annotations

import os
import sys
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
from fastapi.testclient import TestClient  # noqa: E402
from models import BattlePartyStatus  # noqa: E402

app.router.on_startup.clear()

PLAYER = 1
OTHER_PLAYER = 2
NPC = 900
LOCATION = 100
USER = UserRead(id=10, username="u", role="user", permissions=[])
ADMIN = UserRead(id=77, username="a", role="admin", permissions=["battles:manage"])


def _res(row):
    r = MagicMock()
    r.fetchone.return_value = row
    r.fetchall.return_value = [row] if row is not None else []
    r.scalars.return_value.first.return_value = None
    return r


class _DB:
    """Tiny `characters` table answering the queries the gated routes make."""

    def __init__(self, chars=None):
        self.chars = chars or {}
        self.db = AsyncMock()
        self.db.execute = AsyncMock(side_effect=self._execute)
        self.db.add = MagicMock()
        self.db.commit = AsyncMock()
        self.db.refresh = AsyncMock()

    async def _execute(self, query, params=None):
        q = str(query)
        p = params or {}
        c = self.chars.get(p.get("cid"))
        if "SELECT id, user_id, current_location_id, level FROM characters" in q:
            return _res((p["cid"], c["user_id"], c["location"], c.get("level", 5)) if c else None)
        if "SELECT is_npc, npc_role, current_location_id FROM characters" in q:
            return _res((c["is_npc"], c.get("role"), c["location"]) if c else None)
        if "SELECT name FROM characters" in q:
            return _res(("Имя",))
        if "marker_type" in q:
            return _res(("dangerous",))
        return _res(None)


def _client(db, user):
    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user_via_http] = lambda: user
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clean():
    app.dependency_overrides.clear()
    yield
    app.dependency_overrides.clear()


def _chars(npc_role="merchant", npc_loc=LOCATION, npc_is_npc=1, attacker_loc=LOCATION, attacker_user=10):
    return {
        PLAYER: {"user_id": attacker_user, "location": attacker_loc, "is_npc": 0},
        OTHER_PLAYER: {"user_id": 20, "location": LOCATION, "is_npc": 0},
        NPC: {"user_id": None, "location": npc_loc, "is_npc": npc_is_npc, "role": npc_role},
    }


def _assembled():
    battle = SimpleNamespace(id=501)
    return battle, [SimpleNamespace(id=11), SimpleNamespace(id=12)], 11, main.utc_now()


# ===========================================================================
# POST /battles/npc-attack
# ===========================================================================

class TestNpcAttack:
    def _post(self, chars, gate=True, busy=None, npc_ok=True):
        busy = busy or set()

        async def _busy(db, cid):
            return {"id": 1} if cid in busy else None

        npc_check = AsyncMock() if npc_ok else AsyncMock(
            side_effect=main.HTTPException(409, main.NPC_UNAVAILABLE))
        with patch("main._consume_action_gate", new_callable=AsyncMock, return_value=gate) as consume, \
                patch("main._assemble_battle", new_callable=AsyncMock, return_value=_assembled()) as assemble, \
                patch("main.get_active_battle_for_character", new=AsyncMock(side_effect=_busy)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
                patch("main._ensure_npc_available", new=npc_check):
            r = _client(_DB(chars).db, USER).post(
                "/battles/npc-attack", json={"character_id": PLAYER, "npc_id": NPC})
        return r, consume, assemble

    def test_happy_path_consumes_gate_and_starts_pvp_attack(self):
        r, consume, assemble = self._post(_chars())
        assert r.status_code == 201, r.text
        assert r.json()["battle_id"] == 501
        consume.assert_awaited_once_with(PLAYER, LOCATION, "npc_attack", NPC)
        args = assemble.await_args.args
        assert args[1] == [PLAYER, NPC] and args[2] == [0, 1]
        assert args[3] == "pvp_attack" and args[4] == LOCATION

    def test_npc_without_role_is_attackable(self):
        r, consume, _ = self._post(_chars(npc_role=None))
        assert r.status_code == 201, r.text
        consume.assert_awaited_once()

    def test_without_gate_403(self):
        r, consume, assemble = self._post(_chars(), gate=False)
        assert r.status_code == 403
        assert r.json()["detail"] == "Нужен пост с действием «Нападение на НПС» с этим персонажем"
        assemble.assert_not_called()

    def test_mob_is_refused(self):
        r, consume, assemble = self._post(_chars(npc_role="mob"))
        assert r.status_code == 400
        assert r.json()["detail"] == main.NPC_ATTACK_MOB_MESSAGE
        consume.assert_not_called()
        assemble.assert_not_called()

    def test_player_target_is_refused(self):
        r, consume, _ = self._post(_chars(npc_is_npc=0))
        assert r.status_code == 400
        assert r.json()["detail"] == "Это не НПС"
        consume.assert_not_called()

    def test_other_location_is_refused(self):
        r, consume, _ = self._post(_chars(npc_loc=LOCATION + 1))
        assert r.status_code == 400
        assert r.json()["detail"] == "НПС находится в другой локации"
        consume.assert_not_called()

    def test_unknown_npc_404(self):
        chars = _chars()
        del chars[NPC]
        r, consume, _ = self._post(chars)
        assert r.status_code == 404
        consume.assert_not_called()

    def test_foreign_character_403(self):
        r, consume, _ = self._post(_chars(attacker_user=999))
        assert r.status_code == 403
        assert r.json()["detail"] == "Используйте своего персонажа"
        consume.assert_not_called()

    def test_attacker_without_location_400(self):
        r, consume, _ = self._post(_chars(attacker_loc=None))
        assert r.status_code == 400
        consume.assert_not_called()

    def test_knocked_out_npc_409_gate_kept(self):
        r, consume, _ = self._post(_chars(), npc_ok=False)
        assert r.status_code == 409
        consume.assert_not_called()

    @pytest.mark.parametrize("who", [PLAYER, NPC])
    def test_busy_side_400_gate_kept(self, who):
        r, consume, _ = self._post(_chars(), busy={who})
        assert r.status_code == 400
        consume.assert_not_called()


# ===========================================================================
# Review fix: the mob routes refuse regular NPCs (no cheap combat-gate bypass of npc_attack)
# ===========================================================================

class TestMobRoutesRefuseRegularNpcs:
    """A 200-char combat post naming a merchant / guard must not open `/mob-attack` against it —
    regular NPCs are fought only through `/npc-attack` (1000-char gate, `pvp_attack` + law hooks)."""

    def _db(self, role):
        async def _exec(query, params=None):
            q = str(query)
            if "SELECT current_location_id, is_npc, npc_role FROM characters" in q:
                return _res((LOCATION, 1, role))
            return _res(None)

        db = AsyncMock()
        db.execute = AsyncMock(side_effect=_exec)
        return db

    @pytest.mark.parametrize("role", ["merchant", "guard", None])
    def test_solo_mob_attack_refuses_npc_gate_kept(self, role):
        info = {"id": PLAYER, "user_id": 10, "current_location_id": LOCATION, "level": 5}
        with patch("main._get_character_info", new=AsyncMock(return_value=info)), \
                patch("main._ensure_npc_available", new_callable=AsyncMock), \
                patch("main._consume_action_gate", new_callable=AsyncMock, return_value=True) as consume:
            r = _client(self._db(role), USER).post(
                "/battles/mob-attack", json={"character_id": PLAYER, "mob_character_id": NPC})
        assert r.status_code == 400
        assert r.json()["detail"] == main.NPC_NOT_A_MOB_MESSAGE
        consume.assert_not_called()

    @pytest.mark.asyncio
    async def test_validator_accepts_a_real_mob_and_keeps_dialogue_mode_open(self):
        with patch("main._ensure_npc_available", new_callable=AsyncMock):
            await main._validate_location_mob(self._db("mob"), NPC, LOCATION, require_mob=True)
            # the dialogue-battle path (require_mob off) may still fight the NPC itself
            await main._validate_location_mob(self._db("merchant"), NPC, LOCATION)


# ===========================================================================
# POST /battles/pvp/invite — the duel gate
# ===========================================================================

class TestDuelInviteGate:
    def _post(self, gate, battle_type="pvp_training", level=5):
        chars = _chars()
        chars[PLAYER]["level"] = level
        chars[OTHER_PLAYER]["level"] = level
        d = _DB(chars)
        with patch("main._consume_action_gate", new_callable=AsyncMock, return_value=gate) as consume, \
                patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
                patch("main.publish_notification", new_callable=AsyncMock):
            r = _client(d.db, USER).post("/battles/pvp/invite", json={
                "initiator_character_id": PLAYER, "target_character_id": OTHER_PLAYER,
                "battle_type": battle_type,
            })
        return r, consume, d

    def test_without_gate_403_nothing_inserted(self):
        r, consume, d = self._post(gate=False)
        assert r.status_code == 403
        assert r.json()["detail"] == "Нужен пост с действием «Вызов на бой» с этим персонажем"
        consume.assert_awaited_once_with(PLAYER, LOCATION, "duel", OTHER_PLAYER)
        d.db.add.assert_not_called()

    def test_death_duel_also_needs_the_gate(self):
        r, consume, d = self._post(gate=False, battle_type="pvp_death", level=30)
        assert r.status_code == 403
        consume.assert_awaited_once_with(PLAYER, LOCATION, "duel", OTHER_PLAYER)
        d.db.add.assert_not_called()

    def test_validation_errors_do_not_spend_the_gate(self):
        """pvp_death below level 30 fails before the gate is touched."""
        r, consume, _ = self._post(gate=True, battle_type="pvp_death", level=5)
        assert r.status_code == 400
        consume.assert_not_called()

    def test_with_gate_invitation_is_created(self):
        def _add(obj):
            obj.id = 321
            obj.status = SimpleNamespace(value="pending")
            obj.expires_at = main.datetime.utcnow()

        chars = _chars()
        d = _DB(chars)
        d.db.add = MagicMock(side_effect=_add)
        with patch("main._consume_action_gate", new_callable=AsyncMock, return_value=True) as consume, \
                patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
                patch("main.publish_notification", new_callable=AsyncMock):
            r = _client(d.db, USER).post("/battles/pvp/invite", json={
                "initiator_character_id": PLAYER, "target_character_id": OTHER_PLAYER,
                "battle_type": "pvp_training",
            })
        assert r.status_code == 201, r.text
        assert r.json()["invitation_id"] == 321
        consume.assert_awaited_once_with(PLAYER, LOCATION, "duel", OTHER_PLAYER)
        d.db.add.assert_called_once()


# ===========================================================================
# POST /battles/pvp/party/{id}/invite — lobby invite spends the leader's duel gate (Q4)
# ===========================================================================

class TestLobbyInviteGate:
    def _post(self, gate):
        party = SimpleNamespace(id=5, leader_character_id=PLAYER, location_id=LOCATION,
                                status=BattlePartyStatus.forming)
        d = _DB(_chars())
        with patch("main._get_party_for_leader", new=AsyncMock(return_value=party)), \
                patch("main._party_members", new=AsyncMock(return_value=[])), \
                patch("main._build_party_state", new=AsyncMock(return_value={
                    "id": 5, "leader_character_id": PLAYER, "location_id": LOCATION,
                    "battle_type": "pvp_training", "status": "forming",
                    "expires_at": "2026-12-16T12:00:00", "members": []})), \
                patch("main._consume_action_gate", new_callable=AsyncMock, return_value=gate) as consume, \
                patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
                patch("main.publish_notification", new_callable=AsyncMock):
            r = _client(d.db, USER).post("/battles/pvp/party/5/invite",
                                         json={"character_id": OTHER_PLAYER, "team": 1})
        return r, consume, d

    def test_without_gate_403(self):
        r, consume, d = self._post(gate=False)
        assert r.status_code == 403
        assert r.json()["detail"] == "Нужен пост с действием «Вызов на бой» с этим персонажем"
        consume.assert_awaited_once_with(PLAYER, LOCATION, "duel", OTHER_PLAYER)
        d.db.add.assert_not_called()

    def test_with_gate_member_added(self):
        r, consume, d = self._post(gate=True)
        assert r.status_code == 200, r.text
        consume.assert_awaited_once_with(PLAYER, LOCATION, "duel", OTHER_PLAYER)
        d.db.add.assert_called_once()


# ===========================================================================
# POST /battles/pvp/forced-request — pvp gate
# ===========================================================================

class TestForcedRequestGate:
    def test_without_gate_403_with_new_message(self):
        with patch("main._consume_action_gate", new_callable=AsyncMock, return_value=False) as consume, \
                patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock):
            r = _client(_DB(_chars()).db, USER).post("/battles/pvp/forced-request", json={
                "attacker_character_id": PLAYER, "victim_character_id": OTHER_PLAYER})
        assert r.status_code == 403
        assert r.json()["detail"] == "Нужен пост с действием «Нападение на игрока» с этим персонажем"
        consume.assert_awaited_once_with(PLAYER, LOCATION, "pvp", OTHER_PLAYER)


# ===========================================================================
# POST /battles/ — admin only
# ===========================================================================

class TestDirectCreateIsAdminOnly:
    PAYLOAD = {"players": [{"character_id": PLAYER, "team": 0}, {"character_id": NPC, "team": 1}],
               "battle_type": "pvp_attack"}

    def test_player_gets_403_before_any_db_work(self):
        d = _DB(_chars())
        r = _client(d.db, USER).post("/battles/", json=self.PAYLOAD)
        assert r.status_code == 403
        assert r.json()["detail"] == "Недостаточно прав"
        d.db.execute.assert_not_called()

    def test_admin_still_creates(self):
        d = _DB(_chars())

        async def _exec(query, params=None):
            q = str(query)
            if "SELECT user_id FROM characters" in q:
                return _res((ADMIN.id,))
            if "SELECT current_location_id FROM characters" in q:
                return _res((LOCATION,))
            return _res(None)

        d.db.execute = AsyncMock(side_effect=_exec)
        with patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
                patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
                patch("main._ensure_npc_available", new_callable=AsyncMock), \
                patch("main._assemble_battle", new_callable=AsyncMock, return_value=_assembled()):
            r = _client(d.db, ADMIN).post("/battles/", json=self.PAYLOAD)
        assert r.status_code == 201, r.text


# ===========================================================================
# _consume_action_gate fails closed
# ===========================================================================

class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class _Client:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        if self.exc:
            raise self.exc
        return self.resp


class TestConsumeFailsClosed:
    @pytest.mark.asyncio
    async def test_consumed_true(self):
        c = _Client(_Resp(200, {"consumed": True}))
        with patch("main.httpx.AsyncClient", return_value=c):
            assert await main._consume_action_gate(PLAYER, LOCATION, "duel", OTHER_PLAYER) is True
        url, body, headers = c.calls[0]
        assert url.endswith("/locations/internal/action-gate/consume")
        assert body == {"character_id": PLAYER, "location_id": LOCATION,
                        "action_type": "duel", "target_ref": OTHER_PLAYER}
        assert "X-Internal-Token" in headers

    @pytest.mark.asyncio
    @pytest.mark.parametrize("client", [
        _Client(_Resp(200, {"consumed": False})),
        _Client(_Resp(500, {})),
        _Client(_Resp(401, {})),
        _Client(exc=RuntimeError("down")),
    ], ids=["not-consumed", "5xx", "401", "transport"])
    async def test_anything_else_is_false(self, client):
        with patch("main.httpx.AsyncClient", return_value=client):
            assert await main._consume_action_gate(PLAYER, LOCATION, "npc_attack", NPC) is False
