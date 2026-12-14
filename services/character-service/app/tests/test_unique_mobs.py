"""FEAT-227 — unique mobs (character-service part, features/FEAT-227 §3.5).

Covers:
1. Template flag: create default (boss -> unique), explicit override, update (null = unchanged), read state.
2. Death recording: one open death row per template, killers / battle stored, no respawn timer, repeated report
   idempotent (same id, no second row), dungeon spawns and ordinary templates untouched, after-commit nudge.
3. Respawn / spawn guards: standalone lazy respawn, chance spawn, admin spawn (409), dialogue spawn (409, player
   text), pack placement (409 / quantity capped), pack respawn (without the dead unique / not rebuilt).
4. Admin: GET /admin/unique-mobs (statuses + filter), POST …/reset (404 / 409 / ok + nudge), permissions.
"""

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text as sa_text

import auth_http
import crud
import database
import models
import schemas
import unique_mobs
from auth_http import OAUTH2_SCHEME, UserRead, get_admin_user, get_current_user_via_http
from database import Base
from main import app, get_db

auth_http.INTERNAL_SERVICE_TOKEN = "test-internal-token"
INTERNAL_HEADERS = {"X-Internal-Token": "test-internal-token"}

LOC_A = 1000
LOC_B = 1001

_ADMIN = UserRead(id=7, username="admin", role="admin", permissions=["mobs:manage"])
_NO_PERM = UserRead(id=8, username="editor", role="editor", permissions=["characters:read"])


@pytest.fixture
def db_session(seed_fk_data):
    Base.metadata.create_all(bind=database.engine)
    session = database.SessionLocal()
    seed_fk_data(session)
    session.execute(sa_text("INSERT INTO Locations (id, name) VALUES (:a, 'Логово'), (:b, 'Опушка')"),
                    {"a": LOC_A, "b": LOC_B})
    session.commit()
    try:
        yield session
    finally:
        session.close()
        Base.metadata.drop_all(bind=database.engine)


def _client(db_session, user):
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_admin_user] = lambda: user
    app.dependency_overrides[get_current_user_via_http] = lambda: user
    app.dependency_overrides[OAUTH2_SCHEME] = lambda: "fake-token"
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def client(db_session):
    yield _client(db_session, _ADMIN)
    app.dependency_overrides.clear()


@pytest.fixture
def noperm_client(db_session):
    yield _client(db_session, _NO_PERM)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _no_attributes_http():
    with patch("crud._sync_send_attributes_request", return_value={"id": 100}):
        yield


@pytest.fixture
def nudges():
    calls = []
    with patch("locations_client.sync_unique_mob_death", side_effect=lambda death_id: calls.append(death_id)):
        yield calls


