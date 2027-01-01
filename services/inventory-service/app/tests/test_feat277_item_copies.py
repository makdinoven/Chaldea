"""FEAT-277: limited copies («Тираж», `items.max_copies`) and «Урон по игрокам» (`pvp_damage_bonus`).

Covers the live count over every holder table (gems in sockets included), the gate (`reserve_copies`: unlimited
skip, limit, force, conditional UPDATE), the internal and admin grant routes (opt-in `check_copies`, the 409 body,
admin `force`), the dungeon claim with its hold row, the admin read / recount, gathering's partial yield, the
recipe-result guards, the modifier dict and the schema validation.
"""
import json
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

import auth_http
import copies
import crud
import main
import models
import schemas
from models import CharacterInventory, EquipmentSlot, Items

_TOKEN = "test-internal-token"
_HEADERS = {"X-Internal-Token": _TOKEN}
_CID = 11

# Tables other services own that the count reads through the shared DB (absent from inventory's metadata).
_FOREIGN_DDL = [
    "CREATE TABLE IF NOT EXISTS house_furniture (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER)",
    "CREATE TABLE IF NOT EXISTS location_loot (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "quantity INTEGER)",
    "CREATE TABLE IF NOT EXISTS dungeon_session_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, item_id INTEGER, "
    "quantity INTEGER)",
]


