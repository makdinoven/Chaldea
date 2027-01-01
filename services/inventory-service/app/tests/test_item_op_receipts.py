"""FEAT-218: exactly-once internal grants and all-or-nothing takes.

- `POST /inventory/internal/characters/{cid}/items` with `operation_key`:
  a repeated key adds nothing (200, `[]`); the admin route ignores the key.
- `POST /inventory/internal/characters/{cid}/items/take`: all-or-nothing,
  bag only, plain stacks first, replay by key, 409 with shortages, internal
  token required.
"""

import json

import pytest
import auth_http
from models import CharacterInventory, EquipmentSlot, ItemOperationReceipt, Items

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


def _stack(db, item_id, quantity, cid=_CID, **extra):
    row = CharacterInventory(character_id=cid, item_id=item_id, quantity=quantity, **extra)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _bag(db, item_id, cid=_CID):
    db.expire_all()
    return sum(r.quantity for r in db.query(CharacterInventory).filter_by(
        character_id=cid, item_id=item_id))


def _take(client, items, key="quest_collect:cq:1", cid=_CID, headers=_HEADERS):
    return client.post(
        f"/inventory/internal/characters/{cid}/items/take",
        json={"operation_key": key, "items": items},
        headers=headers,
    )


# ── grant with operation_key ─────────────────────────────────────────────


def test_grant_with_key_is_exactly_once(client, db_session):
    item = _item(db_session)
    body = {"item_id": item.id, "quantity": 3, "operation_key": "quest_reward:grant:1"}

    first = client.post(f"/inventory/internal/characters/{_CID}/items", json=body, headers=_HEADERS)
    second = client.post(f"/inventory/internal/characters/{_CID}/items", json=body, headers=_HEADERS)

    assert first.status_code == 200 and first.json()
    assert second.status_code == 200 and second.json() == []
    assert _bag(db_session, item.id) == 3
    receipt = db_session.query(ItemOperationReceipt).get("quest_reward:grant:1")
    assert receipt.kind == "grant" and receipt.character_id == _CID


def test_grant_without_key_is_not_deduplicated(client, db_session):
    item = _item(db_session)
    body = {"item_id": item.id, "quantity": 2}
    for _ in range(2):
        assert client.post(f"/inventory/internal/characters/{_CID}/items",
                           json=body, headers=_HEADERS).status_code == 200
    assert _bag(db_session, item.id) == 4
    assert db_session.query(ItemOperationReceipt).count() == 0


def test_grant_of_missing_item_stores_no_receipt(client, db_session):
    resp = client.post(f"/inventory/internal/characters/{_CID}/items",
                       json={"item_id": 99999, "quantity": 1, "operation_key": "k:404"},
                       headers=_HEADERS)
    assert resp.status_code == 404
    assert db_session.query(ItemOperationReceipt).count() == 0


def test_grant_key_used_for_other_character_conflicts(client, db_session):
    item = _item(db_session)
    body = {"item_id": item.id, "quantity": 1, "operation_key": "k:shared"}
    assert client.post(f"/inventory/internal/characters/{_CID}/items",
                       json=body, headers=_HEADERS).status_code == 200
    resp = client.post(f"/inventory/internal/characters/{_CID + 1}/items",
                       json=body, headers=_HEADERS)
    assert resp.status_code == 409
    assert _bag(db_session, item.id, cid=_CID + 1) == 0


def test_admin_route_ignores_operation_key(client, db_session, monkeypatch):
    import main

    item = _item(db_session)
    captured = {}
    real_core = main._add_item_to_inventory_core

    def spy(character_id, item_data, db, operation_key=None, **kwargs):  # FEAT-277: check_copies / force / detail
        captured["operation_key"] = operation_key
        return real_core(character_id, item_data, db, operation_key=operation_key, **kwargs)

    monkeypatch.setattr(main, "_add_item_to_inventory_core", spy)
    # Call the route function directly: the dependency is a fresh closure.
    main.add_item_to_inventory(
        _CID, main.schemas.InventoryItem(item_id=item.id, quantity=1, operation_key="k:admin"),
        db=db_session, current_user=None,
    )
    main.add_item_to_inventory(
        _CID, main.schemas.InventoryItem(item_id=item.id, quantity=1, operation_key="k:admin"),
        db=db_session, current_user=None,
    )
    assert captured["operation_key"] is None
    assert _bag(db_session, item.id) == 2
    assert db_session.query(ItemOperationReceipt).count() == 0


# ── take ─────────────────────────────────────────────────────────────────


def test_take_all_or_nothing_success(client, db_session):
    ore = _item(db_session, name="Руда")
    herb = _item(db_session, name="Трава")
    _stack(db_session, ore.id, 4)
    _stack(db_session, ore.id, 3)
    _stack(db_session, herb.id, 2)

    resp = _take(client, [{"item_id": ore.id, "quantity": 5}, {"item_id": herb.id, "quantity": 2}])

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["replayed"] is False
    assert sorted((t["item_id"], t["quantity"]) for t in data["taken"]) == sorted(
        [(ore.id, 5), (herb.id, 2)])
    assert _bag(db_session, ore.id) == 2
    assert _bag(db_session, herb.id) == 0
    # emptied rows are deleted, not left at quantity 0
    assert db_session.query(CharacterInventory).filter_by(item_id=herb.id).count() == 0


