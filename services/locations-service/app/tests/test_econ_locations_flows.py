"""FEAT-181 Q3: locations-service money flows end to end on the REAL async ledger.

`test_econ_locations.py` covers the crud wrappers; this file drives the routes that use them:

* NPC shop: legacy merchant — buy (charisma price, tax leg to the country, refund on an inventory
  failure that restores every account and the stock), sell (region pays, world treasury when the
  NPC's place has no region), ownership 403, quantity bounds; FEAT-183 living merchant — player ->
  NPC + trade_tax, conditional stock take, refund fallback, broke merchant 409, sale into stock /
  new player-origin row, item returned after a failed credit, shop window + sell offers;
* quest reward: paid by the quest giver's region, and once only even when the status race is
  lost (the idempotency key is the second line of defence);
* houses: purchase / build / layer + cell unlock / upgrade / tax are atomic with their business
  rows (a failure after the posting rolls back both), resale is one operation and leaves both
  balances intact on a failure, regionless plots pay the world treasury, ownership + price limits;
* region / country deletion: `treasury_closed` postings in the delete transaction, rolled back
  with it.

Every money-moving scenario ends with the world invariant  Σ characters + Σ accounts = 0
(pre-existing fixture gold is backed by an emission account so the invariant starts at 0).
Only the network is mocked.
"""

import asyncio
import contextlib
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import econ_core  # noqa: E402
import econ_ledger  # noqa: E402
import econ_contract_cases as cc  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402

# House routes run through the FEAT-180 fixture (TestClient + file SQLite + ledger tables).
from test_houses import (  # noqa: E402,F401
    api, _plot, _house, _empty_house, _cell, _gold, _owe, _plan_body, _cells, _rooms,
    OWNER, FRIEND, STRANGER, ADMIN, TOWN, REGION,
)


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


COUNTRY = 1  # test_houses puts REGION (7) into country 1


# ═══════════════════════════════════════════════════════════════════════════
# Shared helpers
# ═══════════════════════════════════════════════════════════════════════════

async def _one(s, sql, **p):
    row = (await s.execute(text(sql), p)).first()
    return None if row is None else row[0]


async def _account(s, kind, ref_id=0):
    return await _one(s, cc.ACCOUNT_BALANCE_SQL, kind=kind, ref_id=ref_id)


async def _ops(s, op_type):
    return await _one(s, "SELECT COUNT(*) FROM econ_operations WHERE op_type = :t", t=op_type)


async def _world_sum(s):
    return await _one(s, cc.WORLD_SUM_SQL)


async def _back_existing_gold(s):
    """Fixture gold written straight into `characters` is backed by an emission account."""
    total = await _one(s, "SELECT COALESCE(SUM(currency_balance), 0) FROM characters")
    await s.execute(text("INSERT INTO econ_accounts (kind, ref_id, name, balance, allow_negative) "
                         "VALUES ('emission', 0, 'emission', :b, 1)"), {"b": -int(total)})
    await s.commit()


def _http_factory(*, post_status=200, post_exc=None, delete_status=200):
    """Stand-in for httpx.AsyncClient (async context manager)."""
    resp_post = MagicMock(status_code=post_status)
    resp_post.json = MagicMock(return_value={"detail": "Инвентарь переполнен"})
    resp_del = MagicMock(status_code=delete_status)
    resp_del.json = MagicMock(return_value={"detail": "Предмета нет"})
    client = AsyncMock()
    client.post = AsyncMock(side_effect=post_exc) if post_exc else AsyncMock(return_value=resp_post)
    client.delete = AsyncMock(return_value=resp_del)
    factory = MagicMock()
    factory.return_value.__aenter__ = AsyncMock(return_value=client)
    factory.return_value.__aexit__ = AsyncMock(return_value=False)
    return factory, client


# ═══════════════════════════════════════════════════════════════════════════
# NPC shop
# ═══════════════════════════════════════════════════════════════════════════

PLAYER, OTHER, USER, OTHER_USER = 1, 2, 11, 12
NPC_REGION, NPC_NOWHERE = 50, 51          # NPCs at location 1000 (region 10) / 1003 (no region)
REGION_A, COUNTRY_A = 10, 1
ROW = 900                                 # the shop row every shop test trades
ITEM, OTHER_FOOD, SWORD = 7, 8, 9         # food 100, food 10 (not in the assortment), weapon 300

_MERCHANT_TABLES = ("econ_regions", "econ_goods_groups", "econ_region_goods", "items", "econ_item_groups",
                    "econ_sim_settings", "npc_shop_items")


@pytest_asyncio.fixture()
async def shop_db(tmp_path):
    """Ledger world of econ_contract_cases + the FEAT-183 merchant tables. Region 10 has no
    econ_regions row, so NPC_REGION is a LEGACY merchant (not_simulated) unless a test calls
    _make_living()."""
    econ_core.invalidate_settings_cache()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'shop.db'}", poolclass=NullPool)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        await s.execute(text(
            "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
            "currency_balance BIGINT NOT NULL DEFAULT 0, current_location_id INTEGER, "
            "is_npc INTEGER NOT NULL DEFAULT 0, npc_status VARCHAR(10) NOT NULL DEFAULT 'alive')"))
        for ddl in cc.SQLITE_DDL:
            await s.execute(text(ddl))
        await s.execute(text("ALTER TABLE Locations ADD COLUMN marker_type VARCHAR(16) NOT NULL DEFAULT 'safe'"))
        for ddl in cc.MERCHANT_SQLITE_DDL:
            if any(f"CREATE TABLE {t} " in ddl or f"CREATE TABLE {t}(" in ddl for t in _MERCHANT_TABLES):
                await s.execute(text(ddl))
        # FEAT-211: inventory-service 037 stolen-goods flag (quote_bids refuses stolen items)
        await s.execute(text("ALTER TABLE items ADD COLUMN is_stolen INTEGER NOT NULL DEFAULT 0"))
        # FEAT-280: the shop window joins a recipe item's result (inventory-service recipes)
        await s.execute(text("ALTER TABLE items ADD COLUMN blueprint_recipe_id INTEGER"))
        await s.execute(text("CREATE TABLE recipes (id INTEGER PRIMARY KEY, result_item_id INTEGER NOT NULL)"))
        await s.execute(text("CREATE TABLE character_inventory (id INTEGER PRIMARY KEY, character_id INTEGER, "
                             "item_id INTEGER, quantity INTEGER, is_identified INTEGER NOT NULL DEFAULT 1)"))  # FEAT-272
        for sql, params in cc.SEED_SQL:
            if "INTO characters" not in sql:
                await s.execute(text(sql), params)
        await s.execute(text(
            "INSERT INTO items (id, name, image, item_type, item_rarity, resource_subcategory, is_food, price) "
            "VALUES (7, 'Зелье', NULL, 'consumable', 'common', NULL, 1, 100), "
            "(8, 'Хлеб', NULL, 'consumable', 'common', NULL, 1, 10), "
            "(9, 'Меч', NULL, 'weapon', 'common', NULL, 0, 300)"))
        await s.execute(text("INSERT INTO econ_goods_groups (code, name, base_price) VALUES "
                             "('food', 'Еда', 2), ('weapons', 'Оружие', 120)"))
        await s.execute(text("INSERT INTO econ_sim_settings (id, tick_enabled, params) VALUES (1, 1, '{}')"))
        await s.execute(text("INSERT INTO npc_shop_items (id, npc_id, item_id, buy_price, sell_price, stock, "
                             "is_active, restock_target, origin) VALUES (:r, :n, 7, 100, 40, NULL, 1, 10, 'admin')"),
                        {"r": ROW, "n": NPC_REGION})
        rows = [(PLAYER, USER, 1000, 1000, 0), (OTHER, OTHER_USER, 1000, 1000, 0),
                (NPC_REGION, None, 0, 1000, 1), (NPC_NOWHERE, None, 0, 1003, 1)]
        for cid, uid, gold, loc, npc in rows:
            await s.execute(text("INSERT INTO characters (id, user_id, currency_balance, current_location_id, "
                                 "is_npc) VALUES (:i, :u, :g, :l, :n)"),
                            {"i": cid, "u": uid, "g": gold, "l": loc, "n": npc})
        await s.commit()
        await _back_existing_gold(s)
    async with Session() as s:
        yield s
    await engine.dispose()
    econ_core.invalidate_settings_cache()