@pytest.fixture(autouse=True)
def _internal_token(monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", _TOKEN)


@pytest.fixture()
def db(db_session):
    for ddl in _FOREIGN_DDL:
        db_session.execute(text(ddl))
    db_session.commit()
    yield db_session
    db_session.rollback()
    for table in ("house_furniture", "location_loot", "dungeon_session_inventory"):
        db_session.execute(text(f"DROP TABLE IF EXISTS {table}"))
    db_session.commit()


def _item(db, **overrides):
    defaults = dict(name="Меч Судьбы", item_level=1, item_type="weapon", item_rarity="mythical",
                    max_stack_size=1, is_unique=False, description="", price=500)
    defaults.update(overrides)
    item = Items(**defaults)
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


def _stack(db, item_id, quantity=1, cid=_CID, **extra):
    db.add(CharacterInventory(character_id=cid, item_id=item_id, quantity=quantity, **extra))
    db.commit()


def _bag(db, item_id, cid=_CID):
    db.expire_all()
    return sum(r.quantity for r in db.query(CharacterInventory).filter_by(character_id=cid, item_id=item_id))


def _grant(client, item_id, quantity=1, *, check=True, key=None, cid=_CID):
    body = {"item_id": item_id, "quantity": quantity, "check_copies": check}
    if key:
        body["operation_key"] = key
    return client.post(f"/inventory/internal/characters/{cid}/items", json=body, headers=_HEADERS)


def _live(db, item):
    db.expire_all()
    return copies.count_live_copies(db, db.query(Items).get(item.id))


# ── The live count ────────────────────────────────────────────────────────────────────────────────────────────


class TestCount:
    def test_every_holder_table_counts(self, db):
        item = _item(db, item_type="resource", max_stack_size=50)
        _stack(db, item.id, 3)
        _stack(db, item.id, 2, cid=99)
        db.add(EquipmentSlot(character_id=_CID, slot_type="head", item_id=item.id))
        db.add(models.BackpackItem(character_id=_CID, item_id=item.id, quantity=4))
        db.add(models.HouseStorageItem(house_id=1, item_id=item.id, quantity=5))
        db.commit()
        db.execute(text("INSERT INTO house_furniture (item_id) VALUES (:i), (:i)"), {"i": item.id})
        db.execute(text("INSERT INTO location_loot (item_id, quantity) VALUES (:i, 6)"), {"i": item.id})
        db.execute(text("INSERT INTO dungeon_session_inventory (item_id, quantity) VALUES (:i, 7)"), {"i": item.id})
        db.commit()
        # 3 + 2 bag, 1 worn, 4 backpack, 5 house storage, 2 furniture, 6 ground, 7 dungeon
        assert _live(db, item) == 30

    def test_auction_counts_only_active_listings_and_storage(self, db):
        item = _item(db)
        now = datetime.utcnow()
        base = dict(seller_character_id=_CID, item_id=item.id, quantity=1, start_price=10,
                    expires_at=now + timedelta(days=1))
        db.add(models.AuctionListing(status="active", **base))
        db.add(models.AuctionListing(status="sold", **base))
        db.add(models.AuctionListing(status="cancelled", **base))
        db.add(models.AuctionStorage(character_id=_CID, item_id=item.id, quantity=1, source="expired"))
        db.commit()
        assert _live(db, item) == 2

    def test_only_unexpired_holds_count(self, db):
        item = _item(db)
        now = datetime.utcnow()
        db.add(models.ItemCopyHold(item_id=item.id, quantity=2, expires_at=now + timedelta(minutes=1), created_at=now))
        db.add(models.ItemCopyHold(item_id=item.id, quantity=5, expires_at=now - timedelta(minutes=1), created_at=now))
        db.commit()
        assert _live(db, item) == 2

    def test_gems_in_sockets_count_exactly(self, db):
        gem = _item(db, name="Камень", item_type="gem", max_stack_size=10)
        other = _item(db, name="Другой", item_type="gem", max_stack_size=10)
        # an id that contains the gem's id as a substring must not count
        lookalike = int(f"{gem.id}{gem.id}")
        sword = _item(db, name="Оправа", item_type="weapon")
        _stack(db, gem.id, 2)
        _stack(db, sword.id, 1, socketed_gems=json.dumps([gem.id, None, gem.id]))
        _stack(db, sword.id, 1, socketed_gems=json.dumps([lookalike, other.id]))
        db.add(EquipmentSlot(character_id=_CID, slot_type="main_weapon", item_id=sword.id,
                             socketed_gems=json.dumps([gem.id])))
        db.add(models.HouseStorageItem(house_id=1, item_id=sword.id, quantity=1, socketed_gems=json.dumps([gem.id])))
        now = datetime.utcnow()
        db.add(models.AuctionListing(seller_character_id=_CID, item_id=sword.id, quantity=1, start_price=10,
                                     status="active", expires_at=now + timedelta(days=1),
                                     enhancement_data=json.dumps({"socketed_gems": [gem.id]})))
        db.add(models.AuctionListing(seller_character_id=_CID, item_id=sword.id, quantity=1, start_price=10,
                                     status="sold", expires_at=now + timedelta(days=1),
                                     enhancement_data=json.dumps({"socketed_gems": [gem.id]})))
        db.add(models.AuctionStorage(character_id=_CID, item_id=sword.id, quantity=1, source="expired",
                                     enhancement_data=json.dumps({"socketed_gems": [gem.id, gem.id]})))
        db.commit()
        # 2 loose + 2 in one bag sword + 1 worn + 1 house + 1 active listing + 2 auction storage (sold listing: no)
        assert _live(db, gem) == 9

    def test_non_gem_ignores_socket_json(self, db):
        sword = _item(db)
        _stack(db, sword.id, 1, socketed_gems=json.dumps([sword.id]))
        assert _live(db, sword) == 1


# ── The gate ──────────────────────────────────────────────────────────────────────────────────────────────────


class TestReserve:
    def test_unlimited_item_skips_everything(self, db):
        item = _item(db)
        assert copies.reserve_copies(db, item.id, 5) is None
        db.refresh(item)
        assert item.copies_alive == 0

    def test_within_limit_writes_the_cached_count(self, db):
        item = _item(db, max_copies=3)
        _stack(db, item.id, 1)
        assert copies.reserve_copies(db, item.id, 2) == 3
        db.commit()
        db.refresh(item)
        assert item.copies_alive == 3

    def test_past_limit_raises_with_the_figures(self, db):
        item = _item(db, max_copies=2, price=70)
        _stack(db, item.id, 2)
        with pytest.raises(copies.CopiesExhausted) as exc:
            copies.reserve_copies(db, item.id, 1)
        body = exc.value.body()
        assert body["code"] == copies.COPIES_EXHAUSTED_CODE
        assert body["price"] == 70 and body["max_copies"] == 2
        assert body["copies_in_world"] == 2 and body["requested"] == 1
        assert body["detail"] == "Этот предмет уже разошёлся по миру"

    def test_force_grants_past_the_limit(self, db):
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1)
        assert copies.reserve_copies(db, item.id, 2, force=True) == 3

    def test_conditional_update_refuses_even_with_a_stale_count(self, db, monkeypatch):
        """The UPDATE itself re-checks `max_copies >= new` — a lowered limit or a bad count never over-grants."""
        item = _item(db, max_copies=5)
        monkeypatch.setattr(copies, "count_live_copies", lambda *_a, **_k: 5)
        with pytest.raises(copies.CopiesExhausted):
            copies.reserve_copies(db, item.id, 1)
        db.rollback()
        db.refresh(item)
        assert item.copies_alive == 0

    def test_repeated_grants_stop_exactly_at_the_limit(self, db, client):
        item = _item(db, max_copies=3)
        codes = [_grant(client, item.id).status_code for _ in range(5)]
        assert codes == [200, 200, 200, 409, 409]
        assert _bag(db, item.id) == 3

    def test_destroyed_copy_frees_a_place(self, db, client):
        item = _item(db, max_copies=1)
        assert _grant(client, item.id).status_code == 200
        assert _grant(client, item.id).status_code == 409
        db.query(CharacterInventory).filter_by(item_id=item.id).delete()
        db.commit()
        assert _grant(client, item.id).status_code == 200

    def test_zero_quantity_is_not_gated(self, db):
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1)
        assert copies.reserve_copies(db, item.id, 0) is None


