"""FEAT-239: no trade, auction purchase or house-storage use between characters of one account.

Reuses the trade / auction / house-storage harnesses (SQLite stand-ins of the shared tables). An account =
``characters.user_id`` of a player character (``is_npc = 0``); NPCs never share an account.
"""
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

import account_links
import crud
import house_storage
import main
import schemas
from tests.test_auction import _create_listing, _insert_character as _auction_char, auction_env  # noqa: F401
from tests.test_house_storage import HOUSE, OWNER, RESIDENT, env as house_env  # noqa: F401
from tests.test_trade import _create_characters_table, _insert_character
from tests.test_trade_gate import _gate_response, _propose, env as trade_env  # noqa: F401

TRADE_MESSAGE = "Нельзя обмениваться со своим персонажем"
AUCTION_MESSAGE = "Нельзя покупать лот своего персонажа"


# --------------------------------------------------------------------------------------------- helper (pure + SQL)

@pytest.fixture()
def chars(db_session):
    _create_characters_table(db_session)
    for cid, uid in ((1, 1), (2, 1), (3, 2)):
        _insert_character(db_session, cid, user_id=uid)
    db_session.execute(text("INSERT INTO characters (id, name, user_id, is_npc) VALUES (4, 'NPC', 1, 1)"))
    db_session.commit()
    return db_session


def test_account_key():
    assert account_links.account_key(7, 0) == 7
    assert account_links.account_key(None, 0) is None
    assert account_links.account_key(7, 1) is None


def test_helpers(chars):
    assert account_links.characters_share_account(chars, 1, 2)
    assert not account_links.characters_share_account(chars, 1, 1)
    assert not account_links.characters_share_account(chars, 1, 3)
    assert not account_links.characters_share_account(chars, 1, 4)  # an NPC with a user_id is not an account
    assert account_links.same_account_character_ids(chars, 1, [2, 3, 4]) == {2}
    assert account_links.drop_conflicting(chars, [2, 3, 4], [1]) == [3, 4]


# --------------------------------------------------------------------------------------------- trade

@pytest.mark.real_trade_gate
class TestTrade:
    def test_propose_to_own_alt_refused_before_gate(self, trade_env):
        db = trade_env["db"]
        db.execute(text("UPDATE characters SET user_id = 1 WHERE id = 2"))  # Bob is now Alice's alt
        db.commit()
        with patch("main.httpx.get", return_value=_gate_response(True)) as get:
            r = _propose(trade_env["client"])
        assert r.status_code == 403
        assert r.json()["detail"] == TRADE_MESSAGE
        assert get.call_count == 0  # the gate is not looked at
        assert db.execute(text("SELECT COUNT(*) FROM trade_offers")).scalar() == 0

    def test_propose_to_other_account_allowed(self, trade_env):
        with patch("main.httpx.get", return_value=_gate_response(True)):
            r = _propose(trade_env["client"])
        assert r.status_code == 201, r.text

    def test_confirm_of_a_legacy_offer_cancels_it(self, trade_env):
        db = trade_env["db"]
        with patch("main.httpx.get", return_value=_gate_response(True)):
            trade_id = _propose(trade_env["client"]).json()["trade_id"]
        db.execute(text("UPDATE characters SET user_id = 1 WHERE id = 2"))  # linked afterwards
        db.commit()
        r = trade_env["client"].post(f"/inventory/trade/{trade_id}/confirm", json={"character_id": 1})
        assert r.status_code == 403
        assert r.json()["detail"] == TRADE_MESSAGE
        db.expire_all()
        assert db.execute(text("SELECT status FROM trade_offers WHERE id = :t"), {"t": trade_id}).scalar() == "cancelled"


# --------------------------------------------------------------------------------------------- auction

@patch("crud.publish_auction_notification")
def test_bid_on_own_alts_lot_refused(_n, auction_env):
    db = auction_env["db"]
    _auction_char(db, 3, user_id=1, name="Alice-2", location=1, gold=3000)  # Alice's second character
    listing = _create_listing(db, seller_id=1)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        crud.place_bid(db, listing_id=listing.id, data=schemas.AuctionBidRequest(character_id=3, amount=150),
                       user_id=1)
    assert (exc.value.status_code, exc.value.detail) == (403, AUCTION_MESSAGE)
    gold = db.execute(text("SELECT currency_balance FROM characters WHERE id = 3")).scalar()
    assert gold == 3000


@patch("crud.publish_auction_notification")
def test_buyout_of_own_alts_lot_refused(_n, auction_env):
    db = auction_env["db"]
    _auction_char(db, 3, user_id=1, name="Alice-2", location=1, gold=3000)
    listing = _create_listing(db, seller_id=1, buyout=500)
    db.commit()
    with pytest.raises(HTTPException) as exc:
        crud.execute_buyout(db, listing_id=listing.id, data=schemas.AuctionBuyoutRequest(character_id=3),
                            user_id=1)
    assert (exc.value.status_code, exc.value.detail) == (403, AUCTION_MESSAGE)
    db.expire_all()
    assert db.execute(text("SELECT status FROM auction_listings WHERE id = :l"),
                      {"l": listing.id}).scalar() == "active"


@patch("crud.publish_auction_notification")
def test_other_account_still_buys(_n, auction_env):
    db = auction_env["db"]
    listing = _create_listing(db, seller_id=1, buyout=500)
    db.commit()
    result = crud.execute_buyout(db, listing_id=listing.id, data=schemas.AuctionBuyoutRequest(character_id=2),
                                 user_id=2)
    assert result["message"] == "Предмет выкуплен"


# --------------------------------------------------------------------------------------------- house storage

def test_same_account_resident_has_no_storage_rights(house_env):
    db = house_env["db"]
    rights = house_storage._rights(db, HOUSE, RESIDENT)
    assert (rights["can_take"], rights["can_put"]) == (False, True)  # another account: as granted
    db.execute(text("UPDATE characters SET user_id = 1 WHERE id = :r"), {"r": RESIDENT})  # the owner's alt
    db.commit()
    rights = house_storage._rights(db, HOUSE, RESIDENT)
    assert (rights["can_take"], rights["can_put"]) == (False, False)
    owner = house_storage._rights(db, HOUSE, OWNER)
    assert (owner["can_take"], owner["can_put"]) == (True, True)  # the owner itself is untouched
