"""
FEAT-276 — crafting engine for the recipes/resources stage (inventory part).

Covers:
  * rank 4 «Грандмастер»: refine double chance 25 %, gem preservation, the
    rank-up loop reaching rank 4 and learning rank-4 base recipes, admin set-rank;
  * migrations 042 (rank 4) and 043 (gathering thresholds 0/25/75/150/300):
    revision chain, id length, values;
  * the update_recipe bug (ISSUES.md): an explicit `auto_learn_rank: null`
    turns a base recipe back into an item-learned one and creates its item;
    fields that are not sent stay untouched; NOT NULL fields ignore null;
  * optional `recipe_item_price` on recipe create / update.
"""

import importlib.util
import os

import pytest

import crud
import models
from auth_http import get_current_user_via_http, UserRead
from main import app
from tests.feat165_helpers import (
    ensure_characters, seed_professions, assign_profession, make_item,
    make_recipe, learned_recipe_ids, profession_state, PROF_ID,
)

RESULT = 300
INGREDIENT = 301
RANKS_WITH_GRANDMASTER = {
    1: ("Ученик", 0), 2: ("Подмастерье", 20), 3: ("Мастер", 100), 4: ("Грандмастер", 600),
}
ADMIN = UserRead(
    id=5, username="admin", role="admin",
    permissions=["professions:read", "professions:create", "professions:update",
                 "professions:delete", "professions:manage"],
)
_VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