async def _make_living(s, *, tax="0.2", food_mult="1.5"):
    """Region 10 becomes simulated: NPC_REGION turns into a living merchant (food ×1.5, tax 20 %)."""
    await s.execute(text("INSERT INTO econ_regions (region_id, template_code, population, tax_rate) "
                         "VALUES (10, 'capital', 1000, :t)"), {"t": tax})
    await s.execute(text("INSERT INTO econ_region_goods (region_id, group_code, price_mult) VALUES "
                         "(10, 'food', :m)"), {"m": food_mult})
    await s.commit()


async def _fund(s, cid, amount):
    await econ_ledger.post_operation(
        s, op_type="admin_emission",
        legs=[econ_core.Leg(econ_core.AccountRef.emission(), econ_core.AccountRef.character(cid), amount)],
        source_service="test", comment="seed", apply_tax=False)
    await s.commit()


def _shop_item(npc_id, price=100, stock=None, sell_price=40):
    return SimpleNamespace(id=ROW, npc_id=npc_id, item_id=ITEM, is_active=True, buy_price=price,
                           sell_price=sell_price, stock=stock, origin="admin")


class _Shop:
    """Patches the shop route's outbound calls and lookups that need other services' tables.
    The shop row the route reads (`item`) is mirrored into npc_shop_items by _buy / _sell, so the
    conditional stock take runs against the real table."""

    current = None

    def __init__(self, *, item=None, charisma=0, sell_price=40, **http):
        self.factory, self.client = _http_factory(**http)
        self.item = item
        self.sell_price = sell_price
        self._p = [
            patch.object(main.httpx, "AsyncClient", self.factory),
            patch.object(main, "_require_npc_gate", AsyncMock(return_value=None)),
            patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)),
            patch.object(main, "_fetch_charisma", AsyncMock(return_value=charisma)),
            patch.object(main, "_track_cumulative_stats", AsyncMock(return_value=None)),
            patch.object(crud, "get_shop_item_by_id", AsyncMock(return_value=item)),
        ]

    def __enter__(self):
        for p in self._p:
            p.start()
        _Shop.current = self
        return self

    def __exit__(self, *exc):
        _Shop.current = None
        for p in reversed(self._p):
            p.stop()


async def _mirror_row(s, npc_id):
    shop = _Shop.current
    item = shop.item if shop is not None else None
    if item is not None:
        await s.execute(text("UPDATE npc_shop_items SET npc_id = :n, buy_price = :b, sell_price = :sp, "
                             "stock = :st WHERE id = :r"),
                        {"n": item.npc_id, "b": item.buy_price, "sp": item.sell_price, "st": item.stock, "r": ROW})
    elif shop is not None:
        await s.execute(text("UPDATE npc_shop_items SET npc_id = :n, sell_price = :sp WHERE id = :r"),
                        {"n": npc_id, "sp": shop.sell_price, "r": ROW})
    await s.commit()


def _user(uid=USER):
    return SimpleNamespace(id=uid)


async def _buy(s, npc_id, *, character_id=PLAYER, quantity=1, uid=USER, mirror=True):
    if mirror:
        await _mirror_row(s, npc_id)
    body = schemas.ShopBuyRequest(character_id=character_id, shop_item_id=ROW, quantity=quantity)
    return await main.buy_from_npc(npc_id=npc_id, body=body, request=MagicMock(), session=s,
                                   current_user=_user(uid))


async def _sell(s, npc_id, *, character_id=PLAYER, quantity=1, uid=USER, item_id=ITEM, mirror=True):
    if mirror:
        await _mirror_row(s, npc_id)
    request = MagicMock()
    request.headers = {"authorization": "Bearer t"}
    body = schemas.ShopSellRequest(character_id=character_id, item_id=item_id, quantity=quantity)
    return await main.sell_to_npc(npc_id=npc_id, body=body, request=request, session=s,
                                  current_user=_user(uid))


async def _balance(s, cid):
    return await _one(s, cc.CHARACTER_BALANCE_SQL, id=cid)


async def _stock(s, row_id=ROW):
    return await _one(s, "SELECT stock FROM npc_shop_items WHERE id = :r", r=row_id)


class TestNpcBuy:
    """Legacy merchant (region without simulation): the treasury of his place is paid."""

    async def test_buy_with_charisma_pays_the_region_and_taxes_the_country(self, shop_db):
        # charisma 100 -> 10 % off (FEAT-195: 0.1 % per effective point);
        # ceil(155 * 0.9) = 140 per unit, 2 units = 280
        with _Shop(item=_shop_item(NPC_REGION, price=155), charisma=100) as shop:
            out = await _buy(shop_db, NPC_REGION, quantity=2)
        assert (out["total_price"], out["discount_percent"], out["new_balance"]) == (280, 10.0, 720)
        assert await _balance(shop_db, PLAYER) == 720
        assert await _account(shop_db, "region_treasury", REGION_A) == 252
        assert await _account(shop_db, "country_treasury", COUNTRY_A) == 28
        meta = await _one(shop_db, "SELECT metadata FROM econ_operations WHERE op_type = 'npc_shop_buy'")
        assert '"unit_price": 140' in meta and '"quantity": 2' in meta
        assert shop.client.post.await_count == 1
        assert await _stock(shop_db) is None                     # unlimited legacy row stays NULL
        assert await _world_sum(shop_db) == 0

    async def test_finite_legacy_stock_is_taken(self, shop_db):
        with _Shop(item=_shop_item(NPC_REGION, price=10, stock=5)):
            await _buy(shop_db, NPC_REGION, quantity=2)
        assert await _stock(shop_db) == 3

    async def test_inventory_refusal_refunds_every_leg_and_the_stock(self, shop_db):
        with _Shop(item=_shop_item(NPC_REGION, price=200, stock=5), post_status=400):
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION)
        assert exc.value.status_code == 500 and exc.value.detail == "Инвентарь переполнен"
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _account(shop_db, "region_treasury", REGION_A) == 0
        assert await _account(shop_db, "country_treasury", COUNTRY_A) == 0
        assert (await _ops(shop_db, "npc_shop_buy"), await _ops(shop_db, "npc_shop_buy_refund")) == (1, 1)
        assert await _stock(shop_db) == 5                        # taken before payment, given back
        assert await _world_sum(shop_db) == 0

    async def test_limited_item_at_its_limit_is_refused_and_refunded(self, shop_db):
        """FEAT-277: a purchase is a new copy (`check_copies`); «тираж» exhausted → 409, money and stock back."""
        with _Shop(item=_shop_item(NPC_REGION, price=200, stock=5), post_status=409) as shop:
            shop.client.post.return_value.json.return_value = {
                "detail": "Этот предмет уже разошёлся по миру", "code": "copies_exhausted", "price": 200}
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION)
        assert exc.value.status_code == 409 and exc.value.detail == "Этот предмет уже разошёлся по миру"
        assert shop.client.post.await_args.kwargs["json"]["check_copies"] is True
        assert await _balance(shop_db, PLAYER) == 1000
        assert (await _ops(shop_db, "npc_shop_buy"), await _ops(shop_db, "npc_shop_buy_refund")) == (1, 1)
        assert await _stock(shop_db) == 5
        assert await _world_sum(shop_db) == 0

    async def test_inventory_unreachable_refunds_and_answers_503(self, shop_db):
        import httpx
        with _Shop(item=_shop_item(NPC_REGION, price=200), post_exc=httpx.ConnectError("down")):
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION)
        assert exc.value.status_code == 503
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _account(shop_db, "region_treasury", REGION_A) == 0
        refund = await _one(shop_db, "SELECT metadata FROM econ_operations WHERE op_type = 'npc_shop_buy_refund'")
        assert "inventory service unavailable" in refund and "reverses_operation_id" in refund
        assert await _world_sum(shop_db) == 0

    async def test_not_enough_gold_moves_nothing_and_skips_inventory(self, shop_db):
        with _Shop(item=_shop_item(NPC_REGION, price=600, stock=4)) as shop:
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION, quantity=2)
        assert exc.value.status_code == 400 and exc.value.detail == "Недостаточно марок"
        shop.client.post.assert_not_awaited()
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _ops(shop_db, "npc_shop_buy") == 0
        assert await _stock(shop_db) == 4                        # the take rolled back with the payment
        assert await _world_sum(shop_db) == 0

    async def test_npc_without_region_is_paid_through_the_world_treasury(self, shop_db):
        await shop_db.execute(text("UPDATE characters SET current_location_id = 1003 WHERE id = :c"), {"c": PLAYER})
        await shop_db.commit()
        with _Shop(item=_shop_item(NPC_NOWHERE, price=100)):
            await _buy(shop_db, NPC_NOWHERE)
        assert await _account(shop_db, "world_treasury") == 100
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_postings WHERE leg_type = 'tax'") == 0
        assert await _world_sum(shop_db) == 0

    async def test_someone_elses_character_is_403(self, shop_db):
        with _Shop(item=_shop_item(NPC_REGION)) as shop:
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION, character_id=OTHER, uid=USER)
        assert exc.value.status_code == 403
        shop.client.post.assert_not_awaited()
        assert await _balance(shop_db, OTHER) == 1000
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_operations") == 0

    @pytest.mark.parametrize("quantity", [0, -1, -10**6, 1000, 10**6])
    def test_quantity_out_of_bounds_is_rejected_by_the_schema(self, quantity):
        with pytest.raises(ValidationError):
            schemas.ShopBuyRequest(character_id=PLAYER, shop_item_id=ROW, quantity=quantity)
        with pytest.raises(ValidationError):
            schemas.ShopSellRequest(character_id=PLAYER, item_id=ITEM, quantity=quantity)

    @pytest.mark.parametrize("quantity", [0, -1, -3, 1000])
    async def test_out_of_bounds_quantity_past_the_schema_moves_no_stock_or_money(self, shop_db, quantity):
        """A negative quantity must never reach the conditional stock take (`stock >= -q` would ADD
        stock): the route re-checks the bound even if the schema is bypassed."""
        with _Shop(item=_shop_item(NPC_REGION, stock=5)) as shop:
            await _mirror_row(shop_db, NPC_REGION)
            body = schemas.ShopBuyRequest.construct(character_id=PLAYER, shop_item_id=ROW, quantity=quantity)
            with pytest.raises(HTTPException) as exc:
                await main.buy_from_npc(npc_id=NPC_REGION, body=body, request=MagicMock(), session=shop_db,
                                        current_user=_user())
        assert exc.value.status_code == 400
        shop.client.post.assert_not_awaited()
        assert await _stock(shop_db) == 5
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_operations") == 0

    async def test_limited_stock_smaller_than_quantity_is_refused(self, shop_db):
        with _Shop(item=_shop_item(NPC_REGION, stock=1)):
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION, quantity=2)
        assert exc.value.status_code == 400
        assert await _balance(shop_db, PLAYER) == 1000

    async def test_stock_race_second_buyer_of_the_last_unit_pays_nothing(self, shop_db):
        """Both buyers read stock 1 (the plain read is patched to the stale row); the conditional
        take lets exactly one through, the other pays nothing."""
        with _Shop(item=_shop_item(NPC_REGION, price=50, stock=1)) as shop:
            await _buy(shop_db, NPC_REGION)
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION, character_id=OTHER, uid=OTHER_USER, mirror=False)
        assert exc.value.status_code == 400 and exc.value.detail == "Недостаточно товара на складе"
        assert shop.client.post.await_count == 1
        assert (await _balance(shop_db, PLAYER), await _balance(shop_db, OTHER)) == (950, 1000)
        assert await _stock(shop_db) == 0
        assert await _world_sum(shop_db) == 0