def test_take_shortage_takes_nothing(client, db_session):
    ore = _item(db_session, name="Руда")
    herb = _item(db_session, name="Трава")
    _stack(db_session, ore.id, 10)
    _stack(db_session, herb.id, 1)

    resp = _take(client, [{"item_id": ore.id, "quantity": 5}, {"item_id": herb.id, "quantity": 3}])

    assert resp.status_code == 409
    body = resp.json()
    assert body["shortages"] == [{"item_id": herb.id, "required": 3, "held": 1}]
    assert "Трава (1 из 3)" in body["detail"]
    assert _bag(db_session, ore.id) == 10 and _bag(db_session, herb.id) == 1
    # no receipt → the same key may be retried once the items are there
    assert db_session.query(ItemOperationReceipt).count() == 0
    _stack(db_session, herb.id, 2)
    assert _take(client, [{"item_id": herb.id, "quantity": 3}]).status_code == 200


def test_take_replay_takes_nothing_twice(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 10)

    first = _take(client, [{"item_id": ore.id, "quantity": 4}], key="quest_deliver:cqp:9")
    second = _take(client, [{"item_id": ore.id, "quantity": 4}], key="quest_deliver:cqp:9")

    assert first.status_code == 200 and second.status_code == 200
    assert second.json() == {"taken": [{"item_id": ore.id, "quantity": 4}], "replayed": True}
    assert _bag(db_session, ore.id) == 6


def test_take_sums_repeated_lines(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    resp = _take(client, [{"item_id": ore.id, "quantity": 2}, {"item_id": ore.id, "quantity": 2}])
    assert resp.status_code == 200
    assert resp.json()["taken"] == [{"item_id": ore.id, "quantity": 4}]
    assert _bag(db_session, ore.id) == 1


def test_take_counts_bag_only(client, db_session):
    ring = _item(db_session, name="Кольцо", item_type="ring", max_stack_size=1)
    db_session.add(EquipmentSlot(character_id=_CID, slot_type="ring", item_id=ring.id))
    db_session.commit()

    resp = _take(client, [{"item_id": ring.id, "quantity": 1}])

    assert resp.status_code == 409
    assert resp.json()["shortages"] == [{"item_id": ring.id, "required": 1, "held": 0}]


def test_take_prefers_plain_stacks(client, db_session):
    sword = _item(db_session, name="Меч", item_type="main_weapon", max_stack_size=1,
                  max_durability=100)
    sharpened = _stack(db_session, sword.id, 1, enhancement_points_spent=3)
    gemmed = _stack(db_session, sword.id, 1, socketed_gems=json.dumps([42, None]))
    worn = _stack(db_session, sword.id, 1, current_durability=40)
    plain = _stack(db_session, sword.id, 1)
    ids = {sharpened.id, gemmed.id, worn.id, plain.id}

    assert _take(client, [{"item_id": sword.id, "quantity": 1}]).status_code == 200

    db_session.expire_all()
    left = {r.id for r in db_session.query(CharacterInventory).filter_by(item_id=sword.id)}
    assert left == ids - {plain.id}


def test_take_smallest_stacks_first(client, db_session):
    ore = _item(db_session)
    big = _stack(db_session, ore.id, 9)
    small = _stack(db_session, ore.id, 2)

    assert _take(client, [{"item_id": ore.id, "quantity": 3}]).status_code == 200

    db_session.expire_all()
    assert db_session.query(CharacterInventory).get(small.id) is None
    assert db_session.query(CharacterInventory).get(big.id).quantity == 8


def test_take_other_characters_items_untouched(client, db_session):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5, cid=_CID + 1)
    resp = _take(client, [{"item_id": ore.id, "quantity": 1}])
    assert resp.status_code == 409
    assert _bag(db_session, ore.id, cid=_CID + 1) == 5


def test_take_key_of_a_grant_conflicts(client, db_session):
    ore = _item(db_session)
    client.post(f"/inventory/internal/characters/{_CID}/items",
                json={"item_id": ore.id, "quantity": 5, "operation_key": "k:same"},
                headers=_HEADERS)
    resp = _take(client, [{"item_id": ore.id, "quantity": 1}], key="k:same")
    assert resp.status_code == 409
    assert _bag(db_session, ore.id) == 5


@pytest.mark.parametrize("payload", [
    {"operation_key": "k", "items": []},
    {"operation_key": "", "items": [{"item_id": 1, "quantity": 1}]},
    {"operation_key": "k" * 129, "items": [{"item_id": 1, "quantity": 1}]},
    {"operation_key": "k", "items": [{"item_id": 1, "quantity": 0}]},
    {"items": [{"item_id": 1, "quantity": 1}]},
])
def test_take_validation(client, payload):
    resp = client.post(f"/inventory/internal/characters/{_CID}/items/take",
                       json=payload, headers=_HEADERS)
    assert resp.status_code == 422


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}])
def test_take_requires_internal_token(client, db_session, headers):
    ore = _item(db_session)
    _stack(db_session, ore.id, 5)
    resp = _take(client, [{"item_id": ore.id, "quantity": 1}], headers=headers)
    assert resp.status_code in (401, 403)
    assert _bag(db_session, ore.id) == 5
