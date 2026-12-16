"""FEAT-239: two characters of one account never fight each other nor team up.

Reuses the test_gated_interactions.py harness (mocked DB / gates). The account keys are faked per test by
patching ``account_links.account_keys`` (every other helper reads them through it), so the refusals can be
driven without a real ``characters`` table; ``account_keys`` itself is checked against a fake session.

NOTE (collection order): importing ``test_gated_interactions`` replaces ``motor``/``aioredis``/``tasks``/... in
``sys.modules`` with MagicMocks. If that happens before test_battle_fixes / test_join_requests /
test_pvp_* / test_redis_state are imported, 28 of their tests fail. This file must therefore sort AFTER
``test_redis_state.py`` — do not rename it to an earlier name (see docs/ISSUES.md).
"""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.test_gated_interactions import (  # noqa: F401  (also boots the app with the mocked modules)
    LOCATION, OTHER_PLAYER, PLAYER, USER, ADMIN, _DB, _chars, _client, _clean, _res,
)
import account_links  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
from models import BattlePartyStatus, PartyMemberStatus  # noqa: E402

FIGHT = "Нельзя сражаться со своим персонажем"
JOIN_SAME_TEAM = "Нельзя вступить в бой, где участвует ваш персонаж"
LOBBY = "Нельзя быть в одном отряде со своим персонажем"


def _keys(mapping):
    """Fake ``account_keys``: {character_id: key}; unknown -> None (NPC)."""
    async def fake(_db, ids):
        return {int(i): mapping.get(int(i)) for i in ids or [] if i is not None}
    return patch.object(account_links, "account_keys", new=fake)


# --------------------------------------------------------------------------------------------- helper

def test_account_key_pure():
    assert account_links.account_key(5, 0) == 5
    assert account_links.account_key(5, 1) is None
    assert account_links.account_key(None, 0) is None


@pytest.mark.asyncio
async def test_account_keys_reads_one_query():
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(fetchall=MagicMock(return_value=[(1, 10, 0), (2, 10, 1)])))
    keys = await account_links.account_keys(db, [1, 2, 3, None])
    assert keys == {1: 10, 2: None, 3: None}
    assert db.execute.await_count == 1
    assert await account_links.account_keys(db, []) == {}


@pytest.mark.asyncio
async def test_share_and_drop_conflicting():
    with _keys({1: 10, 2: 10, 3: 20, 4: 20}):
        assert await account_links.characters_share_account(None, 1, 2)
        assert not await account_links.characters_share_account(None, 1, 1)
        assert not await account_links.characters_share_account(None, 1, 3)
        assert not await account_links.characters_share_account(None, 1, 900)  # NPC
        assert await account_links.same_account_character_ids(None, 3, [1, 2, 4, 900]) == {4}
        assert await account_links.drop_conflicting(None, [2, 3, 900, 4], [1]) == [3, 900]


# --------------------------------------------------------------------------------------------- create_battle

@pytest.mark.asyncio
async def test_create_battle_refuses_one_account_on_two_teams():
    db = MagicMock()
    db.add = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    with _keys({1: 10, 2: 10}):
        with pytest.raises(crud.SameAccountConflict) as exc:
            await crud.create_battle(db, [1, 2], [0, 1])
    assert (exc.value.status_code, exc.value.detail) == (409, FIGHT)
    db.add.assert_not_called()


@pytest.mark.asyncio
async def test_create_battle_allows_same_team_and_npcs():
    db = MagicMock()
    db.add = lambda obj: setattr(obj, "id", 7)
    db.add_all = MagicMock()
    db.flush = AsyncMock()
    db.commit = AsyncMock()
    with _keys({1: 10, 2: 10, 3: 20}):  # 900/901 = NPCs (no key)
        await crud.create_battle(db, [1, 2, 900], [0, 0, 1])   # alts together vs a mob (server-forced raids)
        await crud.create_battle(db, [1, 3, 900, 901], [0, 1, 1, 0])  # other accounts / NPCs on both sides
    assert db.commit.await_count == 2


# --------------------------------------------------------------------------------------------- duel invite / accept

def _duel_invite(keys):
    d = _DB(_chars())
    with _keys(keys), \
            patch("main._consume_action_gate", new_callable=AsyncMock, return_value=False) as consume, \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
            patch("main.publish_notification", new_callable=AsyncMock):
        r = _client(d.db, USER).post("/battles/pvp/invite", json={
            "initiator_character_id": PLAYER, "target_character_id": OTHER_PLAYER, "battle_type": "pvp_training"})
    return r, consume, d