class TestNpcSell:
    """Legacy merchant: the treasury of his place pays; the item is destroyed."""

    async def test_sell_is_paid_by_the_npc_region(self, shop_db):
        with _Shop(sell_price=40) as shop:
            out = await _sell(shop_db, NPC_REGION, quantity=3)
        assert (out["total_price"], out["new_balance"]) == (120, 1120)
        assert await _account(shop_db, "region_treasury", REGION_A) == -120
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_postings WHERE leg_type = 'tax'") == 0
        assert shop.client.delete.await_count == 1
        assert await _stock(shop_db) is None                     # legacy: the sold item is not stocked
        assert await _world_sum(shop_db) == 0

    async def test_legacy_bid_is_capped_by_the_cheapest_ask(self, shop_db):
        # sell 80 > floor(100 * 0.5): capped to 50
        with _Shop(sell_price=80):
            out = await _sell(shop_db, NPC_REGION)
        assert out["total_price"] == 50

    async def test_sell_at_a_place_without_region_uses_the_world_treasury(self, shop_db):
        await shop_db.execute(text("UPDATE characters SET current_location_id = 1003 WHERE id = :c"), {"c": PLAYER})
        await shop_db.commit()
        with _Shop(sell_price=25):
            await _sell(shop_db, NPC_NOWHERE)
        assert await _account(shop_db, "world_treasury") == -25
        assert await _world_sum(shop_db) == 0

    async def test_legacy_merchant_does_not_buy_items_outside_his_rows(self, shop_db):
        with _Shop() as shop:
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION, item_id=OTHER_FOOD)
        assert exc.value.status_code == 400 and exc.value.detail == "Этот NPC не покупает данный предмет"
        shop.client.delete.assert_not_awaited()

    async def test_inventory_refusal_pays_nothing(self, shop_db):
        with _Shop(delete_status=404):
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION)
        assert exc.value.status_code == 404
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_operations") == 0

    async def test_someone_elses_character_is_403(self, shop_db):
        with _Shop() as shop:
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION, character_id=OTHER, uid=USER)
        assert exc.value.status_code == 403
        shop.client.delete.assert_not_awaited()
        assert await _balance(shop_db, OTHER) == 1000

    @pytest.mark.parametrize("quantity", [0, -5])
    async def test_non_positive_quantity_is_refused(self, shop_db, quantity):
        with _Shop() as shop:
            await _mirror_row(shop_db, NPC_REGION)
            request = MagicMock()
            request.headers = {"authorization": "Bearer t"}
            body = schemas.ShopSellRequest.construct(character_id=PLAYER, item_id=ITEM, quantity=quantity)
            with pytest.raises(HTTPException) as exc:
                await main.sell_to_npc(npc_id=NPC_REGION, body=body, request=request, session=shop_db,
                                       current_user=_user())
        assert exc.value.status_code == 400
        shop.client.delete.assert_not_awaited()
        assert await _balance(shop_db, PLAYER) == 1000