def _load_migration(filename):
    spec = importlib.util.spec_from_file_location(filename[:-3], os.path.join(_VERSIONS_DIR, filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def env(client, db_session):
    ensure_characters(db_session)
    seed_professions(db_session, ranks=RANKS_WITH_GRANDMASTER)
    make_item(db_session, RESULT, "Зелье", item_type="consumable")
    make_item(db_session, INGREDIENT, "Трава")
    app.dependency_overrides[get_current_user_via_http] = lambda: ADMIN
    yield {"client": client, "db": db_session}
    app.dependency_overrides.pop(get_current_user_via_http, None)


def _recipe_item(db, recipe_id):
    db.expire_all()
    return (
        db.query(models.Items)
        .filter(models.Items.blueprint_recipe_id == recipe_id, models.Items.item_type == "recipe")
        .first()
    )


# ===========================================================================
# 1. Rank 4 perks
# ===========================================================================

class TestGrandmasterPerks:

    @pytest.mark.parametrize("rank,expected", [(3, 0.20), (4, 0.25), (5, 0.25)])
    def test_refine_double_chance(self, rank, expected):
        assert crud.refine_double_chance(rank) == expected

    @pytest.mark.parametrize("rank,expected", [(0, 10), (1, 10), (3, 70), (4, 90), (5, 90)])
    def test_gem_preservation(self, rank, expected):
        assert crud.gem_preservation_pct(rank) == expected


class TestGrandmasterRankUp:

    def test_award_reaches_rank_4_and_learns_its_base_recipe(self, env):
        db = env["db"]
        make_recipe(db, 10, "alchemist", RESULT, auto_learn_rank=4, required_rank=4, name="Эликсир")
        assign_profession(db, 1, "alchemist", rank=3, experience=550)
        cp = crud.get_character_profession(db, 1)

        result = crud.award_profession_xp(db, cp, 50)
        db.commit()

        assert result["rank_up"] is True
        assert result["new_rank_name"] == "Грандмастер"
        assert profession_state(db, 1) == (4, 600)
        assert learned_recipe_ids(db, 1) == [10]

    def test_rank_4_is_the_top(self, env):
        db = env["db"]
        assign_profession(db, 1, "alchemist", rank=4, experience=600)
        cp = crud.get_character_profession(db, 1)
        result = crud.award_profession_xp(db, cp, 10_000)
        db.commit()
        assert result["rank_up"] is False
        assert profession_state(db, 1)[0] == 4

    def test_admin_set_rank_4(self, env):
        db, client = env["db"], env["client"]
        assign_profession(db, 1, "alchemist", rank=1)
        resp = client.post("/inventory/admin/professions/1/set-rank", json={"rank_number": 4})
        assert resp.status_code == 200, resp.text
        assert resp.json()["rank_name"] == "Грандмастер"

    def test_admin_creates_rank_4_recipe(self, env):
        resp = env["client"].post("/inventory/admin/recipes", json={
            "name": "Эликсир грандмастера", "profession_id": PROF_ID["alchemist"],
            "required_rank": 4, "result_item_id": RESULT,
            "ingredients": [{"item_id": INGREDIENT, "quantity": 1}],
        })
        assert resp.status_code == 201, resp.text
        assert resp.json()["required_rank"] == 4


# ===========================================================================
# 2. Migrations
# ===========================================================================

class TestMigrations:

    def test_042_chain_and_values(self):
        mig = _load_migration("042_grandmaster_rank.py")
        assert mig.revision == "042_grandmaster_rank"
        assert mig.down_revision == "041_item_is_drink"
        assert len(mig.revision) <= 32
        assert mig.GRANDMASTER_RANK == 4
        assert mig.GRANDMASTER_NAME == "Грандмастер"
        assert mig.GRANDMASTER_XP == 6000

    def test_043_chain_and_thresholds(self):
        mig = _load_migration("043_gather_rank_thresholds.py")
        assert mig.revision == "043_gather_rank_thresholds"
        assert mig.down_revision == "042_grandmaster_rank"
        assert len(mig.revision) <= 32
        assert mig.NEW_THRESHOLDS == {1: 0, 2: 25, 3: 75, 4: 150, 5: 300}
        assert mig.OLD_THRESHOLDS == {1: 0, 2: 10, 3: 25, 4: 50, 5: 100}

    def test_043_is_the_only_head(self):
        down_revisions = set()
        revisions = set()
        for name in os.listdir(_VERSIONS_DIR):
            if not name.endswith(".py") or name.startswith("__"):
                continue
            mig = _load_migration(name)
            revisions.add(mig.revision)
            down_revisions.add(mig.down_revision)
        assert revisions - down_revisions == {"046_choice_chest"}  # FEAT-278 moved the head


# ===========================================================================
# 3. update_recipe: nullable fields (ISSUES.md bug)
# ===========================================================================

class TestUpdateRecipeNullable:

    def test_null_auto_learn_rank_makes_recipe_item_learned(self, env):
        db, client = env["db"], env["client"]
        make_recipe(db, 10, "alchemist", RESULT, auto_learn_rank=1, name="Тоник")
        assert _recipe_item(db, 10) is None

        resp = client.put("/inventory/admin/recipes/10", json={"auto_learn_rank": None})

        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["auto_learn_rank"] is None
        item = _recipe_item(db, 10)
        assert item is not None
        assert item.name == "Рецепт: Тоник"
        assert data["recipe_item_id"] == item.id

    def test_setting_auto_learn_rank_removes_recipe_item(self, env):
        db, client = env["db"], env["client"]
        make_recipe(db, 10, "alchemist", RESULT, auto_learn_rank=1)
        client.put("/inventory/admin/recipes/10", json={"auto_learn_rank": None})
        assert _recipe_item(db, 10) is not None

        resp = client.put("/inventory/admin/recipes/10", json={"auto_learn_rank": 2})

        assert resp.status_code == 200, resp.text
        assert resp.json()["auto_learn_rank"] == 2
        assert _recipe_item(db, 10) is None

    def test_field_not_sent_is_untouched(self, env):
        db, client = env["db"], env["client"]
        make_recipe(db, 10, "alchemist", RESULT, auto_learn_rank=3)

        resp = client.put("/inventory/admin/recipes/10", json={"result_quantity": 2})

        assert resp.status_code == 200, resp.text
        assert resp.json()["auto_learn_rank"] == 3
        assert resp.json()["result_quantity"] == 2
        assert _recipe_item(db, 10) is None

    def test_null_clears_other_nullable_fields(self, env):
        db, client = env["db"], env["client"]
        recipe = make_recipe(db, 10, "alchemist", RESULT)
        recipe.description, recipe.xp_reward, recipe.icon = "Описание", 40, "icon.png"
        db.commit()

        resp = client.put("/inventory/admin/recipes/10",
                          json={"description": None, "xp_reward": None, "icon": None})

        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert (data["description"], data["xp_reward"], data["icon"]) == (None, None, None)

    def test_null_on_not_null_field_is_ignored(self, env):
        db, client = env["db"], env["client"]
        make_recipe(db, 10, "alchemist", RESULT, required_rank=2, name="Стойкий")

        resp = client.put("/inventory/admin/recipes/10",
                          json={"name": None, "required_rank": None, "is_active": None})

        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["name"] == "Стойкий"
        assert data["required_rank"] == 2
        assert data["is_active"] is True


# ===========================================================================
# 4. Recipe item price
# ===========================================================================

class TestRecipeItemPrice:

    def _create(self, client, **extra):
        body = {
            "name": "Похлёбка", "profession_id": PROF_ID["cook"], "result_item_id": RESULT,
            "ingredients": [{"item_id": INGREDIENT, "quantity": 1}],
        }
        body.update(extra)
        return client.post("/inventory/admin/recipes", json=body)

    def test_create_with_price(self, env):
        resp = self._create(env["client"], recipe_item_price=120)
        assert resp.status_code == 201, resp.text
        data = resp.json()
        assert data["recipe_item_price"] == 120
        assert _recipe_item(env["db"], data["id"]).price == 120

    def test_create_without_price_keeps_null(self, env):
        resp = self._create(env["client"])
        assert resp.status_code == 201, resp.text
        assert resp.json()["recipe_item_price"] is None
        assert _recipe_item(env["db"], resp.json()["id"]).price is None

    def test_price_ignored_for_base_recipe(self, env):
        resp = self._create(env["client"], auto_learn_rank=1, recipe_item_price=120)
        assert resp.status_code == 201, resp.text
        assert resp.json()["recipe_item_id"] is None
        assert resp.json()["recipe_item_price"] is None

    def test_negative_price_rejected(self, env):
        resp = self._create(env["client"], recipe_item_price=-1)
        assert resp.status_code == 422

    def test_update_price_and_clear(self, env):
        client, db = env["client"], env["db"]
        recipe_id = self._create(client, recipe_item_price=120).json()["id"]

        resp = client.put(f"/inventory/admin/recipes/{recipe_id}", json={"recipe_item_price": 300})
        assert resp.status_code == 200, resp.text
        assert resp.json()["recipe_item_price"] == 300

        resp = client.put(f"/inventory/admin/recipes/{recipe_id}", json={"description": "Новое"})
        assert resp.json()["recipe_item_price"] == 300  # not sent -> kept

        resp = client.put(f"/inventory/admin/recipes/{recipe_id}", json={"recipe_item_price": None})
        assert resp.json()["recipe_item_price"] is None
        assert _recipe_item(db, recipe_id).price is None

    def test_price_applied_when_base_recipe_turns_item_learned(self, env):
        db, client = env["db"], env["client"]
        make_recipe(db, 10, "cook", RESULT, auto_learn_rank=1)
        resp = client.put("/inventory/admin/recipes/10",
                          json={"auto_learn_rank": None, "recipe_item_price": 80})
        assert resp.status_code == 200, resp.text
        assert resp.json()["recipe_item_price"] == 80
        assert _recipe_item(db, 10).price == 80
