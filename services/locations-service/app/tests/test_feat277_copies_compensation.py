"""FEAT-277: a quest reward / NPC gift of a limited item at its «Тираж» pays marks instead.

inventory-service refuses a gated grant with 409 `code: copies_exhausted` (+ item price). The reward grant is then
`compensated` (closed, counted as received): price × COPIES_COMPENSATION_MULTIPLIER × quantity to the character
(op `quest_reward`, key `copies:quest_reward:grant:<key>` — a retry never pays twice) and a personal notice
«Этот предмет уже разошёлся по миру — вместо него вы получили N». A failed payment keeps the grant retryable.
Issued props / stolen parcels (courier quests) are never gated. NPC shop: refused with 409 and the money back.
"""
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

import copies_limit
import crud
import econ_ledger
import main
import quest_courier

sys.path.insert(0, os.path.dirname(__file__))

from test_quest_rework_core import (  # noqa: F401  (db / event_loop are fixtures)
    CHAR, PELT, ORE, _Inventory, _complete, _quest, _run, _user, db, event_loop,
)
import schemas

PRICE = 75


class _LimitedInventory(_Inventory):
    """add: 409 «copies_exhausted» for `limited` item ids, 200 otherwise (or `other_409` for a foreign 409)."""

    def __init__(self, limited=(), other_409=()):
        super().__init__()
        self.limited, self.other_409 = set(limited), set(other_409)

    async def post(self, url, json=None, headers=None):
        resp = await super().post(url, json=json, headers=headers)
        if url.endswith("/items") and json:
            if json.get("item_id") in self.limited:
                resp.status_code = 409
                resp.json = MagicMock(return_value={
                    "detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted",
                    "item_id": json["item_id"], "item_name": "Реликвия", "price": PRICE, "max_copies": 1,
                    "copies_in_world": 1, "requested": json.get("quantity")})
            elif json.get("item_id") in self.other_409:
                resp.status_code = 409
                resp.json = MagicMock(return_value={"detail": "занято"})
        return resp


async def _grants(db):
    rows = (await db.execute(text(
        "SELECT item_id, status, last_error FROM quest_reward_grants ORDER BY id"))).fetchall()
    return [tuple(r) for r in rows]


def _money(pay=None):
    """pay_character / format_gold / notify stand-ins."""
    pay = pay or AsyncMock(return_value=0)
    notify = AsyncMock()
    return pay, notify, [
        patch.object(crud, "pay_character", pay),
        patch.object(crud, "format_gold", AsyncMock(side_effect=lambda _s, amount: f"{amount} марок")),
        patch.object(copies_limit, "notify", notify),
    ]


async def _complete_with(db, inv, pay=None):
    pay, notify, patches = _money(pay)
    for p in patches:
        p.start()
    try:
        result = await _complete(db, inv)
    finally:
        for p in reversed(patches):
            p.stop()
    return result, pay, notify


def _comp_calls(pay):
    return [c for c in pay.await_args_list if (c.kwargs.get("idempotency_key") or "").startswith("copies:")]


