"""FEAT-239 in locations-service: characters of one account never benefit each other.

* ``account_links`` — ``account_key`` (pure), ``account_keys`` / ``drop_conflicting`` on SQLite;
* post gates (trade / duel / pvp / party_invite) cannot target another character of the author's account
  (403 «Нельзя выбрать своего персонажа»), other accounts pass, an NPC author is not refused, still one query;
* loot pickup: another character of the dropper's account is refused before the row is taken; the dropper
  itself and other accounts pick it up; NPC / mob drops (no dropper) are untouched;
* houses: resident / guest / buying from the own account -> 403 (test_houses.py harness);
* migration 081: removes same-account residents / guests / heirs, idempotent.
"""
import importlib.util
import os
import types
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text

import account_links
import crud
import main
import models
import schemas
from tests.test_gates_player_types import AUTHOR, AUTHOR_UID, FRIEND, HERE, MERCHANT, _g, db  # noqa: F401
from tests.test_houses import FRIEND as FRIEND_UID, OWNER, STRANGER, TOWN, _house, api  # noqa: F401

GATE_TARGET = "Нельзя выбрать своего персонажа"
LOOT = "Нельзя подобрать вещь, оставленную своим персонажем"
HOUSE_MEMBER = "Нельзя поселить или пригласить своего персонажа"
HOUSE_BUY = "Нельзя купить дом у своего персонажа"
ALT = 805  # another character of AUTHOR_UID, standing HERE


async def _add_alt(db):
    await db.execute(text("INSERT INTO characters (id, user_id, name, is_npc, npc_role, current_location_id) "
                          "VALUES (:i, :u, 'Второй', 0, NULL, :l)"), {"i": ALT, "u": AUTHOR_UID, "l": HERE})
    await db.commit()


# --------------------------------------------------------------------------------------------- helper

def test_account_key_pure():
    assert account_links.account_key(3, 0) == 3
    assert account_links.account_key(3, 1) is None
    assert account_links.account_key(None, 0) is None


async def test_account_keys_and_drop_conflicting(db):
    await _add_alt(db)
    keys = await account_links.account_keys(db, [AUTHOR, ALT, FRIEND, MERCHANT, 99999])
    assert keys == {AUTHOR: AUTHOR_UID, ALT: AUTHOR_UID, FRIEND: 31, MERCHANT: None, 99999: None}
    assert await account_links.drop_conflicting(db, [ALT, FRIEND, MERCHANT], [AUTHOR]) == [FRIEND, MERCHANT]
    assert await account_links.drop_conflicting(db, [FRIEND, ALT, AUTHOR], []) == [FRIEND, ALT]


# --------------------------------------------------------------------------------------------- post gate targets

class TestGateTargets:
    @pytest.mark.parametrize("at", ["trade", "duel", "pvp", "party_invite"])
    async def test_own_alt_refused(self, db, at):
        await _add_alt(db)
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(db, _g(at, ALT), HERE, AUTHOR)
        assert (exc.value.status_code, exc.value.detail) == (403, GATE_TARGET)

    async def test_alt_among_other_targets_refuses_the_gate(self, db):
        await _add_alt(db)
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(db, _g("trade", FRIEND, ALT), HERE, AUTHOR)
        assert exc.value.status_code == 403

    async def test_other_account_passes_in_one_query(self, db):
        await _add_alt(db)
        spy = AsyncMock(wraps=db.execute)
        with patch.object(db, "execute", spy):
            await crud.validate_character_gate_targets(db, _g("duel", FRIEND), HERE, AUTHOR)
        assert spy.await_count == 1

    async def test_npc_author_is_not_an_account(self, db):
        # an admin writing as an NPC (no account) may still name any player
        await crud.validate_character_gate_targets(db, _g("trade", FRIEND), HERE, MERCHANT)


# --------------------------------------------------------------------------------------------- loot pickup

async def _loot(db, dropper):
    await db.run_sync(lambda s: models.LocationLoot.__table__.create(s.get_bind(), checkfirst=True))
    db.add(models.LocationLoot(id=1, location_id=HERE, item_id=7, quantity=1, dropped_by_character_id=dropper))
    await db.commit()


async def _pickup(db, picker):
    profile = SimpleNamespace(status_code=200, json=lambda: {"current_location_id": HERE})
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
            patch("main.check_not_activity_locked", new_callable=AsyncMock), \
            patch("main._get_character_profile", new=AsyncMock(return_value=profile)), \
            patch("main.crud.pickup_location_loot", new=AsyncMock(return_value=None)) as take:
        try:
            await main.pickup_loot(HERE, 1, schemas.LocationLootPickup(character_id=picker), None, db,
                                   SimpleNamespace(id=AUTHOR_UID))
        except HTTPException as exc:
            return exc, take
    return None, take


