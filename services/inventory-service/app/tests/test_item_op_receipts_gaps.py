"""FEAT-218 (QA #16): gaps around operation receipts and the take endpoint.

Complements `test_item_op_receipts.py`:
- concurrent use of the same key (the PK race inside `claim_operation_key`),
- key reuse across kind / character for both routes,
- replays that ignore the current bag and the new request body,
- grant route: token, validation and injection-ish keys stored verbatim,
- take: unknown items, bounds, other character's replay.
"""

import pytest
import auth_http
import crud
from models import CharacterInventory, ItemOperationReceipt, Items

_TOKEN = "test-internal-token"
_HEADERS = {"X-Internal-Token": _TOKEN}
_CID = 7


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", _TOKEN)


def _item(db, **overrides):
    defaults = dict(
        name="Руда", item_level=1, item_type="resource", item_rarity="common",
        max_stack_size=10, is_unique=False, description="",
    )
    defaults.update(overrides)
    item = Items(**defaults)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _stack(db, item_id, quantity, cid=_CID):
    row = CharacterInventory(character_id=cid, item_id=item_id, quantity=quantity)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _bag(db, item_id, cid=_CID):
    db.expire_all()
    return sum(r.quantity for r in db.query(CharacterInventory).filter_by(
        character_id=cid, item_id=item_id))


def _grant(client, item_id, quantity, key=None, cid=_CID, headers=_HEADERS):
    body = {"item_id": item_id, "quantity": quantity}
    if key is not None:
        body["operation_key"] = key
    return client.post(f"/inventory/internal/characters/{cid}/items", json=body, headers=headers)


def _take(client, items, key="quest_collect:cq:1", cid=_CID, headers=_HEADERS):
    return client.post(
        f"/inventory/internal/characters/{cid}/items/take",
        json={"operation_key": key, "items": items},
        headers=headers,
    )


def _simulate_concurrent_first_writer(monkeypatch):
    """Make the first receipt lookup miss, as if a concurrent request with the
    same key had inserted the row but not yet been visible: the INSERT then hits
    the PK and the code must fall back to the replay path."""
    real = crud._get_receipt
    calls = {"n": 0}

    def fake(db, key):
        calls["n"] += 1
        if calls["n"] == 1:
            return None
        return real(db, key)

    monkeypatch.setattr(crud, "_get_receipt", fake)
    return calls


# ── concurrency (PK race) ────────────────────────────────────────────────


def test_grant_concurrent_same_key_adds_once(client, db_session, monkeypatch):
    item = _item(db_session)
    assert _grant(client, item.id, 3, key="quest_reward:grant:77").status_code == 200

    calls = _simulate_concurrent_first_writer(monkeypatch)
    resp = _grant(client, item.id, 3, key="quest_reward:grant:77")

    assert resp.status_code == 200
    assert resp.json() == []
    assert calls["n"] == 2  # missed once, then re-read after the IntegrityError
    assert _bag(db_session, item.id) == 3
    assert db_session.query(ItemOperationReceipt).count() == 1


def test_take_concurrent_same_key_takes_once(client, db_session, monkeypatch):
    ore = _item(db_session)
    _stack(db_session, ore.id, 10)
    assert _take(client, [{"item_id": ore.id, "quantity": 4}], key="k:race").status_code == 200

    _simulate_concurrent_first_writer(monkeypatch)
    resp = _take(client, [{"item_id": ore.id, "quantity": 4}], key="k:race")

    assert resp.status_code == 200
    assert resp.json()["replayed"] is True
    assert _bag(db_session, ore.id) == 6


def test_take_concurrent_key_of_other_character_conflicts(client, db_session, monkeypatch):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    _stack(db_session, ore.id, 5, cid=_CID + 1)
    assert _take(client, [{"item_id": ore.id, "quantity": 1}], key="k:x").status_code == 200

    _simulate_concurrent_first_writer(monkeypatch)
    resp = _take(client, [{"item_id": ore.id, "quantity": 1}], key="k:x", cid=_CID + 1)

    assert resp.status_code == 409
    assert _bag(db_session, ore.id, cid=_CID + 1) == 5


# ── key reuse across kind / character ────────────────────────────────────