class TestLivingMerchant:
    """FEAT-183: region 10 simulated (food ×1.5, tax 20 %) -> NPC_REGION trades with his own cash."""

    async def test_buy_pays_the_merchant_and_his_trade_tax(self, shop_db):
        await _make_living(shop_db)
        with _Shop(item=_shop_item(NPC_REGION, price=100, stock=5)):
            out = await _buy(shop_db, NPC_REGION, quantity=2)
        # ask = ceil(100 * 1.5) = 150; 2 units = 300; trade tax floor(300 * 0.2) = 60 (country 10 % = 6)
        assert out["total_price"] == 300
        assert await _balance(shop_db, PLAYER) == 700
        assert await _balance(shop_db, NPC_REGION) == 240
        assert await _account(shop_db, "region_treasury", REGION_A) == 54
        assert await _account(shop_db, "country_treasury", COUNTRY_A) == 6
        legs = (await shop_db.execute(text(
            "SELECT p.leg_type, p.amount FROM econ_postings p JOIN econ_operations o ON o.id = p.operation_id "
            "WHERE o.op_type = 'npc_shop_buy' ORDER BY p.id"))).fetchall()
        assert sorted(tuple(r) for r in legs) == [("main", 300), ("tax", 6), ("trade_tax", 60)]
        assert await _stock(shop_db) == 3
        assert await _world_sum(shop_db) == 0

    async def test_unlimited_row_of_a_living_merchant_counts_as_empty(self, shop_db):
        await _make_living(shop_db)
        with _Shop(item=_shop_item(NPC_REGION, stock=None)) as shop:
            with pytest.raises(HTTPException) as exc:
                await _buy(shop_db, NPC_REGION)
        assert exc.value.status_code == 400
        shop.client.post.assert_not_awaited()
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_operations") == 0

    async def test_refund_restores_stock_and_every_balance(self, shop_db):
        await _make_living(shop_db)
        with _Shop(item=_shop_item(NPC_REGION, stock=5), post_status=400):
            with pytest.raises(HTTPException):
                await _buy(shop_db, NPC_REGION)
        assert await _stock(shop_db) == 5
        assert (await _balance(shop_db, PLAYER), await _balance(shop_db, NPC_REGION)) == (1000, 0)
        assert await _account(shop_db, "region_treasury", REGION_A) == 0
        assert await _account(shop_db, "country_treasury", COUNTRY_A) == 0
        assert await _world_sum(shop_db) == 0

    async def test_refund_falls_back_to_the_treasury_when_the_merchant_cash_is_gone(self, shop_db):
        await _make_living(shop_db)

        async def _broke(*a, **kw):
            raise econ_core.InsufficientFunds(econ_core.AccountRef.character(NPC_REGION), 120)

        with _Shop(item=_shop_item(NPC_REGION, stock=5), post_status=400), \
                patch.object(crud, "reverse_operation", _broke):
            with pytest.raises(HTTPException):
                await _buy(shop_db, NPC_REGION)
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _stock(shop_db) == 5
        meta = await _one(shop_db, "SELECT metadata FROM econ_operations WHERE op_type = 'npc_shop_buy_refund'")
        assert '"fallback": true' in meta
        assert await _world_sum(shop_db) == 0

    async def test_broke_merchant_refuses_without_touching_the_inventory(self, shop_db):
        await _make_living(shop_db)
        with _Shop(sell_price=40) as shop:
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION)
        assert exc.value.status_code == 409 and exc.value.detail == "У меня сейчас нет на это денег"
        shop.client.delete.assert_not_awaited()
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_operations") == 0

    async def test_sale_is_paid_from_the_cash_and_stocked(self, shop_db):
        await _make_living(shop_db)
        await _fund(shop_db, NPC_REGION, 1000)
        await shop_db.execute(text("UPDATE npc_shop_items SET stock = 2 WHERE id = :r"), {"r": ROW})
        await shop_db.commit()
        with _Shop(sell_price=40):
            await shop_db.execute(text("UPDATE npc_shop_items SET sell_price = 40 WHERE id = :r"), {"r": ROW})
            out = await _sell(shop_db, NPC_REGION, quantity=3, mirror=False)
        # bid = min(floor(40 * 1.5), floor(150 * 0.5)) = 60
        assert out["total_price"] == 180
        assert (await _balance(shop_db, PLAYER), await _balance(shop_db, NPC_REGION)) == (1180, 820)
        assert await _stock(shop_db) == 5
        assert await _one(shop_db, "SELECT COUNT(*) FROM econ_postings WHERE leg_type IN ('tax', 'trade_tax')") == 0
        assert await _world_sum(shop_db) == 0

    async def test_same_group_item_creates_a_player_origin_row(self, shop_db):
        await _make_living(shop_db)
        await _fund(shop_db, NPC_REGION, 100)
        with _Shop():
            out = await _sell(shop_db, NPC_REGION, item_id=OTHER_FOOD, quantity=4, mirror=False)
        # item_base 10, ask ceil(15) = 15, base bid floor(10 * 0.5) = 5, bid min(floor(7.5), floor(7.5)) = 7
        assert out["total_price"] == 28
        row = (await shop_db.execute(text(
            "SELECT buy_price, sell_price, stock, restock_target, origin, is_active FROM npc_shop_items "
            "WHERE npc_id = :n AND item_id = :i"), {"n": NPC_REGION, "i": OTHER_FOOD})).first()
        assert tuple(row) == (10, 5, 4, 0, "player", 1)
        # a second sale lands in the same row
        with _Shop():
            await _sell(shop_db, NPC_REGION, item_id=OTHER_FOOD, quantity=1, mirror=False)
        assert await _one(shop_db, "SELECT stock FROM npc_shop_items WHERE npc_id = :n AND item_id = :i",
                          n=NPC_REGION, i=OTHER_FOOD) == 5
        assert await _world_sum(shop_db) == 0

    async def test_other_group_is_refused(self, shop_db):
        await _make_living(shop_db)
        await _fund(shop_db, NPC_REGION, 1000)
        with _Shop() as shop:
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION, item_id=SWORD, mirror=False)
        assert exc.value.status_code == 400
        shop.client.delete.assert_not_awaited()

    async def test_credit_failure_returns_the_item(self, shop_db):
        await _make_living(shop_db)
        await _fund(shop_db, NPC_REGION, 1000)

        async def _drained(*a, **kw):
            raise econ_core.InsufficientFunds(econ_core.AccountRef.character(NPC_REGION), 40)

        with _Shop(sell_price=40) as shop, patch.object(crud, "pay_player_from_merchant", _drained):
            with pytest.raises(HTTPException) as exc:
                await _sell(shop_db, NPC_REGION, quantity=2)
        assert exc.value.status_code == 409
        assert shop.client.delete.await_count == 1
        shop.client.post.assert_awaited_once()
        assert "/inventory/internal/characters/1/items" in shop.client.post.await_args.args[0]
        assert shop.client.post.await_args.kwargs["json"] == {"item_id": ITEM, "quantity": 2}
        assert await _stock(shop_db) is None                     # stock add rolled back
        assert await _balance(shop_db, PLAYER) == 1000
        assert await _world_sum(shop_db) == 0

    async def test_shop_window_and_sell_offers(self, shop_db):
        await _make_living(shop_db)
        await shop_db.execute(text("INSERT INTO npc_shop_items (npc_id, item_id, buy_price, sell_price, stock, "
                                   "is_active, restock_target, origin) VALUES (:n, 8, 10, 5, 0, 1, 0, 'player')"),
                              {"n": NPC_REGION})
        await shop_db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES "
                                   "(1, 7, 2), (1, 7, 1), (1, 8, 5), (1, 9, 1)"))
        await shop_db.commit()
        rows = await crud.get_npc_shop_items_player(shop_db, NPC_REGION)
        assert len(rows) == 1                                     # the empty player-origin row is hidden
        r = rows[0]
        assert (r["buy_price"], r["sell_price"], r["base_buy_price"], r["base_sell_price"]) == (150, 60, 100, 40)
        assert (r["stock"], r["in_stock"], r["market"], r["price_level"], r["living"]) == (0, False, True, "high", True)
        offers = await crud.get_sell_offers(shop_db, NPC_REGION, PLAYER, 999)
        assert [(o["item_id"], o["unit_price"], o["max_quantity"]) for o in offers] == [(7, 60, 3), (8, 7, 5)]

    async def test_shop_window_carries_item_subclasses(self, shop_db):
        """The buy tab warns «Не для вашего класса/подкласса» from the list alone."""
        await shop_db.execute(text("UPDATE items SET weapon_subclass = 'sword' WHERE id = 9"))
        await shop_db.execute(text("INSERT INTO npc_shop_items (npc_id, item_id, buy_price, sell_price, stock, "
                                   "is_active, restock_target, origin) VALUES (:n, 9, 300, 100, NULL, 1, 0, 'admin')"),
                              {"n": NPC_REGION})
        await shop_db.commit()
        rows = await crud.get_npc_shop_items_player(shop_db, NPC_REGION)
        by_item = {r["item_id"]: r for r in rows}
        assert by_item[9]["item_type"] == "weapon"
        assert (by_item[9]["weapon_subclass"], by_item[9]["armor_subclass"]) == ("sword", None)
        assert (by_item[7]["weapon_subclass"], by_item[7]["armor_subclass"]) == (None, None)

    async def test_shop_window_carries_weapon_damage_type(self, shop_db):
        """FEAT-273: the shop card shows «Тип урона» of a weapon from the list alone."""
        await shop_db.execute(text("UPDATE items SET weapon_subclass = 'axe', primary_damage_type = 'catting' "
                                   "WHERE id = 9"))
        await shop_db.execute(text("INSERT INTO npc_shop_items (npc_id, item_id, buy_price, sell_price, stock, "
                                   "is_active, restock_target, origin) VALUES (:n, 9, 300, 100, NULL, 1, 0, 'admin')"),
                              {"n": NPC_REGION})
        await shop_db.commit()
        by_item = {r["item_id"]: r for r in await crud.get_npc_shop_items_player(shop_db, NPC_REGION)}
        assert by_item[9]["primary_damage_type"] == "catting"
        assert by_item[7]["primary_damage_type"] is None

    async def test_shop_window_carries_recipe_result(self, shop_db):
        """FEAT-280: a recipe item on sale carries the picture / name of the item its recipe makes."""
        await shop_db.execute(text("UPDATE items SET image = 'sword.png' WHERE id = 9"))
        await shop_db.execute(text("INSERT INTO recipes (id, result_item_id) VALUES (5, 9)"))
        await shop_db.execute(text(
            "INSERT INTO items (id, name, image, item_type, item_rarity, resource_subcategory, is_food, price, "
            "blueprint_recipe_id) VALUES (20, 'Рецепт: Меч', 'scroll.png', 'recipe', 'common', NULL, 0, 50, 5)"))
        await shop_db.execute(text("INSERT INTO npc_shop_items (npc_id, item_id, buy_price, sell_price, stock, "
                                   "is_active, restock_target, origin) VALUES (:n, 20, 50, 20, NULL, 1, 0, 'admin')"),
                              {"n": NPC_REGION})
        await shop_db.commit()
        by_item = {r["item_id"]: r for r in await crud.get_npc_shop_items_player(shop_db, NPC_REGION)}
        assert (by_item[20]["recipe_result_image"], by_item[20]["recipe_result_name"]) == ("sword.png", "Меч")
        assert (by_item[7]["recipe_result_image"], by_item[7]["recipe_result_name"]) == (None, None)


