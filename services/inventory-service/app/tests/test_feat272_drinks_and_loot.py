"""
FEAT-272 — drinks (own satiety slot) and unidentified rare+ loot (inventory-service).

Drinks:
  * items.is_drink: only on food (ItemCreate validator), cleared when the item
    stops being food (PUT), read back on public/admin bodies;
  * eat-food sends kind='drink' / 'food' to character-attributes-service and
    answers «Вы выпили…»; a 409 «Вы уже напились» passes through, item kept;
  * the camp backpack lists is_drink;
  * migration 041 chain.
Unidentified loot:
  * crud.loot_arrives_unidentified — rare+ gear only;
  * internal grant with as_loot=true: rare+ gear unidentified, common / non-gear
    identified, without the flag identified; the admin route ignores the flag;
  * stacking never merges unidentified rows with identified ones (grant,
    return_item_to_inventory, _add_items_to_inventory);
  * an unidentified row cannot be equipped (the item_id fallback picks an
    identified copy first), traded, sold / dropped (DELETE identified_only);
  * identification with a scroll of the right level, refused with a weak one.
"""

import importlib.util
import os
from unittest.mock import MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text

import auth_http
import crud
import models
import schemas
from auth_http import UserRead, get_current_user_via_http

_TOKEN = "test-internal-token"
_INTERNAL = {"X-Internal-Token": _TOKEN}

CID = 1
DRINK_ID = 400
FOOD_ID = 401
RARE_SWORD = 410
COMMON_SWORD = 411
EPIC_RING = 412
RARE_HERB = 413
STACK_RARE_BELT = 414
SCROLL_1 = 420
SCROLL_2 = 421


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", _TOKEN)


def _resp(status, body):
    r = MagicMock(spec=httpx.Response)
    r.status_code = status
    r.json.return_value = body
    r.text = str(body)
    return r


def _satiety(kind):
    return {
        "satiety": {
            "kind": kind, "item_id": DRINK_ID, "source_item_name": "Ячменный чай", "rarity": "common",
            "regen_bonus_percent": 25, "modifiers": {}, "started_at": "2026-12-31T10:00:00",
            "expires_at": "2027-01-01T10:00:00", "remaining_seconds": 86400,
        },
        "stats_changed": False,
    }


def _item(item_id, name, item_type, rarity, **kw):
    base = dict(id=item_id, name=name, item_level=1, item_type=item_type, item_rarity=rarity,
                max_stack_size=1, is_unique=False)
    base.update(kw)
    return models.Items(**base)


@pytest.fixture()
def env(client, db_session):
    from main import app

    db = db_session
    db.execute(text("DROP TABLE IF EXISTS characters"))
    db.execute(text(
        "CREATE TABLE characters (id INTEGER PRIMARY KEY, level INTEGER DEFAULT 1, user_id INTEGER, "
        "name TEXT, id_class INTEGER, is_npc INTEGER DEFAULT 0, current_location_id INTEGER)"
    ))
    db.execute(text("INSERT INTO characters (id, user_id, name, level) VALUES (1, 1, 'Hero', 30), (2, 99, 'Other', 30)"))
    db.execute(text("DROP TABLE IF EXISTS dungeon_sessions"))
    db.execute(text(
        "CREATE TABLE dungeon_sessions (id INTEGER PRIMARY KEY, leader_character_id INTEGER, "
        "status TEXT, started_at TIMESTAMP, finished_at TIMESTAMP)"
    ))
    db.add_all([
        _item(DRINK_ID, "Ячменный чай", "consumable", "common", max_stack_size=20, is_food=True, is_drink=True),
        _item(FOOD_ID, "Похлёбка", "consumable", "common", max_stack_size=20, is_food=True),
        _item(RARE_SWORD, "Клинок рассвета", "weapon", "rare"),
        _item(COMMON_SWORD, "Ржавый меч", "weapon", "common"),
        _item(EPIC_RING, "Кольцо бездны", "ring", "epic"),
        _item(RARE_HERB, "Лунная трава", "resource", "rare", max_stack_size=50),
        _item(STACK_RARE_BELT, "Пояс стаей", "belt", "rare", max_stack_size=5),
        _item(SCROLL_1, "Свиток опознания I", "scroll", "common", max_stack_size=10, identify_level=1),
        _item(SCROLL_2, "Свиток опознания II", "scroll", "rare", max_stack_size=10, identify_level=2),
    ])
    db.commit()
    user = UserRead(id=1, username="hero", role="user", permissions=[])
    app.dependency_overrides[get_current_user_via_http] = lambda: user
    yield {"client": client, "db": db}
    app.dependency_overrides.pop(get_current_user_via_http, None)
    db.execute(text("DROP TABLE IF EXISTS characters"))
    db.execute(text("DROP TABLE IF EXISTS dungeon_sessions"))
    db.commit()


