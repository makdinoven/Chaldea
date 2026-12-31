"""
FEAT-272 — drinks get their own satiety slot (character-attributes-service).

  * POST /attributes/internal/{id}/satiety with kind='drink' fills the drink slot;
    food and drink coexist, each slot refuses a second one (409, own message);
  * the drink regen bonus table (half the food one) and unknown kinds (422);
  * stat modifiers of food and drink add up and each is taken back on its own expiry;
  * passive regen: the two regen bonuses are summed while both run;
  * GET rest-status reports both slots and the summed rate;
  * the migration 011 chain.
"""

import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

_test_engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
_TestSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=_test_engine)

import database  # noqa: E402

database.engine = _test_engine
database.SessionLocal = _TestSessionLocal

import models  # noqa: E402
import regen  # noqa: E402
from constants import (  # noqa: E402
    SATIETY_DRINK_REGEN_BONUS_BY_RARITY, SATIETY_REGEN_BONUS_BY_RARITY,
)
from fastapi.testclient import TestClient  # noqa: E402
from main import app, get_db  # noqa: E402

from tests.regen_shared_tables import (  # noqa: E402
    add_character,
    create_shared_tables,
    drop_shared_tables,
)

CID = 21
SATIETY_URL = f"/attributes/internal/{CID}/satiety"
INTERNAL_HEADERS = {"X-Internal-Token": "test-internal-token"}
T0 = datetime(2026, 12, 31, 12, 0, 0)


@pytest.fixture(autouse=True)
def _pin_internal_token(monkeypatch):
    import auth_http
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", INTERNAL_HEADERS["X-Internal-Token"])


@pytest.fixture(autouse=True)
def _setup_tables():
    create_shared_tables(_test_engine)
    models.Base.metadata.create_all(bind=_test_engine)
    yield
    drop_shared_tables(_test_engine)
    models.Base.metadata.drop_all(bind=_test_engine)


@pytest.fixture()
def db():
    session = _TestSessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client():
    def _override_get_db():
        s = _TestSessionLocal()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _override_get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def now_s():
    return datetime.utcnow().replace(microsecond=0)


def seed(db, **values):
    add_character(db, CID, is_npc=False)
    base = dict(
        current_health=50, max_health=100,
        current_mana=75, max_mana=75,
        current_energy=50, max_energy=50,
        current_stamina=100, max_stamina=100,
        regen_anchor_at=now_s(),
    )
    base.update(values)
    db.add(models.CharacterAttributes(character_id=CID, **base))
    db.commit()


def reload(db):
    db.expire_all()
    return db.query(models.CharacterAttributes).filter_by(character_id=CID).one()


def food(**kw):
    body = {"item_id": 1, "source_item_name": "Жаркое", "rarity": "rare", "modifiers": {"strength": 2}}
    body.update(kw)
    return body


def drink(**kw):
    body = {"kind": "drink", "item_id": 2, "source_item_name": "Ячменный чай", "rarity": "rare",
            "modifiers": {"agility": 1}}
    body.update(kw)
    return body


# ---------------------------------------------------------------------------
# Apply
# ---------------------------------------------------------------------------


