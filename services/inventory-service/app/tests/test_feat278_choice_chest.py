"""FEAT-278: «Сундук с выбором» (`items.is_choice_chest` + `item_choice_options`).

Covers:
* the item editor: a chest is misc, has 2..20 distinct variants, no limit of its own, no limited variant; a variant
  of a chest cannot get a limit later; the list is replaced / kept / cleared; deleting a variant drops it;
* the player view: full cards + `fits_class` from the class/subclass rules;
* opening: one chest is taken and the picked variant added in one commit (stack 2 → 1, stack 1 → row gone, stacks
  with identified rows), a wrong-class pick is allowed, the level never restricts it; a repeat / second request
  after the last chest is gone grants nothing; the chest row is read with a locking read;
* refusals that keep the chest: foreign chest / foreign character, not a chest, a variant not in the chest, bad data
  (a limited variant / a limited chest), in battle; the chest is not usable through `use_item` nor a fast slot;
* FEAT-277 accounting: the opened chest stops counting, the granted item is unlimited; FEAT-272: a chest from loot
  arrives identified;
* the migration `046_choice_chest` is the single head and is reversible.
"""
import importlib.util
import os
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.orm import Query

import auth_http
import choice_chest
import copies
import crud
import equipment_rules
import json
import models
import schemas
from auth_http import UserRead, get_current_user_via_http
from models import CharacterInventory, ItemChoiceOption, Items

_TOKEN = "test-internal-token"
_HEADERS = {"X-Internal-Token": _TOKEN}
CID = 21
OTHER_CID = 22
USER = 7
OTHER_USER = 8

_DDL = [
    "DROP TABLE IF EXISTS characters",
    """CREATE TABLE characters (
        id INTEGER PRIMARY KEY, level INTEGER DEFAULT 1, user_id INTEGER, name TEXT,
        id_class INTEGER, is_npc INTEGER DEFAULT 0
    )""",
    "DROP TABLE IF EXISTS character_tree_progress",
    "CREATE TABLE character_tree_progress (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, "
    "tree_id INTEGER, node_id INTEGER)",
    "DROP TABLE IF EXISTS tree_nodes",
    "CREATE TABLE tree_nodes (id INTEGER PRIMARY KEY, node_type TEXT, subclass_key TEXT)",
    "DROP TABLE IF EXISTS dungeon_sessions",
    "CREATE TABLE dungeon_sessions (id INTEGER PRIMARY KEY, leader_character_id INTEGER, status TEXT, "
    "started_at TIMESTAMP, finished_at TIMESTAMP)",
    # holder tables other services own (the FEAT-277 live count reads them)
    "CREATE TABLE IF NOT EXISTS house_furniture (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER)",
    "CREATE TABLE IF NOT EXISTS location_loot (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "quantity INTEGER)",
    "CREATE TABLE IF NOT EXISTS dungeon_session_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "quantity INTEGER)",
]
_TEARDOWN = ["characters", "character_tree_progress", "tree_nodes", "dungeon_sessions", "house_furniture",
             "location_loot", "dungeon_session_inventory"]


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", _TOKEN)


@pytest.fixture()
def db(db_session):
    for ddl in _DDL:
        db_session.execute(text(ddl))
    db_session.execute(text(
        f"INSERT INTO characters (id, user_id, name, level, id_class) VALUES "
        f"({CID}, {USER}, 'Hero', 1, 1), ({OTHER_CID}, {OTHER_USER}, 'Other', 1, 1)"))
    db_session.commit()
    yield db_session
    db_session.rollback()
    for table in _TEARDOWN:
        db_session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    db_session.commit()


def _login(user_id=USER, permissions=()):
    from main import app

    user = UserRead(id=user_id, username="u", role="admin" if permissions else "user",
                    permissions=list(permissions))
    app.dependency_overrides[get_current_user_via_http] = lambda: user


@pytest.fixture()
def player(client, db):
    _login()
    return client


@pytest.fixture()
def admin(client, db):
    _login(99, ("items:create", "items:update", "items:read", "items:delete"))
    return client