def test_take_key_reused_by_other_character_conflicts(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    _stack(db_session, ore.id, 5, cid=_CID + 1)
    assert _take(client, [{"item_id": ore.id, "quantity": 2}], key="k:t").status_code == 200

    resp = _take(client, [{"item_id": ore.id, "quantity": 2}], key="k:t", cid=_CID + 1)

    assert resp.status_code == 409
    assert "Ключ операции" in resp.json()["detail"]
    assert _bag(db_session, ore.id, cid=_CID + 1) == 5


def test_grant_with_key_of_a_take_conflicts(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    assert _take(client, [{"item_id": ore.id, "quantity": 1}], key="k:take").status_code == 200

    resp = _grant(client, ore.id, 10, key="k:take")

    assert resp.status_code == 409
    assert _bag(db_session, ore.id) == 4


# ── replays ──────────────────────────────────────────────────────────────


def test_grant_replay_with_different_body_adds_nothing(client, db_session):
    ore = _item(db_session, name="Руда")
    herb = _item(db_session, name="Трава")
    assert _grant(client, ore.id, 2, key="k:g").status_code == 200

    resp = _grant(client, herb.id, 5, key="k:g")

    assert resp.status_code == 200 and resp.json() == []
    assert _bag(db_session, ore.id) == 2
    assert _bag(db_session, herb.id) == 0


def test_take_replay_returns_original_lines_even_if_bag_is_empty(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 3)
    assert _take(client, [{"item_id": ore.id, "quantity": 3}], key="k:r").status_code == 200
    assert _bag(db_session, ore.id) == 0

    # different body, empty bag: a replay must not 409 and must not take
    resp = _take(client, [{"item_id": ore.id, "quantity": 99}], key="k:r")

    assert resp.status_code == 200
    assert resp.json() == {"taken": [{"item_id": ore.id, "quantity": 3}], "replayed": True}


def test_take_receipt_written_with_kind_and_character(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    assert _take(client, [{"item_id": ore.id, "quantity": 2}], key="k:rec").status_code == 200

    db_session.expire_all()
    rec = db_session.query(ItemOperationReceipt).get("k:rec")
    assert rec.kind == "take" and rec.character_id == _CID
    assert rec.payload == {"items": [{"item_id": ore.id, "quantity": 2}]}


# ── grant route: security / validation ───────────────────────────────────


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}])
def test_grant_with_key_requires_internal_token(client, db_session, headers):
    item = _item(db_session)
    resp = _grant(client, item.id, 1, key="k:tok", headers=headers)
    assert resp.status_code in (401, 403)
    assert _bag(db_session, item.id) == 0
    assert db_session.query(ItemOperationReceipt).count() == 0


@pytest.mark.parametrize("key", ["", "k" * 129])
def test_grant_operation_key_bounds(client, db_session, key):
    item = _item(db_session)
    assert _grant(client, item.id, 1, key=key).status_code == 422
    assert _bag(db_session, item.id) == 0


def test_grant_operation_key_max_length_accepted(client, db_session):
    item = _item(db_session)
    key = "k" * 128
    assert _grant(client, item.id, 1, key=key).status_code == 200
    assert _grant(client, item.id, 1, key=key).json() == []
    assert _bag(db_session, item.id) == 1


@pytest.mark.parametrize("key", [
    "'; DROP TABLE item_operation_receipts; --",
    "\" OR 1=1 --",
    "<script>alert(1)</script>",
    "ключ:задание:5",
])
def test_injection_like_keys_are_stored_verbatim(client, db_session, key):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)

    assert _grant(client, ore.id, 2, key=key).status_code == 200
    assert _grant(client, ore.id, 2, key=key).json() == []
    take_key = key + "#take"
    assert _take(client, [{"item_id": ore.id, "quantity": 1}], key=take_key).status_code == 200
    assert _take(client, [{"item_id": ore.id, "quantity": 1}], key=take_key).json()["replayed"] is True

    assert _bag(db_session, ore.id) == 6
    db_session.expire_all()
    keys = {r.operation_key for r in db_session.query(ItemOperationReceipt).all()}
    assert keys == {key, take_key}


# ── take: unknown items / bounds ─────────────────────────────────────────


def test_take_unknown_item_reports_shortage_with_fallback_name(client, db_session):
    resp = _take(client, [{"item_id": 987654, "quantity": 1}])
    assert resp.status_code == 409
    body = resp.json()
    assert body["shortages"] == [{"item_id": 987654, "required": 1, "held": 0}]
    assert "предмет #987654 (0 из 1)" in body["detail"]
    assert db_session.query(ItemOperationReceipt).count() == 0


def test_take_too_many_lines_rejected(client):
    items = [{"item_id": i + 1, "quantity": 1} for i in range(51)]
    assert _take(client, items).status_code == 422


def test_take_quantity_upper_bound(client):
    assert _take(client, [{"item_id": 1, "quantity": 1_000_001}]).status_code == 422


def test_take_negative_quantity_rejected(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    assert _take(client, [{"item_id": ore.id, "quantity": -3}]).status_code == 422
    assert _bag(db_session, ore.id) == 5


def test_take_exact_amount_across_many_stacks(client, db_session):
    ore = _item(db_session)
    for q in (1, 2, 3, 4):
        _stack(db_session, ore.id, q)
    resp = _take(client, [{"item_id": ore.id, "quantity": 10}])
    assert resp.status_code == 200
    assert db_session.query(CharacterInventory).filter_by(item_id=ore.id).count() == 0
