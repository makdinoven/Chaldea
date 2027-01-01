"""FEAT-277: a faction rank item is gated by «Тираж»; at the limit the delivery pays marks instead
(price × COPIES_COMPENSATION_MULTIPLIER × quantity, world → character, op `faction_payout`, one key per delivery)
and is done — never retried into a second payment."""
import faction_rewards
from tests.faction_world import (  # noqa: F401  (fixtures)
    ALPHA, ITEM_SWORD, USER_ALPHA, add_rank, as_user, cash, deliveries, econ_world, fapi, fw, make_faction,
    notice_texts, q,
)
from tests.faction_world import Resp, gate_open  # noqa: F401  (fixture)
from tests.reputation_world import rep_world  # noqa: F401  (fw depends on it)

BASE = "/characters"


def _exhausted(price=100):
    return Resp(409, {"detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted",
                      "item_id": ITEM_SWORD, "item_name": "Меч", "price": price, "max_copies": 1,
                      "copies_in_world": 1, "requested": 2})


def _join_with_sword(fapi, f):
    fid = make_faction(f)
    add_rank(f, fid, "Послушник", 1, reward_items=[{"item_id": ITEM_SWORD, "quantity": 2}])
    as_user(USER_ALPHA)
    return fapi.post(f"{BASE}/{ALPHA}/factions/{fid}/join")


def test_grant_asks_for_the_gate(fapi, econ_world):
    assert _join_with_sword(fapi, econ_world).status_code == 200
    (_url, payload), = econ_world.http.calls
    assert payload["check_copies"] is True


def test_exhausted_item_is_paid_in_marks_once(fapi, econ_world):
    econ_world.http.push(_exhausted(price=100))
    before = cash(econ_world, ALPHA)
    assert _join_with_sword(fapi, econ_world).status_code == 200
    assert [(k, s) for _i, k, s, *_r in deliveries(econ_world, ALPHA)] == [("item", "done")]
    paid = 100 * faction_rewards.COPIES_COMPENSATION_MULTIPLIER * 2
    assert cash(econ_world, ALPHA) - before == paid
    (delivery_id, *_rest), = deliveries(econ_world, ALPHA)
    assert q(econ_world, "SELECT COUNT(*) FROM econ_operations WHERE idempotency_key = :k AND op_type = "
                         "'faction_payout'", k=f"copies:faction:{delivery_id}") == 1


def test_exhausted_item_tells_the_player_once(fapi, econ_world):
    """The same notice as the quest compensations; a replayed compensation does not repeat it."""
    econ_world.http.push(_exhausted(price=100))
    assert _join_with_sword(fapi, econ_world).status_code == 200
    gone = [n for n in notice_texts(econ_world) if "разошёлся по миру" in n]
    assert gone == ["Этот предмет уже разошёлся по миру — вместо него вы получили 400 марок"]
    (delivery_id, *_rest), = deliveries(econ_world, ALPHA)

    class _Delivery:
        id = delivery_id
        character_id = ALPHA

    db = econ_world()
    try:
        import faction_hooks
        with faction_hooks.collecting() as bucket:
            faction_rewards._compensate_item(db, _Delivery, _exhausted(price=100).body, 2)
            db.commit()
        assert bucket.notices == []
    finally:
        db.close()


def test_replayed_compensation_pays_nothing_more(econ_world):
    """The same delivery compensated twice (a crash between the payment and DLV_DONE) pays once."""
    db = econ_world()
    try:
        class _Delivery:
            id = 991
            character_id = ALPHA

        before = cash(econ_world, ALPHA)
        faction_rewards._compensate_item(db, _Delivery, _exhausted(price=30).body, 1)
        db.commit()
        faction_rewards._compensate_item(db, _Delivery, _exhausted(price=30).body, 1)
        db.commit()
    finally:
        db.close()
    assert cash(econ_world, ALPHA) - before == 60


def test_other_409_is_retried_not_paid(fapi, econ_world):
    econ_world.http.push(Resp(409, {"detail": "занято"}))
    before = cash(econ_world, ALPHA)
    assert _join_with_sword(fapi, econ_world).status_code == 200
    assert cash(econ_world, ALPHA) == before
    assert [s for _i, k, s, *_r in deliveries(econ_world, ALPHA) if k == "item"] != ["done"]


# ------------------------------------------------------------------ quartermaster purchase (review fix)

def _qm_shop(f):
    from tests.faction_world import bind_qm, fund, join, qm_item
    import econ_core as core
    fid = make_faction(f)
    add_rank(f, fid, "Послушник", 1)
    bind_qm(f, fid)
    qid = qm_item(f, fid, ITEM_SWORD, price=50, stock=3, sort=1)
    join(f, ALPHA, fid)
    fund(f, core.AccountRef.character(ALPHA), 1000)
    return fid, qid


def _qm_buy(fapi, qid, qty=2):
    from tests.faction_world import QM_NPC
    as_user(USER_ALPHA)
    return fapi.post(f"{BASE}/factions/quartermaster/npc/{QM_NPC}/buy",
                     json={"character_id": ALPHA, "qm_item_id": qid, "quantity": qty, "request_id": "buy-00001"})


def test_qm_purchase_asks_for_the_gate(fapi, econ_world, gate_open):
    _fid, qid = _qm_shop(econ_world)
    assert _qm_buy(fapi, qid).status_code == 200
    (_url, payload), = econ_world.http.calls
    assert payload["check_copies"] is True


def test_qm_purchase_at_the_limit_is_refunded_at_once(fapi, econ_world, gate_open):
    import faction_qm_crud as fqm
    fid, qid = _qm_shop(econ_world)
    econ_world.http.push(_exhausted(price=50))
    r = _qm_buy(fapi, qid)
    assert r.status_code == 200, r.text
    assert r.json()["delivered"] is False and r.json()["message"] == fqm.MSG_COPIES_REFUNDED
    assert cash(econ_world, ALPHA) == 1000                                   # money back, no retry needed
    assert q(econ_world, "SELECT status FROM faction_qm_purchases") == "refunded"
    assert q(econ_world, "SELECT stock FROM faction_qm_items WHERE id = :i", i=qid) == 3
    assert len(econ_world.http.calls) == 1
