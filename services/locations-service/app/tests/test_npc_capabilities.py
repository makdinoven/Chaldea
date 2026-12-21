"""FEAT-246 Q2 — what an NPC offers a character (``npc_capabilities``) and the two new player endpoints.

* builder: ``chat`` always first; ``quests`` from any of the three sources (dialogue quest ids, turn-ins, the
  NPC's quest cards — any status, the modal's rule); ``trade`` from the public shop; one role purpose per
  ``ROLE_PURPOSES`` role; ``quartermaster`` only for probe ``open`` (``silent`` → state only); full order;
  ``ai_replies`` = key set AND switch on AND fuse not tripped AND the NPC's own toggle; 404 for a missing / non-NPC id;
* quartermaster probe: no token → no HTTP; the caller's ``Authorization`` is forwarded; non-200 / error / unknown
  state → None;
* ``GET /locations/npcs/{npc_id}/capabilities``: 401 / 403 stranger / 404 unknown character / 404 unknown NPC,
  owner + staff 200, the token is forwarded, no side effects (no ``_refresh_quests``, no ``talk_to`` progress,
  no writes);
* ``GET /locations/{location_id}/posts/last-id``: public, null on an empty location, per-location max.
"""

import os
import sqlite3
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402  (FEAT-250: the movement table)
import npc_ai_state  # noqa: E402
import npc_capabilities  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from config import settings  # noqa: E402
from database import get_db  # noqa: E402
from npc_ai_helpers import (  # noqa: E402
    BANKER, CHAR, LOC_A, LOC_B, MINOR, NPC, NPC_OFF, USER, USER2, add_post, build_db, execute, session_factory,
)
from npc_purposes import NPC_PURPOSES, ROLE_PURPOSES  # noqa: E402

OWNER = UserRead(id=USER, username="o", role="user", permissions=[])
STRANGER = UserRead(id=USER2, username="s", role="user", permissions=[])
STAFF = UserRead(id=1, username="a", role="admin", permissions=["characters:read"])


@pytest.fixture()
def env(tmp_path, monkeypatch):
    path = build_db(tmp_path / "caps.db")
    st = SimpleNamespace(path=path, F=session_factory(path),
                         dialogue=AsyncMock(return_value=None), dq=AsyncMock(return_value=[]),
                         turnins=AsyncMock(return_value=[]), cards=AsyncMock(return_value=[]),
                         shop=AsyncMock(return_value=[]), probe=AsyncMock(return_value=None))
    monkeypatch.setattr(crud, "get_active_dialogue_for_npc", st.dialogue)
    monkeypatch.setattr(crud, "get_dialogue_quest_ids", st.dq)
    monkeypatch.setattr(crud, "get_npc_turn_in_offers", st.turnins)
    monkeypatch.setattr(crud, "get_available_quests_for_npc", st.cards)
    monkeypatch.setattr(crud, "get_npc_shop_items_player", st.shop)
    monkeypatch.setattr(npc_capabilities, "probe_quartermaster", st.probe)
    return st


async def _build(st, npc_id=NPC, character_id=CHAR, authorization=None):
    async with st.F() as s:
        return await npc_capabilities.build(s, npc_id, character_id, authorization)


async def _set_role(st, npc_id, role):
    await execute(st.F, "UPDATE characters SET npc_role = :r WHERE id = :n", {"r": role, "n": npc_id})


# ------------------------------------------------------------------------------------------------ builder