def test_duel_invite_own_alt_refused_before_gate():
    r, consume, d = _duel_invite({PLAYER: 10, OTHER_PLAYER: 10})
    assert r.status_code == 403
    assert r.json()["detail"] == FIGHT
    consume.assert_not_called()
    d.db.add.assert_not_called()


def test_duel_invite_other_account_reaches_the_gate():
    r, consume, _d = _duel_invite({PLAYER: 10, OTHER_PLAYER: 20})
    assert r.json()["detail"] != FIGHT  # refused only by the (closed) gate stub
    consume.assert_awaited_once()


def test_duel_accept_of_a_legacy_invitation_is_cancelled():
    d = _DB(_chars())
    base_exec = d.db.execute.side_effect
    future = main.datetime.utcnow() + main.timedelta(hours=1)

    async def _exec(query, params=None):
        q = str(query)
        if "SELECT * FROM pvp_invitations" in q:
            return _res((9, PLAYER, OTHER_PLAYER, LOCATION, "pvp_training", "pending", None, future))
        return await base_exec(query, params)

    d.db.execute = AsyncMock(side_effect=_exec)
    other_user = SimpleNamespace(id=20, username="b", role="user", permissions=[])
    with _keys({PLAYER: 20, OTHER_PLAYER: 20}), \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
            patch("main.create_battle", new_callable=AsyncMock) as create:
        r = _client(d.db, other_user).post("/battles/pvp/invite/9/respond", json={"action": "accept"})
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == FIGHT
    create.assert_not_called()
    sqls = [str(c.args[0]) for c in d.db.execute.await_args_list]
    assert any("status = 'cancelled'" in s for s in sqls)


@pytest.mark.asyncio
async def test_pvp_rosters_skip_squadmates_of_the_other_side():
    rosters = {PLAYER: [PLAYER, 3, 4], OTHER_PLAYER: [OTHER_PLAYER, 5, 6]}
    with _keys({PLAYER: 10, 3: 20, 4: 40, OTHER_PLAYER: 20, 5: 10, 6: 60}), \
            patch("main._pvp_side_roster", new=AsyncMock(side_effect=lambda db, c, loc: rosters[c])):
        team0, team1 = await main._pvp_rosters(None, PLAYER, LOCATION, OTHER_PLAYER, LOCATION)
    # team 1: squadmate 5 shares the account of the leader PLAYER -> skipped;
    # team 0: squadmate 3 shares the account of OTHER_PLAYER -> skipped; leaders are never dropped.
    assert team1 == [OTHER_PLAYER, 6]
    assert team0 == [PLAYER, 4]


# --------------------------------------------------------------------------------------------- forced attack

def test_forced_request_own_alt_refused_before_gate():
    with _keys({PLAYER: 10, OTHER_PLAYER: 10}), \
            patch("main._consume_pvp_gate", new_callable=AsyncMock, return_value=True) as consume, \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._ensure_not_activity_locked", new_callable=AsyncMock):
        r = _client(_DB(_chars()).db, USER).post("/battles/pvp/forced-request", json={
            "attacker_character_id": PLAYER, "victim_character_id": OTHER_PLAYER})
    assert r.status_code == 403
    assert r.json()["detail"] == FIGHT
    consume.assert_not_called()


def test_admin_approval_rejects_a_same_account_request():
    req = {"attacker_character_id": PLAYER, "victim_character_id": OTHER_PLAYER, "location_id": LOCATION,
           "battle_type": "pvp_death"}
    with _keys({PLAYER: 10, OTHER_PLAYER: 10}), \
            patch("main._pvp_req_get", new=AsyncMock(return_value=req)), \
            patch("main._pvp_req_delete", new_callable=AsyncMock) as delete, \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._is_activity_locked", new=AsyncMock(return_value=False)), \
            patch("main._assemble_battle", new_callable=AsyncMock) as assemble:
        r = _client(_DB(_chars()).db, ADMIN).post("/battles/admin/pvp-requests/3/approve")
    assert r.status_code == 409
    assert r.json()["detail"] == FIGHT
    delete.assert_awaited_once_with(3)
    assemble.assert_not_called()


# --------------------------------------------------------------------------------------------- lobby