def _item(db, name, **overrides):
    defaults = dict(name=name, item_level=1, item_type="misc", item_rarity="common", max_stack_size=1,
                    is_unique=False, description="", price=10)
    defaults.update(overrides)
    item = Items(**defaults)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _chest(db, options, name="Сундук героя", **overrides):
    """A chest with variants [(item, quantity), ...] straight in the DB."""
    chest = _item(db, name, is_choice_chest=True, max_stack_size=5, **overrides)
    for order, (item, quantity) in enumerate(options):
        db.add(ItemChoiceOption(chest_item_id=chest.id, option_item_id=item.id, quantity=quantity,
                                sort_order=order))
    db.commit()
    return chest


def _stack(db, item_id, quantity=1, cid=CID, **extra):
    row = CharacterInventory(character_id=cid, item_id=item_id, quantity=quantity, **extra)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _bag(db, item_id, cid=CID):
    db.expire_all()
    return sum(r.quantity for r in db.query(CharacterInventory).filter_by(character_id=cid, item_id=item_id))


def _rule(db, armor=(), main=(), off=()):
    db.add(models.EquipmentRule(
        scope_key=equipment_rules.scope_key(1, None), class_id=1, subclass_key=None,
        armor_classes=json.dumps(list(armor)), main_hand=json.dumps(list(main)), off_hand=json.dumps(list(off)),
    ))
    db.commit()


def _open(client, row_id, item_id, cid=CID):
    return client.post(f"/inventory/{cid}/choice-chest/{row_id}/open", json={"item_id": item_id})


@pytest.fixture()
def loot(db):
    """A chest of three variants: heavy armour (the warrior class below wears only cloth), a sword, potions ×3."""
    plate = _item(db, "Латный доспех", item_type="body", armor_subclass="heavy_armor", item_level=30)
    sword = _item(db, "Меч стража", item_type="weapon", weapon_subclass="sword")
    potion = _item(db, "Зелье силы", item_type="consumable", max_stack_size=10)
    chest = _chest(db, [(plate, 1), (sword, 1), (potion, 3)])
    _rule(db, armor=("cloth",), main=("category:one_handed",))
    return {"plate": plate, "sword": sword, "potion": potion, "chest": chest}


def _admin_body(**overrides):
    body = dict(name="Сундук выбора", item_level=0, item_type="misc", item_rarity="common", price=50,
                max_stack_size=5, is_unique=False, description="Выберите одну награду")
    body.update(overrides)
    return body


# ── The item editor ──────────────────────────────────────────────────────────────────────────────────────────