# ═══════════════════════════════════════════════════════════════════════════
# Quest reward
# ═══════════════════════════════════════════════════════════════════════════

Q_CHAR, Q_USER, Q_ID, Q_NPC = 100, 5, 42, 9


@pytest_asyncio.fixture()
async def quest_db(tmp_path):
    econ_core.invalidate_settings_cache()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'quest.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    async with engine.begin() as conn:
        for m in (models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest, models.CharacterQuestProgress,
                  models.QuestPrerequisite, models.QuestRewardOption,
           # FEAT-220: stages / stage path; dialogue options are scanned for quest references
           models.QuestStage, models.CharacterQuestStage, models.DialogueTree, models.DialogueNode, models.DialogueOption):  # FEAT-219
            await conn.run_sync(m.__table__.create)
        await conn.execute(text(
            "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
            "currency_balance BIGINT NOT NULL DEFAULT 0, current_location_id INTEGER, "
            "is_npc INTEGER NOT NULL DEFAULT 0)"))
        await conn.execute(text("CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, "
                                "passive_experience INTEGER NOT NULL DEFAULT 0, "
                                "active_experience INTEGER NOT NULL DEFAULT 0)"))
        for ddl in cc.SQLITE_DDL:
            await conn.execute(text(ddl))
        for sql, params in cc.SEED_SQL:
            if "INTO characters" not in sql:
                await conn.execute(text(sql), params)
        await conn.execute(text("INSERT INTO characters (id, user_id, currency_balance, current_location_id) "
                                "VALUES (:c, :u, 250, 1000)"), {"c": Q_CHAR, "u": Q_USER})
        await conn.execute(text("INSERT INTO characters (id, current_location_id, is_npc) VALUES (:n, 1001, 1)"),
                           {"n": Q_NPC})
        await conn.execute(text("INSERT INTO character_attributes VALUES (:c, 1000, 0)"), {"c": Q_CHAR})

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        await _back_existing_gold(s)
        s.add_all([
            models.Quest(id=Q_ID, npc_id=Q_NPC, title="Гонец", description="", quest_type="standard", min_level=1,
                         reward_currency=60, reward_exp=10, reward_items=None, is_active=True),
            models.QuestObjective(id=1, quest_id=Q_ID, description="Поговорить", objective_type="talk_npc",
                                  target_id=Q_NPC, target_count=1, sort_order=0),
            models.CharacterQuest(id=1, character_id=Q_CHAR, quest_id=Q_ID, status="active"),
            models.CharacterQuestProgress(id=1, character_quest_id=1, objective_id=1, current_count=1,
                                          is_completed=True),
        ])
        await s.commit()
        yield s
    await engine.dispose()
    econ_core.invalidate_settings_cache()


@contextlib.contextmanager
def _quest_patches():
    # Patched once per test: patch.object stacks entered from concurrent coroutines unwind
    # out of order and leave the module attributes mocked for the rest of the session.
    factory, _client = _http_factory()
    with patch.object(crud.httpx, "AsyncClient", factory), patch.object(main.httpx, "AsyncClient", factory), \
            patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)), \
            patch.object(main, "_track_cumulative_stats", AsyncMock(return_value=None)), \
            patch.object(crud, "get_character_xp_multiplier", AsyncMock(return_value=None)):
        yield


async def _call_complete_quest(s, uid=Q_USER):
    return await main.complete_quest(quest_id=Q_ID, body=schemas.QuestCompleteRequest(character_id=Q_CHAR),
                                     request=MagicMock(), session=s, current_user=_user(uid))


async def _complete_quest(s, uid=Q_USER):
    with _quest_patches():
        return await _call_complete_quest(s, uid)


async def _xp(s):
    return await _one(s, "SELECT passive_experience FROM character_attributes WHERE character_id = :c", c=Q_CHAR)


class TestQuestReward:

    async def test_reward_comes_from_the_quest_givers_region_with_tax(self, quest_db):
        out = await _complete_quest(quest_db)
        assert out["new_balance"] == 310
        # quest giver stands in location 1001 (region 20); the player is in 1000 (region 10)
        assert await _account(quest_db, "region_treasury", 20) == -60
        assert await _account(quest_db, "region_treasury", 10) is None
        assert await _one(quest_db, "SELECT COUNT(*) FROM econ_postings WHERE leg_type = 'tax'") == 0
        assert await _world_sum(quest_db) == 0

    async def test_lost_status_race_is_caught_by_the_key_and_pays_nothing_twice(self, quest_db):
        """Both requests see the quest active (as if read concurrently): the second one gets past
        the conditional completion, but the idempotency key refuses the payment and its XP."""
        await _complete_quest(quest_db)
        with patch.object(crud, "check_quest_completable",
                          AsyncMock(return_value={"all_completed": True, "character_quest_id": 1})), \
                patch.object(crud, "complete_quest_record", AsyncMock(return_value=True)):
            with pytest.raises(HTTPException) as exc:
                await _complete_quest(quest_db)
        assert exc.value.status_code == 409
        assert await _balance(quest_db, Q_CHAR) == 310
        assert await _xp(quest_db) == 1010
        assert await _ops(quest_db, "quest_reward") == 1
        assert await _world_sum(quest_db) == 0

    async def test_two_concurrent_completions_on_separate_connections_pay_once(self, quest_db):
        """Two completions started together, each on its own connection: exactly one is paid
        (the loser is refused by the conditional completion or by the database lock)."""
        a = AsyncSession(bind=quest_db.bind, expire_on_commit=False)
        b = AsyncSession(bind=quest_db.bind, expire_on_commit=False)
        try:
            with _quest_patches():
                results = await asyncio.gather(_call_complete_quest(a), _call_complete_quest(b),
                                               return_exceptions=True)
        finally:
            await a.close()
            await b.close()
        paid = [r for r in results if isinstance(r, dict)]
        assert len(paid) == 1, results
        assert await _balance(quest_db, Q_CHAR) == 310
        assert await _xp(quest_db) == 1010
        assert await _ops(quest_db, "quest_reward") == 1
        assert await _world_sum(quest_db) == 0

    async def test_someone_elses_character_is_403(self, quest_db):
        with pytest.raises(HTTPException) as exc:
            await _complete_quest(quest_db, uid=Q_USER + 1)
        assert exc.value.status_code == 403
        assert await _balance(quest_db, Q_CHAR) == 250
        assert await _one(quest_db, "SELECT status FROM character_quests WHERE id = 1") == "active"

    async def test_quest_giver_without_a_place_falls_back_to_the_player_region(self, quest_db):
        await quest_db.execute(text("UPDATE characters SET current_location_id = NULL WHERE id = :n"), {"n": Q_NPC})
        await quest_db.commit()
        await _complete_quest(quest_db)
        assert await _account(quest_db, "region_treasury", 10) == -60
        assert await _world_sum(quest_db) == 0


# ═══════════════════════════════════════════════════════════════════════════
# Houses (routes through the FEAT-180 TestClient fixture)
# ═══════════════════════════════════════════════════════════════════════════

