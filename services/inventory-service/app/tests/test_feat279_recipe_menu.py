"""FEAT-279: recipe menu data.

- `GET /inventory/crafting/{cid}/recipes` — `result_item` carries the menu hint fields
  (`crud.RECIPE_RESULT_MENU_FIELDS`: level, food/drink, consumable action, weapon/armour subclass,
  resource subcategory, the four recoveries, `origin_region_id`) with the stored values;
- `items.origin_region_id` («Край происхождения»): create / update / clear / keep on a partial PUT,
  read back in the admin body, non-positive ids rejected with a Russian message;
- migration `045_item_origin_region` adds / drops exactly one nullable column (real Alembic
  `Operations` on SQLite), revision id within 32 characters.
"""

import importlib.util
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.pool import StaticPool

import crud
import models
import schemas
from auth_http import UserRead, get_current_user_via_http
from tests.test_crafting import (
    _add_ingredient,
    _add_inventory,
    _assign_profession,
    _create_characters_table,
    _create_profession,
    _create_rank,
    _create_recipe,
    _insert_character,
    _learn_recipe,
)

HEADERS = {"Authorization": "Bearer admin-token"}
ADMIN = {"id": 1, "username": "admin", "role": "admin",
         "permissions": ["items:create", "items:update", "items:read"]}
PLAYER = UserRead(id=1, username="player1", role="user", permissions=[])
REGION_ID = 12
OTHER_REGION_ID = 7


def _auth_ok():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = ADMIN
    return resp


def _body(**overrides):
    body = {
        "name": "Свиная рулька с кислой капустой",
        "item_level": 1,
        "item_type": "consumable",
        "item_rarity": "common",
        "max_stack_size": 10,
        "is_unique": False,
        "is_food": True,
    }
    body.update(overrides)
    return body


def _post(client, body):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.post("/inventory/items", json=body, headers=HEADERS)


def _put(client, item_id, body):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.put(f"/inventory/items/{item_id}", json=body, headers=HEADERS)


def _admin_get(client, item_id):
    with patch("auth_http.requests.get", return_value=_auth_ok()):
        return client.get(f"/inventory/admin/items/{item_id}", headers=HEADERS)


def _stored(db, item_id):
    db.expire_all()
    return db.query(models.Items).get(item_id).origin_region_id


# ===========================================================================
# 1. Recipe list: result-item menu fields
# ===========================================================================

@pytest.fixture()
def menu_env(client, db_session):
    _create_characters_table(db_session)
    _insert_character(db_session, 1, user_id=1, name="Cook")
    prof = _create_profession(db_session, 3, "Повар", "cook")
    _create_rank(db_session, profession_id=prof.id, rank_number=1)

    dish = models.Items(
        id=60, name="Светлое пиво Хопфенау (особое)", item_level=20, item_type="consumable",
        item_rarity="rare", max_stack_size=10, is_unique=False, is_food=True, is_drink=True,
        health_recovery=15, stamina_recovery=4, origin_region_id=REGION_ID,
    )
    sword = models.Items(
        id=61, name="Меч наёмника", item_level=5, item_type="weapon", item_rarity="common",
        max_stack_size=1, is_unique=False, weapon_subclass="sword",
    )
    barley = models.Items(
        id=62, name="Ячмень", item_level=1, item_type="resource", item_rarity="common",
        max_stack_size=99, is_unique=False, resource_subcategory="ingredient",
    )
    db_session.add_all([dish, sword, barley])
    db_session.flush()

    beer = _create_recipe(db_session, name="Светлое пиво (особое)", profession_id=prof.id, result_item_id=dish.id)
    forge = _create_recipe(db_session, name="Меч наёмника", profession_id=prof.id, result_item_id=sword.id)
    _add_ingredient(db_session, beer.id, barley.id, 2)
    _assign_profession(db_session, 1, prof.id)
    _learn_recipe(db_session, 1, beer.id)
    _learn_recipe(db_session, 1, forge.id)
    _add_inventory(db_session, 1, barley.id, 5)
    db_session.commit()

    from main import app
    app.dependency_overrides[get_current_user_via_http] = lambda: PLAYER
    yield {"client": client, "beer": beer, "forge": forge}
    app.dependency_overrides.pop(get_current_user_via_http, None)