def _template(db, name="Тролль-матриарх", tier="boss", is_unique=True, respawn=True):
    t = models.MobTemplate(
        name=name, tier=tier, level=10, id_race=1, id_subrace=1, id_class=1, sex="genderless",
        base_attributes={"strength": 10}, xp_reward=10, gold_reward=0,
        respawn_enabled=respawn, respawn_seconds=60 if respawn else None, is_unique=is_unique,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return t


def _player(db, name="Герой"):
    c = models.Character(name=name, id_race=1, id_subrace=1, id_class=1, sex="male", level=1, avatar="",
                         appearance="", is_npc=False, currency_balance=0, stat_points=0)
    db.add(c)
    db.commit()
    db.refresh(c)
    return c


def _spawn(db, template, loc=LOC_A, spawn_type="manual"):
    am, _ch = crud.spawn_mob_from_template(db, template.id, loc, spawn_type)
    return am


def _kill(client, active_mob, battle_id=None, killers=None):
    body = {"status": "dead"}
    if battle_id is not None:
        body["battle_id"] = battle_id
    if killers is not None:
        body["killer_character_ids"] = killers
    return client.put(f"/characters/internal/active-mob-status/{active_mob.character_id}", json=body,
                      headers=INTERNAL_HEADERS)


def _deaths(db, template_id):
    return db.query(models.UniqueMobDeath).filter_by(mob_template_id=template_id).all()


# ===========================================================================
# 1. Template flag
# ===========================================================================

class TestTemplateFlag:
    def test_create_defaults_boss_unique(self, db_session):
        base = dict(id_class=1, level=5)
        boss = crud.create_mob_template(db_session, schemas.MobTemplateCreate(name="Босс", tier="boss", **base))
        elite = crud.create_mob_template(db_session, schemas.MobTemplateCreate(name="Элита", tier="elite", **base))
        assert boss.is_unique is True
        assert elite.is_unique is False

    def test_create_explicit_override(self, db_session):
        base = dict(id_class=1, level=5)
        boss = crud.create_mob_template(db_session, schemas.MobTemplateCreate(
            name="Крампус", tier="boss", is_unique=False, **base))
        named = crud.create_mob_template(db_session, schemas.MobTemplateCreate(
            name="Главарь", tier="elite", is_unique=True, **base))
        assert boss.is_unique is False
        assert named.is_unique is True

    def test_create_route_returns_flag(self, client):
        r = client.post("/characters/admin/mob-templates",
                        json={"name": "Босс", "tier": "boss", "id_class": 1})
        assert r.status_code == 201, r.text
        assert r.json()["is_unique"] is True

    def test_update_null_is_unchanged(self, client, db_session):
        t = _template(db_session, is_unique=True)
        r = client.put(f"/characters/admin/mob-templates/{t.id}", json={"is_unique": None, "level": 11})
        assert r.status_code == 200, r.text
        assert r.json()["is_unique"] is True
        r = client.put(f"/characters/admin/mob-templates/{t.id}", json={"is_unique": False})
        assert r.status_code == 200 and r.json()["is_unique"] is False

    def test_detail_and_list_carry_state(self, client, db_session, nudges):
        t = _template(db_session)
        hero = _player(db_session)
        _kill(client, _spawn(db_session, t), battle_id=5, killers=[hero.id])
        detail = client.get(f"/characters/admin/mob-templates/{t.id}").json()
        assert detail["is_unique"] is True
        assert detail["unique_state"]["dead"] is True
        assert detail["unique_state"]["killer_names"] == ["Герой"]
        items = client.get("/characters/admin/mob-templates").json()["items"]
        row = next(i for i in items if i["id"] == t.id)
        assert row["is_unique"] is True and row["unique_state"]["dead"] is True


# ===========================================================================
# 2. Death recording
# ===========================================================================

class TestDeathRecording:
    def test_unique_death_recorded_once_without_respawn(self, client, db_session, nudges):
        t = _template(db_session)
        hero = _player(db_session)
        am = _spawn(db_session, t)
        r = _kill(client, am, battle_id=42, killers=[hero.id, hero.id])
        assert r.status_code == 200, r.text
        death_id = r.json()["unique_death_id"]
        deaths = _deaths(db_session, t.id)
        assert len(deaths) == 1 and deaths[0].id == death_id
        d = deaths[0]
        assert d.battle_id == 42 and d.killer_character_ids == [hero.id]
        assert d.active_mob_id == am.id and d.mob_character_id == am.character_id and d.location_id == LOC_A
        assert d.reset_at is None
        db_session.refresh(am)
        assert am.status == "dead" and am.respawn_at is None  # respawn_enabled on the template is ignored
        assert nudges == [death_id]

    def test_repeated_report_is_idempotent(self, client, db_session, nudges):
        t = _template(db_session)
        am = _spawn(db_session, t)
        first = _kill(client, am, battle_id=1).json()["unique_death_id"]
        second = _kill(client, am, battle_id=1).json()["unique_death_id"]
        assert first == second
        assert len(_deaths(db_session, t.id)) == 1

    def test_old_callers_without_killers(self, client, db_session, nudges):
        t = _template(db_session)
        r = _kill(client, _spawn(db_session, t))
        assert r.status_code == 200
        d = _deaths(db_session, t.id)[0]
        assert d.killer_character_ids is None and d.battle_id is None

    def test_dungeon_spawn_ignores_the_flag(self, client, db_session, nudges):
        t = _template(db_session)
        am = _spawn(db_session, t, spawn_type="dungeon")
        r = _kill(client, am, battle_id=3)
        assert r.status_code == 200 and r.json()["unique_death_id"] is None
        assert _deaths(db_session, t.id) == []
        assert nudges == []
        # a dungeon copy can be spawned while it is dead on the surface, too
        _kill(client, _spawn(db_session, t))
        assert _spawn(db_session, t, spawn_type="dungeon").status == "alive"

    def test_ordinary_template_untouched(self, client, db_session, nudges):
        t = _template(db_session, name="Волк", tier="normal", is_unique=False)
        am = _spawn(db_session, t)
        r = _kill(client, am)
        assert r.json()["unique_death_id"] is None
        assert _deaths(db_session, t.id) == []
        db_session.refresh(am)
        assert am.respawn_at is not None

    def test_one_open_death_per_template_db_constraint(self, db_session):
        t = _template(db_session)
        now = datetime.utcnow()
        db_session.add(models.UniqueMobDeath(mob_template_id=t.id, killed_at=now))
        db_session.commit()
        db_session.add(models.UniqueMobDeath(mob_template_id=t.id, killed_at=now))
        with pytest.raises(Exception):
            db_session.commit()
        db_session.rollback()
        # a reset row frees the slot
        d = _deaths(db_session, t.id)[0]
        d.reset_at = now
        db_session.commit()
        db_session.add(models.UniqueMobDeath(mob_template_id=t.id, killed_at=now))
        db_session.commit()
        assert len(_deaths(db_session, t.id)) == 2

    def test_internal_route_needs_token(self, client, db_session):
        t = _template(db_session)
        am = _spawn(db_session, t)
        r = client.put(f"/characters/internal/active-mob-status/{am.character_id}", json={"status": "dead"})
        assert r.status_code == 401


# ===========================================================================
# 3. Respawn / spawn guards
# ===========================================================================

class TestGuards:
    def test_lazy_respawn_skips_unique(self, db_session):
        t = _template(db_session)
        am = _spawn(db_session, t)
        am.status = "dead"
        am.respawn_at = datetime.utcnow() - timedelta(seconds=5)  # a pre-058 timer
        db_session.commit()
        assert crud.get_mobs_at_location(db_session, LOC_A) == []
        db_session.refresh(am)
        assert am.status == "dead"

    def test_chance_spawn_skips_dead_and_alive_unique(self, client, db_session, nudges):
        t = _template(db_session)
        db_session.add(models.LocationMobSpawn(mob_template_id=t.id, location_id=LOC_B, spawn_chance=100.0,
                                               max_active=5, is_enabled=True))
        db_session.commit()
        am = _spawn(db_session, t, loc=LOC_A)  # alive elsewhere
        assert crud.try_spawn_at_location(db_session, LOC_B) is None
        _kill(client, am)  # dead now
        assert crud.try_spawn_at_location(db_session, LOC_B) is None
        assert db_session.query(models.ActiveMob).filter_by(location_id=LOC_B).count() == 0

    def test_chance_spawn_of_unique_when_absent(self, db_session):
        t = _template(db_session)
        db_session.add(models.LocationMobSpawn(mob_template_id=t.id, location_id=LOC_B, spawn_chance=100.0,
                                               max_active=5, is_enabled=True))
        db_session.commit()
        assert crud.try_spawn_at_location(db_session, LOC_B) is not None
        assert crud.try_spawn_at_location(db_session, LOC_B) is None  # one living copy only

    def test_admin_spawn_409(self, client, db_session, nudges):
        t = _template(db_session)
        body = {"mob_template_id": t.id, "location_id": LOC_A}
        assert client.post("/characters/admin/active-mobs/spawn", json=body).status_code == 201
        r = client.post("/characters/admin/active-mobs/spawn", json=body)
        assert r.status_code == 409 and "уже есть в мире" in r.json()["detail"]
        am = db_session.query(models.ActiveMob).filter_by(mob_template_id=t.id).first()
        _kill(client, am)
        r = client.post("/characters/admin/active-mobs/spawn", json=body)
        assert r.status_code == 409 and "убит" in r.json()["detail"] and "Мир" in r.json()["detail"]

    def test_dialogue_spawn_409_player_text(self, client, db_session, nudges):
        t = _template(db_session)
        body = {"mob_template_id": t.id, "location_id": LOC_A, "spawn_type": "dialogue"}
        am = _spawn(db_session, t, loc=LOC_B)
        r = client.post("/characters/internal/mobs/spawn", json=body, headers=INTERNAL_HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Противник «Тролль-матриарх» сейчас в другом месте"
        _kill(client, am)
        r = client.post("/characters/internal/mobs/spawn", json=body, headers=INTERNAL_HEADERS)
        assert r.status_code == 409 and r.json()["detail"] == "Противник «Тролль-матриарх» уже повержен"

    def test_ordinary_template_spawns_freely(self, client, db_session):
        t = _template(db_session, name="Волк", tier="normal", is_unique=False)
        body = {"mob_template_id": t.id, "location_id": LOC_A}
        assert client.post("/characters/admin/active-mobs/spawn", json=body).status_code == 201
        assert client.post("/characters/admin/active-mobs/spawn", json=body).status_code == 201

    def _pack(self, db, members, respawn=True):
        return crud.create_mob_pack(db, schemas.MobPackCreate(
            name="Логово", respawn_enabled=respawn, respawn_seconds=60 if respawn else None,
            members=[schemas.MobPackMemberInput(mob_template_id=t, quantity=q) for t, q in members]))

    def test_pack_place_caps_unique_and_refuses_when_blocked(self, client, db_session, nudges):
        boss = _template(db_session)
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        pack = self._pack(db_session, [(boss.id, 3), (wolf.id, 2)])
        r = client.post("/characters/admin/mob-packs/place", json={"pack_id": pack.id, "location_id": LOC_A})
        assert r.status_code == 201, r.text
        assert r.json()["spawned_mobs"] == 3  # 1 boss + 2 wolves
        r = client.post("/characters/admin/mob-packs/place", json={"pack_id": pack.id, "location_id": LOC_B})
        assert r.status_code == 409 and "уже есть в мире" in r.json()["detail"]

    def test_pack_respawn_without_dead_unique(self, client, db_session, nudges):
        boss = _template(db_session)
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        pack = self._pack(db_session, [(boss.id, 1), (wolf.id, 2)])
        ap, _ = crud.place_pack_on_location(db_session, pack.id, LOC_A)
        for m in db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).all():
            _kill(client, m)
        db_session.refresh(ap)
        assert ap.status == "dead"
        ap.respawn_at = datetime.utcnow() - timedelta(seconds=1)
        db_session.commit()
        cards = crud.get_packs_at_location(db_session, LOC_A)
        assert len(cards) == 1
        members = db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).all()
        assert sorted(m.mob_template_id for m in members) == [wolf.id, wolf.id]
        assert len(_deaths(db_session, boss.id)) == 1

    def test_pack_of_only_dead_unique_not_rebuilt(self, client, db_session, nudges):
        boss = _template(db_session)
        pack = self._pack(db_session, [(boss.id, 1)])
        ap, _ = crud.place_pack_on_location(db_session, pack.id, LOC_A)
        m = db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).one()
        _kill(client, m)
        db_session.refresh(ap)
        ap.respawn_at = datetime.utcnow() - timedelta(seconds=1)
        db_session.commit()
        assert crud.get_packs_at_location(db_session, LOC_A) == []
        db_session.refresh(ap)
        assert ap.status == "dead" and ap.respawn_at is None
        assert db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).count() == 1