class TestAdminValidation:
    def test_create_chest_with_variants(self, admin, db):
        a = _item(db, "Кольцо А", item_type="ring")
        b = _item(db, "Кольцо Б", item_type="ring")
        resp = admin.post("/inventory/items", json=_admin_body(
            is_choice_chest=True, choice_options=[{"item_id": b.id, "quantity": 1}, {"item_id": a.id, "quantity": 2}]))
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["is_choice_chest"] is True
        assert [(o["item_id"], o["quantity"], o["name"]) for o in body["choice_options"]] == [
            (b.id, 1, "Кольцо Б"), (a.id, 2, "Кольцо А")]
        read = admin.get(f"/inventory/admin/items/{body['id']}").json()
        assert [o["item_id"] for o in read["choice_options"]] == [b.id, a.id]

    @pytest.mark.parametrize("overrides, fragment", [
        (dict(item_type="consumable"), "«Разное»"),
        (dict(max_copies=5), "тиража"),
        (dict(choice_options=[{"item_id": 1, "quantity": 1}]), "от 2 до 20"),
        (dict(choice_options=[{"item_id": 1, "quantity": 1}, {"item_id": 1, "quantity": 2}]), "только один раз"),
        (dict(choice_options=[{"item_id": 1, "quantity": 0}, {"item_id": 2, "quantity": 1}]), "от 1 до 100"),
    ])
    def test_schema_refuses(self, overrides, fragment):
        with pytest.raises(ValidationError) as err:
            schemas.ItemCreate(**_admin_body(is_choice_chest=True, **overrides))
        assert fragment in str(err.value)

    def test_variants_without_the_flag_are_refused(self):
        with pytest.raises(ValidationError) as err:
            schemas.ItemCreate(**_admin_body(choice_options=[{"item_id": 1}, {"item_id": 2}]))
        assert "только у сундука" in str(err.value)

    def test_limited_variant_is_refused(self, admin, db):
        free = _item(db, "Обычный")
        limited = _item(db, "Реликвия", item_rarity="legendary", item_type="ring", max_copies=1)
        resp = admin.post("/inventory/items", json=_admin_body(
            is_choice_chest=True, choice_options=[{"item_id": free.id}, {"item_id": limited.id}]))
        assert resp.status_code == 400
        assert "Реликвия" in resp.json()["detail"] and "тираж" in resp.json()["detail"]
        assert db.query(Items).filter_by(name="Сундук выбора").first() is None

    def test_missing_variant_is_refused(self, admin, db):
        free = _item(db, "Обычный")
        resp = admin.post("/inventory/items", json=_admin_body(
            is_choice_chest=True, choice_options=[{"item_id": free.id}, {"item_id": 9999}]))
        assert resp.status_code == 400
        assert "9999" in resp.json()["detail"]

    def test_chest_needs_variants(self, admin, db):
        resp = admin.post("/inventory/items", json=_admin_body(is_choice_chest=True))
        assert resp.status_code == 400
        assert "от 2 до 20" in resp.json()["detail"]

    def test_chest_cannot_hold_itself(self, admin, db):
        a = _item(db, "А")
        chest = _chest(db, [(a, 1), (_item(db, "Б"), 1)])
        resp = admin.put(f"/inventory/items/{chest.id}", json=_admin_body(
            name=chest.name, is_choice_chest=True, choice_options=[{"item_id": a.id}, {"item_id": chest.id}]))
        assert resp.status_code == 400
        assert "сам в себе" in resp.json()["detail"]

    def test_variant_of_a_chest_cannot_get_a_limit(self, admin, db):
        a = _item(db, "Амулет", item_type="necklace")
        _chest(db, [(a, 1), (_item(db, "Б"), 1)], name="Сундук с амулетом")
        resp = admin.put(f"/inventory/items/{a.id}", json=_admin_body(
            name="Амулет", item_type="necklace", max_copies=3))
        assert resp.status_code == 400
        assert "Сундук с амулетом" in resp.json()["detail"]
        db.expire_all()
        assert db.query(Items).get(a.id).max_copies is None

    def test_partial_put_with_a_limit_on_a_stored_chest_is_refused(self, admin, db):
        chest = _chest(db, [(_item(db, "А"), 1), (_item(db, "Б"), 1)])
        # the flag is not sent — the stored state decides
        body = _admin_body(name=chest.name, max_copies=2)
        resp = admin.put(f"/inventory/items/{chest.id}", json=body)
        assert resp.status_code == 400
        assert resp.json()["detail"] == schemas.MSG_CHEST_NO_LIMIT

    def test_put_replaces_keeps_and_clears(self, admin, db):
        a, b, c = _item(db, "А"), _item(db, "Б"), _item(db, "В")
        chest = _chest(db, [(a, 1), (b, 1)])
        # omitted list → kept
        resp = admin.put(f"/inventory/items/{chest.id}", json=_admin_body(name=chest.name, is_choice_chest=True,
                                                                         price=77))
        assert resp.status_code == 200, resp.text
        assert [o["item_id"] for o in resp.json()["choice_options"]] == [a.id, b.id]
        # sent list → replaced
        resp = admin.put(f"/inventory/items/{chest.id}", json=_admin_body(
            name=chest.name, is_choice_chest=True, choice_options=[{"item_id": c.id, "quantity": 4},
                                                                   {"item_id": a.id}]))
        assert [(o["item_id"], o["quantity"]) for o in resp.json()["choice_options"]] == [(c.id, 4), (a.id, 1)]
        # flag off → no variants left
        resp = admin.put(f"/inventory/items/{chest.id}", json=_admin_body(name=chest.name, is_choice_chest=False))
        assert resp.status_code == 200
        assert resp.json()["is_choice_chest"] is False and resp.json()["choice_options"] == []
        assert db.query(ItemChoiceOption).filter_by(chest_item_id=chest.id).count() == 0

    def test_deleting_a_variant_drops_it_from_the_chest(self, admin, db):
        a, b = _item(db, "А"), _item(db, "Б")
        chest = _chest(db, [(a, 1), (b, 1)])
        assert admin.delete(f"/inventory/items/{a.id}").status_code == 204
        db.expire_all()
        assert [r.option_item_id for r in choice_chest.option_rows(db, chest.id)] == [b.id]