class TestDrinkSlot:
    def test_food_and_drink_coexist_and_their_stats_add_up(self, client, db):
        seed(db, strength=10, agility=10)
        r1 = client.post(SATIETY_URL, json=food(), headers=INTERNAL_HEADERS)
        r2 = client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS)
        assert r1.status_code == 201, r1.text
        assert r2.status_code == 201, r2.text
        assert r1.json()["satiety"]["kind"] == "food"
        assert r2.json()["satiety"]["kind"] == "drink"
        attr = reload(db)
        assert attr.strength == 12
        assert attr.agility == 11
        kinds = sorted(r.kind for r in regen.get_satieties(db, CID))
        assert kinds == ["drink", "food"]

    def test_drink_first_then_food_is_allowed(self, client, db):
        seed(db)
        assert client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS).status_code == 201
        assert client.post(SATIETY_URL, json=food(), headers=INTERNAL_HEADERS).status_code == 201

    def test_second_drink_rejected_with_its_own_message_and_no_double_bonus(self, client, db):
        seed(db, agility=10)
        assert client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS).status_code == 201
        resp = client.post(SATIETY_URL, json=drink(rarity="legendary"), headers=INTERNAL_HEADERS)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Вы уже напились"
        assert reload(db).agility == 11

    def test_second_food_still_says_already_fed(self, client, db):
        seed(db)
        client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS)
        client.post(SATIETY_URL, json=food(), headers=INTERNAL_HEADERS)
        resp = client.post(SATIETY_URL, json=food(), headers=INTERNAL_HEADERS)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Вы уже наелись"

    def test_kind_defaults_to_food_for_old_callers(self, client, db):
        seed(db)
        body = food()
        assert "kind" not in body
        resp = client.post(SATIETY_URL, json=body, headers=INTERNAL_HEADERS)
        assert resp.status_code == 201
        assert regen.get_satiety(db, CID, "food") is not None
        assert regen.get_satiety(db, CID, "drink") is None

    @pytest.mark.parametrize("kind", ["", "potion", "FOOD", "drink'; DROP TABLE character_satiety; --"])
    def test_unknown_kind_is_422(self, client, db, kind):
        seed(db)
        resp = client.post(SATIETY_URL, json=food(kind=kind), headers=INTERNAL_HEADERS)
        assert resp.status_code == 422
        assert regen.get_satieties(db, CID) == []

    @pytest.mark.parametrize(
        "rarity,percent", [("common", 25), ("rare", 50), ("epic", 75), ("legendary", 100)]
    )
    def test_drink_regen_bonus_by_rarity(self, client, db, rarity, percent):
        seed(db)
        resp = client.post(SATIETY_URL, json=drink(rarity=rarity, modifiers={}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201
        assert resp.json()["satiety"]["regen_bonus_percent"] == percent

    def test_drink_bonus_table_is_half_the_food_one(self):
        assert set(SATIETY_DRINK_REGEN_BONUS_BY_RARITY) == set(SATIETY_REGEN_BONUS_BY_RARITY)
        for rarity, bonus in SATIETY_REGEN_BONUS_BY_RARITY.items():
            assert SATIETY_DRINK_REGEN_BONUS_BY_RARITY[rarity] == pytest.approx(bonus / 2)

    def test_drink_above_legendary_rejected(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=drink(rarity="mythical"), headers=INTERNAL_HEADERS)
        assert resp.status_code == 400

    def test_drink_needs_the_internal_token(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=drink())
        assert resp.status_code == 401
        assert regen.get_satieties(db, CID) == []


# ---------------------------------------------------------------------------
# Expiry
# ---------------------------------------------------------------------------


class TestSeparateExpiry:
    def test_drink_expires_alone_and_only_its_modifiers_go(self, client, db):
        seed(db, strength=10, agility=10)
        client.post(SATIETY_URL, json=food(), headers=INTERNAL_HEADERS)
        client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS)
        row = regen.get_satiety(db, CID, "drink")
        row.expires_at = now_s() - timedelta(minutes=1)
        db.commit()

        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["drink"] is None
        assert body["satiety"]["kind"] == "food"
        attr = reload(db)
        assert attr.agility == 10
        assert attr.strength == 12
        # The slot is free again
        assert client.post(SATIETY_URL, json=drink(), headers=INTERNAL_HEADERS).status_code == 201

    def test_both_expire_in_one_settle(self, db):
        seed(db, strength=10, agility=10)
        import crud
        crud._apply_modifiers_internal(db, CID, {"strength": 2, "agility": 1})
        past = now_s() - timedelta(minutes=5)
        for kind, mods in (("food", {"strength": 2}), ("drink", {"agility": 1})):
            db.add(models.CharacterSatiety(
                character_id=CID, kind=kind, rarity="common", regen_bonus=0.5, modifiers=mods,
                started_at=past - timedelta(hours=24), expires_at=past,
            ))
        db.commit()
        attr = regen.lock_attributes(db, CID)
        assert regen.settle_regen(db, attr) is True
        db.commit()
        attr = reload(db)
        assert (attr.strength, attr.agility) == (10, 10)
        assert regen.get_satieties(db, CID) == []


# ---------------------------------------------------------------------------
# Regen: bonuses add up
# ---------------------------------------------------------------------------


def h(hours):
    return T0 + timedelta(hours=hours)


class TestRegenBonusesAddUp:
    def test_both_slots_sum(self):
        # 2 h with food +50% and drink +25% → 2 x 1.75
        assert regen._effective_hours(T0, h(2), [], h(2), 0.5, None, 1.0,
                                      drink_end=h(2), drink_bonus=0.25) == pytest.approx(3.5)

    def test_drink_only(self):
        assert regen._effective_hours(T0, h(2), [], None, 0.0, None, 1.0,
                                      drink_end=h(2), drink_bonus=0.5) == pytest.approx(3.0)

    def test_drink_ends_mid_window(self):
        # food all 3 h (+100%), drink the first hour (+50%): 1 x 2.5 + 2 x 2.0
        total = regen._effective_hours(T0, h(3), [], h(3), 1.0, None, 1.0,
                                       drink_end=h(1), drink_bonus=0.5)
        assert total == pytest.approx(2.5 + 4.0)

    def test_sleep_multiplies_the_summed_bonus(self):
        # asleep the whole time x2, food +50% + drink +50% → 1 h x 2.0 x 2
        total = regen._effective_hours(T0, h(1), [], h(1), 0.5, T0, 2.0,
                                       drink_end=h(1), drink_bonus=0.5)
        assert total == pytest.approx(4.0)

    def test_old_call_without_drink_unchanged(self):
        assert regen._effective_hours(T0, h(2), [], h(1), 0.5, None, 1.0) == pytest.approx(1.5 + 1.0)

    def test_settle_credits_both_bonuses(self, db):
        seed(db, current_health=0, max_health=1000, current_mana=75, max_mana=75,
             current_energy=50, max_energy=50, current_stamina=100, max_stamina=100,
             regen_anchor_at=T0)
        for kind, bonus in (("food", 1.0), ("drink", 0.5)):
            db.add(models.CharacterSatiety(
                character_id=CID, kind=kind, rarity="rare", regen_bonus=bonus, modifiers={},
                started_at=T0, expires_at=h(24),
            ))
        db.commit()
        attr = regen.lock_attributes(db, CID)
        regen.settle_regen(db, attr, now=h(1))
        db.commit()
        # 5 %/h of 1000 = 50, x (1 + 1.0 + 0.5) = 125
        assert reload(db).current_health == 125


# ---------------------------------------------------------------------------
# rest-status
# ---------------------------------------------------------------------------


class TestRestStatusBothSlots:
    def test_reports_both_and_the_summed_rate(self, client, db):
        seed(db)
        client.post(SATIETY_URL, json=food(rarity="legendary", modifiers={}), headers=INTERNAL_HEADERS)
        client.post(SATIETY_URL, json=drink(rarity="legendary", modifiers={}), headers=INTERNAL_HEADERS)
        body = client.get(f"/attributes/{CID}/rest-status").json()
        # 5 x (1 + 2.0 + 1.0)
        assert body["regen_percent_per_hour"] == pytest.approx(20.0)
        assert body["satiety"]["kind"] == "food"
        assert body["satiety"]["regen_bonus_percent"] == 200
        assert body["drink"]["kind"] == "drink"
        assert body["drink"]["regen_bonus_percent"] == 100
        assert body["drink"]["source_item_name"] == "Ячменный чай"

    def test_drink_only(self, client, db):
        seed(db)
        client.post(SATIETY_URL, json=drink(rarity="common", modifiers={}), headers=INTERNAL_HEADERS)
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["satiety"] is None
        assert body["drink"]["regen_bonus_percent"] == 25
        assert body["regen_percent_per_hour"] == pytest.approx(6.25)


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------


def test_migration_011_chain_and_revision_length():
    import importlib.util
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "011_satiety_drink_slot.py")
    spec = importlib.util.spec_from_file_location("mig_011_satiety_drink_slot", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "011_satiety_drink_slot"
    assert mig.down_revision == "010_active_xp_backfill"
    assert len(mig.revision) <= 32


def test_model_unique_key_is_per_kind():
    cols = {
        tuple(c.name for c in uc.columns)
        for uc in models.CharacterSatiety.__table__.constraints
        if uc.__class__.__name__ == "UniqueConstraint"
    }
    assert ("character_id", "kind") in cols
    assert ("character_id",) not in cols