# ===========================================================================
# 4. Admin list / reset
# ===========================================================================

class TestAdmin:
    def test_list_statuses_and_filter(self, client, db_session, nudges):
        alive = _template(db_session, name="Мелюзина")
        dead = _template(db_session, name="Главарь")
        absent = _template(db_session, name="Флибустьерша")
        _template(db_session, name="Волк", tier="normal", is_unique=False)
        hero = _player(db_session)
        _spawn(db_session, alive, loc=LOC_B)
        _kill(client, _spawn(db_session, dead), battle_id=9, killers=[hero.id])

        rows = {r["template_id"]: r for r in client.get("/characters/admin/unique-mobs").json()}
        assert set(rows) == {alive.id, dead.id, absent.id}
        assert rows[alive.id]["status"] == "alive"
        assert rows[alive.id]["alive_at_location"] == {"id": LOC_B, "name": "Опушка"}
        assert rows[absent.id]["status"] == "absent"
        d = rows[dead.id]
        assert d["status"] == "dead" and d["battle_id"] == 9
        assert d["killers"] == [{"id": hero.id, "name": "Герой"}]
        assert d["death_location"] == {"id": LOC_A, "name": "Логово"}

        dead_only = client.get("/characters/admin/unique-mobs?status=dead").json()
        assert [r["template_id"] for r in dead_only] == [dead.id]
        not_dead = {r["template_id"] for r in client.get("/characters/admin/unique-mobs?status=alive").json()}
        assert not_dead == {alive.id, absent.id}
        assert client.get("/characters/admin/unique-mobs?status=bogus").status_code == 422

    def test_reset_flow(self, client, db_session, nudges):
        t = _template(db_session)
        assert client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 409
        r = _kill(client, _spawn(db_session, t))
        death_id = r.json()["unique_death_id"]
        r = client.post(f"/characters/admin/unique-mobs/{t.id}/reset")
        assert r.status_code == 200 and r.json() == {"ok": True}
        d = db_session.get(models.UniqueMobDeath, death_id)
        db_session.refresh(d)
        assert d.reset_at is not None and d.reset_by_user_id == _ADMIN.id
        assert nudges == [death_id, death_id]  # death + reset
        # the mob is not auto-placed, but may be spawned again
        assert db_session.query(models.ActiveMob).filter(
            models.ActiveMob.mob_template_id == t.id, models.ActiveMob.status == "alive").count() == 0
        body = {"mob_template_id": t.id, "location_id": LOC_A}
        assert client.post("/characters/admin/active-mobs/spawn", json=body).status_code == 201
        assert client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 409

    def test_reset_404(self, client, db_session):
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        assert client.post("/characters/admin/unique-mobs/999999/reset").status_code == 404
        assert client.post(f"/characters/admin/unique-mobs/{wolf.id}/reset").status_code == 404

    def test_flag_switched_off_still_listed_and_resettable(self, client, db_session, nudges):
        t = _template(db_session)
        _kill(client, _spawn(db_session, t))
        t.is_unique = False
        db_session.commit()
        rows = client.get("/characters/admin/unique-mobs").json()
        assert [r["template_id"] for r in rows] == [t.id] and rows[0]["is_unique"] is False
        assert client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 200

    def test_permissions(self, noperm_client, db_session):
        t = _template(db_session)
        assert noperm_client.get("/characters/admin/unique-mobs").status_code == 403
        assert noperm_client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 403


