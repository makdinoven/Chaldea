"""FEAT-253 QA (task #9) — «Сопроводить жителя» on the character-service side (`npc_follow.py`).

Real SQLite session (fixtures of `test_admin_move_character`: Locations / battles tables). Covered:

* follow-on-move (`before_commit`): an ORM walk / teleport / quick move and a raw-SQL `note_arrivals` move take
  the followers along in the same commit (house room cleared); only this player's followers; a dead NPC stays;
  a jail move or a jailed player is never followed; no movement-feed row and no `visit_location` event for the
  NPC; a failing follow never breaks the player's move;
* `POST /characters/internal/npc-escort/start`: 200 (pointer + home), idempotent restart, 404 (unknown / mob /
  a player / unknown player), 409 (dead, guard, someone else's, in battle, another location, activity lock);
* `POST /characters/internal/npc-escort/stop`: clears + sends home, idempotent, a foreign pointer untouched, a
  dead NPC not moved, 409 in battle only with a move, a missing home location keeps the NPC;
* internal token 401 / 503, 422 bodies, injection strings;
* the pointer is cleared by an admin move / status change (not by other admin edits), a battle death
  (`/internal/npc-status`) and a FEAT-252 fate (die / move / hide; role-only keeps it);
* `escorted_by` («В пути с …») in `GET /characters/npcs/by_location`;
* migration 061 (chain, single head, model column).
"""

import importlib.util
import os
from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import location_events
import models
import npc_follow
from auth_http import UserRead
from main import app, get_db
from tests.test_admin_move_character import (  # noqa: F401  (fixtures)
    LOC_FROM, LOC_TO, LOC_UNKNOWN, _override, _reload, character, cleanup_mocks, db_session,
)

TOKEN = "feat253-token"
HEADERS = {"X-Internal-Token": TOKEN}
START = "/characters/internal/npc-escort/start"
STOP = "/characters/internal/npc-escort/stop"
INJECTION = "x' OR '1'='1'; DROP TABLE characters; --"
NPC_ADMIN = UserRead(id=1, username="admin", role="admin",
                     permissions=["npcs:read", "npcs:create", "npcs:update", "npcs:delete"])
VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


def _npc(db, name="Лори ан Эйдрих", role="ruler", status="alive", location=LOC_FROM, follow=None, room=None):
    npc = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                           is_npc=True, npc_role=role, npc_status=status, current_location_id=location,
                           level=1, stat_points=0, currency_balance=0, npc_follow_character_id=follow,
                           house_room_id=room)
    db.add(npc)
    db.commit()
    db.refresh(npc)
    return npc


def _player(db, name="Второй", location=LOC_FROM, **kw):
    p = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                         is_npc=False, current_location_id=location, level=1, stat_points=0, currency_balance=0,
                         **kw)
    db.add(p)
    db.commit()
    db.refresh(p)
    return p


@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _battle(db, character_id, status="in_progress"):
    db.execute(sa_text("INSERT INTO battles (id, status) VALUES (1, :s)"), {"s": status})
    db.execute(sa_text("INSERT INTO battle_participants (battle_id, character_id) VALUES (1, :c)"),
               {"c": character_id})
    db.commit()


def _state(db, cid):
    c = _reload(db, cid)
    return c.current_location_id, c.npc_status, c.npc_follow_character_id


def _flat(batches):
    return [e for batch in batches for e in batch]


# ═══════════════════════════════════════════════════════════════════════════════ follow-on-move