def _rows(db, item_id, cid=CID):
    db.expire_all()
    return (db.query(models.CharacterInventory)
            .filter_by(character_id=cid, item_id=item_id)
            .order_by(models.CharacterInventory.id).all())


def _grant(env, item_id, quantity=1, **extra):
    return env["client"].post(
        f"/inventory/internal/characters/{CID}/items",
        json={"item_id": item_id, "quantity": quantity, **extra},
        headers=_INTERNAL,
    )


# ===========================================================================
# Drinks
# ===========================================================================

def _create_payload(**kw):
    body = {"name": "Сакэ", "item_level": 1, "item_type": "consumable", "item_rarity": "common",
            "max_stack_size": 10, "is_unique": False, "description": "", "is_food": True, "is_drink": True}
    body.update(kw)
    return body


class TestDrinkFlagValidation:
    def test_drink_on_food_is_valid(self):
        item = schemas.ItemCreate(**_create_payload())
        assert item.is_food and item.is_drink

    def test_drink_without_food_is_refused(self):
        with pytest.raises(ValidationError) as exc:
            schemas.ItemCreate(**_create_payload(is_food=False))
        assert "Напитком может быть только еда" in str(exc.value)

    def test_drink_defaults_to_false(self):
        assert schemas.ItemCreate(**_create_payload(is_drink=False)).is_drink is False
        body = _create_payload()
        body.pop("is_drink")
        assert schemas.ItemCreate(**body).is_drink is False

    def test_internal_item_body_carries_is_drink(self, env):
        resp = env["client"].get(f"/inventory/internal/items/{DRINK_ID}", headers=_INTERNAL)
        assert resp.status_code == 200, resp.text
        assert resp.json()["is_drink"] is True