class TestNudgeClient:
    def test_sync_posts_the_id_with_token(self):
        import locations_client

        class _Resp:
            status_code = 200

        with patch("locations_client.httpx.post", return_value=_Resp()) as post:
            assert locations_client.sync_unique_mob_death(17) is True
        url = post.call_args[0][0]
        assert url.endswith("/locations/quests/internal/world/unique-mob-sync")
        assert post.call_args[1]["json"] == {"death_id": 17}
        assert post.call_args[1]["headers"]["X-Internal-Token"] == auth_http.INTERNAL_SERVICE_TOKEN

    def test_sync_never_raises(self):
        import locations_client
        with patch("locations_client.httpx.post", side_effect=RuntimeError("down")):
            assert locations_client.sync_unique_mob_death(1) is False


# ===========================================================================
# 5. QA (FEAT-227 task #7) — edge and security cases
# ===========================================================================

@pytest.fixture
def anon_client(db_session):
    """Real auth dependencies (no token) — only the DB is overridden."""
    def override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = override_get_db
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


class TestKillerList:
    def test_killers_deduped_and_capped_on_the_route(self, client, db_session, nudges):
        t = _template(db_session)
        ids = list(range(1, 251)) + [1, 2, 3]
        r = _kill(client, _spawn(db_session, t), battle_id=1, killers=ids)
        assert r.status_code == 200, r.text
        stored = _deaths(db_session, t.id)[0].killer_character_ids
        assert stored == list(range(1, 201))  # first 200 distinct ids, order kept

    def test_normalize_killer_ids(self):
        assert unique_mobs.normalize_killer_ids(None) is None
        assert unique_mobs.normalize_killer_ids([]) is None
        assert unique_mobs.normalize_killer_ids(["x", None]) is None
        assert unique_mobs.normalize_killer_ids([3, "3", 4, "bad", 3]) == [3, 4]
        assert len(unique_mobs.normalize_killer_ids(range(500))) == unique_mobs.KILLER_IDS_MAX

    def test_non_int_killers_and_bad_status_are_422(self, client, db_session, nudges):
        t = _template(db_session)
        am = _spawn(db_session, t)
        url = f"/characters/internal/active-mob-status/{am.character_id}"
        r = client.put(url, json={"status": "dead", "killer_character_ids": ["1; DROP TABLE characters"]},
                       headers=INTERNAL_HEADERS)
        assert r.status_code == 422
        r = client.put(url, json={"status": "dead' OR 1=1 --"}, headers=INTERNAL_HEADERS)
        assert r.status_code == 422
        assert _deaths(db_session, t.id) == []
        db_session.refresh(am)
        assert am.status == "alive"

    def test_unknown_mob_404_records_nothing(self, client, db_session, nudges):
        r = client.put("/characters/internal/active-mob-status/999999", json={"status": "dead"},
                       headers=INTERNAL_HEADERS)
        assert r.status_code == 404
        assert db_session.query(models.UniqueMobDeath).count() == 0
        assert nudges == []