def _acc(api, kind, ref_id=0):
    rows = api.sql(cc.ACCOUNT_BALANCE_SQL, kind=kind, ref_id=ref_id)
    return rows[0][0] if rows else None


def _ops_sync(api, op_type):
    return api.sql("SELECT COUNT(*) FROM econ_operations WHERE op_type = :t", t=op_type)[0][0]


def _world(api):
    return api.sql(cc.WORLD_SUM_SQL)[0][0]


@pytest.fixture()
def homes(api):
    """test_houses' api with its fixture gold backed by an emission account (world sum 0)."""
    total = api.sql("SELECT SUM(currency_balance) FROM characters")[0][0]
    api.sql("INSERT INTO econ_accounts (kind, ref_id, name, balance, allow_negative) "
            "VALUES ('emission', 0, 'emission', :b, 1)", b=-int(total))
    econ_core.invalidate_settings_cache()
    yield api
    econ_core.invalidate_settings_cache()


def _set_gold(api, cid, gold):
    """Moves gold between the character and the emission account (keeps the world sum at 0)."""
    old = _gold(api, cid)
    api.sql("UPDATE characters SET currency_balance = :g WHERE id = :c", g=gold, c=cid)
    api.sql("UPDATE econ_accounts SET balance = balance - :d WHERE kind = 'emission'", d=gold - old)


class _FailAfterPosting:
    """The posting succeeds, then the request blows up before its commit."""

    def __init__(self, monkeypatch):
        real = econ_ledger.post_operation
        self.calls = 0

        async def _post(*args, **kwargs):
            await real(*args, **kwargs)
            self.calls += 1
            raise RuntimeError("crash between the posting and the commit")

        monkeypatch.setattr(econ_ledger, "post_operation", _post)


def _crash(fn):
    with pytest.raises(RuntimeError, match="crash between"):
        fn()


class TestHousePayments:

    def test_purchase_pays_the_plot_region_and_taxes_its_country(self, homes):
        hid, _ = _house(homes)
        assert _gold(homes, 10) == 700
        assert (_acc(homes, "region_treasury", REGION), _acc(homes, "country_treasury", COUNTRY)) == (270, 30)
        meta = homes.sql("SELECT metadata, region_id FROM econ_operations WHERE op_type = 'house_purchase'")
        assert len(meta) == 1 and f'"house_id": {hid}' in meta[0][0] and meta[0][1] == REGION
        assert _world(homes) == 0

    def test_purchase_crash_before_commit_keeps_gold_and_the_plot_free(self, homes, monkeypatch):
        pid = _plot(homes)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(OWNER).post(f"/plots/{pid}/buy", {"character_id": 10}))
        assert _gold(homes, 10) == 1000
        assert homes.sql("SELECT COUNT(*) FROM houses")[0][0] == 0
        assert homes.sql("SELECT COUNT(*) FROM house_rooms")[0][0] == 0
        assert homes.sql("SELECT COUNT(*) FROM econ_operations")[0][0] == 0
        assert _world(homes) == 0

    def test_purchase_without_gold_leaves_no_house_and_no_operation(self, homes):
        pid = _plot(homes, price=300)
        assert homes.as_(FRIEND).post(f"/plots/{pid}/buy", {"character_id": 20}).status_code == 400
        assert homes.sql("SELECT COUNT(*) FROM houses")[0][0] == 0
        assert _ops_sync(homes, "house_purchase") == 0
        assert _world(homes) == 0

    def test_plot_without_region_pays_the_world_treasury(self, homes):
        homes.sql("INSERT INTO Locations (id, name, district_id, type, recommended_level, quick_travel_marker, "
                  "description, marker_type, sort_order, no_quick_move, is_starting) "
                  "VALUES (300, 'Пустошь', NULL, 'location', 1, 0, '', 'safe', 0, 0, 0)")
        pid = _plot(homes, location_id=300)
        assert homes.sql("SELECT region_id FROM house_plots WHERE id = :p", p=pid)[0][0] is None
        homes.sql("UPDATE characters SET current_location_id = 300 WHERE id = 10")
        assert homes.as_(OWNER).post(f"/plots/{pid}/buy", {"character_id": 10}).status_code == 200
        assert _acc(homes, "world_treasury") == 300
        assert homes.sql("SELECT COUNT(*) FROM econ_postings WHERE leg_type = 'tax'")[0][0] == 0
        assert _world(homes) == 0

    def test_build_crash_keeps_gold_materials_and_the_cell(self, homes, monkeypatch):
        hid = _empty_house(homes, cells=2)
        cost_id = homes.sql("SELECT id FROM house_build_costs WHERE room_type = 'hall' AND level = 1")[0][0]
        homes.sql("INSERT INTO house_build_cost_items (cost_id, item_id, quantity) VALUES (:c, 1, 2)", c=cost_id)
        homes.sql("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (10, 1, 5)")
        gold, cell = _gold(homes, 10), _cell(homes, hid)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(OWNER).post(f"/{hid}/rooms", {**cell, "character_id": 10, "room_type": "hall",
                                                                "name": "Зал"}))
        assert _gold(homes, 10) == gold
        assert homes.sql("SELECT SUM(quantity) FROM character_inventory WHERE character_id = 10")[0][0] == 5
        assert homes.sql("SELECT COUNT(*) FROM house_rooms WHERE house_id = :h", h=hid)[0][0] == 0
        assert _ops_sync(homes, "house_build") == 0
        assert _world(homes) == 0

    def test_build_pays_the_region_with_tax(self, homes):
        hid = _empty_house(homes, cells=2)
        region, country = _acc(homes, "region_treasury", REGION), _acc(homes, "country_treasury", COUNTRY)
        r = homes.as_(OWNER).post(f"/{hid}/rooms", {**_cell(homes, hid), "character_id": 10, "room_type": "hall",
                                                     "name": "Зал"})
        assert r.status_code == 200, r.text
        assert _acc(homes, "region_treasury", REGION) - region == 90
        assert _acc(homes, "country_treasury", COUNTRY) - country == 10
        assert _ops_sync(homes, "house_build") == 1
        assert _world(homes) == 0

    def test_upgrade_crash_keeps_the_room_level(self, homes, monkeypatch):
        hid, rooms = _house(homes)
        gold = _gold(homes, 10)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(OWNER).post(f"/{hid}/rooms/{rooms['bedroom']}/upgrade", {"character_id": 10}))
        row = homes.sql("SELECT level, upgrade_to_level FROM house_rooms WHERE id = :r", r=rooms["bedroom"])[0]
        assert tuple(row) == (1, None)
        assert _gold(homes, 10) == gold
        assert _world(homes) == 0

    def test_layer_and_cell_unlock_crash_buy_nothing(self, homes, monkeypatch):
        pid = homes.as_(ADMIN).post("/admin/plots", _plan_body()).json()["id"]
        hid = homes.as_(OWNER).post(f"/plots/{pid}/buy", {"character_id": 10}).json()["house_id"]
        cells, gold = _cells(homes, hid), _gold(homes, 10)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(OWNER).post(f"/{hid}/layers/floor2/unlock", {"character_id": 10}))
        _crash(lambda: homes.post(f"/{hid}/cells/{cells[('floor1', 2, 0)]['id']}/unlock", {"character_id": 10}))
        assert homes.sql("SELECT COUNT(*) FROM house_layer_unlocks")[0][0] == 0
        assert homes.sql("SELECT COUNT(*) FROM house_cell_unlocks")[0][0] == 0
        assert _gold(homes, 10) == gold
        assert _ops_sync(homes, "house_build") == 0
        assert _world(homes) == 0

    def test_unlocks_post_house_build_operations(self, homes):
        pid = homes.as_(ADMIN).post("/admin/plots", _plan_body()).json()["id"]
        hid = homes.as_(OWNER).post(f"/plots/{pid}/buy", {"character_id": 10}).json()["house_id"]
        cells = _cells(homes, hid)
        assert homes.as_(OWNER).post(f"/{hid}/cells/{cells[('floor1', 2, 0)]['id']}/unlock",
                                     {"character_id": 10}).status_code == 200
        assert homes.post(f"/{hid}/layers/floor2/unlock", {"character_id": 10}).status_code == 200
        assert _ops_sync(homes, "house_build") == 2
        assert _world(homes) == 0

    def test_tax_goes_to_the_region_and_the_country(self, homes):
        hid, _ = _house(homes)
        _owe(homes, hid, 1)
        region = _acc(homes, "region_treasury", REGION)
        assert homes.as_(OWNER).post(f"/{hid}/tax", {"character_id": 10}).status_code == 200
        assert _acc(homes, "region_treasury", REGION) - region == 165 - 16   # floor(165 * 0.1) = 16 to the country
        assert _ops_sync(homes, "house_tax") == 1
        assert _world(homes) == 0

    def test_tax_crash_leaves_the_debt_and_the_gold(self, homes, monkeypatch):
        hid, _ = _house(homes)
        _owe(homes, hid, 2)
        through = homes.sql("SELECT tax_paid_through FROM houses WHERE id = :h", h=hid)[0][0]
        gold = _gold(homes, 10)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(OWNER).post(f"/{hid}/tax", {"character_id": 10}))
        assert homes.sql("SELECT tax_paid_through FROM houses WHERE id = :h", h=hid)[0][0] == through
        assert _gold(homes, 10) == gold
        assert _world(homes) == 0

    def test_someone_elses_character_cannot_pay_or_build(self, homes):
        hid, rooms = _house(homes)
        _owe(homes, hid, 1)
        gold = _gold(homes, 10)
        # STRANGER's user names the OWNER's character
        assert homes.as_(STRANGER).post(f"/{hid}/tax", {"character_id": 10}).status_code == 403
        assert homes.as_(STRANGER).post(f"/{hid}/rooms/{rooms['bedroom']}/upgrade",
                                        {"character_id": 10}).status_code == 403
        assert _gold(homes, 10) == gold
        assert _ops_sync(homes, "house_tax") == 0


