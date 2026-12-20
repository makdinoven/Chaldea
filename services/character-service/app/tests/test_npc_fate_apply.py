"""FEAT-252 QA (task #10) — ``POST /characters/internal/npc-fate/apply`` («судьба жителя» from locations-service).

Covered on a real SQLite session (fixtures of `test_admin_move_character`: Locations / battles tables):

* internal-token auth (401 without / with a wrong token, nothing changed);
* death «за кадром»: alive -> dead, no reputation / renown / crime rows, a guard dies too and its patrol goes back
  to a post; an already dead NPC is not touched again;
* move / hide: location set / cleared, ``house_room_id`` cleared, NO movement-feed batch (FEAT-250) and no quest
  arrival event; 422 for a missing location; 409 while the NPC is in an active battle (a role change is still
  allowed);
* role: the shared ``npc_fate.apply_role_change`` side effects (teleport links purged, patrol disabled), ``""``
  clears the role, and the admin NPC form goes through the same helper;
* biography line idempotent on retry; ``before`` / ``after`` / ``changed`` of the response;
* 404: unknown id, a player character, a mob; 422 schema matrix; injection text stored literally.
"""

from datetime import datetime
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import models
import npc_fate
from auth_http import UserRead
from main import app, get_db
from tests.test_admin_move_character import (  # noqa: F401  (fixtures)
    LOC_FROM, LOC_TO, LOC_UNKNOWN, _override, _reload, character, db_session,
)

TOKEN = "feat252-token"
HEADERS = {"X-Internal-Token": TOKEN}
URL = "/characters/internal/npc-fate/apply"
INJECTION = "x' OR '1'='1'; DROP TABLE characters; --"
NPC_ADMIN = UserRead(id=1, username="admin", role="admin",
                     permissions=["npcs:read", "npcs:create", "npcs:update", "npcs:delete"])


def _npc(db, name="Филипп", role="ruler", status="alive", location=LOC_FROM, bio="Сенатор.", is_npc=True):
    npc = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, appearance="", avatar="",
                           is_npc=is_npc, npc_role=role, npc_status=status, current_location_id=location,
                           biography=bio, level=1, stat_points=0, currency_balance=0)
    db.add(npc)
    db.commit()
    db.refresh(npc)
    return npc


@pytest.fixture
def client(db_session, monkeypatch):
    monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", TOKEN)

    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def _apply(client, npc_id, headers=HEADERS, **body):
    return client.post(URL, json={"npc_id": npc_id, "op_key": f"q1:n{npc_id}", **body}, headers=headers)


def _count(db, table):
    return db.execute(sa_text(f"SELECT COUNT(*) FROM {table}")).scalar()


def _patrol(db, npc_id, mode="route"):
    db.add(models.GuardPatrol(npc_id=npc_id, mode=mode, updated_at=datetime.utcnow()))
    db.commit()


def _battle(db, npc_id, status="in_progress"):
    db.execute(sa_text("INSERT INTO battles (id, status) VALUES (1, :s)"), {"s": status})
    db.execute(sa_text("INSERT INTO battle_participants (battle_id, character_id) VALUES (1, :c)"), {"c": npc_id})
    db.commit()


# ═══════════════════════════════════════════════════════════════════════════════ auth

class TestAuth:

    @pytest.mark.parametrize("headers", [{}, {"X-Internal-Token": "wrong"}, {"X-Internal-Token": ""}])
    def test_without_a_valid_token_401(self, client, db_session, headers):
        npc = _npc(db_session)
        r = _apply(client, npc.id, headers=headers, die=True)
        assert r.status_code == 401
        assert _reload(db_session, npc.id).npc_status == "alive"

    def test_unset_service_token_refuses(self, client, db_session, monkeypatch):
        monkeypatch.setattr(auth_http, "INTERNAL_SERVICE_TOKEN", "")
        npc = _npc(db_session)
        assert _apply(client, npc.id, headers={"X-Internal-Token": ""}, die=True).status_code == 503
        assert _reload(db_session, npc.id).npc_status == "alive"

    def test_route_is_under_the_internal_prefix(self):
        assert any(getattr(r, "path", None) == URL for r in app.routes)


# ═══════════════════════════════════════════════════════════════════════════════ death