class TestFollowOnMove:

    def test_orm_walk_moves_only_this_players_followers(self, db_session, character, location_arrivals,
                                                        location_moves):
        follower = _npc(db_session, follow=character.id, room=77)
        other = _player(db_session)
        others_npc = _npc(db_session, name="Чужой житель", follow=other.id)
        free_npc = _npc(db_session, name="Свободный житель")
        dead = _npc(db_session, name="Павший", status="dead", follow=character.id)

        character.current_location_id = LOC_TO
        db_session.commit()

        assert _state(db_session, follower.id) == (LOC_TO, "alive", character.id)
        assert _reload(db_session, follower.id).house_room_id is None
        assert _state(db_session, others_npc.id)[0] == LOC_FROM
        assert _state(db_session, free_npc.id)[0] == LOC_FROM
        assert _state(db_session, dead.id)[0] == LOC_FROM
        # FEAT-250 / FEAT-218: the player only — no feed row and no quest event for the NPC
        assert [e["character_id"] for e in _flat(location_arrivals)] == [character.id]
        assert all(m.get("character_id") != follower.id for m in _flat(location_moves))
        assert follower.id not in {e["character_id"] for e in _flat(location_arrivals)}

    @pytest.mark.parametrize("kind", [location_events.KIND_WALK, location_events.KIND_TELEPORT,
                                      location_events.KIND_FLEE, location_events.KIND_ASHORE, None])
    def test_tagged_moves_are_followed(self, db_session, character, kind):
        follower = _npc(db_session, follow=character.id)
        location_events.tag_move(db_session, character.id, kind=kind)
        character.current_location_id = LOC_TO
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_TO

    def test_jail_move_is_not_followed(self, db_session, character):
        follower = _npc(db_session, follow=character.id)
        location_events.tag_move(db_session, character.id, kind=location_events.KIND_JAIL)
        character.current_location_id = LOC_TO
        db_session.commit()
        assert _state(db_session, follower.id) == (LOC_FROM, "alive", character.id)
        assert _reload(db_session, character.id).current_location_id == LOC_TO

    def test_jailed_player_is_not_followed(self, db_session, character):
        follower = _npc(db_session, follow=character.id)
        character.jailed_until = datetime.utcnow() + timedelta(hours=3)        # serving a term (written earlier)
        db_session.commit()
        character.current_location_id = LOC_TO                               # e.g. a prison-internal move
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_FROM

    def test_expired_jail_is_followed(self, db_session, character):
        follower = _npc(db_session, follow=character.id)
        character.jailed_until = datetime.utcnow() - timedelta(minutes=1)
        character.current_location_id = LOC_TO
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_TO

    def test_raw_sql_move_with_note_arrivals(self, db_session, character):
        """Caravans / ships move players by raw SQL and report them via `note_arrivals`."""
        follower = _npc(db_session, follow=character.id)
        db_session.execute(sa_text("UPDATE characters SET current_location_id = :l WHERE id = :c"),
                           {"l": LOC_TO, "c": character.id})
        location_events.note_arrivals(db_session, [character.id], LOC_TO, hidden_reason="caravan_escort")
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_TO

    def test_same_location_and_rollback_move_nothing(self, db_session, character):
        follower = _npc(db_session, follow=character.id)
        character.current_location_id = LOC_FROM                              # no real change
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_FROM
        character.current_location_id = LOC_TO
        db_session.rollback()
        db_session.commit()
        assert _state(db_session, follower.id)[0] == LOC_FROM

    def test_a_failing_follow_never_breaks_the_move(self, db_session, character):
        follower = _npc(db_session, follow=character.id)
        with patch.object(npc_follow, "follow_moves", side_effect=RuntimeError("boom")):
            character.current_location_id = LOC_TO
            db_session.commit()
        assert _reload(db_session, character.id).current_location_id == LOC_TO
        assert _state(db_session, follower.id)[0] == LOC_FROM

    def test_admin_move_of_the_player_is_followed(self, db_session, character, cleanup_mocks):
        follower = _npc(db_session, follow=character.id)
        _override(db_session, UserRead(id=7, username="root", role="admin", permissions=["characters:teleport"]))
        try:
            r = TestClient(app, raise_server_exceptions=False).post(
                f"/characters/admin/{character.id}/move", json={"new_location_id": LOC_TO})
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 200, r.text
        assert _state(db_session, follower.id)[0] == LOC_TO

    def test_update_location_route_is_followed(self, client, db_session, character):
        follower = _npc(db_session, follow=character.id)
        r = client.put(f"/characters/internal/{character.id}/update_location",
                       json={"new_location_id": LOC_TO, "source": "quick_move"}, headers=HEADERS)
        assert r.status_code == 200, r.text
        assert _state(db_session, follower.id)[0] == LOC_TO


# ═══════════════════════════════════════════════════════════════════════════════ start

