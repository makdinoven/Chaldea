"""FEAT-278 follow-up: the common grant path (`POST /inventory/internal/characters/{id}/items`, admin twin) must not
lose an addition when two grants of the same item to the same character run at once.

On MySQL (REPEATABLE READ) a plain read of the stack plus a write of «old + n» from Python loses one of two parallel
additions. The stacks are now found by a plain probe and read again `FOR UPDATE` by primary key with
`populate_existing` (crud.lock_open_stacks): the second grant waits for the first commit and then adds onto the fresh
quantity. SQLite has no row locks, so the tests check the two halves of the fix: the stack is read with a locking
read, and the grant adds onto the latest stored quantity even when the session holds a stale copy of the row
(what the REPEATABLE READ snapshot is to MySQL).
"""
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Query

import auth_http
import crud
import main
import schemas
from models import CharacterInventory, Items

_TOKEN = "test-internal-token"
_HEADERS = {"X-Internal-Token": _TOKEN}
CID = 31


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", _TOKEN)


@pytest.fixture()
def potion(db_session):
    item = Items(name="Зелье", item_level=1, item_type="consumable", item_rarity="common", max_stack_size=10,
                 is_unique=False, description="", price=5)
    db_session.add(item)
    db_session.commit()
    db_session.refresh(item)
    return item


def _stack(db, item_id, quantity, **extra):
    row = CharacterInventory(character_id=CID, item_id=item_id, quantity=quantity, **extra)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _bag(db, item_id):
    db.expire_all()
    return [r.quantity for r in db.query(CharacterInventory).filter_by(character_id=CID, item_id=item_id)
            .order_by(CharacterInventory.id)]


def test_the_stack_is_read_with_a_locking_read(client, db_session, potion):
    _stack(db_session, potion.id, 2)
    locked = []
    original = Query.with_for_update

    def spy(self, *args, **kwargs):
        locked.append(self.column_descriptions[0]["entity"])
        return original(self, *args, **kwargs)

    with patch.object(Query, "with_for_update", spy):
        resp = client.post(f"/inventory/internal/characters/{CID}/items", json={"item_id": potion.id, "quantity": 3},
                           headers=_HEADERS)
    assert resp.status_code == 200
    assert CharacterInventory in locked
    assert _bag(db_session, potion.id) == [5]


def test_a_stale_copy_of_the_stack_is_not_written_back(db_session, potion):
    """The session still holds quantity 2 while the stored row already has 6 (another grant committed meanwhile):
    the grant must add onto 6, not write 2 + 3."""
    row = _stack(db_session, potion.id, 2)
    assert row.quantity == 2  # loaded into the session's identity map
    db_session.execute(text("UPDATE character_inventory SET quantity = 6 WHERE id = :i"), {"i": row.id})
    main._add_item_to_inventory_core(CID, schemas.InventoryItem(item_id=potion.id, quantity=3), db_session)
    assert _bag(db_session, potion.id) == [9]


def test_a_stack_filled_meanwhile_gets_a_new_row(db_session, potion):
    """The probe saw a free stack, but it is full by the time it is locked: the grant goes into a new row."""
    row = _stack(db_session, potion.id, 4)
    db_session.execute(text("UPDATE character_inventory SET quantity = 10 WHERE id = :i"), {"i": row.id})
    main._add_item_to_inventory_core(CID, schemas.InventoryItem(item_id=potion.id, quantity=3), db_session)
    assert _bag(db_session, potion.id) == [10, 3]


def test_no_stack_no_locking_read(db_session, potion):
    """Nothing to add onto: no locking read at all (a locking read of an empty range takes gap locks on MySQL, and
    two such grants inserting at once would deadlock)."""
    calls = []
    original = Query.with_for_update

    def spy(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)

    with patch.object(Query, "with_for_update", spy):
        assert crud.lock_open_stacks(db_session, CID, potion.id, 10, crud._identified_filter()) == []
    assert calls == []


def test_a_pending_change_of_the_caller_is_kept(db_session, potion):
    """autoflush is off: a stack the caller changed but did not flush is written first, not re-read over."""
    row = _stack(db_session, potion.id, 5)
    row.quantity = 2  # e.g. the caller just took 3 from it
    crud._add_items_to_inventory(db_session, CID, potion.id, 4)
    db_session.commit()
    assert _bag(db_session, potion.id) == [6]


def test_trade_style_add_reads_the_fresh_stack(db_session, potion):
    """`crud._add_items_to_inventory` (trades, crafting, backpack, house storage) uses the same locked read."""
    row = _stack(db_session, potion.id, 2)
    assert row.quantity == 2
    db_session.execute(text("UPDATE character_inventory SET quantity = 7 WHERE id = :i"), {"i": row.id})
    crud._add_items_to_inventory(db_session, CID, potion.id, 2)
    db_session.commit()
    assert _bag(db_session, potion.id) == [9]


def test_only_stacks_of_the_same_state_are_used(db_session, potion):
    _stack(db_session, potion.id, 1, is_identified=False)
    opened = _stack(db_session, potion.id, 1)
    rows = crud.lock_open_stacks(db_session, CID, potion.id, 10, crud._identified_filter())
    assert [r.id for r in rows] == [opened.id]
