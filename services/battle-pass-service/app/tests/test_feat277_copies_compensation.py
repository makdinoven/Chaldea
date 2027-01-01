"""FEAT-277: a battle-pass item reward is gated by «Тираж»; at the limit the player gets marks instead
(price × COPIES_COMPENSATION_MULTIPLIER × quantity), keyed so a retried claim never pays twice."""
from unittest.mock import AsyncMock

import httpx
import pytest

import crud


class _Resp:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self._body = body if body is not None else {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(str(self.status_code), request=None, response=None)


def _patch_client(monkeypatch, resp):
    calls = []

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            calls.append((url, kwargs))
            return resp

    monkeypatch.setattr(crud.httpx, "AsyncClient", _Client)
    return calls


def _exhausted(price=150):
    return _Resp(409, {"detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted",
                       "item_id": 42, "item_name": "Меч", "price": price, "max_copies": 1,
                       "copies_in_world": 1, "requested": 1})


@pytest.mark.asyncio
async def test_grant_asks_for_the_gate(monkeypatch):
    calls = _patch_client(monkeypatch, _Resp(200))
    gold = AsyncMock()
    monkeypatch.setattr(crud, "_deliver_gold_xp", gold)
    await crud._deliver_item(7, 42, 1)
    assert calls[0][1]["json"]["check_copies"] is True
    gold.assert_not_awaited()


@pytest.mark.asyncio
async def test_exhausted_pays_double_price_per_copy(monkeypatch):
    _patch_client(monkeypatch, _exhausted(price=150))
    gold = AsyncMock()
    monkeypatch.setattr(crud, "_deliver_gold_xp", gold)
    await crud._deliver_item(7, 42, 3, compensation_key="battle_pass_reward:u:1:l:2:free")
    gold.assert_awaited_once_with(7, xp=0, gold=150 * crud.COPIES_COMPENSATION_MULTIPLIER * 3,
                                  idempotency_key="copies:battle_pass_reward:u:1:l:2:free")


@pytest.mark.asyncio
async def test_operation_key_wins_over_the_claim_key(monkeypatch):
    _patch_client(monkeypatch, _exhausted())
    gold = AsyncMock()
    monkeypatch.setattr(crud, "_deliver_gold_xp", gold)
    await crud._deliver_item(7, 42, 1, operation_key="bp:op:1", compensation_key="other")
    assert gold.await_args.kwargs["idempotency_key"] == "copies:bp:op:1"


@pytest.mark.asyncio
async def test_free_item_pays_nothing(monkeypatch):
    _patch_client(monkeypatch, _exhausted(price=0))
    gold = AsyncMock()
    monkeypatch.setattr(crud, "_deliver_gold_xp", gold)
    await crud._deliver_item(7, 42, 1)
    gold.assert_not_awaited()


@pytest.mark.asyncio
async def test_other_409_still_raises(monkeypatch):
    _patch_client(monkeypatch, _Resp(409, {"detail": "занято"}))
    gold = AsyncMock()
    monkeypatch.setattr(crud, "_deliver_gold_xp", gold)
    with pytest.raises(httpx.HTTPStatusError):
        await crud._deliver_item(7, 42, 1)
    gold.assert_not_awaited()


def test_multiplier_is_two():
    assert crud.COPIES_COMPENSATION_MULTIPLIER == 2