class TestDeath:

    def test_dies_without_reputation_or_crime(self, client, db_session):
        npc = _npc(db_session)
        tables = ("character_reputation", "reputation_log", "law_crimes", "law_log", "renown_log",
                  "character_renown")
        before = {t: _count(db_session, t) for t in tables}
        r = _apply(client, npc.id, die=True)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["ok"] is True and body["changed"] == ["status"]
        assert body["before"] == {"npc_status": "alive", "location_id": LOC_FROM, "npc_role": "ruler",
                                  "bio_len": len("Сенатор.")}
        assert body["after"]["npc_status"] == "dead"
        npc = _reload(db_session, npc.id)
        assert npc.npc_status == "dead" and npc.current_location_id == LOC_FROM
        assert {t: _count(db_session, t) for t in tables} == before

    def test_guard_dies_and_stops_patrolling(self, client, db_session):
        guard = _npc(db_session, name="Отто", role="guard")
        _patrol(db_session, guard.id, mode="route")
        assert _apply(client, guard.id, die=True).status_code == 200
        assert _reload(db_session, guard.id).npc_status == "dead"
        db_session.expire_all()
        assert db_session.query(models.GuardPatrol).get(guard.id).mode == "post"
        assert _count(db_session, "law_crimes") == 0

    def test_already_dead_is_left_alone(self, client, db_session):
        npc = _npc(db_session, status="dead")
        r = _apply(client, npc.id, die=True)
        assert r.status_code == 200 and r.json()["changed"] == []
        assert r.json()["before"]["npc_status"] == "dead"

    def test_retry_is_idempotent(self, client, db_session):
        npc = _npc(db_session)
        assert _apply(client, npc.id, die=True, bio_append="Пал.").json()["changed"] == ["status", "biography"]
        assert _apply(client, npc.id, die=True, bio_append="Пал.").json()["changed"] == []
        assert _reload(db_session, npc.id).biography == "Сенатор.\n\nПал."

    def test_in_battle_is_409_and_nothing_changes(self, client, db_session):
        npc = _npc(db_session)
        _battle(db_session, npc.id)
        r = _apply(client, npc.id, die=True, bio_append="Пал.")
        assert r.status_code == 409 and r.json()["detail"] == "Житель сейчас в бою"
        npc = _reload(db_session, npc.id)
        assert npc.npc_status == "alive" and npc.biography == "Сенатор."

    def test_finished_battle_does_not_block(self, client, db_session):
        npc = _npc(db_session)
        _battle(db_session, npc.id, status="finished")
        assert _apply(client, npc.id, die=True).status_code == 200


# ═══════════════════════════════════════════════════════════════════════════════ move / hide

class TestMoveAndHide:

    def test_move_is_not_a_movement_feed_entry(self, client, db_session, location_moves, location_arrivals):
        npc = _npc(db_session)
        npc.house_room_id = 77
        db_session.commit()
        r = _apply(client, npc.id, move_location_id=LOC_TO)
        assert r.status_code == 200 and r.json()["changed"] == ["location"]
        assert r.json()["after"]["location_id"] == LOC_TO
        npc = _reload(db_session, npc.id)
        assert npc.current_location_id == LOC_TO and npc.house_room_id is None
        assert location_moves == []                     # FEAT-250: NPCs never reach the feed
        assert location_arrivals == []                  # and no quest `visit_location` event

    def test_hide(self, client, db_session, location_moves):
        npc = _npc(db_session)
        r = _apply(client, npc.id, hide=True)
        assert r.status_code == 200 and r.json()["after"]["location_id"] is None
        assert _reload(db_session, npc.id).current_location_id is None
        assert location_moves == []
        assert _apply(client, npc.id, hide=True).json()["changed"] == []          # already hidden

    def test_move_to_the_same_place_changes_nothing(self, client, db_session):
        npc = _npc(db_session)
        assert _apply(client, npc.id, move_location_id=LOC_FROM).json()["changed"] == []

    def test_missing_location_is_422(self, client, db_session):
        npc = _npc(db_session)
        r = _apply(client, npc.id, move_location_id=LOC_UNKNOWN, set_role="priest")
        assert r.status_code == 422 and r.json()["detail"] == "Локация не найдена"
        npc = _reload(db_session, npc.id)
        assert npc.current_location_id == LOC_FROM and npc.npc_role == "ruler"

    def test_move_in_battle_409_but_role_only_is_allowed(self, client, db_session):
        npc = _npc(db_session)
        _battle(db_session, npc.id, status="pending")
        assert _apply(client, npc.id, move_location_id=LOC_TO).status_code == 409
        assert _apply(client, npc.id, hide=True).status_code == 409
        r = _apply(client, npc.id, set_role="priest")
        assert r.status_code == 200 and _reload(db_session, npc.id).npc_role == "priest"


# ═══════════════════════════════════════════════════════════════════════════════ role / biography