def _lobby_invite(keys, members, team=1):
    party = SimpleNamespace(id=5, leader_character_id=PLAYER, location_id=LOCATION,
                            status=BattlePartyStatus.forming)
    d = _DB(_chars())
    with _keys(keys), \
            patch("main._get_party_for_leader", new=AsyncMock(return_value=party)), \
            patch("main._party_members", new=AsyncMock(return_value=members)), \
            patch("main._build_party_state", new=AsyncMock(return_value={
                "id": 5, "leader_character_id": PLAYER, "location_id": LOCATION, "battle_type": "pvp_training",
                "status": "forming", "expires_at": "2026-12-16T12:00:00", "members": []})), \
            patch("main._consume_action_gate", new_callable=AsyncMock, return_value=True) as consume, \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
            patch("main.publish_notification", new_callable=AsyncMock):
        r = _client(d.db, USER).post("/battles/pvp/party/5/invite", json={"character_id": OTHER_PLAYER, "team": team})
    return r, consume


def _member(cid, team, status=PartyMemberStatus.accepted):
    return SimpleNamespace(character_id=cid, team=team, status=status, is_leader=cid == PLAYER, user_id=cid * 10)


def test_lobby_invite_own_alt_on_other_team_is_a_fight():
    r, consume = _lobby_invite({PLAYER: 10, OTHER_PLAYER: 10}, [_member(PLAYER, 0)], team=1)
    assert r.status_code == 403
    assert r.json()["detail"] == FIGHT
    consume.assert_not_called()


def test_lobby_invite_own_alt_on_same_team_is_a_squad():
    r, consume = _lobby_invite({PLAYER: 10, OTHER_PLAYER: 10}, [_member(PLAYER, 0)], team=0)
    assert r.status_code == 403
    assert r.json()["detail"] == LOBBY
    consume.assert_not_called()


def test_lobby_invite_ignores_declined_and_other_accounts():
    members = [_member(PLAYER, 0), _member(3, 1, PartyMemberStatus.declined)]
    r, consume = _lobby_invite({PLAYER: 10, OTHER_PLAYER: 20, 3: 20}, members)
    assert r.status_code == 200, r.text
    consume.assert_awaited_once()


# --------------------------------------------------------------------------------------------- join request

@pytest.mark.asyncio
async def test_join_conflict_team_and_message():
    db = MagicMock()
    db.execute = AsyncMock(return_value=MagicMock(fetchall=MagicMock(return_value=[(1, 0), (2, 1), (900, 1)])))
    with _keys({1: 10, 2: 20, 3: 10}):
        assert await main._same_account_participant_team(db, 55, 3) == 0
        assert await main._same_account_participant_team(db, 55, 4) is None
    assert main._join_conflict_message(0, 0) == JOIN_SAME_TEAM
    assert main._join_conflict_message(0, 1) == FIGHT


# --------------------------------------------------------------------------------------------- caravan raid / boarding

def _raid(keys, escorts, monkeypatch):
    import auth_http
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", "tok")
    d = _DB(_chars())
    base_exec = d.db.execute.side_effect

    async def _exec(query, params=None):
        if "SELECT current_location_id FROM characters" in str(query):
            return _res((LOCATION,))
        return await base_exec(query, params)

    d.db.execute = AsyncMock(side_effect=_exec)
    body = {"caravan_id": 3, "caravan_raid_id": 4, "leader_character_id": PLAYER, "location_id": LOCATION,
            "guard_character_ids": [900], "escort_character_ids": escorts, "group": False}
    with _keys(keys), \
            patch("main.get_active_battle_for_character", new=AsyncMock(return_value=None)), \
            patch("main._ensure_not_activity_locked", new_callable=AsyncMock), \
            patch("main._ensure_caravan_guards", new_callable=AsyncMock), \
            patch("main._escort_available", new=AsyncMock(return_value=True)), \
            patch("main._consume_action_gate", new_callable=AsyncMock, return_value=True) as consume, \
            patch("main._assemble_battle", new_callable=AsyncMock, return_value=(
                SimpleNamespace(id=1), [SimpleNamespace(id=1)], 1, main.utc_now())):
        r = _client(d.db, USER).post("/battles/internal/caravan-raid", json=body,
                                     headers={"X-Internal-Token": "tok"})
    return r, consume


def test_caravan_raid_leader_vs_own_escort_refused_before_gate(monkeypatch):
    r, consume = _raid({PLAYER: 10, OTHER_PLAYER: 10}, [OTHER_PLAYER], monkeypatch)
    assert r.status_code == 409
    assert r.json()["detail"] == FIGHT
    consume.assert_not_called()


def test_caravan_raid_against_other_accounts_escort_goes_on(monkeypatch):
    r, consume = _raid({PLAYER: 10, OTHER_PLAYER: 20}, [OTHER_PLAYER], monkeypatch)
    assert r.status_code == 201, r.text
    consume.assert_awaited_once()