class TestDeathEdges:
    def test_in_battle_is_not_a_death_and_still_counts_as_living(self, client, db_session, nudges):
        t = _template(db_session)
        am = _spawn(db_session, t)
        r = client.put(f"/characters/internal/active-mob-status/{am.character_id}", json={"status": "in_battle"},
                       headers=INTERNAL_HEADERS)
        assert r.status_code == 200 and r.json()["unique_death_id"] is None
        assert _deaths(db_session, t.id) == [] and nudges == []
        r = client.post("/characters/admin/active-mobs/spawn", json={"mob_template_id": t.id, "location_id": LOC_B})
        assert r.status_code == 409 and "уже есть в мире" in r.json()["detail"]

    def test_second_legacy_copy_death_records_nothing_new(self, client, db_session, nudges):
        """A pre-058 world may hold two copies; the second death must not open a second row nor be nudged."""
        t = _template(db_session, is_unique=False)
        first = _spawn(db_session, t)
        second = _spawn(db_session, t, loc=LOC_B)
        t.is_unique = True
        db_session.commit()
        d1 = _kill(client, first).json()["unique_death_id"]
        r = _kill(client, second)
        assert r.status_code == 200 and r.json()["unique_death_id"] is None
        assert [d.id for d in _deaths(db_session, t.id)] == [d1]
        assert nudges == [d1]
        db_session.refresh(second)
        assert second.status == "dead" and second.respawn_at is None

    def test_death_after_reset_opens_a_new_row(self, client, db_session, nudges):
        t = _template(db_session)
        d1 = _kill(client, _spawn(db_session, t)).json()["unique_death_id"]
        assert client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 200
        d2 = _kill(client, _spawn(db_session, t)).json()["unique_death_id"]
        assert d2 is not None and d2 != d1
        rows = {d.id: d for d in _deaths(db_session, t.id)}
        assert rows[d1].reset_at is not None and rows[d2].reset_at is None
        assert nudges == [d1, d1, d2]

    def test_living_dungeon_copy_does_not_block_the_world(self, client, db_session, nudges):
        t = _template(db_session)
        _spawn(db_session, t, spawn_type="dungeon")
        rows = client.get("/characters/admin/unique-mobs").json()
        assert rows[0]["status"] == "absent"
        body = {"mob_template_id": t.id, "location_id": LOC_A, "spawn_type": "dialogue"}
        assert client.post("/characters/internal/mobs/spawn", json=body, headers=INTERNAL_HEADERS).status_code == 201

    def test_chance_spawn_skips_only_the_unique_rule(self, client, db_session, nudges):
        boss = _template(db_session)
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        _kill(client, _spawn(db_session, boss, loc=LOC_A))
        for tid in (boss.id, wolf.id):
            db_session.add(models.LocationMobSpawn(mob_template_id=tid, location_id=LOC_B, spawn_chance=100.0,
                                                   max_active=5, is_enabled=True))
        db_session.commit()
        res = crud.try_spawn_at_location(db_session, LOC_B)
        assert res is not None and res[0].mob_template_id == wolf.id

    def test_ordinary_standalone_mob_still_respawns(self, client, db_session, nudges):
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        am = _spawn(db_session, wolf)
        _kill(client, am)
        db_session.refresh(am)
        am.respawn_at = datetime.utcnow() - timedelta(seconds=1)
        db_session.commit()
        crud.get_mobs_at_location(db_session, LOC_A)
        db_session.refresh(am)
        assert am.status == "alive"