# ── The player view ──────────────────────────────────────────────────────────────────────────────────────────


class TestView:
    def test_full_cards_and_fits_class(self, player, db, loot):
        row = _stack(db, loot["chest"].id)
        resp = player.get(f"/inventory/{CID}/choice-chest/{row.id}")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["chest"]["name"] == "Сундук героя"
        options = {o["item_id"]: o for o in body["options"]}
        assert [o["item_id"] for o in body["options"]] == [loot["plate"].id, loot["sword"].id, loot["potion"].id]
        assert options[loot["plate"].id]["fits_class"] is False
        assert options[loot["sword"].id]["fits_class"] is True
        assert options[loot["potion"].id]["fits_class"] is True
        assert options[loot["potion"].id]["quantity"] == 3
        # the full card, not the thin public one
        assert options[loot["plate"].id]["item"]["armor_subclass"] == "heavy_armor"
        assert "strength_modifier" in options[loot["plate"].id]["item"]

    def test_foreign_row_is_not_found(self, player, db, loot):
        row = _stack(db, loot["chest"].id, cid=OTHER_CID)
        assert player.get(f"/inventory/{CID}/choice-chest/{row.id}").status_code == 404

    def test_foreign_character_is_forbidden(self, player, db, loot):
        row = _stack(db, loot["chest"].id, cid=OTHER_CID)
        assert player.get(f"/inventory/{OTHER_CID}/choice-chest/{row.id}").status_code == 403

    def test_not_a_chest(self, player, db, loot):
        row = _stack(db, loot["sword"].id)
        resp = player.get(f"/inventory/{CID}/choice-chest/{row.id}")
        assert resp.status_code == 400
        assert resp.json()["detail"] == choice_chest.MSG_NOT_A_CHEST


# ── Opening ──────────────────────────────────────────────────────────────────────────────────────────────────


