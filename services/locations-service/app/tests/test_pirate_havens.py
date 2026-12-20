"""FEAT-217 (T13): pirate havens, player ship decks and owner entitlement in locations-service, on a real SQLite DB.

* ``Locations.is_pirate_haven``: admin create / update (crud + routes), null semantics, every read payload;
  validation (400): only on a port (``crud.PIRATE_HAVEN_PORTS_ONLY``), never together with ``is_customs``
  (``crud.PIRATE_HAVEN_NOT_CUSTOMS``) — checked against the resulting state, nothing written on a refusal;
* ``POST /locations/internal/ship-decks`` (§3.8 L1): token (401 missing / wrong, 503 unset), a new deck in a
  hidden-country region, renaming an orphan deck, refusals 404 / 400 / 409 (incl. «already a ship deck»),
  input validation 422, injection-like names stored verbatim;
* ``sea_read`` owner entitlement (§3.0 T2): the owner of a ``kind = 'owned'`` ship boards without a pass, others
  still need one; ``docked_ships[].is_owned``; an older character-service schema (no ``kind`` /
  ``owner_character_id``) falls back to the legacy query without errors;
* migration ``062_pirate_havens``: id <= 32 chars, revises ``061_customs_posts``, single head.
"""
import os
import re
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import schemas  # noqa: E402
import sea_read  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from sea_sqlite import (  # noqa: E402
    CHAR, DECK, DECK2, HIDDEN_LAND, LAND, LAND2, OTHER_CHAR, PORT_A, PORT_B, PORT_C, R_COAST, R_SEA, R_SHIPS, SHIP,
    SHIP2, SHIP_NAME, SHIP2_NAME, Z1, build_world,
)

ADMIN = UserRead(id=1, username="admin", role="admin",
                 permissions=["locations:read", "locations:create", "locations:update", "locations:delete"])
TOKEN = "test-internal-token"
DECKS_URL = "/locations/internal/ship-decks"
INJECTION = "Корабль'); DROP TABLE Locations; -- <script>alert(1)</script>"

VERSIONS_DIR = Path(__file__).resolve().parent.parent / "alembic" / "versions"
HAVEN_REVISION = "062_pirate_havens"
# FEAT-218: the quest repair migrations (063 -> 064) sit on top of 062; FEAT-219 065 is the head.
QUEST_SCHEMA_REVISION = "063_quest_rework_schema"
HEAD_REVISION = "090_quest_lead_letters"  # FEAT-249 stage 3 (090 quest lead letters)
CUSTOMS_REVISION = "061_customs_posts"
MAX_REVISION_LEN = 32


@pytest.fixture()
def world(tmp_path):
    return build_world(tmp_path / "havens.db")


@pytest.fixture()
def owned_world(tmp_path):
    """The sea world with the character-service 056 columns on ``sea_ships``; ship 1 belongs to CHAR."""
    w = build_world(tmp_path / "owned.db")
    w.sql("ALTER TABLE sea_ships ADD COLUMN kind VARCHAR(10) NOT NULL DEFAULT 'line'")
    w.sql("ALTER TABLE sea_ships ADD COLUMN owner_character_id INTEGER NULL")
    w.ship(SHIP, kind="owned", owner_character_id=CHAR)
    return w


@pytest.fixture(autouse=True)
def _clean_overrides():
    main.app.dependency_overrides.clear()
    yield
    main.app.dependency_overrides.clear()


@pytest.fixture()
def token(monkeypatch):
    monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", TOKEN)
    return TOKEN


def _client(world, user=ADMIN):
    main.app.dependency_overrides[get_db] = world.db_override()
    if user is not None:
        main.app.dependency_overrides[get_current_user_via_http] = lambda: user
    return TestClient(main.app)


def _haven(world, loc_id):
    return bool(world.sql("SELECT is_pirate_haven FROM Locations WHERE id = :i", i=loc_id)[0][0])


def _set(world, loc_id, **cols):
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    world.sql(f"UPDATE Locations SET {sets} WHERE id = :lid", lid=loc_id, **cols)


def _update(loc_id, **fields):
    return lambda s: crud.update_location(s, loc_id, schemas.LocationUpdate(**fields))


