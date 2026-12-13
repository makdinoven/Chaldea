"""FEAT-218 task #7 — character-service side of the quest rework.

* ``location_events``: every committed player location change → one ``visit_location`` event (final location
  only, NPCs skipped, nothing on rollback, raw-SQL escort moves via ``note_arrivals``); the HTTP post is replaced
  by the ``location_arrivals`` recorder from conftest.
* ``POST /characters/internal/{cid}/npc-teleport`` — the dialogue teleport (mirror of the home teleport).
* ``POST /characters/internal/mobs/spawn`` — the dialogue `start_battle` mob.
"""

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import crud
import location_events
import models
from main import app, get_db
from tests.test_admin_move_character import (  # noqa: F401  (fixtures)
    LOC_FROM, LOC_TO, LOC_UNKNOWN, _reload, character, cleanup_mocks, db_session,
)

TOKEN = "quest-token"
HEADERS = {"X-Internal-Token": TOKEN}


def _visit(cid, loc):
    return {"character_id": cid, "event_type": "visit_location", "target_id": loc, "increment": 1}


def _npc(db_session, location_id=LOC_FROM, name="Стражник"):
    npc = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                           is_npc=True, npc_role="guard", current_location_id=location_id,
                           level=1, stat_points=0, currency_balance=0)
    db_session.add(npc)
    db_session.commit()
    return npc


# ---------------------------------------------------------------------------------------------------------------------
# the ORM hook
# ---------------------------------------------------------------------------------------------------------------------

def test_committed_player_move_is_reported_once(db_session, character, location_arrivals):
    character.current_location_id = LOC_TO
    assert location_arrivals == []  # nothing before the commit
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]
    db_session.commit()  # a later empty commit reports nothing again
    assert len(location_arrivals) == 1


def test_only_the_final_location_of_a_transaction(db_session, character, location_arrivals):
    character.current_location_id = LOC_TO
    character.current_location_id = 777
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, 777)]]


def test_moved_and_back_in_one_transaction_reports_nothing(db_session, character, location_arrivals):
    character.current_location_id = LOC_TO
    character.current_location_id = LOC_FROM
    db_session.commit()
    assert location_arrivals == []


def test_same_value_reports_nothing(db_session, character, location_arrivals):
    character.current_location_id = LOC_FROM
    db_session.commit()
    assert location_arrivals == []


def test_rollback_drops_the_arrival(db_session, character, location_arrivals):
    character.current_location_id = LOC_TO
    db_session.rollback()
    db_session.commit()
    assert location_arrivals == []
    assert _reload(db_session, character.id).current_location_id == LOC_FROM


def test_expired_object_move_is_reported(db_session, character, location_arrivals):
    db_session.expire_all()
    fresh = db_session.query(models.Character).filter_by(id=character.id).first()
    db_session.expire(fresh)
    fresh.current_location_id = LOC_TO
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_npcs_are_skipped(db_session, character, location_arrivals):
    npc = _npc(db_session)
    npc.current_location_id = LOC_TO
    character.current_location_id = LOC_TO
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


def test_new_character_is_not_reported(db_session, location_arrivals):
    _npc(db_session)
    db_session.add(models.Character(name="Новичок", id_race=1, id_subrace=1, id_class=1, appearance="",
                                    avatar="", is_npc=False, current_location_id=LOC_FROM, level=1,
                                    stat_points=0, currency_balance=0))
    db_session.commit()
    assert location_arrivals == []


def test_note_arrivals_for_raw_writers(db_session, character, location_arrivals):
    db_session.execute(sa_text("UPDATE characters SET current_location_id = :l WHERE id = :c"),
                       {"l": LOC_TO, "c": character.id})
    location_events.note_arrivals(db_session, [character.id], LOC_TO)
    db_session.commit()
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]
    location_events.note_arrivals(db_session, [character.id], 600)
    db_session.rollback()
    db_session.commit()
    assert len(location_arrivals) == 1


def test_dispatch_errors_never_break_the_commit(db_session, character, monkeypatch):
    monkeypatch.setattr(location_events, "_dispatch", MagicMock(side_effect=RuntimeError("boom")))
    character.current_location_id = LOC_TO
    db_session.commit()  # no exception
    assert _reload(db_session, character.id).current_location_id == LOC_TO


def test_post_batch_swallows_transport_errors_and_chunks(monkeypatch):
    posted = []

    def fake_post(url, json, headers, timeout):
        posted.append((url, json, headers))
        raise RuntimeError("down")

    monkeypatch.setattr(location_events.httpx, "post", fake_post)
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)
    events = [_visit(i, 5) for i in range(1, 1 + location_events.MAX_EVENTS_PER_BATCH + 1)]
    location_events._post_batch(events)  # no exception
    assert len(posted) == 2
    url, body, headers = posted[0]
    assert url.endswith("/locations/quests/internal/auto-progress/batch")
    assert headers == HEADERS and body["source_key"] is None and len(body["events"]) == 500
    assert len(posted[1][1]["events"]) == 1


def test_escort_raw_move_is_noted(db_session, character, location_arrivals):
    import caravan_escort_crud
    from types import SimpleNamespace
    npc = _npc(db_session)
    with patch.object(caravan_escort_crud, "_locked", side_effect=lambda q, db: q), \
            patch.object(caravan_escort_crud, "_lock_characters"):
        for cid in (character.id, npc.id):
            db_session.execute(sa_text("UPDATE characters SET escort_caravan_id = 9 WHERE id = :c"), {"c": cid})
            db_session.add(models.EconCaravanEscort(caravan_id=9, character_id=cid,
                                                    status=caravan_escort_crud.STATUS_ACTIVE,
                                                    joined_at=datetime.utcnow()))
        db_session.commit()
        location_arrivals.clear()
        moved = caravan_escort_crud.move_escorts(db_session, SimpleNamespace(id=9, current_location_id=LOC_TO))
        db_session.commit()
    assert moved == 2
    assert location_arrivals == [[_visit(character.id, LOC_TO)]]