class TestPackPlan:
    def _pack(self, db, members):
        return crud.create_mob_pack(db, schemas.MobPackCreate(
            name="Логово", respawn_enabled=True, respawn_seconds=60,
            members=[schemas.MobPackMemberInput(mob_template_id=t, quantity=q) for t, q in members]))

    def _members(self, db, pack):
        return db.query(models.MobPackMember).filter(models.MobPackMember.pack_id == pack.id).all()

    def test_plan_caps_unique_and_skips_alive_elsewhere(self, db_session):
        boss = _template(db_session)
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        pack = self._pack(db_session, [(boss.id, 3), (wolf.id, 2)])
        assert sorted(crud._respawn_plan(db_session, self._members(db_session, pack))) == sorted(
            [(boss.id, 1), (wolf.id, 2)])
        _spawn(db_session, boss, loc=LOC_B)  # the unique lives elsewhere now
        assert crud._respawn_plan(db_session, self._members(db_session, pack)) == [(wolf.id, 2)]

    def test_reset_unique_comes_back_with_its_pack(self, client, db_session, nudges):
        boss = _template(db_session)
        wolf = _template(db_session, name="Волк", tier="normal", is_unique=False)
        pack = self._pack(db_session, [(boss.id, 1), (wolf.id, 1)])
        ap, _ = crud.place_pack_on_location(db_session, pack.id, LOC_A)
        for m in db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).all():
            _kill(client, m)
        assert client.post(f"/characters/admin/unique-mobs/{boss.id}/reset").status_code == 200
        db_session.refresh(ap)
        ap.respawn_at = datetime.utcnow() - timedelta(seconds=1)
        db_session.commit()
        crud.get_packs_at_location(db_session, LOC_A)
        members = db_session.query(models.ActiveMob).filter_by(pack_group_id=ap.id).all()
        assert sorted(m.mob_template_id for m in members) == sorted([boss.id, wolf.id])
        assert all(m.status == "alive" for m in members)

    def test_pack_place_refused_when_unique_dead(self, client, db_session, nudges):
        boss = _template(db_session)
        _kill(client, _spawn(db_session, boss))
        pack = self._pack(db_session, [(boss.id, 1)])
        r = client.post("/characters/admin/mob-packs/place", json={"pack_id": pack.id, "location_id": LOC_A})
        assert r.status_code == 409 and "убит" in r.json()["detail"]
        assert db_session.query(models.ActiveMobPack).count() == 0


