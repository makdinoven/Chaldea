"""FEAT-218 (QA #16) — every way a player changes location reports exactly ONE ``visit_location`` after commit.

Complements ``test_quest_location_events.py`` (the hook itself) by driving the real move paths:

* ``PUT /characters/internal/{id}/update_location`` — every locations-service move (move, quick move, party moves:
  party-service / locations-service move each member through this route);
* admin move, home teleport, dungeon knock-out back to town;
* jail transfer (``crud.apply_admin_move(event_type="jail", commit=False)`` + the caller's commit);
* sea landing (``sea_crud.put_ashore``) and caravan / sea-cargo escorts (``sea_cargo._move_escorts``);
* refused moves report nothing; internal routes reject missing / wrong tokens and malformed bodies.

``location_arrivals`` (conftest, autouse) records the batches instead of posting them.
"""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import crud
import models
from main import app
from tests.test_admin_move_character import (  # noqa: F401  (fixtures)
    ADMIN_USER, LOC_FROM, LOC_TO, LOC_UNKNOWN, _override, _reload, character, cleanup_mocks, db_session,
)

TOKEN = "quest-paths-token"
HEADERS = {"X-Internal-Token": TOKEN}


def _visit(cid, loc):
    return {"character_id": cid, "event_type": "visit_location", "target_id": loc, "increment": 1}


def _flat(batches):
    return [e for batch in batches for e in batch]


@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    _override(db_session, ADMIN_USER)
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _player(db_session, name, location_id=LOC_FROM):
    ch = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                          is_npc=False, current_location_id=location_id, level=1, stat_points=0,
                          currency_balance=0)
    db_session.add(ch)
    db_session.commit()
    db_session.refresh(ch)
    return ch


def _move(client, cid, loc, headers=HEADERS, **extra):
    return client.put(f"/characters/internal/{cid}/update_location",
                      json={"new_location_id": loc, **extra}, headers=headers)


# ---------------------------------------------------------------------------------------------------------------------
# locations-service moves (move / quick move / party)
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("source", [None, "move", "quick_move"])
def test_update_location_reports_one_visit(client, db_session, character, location_arrivals, source):
    extra = {"source": source} if source else {}
    r = _move(client, character.id, LOC_TO, **extra)
    assert r.status_code == 200, r.text
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_update_location_to_the_same_place_reports_nothing(client, db_session, character, location_arrivals):
    assert _move(client, character.id, LOC_FROM).status_code == 200
    assert location_arrivals == []


def test_party_members_each_get_their_visit(client, db_session, character, location_arrivals):
    """party-service moves the group member by member through update_location."""
    second = _player(db_session, "Спутник")
    location_arrivals.clear()
    for cid in (character.id, second.id):
        assert _move(client, cid, LOC_TO).status_code == 200
    assert sorted(_flat(location_arrivals), key=lambda e: e["character_id"]) == [
        _visit(character.id, LOC_TO), _visit(second.id, LOC_TO)]


def test_refused_update_location_reports_nothing(client, db_session, character, location_arrivals, monkeypatch):
    import faction_territory
    monkeypatch.setattr(faction_territory, "location_refusal", lambda db, ch, loc: "Территория закрыта")
    r = _move(client, character.id, LOC_TO)
    assert r.status_code == 409
    assert location_arrivals == []
    assert _reload(db_session, character.id).current_location_id == LOC_FROM


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}])
def test_update_location_needs_the_token(client, db_session, character, location_arrivals, headers):
    assert _move(client, character.id, LOC_TO, headers=headers).status_code == 401
    assert location_arrivals == []


def test_update_location_unknown_character(client, db_session, location_arrivals):
    assert _move(client, 987654, LOC_TO).status_code == 404
    assert location_arrivals == []


# ---------------------------------------------------------------------------------------------------------------------
# admin move / home teleport / dungeon knock-out
# ---------------------------------------------------------------------------------------------------------------------

def test_admin_move_reports_one_visit(client, db_session, character, cleanup_mocks, location_arrivals):
    r = client.post(f"/characters/admin/{character.id}/move", json={"new_location_id": LOC_TO})
    assert r.status_code == 200, r.text
    assert _flat(location_arrivals) == [_visit(character.id, LOC_TO)]


def test_home_teleport_reports_one_visit(client, db_session, character, cleanup_mocks, location_arrivals):
    r = client.post(f"/characters/internal/{character.id}/home-teleport", json={"location_id": LOC_TO},
                    headers=HEADERS)
    assert r.status_code == 200, r.text
    assert _flat(location_arrivals) == [_visit(character.id, LOC_TO)]


