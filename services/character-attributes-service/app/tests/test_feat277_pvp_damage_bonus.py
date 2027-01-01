"""FEAT-277: `character_attributes.pvp_damage_bonus` («Урон по игрокам», %).

Worn gear sums into it through `apply_modifiers` like every other flat key (a silent drop here would make the
item bonus vanish — `apply_attribute_modifiers` only adds keys listed in FLAT_MODIFIER_KEYS), it survives the
derived-stat rebuild, and the internal read battle-service uses returns it (the response_model would strip an
unknown field).
"""
import importlib.util
import os

import pytest

import crud
from constants import FLAT_MODIFIER_KEYS
from tests.test_internal_auth import (  # noqa: F401 — fixtures
    CHARACTER_ID,
    GOOD_HEADERS,
    _reload,
    _setup_tables,
    _token_is_configured,
    attrs,
    client,
    db_session,
)


def test_key_is_a_flat_modifier():
    assert "pvp_damage_bonus" in FLAT_MODIFIER_KEYS


def test_equip_and_unequip_sum_the_bonus(client, db_session, attrs):
    for delta in (12.5, 7.5):
        r = client.post(f"/attributes/{CHARACTER_ID}/apply_modifiers", json={"pvp_damage_bonus": delta},
                        headers=GOOD_HEADERS)
        assert r.status_code == 200, r.text
    assert _reload(db_session).pvp_damage_bonus == pytest.approx(20.0)
    r = client.post(f"/attributes/{CHARACTER_ID}/apply_modifiers", json={"pvp_damage_bonus": -12.5},
                    headers=GOOD_HEADERS)
    assert r.status_code == 200, r.text
    assert _reload(db_session).pvp_damage_bonus == pytest.approx(7.5)


def test_internal_read_returns_the_bonus(client, db_session, attrs):
    client.post(f"/attributes/{CHARACTER_ID}/apply_modifiers", json={"pvp_damage_bonus": 15},
                headers=GOOD_HEADERS)
    r = client.get(f"/attributes/internal/{CHARACTER_ID}", headers=GOOD_HEADERS)
    assert r.status_code == 200, r.text
    assert r.json()["pvp_damage_bonus"] == pytest.approx(15.0)


def test_default_is_zero(db_session, attrs):
    assert _reload(db_session).pvp_damage_bonus == 0


def test_rebuild_keeps_the_bonus(db_session, attrs):
    row = _reload(db_session)
    row.pvp_damage_bonus = 9.0
    db_session.commit()
    row = _reload(db_session)
    crud.rebuild_derived_stats(db_session, row, {})
    db_session.commit()
    assert _reload(db_session).pvp_damage_bonus == pytest.approx(9.0)


def test_migration_012_chain():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "012_pvp_damage_bonus.py")
    spec = importlib.util.spec_from_file_location("mig012", path)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.revision == "012_pvp_damage_bonus"
    assert mig.down_revision == "011_satiety_drink_slot"
