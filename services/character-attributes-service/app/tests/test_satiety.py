"""
FEAT-164 — satiety & rest-status endpoints (character-attributes-service).

  * POST /attributes/internal/{id}/satiety — 201 (modifiers + capped recovery +
    row), 409 «Вы уже наелись» (no double bonus), 400 (rarity above legendary,
    unknown modifier), 404, 422, re-eat after expiry; negative recovery
    (harmful food, FEAT-274) takes HP with a floor of 1 HP;
  * GET /attributes/{id}/rest-status — shape, rate by rarity, busy_reason for
    battle / dungeon / gathering, dungeon lobby = resting, NPC, 404;
  * POST /attributes/internal/settle-regen — settled/missing, validation;
  * security: internal endpoints are blocked at the gateway, rest-status is a
    public read that cannot be abused to gain resources, injection in path.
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
from fastapi.testclient import TestClient  # noqa: E402
from main import app, get_db  # noqa: E402

from tests.regen_shared_tables import (  # noqa: E402
    add_battle,
    add_character,
    add_dungeon,
    add_gathering,
    create_shared_tables,
    drop_shared_tables,
    skip_or_fail_missing,
)

CID = 11
SATIETY_URL = f"/attributes/internal/{CID}/satiety"

# FEAT-169: `satiety` and `settle-regen` are gated by `verify_internal_token`.
INTERNAL_HEADERS = {"X-Internal-Token": "test-internal-token"}


@pytest.fixture(autouse=True)
def _pin_internal_token(monkeypatch):
    """The check reads a module-level constant captured at import — pin it."""
    import auth_http
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN",
                        INTERNAL_HEADERS["X-Internal-Token"])


@pytest.fixture(autouse=True)
def _setup_tables():
    # Shared tables first: another test module registers a reduced `characters`
    # model in Base.metadata; create_all then skips the existing table.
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


def seed(db, character_id=CID, is_npc=False, **values):
    add_character(db, character_id, is_npc=is_npc)
    base = dict(
        current_health=50, max_health=100,
        current_mana=75, max_mana=75,
        current_energy=50, max_energy=50,
        current_stamina=100, max_stamina=100,
        regen_anchor_at=now_s(),
    )
    base.update(values)
    db.add(models.CharacterAttributes(character_id=character_id, **base))
    db.commit()


def reload(db, character_id=CID):
    db.expire_all()
    return db.query(models.CharacterAttributes).filter_by(character_id=character_id).one()


def payload(**kw):
    body = {
        "item_id": 345,
        "source_item_name": "Жаркое из кабана",
        "rarity": "rare",
        "modifiers": {"strength": 2, "health": 1, "res_fire": 1.5},
        "recovery": {"health_recovery": 30, "mana_recovery": 0, "energy_recovery": 0, "stamina_recovery": 0},
    }
    body.update(kw)
    return body


# ---------------------------------------------------------------------------
# POST /attributes/internal/{id}/satiety
# ---------------------------------------------------------------------------


class TestApplySatiety:
    def test_success_applies_modifiers_recovery_and_row(self, client, db):
        seed(db, strength=10)
        before = datetime.utcnow() - timedelta(seconds=2)
        resp = client.post(SATIETY_URL, json=payload(), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["stats_changed"] is True
        sat = body["satiety"]
        assert sat["item_id"] == 345
        assert sat["source_item_name"] == "Жаркое из кабана"
        assert sat["rarity"] == "rare"
        assert sat["regen_bonus_percent"] == 100
        assert sat["modifiers"] == {"strength": 2, "health": 1, "res_fire": 1.5}
        started = datetime.fromisoformat(sat["started_at"])
        expires = datetime.fromisoformat(sat["expires_at"])
        assert expires - started == timedelta(hours=24)
        assert started >= before.replace(microsecond=0)
        assert 24 * 3600 - 5 <= sat["remaining_seconds"] <= 24 * 3600

        attr = reload(db)
        assert attr.strength == 12
        assert attr.res_fire == pytest.approx(1.5)
        assert attr.res_physical == pytest.approx(0.2)  # FEAT-195: food strength propagates
        assert attr.health == 1
        assert attr.max_health == 110  # +1 point = +10 max
        # 50 + 10 (max shift) + 30 recovery = 90, capped at new max 110
        assert attr.current_health == 90

        row = regen.get_satiety(db, CID)
        assert row is not None and row.regen_bonus == pytest.approx(1.0)

    @pytest.mark.parametrize(
        "rarity,percent", [("common", 50), ("rare", 100), ("epic", 150), ("legendary", 200)]
    )
    def test_regen_bonus_percent_by_rarity(self, client, db, rarity, percent):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(rarity=rarity, modifiers={}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201
        assert resp.json()["satiety"]["regen_bonus_percent"] == percent

    def test_recovery_capped_at_max(self, client, db):
        seed(db, current_mana=70)
        resp = client.post(
            SATIETY_URL,
            headers=INTERNAL_HEADERS,
            json=payload(modifiers={}, recovery={"health_recovery": 500, "mana_recovery": 500}),
        )
        assert resp.status_code == 201
        attr = reload(db)
        assert attr.current_health == 100
        assert attr.current_mana == 75
        assert resp.json()["stats_changed"] is False

    def test_second_eat_rejected_without_double_bonus(self, client, db):
        seed(db, strength=10)
        assert client.post(SATIETY_URL, json=payload(), headers=INTERNAL_HEADERS).status_code == 201
        resp = client.post(SATIETY_URL, json=payload(rarity="legendary"), headers=INTERNAL_HEADERS)
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Вы уже наелись"
        attr = reload(db)
        assert attr.strength == 12
        assert attr.max_health == 110
        assert db.query(models.CharacterSatiety).count() == 1
        assert regen.get_satiety(db, CID).rarity == "rare"

    def test_eat_again_after_expiry_replaces_bonus(self, client, db):
        seed(db, strength=10)
        assert client.post(SATIETY_URL, json=payload(modifiers={"strength": 2}), headers=INTERNAL_HEADERS).status_code == 201
        row = regen.get_satiety(db, CID)
        row.expires_at = now_s() - timedelta(seconds=1)
        db.commit()
        resp = client.post(SATIETY_URL, json=payload(rarity="epic", modifiers={"strength": 3}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201, resp.text
        assert reload(db).strength == 13  # 10 - 2 + 3
        assert regen.get_satiety(db, CID).rarity == "epic"

    @pytest.mark.parametrize("rarity", ["mythical", "divine", "demonic", "garbage", ""])
    def test_rarity_above_legendary_rejected(self, client, db, rarity):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(rarity=rarity), headers=INTERNAL_HEADERS)
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Недопустимая редкость еды"
        assert regen.get_satiety(db, CID) is None

    def test_unknown_modifier_rejected(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(modifiers={"strength": 1, "current_health": 999}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 400
        assert "current_health" in resp.json()["detail"]
        assert reload(db).strength == 0

    def test_sql_injection_modifier_key_rejected(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(modifiers={"strength; DROP TABLE character_attributes; --": 1}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 400
        assert reload(db).current_health == 50

    def test_long_name_rejected(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(source_item_name="x" * 201), headers=INTERNAL_HEADERS)
        assert resp.status_code == 422

    def test_non_numeric_modifier_rejected(self, client, db):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(modifiers={"strength": "a lot"}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 422

    def test_missing_attributes_404(self, client):
        resp = client.post("/attributes/internal/99999/satiety", json=payload(), headers=INTERNAL_HEADERS)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Атрибуты персонажа не найдены"

    def test_settles_regen_before_applying(self, client, db):
        seed(db, current_health=0, regen_anchor_at=now_s() - timedelta(hours=2))
        resp = client.post(SATIETY_URL, json=payload(modifiers={}, recovery={}), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201
        attr = reload(db)
        assert attr.current_health == 10
        # satiety started now → no bonus for past time
        assert attr.regen_anchor_at >= now_s() - timedelta(seconds=5)

    def test_duration_hours_from_a_house_kitchen(self, client, db):
        """FEAT-180 6a: inventory-service sends longer hours when a house kitchen is at hand."""
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(duration_hours=48), headers=INTERNAL_HEADERS)
        assert resp.status_code == 201, resp.text
        sat = resp.json()["satiety"]
        expires = datetime.fromisoformat(sat["expires_at"])
        assert expires - datetime.fromisoformat(sat["started_at"]) == timedelta(hours=48)
        assert 48 * 3600 - 5 <= sat["remaining_seconds"] <= 48 * 3600

    @pytest.mark.parametrize("hours", [0, 73, -5])
    def test_duration_hours_out_of_bounds_rejected(self, client, db, hours):
        seed(db)
        resp = client.post(SATIETY_URL, json=payload(duration_hours=hours), headers=INTERNAL_HEADERS)
        assert resp.status_code == 422
        assert regen.get_satiety(db, CID) is None


class TestHarmfulFood:
    """FEAT-274: a negative instant recovery takes the resource away (HP floor 1)."""

    def _eat(self, client, **recovery):
        body = {"health_recovery": 0, "mana_recovery": 0, "energy_recovery": 0, "stamina_recovery": 0}
        body.update(recovery)
        return client.post(SATIETY_URL, json=payload(modifiers={}, recovery=body), headers=INTERNAL_HEADERS)

    def test_negative_health_takes_hp(self, client, db):
        seed(db)  # 50 / 100 HP
        resp = self._eat(client, health_recovery=-25)
        assert resp.status_code == 201, resp.text
        assert resp.json()["recovery_applied"] == {"health": -25}
        assert reload(db).current_health == 25
        assert regen.get_satiety(db, CID) is not None

    def test_negative_health_floors_at_one(self, client, db):
        from constants import HARMFUL_FOOD_MIN_HEALTH

        seed(db, current_health=10)
        resp = self._eat(client, health_recovery=-500)
        assert resp.status_code == 201, resp.text
        assert reload(db).current_health == HARMFUL_FOOD_MIN_HEALTH == 1
        assert resp.json()["recovery_applied"] == {"health": -9}

    def test_health_already_at_one_is_kept(self, client, db):
        seed(db, current_health=1)
        resp = self._eat(client, health_recovery=-25)
        assert resp.status_code == 201, resp.text
        assert reload(db).current_health == 1
        assert resp.json()["recovery_applied"] == {}

    def test_health_below_floor_is_not_raised(self, client, db):
        seed(db, current_health=0)
        resp = self._eat(client, health_recovery=-25)
        assert resp.status_code == 201
        assert reload(db).current_health == 0

    def test_other_resources_floor_at_zero(self, client, db):
        seed(db, current_mana=10, current_energy=50, current_stamina=0)
        resp = self._eat(client, mana_recovery=-30, energy_recovery=-20, stamina_recovery=-5)
        assert resp.status_code == 201, resp.text
        attr = reload(db)
        assert (attr.current_mana, attr.current_energy, attr.current_stamina) == (0, 30, 0)
        assert attr.current_health == 50
        assert resp.json()["recovery_applied"] == {"mana": -10, "energy": -20}

    def test_positive_recovery_still_restores(self, client, db):
        seed(db)
        resp = self._eat(client, health_recovery=30, mana_recovery=5)
        assert resp.status_code == 201, resp.text
        attr = reload(db)
        assert attr.current_health == 80
        assert attr.current_mana == 75  # capped at max
        assert resp.json()["recovery_applied"] == {"health": 30}

    def test_mixed_harm_and_restore(self, client, db):
        seed(db, current_mana=10)
        resp = self._eat(client, health_recovery=-20, mana_recovery=40)
        assert resp.status_code == 201
        attr = reload(db)
        assert (attr.current_health, attr.current_mana) == (30, 50)


# ---------------------------------------------------------------------------
# GET /attributes/{id}/rest-status
# ---------------------------------------------------------------------------


class TestRestStatus:
    def test_resting_without_satiety(self, client, db):
        seed(db)
        resp = client.get(f"/attributes/{CID}/rest-status")
        assert resp.status_code == 200
        assert resp.json() == {
            "character_id": CID,
            "is_resting": True,
            "busy_reason": None,
            "base_regen_percent_per_hour": 5.0,
            "regen_percent_per_hour": 5.0,
            "satiety": None,
            "drink": None,
            "asleep_since": None,
            "shrine_regen_bonus": 0.0,
            "shrine_regen_until": None,
        }

    def test_with_satiety_rate_and_info(self, client, db):
        seed(db)
        client.post(SATIETY_URL, json=payload(rarity="legendary", modifiers={"strength": 2}), headers=INTERNAL_HEADERS)
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["regen_percent_per_hour"] == pytest.approx(15.0)
        sat = body["satiety"]
        assert set(sat) == {
            "kind", "item_id", "source_item_name", "rarity", "regen_bonus_percent",
            "modifiers", "started_at", "expires_at", "remaining_seconds",
        }
        assert sat["rarity"] == "legendary"
        assert sat["regen_bonus_percent"] == 200
        assert sat["modifiers"] == {"strength": 2}

    def test_expired_satiety_not_reported_and_removed(self, client, db):
        seed(db, strength=10)
        client.post(SATIETY_URL, json=payload(modifiers={"strength": 2}), headers=INTERNAL_HEADERS)
        row = regen.get_satiety(db, CID)
        row.expires_at = now_s() - timedelta(minutes=1)
        db.commit()
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["satiety"] is None
        assert body["regen_percent_per_hour"] == 5.0
        assert reload(db).strength == 10

    def test_busy_battle(self, client, db):
        seed(db)
        add_battle(db, CID, status="in_progress", created_at=now_s(), joined_at=now_s())
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is False
        assert body["busy_reason"] == "battle"

    def test_busy_dungeon(self, client, db):
        seed(db)
        add_dungeon(db, CID, status="active", started_at=now_s() - timedelta(minutes=5))
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is False
        assert body["busy_reason"] == "dungeon"

    def test_dungeon_lobby_is_resting(self, client, db):
        seed(db)
        add_dungeon(db, CID, status="forming", started_at=None)
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is True
        assert body["busy_reason"] is None

    def test_busy_gathering(self, client, db):
        seed(db)
        add_gathering(db, CID, started_at=now_s() - timedelta(minutes=5), complete_at=now_s() + timedelta(hours=1))
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is False
        assert body["busy_reason"] == "gathering"

    def test_finished_gathering_is_resting(self, client, db):
        seed(db)
        add_gathering(
            db, CID,
            started_at=now_s() - timedelta(hours=2),
            complete_at=now_s() - timedelta(hours=1),
            status="completed",
            finished_at=now_s() - timedelta(hours=1),
        )
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is True

    def test_battle_reported_before_gathering(self, client, db):
        seed(db)
        add_gathering(db, CID, started_at=now_s() - timedelta(minutes=5), complete_at=now_s() + timedelta(hours=1))
        add_battle(db, CID, status="in_progress", created_at=now_s(), joined_at=now_s())
        assert client.get(f"/attributes/{CID}/rest-status").json()["busy_reason"] == "battle"

    def test_satiety_rate_shown_while_busy(self, client, db):
        seed(db)
        client.post(SATIETY_URL, json=payload(rarity="epic", modifiers={}), headers=INTERNAL_HEADERS)
        add_battle(db, CID, status="in_progress", created_at=now_s(), joined_at=now_s())
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is False
        assert body["regen_percent_per_hour"] == pytest.approx(12.5)

    def test_npc(self, client, db):
        seed(db, is_npc=True)
        body = client.get(f"/attributes/{CID}/rest-status").json()
        assert body["is_resting"] is False
        assert body["busy_reason"] is None
        assert body["satiety"] is None

    def test_404_when_the_character_does_not_exist(self, client):
        """FEAT-171: the visibility gate runs first and must not reveal whether
        the id exists — so it is 404 «Персонаж не найден», never 403."""
        resp = client.get("/attributes/5555/rest-status")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Персонаж не найден"

    def test_404_when_the_character_has_no_attributes_row(self, client, db):
        add_character(db, 5555)
        resp = client.get("/attributes/5555/rest-status")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Атрибуты персонажа не найдены"

    def test_public_read_cannot_farm_resources(self, client, db):
        """rest-status is readable here because `seed` creates an NPC
        (`user_id IS NULL`, FEAT-171 Q6); hammering it must not grant anything
        beyond real elapsed rest time."""
        seed(db, current_health=0)
        for _ in range(20):
            assert client.get(f"/attributes/{CID}/rest-status").status_code == 200
        assert reload(db).current_health == 0

    @pytest.mark.parametrize("bad", ["abc", "1%20OR%201=1", "1;DROP%20TABLE%20characters"])
    def test_non_integer_id_rejected(self, client, bad):
        assert client.get(f"/attributes/{bad}/rest-status").status_code == 422


# ---------------------------------------------------------------------------
# POST /attributes/internal/settle-regen
# ---------------------------------------------------------------------------


class TestSettleRegenBulk:
    def test_settled_and_missing(self, client, db):
        seed(db, character_id=1, current_health=0, regen_anchor_at=now_s() - timedelta(hours=2))
        seed(db, character_id=2)
        resp = client.post("/attributes/internal/settle-regen", json={"character_ids": [1, 2, 3]}, headers=INTERNAL_HEADERS)
        assert resp.status_code == 200
        assert resp.json() == {"settled": [1, 2], "missing": [3]}
        assert reload(db, 1).current_health == 10

    @pytest.mark.parametrize(
        "ids", [[], [1, 1], list(range(1, 52)), ["x"]],
    )
    def test_validation(self, client, ids):
        resp = client.post("/attributes/internal/settle-regen", json={"character_ids": ids}, headers=INTERNAL_HEADERS)
        assert resp.status_code == 422

    def test_fifty_ids_allowed(self, client):
        resp = client.post("/attributes/internal/settle-regen", json={"character_ids": list(range(1, 51))}, headers=INTERNAL_HEADERS)
        assert resp.status_code == 200
        assert len(resp.json()["missing"]) == 50


# ---------------------------------------------------------------------------
# Gateway protection of internal endpoints
# ---------------------------------------------------------------------------

_GATEWAY_DIR = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "docker", "api-gateway")
)


@pytest.mark.parametrize("conf", ["nginx.conf", "nginx.prod.conf"])
def test_internal_attributes_endpoints_blocked_at_gateway(conf):
    path = os.path.join(_GATEWAY_DIR, conf)
    if not os.path.exists(path):
        skip_or_fail_missing(path, f"gateway config {conf}")
    with open(path, encoding="utf-8") as f:
        src = f.read()
    import re

    m = re.search(r"location\s+/attributes/internal/\s*\{([^}]*)\}", src)
    assert m, f"{conf}: /attributes/internal/ must be blocked"
    assert "return 403" in m.group(1)