class TestBuilder:

    @pytest.mark.asyncio
    async def test_plain_npc_offers_only_chat(self, env):
        caps = await _build(env)
        assert caps.purposes == ["chat"] and caps.has_dialogue is False and caps.quartermaster_state is None
        assert caps.purpose_options() == [{"key": "chat", "label": "Просто поговорить"}]
        assert caps.actions("chat") == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("role, purpose", sorted(ROLE_PURPOSES.items()))
    async def test_role_purposes(self, env, role, purpose):
        await _set_role(env, NPC, role)
        caps = await _build(env)
        assert caps.purposes == ["chat", purpose]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("role", ["merchant", "guard", "bandit", "quartermaster", "mob", None])
    async def test_roles_without_purpose(self, env, role):
        await _set_role(env, NPC, role)
        assert (await _build(env)).purposes == ["chat"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("source", ["dq", "turnins", "cards"])
    async def test_quests_from_any_source(self, env, source):
        getattr(env, source).return_value = [{"id": 1, "player_status": "completed"}] if source == "cards" else [7]
        assert (await _build(env)).purposes == ["chat", "quests"]

    @pytest.mark.asyncio
    async def test_trade_from_shop_and_dialogue_flag(self, env):
        env.shop.return_value = [{"item_id": 3}]
        env.dialogue.return_value = {"id": 1, "npc_text": "Здравствуй"}
        caps = await _build(env)
        assert caps.purposes == ["chat", "trade"] and caps.has_dialogue is True

    @pytest.mark.asyncio
    async def test_full_order_and_actions(self, env):
        env.cards.return_value = [{"id": 1}]
        env.shop.return_value = [{"item_id": 3}]
        env.probe.return_value = "open"
        caps = await _build(env, npc_id=BANKER, authorization="Bearer t")
        assert caps.purposes == ["chat", "quests", "trade", "bank", "quartermaster"]
        assert caps.quartermaster_state == "open"
        assert [p["label"] for p in caps.purpose_options()] == [NPC_PURPOSES[k] for k in caps.purposes]
        assert [a["key"] for a in caps.actions("bank")] == ["bank", "quests", "trade", "quartermaster"]
        assert [a["key"] for a in caps.actions("chat")] == ["quests", "trade", "bank", "quartermaster"]
        assert [a["key"] for a in caps.actions("auction")] == ["quests", "trade", "bank", "quartermaster"]
        env.probe.assert_awaited_once_with(BANKER, CHAR, "Bearer t")

    def test_an_offered_quest_replaces_the_quests_button(self):
        """FEAT-257: a reply that offers a quest shows its card, not the whole list."""
        caps = npc_capabilities.NpcCapabilities.__new__(npc_capabilities.NpcCapabilities)
        object.__setattr__(caps, "purposes", ["chat", "quests", "trade"])
        assert [a["key"] for a in caps.actions("quests")] == ["quests", "trade"]
        assert [a["key"] for a in caps.actions("quests", offered=True)] == ["trade"]

    @pytest.mark.asyncio
    async def test_quartermaster_silent_is_state_only(self, env):
        env.probe.return_value = "silent"
        caps = await _build(env)
        assert caps.purposes == ["chat"] and caps.quartermaster_state == "silent"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("npc_id", [424242, CHAR])
    async def test_404_missing_or_not_npc(self, env, npc_id):
        with pytest.raises(HTTPException) as e:
            await _build(env, npc_id=npc_id)
        assert (e.value.status_code, e.value.detail) == (404, "Житель не найден")

    @pytest.mark.asyncio
    async def test_ai_replies_flag(self, env, monkeypatch):
        assert (await _build(env)).ai_replies is False                 # conftest: key empty
        monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key-not-real")
        assert (await _build(env)).ai_replies is True
        assert (await _build(env, npc_id=NPC_OFF)).ai_replies is False  # the NPC's own toggle
        await execute(env.F, "UPDATE npc_ai_settings SET enabled = 0")
        assert (await _build(env)).ai_replies is False                 # master switch
        await execute(env.F, "UPDATE npc_ai_settings SET enabled = 1")
        await execute(env.F, "INSERT INTO npc_ai_spend (month, usd, calls) VALUES (:m, 25.0, 1)",
                      {"m": npc_ai_state.current_month()})
        assert (await _build(env)).ai_replies is False                 # fuse
        await execute(env.F, "UPDATE npc_ai_settings SET monthly_limit_usd = 26")
        assert (await _build(env)).ai_replies is True

    @pytest.mark.asyncio
    async def test_builder_reads_only(self, env, monkeypatch):
        refresh, progress = AsyncMock(), AsyncMock()
        monkeypatch.setattr(main, "_refresh_quests", refresh)
        monkeypatch.setattr(main, "_auto_progress_quest", progress)
        env.cards.return_value = [{"id": 1}]
        await _build(env)
        refresh.assert_not_awaited()
        progress.assert_not_awaited()
        env.cards.assert_awaited_once()
        assert env.cards.await_args.args[1:] == (NPC, CHAR)


# ------------------------------------------------------------------------------------------------ probe

class _Client:
    def __init__(self, result):
        self.result, self.calls = result, []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url, params=None, headers=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


REAL_PROBE = npc_capabilities.probe_quartermaster


class TestProbe:

    @pytest.mark.asyncio
    async def test_no_token_no_http(self, monkeypatch):
        client = _Client(None)
        monkeypatch.setattr(npc_capabilities.httpx, "AsyncClient", lambda timeout=None: client)
        assert await REAL_PROBE(NPC, CHAR, None) is None and client.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("result, state", [
        (SimpleNamespace(status_code=200, json=lambda: {"state": "open"}), "open"),
        (SimpleNamespace(status_code=200, json=lambda: {"state": "silent"}), "silent"),
        (SimpleNamespace(status_code=200, json=lambda: {"state": "none"}), None),
        (SimpleNamespace(status_code=200, json=lambda: {"state": "hacked"}), None),
        (SimpleNamespace(status_code=200, json=lambda: None), None),
        (SimpleNamespace(status_code=403, json=lambda: {"state": "open"}), None),
        (ConnectionError("down"), None),
    ])
    async def test_states(self, monkeypatch, result, state):
        client = _Client(result)
        monkeypatch.setattr(npc_capabilities.httpx, "AsyncClient", lambda timeout=None: client)
        assert await REAL_PROBE(NPC, CHAR, "Bearer tok") == state
        call = client.calls[0]
        assert call["url"].endswith(f"/characters/factions/quartermaster/npc/{NPC}/probe")
        assert call["params"] == {"character_id": CHAR} and call["headers"] == {"Authorization": "Bearer tok"}


# ------------------------------------------------------------------------------------------------ endpoints

@pytest.fixture()
def api(env):
    state = SimpleNamespace(user=OWNER, env=env)

    async def _db():
        async with env.F() as s:
            yield s

    app = main.app
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user_via_http] = lambda: state.user
    state.client = TestClient(app)
    yield state
    app.dependency_overrides.clear()


