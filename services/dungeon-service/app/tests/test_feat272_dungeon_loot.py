"""FEAT-272: dungeon loot is handed out `as_loot` (rare+ gear arrives unidentified in
inventory-service); what the group bought from a dungeon merchant is not."""

import pytest

import gameplay
import http_clients
from models import DungeonSessionInventory
from dungeon_harness import (  # noqa: F401
    fake_redis, world, build_dungeon, enter_solo,
)


async def _complete(db, d, cors, sid):
    r = await gameplay.move_to_room(db, sid, 10, cors["c1"].id)
    await gameplay.process_battle_callback(db, sid, r.room_event["battle_id"], 1, [], False)
    r = await gameplay.move_to_room(db, sid, 10, cors["c2"].id)
    await gameplay.process_battle_callback(db, sid, r.room_event["battle_id"], 1, [], False)
    await gameplay.interact_with_room(db, sid, 10, "open_chest")


async def _add(db, sid, item_id, qty, source):
    db.add(DungeonSessionInventory(session_id=sid, item_id=item_id, quantity=qty, source_description=source))
    await db.commit()


def test_source_rule():
    assert gameplay._is_loot_source("Сундук: Зал") is True
    assert gameplay._is_loot_source("Событие: Алтарь") is True
    assert gameplay._is_loot_source(None) is True
    assert gameplay._is_loot_source(gameplay.LOOT_RETURN_SOURCE) is True
    assert gameplay._is_loot_source(f"{gameplay.MERCHANT_SOURCE_PREFIX}Лавка") is False
    assert gameplay._is_loot_source(gameplay.MERCHANT_RETURN_SOURCE) is False


async def test_chest_loot_is_distributed_as_loot(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    await _complete(db_session, d, cors, sid)
    await gameplay.distribute_loot(db_session, sid, 10, [{"item_id": 77, "quantity": 2, "to_character_id": 10}])
    assert world.given_as_loot == [(10, 77, 2, True)]


async def test_mixed_rows_split_by_origin(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    await _complete(db_session, d, cors, sid)
    await _add(db_session, sid, 88, 1, "Сундук: Тайник")
    await _add(db_session, sid, 88, 2, f"{gameplay.MERCHANT_SOURCE_PREFIX}Лавка")
    await gameplay.distribute_loot(db_session, sid, 10, [{"item_id": 88, "quantity": 3, "to_character_id": 10}])
    assert sorted(g for g in world.given_as_loot if g[1] == 88) == [(10, 88, 1, True), (10, 88, 2, False)]


async def test_failed_merchant_part_comes_back_as_merchant_goods(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    await _complete(db_session, d, cors, sid)
    await _add(db_session, sid, 89, 2, f"{gameplay.MERCHANT_SOURCE_PREFIX}Лавка")
    world.give_fail_items.add(89)
    out = await gameplay.distribute_loot(db_session, sid, 10, [{"item_id": 89, "quantity": 2, "to_character_id": 10}])
    assert out.success is False
    back = [i for i in out.remaining_inventory if i.item_id == 89]
    assert [(i.quantity, i.source_description) for i in back] == [(2, gameplay.MERCHANT_RETURN_SOURCE)]


async def test_leftovers_to_the_leader_keep_the_origin(db_session, world):
    d, rooms, cors = await build_dungeon(db_session)
    sid = (await enter_solo(db_session, d)).session_id
    await _complete(db_session, d, cors, sid)
    await _add(db_session, sid, 90, 1, f"{gameplay.MERCHANT_SOURCE_PREFIX}Лавка")
    session_obj = await gameplay._get_session(db_session, sid)
    assert await gameplay._deliver_leftovers_to_leader(db_session, session_obj) is True
    got = {(g[1], g[3]) for g in world.given_as_loot}
    assert (77, True) in got and (90, False) in got


@pytest.mark.asyncio
async def test_client_sends_the_flag_only_for_loot(monkeypatch):
    calls = []

    class _Resp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            calls.append(json)
            return _Resp()

    monkeypatch.setattr(http_clients, "_client", lambda: _Client())
    await http_clients.add_item_to_character(1, 2, 3)
    await http_clients.add_item_to_character(1, 2, 3, as_loot=True)
    assert calls == [{"item_id": 2, "quantity": 3}, {"item_id": 2, "quantity": 3, "as_loot": True}]


def test_merchant_purchase_is_tagged():
    """The merchant room writes the prefix the distribution reads."""
    import inspect
    src = inspect.getsource(gameplay._handle_merchant_buy)
    assert "MERCHANT_SOURCE_PREFIX" in src