class TestHouseResale:

    def _listed(self, homes, price=400):
        hid, _ = _house(homes)
        assert homes.as_(OWNER).put(f"/{hid}/sale", {"character_id": 10, "price": price}).status_code == 200
        return hid

    def test_resale_is_one_operation_without_tax(self, homes):
        hid = self._listed(homes)
        seller, buyer = _gold(homes, 10), _gold(homes, 30)
        assert homes.as_(STRANGER).post(f"/{hid}/buy", {"character_id": 30}).status_code == 200
        assert (_gold(homes, 10), _gold(homes, 30)) == (seller + 400, buyer - 400)
        ops = homes.sql("SELECT id, location_id FROM econ_operations WHERE op_type = 'house_resale'")
        assert len(ops) == 1 and ops[0][1] == TOWN
        legs = homes.sql("SELECT leg_type, amount FROM econ_postings WHERE operation_id = :o", o=ops[0][0])
        assert [tuple(r) for r in legs] == [("main", 400)]
        assert _world(homes) == 0

    def test_buyer_short_of_gold_changes_nothing(self, homes):
        hid = self._listed(homes, price=900)
        _set_gold(homes, 30, 899)
        seller = _gold(homes, 10)
        r = homes.as_(STRANGER).post(f"/{hid}/buy", {"character_id": 30})
        assert r.status_code == 400 and r.json()["detail"] == "Не хватает марок"
        assert homes.sql("SELECT owner_character_id, sale_price FROM houses WHERE id = :h", h=hid)[0] == (10, 900)
        assert (_gold(homes, 10), _gold(homes, 30)) == (seller, 899)
        assert _ops_sync(homes, "house_resale") == 0
        assert _world(homes) == 0

    def test_crash_before_commit_leaves_both_balances_and_the_owner(self, homes, monkeypatch):
        hid = self._listed(homes)
        homes.as_(OWNER).post(f"/{hid}/residents", {"character_id": 10, "resident_character_id": 20})
        seller, buyer = _gold(homes, 10), _gold(homes, 30)
        _FailAfterPosting(monkeypatch)
        _crash(lambda: homes.as_(STRANGER).post(f"/{hid}/buy", {"character_id": 30}))
        assert homes.sql("SELECT owner_character_id FROM houses WHERE id = :h", h=hid)[0][0] == 10
        assert homes.sql("SELECT COUNT(*) FROM house_residents WHERE house_id = :h", h=hid)[0][0] == 1
        assert (_gold(homes, 10), _gold(homes, 30)) == (seller, buyer)
        assert _ops_sync(homes, "house_resale") == 0
        assert _world(homes) == 0

    def test_buying_with_someone_elses_character_is_403(self, homes):
        hid = self._listed(homes)
        buyer = _gold(homes, 30)
        assert homes.as_(FRIEND).post(f"/{hid}/buy", {"character_id": 30}).status_code == 403
        assert _gold(homes, 30) == buyer
        assert homes.sql("SELECT owner_character_id FROM houses WHERE id = :h", h=hid)[0][0] == 10

    def test_a_sold_house_is_not_sold_twice(self, homes):
        hid = self._listed(homes)
        assert homes.as_(STRANGER).post(f"/{hid}/buy", {"character_id": 30}).status_code == 200
        _set_gold(homes, 20, 5000)
        assert homes.as_(FRIEND).post(f"/{hid}/buy", {"character_id": 20}).status_code == 409
        assert _gold(homes, 20) == 5000
        assert _ops_sync(homes, "house_resale") == 1
        assert _world(homes) == 0

    @pytest.mark.parametrize("price", [0, -1, 10**9 + 1, 10**18])
    def test_sale_price_limits(self, homes, price):
        hid, _ = _house(homes)
        assert homes.as_(OWNER).put(f"/{hid}/sale", {"character_id": 10, "price": price}).status_code == 422
        assert homes.sql("SELECT sale_price FROM houses WHERE id = :h", h=hid)[0][0] is None


# ═══════════════════════════════════════════════════════════════════════════
# Region / country deletion
# ═══════════════════════════════════════════════════════════════════════════

@pytest_asyncio.fixture()
async def world_db(tmp_path):
    """ORM world tables (Countries / Regions / Districts / Locations / neighbours) + the ledger.
    country 1: region 10 (district 100, location 1000), region 11 (standalone location 1100);
    country 2: region 20 (location 1001)."""
    econ_core.invalidate_settings_cache()
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'world.db'}", poolclass=NullPool)
    async with engine.begin() as conn:
        for m in (models.Country, models.Region, models.District, models.Location, models.LocationNeighbor):
            await conn.run_sync(m.__table__.create)
        for ddl in cc.SQLITE_DDL:
            await conn.execute(text(ddl))
        await conn.execute(text("INSERT INTO Countries (id, name, description) VALUES (1, 'A', ''), (2, 'B', '')"))
        await conn.execute(text("INSERT INTO Regions (id, name, country_id, description) VALUES "
                                "(10, 'A1', 1, ''), (11, 'A2', 1, ''), (20, 'B1', 2, '')"))
        await conn.execute(text("INSERT INTO Districts (id, name, region_id, description, sort_order) VALUES (100, 'D', 10, '', 0)"))
        loc = ("INSERT INTO Locations (id, name, district_id, region_id, type, recommended_level, "
               "quick_travel_marker, description, marker_type, sort_order, no_quick_move, is_starting) "
               "VALUES (:i, 'L', :d, :r, 'location', 1, 0, '', 'safe', 0, 0, 0)")
        for i, d, r in ((1000, 100, None), (1100, None, 11), (1001, None, 20)):
            await conn.execute(text(loc), {"i": i, "d": d, "r": r})
        await conn.execute(text("INSERT INTO characters (id, name, currency_balance) VALUES (1, 'A', 0)"))
        await conn.execute(text("INSERT INTO econ_settings (id, currency_name, currency_genitive, currency_one, "
                                "currency_few, currency_many, currency_short, country_tax_rate) "
                                "VALUES (1, 'Золото', 'золота', 'золотой', 'золотых', 'золотых', 'зол.', 0.1)"))
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        await econ_ledger.post_operation(
            s, op_type="admin_emission", legs=[econ_core.Leg(econ_core.AccountRef.emission(),
                                                             econ_core.AccountRef.character(1), 1000)],
            source_service="test", comment="seed", apply_tax=False)
        # region 10: +450 (country 1 +50); region 11: -70; region 20: +90 (country 2 +10)
        await crud.charge_character(s, 1, 500, op_type="npc_shop_buy", location_id=1000)
        await crud.pay_character(s, 1, 70, op_type="npc_shop_sell", location_id=1100)
        await crud.charge_character(s, 1, 100, op_type="npc_shop_buy", location_id=1001)
        await s.commit()
        yield s
    await engine.dispose()
    econ_core.invalidate_settings_cache()