class TestOpen:
    def test_open_takes_one_chest_and_adds_the_pick(self, player, db, loot):
        row = _stack(db, loot["chest"].id, quantity=2)
        resp = _open(player, row.id, loot["potion"].id)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["item_id"] == loot["potion"].id and body["quantity"] == 3
        assert "Зелье силы ×3" in body["message"]
        assert _bag(db, loot["chest"].id) == 1
        assert _bag(db, loot["potion"].id) == 3

    def test_last_chest_row_is_removed_and_pick_stacks(self, player, db, loot):
        _stack(db, loot["potion"].id, quantity=5)
        row = _stack(db, loot["chest"].id)
        assert _open(player, row.id, loot["potion"].id).status_code == 200
        db.expire_all()
        assert db.query(CharacterInventory).get(row.id) is None
        rows = db.query(CharacterInventory).filter_by(character_id=CID, item_id=loot["potion"].id).all()
        assert [r.quantity for r in rows] == [8]
        assert all(r.is_identified for r in rows)

    def test_wrong_class_pick_is_allowed(self, player, db, loot):
        row = _stack(db, loot["chest"].id)
        resp = _open(player, row.id, loot["plate"].id)
        assert resp.status_code == 200, resp.text
        assert resp.json()["fits_class"] is False
        # the plate is level 30, the character level 1: the level never restricts the choice
        assert _bag(db, loot["plate"].id) == 1
        assert _bag(db, loot["chest"].id) == 0

    def test_second_open_after_the_last_chest_grants_nothing(self, player, db, loot):
        row = _stack(db, loot["chest"].id)
        _stack(db, loot["potion"].id, cid=OTHER_CID)  # SQLite would reuse the deleted row id (MySQL never does)
        assert _open(player, row.id, loot["sword"].id).status_code == 200
        again = _open(player, row.id, loot["potion"].id)
        assert again.status_code == 404
        assert again.json()["detail"] == choice_chest.MSG_CHEST_NOT_FOUND
        assert _bag(db, loot["sword"].id) == 1
        assert _bag(db, loot["potion"].id) == 0

    def test_concurrent_requests_serialize_on_a_locking_read(self, player, db, loot):
        """Two simultaneous opens of the same row: the row is read `FOR UPDATE` (the second waits for the first
        commit and then finds one chest less), so a stack of one yields exactly one grant."""
        row = _stack(db, loot["chest"].id)
        _stack(db, loot["potion"].id, cid=OTHER_CID)  # SQLite would reuse the deleted row id (MySQL never does)
        locked = []
        original = Query.with_for_update

        def spy(self, *args, **kwargs):
            locked.append(self.column_descriptions[0]["entity"])
            return original(self, *args, **kwargs)

        with patch.object(Query, "with_for_update", spy):
            first = _open(player, row.id, loot["sword"].id)
            second = _open(player, row.id, loot["sword"].id)
        assert CharacterInventory in locked
        assert sorted([first.status_code, second.status_code]) == [200, 404]
        assert _bag(db, loot["sword"].id) == 1

    def test_the_stack_the_pick_lands_on_is_locked_too(self, player, db, loot):
        """Opens of two chests at once that land on the same stack: that stack is read `FOR UPDATE` as well —
        on MySQL a plain read after waiting for the chest lock sees an old snapshot and loses an update (seen live:
        3 opens added 3 potions instead of 9)."""
        _stack(db, loot["potion"].id, quantity=2)
        row = _stack(db, loot["chest"].id, quantity=3)
        locked = []
        original = Query.with_for_update

        def spy(self, *args, **kwargs):
            locked.append(self.column_descriptions[0]["entity"])
            return original(self, *args, **kwargs)

        with patch.object(Query, "with_for_update", spy):
            for _ in range(3):
                assert _open(player, row.id, loot["potion"].id).status_code == 200
        assert locked.count(CharacterInventory) == 6  # the chest row + the potion stack, per open
        assert _bag(db, loot["potion"].id) == 11
        assert _bag(db, loot["chest"].id) == 0

    def test_pick_not_in_the_chest_keeps_it(self, player, db, loot):
        stranger = _item(db, "Чужой предмет")
        row = _stack(db, loot["chest"].id)
        resp = _open(player, row.id, stranger.id)
        assert resp.status_code == 400
        assert resp.json()["detail"] == choice_chest.MSG_NOT_IN_CHEST
        assert _bag(db, loot["chest"].id) == 1 and _bag(db, stranger.id) == 0

    def test_foreign_chest_cannot_be_opened(self, player, db, loot):
        row = _stack(db, loot["chest"].id, cid=OTHER_CID)
        assert _open(player, row.id, loot["sword"].id).status_code == 404
        assert _open(player, row.id, loot["sword"].id, cid=OTHER_CID).status_code == 403
        assert _bag(db, loot["chest"].id, cid=OTHER_CID) == 1
        assert _bag(db, loot["sword"].id) == 0 and _bag(db, loot["sword"].id, cid=OTHER_CID) == 0

    def test_not_a_chest_cannot_be_opened(self, player, db, loot):
        row = _stack(db, loot["sword"].id)
        assert _open(player, row.id, loot["potion"].id).status_code == 400
        assert _bag(db, loot["sword"].id) == 1

    def test_limited_variant_refuses_and_keeps_the_chest(self, player, db, loot):
        # bad data: the variant got a limit around the editor
        db.query(Items).filter_by(id=loot["sword"].id).update({"max_copies": 5})
        db.commit()
        row = _stack(db, loot["chest"].id)
        resp = _open(player, row.id, loot["sword"].id)
        assert resp.status_code == 409
        assert "Меч стража" in resp.json()["detail"] and "остался у вас" in resp.json()["detail"]
        assert _bag(db, loot["chest"].id) == 1 and _bag(db, loot["sword"].id) == 0

    def test_limited_chest_refuses_and_keeps_it(self, player, db, loot):
        db.query(Items).filter_by(id=loot["chest"].id).update({"max_copies": 3})
        db.commit()
        row = _stack(db, loot["chest"].id)
        assert _open(player, row.id, loot["sword"].id).status_code == 409
        assert _bag(db, loot["chest"].id) == 1

    def test_not_in_battle(self, player, db, loot):
        row = _stack(db, loot["chest"].id)
        db.execute(text("INSERT INTO battles (id, status) VALUES (1, 'in_progress')"))
        db.execute(text(f"INSERT INTO battle_participants (id, battle_id, character_id) VALUES (1, 1, {CID})"))
        db.commit()
        resp = _open(player, row.id, loot["sword"].id)
        assert resp.status_code == 400
        assert resp.json()["detail"] == choice_chest.MSG_CHEST_IN_BATTLE
        assert _bag(db, loot["chest"].id) == 1