class TestAvailable:
    def test_partial_fit(self, db):
        item = _item(db, item_type="resource", max_stack_size=50, max_copies=5)
        _stack(db, item.id, 3)
        assert copies.available_copies(db, item.id, 4) == 2

    def test_nothing_at_the_limit(self, db):
        item = _item(db, item_type="resource", max_stack_size=50, max_copies=3)
        _stack(db, item.id, 3)
        assert copies.available_copies(db, item.id, 4) == 0

    def test_unlimited_gets_all(self, db):
        item = _item(db, item_type="resource", max_stack_size=50)
        assert copies.available_copies(db, item.id, 4) == 4


# ── Internal and admin grant routes ───────────────────────────────────────────────────────────────────────────


class TestInternalRoute:
    def test_gating_is_opt_in(self, db, client):
        """Moves (ground pickup, refunds, dungeon distribution) use the same route without `check_copies`."""
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1, cid=99)
        assert _grant(client, item.id, check=False).status_code == 200
        assert _bag(db, item.id) == 1

    def test_409_body_and_nothing_added(self, db, client):
        item = _item(db, max_copies=1, price=40)
        _stack(db, item.id, 1, cid=99)
        resp = _grant(client, item.id, 1, key="quest_reward:grant:x")
        assert resp.status_code == 409
        body = resp.json()
        assert body["code"] == "copies_exhausted"
        assert body["item_id"] == item.id and body["item_name"] == item.name
        assert body["price"] == 40 and body["max_copies"] == 1
        assert body["copies_in_world"] == 1 and body["requested"] == 1
        assert _bag(db, item.id) == 0

    def test_refused_key_is_not_burnt(self, db, client):
        """The 409 rolls the op-key receipt back: the same key succeeds once a place frees up."""
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1, cid=99)
        assert _grant(client, item.id, key="k:1").status_code == 409
        db.query(CharacterInventory).filter_by(item_id=item.id).delete()
        db.commit()
        assert _grant(client, item.id, key="k:1").status_code == 200
        assert _grant(client, item.id, key="k:1").status_code == 200  # replay adds nothing
        assert _bag(db, item.id) == 1

    def test_unlimited_item_is_never_refused(self, db, client):
        item = _item(db, item_type="resource", max_stack_size=50)
        assert _grant(client, item.id, 40).status_code == 200


class TestAdminRoute:
    def _call(self, db, item_id, force=False):
        return main.add_item_to_inventory(
            _CID, schemas.InventoryItem(item_id=item_id, quantity=1, force=force), db=db, current_user=None)

    def test_admin_gets_a_warning_409(self, db):
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1, cid=99)
        resp = self._call(db, item.id)
        assert resp.status_code == 409
        body = json.loads(resp.body)
        assert body["code"] == "copies_exhausted"
        assert body["detail"].startswith("Тираж исчерпан: в мире 1 из 1")
        assert _bag(db, item.id) == 0

    def test_admin_force_grants_past_the_limit(self, db):
        item = _item(db, max_copies=1)
        _stack(db, item.id, 1, cid=99)
        self._call(db, item.id, force=True)
        assert _bag(db, item.id) == 1
        db.refresh(item)
        assert item.copies_alive == 2


class TestClaimCopies:
    def _claim(self, client, item_id, quantity=1, headers=_HEADERS):
        return client.post(f"/inventory/internal/items/{item_id}/claim-copies", json={"quantity": quantity},
                           headers=headers)

    def test_limited_claim_writes_a_counted_hold(self, db, client):
        item = _item(db, max_copies=2)
        resp = self._claim(client, item.id)
        assert resp.status_code == 200
        assert resp.json() == {"item_id": item.id, "limited": True, "copies_alive": 1}
        assert db.query(models.ItemCopyHold).filter_by(item_id=item.id).count() == 1
        assert _live(db, item) == 1

    def test_claim_at_the_limit_is_409(self, db, client):
        item = _item(db, max_copies=1)
        assert self._claim(client, item.id).status_code == 200
        resp = self._claim(client, item.id)
        assert resp.status_code == 409 and resp.json()["code"] == "copies_exhausted"
        assert db.query(models.ItemCopyHold).filter_by(item_id=item.id).count() == 1

    def test_unlimited_claim_writes_nothing(self, db, client):
        item = _item(db)
        resp = self._claim(client, item.id)
        assert resp.status_code == 200 and resp.json()["limited"] is False
        assert db.query(models.ItemCopyHold).count() == 0

    def test_expired_holds_are_cleared(self, db, client):
        item = _item(db, max_copies=1)
        old = datetime.utcnow() - timedelta(hours=1)
        db.add(models.ItemCopyHold(item_id=item.id, quantity=1, expires_at=old, created_at=old))
        db.commit()
        assert self._claim(client, item.id).status_code == 200
        assert db.query(models.ItemCopyHold).filter_by(item_id=item.id).count() == 1

    def test_needs_the_internal_token(self, db, client):
        item = _item(db, max_copies=1)
        assert self._claim(client, item.id, headers={}).status_code in (401, 403)

    def test_missing_item_is_404(self, db, client):
        assert self._claim(client, 987654).status_code == 404