class TestRoleAndBiography:

    def test_teleport_master_loses_links(self, client, db_session):
        tm = _npc(db_session, name="Портальщик", role="teleport_master")
        other = _npc(db_session, name="Другой", role="teleport_master")
        db_session.add_all([models.TeleportLink(from_npc_id=tm.id, to_npc_id=other.id, cost_gold=5),
                            models.TeleportLink(from_npc_id=other.id, to_npc_id=tm.id, cost_gold=5)])
        db_session.commit()
        r = _apply(client, tm.id, set_role="priest")
        assert r.status_code == 200 and r.json()["changed"] == ["role"]
        assert _count(db_session, "teleport_links") == 0

    def test_guard_leaving_the_role_goes_to_a_post(self, client, db_session):
        guard = _npc(db_session, role="guard")
        _patrol(db_session, guard.id, mode="zone")
        assert _apply(client, guard.id, set_role="merchant").status_code == 200
        db_session.expire_all()
        assert db_session.query(models.GuardPatrol).get(guard.id).mode == "post"

    def test_empty_role_clears_and_same_role_is_no_change(self, client, db_session):
        npc = _npc(db_session)
        assert _apply(client, npc.id, set_role="ruler").json()["changed"] == []
        r = _apply(client, npc.id, set_role="")
        assert r.status_code == 200 and r.json()["changed"] == ["role"]
        assert _reload(db_session, npc.id).npc_role is None

    def test_bio_on_empty_biography_and_injection_literal(self, client, db_session):
        npc = _npc(db_session, bio=None)
        assert _apply(client, npc.id, bio_append=f"  {INJECTION}  ").status_code == 200
        assert _reload(db_session, npc.id).biography == INJECTION
        assert _count(db_session, "characters") >= 1

    def test_admin_form_uses_the_shared_helper(self, db_session):
        tm = _npc(db_session, name="Портальщик", role="teleport_master")
        other = _npc(db_session, name="Другой", role="merchant")
        db_session.add(models.TeleportLink(from_npc_id=tm.id, to_npc_id=other.id, cost_gold=5))
        db_session.commit()
        _override(db_session, NPC_ADMIN)
        try:
            with patch.object(npc_fate, "apply_role_change", wraps=npc_fate.apply_role_change) as spy:
                r = TestClient(app, raise_server_exceptions=False).put(f"/characters/admin/npcs/{tm.id}",
                                                                       json={"npc_role": "sage"})
        finally:
            app.dependency_overrides.clear()
        assert r.status_code == 200, r.text
        assert spy.call_count == 1 and spy.call_args.args[2] == "teleport_master"
        assert _count(db_session, "teleport_links") == 0


# ═══════════════════════════════════════════════════════════════════════════════ refusals

class TestRefusals:

    def test_unknown_player_and_mob_are_404(self, client, db_session, character):
        mob = _npc(db_session, name="Волк", role="mob")
        for npc_id in (999_999, character.id, mob.id):
            r = _apply(client, npc_id, die=True)
            assert r.status_code == 404 and r.json()["detail"] == "НПС не найден"
        assert _reload(db_session, mob.id).npc_status == "alive"
        assert _reload(db_session, character.id).current_location_id == LOC_FROM

    @pytest.mark.parametrize("body", [
        {},                                                       # no effect
        {"bio_append": "   "},
        {"die": True, "move_location_id": LOC_TO},
        {"die": True, "hide": True},
        {"move_location_id": LOC_TO, "hide": True},
        {"set_role": "mob"},
        {"set_role": "emperor"},
        {"set_role": INJECTION},
        {"bio_append": "я" * 501},
        {"move_location_id": 0},
    ])
    def test_schema_422(self, client, db_session, body):
        npc = _npc(db_session)
        assert _apply(client, npc.id, **body).status_code == 422
        npc = _reload(db_session, npc.id)
        assert (npc.npc_status, npc.current_location_id, npc.npc_role, npc.biography) == \
            ("alive", LOC_FROM, "ruler", "Сенатор.")

    def test_bad_npc_id_and_long_op_key(self, client, db_session):
        assert client.post(URL, json={"npc_id": 0, "die": True}, headers=HEADERS).status_code == 422
        assert client.post(URL, json={"npc_id": "abc", "die": True}, headers=HEADERS).status_code == 422
        npc = _npc(db_session)
        assert client.post(URL, json={"npc_id": npc.id, "op_key": "k" * 65, "die": True},
                           headers=HEADERS).status_code == 422

    def test_role_whitelist_matches_locations_service(self):
        assert "mob" not in npc_fate.__dict__.get("NPC_FATE_ROLES", ())
        import schemas
        assert "mob" not in schemas.NPC_FATE_ROLES and len(schemas.NPC_FATE_ROLES) == 27