def _caps_url(npc=NPC, character_id=CHAR):
    return f"/locations/npcs/{npc}/capabilities?character_id={character_id}"


class TestCapabilitiesEndpoint:

    def test_owner_gets_purposes(self, api, monkeypatch):
        monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key-not-real")
        api.env.shop.return_value = [{"item_id": 1}]
        r = api.client.get(_caps_url(), headers={"Authorization": "Bearer player-token"})
        assert r.status_code == 200, r.text
        assert r.json() == {"npc_id": NPC, "ai_replies": True,
                            "purposes": [{"key": "chat", "label": "Просто поговорить"},
                                         {"key": "trade", "label": "Торговля"}],
                            "has_dialogue": False, "quartermaster_state": None}
        api.env.probe.assert_awaited_once_with(NPC, CHAR, "Bearer player-token")

    def test_staff_allowed(self, api):
        api.user = STAFF
        assert api.client.get(_caps_url()).status_code == 200

    def test_stranger_403(self, api):
        api.user = STRANGER
        r = api.client.get(_caps_url())
        assert r.status_code == 403
        api.env.cards.assert_not_awaited()

    def test_unknown_character_404(self, api):
        assert api.client.get(_caps_url(character_id=424242)).status_code == 404

    def test_unknown_npc_404(self, api):
        r = api.client.get(_caps_url(npc=424242))
        assert r.status_code == 404 and r.json()["detail"] == "Житель не найден"

    @pytest.mark.parametrize("query", ["", "?character_id=0", "?character_id=abc"])
    def test_query_validation(self, api, query):
        assert api.client.get(f"/locations/npcs/{NPC}/capabilities{query}").status_code == 422

    def test_unauthenticated_401(self, api):
        main.app.dependency_overrides.pop(get_current_user_via_http)
        assert api.client.get(_caps_url()).status_code == 401

    def test_no_side_effects(self, api, monkeypatch):
        refresh, progress = AsyncMock(), AsyncMock()
        monkeypatch.setattr(main, "_refresh_quests", refresh)
        monkeypatch.setattr(main, "_auto_progress_quest", progress)
        api.env.cards.return_value = [{"id": 5, "player_status": "available"}]
        api.env.dialogue.return_value = {"id": 1}
        before = _counts(api.env.path)
        r = api.client.get(_caps_url())
        assert r.status_code == 200 and [p["key"] for p in r.json()["purposes"]] == ["chat", "quests"]
        assert r.json()["has_dialogue"] is True
        refresh.assert_not_awaited()
        progress.assert_not_awaited()
        assert _counts(api.env.path) == before


def _counts(path):
    with sqlite3.connect(path) as conn:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("posts", "action_gates", "npc_ai_replies", "npc_ai_spend", "npc_ai_memories",
                          "character_quests", "post_npc_purposes")}


class TestLastPostId:

    @pytest.mark.asyncio
    async def test_public_and_per_location(self, api):
        main.app.dependency_overrides.pop(get_current_user_via_http)   # public: no auth needed
        async with api.env.F() as s:   # FEAT-250: the endpoint also reads the movement feed
            await (await s.connection()).run_sync(models.LocationMovement.__table__.create)
            await s.commit()
        none = {"last_post_id": None, "last_movement_id": None}
        assert api.client.get(f"/locations/{LOC_A}/posts/last-id").json() == none
        a1 = await add_post(api.env.F, CHAR, LOC_A)
        b1 = await add_post(api.env.F, MINOR, LOC_B)
        a2 = await add_post(api.env.F, CHAR, LOC_A)
        assert a1 < b1 < a2
        assert api.client.get(f"/locations/{LOC_A}/posts/last-id").json() == {"last_post_id": a2, "last_movement_id": None}
        assert api.client.get(f"/locations/{LOC_B}/posts/last-id").json() == {"last_post_id": b1, "last_movement_id": None}
        assert api.client.get("/locations/424242/posts/last-id").json() == none
        assert api.client.get("/locations/abc/posts/last-id").status_code == 422