class TestAdminReadAndRecount:
    def test_read_counts_live_and_refreshes_the_cache(self, db):
        item = _item(db, max_copies=10)
        _stack(db, item.id, 1)
        _stack(db, item.id, 1, cid=99)
        view = main.admin_item_copies(item.id, db=db, current_user=None)
        assert view == {"item_id": item.id, "max_copies": 10, "copies_in_world": 2, "copies_alive": 2}

    def test_recount_all_touches_only_limited_items(self, db):
        limited = _item(db, max_copies=10)
        free = _item(db, name="Обычный")
        _stack(db, limited.id, 1)
        _stack(db, free.id, 1)
        rows = main.admin_recount_copies(schemas.ItemCopiesRecountRequest(), db=db, current_user=None)
        assert [r["item_id"] for r in rows] == [limited.id]
        assert rows[0]["copies_alive"] == 1


# ── Recipe results are never limited ──────────────────────────────────────────────────────────────────────────


class TestRecipeGuards:
    def test_limited_result_is_refused(self, db):
        item = _item(db, max_copies=3)
        with pytest.raises(HTTPException) as exc:
            main._ensure_recipe_rarity_allowed(item)
        assert exc.value.status_code == 400
        assert exc.value.detail == copies.MSG_RECIPE_RESULT_LIMITED

    def test_unlimited_result_passes(self, db):
        main._ensure_recipe_rarity_allowed(_item(db))


# ── «Урон по игрокам» and schema validation ───────────────────────────────────────────────────────────────────


class TestPvpModifier:
    def test_in_the_modifier_dict(self, db):
        item = _item(db, pvp_damage_bonus=12.5)
        assert crud.build_modifiers_dict(item)["pvp_damage_bonus"] == 12.5

    def test_negated_on_unequip(self, db):
        item = _item(db, pvp_damage_bonus=12.5)
        assert crud.build_modifiers_dict(item, negative=True)["pvp_damage_bonus"] == -12.5

    def test_absent_when_zero(self, db):
        assert "pvp_damage_bonus" not in crud.build_modifiers_dict(_item(db, pvp_damage_bonus=0))

    def test_in_the_public_item_schema(self, db):
        item = _item(db, pvp_damage_bonus=7, max_copies=4)
        out = schemas.Item.from_orm(item)
        assert out.pvp_damage_bonus == 7 and out.max_copies == 4 and out.copies_alive == 0


def _create(**fields):
    base = dict(name="x", item_level=1, item_type="weapon", item_rarity="mythical", max_stack_size=1,
                is_unique=False)
    base.update(fields)
    return schemas.ItemCreate(**base)


class TestSchemaValidation:
    @pytest.mark.parametrize("value", [0, -1, schemas.MAX_COPIES_LIMIT + 1])
    def test_bad_max_copies(self, value):
        with pytest.raises(ValidationError):
            _create(max_copies=value)

    @pytest.mark.parametrize("value", [None, 1, schemas.MAX_COPIES_LIMIT])
    def test_good_max_copies(self, value):
        assert _create(max_copies=value).max_copies == value

    @pytest.mark.parametrize("value", [-0.1, schemas.PVP_DAMAGE_BONUS_MAX + 0.1])
    def test_bad_pvp_bonus(self, value):
        with pytest.raises(ValidationError):
            _create(pvp_damage_bonus=value)

    def test_good_pvp_bonus(self):
        assert _create(pvp_damage_bonus=15).pvp_damage_bonus == 15


# ── Migration 044 ─────────────────────────────────────────────────────────────────────────────────────────────


def test_migration_044_chain():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "044_item_copies_pvp_bonus.py")
    spec = importlib.util.spec_from_file_location("mig044", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "044_item_copies_pvp_bonus"
    assert mig.down_revision == "043_gather_rank_thresholds"
    assert len(mig.revision) <= 32