def test_dungeon_knockout_back_to_town(client, db_session, character, location_arrivals):
    stays = _player(db_session, "Уже в городе", location_id=LOC_TO)
    location_arrivals.clear()
    r = client.post("/characters/internal/activity-lock/knockout",
                    json={"character_ids": [character.id, stays.id], "seconds": 60,
                          "return_location_id": LOC_TO}, headers=HEADERS)
    assert r.status_code == 200, r.text
    # only the character who actually moved is reported
    assert _flat(location_arrivals) == [_visit(character.id, LOC_TO)]


# ---------------------------------------------------------------------------------------------------------------------
# jail transfer, sea landing, escorts (the helpers the flows call; the flows commit afterwards)
# ---------------------------------------------------------------------------------------------------------------------

def test_jail_transfer_reports_after_the_callers_commit(db_session, character, location_arrivals):
    crud.apply_admin_move(db_session, character_id=character.id, from_location_id=LOC_FROM,
                          from_location_name="Пирс", to_location_id=LOC_TO, to_location_name="Тюрьма",
                          event_type="jail", description="Заключён под стражу", commit=False)
    assert location_arrivals == []  # flushed only
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_jail_transfer_rolled_back_reports_nothing(db_session, character, location_arrivals):
    crud.apply_admin_move(db_session, character_id=character.id, from_location_id=LOC_FROM,
                          from_location_name="Пирс", to_location_id=LOC_TO, to_location_name="Тюрьма",
                          event_type="jail", commit=False)
    db_session.rollback()
    db_session.commit()
    assert location_arrivals == []


def test_sea_landing_reports_the_port(db_session, character, location_arrivals):
    import sea_crud
    deck = LOC_FROM
    sea_crud.put_ashore(db_session, character, LOC_TO, deck, "landing", law_check=False)
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_sea_cargo_escorts_report_their_new_location(db_session, character, location_arrivals):
    import sea_cargo
    other = _player(db_session, "Не охранник")
    character.escort_caravan_id = 9
    db_session.commit()
    location_arrivals.clear()
    caravan = SimpleNamespace(id=9)
    chars = {character.id: character, other.id: other}
    moved = sea_cargo._move_escorts(chars, [character.id, other.id], caravan, LOC_TO)
    db_session.commit()
    assert [c.id for c in moved] == [character.id]
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_several_players_in_one_transaction_one_batch(db_session, character, location_arrivals):
    second = _player(db_session, "Второй")
    location_arrivals.clear()
    character.current_location_id = LOC_TO
    second.current_location_id = 777
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO), _visit(second.id, 777)]]


def test_moving_to_null_reports_nothing(db_session, character, location_arrivals):
    character.current_location_id = None
    db_session.commit()
    assert location_arrivals == []


# ---------------------------------------------------------------------------------------------------------------------
# npc-teleport / mobs/spawn — security & validation gaps
# ---------------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", [
    {"location_id": "502; DROP TABLE characters"},
    {"location_id": -1},
    {"location_id": LOC_TO, "npc_id": "' OR 1=1 --"},
    {},
])
def test_npc_teleport_malformed_bodies(client, db_session, character, cleanup_mocks, location_arrivals, body):
    r = client.post(f"/characters/internal/{character.id}/npc-teleport", json=body, headers=HEADERS)
    assert r.status_code == 422
    assert _reload(db_session, character.id).current_location_id == LOC_FROM
    assert location_arrivals == []


def test_npc_teleport_jailed_or_locked_character_refused(client, db_session, character, cleanup_mocks,
                                                         location_arrivals, monkeypatch):
    import activity_lock
    monkeypatch.setattr(activity_lock, "lock_for_character",
                        lambda ch: {"locked": True, "reason": activity_lock.REASON_JAIL})
    monkeypatch.setattr(activity_lock, "lock_message", lambda lock: "Персонаж в тюрьме")
    r = client.post(f"/characters/internal/{character.id}/npc-teleport", json={"location_id": LOC_TO},
                    headers=HEADERS)
    assert r.status_code == 409
    assert _reload(db_session, character.id).current_location_id == LOC_FROM
    assert location_arrivals == []


@pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}])
def test_mob_spawn_rejects_bad_tokens(client, db_session, headers):
    r = client.post("/characters/internal/mobs/spawn",
                    json={"mob_template_id": 1, "location_id": LOC_TO}, headers=headers)
    assert r.status_code == 401
    assert db_session.query(models.ActiveMob).count() == 0


@pytest.mark.parametrize("body", [
    {"mob_template_id": "1 OR 1=1", "location_id": LOC_TO},
    {"mob_template_id": 0, "location_id": LOC_TO},
    {"mob_template_id": 1, "location_id": -5},
    {"mob_template_id": 1},
])
def test_mob_spawn_malformed_bodies(client, db_session, body):
    r = client.post("/characters/internal/mobs/spawn", json=body, headers=HEADERS)
    assert r.status_code == 422
    assert db_session.query(models.ActiveMob).count() == 0