# ---------------------------------------------------------------------------------------------------------------------
# npc-teleport
# ---------------------------------------------------------------------------------------------------------------------

@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _teleport(client, cid, location_id=LOC_TO, npc_id=None, headers=HEADERS):
    return client.post(f"/characters/internal/{cid}/npc-teleport",
                       json={"location_id": location_id, "npc_id": npc_id}, headers=headers)


def test_npc_teleport_needs_the_internal_token(client, db_session, character, cleanup_mocks):
    assert _teleport(client, character.id, headers={}).status_code == 401
    assert _teleport(client, character.id, headers={"X-Internal-Token": "wrong"}).status_code == 401
    assert _reload(db_session, character.id).current_location_id == LOC_FROM


def test_npc_teleport_moves_logs_and_reports_the_visit(client, db_session, character, cleanup_mocks,
                                                       location_arrivals):
    npc = _npc(db_session, name="Проводник")
    location_arrivals.clear()
    r = _teleport(client, character.id, npc_id=npc.id)
    assert r.status_code == 200, r.text
    assert r.json()["location_id"] == LOC_TO and r.json()["from_location_id"] == LOC_FROM
    assert _reload(db_session, character.id).current_location_id == LOC_TO
    assert cleanup_mocks["cancel"].await_args.kwargs["reason"] == "npc_teleport"
    (log,) = db_session.query(models.CharacterLog).filter_by(character_id=character.id,
                                                             event_type="npc_teleport").all()
    assert "Проводник" in log.description
    assert [_visit(character.id, LOC_TO)] in location_arrivals


def test_npc_teleport_refusals_move_nothing(client, db_session, character, cleanup_mocks):
    assert _teleport(client, character.id, location_id=LOC_FROM).status_code == 400
    assert _teleport(client, character.id, location_id=LOC_UNKNOWN).status_code == 404
    assert _teleport(client, 987654).status_code == 404
    assert _teleport(client, character.id, location_id=0).status_code == 422
    npc = _npc(db_session)
    assert _teleport(client, npc.id).status_code == 400
    db_session.execute(sa_text("INSERT INTO battles (id, status) VALUES (1, 'in_progress')"))
    db_session.execute(sa_text("INSERT INTO battle_participants (battle_id, character_id) VALUES (1, :c)"),
                       {"c": character.id})
    db_session.commit()
    r = _teleport(client, character.id)
    assert r.status_code == 409 and "бою" in r.json()["detail"]
    assert _reload(db_session, character.id).current_location_id == LOC_FROM


def test_npc_teleport_respects_faction_territory(client, db_session, character, cleanup_mocks, monkeypatch):
    import faction_territory
    monkeypatch.setattr(faction_territory, "location_refusal", lambda db, ch, loc: "Территория закрыта")
    r = _teleport(client, character.id)
    assert r.status_code == 409 and r.json()["detail"] == "Территория закрыта"
    assert _reload(db_session, character.id).current_location_id == LOC_FROM
    cleanup_mocks["cancel"].assert_not_awaited()


# ---------------------------------------------------------------------------------------------------------------------
# mobs/spawn
# ---------------------------------------------------------------------------------------------------------------------

def _template(db_session):
    t = models.MobTemplate(name="Волк", tier="normal", level=2, id_race=1, id_subrace=1, id_class=1,
                           sex="genderless", base_attributes={"health": 10})
    db_session.add(t)
    db_session.commit()
    return t


def _spawn(client, template_id, location_id=LOC_TO, headers=HEADERS):
    return client.post("/characters/internal/mobs/spawn",
                       json={"mob_template_id": template_id, "location_id": location_id,
                             "spawn_type": "dialogue"}, headers=headers)


def test_mob_spawn_needs_the_internal_token(client, db_session):
    t = _template(db_session)
    assert _spawn(client, t.id, headers={}).status_code == 401


def test_mob_spawn_creates_a_location_mob(client, db_session, location_arrivals):
    t = _template(db_session)
    with patch.object(crud, "_sync_send_attributes_request", return_value={"id": 55}):
        r = _spawn(client, t.id)
    assert r.status_code == 201, r.text
    body = r.json()
    mob = db_session.query(models.Character).filter_by(id=body["mob_character_id"]).first()
    assert mob.is_npc and mob.npc_role == "mob" and mob.current_location_id == LOC_TO
    am = db_session.query(models.ActiveMob).filter_by(id=body["active_mob_id"]).first()
    assert am.status == "alive" and am.spawn_type == "manual" and am.location_id == LOC_TO
    assert location_arrivals == []  # a mob is never a quest visitor


def test_mob_spawn_refusals(client, db_session):
    t = _template(db_session)
    assert _spawn(client, 424242).status_code == 404
    assert _spawn(client, t.id, location_id=LOC_UNKNOWN).status_code == 404
    r = client.post("/characters/internal/mobs/spawn",
                    json={"mob_template_id": t.id, "location_id": LOC_TO, "spawn_type": "random"}, headers=HEADERS)
    assert r.status_code == 422
