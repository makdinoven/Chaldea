"""FEAT-280: a recipe item carries the icon / name of the item its recipe produces.

`Items.recipe_result_image` / `recipe_result_name` are correlated scalar subqueries
(`models._recipe_result_column`), so they ride in the same SELECT as the item:

- `GET /inventory/items`, `GET /inventory/{cid}/items`, `GET /inventory/internal/items/{id}`
  return them for a recipe item and NULL for every other item;
- a recipe whose result has no picture gives NULL image but still the name;
- listing many recipe items costs one item SELECT, not one extra query per item (no N+1).
"""

from sqlalchemy import event

import models
from tests.test_crafting import _add_inventory, _create_item, _create_profession, _create_recipe


def _recipe_item(db, item_id, recipe_id, name="Рецепт: Железный меч"):
    item = _create_item(db, item_id, name, item_type="recipe", max_stack=1)
    item.image = "generic_scroll.png"
    item.blueprint_recipe_id = recipe_id
    db.flush()
    return item


def _seed(db):
    _create_profession(db)
    sword = _create_item(db, 50, "Железный меч", item_type="main_weapon", max_stack=1)
    sword.image = "iron_sword.png"
    _create_item(db, 60, "Деревянный щит", item_type="shield", max_stack=1)  # no picture
    recipe = _create_recipe(db, name="Железный меч", result_item_id=50)
    bare_recipe = _create_recipe(db, name="Деревянный щит", result_item_id=60)
    _recipe_item(db, 100, recipe.id)
    _recipe_item(db, 101, bare_recipe.id, name="Рецепт: Деревянный щит")
    _create_item(db, 70, "Железная руда")
    db.commit()


def test_items_list_carries_recipe_result(client, db_session):
    _seed(db_session)
    resp = client.get("/inventory/items", params={"page_size": 100})
    assert resp.status_code == 200
    by_id = {row["id"]: row for row in resp.json()}
    assert (by_id[100]["recipe_result_image"], by_id[100]["recipe_result_name"]) == (
        "iron_sword.png", "Железный меч")
    # the result has no picture: no badge image, the name stays for the tooltip
    assert (by_id[101]["recipe_result_image"], by_id[101]["recipe_result_name"]) == (None, "Деревянный щит")
    # non-recipe items: nothing
    for item_id in (50, 60, 70):
        assert by_id[item_id]["recipe_result_image"] is None
        assert by_id[item_id]["recipe_result_name"] is None


def test_internal_item_template_carries_recipe_result(client, db_session):
    """The NPC shop preview (locations-service) reads this template and passes the fields through."""
    _seed(db_session)
    from auth_http import verify_internal_token
    from main import app

    app.dependency_overrides[verify_internal_token] = lambda: None
    try:
        resp = client.get("/inventory/internal/items/100")
    finally:
        app.dependency_overrides.pop(verify_internal_token, None)
    assert resp.status_code == 200
    assert resp.json()["recipe_result_image"] == "iron_sword.png"


def test_character_inventory_carries_recipe_result(client, db_session, private_viewer):
    _seed(db_session)
    _add_inventory(db_session, 1, 100, 1)
    _add_inventory(db_session, 1, 70, 5)
    db_session.commit()
    private_viewer(character_id=1, user_id=1)
    resp = client.get("/inventory/1/items")
    assert resp.status_code == 200
    by_item = {row["item_id"]: row["item"] for row in resp.json()}
    assert by_item[100]["recipe_result_image"] == "iron_sword.png"
    assert by_item[100]["recipe_result_name"] == "Железный меч"
    assert by_item[70]["recipe_result_image"] is None


def test_result_change_is_seen_after_refresh(db_session):
    _seed(db_session)
    db_session.query(models.Items).filter(models.Items.id == 50).update({"image": "new_sword.png"})
    db_session.commit()
    item = db_session.get(models.Items, 100)
    db_session.refresh(item)
    assert item.recipe_result_image == "new_sword.png"


def test_no_query_per_recipe_item(db_session):
    """Many recipe items load in ONE statement: the result is a subquery, not a lazy load."""
    _seed(db_session)
    for offset in range(10):
        _recipe_item(db_session, 200 + offset, 1, name=f"Рецепт {offset}")
    db_session.commit()
    db_session.expire_all()

    statements = []

    def _count(orm_execute_state):
        statements.append(orm_execute_state.statement)

    event.listen(db_session, "do_orm_execute", _count)
    try:
        items = db_session.query(models.Items).filter(models.Items.item_type == "recipe").all()
        images = [item.recipe_result_image for item in items]
    finally:
        event.remove(db_session, "do_orm_execute", _count)
    assert len(items) == 12
    assert images.count("iron_sword.png") == 11
    assert len(statements) == 1