class TestRecipeResultFields:

    def test_field_list(self):
        assert crud.RECIPE_RESULT_MENU_FIELDS == (
            "item_level", "is_food", "is_drink", "consumable_action", "weapon_subclass", "armor_subclass",
            "resource_subcategory", "health_recovery", "mana_recovery", "energy_recovery", "stamina_recovery",
            "origin_region_id",
        )

    def test_recipe_list_carries_the_stored_values(self, menu_env):
        resp = menu_env["client"].get("/inventory/crafting/1/recipes")
        assert resp.status_code == 200, resp.text
        by_id = {r["id"]: r for r in resp.json()}

        beer = by_id[menu_env["beer"].id]["result_item"]
        assert beer["item_level"] == 20
        assert beer["is_food"] is True and beer["is_drink"] is True
        assert beer["health_recovery"] == 15 and beer["stamina_recovery"] == 4
        assert beer["origin_region_id"] == REGION_ID
        assert beer["item_rarity"] == "rare"

        sword = by_id[menu_env["forge"].id]["result_item"]
        assert sword["weapon_subclass"] == "sword"
        assert sword["origin_region_id"] is None
        assert sword["is_drink"] is False
        for field in crud.RECIPE_RESULT_MENU_FIELDS:
            assert field in sword

    def test_missing_result_item_keeps_every_key(self):
        recipe = SimpleNamespace(
            id=1, name="Пропавший рецепт", description=None, profession_id=3, profession=None,
            required_rank=1, result_item=None, result_quantity=1, rarity="common", icon=None,
            xp_reward=None, ingredients=[],
        )
        out = crud._build_recipe_out(MagicMock(), recipe, 1, 3, 1)
        assert out["result_item"]["name"] == "???"
        for field in crud.RECIPE_RESULT_MENU_FIELDS:
            assert out["result_item"][field] is None


# ===========================================================================
# 2. items.origin_region_id through the item editor
# ===========================================================================

class TestOriginRegionField:

    def test_validator_rejects_non_positive(self):
        for bad in (0, -3):
            with pytest.raises(ValidationError) as exc:
                schemas.ItemCreate(**_body(origin_region_id=bad))
            assert schemas.MSG_ORIGIN_REGION_INVALID in str(exc.value)
        assert schemas.ItemCreate(**_body(origin_region_id=None)).origin_region_id is None

    def test_create_and_read_back(self, client, db_session):
        resp = _post(client, _body(origin_region_id=REGION_ID))
        assert resp.status_code in (200, 201), resp.text
        item_id = resp.json()["id"]
        assert resp.json()["origin_region_id"] == REGION_ID
        assert _stored(db_session, item_id) == REGION_ID
        assert _admin_get(client, item_id).json()["origin_region_id"] == REGION_ID

    def test_default_is_null(self, client, db_session):
        item_id = _post(client, _body()).json()["id"]
        assert _stored(db_session, item_id) is None

    def test_update_change_keep_and_clear(self, client, db_session):
        item_id = _post(client, _body(origin_region_id=REGION_ID)).json()["id"]

        resp = _put(client, item_id, _body(origin_region_id=OTHER_REGION_ID))
        assert resp.status_code == 200, resp.text
        assert _stored(db_session, item_id) == OTHER_REGION_ID

        resp = _put(client, item_id, _body(description="Без ключа края"))
        assert resp.status_code == 200, resp.text
        assert _stored(db_session, item_id) == OTHER_REGION_ID

        resp = _put(client, item_id, _body(origin_region_id=None))
        assert resp.status_code == 200, resp.text
        assert _stored(db_session, item_id) is None

    def test_update_with_invalid_id_is_422_and_row_untouched(self, client, db_session):
        item_id = _post(client, _body(origin_region_id=REGION_ID)).json()["id"]
        resp = _put(client, item_id, _body(origin_region_id=0))
        assert resp.status_code == 422
        assert _stored(db_session, item_id) == REGION_ID


# ===========================================================================
# 3. Migration 045
# ===========================================================================

_VERSIONS_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "alembic", "versions"))
_MIGRATION = "045_item_origin_region.py"


def _load(filename):
    path = os.path.join(_VERSIONS_DIR, filename)
    spec = importlib.util.spec_from_file_location(filename[:-3], path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def migration_db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    conn = engine.connect()
    conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)"))
    conn.execute(text("INSERT INTO items (name) VALUES ('Похлёбка из репы')"))
    conn.commit()
    mod = _load(_MIGRATION)
    mod.op = Operations(MigrationContext.configure(conn))
    yield conn, mod
    conn.close()
    engine.dispose()


def _cols(conn):
    return {c["name"]: c for c in inspect(conn).get_columns("items")}


class TestMigration:

    def test_revision_chain(self):
        mod = _load(_MIGRATION)
        assert mod.revision == "045_item_origin_region"
        assert mod.down_revision == "044_item_copies_pvp_bonus"
        assert len(mod.revision) <= 32

    def test_upgrade_downgrade_upgrade(self, migration_db):
        conn, mod = migration_db
        mod.upgrade()
        conn.commit()
        cols = _cols(conn)
        assert cols["origin_region_id"]["nullable"] is True
        assert conn.execute(text("SELECT origin_region_id FROM items")).scalar() is None

        mod.upgrade()  # idempotent
        conn.commit()

        mod.downgrade()
        conn.commit()
        assert "origin_region_id" not in _cols(conn)
        assert conn.execute(text("SELECT COUNT(*) FROM items")).scalar() == 1

        mod.upgrade()
        conn.commit()
        assert "origin_region_id" in _cols(conn)