class TestLootPickup:
    async def test_alt_of_the_dropper_refused_before_taking(self, db):
        await _add_alt(db)
        await _loot(db, dropper=AUTHOR)
        exc, take = await _pickup(db, ALT)
        assert (exc.status_code, exc.detail) == (403, LOOT)
        take.assert_not_called()

    @pytest.mark.parametrize("dropper,picker", [(AUTHOR, AUTHOR), (AUTHOR, FRIEND), (None, ALT)],
                             ids=["dropper-itself", "other-account", "mob-drop"])
    async def test_allowed_pickups_reach_the_take(self, db, dropper, picker):
        await _add_alt(db)
        await _loot(db, dropper=dropper)
        exc, take = await _pickup(db, picker)
        take.assert_awaited_once()          # (the stub answers «already taken» -> 404, not the FEAT-239 403)
        assert exc.status_code == 404


# --------------------------------------------------------------------------------------------- houses

def test_owner_cannot_settle_or_invite_own_alt(api):
    hid, _rooms = _house(api)
    api.sql("UPDATE characters SET current_location_id = :t WHERE id = 11", t=TOWN)  # 11 = OWNER's second char
    r = api.as_(OWNER).post(f"/{hid}/residents", {"character_id": 10, "resident_character_id": 11})
    assert (r.status_code, r.json()["detail"]) == (403, HOUSE_MEMBER)
    r = api.as_(OWNER).post(f"/{hid}/guests", {"character_id": 10, "guest_character_id": 11})
    assert (r.status_code, r.json()["detail"]) == (403, HOUSE_MEMBER)
    # another account is still welcome
    assert api.as_(OWNER).post(f"/{hid}/residents", {"character_id": 10, "resident_character_id": 20}).status_code == 200
    assert api.as_(OWNER).post(f"/{hid}/guests", {"character_id": 10, "guest_character_id": 30}).status_code == 200


def test_cannot_buy_the_house_of_own_alt(api):
    hid, _rooms = _house(api)
    api.sql("UPDATE characters SET current_location_id = :t WHERE id = 11", t=TOWN)
    assert api.as_(OWNER).put(f"/{hid}/sale", {"character_id": 10, "price": 400}).status_code == 200
    r = api.as_(OWNER).post(f"/{hid}/buy", {"character_id": 11})
    assert (r.status_code, r.json()["detail"]) == (403, HOUSE_BUY)
    assert api.as_(STRANGER).post(f"/{hid}/buy", {"character_id": 30}).status_code == 200


# --------------------------------------------------------------------------------------------- migration 081

def _migration():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "081_same_account_cleanup.py")
    spec = importlib.util.spec_from_file_location("mig081", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cleanup_migration_is_idempotent():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, is_npc INTEGER)"))
        c.execute(text("CREATE TABLE houses (id INTEGER PRIMARY KEY, owner_character_id INTEGER, "
                       "heir_character_id INTEGER)"))
        c.execute(text("CREATE TABLE house_residents (id INTEGER PRIMARY KEY, house_id INTEGER, character_id INTEGER)"))
        c.execute(text("CREATE TABLE house_resident_rooms (id INTEGER PRIMARY KEY, resident_id INTEGER, "
                       "room_id INTEGER)"))
        c.execute(text("CREATE TABLE house_guests (id INTEGER PRIMARY KEY, house_id INTEGER, character_id INTEGER)"))
        c.execute(text("INSERT INTO characters VALUES (1,10,0),(2,10,0),(3,20,0),(4,NULL,1)"))
        c.execute(text("INSERT INTO houses VALUES (1,1,2),(2,3,3),(3,1,3)"))
        c.execute(text("INSERT INTO house_residents VALUES (1,1,2),(2,1,3),(3,2,3)"))
        c.execute(text("INSERT INTO house_resident_rooms VALUES (1,1,5),(2,2,5)"))
        c.execute(text("INSERT INTO house_guests VALUES (1,1,2),(2,1,4),(3,3,3)"))
    mig = _migration()
    for _ in range(2):  # the second run changes nothing
        with eng.begin() as c:
            mig.op = types.SimpleNamespace(get_bind=lambda: c)
            mig.upgrade()
    with eng.begin() as c:
        assert [r[0] for r in c.execute(text("SELECT id FROM house_residents ORDER BY id"))] == [2, 3]
        assert [r[0] for r in c.execute(text("SELECT id FROM house_resident_rooms ORDER BY id"))] == [2]
        assert [r[0] for r in c.execute(text("SELECT id FROM house_guests ORDER BY id"))] == [2, 3]
        assert [tuple(r) for r in c.execute(text("SELECT id, heir_character_id FROM houses ORDER BY id"))] == [
            (1, None), (2, 3), (3, 3)]
        mig.op = types.SimpleNamespace(get_bind=lambda: c)
        mig.downgrade()