class TestDrinkEndpoints:
    def _eat(self, env, row_id):
        return env["client"].post(f"/inventory/{CID}/eat-food", json={"inventory_item_id": row_id})

    def test_drink_sends_kind_drink_and_answers_drank(self, env):
        db = env["db"]
        row = models.CharacterInventory(character_id=CID, item_id=DRINK_ID, quantity=2)
        db.add(row)
        db.commit()
        with patch("main.httpx.post", return_value=_resp(201, _satiety("drink"))) as post:
            resp = self._eat(env, row.id)
        assert resp.status_code == 200, resp.text
        assert post.call_args.kwargs["json"]["kind"] == "drink"
        assert resp.json()["message"] == "Вы выпили: Ячменный чай. Напиток действует 24 ч"
        assert resp.json()["satiety"]["kind"] == "drink"
        assert _rows(db, DRINK_ID)[0].quantity == 1

    def test_food_sends_kind_food(self, env):
        db = env["db"]
        row = models.CharacterInventory(character_id=CID, item_id=FOOD_ID, quantity=1)
        db.add(row)
        db.commit()
        with patch("main.httpx.post", return_value=_resp(201, _satiety("food"))) as post:
            resp = self._eat(env, row.id)
        assert resp.status_code == 200, resp.text
        assert post.call_args.kwargs["json"]["kind"] == "food"
        assert resp.json()["message"].startswith("Вы поели: Похлёбка")

    def test_drink_slot_taken_409_item_kept(self, env):
        db = env["db"]
        row = models.CharacterInventory(character_id=CID, item_id=DRINK_ID, quantity=2)
        db.add(row)
        db.commit()
        with patch("main.httpx.post", return_value=_resp(409, {"detail": "Вы уже напились"})):
            resp = self._eat(env, row.id)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Вы уже напились"
        assert _rows(db, DRINK_ID)[0].quantity == 2

    def test_update_clears_drink_when_food_flag_goes(self, env):
        from main import app
        from auth_http import require_permission  # noqa: F401 — the dependency is overridden below
        db = env["db"]
        admin = UserRead(id=1, username="admin", role="admin", permissions=["items:update"])
        import main
        overrides = {dep: (lambda: admin) for dep in _permission_dependencies(main, "/inventory/items/{item_id}", "PUT")}
        app.dependency_overrides.update(overrides)
        try:
            body = _create_payload(name="Ячменный чай", is_food=False, is_drink=False)
            resp = env["client"].put(f"/inventory/items/{DRINK_ID}", json=body)
        finally:
            for dep in overrides:
                app.dependency_overrides.pop(dep, None)
        assert resp.status_code == 200, resp.text
        db.expire_all()
        item = db.query(models.Items).get(DRINK_ID)
        assert item.is_food is False and item.is_drink is False


def _permission_dependencies(main_module, path, method):
    """The dependency callables of a route (require_permission builds a new closure per route)."""
    for route in main_module.app.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return [d.call for d in route.dependant.dependencies if d.call is not main_module.get_db]
    raise AssertionError(f"route {method} {path} not found")