class TestStart:

    def test_start_sets_pointer_and_home(self, client, db_session, character):
        npc = _npc(db_session)
        r = client.post(START, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 200, r.text
        assert r.json() == {"npc_id": npc.id, "npc_name": "Лори ан Эйдрих", "home_location_id": LOC_FROM,
                            "already": False}
        assert _state(db_session, npc.id) == (LOC_FROM, "alive", character.id)

    def test_same_player_again_is_idempotent(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id, location=LOC_TO)       # already walking with him
        r = client.post(START, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["already"] is True
        assert r.json()["home_location_id"] == LOC_TO

    def test_not_found(self, client, db_session, character):
        mob = _npc(db_session, name="Волк", role="mob")
        npc = _npc(db_session)
        for npc_id in (999_999, mob.id, character.id):
            r = client.post(START, json={"npc_id": npc_id, "character_id": character.id}, headers=HEADERS)
            assert r.status_code == 404 and r.json()["detail"] == "Житель не найден"
        r = client.post(START, json={"npc_id": npc.id, "character_id": 999_999}, headers=HEADERS)
        assert r.status_code == 404 and r.json()["detail"] == "Персонаж не найден"
        r = client.post(START, json={"npc_id": npc.id, "character_id": mob.id}, headers=HEADERS)
        assert r.status_code == 404                                           # an NPC cannot lead
        assert _state(db_session, npc.id)[2] is None

    def test_dead_and_guard_409(self, client, db_session, character):
        dead = _npc(db_session, status="dead")
        guard = _npc(db_session, name="Стражник", role="guard")
        r = client.post(START, json={"npc_id": dead.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Житель погиб"
        r = client.post(START, json={"npc_id": guard.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Стражника сопровождать нельзя"
        assert _state(db_session, guard.id)[2] is None

    def test_someone_elses_npc_409(self, client, db_session, character):
        other = _player(db_session)
        npc = _npc(db_session, follow=other.id)
        r = client.post(START, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Житель уже в пути с другим"
        assert _state(db_session, npc.id)[2] == other.id

    def test_another_location_409(self, client, db_session, character):
        npc = _npc(db_session, location=LOC_TO)
        unplaced = _npc(db_session, name="Бродяга", location=None)
        for n in (npc, unplaced):
            r = client.post(START, json={"npc_id": n.id, "character_id": character.id}, headers=HEADERS)
            assert r.status_code == 409 and r.json()["detail"] == "Житель в другой локации"

    def test_npc_in_battle_409(self, client, db_session, character):
        npc = _npc(db_session)
        _battle(db_session, npc.id)
        r = client.post(START, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Житель сейчас в бою"
        assert _state(db_session, npc.id)[2] is None

    def test_locked_player_409(self, client, db_session, character):
        npc = _npc(db_session)
        character.jailed_until = datetime.utcnow() + timedelta(hours=2)
        db_session.commit()
        r = client.post(START, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 409 and "тюрьм" in r.json()["detail"].lower()
        assert _state(db_session, npc.id)[2] is None


# ═══════════════════════════════════════════════════════════════════════════════ stop

class TestStop:

    def test_stop_and_send_home(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id, location=LOC_TO, room=5)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 200 and r.json() == {"stopped": True, "returned": True, "reason": None}
        assert _state(db_session, npc.id) == (LOC_FROM, "alive", None)
        assert _reload(db_session, npc.id).house_room_id is None

    def test_stop_without_return_stays(self, client, db_session, character, location_moves, location_arrivals):
        npc = _npc(db_session, follow=character.id, location=LOC_TO)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["returned"] is False
        assert _state(db_session, npc.id) == (LOC_TO, "alive", None)
        assert location_moves == [] and location_arrivals == []

    def test_idempotent_and_foreign_pointer_untouched(self, client, db_session, character):
        npc = _npc(db_session, location=LOC_TO)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 200 and r.json() == {"stopped": False, "returned": False, "reason": "not_following"}
        other = _player(db_session)
        theirs = _npc(db_session, name="Чужой", follow=other.id, location=LOC_TO)
        r = client.post(STOP, json={"npc_id": theirs.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["stopped"] is False
        assert _state(db_session, theirs.id) == (LOC_TO, "alive", other.id)
        r = client.post(STOP, json={"npc_id": 999_999, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["reason"] == "not_found"

    def test_dead_npc_is_not_moved(self, client, db_session, character):
        npc = _npc(db_session, status="dead", follow=character.id, location=LOC_TO)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 200 and r.json() == {"stopped": True, "returned": False, "reason": None}
        assert _state(db_session, npc.id) == (LOC_TO, "dead", None)

    def test_in_battle_409_with_move_ok_without(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id, location=LOC_TO)
        _battle(db_session, npc.id)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Житель сейчас в бою"
        assert _state(db_session, npc.id) == (LOC_TO, "alive", character.id)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id}, headers=HEADERS)
        assert r.status_code == 200 and _state(db_session, npc.id) == (LOC_TO, "alive", None)

    def test_already_home_and_missing_home(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = client.post(STOP, json={"npc_id": npc.id, "character_id": character.id,
                                    "return_location_id": LOC_FROM}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["returned"] is False         # already there
        npc2 = _npc(db_session, name="Второй житель", follow=character.id, location=LOC_TO)
        r = client.post(STOP, json={"npc_id": npc2.id, "character_id": character.id,
                                    "return_location_id": LOC_UNKNOWN}, headers=HEADERS)
        assert r.status_code == 200 and r.json()["returned"] is False
        assert _state(db_session, npc2.id) == (LOC_TO, "alive", None)


# ═══════════════════════════════════════════════════════════════════════════════ auth + bodies

class TestAuthAndBodies:

    @pytest.mark.parametrize("url", [START, STOP])
    @pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}, {"X-Internal-Token": ""},
                                         {"X-Internal-Token": INJECTION}])
    def test_401(self, client, db_session, character, url, headers):
        npc = _npc(db_session, follow=character.id if url == STOP else None)
        before = _state(db_session, npc.id)
        r = client.post(url, json={"npc_id": npc.id, "character_id": character.id}, headers=headers)
        assert r.status_code == 401
        assert TOKEN not in r.text
        assert _state(db_session, npc.id) == before

    @pytest.mark.parametrize("url", [START, STOP])
    def test_unset_token_503(self, client, db_session, character, monkeypatch, url):
        monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", "")
        npc = _npc(db_session)
        r = client.post(url, json={"npc_id": npc.id, "character_id": character.id},
                        headers={"X-Internal-Token": ""})
        assert r.status_code == 503

    @pytest.mark.parametrize("url,body", [
        (START, {}),
        (START, {"npc_id": 0, "character_id": 1}),
        (START, {"npc_id": 1, "character_id": -1}),
        (START, {"npc_id": INJECTION, "character_id": 1}),
        (STOP, {"npc_id": 1}),
        (STOP, {"npc_id": 1, "character_id": 1, "return_location_id": 0}),
        (STOP, {"npc_id": 1, "character_id": 1, "return_location_id": INJECTION}),
    ])
    def test_422(self, client, db_session, url, body):
        assert client.post(url, json=body, headers=HEADERS).status_code == 422
        db_session.execute(sa_text("SELECT COUNT(*) FROM characters")).scalar()   # the table is still there

    def test_routes_are_under_the_internal_prefix(self):
        paths = {getattr(r, "path", None) for r in app.routes}
        assert {START, STOP} <= paths


# ═══════════════════════════════════════════════════════════════════════════════ pointer clearing

class TestPointerCleared:

    def _admin_put(self, db_session, npc_id, body):
        _override(db_session, NPC_ADMIN)
        try:
            return TestClient(app, raise_server_exceptions=False).put(f"/characters/admin/npcs/{npc_id}", json=body)
        finally:
            app.dependency_overrides.clear()

    def test_admin_move_clears(self, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = self._admin_put(db_session, npc.id, {"current_location_id": LOC_TO})
        assert r.status_code == 200, r.text
        assert _state(db_session, npc.id) == (LOC_TO, "alive", None)

    def test_admin_status_change_clears(self, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = self._admin_put(db_session, npc.id, {"npc_status": "dead"})
        assert r.status_code == 200, r.text
        assert _state(db_session, npc.id) == (LOC_FROM, "dead", None)

    def test_other_admin_edits_keep_the_pointer(self, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = self._admin_put(db_session, npc.id, {"biography": "Барон в бегах.",
                                                 "current_location_id": LOC_FROM})   # same place
        assert r.status_code == 200, r.text
        assert _state(db_session, npc.id)[2] == character.id

    def test_battle_death_clears(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = client.put(f"/characters/internal/npc-status/{npc.id}", json={"status": "dead"}, headers=HEADERS)
        assert r.status_code == 200, r.text
        assert _state(db_session, npc.id) == (LOC_FROM, "dead", None)

    @pytest.mark.parametrize("body,expected_loc", [
        ({"die": True}, LOC_FROM),
        ({"move_location_id": LOC_TO}, LOC_TO),
        ({"hide": True}, None),
    ])
    def test_fate_clears(self, client, db_session, character, body, expected_loc):
        """FEAT-252 interplay: a fate on an escorted NPC ends the follow (the escort sweep closes the attempt)."""
        npc = _npc(db_session, follow=character.id)
        r = client.post("/characters/internal/npc-fate/apply", json={"npc_id": npc.id, "op_key": "q1:n1", **body},
                        headers=HEADERS)
        assert r.status_code == 200, r.text
        loc, _status, follow = _state(db_session, npc.id)
        assert loc == expected_loc and follow is None

    def test_fate_role_only_keeps_the_pointer(self, client, db_session, character):
        npc = _npc(db_session, follow=character.id)
        r = client.post("/characters/internal/npc-fate/apply",
                        json={"npc_id": npc.id, "op_key": "q1:n1", "set_role": "priest"}, headers=HEADERS)
        assert r.status_code == 200, r.text
        assert _state(db_session, npc.id)[2] == character.id

    def test_clear_pointer_helper(self, db_session, character):
        npc = _npc(db_session, follow=character.id)
        assert npc_follow.clear_pointer(npc) is True and npc.npc_follow_character_id is None
        assert npc_follow.clear_pointer(npc) is False


# ═══════════════════════════════════════════════════════════════════════════════ «В пути с …»

class TestEscortedByBadge:

    def test_by_location_lists_escorted_by(self, db_session, character):
        walking = _npc(db_session, follow=character.id)
        free = _npc(db_session, name="Свободный житель")
        _override(db_session)
        try:
            r = TestClient(app, raise_server_exceptions=False).get(
                "/characters/npcs/by_location", params={"location_id": LOC_FROM})
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 200, r.text
        by_id = {n["id"]: n for n in r.json()}
        assert by_id[walking.id]["escorted_by"] == {"id": character.id, "name": "Подопытный"}
        assert by_id[free.id]["escorted_by"] is None
        # the raw pointer column itself is never exposed
        assert all("npc_follow_character_id" not in n for n in r.json())

    def test_escorted_by_helper(self, db_session, character):
        a = _npc(db_session, follow=character.id)
        b = _npc(db_session, name="Б")
        assert npc_follow.escorted_by(db_session, [a.id, b.id]) == {a.id: {"id": character.id, "name": "Подопытный"}}
        assert npc_follow.escorted_by(db_session, []) == {}


# ═══════════════════════════════════════════════════════════════════════════════ migration 061

def _load(name):
    spec = importlib.util.spec_from_file_location(f"m_{name}", os.path.join(VERSIONS, name))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestMigration061:

    def test_chain_and_head(self):
        mod = _load("061_npc_follow.py")
        assert mod.revision == "061_npc_follow" and len(mod.revision) <= 32
        assert mod.down_revision == "060_npc_ai_fields"
        revs, downs = set(), set()
        for name in os.listdir(VERSIONS):
            if name.endswith(".py"):
                m = _load(name)
                revs.add(m.revision)
                d = m.down_revision
                downs.update(x for x in (d if isinstance(d, (tuple, list)) else (d,)) if x)
        assert revs - downs == {"061_npc_follow"}

    def test_model_column_and_index_name(self):
        col = models.Character.__table__.c.npc_follow_character_id
        assert col.nullable is True
        mod = _load("061_npc_follow.py")
        assert (mod._TABLE, mod._COLUMN, mod._INDEX) == ("characters", "npc_follow_character_id",
                                                         "ix_characters_npc_follow")
