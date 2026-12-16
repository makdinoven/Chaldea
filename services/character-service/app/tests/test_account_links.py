"""FEAT-239 in character-service: characters of one account never benefit each other.

* ``account_links`` — pure ``account_key`` and the SQL helpers on SQLite;
* bank send to another character of the own account -> 403, nothing moves (bank API harness);
* a second escort of one account on one caravan -> 409; a raid leader vs an escort of the own account -> 409,
  no raid row and no guards (FEAT-211/212 harness);
* own-ship ticket / crew -> 403; boarding a ship of the own account -> refusal text;
* bail for a character of the own account -> 403 (supersedes FEAT-198 decision 6); other accounts still pay.
NPCs (no account) are never refused by the rule.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, text

import account_links
import law_crud
import sea_boarding
import sea_owned
from economy_crud import EconomyApiError
from tests.test_caravan_escorts import _hire, _hire_ok, esc  # noqa: F401  (fixture)
from tests.test_caravan_raids import (  # noqa: F401  (fixtures)
    MATE, RAIDER, USER, _as_user, _gate, _guards_alive, _raid, _raid_url, api, rw,
)
from tests.test_econ_bank_api import ALPHA, BETA, _post, _sql, _wallet, client, engine  # noqa: F401
from tests.test_econ_tick import factory  # noqa: F401  (fixture chain of the caravan world)
from tests.test_econ_tick_caravans import _exec
from tests.test_econ_tick_events import calendar  # noqa: F401
from tests.test_physical_caravans import world  # noqa: F401

BANK_SEND = "Нельзя переводить деньги своему персонажу"
ESCORT = "Этот караван уже охраняет ваш персонаж"
FIGHT = "Нельзя сражаться со своим персонажем"
OWN_SHIP = "Нельзя плыть на корабле своего персонажа"
BAIL = "Нельзя вносить залог за своего персонажа"


def _keys(mapping):
    """Fake ``account_keys`` ({character_id: key}; unknown -> None) for the unit-level paths."""
    return patch.object(account_links, "account_keys",
                        new=lambda _db, ids: {int(i): mapping.get(int(i)) for i in ids or [] if i is not None})


# --------------------------------------------------------------------------------------------- helper

def test_account_key_pure():
    assert account_links.account_key(4, False) == 4
    assert account_links.account_key(4, True) is None
    assert account_links.account_key(None, False) is None


def test_helpers_on_sqlite():
    eng = create_engine("sqlite://")
    with eng.begin() as c:
        c.execute(text("CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, is_npc INTEGER)"))
        c.execute(text("INSERT INTO characters VALUES (1,10,0),(2,10,0),(3,20,0),(4,NULL,1),(5,10,1)"))
    with eng.connect() as db:
        assert account_links.account_keys(db, [1, 4, 5, 99]) == {1: 10, 4: None, 5: None, 99: None}
        assert account_links.characters_share_account(db, 1, 2)
        assert not account_links.characters_share_account(db, 1, 1)
        assert not account_links.characters_share_account(db, 1, 3)
        assert not account_links.characters_share_account(db, 1, 5)
        assert account_links.same_account_character_ids(db, 2, [1, 3, 4, 5]) == {1}
        assert account_links.drop_conflicting(db, [2, 3, 4], [1]) == [3, 4]


# --------------------------------------------------------------------------------------------- bank send

def test_bank_send_to_own_alt_refused(client, engine):
    _sql(engine, "UPDATE characters SET user_id = 7 WHERE id = :c", c=BETA)  # «Бета» is now Альфа's alt
    resp = _post(client, "send", {"source": "wallet", "recipient_name": "Бета", "to_region_id": 20, "amount": 100})
    assert (resp.status_code, resp.json()["detail"]) == (403, BANK_SEND)
    assert _wallet(engine) == 5000


def test_bank_send_to_other_account_still_works(client, engine):
    resp = _post(client, "send", {"source": "wallet", "recipient_name": "Бета", "to_region_id": 20, "amount": 100})
    assert resp.status_code == 200, resp.text


# --------------------------------------------------------------------------------------------- caravans

def test_second_escort_of_one_account_refused(esc, rw):
    _hire_ok(esc, rw, RAIDER)
    _exec(rw, "UPDATE characters SET user_id = :u WHERE id = :c", u=USER, c=MATE)  # MATE is RAIDER's alt now
    _as_user(USER)
    resp = esc.post(f"/characters/caravans/{rw.cid}/escort/hire", json={"character_id": MATE, "npc_id": 601})
    assert (resp.status_code, resp.json()["detail"]) == (409, ESCORT)
    rows = rw()
    try:
        assert rows.execute(text("SELECT escort_caravan_id FROM characters WHERE id = :c"), {"c": MATE}).scalar() \
            is None
    finally:
        rows.close()


def test_raid_on_a_caravan_guarded_by_own_alt_refused(esc, rw):
    _hire_ok(esc, rw, MATE)
    _exec(rw, "UPDATE characters SET user_id = :u WHERE id = :c", u=USER, c=MATE)
    _gate(rw, rw.cid, RAIDER)
    _as_user(USER)
    resp = esc.post(_raid_url(rw.cid), json={"character_id": RAIDER})
    assert (resp.status_code, resp.json()["detail"]) == (409, FIGHT)
    assert _raid(rw) is None and _guards_alive(rw) == 0 and rw.battle.calls == []


# --------------------------------------------------------------------------------------------- own ships

def _port_state(owner=1, character=2):
    ship = SimpleNamespace(id=9, owner_character_id=owner, docked_port_id=100, voyage_port_id=200, name="Чайка",
                           ticket_price=50)
    return SimpleNamespace(ship=ship, character=SimpleNamespace(id=character, user_id=7, name="Б"), k=1)


class _Past(Exception):
    """Raised by a stub right after the FEAT-239 check: the path went on."""


@pytest.mark.parametrize("fn,refusal", [("buy_owned_ticket", "_ticket_refusal"), ("join_crew", "_join_refusal")])
def test_own_ship_ticket_and_crew_refused(fn, refusal):
    with _keys({1: 7, 2: 7}), \
            patch.object(sea_owned, "_locked_port_state", return_value=_port_state()), \
            patch.object(sea_owned, refusal, return_value=None):
        with pytest.raises(EconomyApiError) as exc:
            getattr(sea_owned, fn)(MagicMock(), 2, 7, 9)
    assert (exc.value.status_code, exc.value.detail) == (403, OWN_SHIP)


@pytest.mark.parametrize("fn,refusal", [("buy_owned_ticket", "_ticket_refusal"), ("join_crew", "_join_refusal")])
def test_other_owners_ship_goes_on(fn, refusal):
    with _keys({1: 8, 2: 7}), \
            patch.object(sea_owned, "_locked_port_state", return_value=_port_state()), \
            patch.object(sea_owned, refusal, return_value=None), \
            patch.object(sea_owned.sea_crud, "location_infos", side_effect=_Past), \
            patch.object(sea_owned, "_loc_name", side_effect=_Past):
        with pytest.raises(_Past):
            getattr(sea_owned, fn)(MagicMock(), 2, 7, 9)


def test_boarding_a_ship_of_the_own_account_is_refused():
    ship = SimpleNamespace(id=1, owner_character_id=10, current_zone_id=3)
    target = SimpleNamespace(id=2, owner_character_id=11, status=sea_boarding.sea_core.STATUS_SAILING,
                             current_zone_id=3)
    with patch.object(sea_boarding.sea_raid_crud, "has_active_raid", return_value=False), \
            patch.object(sea_boarding, "has_active_boarding", return_value=False):
        with _keys({10: 7, 11: 7}):
            assert sea_boarding.target_refusal(MagicMock(), ship, target) == FIGHT
        with _keys({10: 7, 11: 8}):
            assert sea_boarding.target_refusal(MagicMock(), ship, target) is None
        npc_line = SimpleNamespace(**{**target.__dict__, "owner_character_id": None})
        with _keys({10: 7}):
            assert sea_boarding.target_refusal(MagicMock(), ship, npc_line) is None


# --------------------------------------------------------------------------------------------- bail

def _bail(prisoner_user):
    payer = SimpleNamespace(id=1, user_id=7, is_npc=False, name="А", current_location_id=100)
    prisoner = SimpleNamespace(id=2, user_id=prisoner_user, is_npc=False, name="Б")
    banker = SimpleNamespace(id=50, is_npc=True, npc_role="banker", npc_status="alive", current_location_id=100)
    db = MagicMock()
    db.execute.return_value.first.return_value = None
    db.query.return_value.filter.return_value.first.return_value = banker
    with patch.object(law_crud, "lock_character", side_effect=lambda _db, cid: {1: payer, 2: prisoner}[cid]), \
            patch.object(law_crud.activity_lock, "lock_message", return_value=None), \
            patch.object(law_crud.reputation_crud, "location_region", return_value=10), \
            patch.object(law_crud.reputation_crud, "require_npc_tier", return_value=None), \
            patch.object(law_crud, "active_term", side_effect=_Past):
        law_crud.bail_other(db, user_id=7, payer_id=1, banker_id=50, prisoner_id=2, request_id="r1")


def test_bail_for_own_alt_refused():
    with pytest.raises(law_crud.LawError) as exc:
        _bail(prisoner_user=7)
    assert (exc.value.status_code, exc.value.detail) == (403, BAIL)


def test_bail_for_another_account_goes_on():
    with pytest.raises(_Past):
        _bail(prisoner_user=8)