def test_migration_041_is_the_head_and_fits_the_version_column():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "041_item_is_drink.py")
    spec = importlib.util.spec_from_file_location("mig_041_item_is_drink", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "041_item_is_drink"
    assert mig.down_revision == "040_item_read_pages"
    assert len(mig.revision) <= 32


# ===========================================================================
# Unidentified loot
# ===========================================================================

class TestLootRule:
    @pytest.mark.parametrize("item_type,rarity,expected", [
        ("weapon", "rare", True), ("ring", "epic", True), ("body", "legendary", True),
        ("necklace", "mythical", True), ("cloak", "divine", True), ("head", "demonic", True),
        ("weapon", "common", False), ("resource", "rare", False), ("consumable", "epic", False),
        ("scroll", "legendary", False),
    ])
    def test_rare_plus_gear_only(self, item_type, rarity, expected):
        item = models.Items(item_type=item_type, item_rarity=rarity)
        assert crud.loot_arrives_unidentified(item) is expected


class TestLootGrant:
    def test_rare_gear_as_loot_arrives_unidentified(self, env):
        resp = _grant(env, RARE_SWORD, as_loot=True)
        assert resp.status_code == 200, resp.text
        assert resp.json()[0]["is_identified"] is False
        assert [r.is_identified for r in _rows(env["db"], RARE_SWORD)] == [False]

    def test_epic_ring_as_loot_unidentified(self, env):
        _grant(env, EPIC_RING, as_loot=True)
        assert [r.is_identified for r in _rows(env["db"], EPIC_RING)] == [False]

    def test_common_gear_as_loot_identified(self, env):
        _grant(env, COMMON_SWORD, as_loot=True)
        assert [r.is_identified for r in _rows(env["db"], COMMON_SWORD)] == [True]

    def test_rare_resource_as_loot_identified(self, env):
        _grant(env, RARE_HERB, quantity=3, as_loot=True)
        assert [r.is_identified for r in _rows(env["db"], RARE_HERB)] == [True]

    def test_without_flag_identified(self, env):
        """Quest rewards, shops, crafting, couriers — every other grant."""
        _grant(env, RARE_SWORD)
        assert [r.is_identified for r in _rows(env["db"], RARE_SWORD)] == [True]

    def test_admin_route_ignores_the_flag(self, env):
        from main import app
        import main
        admin = UserRead(id=1, username="admin", role="admin", permissions=["items:update"])
        overrides = {dep: (lambda: admin)
                     for dep in _permission_dependencies(main, "/inventory/{character_id}/items", "POST")}
        app.dependency_overrides.update(overrides)
        try:
            resp = env["client"].post(f"/inventory/{CID}/items",
                                      json={"item_id": RARE_SWORD, "quantity": 1, "as_loot": True})
        finally:
            for dep in overrides:
                app.dependency_overrides.pop(dep, None)
        assert resp.status_code == 200, resp.text
        assert [r.is_identified for r in _rows(env["db"], RARE_SWORD)] == [True]

    def test_loot_does_not_stack_onto_identified_rows(self, env):
        db = env["db"]
        db.add(models.CharacterInventory(character_id=CID, item_id=STACK_RARE_BELT, quantity=2, is_identified=True))
        db.commit()
        _grant(env, STACK_RARE_BELT, quantity=2, as_loot=True)
        rows = _rows(db, STACK_RARE_BELT)
        assert [(r.quantity, r.is_identified) for r in rows] == [(2, True), (2, False)]

    def test_identified_grant_does_not_stack_onto_unidentified_rows(self, env):
        db = env["db"]
        db.add(models.CharacterInventory(character_id=CID, item_id=STACK_RARE_BELT, quantity=1, is_identified=False))
        db.commit()
        _grant(env, STACK_RARE_BELT, quantity=2)
        rows = _rows(db, STACK_RARE_BELT)
        assert [(r.quantity, r.is_identified) for r in rows] == [(1, False), (2, True)]

    def test_loot_stacks_with_unidentified_rows(self, env):
        db = env["db"]
        db.add(models.CharacterInventory(character_id=CID, item_id=STACK_RARE_BELT, quantity=1, is_identified=False))
        db.commit()
        _grant(env, STACK_RARE_BELT, quantity=2, as_loot=True)
        assert [(r.quantity, r.is_identified) for r in _rows(db, STACK_RARE_BELT)] == [(3, False)]

    def test_return_and_add_helpers_skip_unidentified_stacks(self, env):
        db = env["db"]
        db.add(models.CharacterInventory(character_id=CID, item_id=STACK_RARE_BELT, quantity=1, is_identified=False))
        db.commit()
        item = db.query(models.Items).get(STACK_RARE_BELT)
        crud.return_item_to_inventory(db, CID, item)
        crud._add_items_to_inventory(db, CID, STACK_RARE_BELT, 1)
        db.commit()
        rows = _rows(db, STACK_RARE_BELT)
        assert [(r.quantity, r.is_identified) for r in rows] == [(1, False), (2, True)]


class TestUnidentifiedBehaviour:
    def _unidentified(self, db, item_id=RARE_SWORD):
        row = models.CharacterInventory(character_id=CID, item_id=item_id, quantity=1, is_identified=False)
        db.add(row)
        db.commit()
        return row

    def test_cannot_be_equipped(self, env):
        row = self._unidentified(env["db"])
        resp = env["client"].post(f"/inventory/{CID}/equip",
                                  json={"item_id": RARE_SWORD, "inventory_item_id": row.id})
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Предмет не опознан"

    def test_equip_by_item_id_prefers_an_identified_copy(self, env):
        db = env["db"]
        self._unidentified(db)
        db.add(models.CharacterInventory(character_id=CID, item_id=RARE_SWORD, quantity=1, is_identified=True))
        db.commit()
        with patch("main.apply_modifiers_in_attributes_service", return_value=None), \
                patch("main._reconcile_perks_async", return_value=None):
            resp = env["client"].post(f"/inventory/{CID}/equip", json={"item_id": RARE_SWORD})
        assert resp.status_code != 400 or resp.json().get("detail") != "Предмет не опознан", resp.text
        # Whatever the rest of the equip flow did, the unidentified copy is still in the bag.
        assert [r.is_identified for r in _rows(db, RARE_SWORD)].count(False) == 1

    def test_cannot_be_sold_or_dropped(self, env):
        self._unidentified(env["db"])
        resp = env["client"].delete(f"/inventory/{CID}/items/{RARE_SWORD}?quantity=1&identified_only=true")
        assert resp.status_code == 400
        assert "Неопознанный предмет" in resp.json()["detail"]
        assert len(_rows(env["db"], RARE_SWORD)) == 1

    def test_identified_only_takes_the_identified_copy(self, env):
        db = env["db"]
        self._unidentified(db)
        db.add(models.CharacterInventory(character_id=CID, item_id=RARE_SWORD, quantity=1, is_identified=True))
        db.commit()
        resp = env["client"].delete(f"/inventory/{CID}/items/{RARE_SWORD}?quantity=1&identified_only=true")
        assert resp.status_code == 200, resp.text
        assert [r.is_identified for r in _rows(db, RARE_SWORD)] == [False]

    def test_identified_only_missing_item_is_still_404(self, env):
        resp = env["client"].delete(f"/inventory/{CID}/items/{RARE_SWORD}?quantity=1&identified_only=true")
        assert resp.status_code == 404

    def test_plain_discard_still_removes_it(self, env):
        self._unidentified(env["db"])
        resp = env["client"].delete(f"/inventory/{CID}/items/{RARE_SWORD}?quantity=1")
        assert resp.status_code == 200
        assert _rows(env["db"], RARE_SWORD) == []

    def test_cannot_be_traded(self, env):
        db = env["db"]
        self._unidentified(db)
        entry = schemas.TradeItemEntry(item_id=RARE_SWORD, quantity=1)
        assert "Недостаточно" in (crud.verify_item_ownership(db, CID, [entry]) or "")
        crud._remove_items_from_inventory(db, CID, RARE_SWORD, 1)
        db.commit()
        assert len(_rows(db, RARE_SWORD)) == 1

    def test_identify_with_a_matching_scroll(self, env):
        db = env["db"]
        row = self._unidentified(db, EPIC_RING)
        db.add(models.CharacterInventory(character_id=CID, item_id=SCROLL_2, quantity=2))
        db.commit()
        resp = env["client"].post(f"/inventory/{CID}/identify", json={"inventory_item_id": row.id})
        assert resp.status_code == 200, resp.text
        assert resp.json()["item_name"] == "Кольцо бездны"
        db.expire_all()
        assert db.query(models.CharacterInventory).get(row.id).is_identified is True
        assert _rows(db, SCROLL_2)[0].quantity == 1

    def test_identify_refused_with_a_weak_scroll(self, env):
        db = env["db"]
        row = self._unidentified(db, EPIC_RING)  # epic needs level 2
        db.add(models.CharacterInventory(character_id=CID, item_id=SCROLL_1, quantity=1))
        db.commit()
        resp = env["client"].post(f"/inventory/{CID}/identify", json={"inventory_item_id": row.id})
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Нет подходящего свитка идентификации для этой редкости"
        db.expire_all()
        assert db.query(models.CharacterInventory).get(row.id).is_identified is False
        assert _rows(db, SCROLL_1)[0].quantity == 1

    def test_identify_foreign_row_404(self, env):
        db = env["db"]
        row = models.CharacterInventory(character_id=2, item_id=RARE_SWORD, quantity=1, is_identified=False)
        db.add(row)
        db.commit()
        resp = env["client"].post(f"/inventory/{CID}/identify", json={"inventory_item_id": row.id})
        assert resp.status_code == 404
