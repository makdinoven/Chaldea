"""
FEAT-238 §3.6 — POST /attributes/internal/skill-cast (character-attributes-service).

  * spends cost_mana / cost_energy from the caster, applies peaceful restores
    clamped at max; the caster's own mana restore applies AFTER the spend;
  * insufficient mana / energy (incl. the summed cost of several skills, the
    caller sends the sum) → 400 Russian, nothing spent, settle kept;
  * a target at 0 HP → 409, nothing spent; unknown caster/target → 404;
  * regen is settled BEFORE the check;
  * caster == target (one lock, no deadlock), several restores on one row;
  * X-Internal-Token required; validation (422) of resources / amounts / sizes.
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
import crud  # noqa: E402
import regen  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from main import app, get_db  # noqa: E402

from tests.regen_shared_tables import (  # noqa: E402
    add_character,
    create_shared_tables,
    drop_shared_tables,
)

URL = "/attributes/internal/skill-cast"
HEADERS = {"X-Internal-Token": "test-internal-token"}


@pytest.fixture(autouse=True)
def _pin_internal_token(monkeypatch):
    import auth_http
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", HEADERS["X-Internal-Token"])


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


def seed(db, character_id, **values):
    add_character(db, character_id)
    base = dict(
        current_health=100, max_health=100,
        current_mana=50, max_mana=100,
        current_energy=40, max_energy=100,
        current_stamina=100, max_stamina=100,
        regen_anchor_at=now_s(),
    )
    base.update(values)
    db.add(models.CharacterAttributes(character_id=character_id, **base))
    db.commit()


def reload(db, character_id):
    db.expire_all()
    return db.query(models.CharacterAttributes).filter_by(character_id=character_id).one()


def cast(client, caster_id=1, cost_mana=0, cost_energy=0, restores=None, headers=HEADERS):
    body = {"caster_id": caster_id, "cost_mana": cost_mana, "cost_energy": cost_energy,
            "restores": restores or []}
    return client.post(URL, json=body, headers=headers)


def r(cid, resource, amount):
    return {"character_id": cid, "resource": resource, "amount": amount}


class TestSpend:
    def test_spends_mana_and_energy(self, client, db):
        seed(db, 1)
        resp = cast(client, cost_mana=30, cost_energy=10)
        assert resp.status_code == 200, resp.text
        assert resp.json() == {
            "caster": {"mana_before": 50, "mana_after": 20, "energy_before": 40, "energy_after": 30},
            "applied": [],
        }
        a = reload(db, 1)
        assert (a.current_mana, a.current_energy) == (20, 30)

    def test_zero_cost_ok(self, client, db):
        seed(db, 1)
        assert cast(client).status_code == 200
        assert reload(db, 1).current_mana == 50

    def test_exact_mana_ok(self, client, db):
        seed(db, 1, current_mana=30)
        assert cast(client, cost_mana=30).status_code == 200
        assert reload(db, 1).current_mana == 0

    def test_insufficient_mana(self, client, db):
        seed(db, 1, current_mana=29)
        resp = cast(client, cost_mana=30, cost_energy=5, restores=[r(1, "hp", 10)])
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Не хватает маны: нужно 30, есть 29"
        a = reload(db, 1)
        assert (a.current_mana, a.current_energy) == (29, 40)

    def test_insufficient_energy(self, client, db):
        seed(db, 1, current_energy=4)
        resp = cast(client, cost_mana=10, cost_energy=5)
        assert resp.status_code == 400
        assert resp.json()["detail"] == "Не хватает энергии: нужно 5, есть 4"
        a = reload(db, 1)
        assert (a.current_mana, a.current_energy) == (50, 4)

    def test_sum_of_several_skills_checked(self, client, db):
        # The caller sends the summed cost (20 + 40); each alone would fit.
        seed(db, 1, current_mana=50)
        resp = cast(client, cost_mana=60)
        assert resp.status_code == 400
        assert reload(db, 1).current_mana == 50

    def test_unknown_caster_404(self, client, db):
        resp = cast(client, caster_id=999, cost_mana=1)
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Атрибуты персонажа не найдены"


class TestRestores:
    def test_heal_other_capped(self, client, db):
        seed(db, 1)
        seed(db, 2, current_health=90, max_health=100)
        resp = cast(client, cost_mana=30, restores=[r(2, "hp", 45)])
        assert resp.status_code == 200
        assert resp.json()["applied"] == [
            {"character_id": 2, "resource": "hp", "requested": 45, "applied": 10}
        ]
        assert reload(db, 2).current_health == 100
        assert reload(db, 1).current_mana == 20

    def test_all_resources(self, client, db):
        seed(db, 1)
        seed(db, 2, current_health=10, current_mana=10, current_energy=10, current_stamina=10)
        resp = cast(client, restores=[r(2, "hp", 5), r(2, "mana", 6), r(2, "energy", 7),
                                      r(2, "stamina", 8)])
        assert resp.status_code == 200
        a = reload(db, 2)
        assert (a.current_health, a.current_mana, a.current_energy, a.current_stamina) == \
            (15, 16, 17, 18)

    def test_already_full_applies_zero(self, client, db):
        seed(db, 1)
        resp = cast(client, restores=[r(1, "hp", 20)])
        assert resp.json()["applied"][0]["applied"] == 0
        assert reload(db, 1).current_health == 100

    def test_self_mana_restore_after_spend(self, client, db):
        # mana 100/100: spend 30 → 70, then +20 → 90 (not clamped before the spend).
        seed(db, 1, current_mana=100, max_mana=100)
        resp = cast(client, cost_mana=30, restores=[r(1, "mana", 20)])
        assert resp.status_code == 200
        body = resp.json()
        assert body["caster"]["mana_after"] == 70
        assert body["applied"][0]["applied"] == 20
        assert reload(db, 1).current_mana == 90

    def test_target_unconscious_409_nothing_spent(self, client, db):
        seed(db, 1)
        seed(db, 2, current_health=0)
        resp = cast(client, cost_mana=30, restores=[r(2, "hp", 45)])
        assert resp.status_code == 409
        assert resp.json()["detail"] == "Цель без сознания — навык на неё не подействует"
        assert reload(db, 1).current_mana == 50
        assert reload(db, 2).current_health == 0

    def test_unknown_target_404_nothing_spent(self, client, db):
        seed(db, 1)
        resp = cast(client, cost_mana=30, restores=[r(77, "hp", 45)])
        assert resp.status_code == 404
        assert reload(db, 1).current_mana == 50

    def test_lock_order_ascending(self, client, db, monkeypatch):
        seed(db, 3)
        seed(db, 1)
        seed(db, 2)
        calls = []
        real = regen.lock_attributes

        def spy(session, cid):
            calls.append(cid)
            return real(session, cid)

        monkeypatch.setattr(regen, "lock_attributes", spy)
        resp = cast(client, caster_id=3, restores=[r(2, "hp", 1), r(1, "hp", 1), r(3, "mana", 1)])
        assert resp.status_code == 200
        assert calls == [1, 2, 3]

    def test_caster_equals_target_locked_once(self, client, db, monkeypatch):
        seed(db, 1, current_health=50)
        calls = []
        real = regen.lock_attributes

        def spy(session, cid):
            calls.append(cid)
            return real(session, cid)

        monkeypatch.setattr(regen, "lock_attributes", spy)
        resp = cast(client, cost_mana=10, restores=[r(1, "hp", 30)])
        assert resp.status_code == 200
        assert calls == [1]
        assert reload(db, 1).current_health == 80


class TestSettle:
    def test_regen_credited_before_check(self, client, db):
        # 2 h idle → +10 mana of 100 (5 %/h): 25 + 10 = 35 ≥ 30.
        seed(db, 1, current_mana=25, max_mana=100, regen_anchor_at=now_s() - timedelta(hours=2))
        resp = cast(client, cost_mana=30)
        assert resp.status_code == 200, resp.text
        assert resp.json()["caster"]["mana_before"] == 35

    def test_settle_kept_on_refusal(self, client, db):
        old = now_s() - timedelta(hours=2)
        seed(db, 1, current_mana=0, max_mana=100, regen_anchor_at=old)
        resp = cast(client, cost_mana=90)
        assert resp.status_code == 400
        a = reload(db, 1)
        assert a.current_mana == 10
        assert a.regen_anchor_at > old


class TestAuthAndValidation:
    def test_no_token_401(self, client, db):
        seed(db, 1)
        assert cast(client, cost_mana=10, headers={}).status_code == 401
        assert reload(db, 1).current_mana == 50

    def test_wrong_token_401(self, client, db):
        seed(db, 1)
        assert cast(client, headers={"X-Internal-Token": "x"}).status_code == 401

    @pytest.mark.parametrize("bad", [
        {"caster_id": 0},
        {"caster_id": 1, "cost_mana": -1},
        {"caster_id": 1, "cost_energy": 100001},
        {"caster_id": 1, "restores": [r(1, "strength", 5)]},
        {"caster_id": 1, "restores": [r(1, "hp", 0)]},
        {"caster_id": 1, "restores": [r(1, "hp'; DROP TABLE x;--", 5)]},
        {"caster_id": 1, "restores": [r(1, "hp", 1)] * 41},
        {"caster_id": "1 OR 1=1"},
    ])
    def test_validation_422(self, client, db, bad):
        seed(db, 1)
        assert client.post(URL, json=bad, headers=HEADERS).status_code == 422
        assert reload(db, 1).current_mana == 50
