"""FEAT-277: a limited item at its «Тираж» does not drop in a dungeon (chest / room loot), is not sold by the
dungeon merchant (409, nothing charged), and `claim_item_copies` reads inventory-service's 409 strictly —
any other failure is fail-open (loot is never lost to an outage)."""
import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import select

import gameplay
import http_clients
from models import DungeonSessionInventory
from dungeon_harness import (  # noqa: F401
    build_dungeon, enter_solo, fake_redis, world,
)


async def _inventory(db, sid):
    db.expire_all()
    rows = (await db.execute(select(DungeonSessionInventory).where(
        DungeonSessionInventory.session_id == sid))).scalars().all()
    return sorted((r.item_id, r.quantity) for r in rows)


async def test_chest_claims_every_new_copy(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    st = await enter_solo(db_session, d)
    await gameplay.move_to_room(db_session, st.session_id, 10, cors["c4"].id)
    await gameplay.interact_with_room(db_session, st.session_id, 10, "open_chest")
    assert (10, 5) in world.copy_claims
    assert await _inventory(db_session, st.session_id) == [(10, 5)]


async def test_exhausted_chest_item_does_not_drop(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    st = await enter_solo(db_session, d)
    world.copies_exhausted.add(10)
    await gameplay.move_to_room(db_session, st.session_id, 10, cors["c4"].id)
    out = await gameplay.interact_with_room(db_session, st.session_id, 10, "open_chest")
    assert not any(i["item_id"] == 10 for i in (out.loot_gained or []))
    assert await _inventory(db_session, st.session_id) == []


async def test_exhausted_merchant_item_is_not_sold(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    await gameplay.move_to_room(db_session, sid, 10, cors["c8"].id)
    world.gold[10] = 100
    world.copies_exhausted.add(33)
    with pytest.raises(HTTPException) as exc:
        await gameplay.interact_with_room(db_session, sid, 10, "merchant_buy", item_id=33)
    assert exc.value.status_code == 409
    assert exc.value.detail == gameplay.MSG_COPIES_EXHAUSTED
    assert world.gold[10] == 100, "nothing charged"
    assert await _inventory(db_session, sid) == []
    # the stock is untouched: once a copy frees up, the item is still for sale
    world.copies_exhausted.discard(33)
    await gameplay.interact_with_room(db_session, sid, 10, "merchant_buy", item_id=33)
    assert await _inventory(db_session, sid) == [(33, 1)]


async def test_distribution_is_a_move_not_a_new_copy(db_session, world):
    """Handing the group loot out moves copies already counted — no claim, no refusal."""
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    r = await gameplay.move_to_room(db_session, sid, 10, cors["c1"].id)
    await gameplay.process_battle_callback(db_session, sid, r.room_event["battle_id"], 1, [], False)
    r = await gameplay.move_to_room(db_session, sid, 10, cors["c2"].id)
    await gameplay.process_battle_callback(db_session, sid, r.room_event["battle_id"], 1, [], False)
    await gameplay.interact_with_room(db_session, sid, 10, "open_chest")
    assert (77, 2) in world.copy_claims
    world.copies_exhausted.add(77)
    claims_before = list(world.copy_claims)
    await gameplay.distribute_loot(db_session, sid, 10, [{"item_id": 77, "quantity": 2, "to_character_id": 10}])
    assert world.copy_claims == claims_before
    assert world.given_as_loot == [(10, 77, 2, True)]


# ── http_clients.claim_item_copies ────────────────────────────────────────────────────────────────────────────


class _Resp:
    def __init__(self, status_code, body=None, bad_json=False):
        self.status_code = status_code
        self._body = body
        self._bad = bad_json

    def json(self):
        if self._bad:
            raise ValueError("not json")
        return self._body


def _client_returning(monkeypatch, resp=None, exc=None):
    calls = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append((url, json, headers))
            if exc is not None:
                raise exc
            return resp

    monkeypatch.setattr(http_clients, "_client", lambda: _Client())
    return calls


@pytest.mark.asyncio
async def test_claim_ok(monkeypatch):
    calls = _client_returning(monkeypatch, _Resp(200, {"limited": True}))
    assert await http_clients.claim_item_copies(42, 3) is True
    url, body, headers = calls[0]
    assert url.endswith("/inventory/internal/items/42/claim-copies")
    assert body == {"quantity": 3}
    assert "X-Internal-Token" in headers


@pytest.mark.asyncio
async def test_claim_exhausted(monkeypatch):
    _client_returning(monkeypatch, _Resp(409, {"code": "copies_exhausted"}))
    assert await http_clients.claim_item_copies(42, 1) is False


@pytest.mark.asyncio
@pytest.mark.parametrize("resp", [_Resp(409, {"detail": "другое"}), _Resp(409, bad_json=True), _Resp(500, {}),
                                  _Resp(404, {})])
async def test_claim_other_failures_are_fail_open(monkeypatch, resp):
    _client_returning(monkeypatch, resp)
    assert await http_clients.claim_item_copies(42, 1) is True


@pytest.mark.asyncio
async def test_claim_network_error_is_fail_open(monkeypatch):
    _client_returning(monkeypatch, exc=httpx.ConnectError("down"))
    assert await http_clients.claim_item_copies(42, 1) is True