class TestQuestReward:

    async def test_reward_grant_asks_for_the_gate(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        inv = _LimitedInventory()
        await _complete_with(db, inv)
        (add,) = inv.adds()
        assert add["check_copies"] is True

    async def test_exhausted_reward_is_compensated_and_told(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)],
                     reward_items=[{"item_id": PELT, "quantity": 2}, {"item_id": ORE, "quantity": 1}])
        result, pay, notify = await _complete_with(db, _LimitedInventory(limited={PELT}))
        assert await _grants(db) == [(PELT, "compensated", None), (ORE, "granted", None)]
        assert result["pending_rewards"] == []
        (call,) = _comp_calls(pay)
        assert call.args[1] == CHAR and call.args[2] == PRICE * copies_limit.COPIES_COMPENSATION_MULTIPLIER * 2
        assert call.kwargs["op_type"] == "quest_reward"
        assert call.kwargs["idempotency_key"].startswith("copies:quest_reward:grant:")
        (note,) = [c.args[2] for c in notify.await_args_list]
        assert note == f"Этот предмет уже разошёлся по миру — вместо него вы получили {PRICE * 4} марок"

    async def test_failed_payment_stays_retryable_then_pays_once(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        broken = AsyncMock(side_effect=RuntimeError("ledger down"))
        await _complete_with(db, _LimitedInventory(limited={PELT}), pay=broken)
        assert await _grants(db) == [(PELT, "failed", "compensation: RuntimeError")]
        pay, notify, patches = _money()
        for p in patches:
            p.start()
        try:
            out = await _run(_LimitedInventory(limited={PELT}), lambda: main.retry_quest_rewards(
                body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        finally:
            for p in reversed(patches):
                p.stop()
        assert out["still_pending"] == [] and len(out["granted"]) == 1
        assert (await _grants(db))[0][:2] == (PELT, "compensated")
        assert len(_comp_calls(pay)) == 1

    async def test_foreign_409_is_an_ordinary_failure(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        _result, pay, notify = await _complete_with(db, _LimitedInventory(other_409={PELT}))
        assert await _grants(db) == [(PELT, "failed", "HTTP 409")]
        assert _comp_calls(pay) == [] and not notify.await_count

    async def test_compensated_grant_is_not_retried(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 1, 1, True)], reward_items=[{"item_id": PELT, "quantity": 1}])
        await _complete_with(db, _LimitedInventory(limited={PELT}))
        inv = _LimitedInventory()
        out = await _run(inv, lambda: main.retry_quest_rewards(
            body=schemas.RewardRetryRequest(character_id=CHAR), session=db, current_user=_user()))
        assert inv.adds() == [] and out["still_pending"] == []


class TestCourierGrants:

    async def _deliver(self, db, inv, kind):
        grant = {"grant_id": 1, "grant_key": "k1", "item_id": PELT, "quantity": 1, "kind": kind}
        await db.execute(text(
            "INSERT INTO quest_reward_grants (id, grant_key, character_id, character_quest_id, quest_id, item_id, "
            "quantity, status, attempts, kind) VALUES (1, 'k1', :c, 1, 1, :i, 1, 'pending', 0, :k)"),
            {"c": CHAR, "i": PELT, "k": kind})
        await db.commit()
        pay, notify, patches = _money()
        patches.append(patch.object(quest_courier.httpx, "AsyncClient", inv.factory()))
        for p in patches:
            p.start()
        try:
            granted = await quest_courier.deliver_grants(db, CHAR, [grant])
        finally:
            for p in reversed(patches):
                p.stop()
        return granted, pay

    async def test_issued_props_are_never_gated(self, db):
        inv = _LimitedInventory()
        await self._deliver(db, inv, quest_courier.KIND_ISSUE)
        (add,) = inv.adds()
        assert add["check_copies"] is False

    async def test_courier_reward_is_compensated(self, db):
        granted, pay = await self._deliver(db, _LimitedInventory(limited={PELT}), quest_courier.KIND_REWARD)
        assert granted == [1]
        assert (await _grants(db))[0][:2] == (PELT, "compensated")
        assert len(_comp_calls(pay)) == 1


class TestHelpers:

    def test_exhausted_info_reads_only_our_409(self):
        ours = MagicMock(status_code=409, json=MagicMock(return_value={"code": "copies_exhausted", "price": 5}))
        other = MagicMock(status_code=409, json=MagicMock(return_value={"detail": "x"}))
        broken = MagicMock(status_code=409, json=MagicMock(side_effect=ValueError))
        ok = MagicMock(status_code=200, json=MagicMock(return_value={"code": "copies_exhausted"}))
        assert copies_limit.exhausted_info(ours)["price"] == 5
        assert copies_limit.exhausted_info(other) is None
        assert copies_limit.exhausted_info(broken) is None
        assert copies_limit.exhausted_info(ok) is None

    @pytest.mark.parametrize("info,qty,expected", [
        ({"price": 40}, 3, 240), ({"price": 0}, 1, 0), ({"price": None}, 1, 0), ({"price": "abc"}, 1, 0),
        ({"price": -5}, 1, 0), ({"price": 10}, 0, 20),
    ])
    def test_amount(self, info, qty, expected):
        assert copies_limit.compensation_amount(info, qty) == expected

    def test_key_fits_the_ledger(self):
        assert len(copies_limit.compensation_key("x" * 300)) == copies_limit.IDEMPOTENCY_KEY_MAX

    async def test_free_item_pays_nothing(self):
        pay = AsyncMock()
        with patch.object(crud, "pay_character", pay):
            msg = await copies_limit.compensate(MagicMock(), CHAR, {"price": 0}, 1, op_type="quest_reward",
                                                location_id=None, idempotency_key="k")
        assert msg == copies_limit.MSG_NOTHING_INSTEAD
        pay.assert_not_awaited()

    async def test_replayed_key_is_swallowed(self):
        pay = AsyncMock(side_effect=econ_ledger.DuplicateOperation(1))
        with patch.object(crud, "pay_character", pay), \
                patch.object(crud, "format_gold", AsyncMock(return_value="20 марок")):
            msg = await copies_limit.compensate(MagicMock(), CHAR, {"price": 10}, 1, op_type="quest_reward",
                                                location_id=None, idempotency_key="k")
        assert msg.endswith("вместо него вы получили 20 марок")

    async def test_notify_never_raises(self):
        with patch("quest_notify._user_ids", AsyncMock(side_effect=RuntimeError("db"))):
            await copies_limit.notify(MagicMock(), CHAR, "x")


def _exhausted_resp(price=PRICE):
    return MagicMock(status_code=409, json=MagicMock(return_value={
        "detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted", "item_id": PELT,
        "item_name": "Реликвия", "price": price, "max_copies": 1, "copies_in_world": 1, "requested": 1}))


def _session():
    s = MagicMock()
    s.commit = AsyncMock()
    s.rollback = AsyncMock()
    return s


class TestDialogueGift:

    async def test_exhausted_gift_pays_marks_and_closes_the_claim(self):
        import econ_core
        post = AsyncMock(return_value=_exhausted_resp())
        pay = AsyncMock()
        finish = AsyncMock()
        with patch.object(main, "_internal_post", post), \
                patch.object(crud, "take_gift_claim", AsyncMock(return_value=(7, "pending"))), \
                patch.object(crud, "get_character_location", AsyncMock(return_value=55)), \
                patch.object(crud, "pay_character", pay), \
                patch.object(crud, "format_gold", AsyncMock(return_value="150 марок")), \
                patch.object(crud, "finish_gift_claim", finish):
            out = await main._action_give_item(_session(), CHAR, 3, "claim-1", {"item_id": PELT, "quantity": 1})
        assert post.await_args.args[1]["check_copies"] is True
        assert out == {"message": "Этот предмет уже разошёлся по миру — вместо него вы получили 150 марок",
                       "item": None}
        assert pay.await_args.args[2] == PRICE * 2
        assert pay.await_args.kwargs["op_type"] == econ_core.OP_NPC_DIALOGUE_GIFT
        assert pay.await_args.kwargs["location_id"] == 55
        assert pay.await_args.kwargs["idempotency_key"] == "copies:" + crud.dialogue_gift_key(CHAR, "claim-1")
        finish.assert_awaited_once()


class TestDecisionPostGift:

    async def test_exhausted_gift_is_done_with_the_notice(self):
        import quest_choices
        row = MagicMock(character_id=CHAR, npc_id=9, post_id=44, answer_claim_key="ck",
                        action_data={"item_id": PELT, "quantity": 2})
        inv = _LimitedInventory(limited={PELT})
        pay = AsyncMock()
        state = AsyncMock()
        with patch.object(quest_choices.httpx, "AsyncClient", inv.factory()), \
                patch.object(crud, "get_npc_location", AsyncMock(return_value=66)), \
                patch.object(crud, "pay_character", pay), \
                patch.object(crud, "format_gold", AsyncMock(return_value="300 марок")), \
                patch.object(crud, "finish_gift_claim", AsyncMock()), \
                patch.object(quest_choices, "_set_gift_state", state):
            result = await quest_choices._grant_item(_session(), row, claim_id=5)
        assert inv.adds()[0]["check_copies"] is True
        assert result.state == quest_choices.ACTION_DONE and result.given is True
        assert result.message.endswith("вместо него вы получили 300 марок")
        assert result.as_choice_gift() == {"message": result.message, "pending": False}
        assert pay.await_args.args[2] == PRICE * 2 * 2 and pay.await_args.kwargs["location_id"] == 66
        state.assert_awaited_once_with(state.await_args.args[0], 44, quest_choices.ACTION_DONE)