def _create(**fields):
    base = {"name": "Бухта Контрабандистов", "region_id": R_COAST}
    base.update(fields)
    return lambda s: crud.create_location(s, schemas.LocationCreate(**base))


def _refused(world, coro_fn, detail):
    with pytest.raises(HTTPException) as e:
        world.run(coro_fn)
    assert e.value.status_code == 400
    assert e.value.detail == detail


# ===========================================================================
# 1. The flag: create / update (crud)
# ===========================================================================

class TestFlagCrud:
    def test_column_defaults_to_false(self, world):
        assert all(not bool(r[0]) for r in world.sql("SELECT is_pirate_haven FROM Locations"))

    def test_port_becomes_haven_and_back(self, world):
        world.run(_update(PORT_A, is_pirate_haven=True))
        assert _haven(world, PORT_A) is True
        world.run(_update(PORT_A, is_pirate_haven=False))
        assert _haven(world, PORT_A) is False

    def test_create_port_haven(self, world):
        loc = world.run(_create(is_port=True, is_pirate_haven=True))
        assert _haven(world, loc.id) is True

    @pytest.mark.parametrize("value", [None, False])
    def test_create_without_flag_is_not_a_haven(self, world, value):
        loc = world.run(_create(is_pirate_haven=value))
        assert _haven(world, loc.id) is False

    def test_explicit_null_keeps_value(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        world.run(_update(PORT_A, is_pirate_haven=None, name="Пиратская бухта"))
        assert _haven(world, PORT_A) is True
        assert world.loc(PORT_A)["name"] == "Пиратская бухта"

    def test_unrelated_update_keeps_value(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        world.run(_update(PORT_A, description="Здесь не задают вопросов"))
        assert _haven(world, PORT_A) is True

    def test_haven_and_port_in_one_request(self, world):
        world.run(_update(LAND, is_port=True, is_pirate_haven=True))
        assert _haven(world, LAND) is True and world.loc(LAND)["is_port"] is True


# ===========================================================================
# 2. Validation: ports only, never a customs post
# ===========================================================================

class TestValidation:
    def test_plain_location_refused(self, world):
        _refused(world, _update(LAND, is_pirate_haven=True), crud.PIRATE_HAVEN_PORTS_ONLY)
        assert _haven(world, LAND) is False

    @pytest.mark.parametrize("loc", [Z1, DECK, HIDDEN_LAND])
    def test_zone_deck_hidden_land_refused(self, world, loc):
        _refused(world, _update(loc, is_pirate_haven=True), crud.PIRATE_HAVEN_PORTS_ONLY)
        assert _haven(world, loc) is False

    def test_create_non_port_haven_refused(self, world):
        _refused(world, _create(is_pirate_haven=True), crud.PIRATE_HAVEN_PORTS_ONLY)
        assert world.sql("SELECT COUNT(*) FROM Locations WHERE name = 'Бухта Контрабандистов'")[0][0] == 0

    # PORT_C: a port that is on no ship's route (PORT_A / PORT_B cannot stop being ports at all, FEAT-213).
    def test_haven_cannot_stop_being_a_port(self, world):
        _set(world, PORT_C, is_pirate_haven=1)
        _refused(world, _update(PORT_C, is_port=False), crud.PIRATE_HAVEN_PORTS_ONLY)
        assert world.loc(PORT_C)["is_port"] is True

    def test_unflag_and_unport_in_one_request_allowed(self, world):
        _set(world, PORT_C, is_pirate_haven=1)
        world.run(_update(PORT_C, is_pirate_haven=False, is_port=False))
        assert _haven(world, PORT_C) is False and world.loc(PORT_C)["is_port"] is False

    def test_haven_and_customs_together_refused(self, world):
        _refused(world, _update(PORT_A, is_pirate_haven=True, is_customs=True), crud.PIRATE_HAVEN_NOT_CUSTOMS)
        assert _haven(world, PORT_A) is False
        assert not bool(world.sql(f"SELECT is_customs FROM Locations WHERE id = {PORT_A}")[0][0])

    def test_customs_port_cannot_become_haven(self, world):
        _set(world, PORT_A, is_customs=1)
        _refused(world, _update(PORT_A, is_pirate_haven=True), crud.PIRATE_HAVEN_NOT_CUSTOMS)
        assert _haven(world, PORT_A) is False

    def test_haven_cannot_become_customs(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        _refused(world, _update(PORT_A, is_customs=True), crud.PIRATE_HAVEN_NOT_CUSTOMS)
        assert not bool(world.sql(f"SELECT is_customs FROM Locations WHERE id = {PORT_A}")[0][0])

    def test_create_haven_customs_refused(self, world):
        _refused(world, _create(is_port=True, is_pirate_haven=True, is_customs=True),
                 crud.PIRATE_HAVEN_NOT_CUSTOMS)

    def test_swap_customs_for_haven_in_one_request(self, world):
        _set(world, PORT_A, is_customs=1)
        world.run(_update(PORT_A, is_customs=False, is_pirate_haven=True))
        assert _haven(world, PORT_A) is True

    def test_validator_unit(self):
        crud.validate_pirate_haven_flag(None, {})
        crud.validate_pirate_haven_flag(None, {"is_pirate_haven": False, "is_customs": True})
        crud.validate_pirate_haven_flag(None, {"is_pirate_haven": True, "is_port": True})
        with pytest.raises(HTTPException) as e:
            crud.validate_pirate_haven_flag(None, {"is_pirate_haven": True})
        assert e.value.detail == crud.PIRATE_HAVEN_PORTS_ONLY


# ===========================================================================
# 3. Admin routes
# ===========================================================================

class TestAdminRoutes:
    def test_create_route_returns_flag(self, world):
        r = _client(world).post("/locations/", json={"name": "Тортуга", "region_id": R_COAST,
                                                     "is_port": True, "is_pirate_haven": True})
        assert r.status_code == 200, r.text
        assert r.json()["is_pirate_haven"] is True
        assert _haven(world, r.json()["id"]) is True

    def test_create_route_default_false(self, world):
        r = _client(world).post("/locations/", json={"name": "Застава", "region_id": R_COAST})
        assert r.status_code == 200, r.text
        assert r.json()["is_pirate_haven"] is False

    def test_update_route_returns_flag(self, world):
        c = _client(world)
        r = c.put(f"/locations/{PORT_A}/update", json={"is_pirate_haven": True})
        assert r.status_code == 200, r.text
        assert r.json()["is_pirate_haven"] is True
        r = c.put(f"/locations/{PORT_A}/update", json={"is_pirate_haven": None, "name": "Тортуга"})
        assert r.status_code == 200, r.text
        assert r.json()["is_pirate_haven"] is True

    def test_update_route_not_port_400(self, world):
        r = _client(world).put(f"/locations/{LAND}/update", json={"is_pirate_haven": True})
        assert r.status_code == 400
        assert r.json()["detail"] == crud.PIRATE_HAVEN_PORTS_ONLY

    def test_update_route_customs_400(self, world):
        r = _client(world).put(f"/locations/{PORT_A}/update", json={"is_pirate_haven": True, "is_customs": True})
        assert r.status_code == 400
        assert r.json()["detail"] == crud.PIRATE_HAVEN_NOT_CUSTOMS
        assert _haven(world, PORT_A) is False

    def test_create_route_not_port_400(self, world):
        r = _client(world).post("/locations/", json={"name": "Лес", "region_id": R_COAST, "is_pirate_haven": True})
        assert r.status_code == 400
        assert r.json()["detail"] == crud.PIRATE_HAVEN_PORTS_ONLY

    def test_flag_needs_update_permission(self, world):
        nobody = UserRead(id=2, username="player", role="user", permissions=[])
        r = _client(world, nobody).put(f"/locations/{PORT_A}/update", json={"is_pirate_haven": True})
        assert r.status_code == 403
        assert _haven(world, PORT_A) is False

    def test_string_flag_422(self, world):
        r = _client(world).put(f"/locations/{PORT_A}/update", json={"is_pirate_haven": "гавань"})
        assert r.status_code == 422
        assert _haven(world, PORT_A) is False


# ===========================================================================
# 4. Read payloads
# ===========================================================================

def _no_side_reads():
    names = {
        "get_players_in_location": [], "get_npcs_in_location": [], "get_posts_by_location": [],
        "get_likes_for_posts": {}, "gates_for_posts": {}, "pending_gates_for_posts": {},
        "get_location_loot": [], "is_favorited": False, "lazy_restore_depleted_nodes": None,
        "fetch_gathering_nodes_with_active_sessions": [],
    }
    patches = [patch.object(crud, n, AsyncMock(return_value=v)) for n, v in names.items()]
    patches.append(patch.object(crud.faction_read, "access_marks", AsyncMock(return_value={})))
    return patches


def _client_details(world, loc_id, character_id=None):
    patches = _no_side_reads()
    for p in patches:
        p.start()
    try:
        return world.run(lambda s: crud.get_client_location_details(s, loc_id, viewer_character_id=character_id))
    finally:
        for p in patches:
            p.stop()


class TestReadPayloads:
    def test_location_details(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        c = _client(world)
        assert c.get(f"/locations/{PORT_A}/details").json()["is_pirate_haven"] is True
        assert c.get(f"/locations/{PORT_B}/details").json()["is_pirate_haven"] is False

    def test_region_details(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        world.sql(f"UPDATE Regions SET entrance_location_id = {PORT_A} WHERE id = {R_COAST}")
        data = world.run(lambda s: crud.get_region_full_details(s, R_COAST))
        assert data["entrance_location"]["id"] == PORT_A
        assert data["entrance_location"]["is_pirate_haven"] is True

    def test_client_details(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        data = _client_details(world, PORT_A)
        other = _client_details(world, PORT_B)
        assert data["is_pirate_haven"] is True and other["is_pirate_haven"] is False
        assert schemas.LocationClientDetails(**data).is_pirate_haven is True

    def test_world_graph(self, world):
        _set(world, PORT_A, is_pirate_haven=1)
        nodes = {n["id"]: n for n in world.run(crud.get_world_graph)["locations"]}
        assert nodes[PORT_A]["is_pirate_haven"] is True
        assert nodes[PORT_B]["is_pirate_haven"] is False
        assert nodes[LAND]["is_pirate_haven"] is False

    def test_read_schemas_default_false(self):
        assert schemas.LocationRead.__fields__["is_pirate_haven"].default is False
        assert schemas.LocationCreateResponse.__fields__["is_pirate_haven"].default is False


# ===========================================================================
# 5. Internal: POST /locations/internal/ship-decks
# ===========================================================================

def _deck_post(world, body, headers=None):
    main.app.dependency_overrides[get_db] = world.db_override()
    return TestClient(main.app).post(DECKS_URL, json=body, headers=headers if headers is not None
                                     else {"X-Internal-Token": TOKEN})


def _loc_row(world, loc_id):
    rows = world.sql("SELECT name, region_id, district_id, type, image_url, is_port, is_sea_zone, "
                     "is_customs, is_pirate_haven, parent_id FROM Locations WHERE id = :i", i=loc_id)
    return rows[0] if rows else None


class TestShipDeckToken:
    BODY = {"region_id": R_SHIPS, "name": "Палуба «Чайки»"}

    def _count(self, world):
        return world.sql("SELECT COUNT(*) FROM Locations")[0][0]

    def test_missing_token_401(self, world, token):
        before = self._count(world)
        r = _deck_post(world, self.BODY, headers={})
        assert r.status_code == 401
        assert self._count(world) == before

    def test_wrong_token_401(self, world, token):
        before = self._count(world)
        r = _deck_post(world, self.BODY, headers={"X-Internal-Token": "nope"})
        assert r.status_code == 401
        assert self._count(world) == before

    def test_token_unset_503(self, world, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "")
        before = self._count(world)
        r = _deck_post(world, self.BODY, headers={"X-Internal-Token": ""})
        assert r.status_code == 503
        assert self._count(world) == before

    def test_admin_jwt_is_not_enough(self, world, token):
        main.app.dependency_overrides[get_current_user_via_http] = lambda: ADMIN
        r = _deck_post(world, self.BODY, headers={"Authorization": "Bearer x"})
        assert r.status_code == 401


class TestShipDeckCreate:
    def test_creates_plain_location(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба «Чайки»", "image_url": "decks/gull.png"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert set(body) == {"location_id", "name"} and body["name"] == "Палуба «Чайки»"
        name, region, district, typ, img, port, zone, customs, haven, parent = _loc_row(world, body["location_id"])
        assert (name, int(region), district, typ, img, parent) == \
            ("Палуба «Чайки»", R_SHIPS, None, "location", "decks/gull.png", None)
        assert not any(bool(x) for x in (port, zone, customs, haven))
        assert world.links(body["location_id"]) == []

    def test_create_without_image(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба"})
        assert r.status_code == 201, r.text
        assert _loc_row(world, r.json()["location_id"])[4] in ("", None)

    def test_name_trimmed(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "  Палуба «Ворона»  "})
        assert r.status_code == 201
        assert r.json()["name"] == "Палуба «Ворона»"

    def test_too_long_image_url_is_dropped_not_failed(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "image_url": "x" * 400})
        assert r.status_code == 201, r.text
        assert _loc_row(world, r.json()["location_id"])[4] == ""

    def test_two_decks_are_distinct(self, world, token):
        a = _deck_post(world, {"region_id": R_SHIPS, "name": "A"}).json()["location_id"]
        b = _deck_post(world, {"region_id": R_SHIPS, "name": "B"}).json()["location_id"]
        assert a != b

    def test_unknown_region_404(self, world, token):
        before = world.sql("SELECT COUNT(*) FROM Locations")[0][0]
        r = _deck_post(world, {"region_id": 999, "name": "Палуба"})
        assert r.status_code == 404
        assert r.json()["detail"] == crud.SHIP_DECK_REGION_NOT_FOUND
        assert world.sql("SELECT COUNT(*) FROM Locations")[0][0] == before

    def test_visible_region_400(self, world, token):
        before = world.sql("SELECT COUNT(*) FROM Locations")[0][0]
        r = _deck_post(world, {"region_id": R_COAST, "name": "Палуба"})
        assert r.status_code == 400
        assert r.json()["detail"] == crud.SHIP_DECK_REGION_NOT_HIDDEN
        assert world.sql("SELECT COUNT(*) FROM Locations")[0][0] == before

    def test_injection_like_name_stored_verbatim(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": INJECTION[:100]})
        assert r.status_code == 201, r.text
        assert _loc_row(world, r.json()["location_id"])[0] == INJECTION[:100]
        assert world.sql("SELECT COUNT(*) FROM Locations")[0][0] > 0


class TestShipDeckRename:
    def test_orphan_renamed_and_reimaged(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба «Чайки»", "image_url": "decks/gull.png",
                               "location_id": HIDDEN_LAND})
        assert r.status_code == 201, r.text
        assert r.json() == {"location_id": HIDDEN_LAND, "name": "Палуба «Чайки»"}
        row = _loc_row(world, HIDDEN_LAND)
        assert (row[0], row[4]) == ("Палуба «Чайки»", "decks/gull.png")

    def test_rename_without_image_keeps_old_image(self, world, token):
        before = world.sql("SELECT COUNT(*) FROM Locations")[0][0]
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Новое имя", "location_id": HIDDEN_LAND})
        assert r.status_code == 201
        assert _loc_row(world, HIDDEN_LAND)[4] == f"img/{HIDDEN_LAND}.png"
        assert world.sql("SELECT COUNT(*) FROM Locations")[0][0] == before

    def test_orphan_in_district_of_the_region(self, world, token):
        world.sql(f"INSERT INTO Districts (id, name, region_id, description, sort_order) "
                  f"VALUES (900, 'Верфь', {R_SHIPS}, '', 0)")
        _set(world, HIDDEN_LAND, region_id=None, district_id=900)
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": HIDDEN_LAND})
        assert r.status_code == 201, r.text

    def test_unknown_location_404(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": 9999})
        assert r.status_code == 404
        assert r.json()["detail"] == crud.SHIP_DECK_NOT_FOUND

    def test_other_region_409(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": LAND2})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_OTHER_REGION
        assert _loc_row(world, LAND2)[0] == "Маяк"

    def test_sea_zone_409(self, world, token):
        r = _deck_post(world, {"region_id": R_SEA, "name": "Палуба", "location_id": Z1})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_NOT_PLAIN

    def test_port_409(self, world, token):
        _set(world, HIDDEN_LAND, is_port=1)
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": HIDDEN_LAND})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_NOT_PLAIN

    def test_with_neighbours_409(self, world, token):
        world.link(HIDDEN_LAND, LAND)
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": HIDDEN_LAND})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_HAS_LINKS
        assert _loc_row(world, HIDDEN_LAND)[0] == "Безымянный риф"

    def test_with_arrow_409(self, world, token):
        world.sql(f"INSERT INTO region_transition_arrows (id, region_id, target_region_id) "
                  f"VALUES (1, {R_SHIPS}, {R_COAST})")
        world.sql(f"INSERT INTO arrow_neighbors (location_id, arrow_id, energy_cost) VALUES ({HIDDEN_LAND}, 1, 0)")
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Палуба", "location_id": HIDDEN_LAND})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_HAS_LINKS

    @pytest.mark.parametrize("deck,ship_name", [(DECK, SHIP_NAME), (DECK2, SHIP2_NAME)])
    def test_already_a_ship_deck_409(self, world, token, deck, ship_name):
        old = _loc_row(world, deck)[0]
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "Чужая палуба", "location_id": deck})
        assert r.status_code == 409
        assert r.json()["detail"] == crud.SHIP_DECK_TAKEN.format(name=ship_name)
        assert _loc_row(world, deck)[0] == old

    def test_region_checked_before_location(self, world, token):
        r = _deck_post(world, {"region_id": R_COAST, "name": "Палуба", "location_id": LAND})
        assert r.status_code == 400
        assert _loc_row(world, LAND)[0] == "Прибрежный тракт"


class TestShipDeckInput:
    @pytest.mark.parametrize("body", [
        {},
        {"name": "Палуба"},
        {"region_id": R_SHIPS},
        {"region_id": 0, "name": "Палуба"},
        {"region_id": -1, "name": "Палуба"},
        {"region_id": "abc", "name": "Палуба"},
        {"region_id": R_SHIPS, "name": ""},
        {"region_id": R_SHIPS, "name": "   "},
        {"region_id": R_SHIPS, "name": "x" * 101},
        {"region_id": R_SHIPS, "name": "Палуба", "image_url": "x" * 513},
        {"region_id": R_SHIPS, "name": "Палуба", "location_id": 0},
        {"region_id": R_SHIPS, "name": "Палуба", "location_id": "1 OR 1=1"},
    ], ids=["empty", "no_region", "no_name", "region_0", "region_neg", "region_str", "name_empty",
            "name_blank", "name_101", "image_513", "location_0", "location_injection"])
    def test_invalid_input_422(self, world, token, body):
        before = world.sql("SELECT COUNT(*) FROM Locations")[0][0]
        r = _deck_post(world, body)
        assert r.status_code == 422
        assert world.sql("SELECT COUNT(*) FROM Locations")[0][0] == before

    def test_boundaries_accepted(self, world, token):
        r = _deck_post(world, {"region_id": R_SHIPS, "name": "x" * 100, "image_url": "y" * 255})
        assert r.status_code == 201, r.text
        assert _loc_row(world, r.json()["location_id"])[4] == "y" * 255


# ===========================================================================
# 6. Owner entitlement (sea_read)
# ===========================================================================

def _passage(world, current, dest, cid=CHAR):
    return world.run(lambda s: sea_read.passage(s, cid, current, dest))


def _sea(world, location_id, viewer=CHAR):
    return world.run(lambda s: sea_read.passages_for(s, location_id, viewer))


class TestOwnerEntitlement:
    def test_owner_boards_without_pass(self, owned_world):
        p = _passage(owned_world, PORT_A, DECK)
        assert (p.kind, p.ship_id, p.allowed, p.refusal) == ("board", SHIP, True, None)

    def test_other_character_still_needs_pass(self, owned_world):
        p = _passage(owned_world, PORT_A, DECK, cid=OTHER_CHAR)
        assert (p.allowed, p.refusal, p.status_code) == (False, sea_read.MSG_NO_RIGHT, 403)
        owned_world.add_pass(kind="sailor", cid=OTHER_CHAR, first=1, last=2 ** 31 - 1)
        assert _passage(owned_world, PORT_A, DECK, cid=OTHER_CHAR).allowed is True

    def test_owner_column_without_owned_kind_is_not_entitled(self, owned_world):
        owned_world.ship(SHIP, kind="line")
        assert _passage(owned_world, PORT_A, DECK).allowed is False

    def test_owned_ship_without_owner(self, owned_world):
        owned_world.ship(SHIP, owner_character_id=None)
        assert _passage(owned_world, PORT_A, DECK).allowed is False

    def test_owner_of_inactive_ship_refused(self, owned_world):
        owned_world.ship(SHIP, is_active=0)
        p = _passage(owned_world, PORT_A, DECK)
        assert (p.allowed, p.refusal) == (False, sea_read.MSG_SHIP_INACTIVE)

    def test_owner_cannot_board_from_another_port(self, owned_world):
        assert _passage(owned_world, PORT_B, DECK) is None

    def test_owner_at_sea_has_no_exit(self, owned_world):
        owned_world.ship(SHIP2, kind="owned", owner_character_id=CHAR)
        p = _passage(owned_world, DECK2, PORT_B)
        assert (p.allowed, p.refusal, p.status_code) == (False, sea_read.MSG_AT_SEA, 400)

    def test_line_ship_pass_rule_unchanged(self, owned_world):
        owned_world.ship(SHIP2, status="docked", docked_port_id=PORT_A, trip_no=7)
        assert _passage(owned_world, PORT_A, DECK2).allowed is False
        owned_world.add_pass(ship=SHIP2, first=8, last=8)
        assert _passage(owned_world, PORT_A, DECK2).allowed is True

    def test_entitled_ids_mix_owned_and_pass(self, owned_world):
        owned_world.ship(SHIP2, status="docked", docked_port_id=PORT_A, trip_no=7)
        owned_world.add_pass(ship=SHIP2, first=8, last=8)

        async def go(s):
            ships = await sea_read.ships_docked_at(s, PORT_A)
            return (await sea_read.entitled_ship_ids(s, CHAR, ships),
                    await sea_read.entitled_ship_ids(s, OTHER_CHAR, ships),
                    await sea_read.entitled_ship_ids(s, None, ships))
        mine, other, anon = owned_world.run(go)
        assert (mine, other, anon) == ({SHIP, SHIP2}, set(), set())

    def test_passages_for_owner_sees_board_and_is_owned(self, owned_world):
        sea = _sea(owned_world, PORT_A)
        assert sea.docked_ships == [{"id": SHIP, "name": SHIP_NAME, "is_owned": True}]
        assert [b["ship_id"] for b in sea.board] == [SHIP]

    def test_passages_for_stranger_sees_only_pier(self, owned_world):
        sea = _sea(owned_world, PORT_A, viewer=OTHER_CHAR)
        assert sea.board == []
        assert sea.docked_ships == [{"id": SHIP, "name": SHIP_NAME, "is_owned": True}]

    def test_line_ship_is_not_owned(self, owned_world):
        owned_world.ship(SHIP, kind="line", owner_character_id=None)
        assert _sea(owned_world, PORT_A).docked_ships == [{"id": SHIP, "name": SHIP_NAME, "is_owned": False}]

    def test_client_details_carry_is_owned(self, owned_world):
        data = _client_details(owned_world, PORT_A, character_id=CHAR)
        assert data["docked_ships"] == [{"id": SHIP, "name": SHIP_NAME, "is_owned": True}]
        assert schemas.LocationClientDetails(**data).docked_ships[0].is_owned is True


class TestLegacyCsSchema:
    """The default sea world has the pre-056 ``sea_ships`` (no ``kind`` / ``owner_character_id``)."""

    def test_no_owner_columns_board_needs_pass(self, world):
        p = _passage(world, PORT_A, DECK)
        assert (p.allowed, p.refusal) == (False, sea_read.MSG_NO_RIGHT)
        world.add_pass()
        assert _passage(world, PORT_A, DECK).allowed is True

    def test_no_owner_columns_is_owned_false(self, world):
        sea = _sea(world, PORT_A)
        assert sea.docked_ships == [{"id": SHIP, "name": SHIP_NAME, "is_owned": False}]

    def test_ships_read_without_owner_columns(self, world):
        ships = world.run(lambda s: sea_read.ships_by_decks(s, [DECK, DECK2]))
        assert set(ships) == {DECK, DECK2}
        assert all(not s.is_owned and s.owner_character_id is None for s in ships.values())

    def test_owner_without_kind_column_falls_back(self, tmp_path):
        """Only one of the two columns present (half-applied schema) — still the legacy read, no error."""
        w = build_world(tmp_path / "half.db")
        w.sql("ALTER TABLE sea_ships ADD COLUMN owner_character_id INTEGER NULL")
        w.ship(SHIP, owner_character_id=CHAR)
        assert _passage(w, PORT_A, DECK).allowed is False

    def test_missing_cs_tables_no_ships(self, tmp_path):
        bare = build_world(tmp_path / "bare.db", with_cs_tables=False)
        assert _passage(bare, PORT_A, DECK) is None
        assert _sea(bare, PORT_A).docked_ships == []

    @pytest.mark.parametrize("message,expected", [
        ("(pymysql.err.OperationalError) (1054, \"Unknown column 'kind' in 'field list'\")", True),
        ("(1054, \"Unknown column 'sea_ships.owner_character_id' in 'field list'\")", True),
        ("(sqlite3.OperationalError) no such column: owner_character_id", True),
        ("(sqlite3.OperationalError) no such column: kind", True),
        ("(1054, \"Unknown column 'status' in 'field list'\")", False),
        ("(sqlite3.OperationalError) no such table: sea_ships", False),
        ("Lost connection to MySQL server", False),
    ])
    def test_missing_column_detection(self, message, expected):
        assert sea_read._is_missing_owner_column(Exception(message)) is expected


# ===========================================================================
# 7. Migration 062
# ===========================================================================

def _revisions():
    out = {}
    for f in VERSIONS_DIR.glob("*.py"):
        src = f.read_text(encoding="utf-8")
        rev = re.search(r"^revision\s*=\s*['\"]([^'\"]+)['\"]", src, re.M)
        down = re.search(r"^down_revision\s*=\s*(.+)$", src, re.M)
        if rev:
            out[rev.group(1)] = (f.name, re.findall(r"['\"]([^'\"]+)['\"]", down.group(1)) if down else [])
    return out


class TestMigration:
    def test_revision_id_and_parent(self):
        revs = _revisions()
        assert HAVEN_REVISION in revs
        assert len(HAVEN_REVISION) <= MAX_REVISION_LEN
        assert revs[HAVEN_REVISION][1] == [CUSTOMS_REVISION]

    def test_single_head_after_062(self):
        revs = _revisions()
        parents = {d for _, downs in revs.values() for d in downs}
        assert [r for r in revs if r not in parents] == [HEAD_REVISION]
        assert [r for r, (_, downs) in revs.items() if HAVEN_REVISION in downs] == [QUEST_SCHEMA_REVISION]

    def test_only_062_revises_061(self):
        assert [r for r, (_, downs) in _revisions().items() if CUSTOMS_REVISION in downs] == [HAVEN_REVISION]

    def test_upgrade_and_downgrade_touch_column_and_index(self):
        src = (VERSIONS_DIR / f"{HAVEN_REVISION}.py").read_text(encoding="utf-8")
        assert "'is_pirate_haven'" in src and "'ix_locations_is_pirate_haven'" in src
        assert "add_column" in src and "create_index" in src
        assert "drop_column" in src and "drop_index" in src
        assert "server_default='0'" in src

    def test_model_index_matches_migration(self):
        names = {ix.name for ix in main.models.Location.__table__.indexes}
        assert "ix_locations_is_pirate_haven" in names