class TestSecurity:
    def test_admin_routes_need_a_token(self, anon_client, db_session):
        t = _template(db_session)
        assert anon_client.get("/characters/admin/unique-mobs").status_code == 401
        assert anon_client.post(f"/characters/admin/unique-mobs/{t.id}/reset").status_code == 401

    def test_internal_routes_reject_a_wrong_token(self, client, db_session):
        t = _template(db_session)
        am = _spawn(db_session, t)
        bad = {"X-Internal-Token": "nope"}
        r = client.put(f"/characters/internal/active-mob-status/{am.character_id}", json={"status": "dead"},
                       headers=bad)
        assert r.status_code == 401
        body = {"mob_template_id": t.id, "location_id": LOC_A, "spawn_type": "dialogue"}
        assert client.post("/characters/internal/mobs/spawn", json=body).status_code == 401
        assert client.post("/characters/internal/mobs/spawn", json=body, headers=bad).status_code == 401
        assert _deaths(db_session, t.id) == []

    @pytest.mark.parametrize("bad", ["dead' OR '1'='1", "all; DROP TABLE unique_mob_deaths", "ALIVE", ""])
    def test_status_filter_injection_is_422(self, client, db_session, bad):
        r = client.get("/characters/admin/unique-mobs", params={"status": bad})
        assert r.status_code == 422
        assert db_session.query(models.UniqueMobDeath).count() == 0  # table still there

    def test_reset_with_non_int_id_is_422(self, client, db_session):
        assert client.post("/characters/admin/unique-mobs/1%20OR%201=1/reset").status_code == 422