async def _active(s, kind, ref_id):
    return await _one(s, "SELECT is_active FROM econ_accounts WHERE kind = :k AND ref_id = :r", k=kind, r=ref_id)


class TestTreasuryClosing:

    async def test_deleting_a_region_moves_its_treasury_to_the_country(self, world_db):
        s = world_db
        assert (await _account(s, "region_treasury", 10), await _account(s, "country_treasury", 1)) == (450, 50)
        await crud.delete_region(s, 10)
        assert await _one(s, "SELECT COUNT(*) FROM Regions WHERE id = 10") == 0
        assert await _account(s, "region_treasury", 10) == 0
        assert await _account(s, "country_treasury", 1) == 500
        assert await _active(s, "region_treasury", 10) == 0
        meta = await _one(s, "SELECT metadata FROM econ_operations WHERE op_type = 'treasury_closed'")
        assert '"region_id": 10' in meta
        assert await _one(s, "SELECT COUNT(*) FROM econ_postings p JOIN econ_operations o ON o.id = p.operation_id "
                             "WHERE o.op_type = 'treasury_closed' AND p.leg_type = 'tax'") == 0
        assert await _world_sum(s) == 0

    async def test_a_negative_region_is_covered_by_its_country(self, world_db):
        s = world_db
        await crud.delete_region(s, 11)
        assert await _account(s, "region_treasury", 11) == 0
        assert await _account(s, "country_treasury", 1) == 50 - 70
        assert await _world_sum(s) == 0

    async def test_deleting_a_country_closes_its_regions_then_itself_into_the_world(self, world_db):
        s = world_db
        await crud.delete_country(s, 1)
        for kind, ref in (("region_treasury", 10), ("region_treasury", 11), ("country_treasury", 1)):
            assert await _account(s, kind, ref) == 0, (kind, ref)
            assert await _active(s, kind, ref) == 0, (kind, ref)
        assert await _account(s, "world_treasury") == 450 - 70 + 50
        assert await _ops(s, "treasury_closed") == 3
        # the other country is untouched
        assert (await _account(s, "region_treasury", 20), await _account(s, "country_treasury", 2)) == (90, 10)
        assert await _active(s, "region_treasury", 20) == 1
        assert await _world_sum(s) == 0

    async def test_a_failed_region_delete_rolls_the_closing_back(self, world_db, monkeypatch):
        s = world_db

        async def _boom(*a, **kw):
            raise RuntimeError("district delete failed")

        monkeypatch.setattr(crud, "delete_district", _boom)
        with pytest.raises(RuntimeError):
            await crud.delete_region(s, 10)
        await s.rollback()
        assert await _account(s, "region_treasury", 10) == 450
        assert await _account(s, "country_treasury", 1) == 50
        assert await _active(s, "region_treasury", 10) == 1
        assert await _ops(s, "treasury_closed") == 0
        assert await _one(s, "SELECT COUNT(*) FROM Regions WHERE id = 10") == 1
        assert await _world_sum(s) == 0

    async def test_a_region_never_paid_into_posts_nothing(self, world_db):
        s = world_db
        await s.execute(text("INSERT INTO Regions (id, name, country_id, description) VALUES (12, 'A3', 1, '')"))
        await s.commit()
        await crud.delete_region(s, 12)
        assert await _ops(s, "treasury_closed") == 0
        assert await _world_sum(s) == 0

    async def _fund_purse(self, s, region_id, amount):
        await econ_ledger.post_operation(
            s, op_type="admin_emission",
            legs=[econ_core.Leg(econ_core.AccountRef.emission(), econ_core.AccountRef.purse(region_id), amount)],
            source_service="test", comment="purse seed", apply_tax=False)
        await s.commit()

    async def test_deleting_a_region_moves_its_population_purse_to_the_country_untaxed(self, world_db):
        """FEAT-182 3.8: purse -> country (no tax leg), then the treasury as before; both deactivated."""
        s = world_db
        await self._fund_purse(s, 10, 1200)
        assert await _account(s, "population_purse", 10) == 1200
        await crud.delete_region(s, 10)
        assert await _account(s, "population_purse", 10) == 0
        assert await _active(s, "population_purse", 10) == 0
        assert await _account(s, "region_treasury", 10) == 0
        assert await _active(s, "region_treasury", 10) == 0
        assert await _account(s, "country_treasury", 1) == 50 + 450 + 1200
        assert await _ops(s, "treasury_closed") == 2
        assert await _one(s, "SELECT COUNT(*) FROM econ_postings p JOIN econ_operations o ON o.id = p.operation_id "
                             "WHERE o.op_type = 'treasury_closed' AND p.leg_type = 'tax'") == 0
        assert await _world_sum(s) == 0

    async def test_an_empty_purse_is_deactivated_without_a_posting(self, world_db):
        s = world_db
        await self._fund_purse(s, 10, 300)
        await econ_ledger.post_operation(
            s, op_type="admin_adjust",
            legs=[econ_core.Leg(econ_core.AccountRef.purse(10), econ_core.AccountRef.adjustment(), 300)],
            source_service="test", comment="drain", apply_tax=False)
        await s.commit()
        await crud.delete_region(s, 10)
        assert await _active(s, "population_purse", 10) == 0
        assert await _ops(s, "treasury_closed") == 1  # the region treasury only
        assert await _world_sum(s) == 0

    async def test_a_failed_region_delete_keeps_the_purse(self, world_db, monkeypatch):
        """FEAT-182: the purse closing is part of the same transaction as the region delete."""
        s = world_db
        await self._fund_purse(s, 10, 800)

        async def _boom(*a, **kw):
            raise RuntimeError("district delete failed")

        monkeypatch.setattr(crud, "delete_district", _boom)
        with pytest.raises(RuntimeError):
            await crud.delete_region(s, 10)
        await s.rollback()
        assert await _account(s, "population_purse", 10) == 800
        assert await _active(s, "population_purse", 10) == 1
        assert await _account(s, "country_treasury", 1) == 50
        assert await _ops(s, "treasury_closed") == 0
        assert await _world_sum(s) == 0

    async def test_a_negative_treasury_and_a_funded_purse_close_in_one_delete(self, world_db):
        """Region 11 owes 70; its purse (500) and the debt both land in country 1, untaxed."""
        s = world_db
        await self._fund_purse(s, 11, 500)
        await crud.delete_region(s, 11)
        assert await _account(s, "population_purse", 11) == 0
        assert await _account(s, "region_treasury", 11) == 0
        assert await _account(s, "country_treasury", 1) == 50 + 500 - 70
        assert await _one(s, "SELECT COUNT(*) FROM econ_postings WHERE leg_type = 'tax'") == 2  # seed buys only
        assert await _world_sum(s) == 0

    async def test_purse_cannot_be_overdrawn_through_the_async_ledger(self, world_db):
        s = world_db
        await self._fund_purse(s, 20, 40)
        with pytest.raises(econ_core.InsufficientFunds):
            await econ_ledger.post_operation(
                s, op_type="region_tick",
                legs=[econ_core.Leg(econ_core.AccountRef.purse(20), econ_core.AccountRef.region(20), 41)],
                source_service="test", region_id=20)
        await s.rollback()
        assert await _account(s, "population_purse", 20) == 40
        assert await _ops(s, "region_tick") == 0
        assert await _world_sum(s) == 0

    async def test_deleting_a_country_sends_region_purses_to_the_world(self, world_db):
        s = world_db
        await self._fund_purse(s, 10, 200)
        await self._fund_purse(s, 11, 30)
        await crud.delete_country(s, 1)
        for ref in (10, 11):
            assert await _account(s, "population_purse", ref) == 0
            assert await _active(s, "population_purse", ref) == 0
        assert await _account(s, "world_treasury") == 450 - 70 + 50 + 200 + 30
        assert await _world_sum(s) == 0

    async def test_unknown_region_is_404_and_moves_nothing(self, world_db):
        with pytest.raises(HTTPException) as exc:
            await crud.delete_region(world_db, 999)
        assert exc.value.status_code == 404
        assert await _ops(world_db, "treasury_closed") == 0