class TestNotAConsumable:
    def test_use_item_refuses_a_chest(self, player, db, loot):
        _stack(db, loot["chest"].id)
        resp = player.post(f"/inventory/{CID}/use_item", json={"item_id": loot["chest"].id, "quantity": 1})
        assert resp.status_code == 400
        assert resp.json()["detail"] == choice_chest.MSG_CHEST_USE
        assert _bag(db, loot["chest"].id) == 1

    def test_no_fast_slot_for_a_chest(self, player, db, loot):
        _stack(db, loot["chest"].id)
        db.add(models.EquipmentSlot(character_id=CID, slot_type="fast_slot_1", is_enabled=True))
        db.commit()
        resp = player.post(f"/inventory/{CID}/equip", json={"item_id": loot["chest"].id})
        assert resp.status_code == 400
        assert resp.json()["detail"] == choice_chest.MSG_CHEST_FAST_SLOT
        assert _bag(db, loot["chest"].id) == 1


class TestAccounting:
    def test_open_removes_the_counted_chest_and_grants_an_unlimited_copy(self, player, db, loot):
        row = _stack(db, loot["chest"].id, quantity=2)
        chest = db.query(Items).get(loot["chest"].id)
        assert copies.count_live_copies(db, chest) == 2
        assert _open(player, row.id, loot["sword"].id).status_code == 200
        db.expire_all()
        assert copies.count_live_copies(db, db.query(Items).get(loot["chest"].id)) == 1
        sword = db.query(Items).get(loot["sword"].id)
        assert sword.max_copies is None and copies.count_live_copies(db, sword) == 1

    def test_chest_from_loot_arrives_identified(self, client, db, loot):
        resp = client.post(f"/inventory/internal/characters/{CID}/items", headers=_HEADERS, json={
            "item_id": loot["chest"].id, "quantity": 2, "as_loot": True, "check_copies": True})
        assert resp.status_code == 200, resp.text
        rows = db.query(CharacterInventory).filter_by(character_id=CID, item_id=loot["chest"].id).all()
        assert [(r.quantity, r.is_identified) for r in rows] == [(2, True)]
        assert crud.loot_arrives_unidentified(db.query(Items).get(loot["chest"].id)) is False


# ── Migration ────────────────────────────────────────────────────────────────────────────────────────────────

_VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


def _load(filename):
    spec = importlib.util.spec_from_file_location(filename[:-3], os.path.join(_VERSIONS, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration:
    def test_single_head_is_046(self):
        revisions, downs = set(), set()
        for name in os.listdir(_VERSIONS):
            if name.endswith(".py"):
                mod = _load(name)
                revisions.add(mod.revision)
                if mod.down_revision:
                    downs.add(mod.down_revision)
        assert revisions - downs == {"046_choice_chest"}

    def test_revision_fits_the_version_column(self):
        mod = _load("046_choice_chest.py")
        assert mod.revision == "046_choice_chest" and len(mod.revision) <= 32
        assert mod.down_revision == "045_item_origin_region"

    def test_upgrade_and_downgrade_on_sqlite(self):
        from alembic.migration import MigrationContext
        from alembic.operations import Operations
        from sqlalchemy import create_engine, inspect

        engine = create_engine("sqlite://")
        mod = _load("046_choice_chest.py")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)"))
            ctx = MigrationContext.configure(conn)
            with patch.object(mod, "op", Operations(ctx)):
                mod.upgrade()
                mod.upgrade()  # idempotent
                insp = inspect(conn)
                assert "is_choice_chest" in {c["name"] for c in insp.get_columns("items")}
                assert "item_choice_options" in insp.get_table_names()
                mod.downgrade()
                insp = inspect(conn)
                assert "is_choice_chest" not in {c["name"] for c in insp.get_columns("items")}
                assert "item_choice_options" not in insp.get_table_names()
