"""FEAT-272: an unidentified piece of gear is never offered to a merchant or a fence,
and the sell / drop / fence removals ask inventory-service for identified rows only."""

import inspect

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import crud
import main


@pytest.fixture()
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", connect_args={"check_same_thread": False},
                                 poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.execute(text(
            "CREATE TABLE character_inventory (id INTEGER PRIMARY KEY, character_id INTEGER, "
            "item_id INTEGER, quantity INTEGER, is_identified INTEGER)"
        ))
    maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        yield s
    await engine.dispose()


async def _add(s, item_id, qty, identified):
    await s.execute(
        text("INSERT INTO character_inventory (character_id, item_id, quantity, is_identified) "
             "VALUES (1, :i, :q, :d)"),
        {"i": item_id, "q": qty, "d": identified},
    )
    await s.commit()


async def test_bag_counts_identified_and_legacy_rows_only(session):
    await _add(session, 10, 1, 1)
    await _add(session, 10, 1, 0)      # unidentified copy of the same sword
    await _add(session, 11, 1, 0)      # only an unidentified ring
    await _add(session, 12, 3, None)   # legacy NULL = identified
    bag = await crud.get_bag_quantities(session, 1)
    assert bag == {10: 1, 12: 3}


async def test_bag_without_rows_is_empty(session):
    await _add(session, 11, 1, 0)
    assert await crud.get_bag_quantities(session, 1) == {}


@pytest.mark.parametrize("handler", ["sell_to_npc", "sell_to_fence", "drop_loot"])
def test_removals_ask_for_identified_rows_only(handler):
    src = inspect.getsource(getattr(main, handler))
    assert "identified_only=true" in src
