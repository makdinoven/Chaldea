"""FEAT-223 task #1 — focused tests of quests from items («записка») and places («находка»): the 4-way admin
source rules, the closed generic accept, reading / taking a note (ledger, refund, retry), the place discovery
predicate / dismiss / arrival hook / notifications, the effective turn-in board and the item-quest anchor.

Runs on the FEAT-219 real-aiosqlite fixture. The full QA set is task #5.
"""

import json
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_anchor  # noqa: E402
import quest_notify  # noqa: E402
import quest_sources  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, LOC_B, MOB, NPC, NPC_B, OTHER_CHAR, OTHER_USER, RING, SWORD, completed, db, event_loop,
    prereq, quest, scalar, user,
)

NOTE, LETTER = HERB, SWORD  # items 31 / 32 of the fixture
BOARD = 70


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


def _payload(**kw):
    data = {"title": "Записка", "objectives": [], "turn_in_mode": "journal"}
    data.update(kw)
    return data


async def _bag(db, item_id, qty=1, char=CHAR):
    await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, :q)"),
                     {"c": char, "i": item_id, "q": qty})
    await db.commit()


async def _item_quest(db, qid=1, items=(NOTE,), *, consume=True, **cols):
    await quest(db, qid, [(qid * 10 + 1, "kill_mob", MOB, 1, False)], npc_id=None, active=False,
                source_type="item", consume_source_item=consume, **cols)
    for item_id in items:
        db.add(models.QuestSourceItem(quest_id=qid, item_id=item_id))
    await db.commit()


async def _place_quest(db, qid=2, location=LOC_A, *, hidden=True, **cols):
    await quest(db, qid, [(qid * 10 + 1, "kill_mob", MOB, 1, False)], npc_id=None, active=False,
                source_type="place", place_location_id=location, discovery_text="У колодца свежие следы",
                discovery_hidden_until_met=hidden, **cols)


async def _board(db):
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_B, name="Доска старосты", is_active=True))
    await db.commit()


async def _take_item(db, item_id, char=CHAR, uid=None):
    return await main.take_item_quest(item_id=item_id, body=schemas.ItemQuestTakeRequest(character_id=char),
                                      session=db, current_user=user(uid) if uid else user())


async def _take_place(db, location_id, quest_id, char=CHAR):
    return await main.take_location_discovery(
        location_id=location_id, quest_id=quest_id, body=schemas.DiscoveryActionRequest(character_id=char),
        session=db, current_user=user())


def _inventory(take=None, give=None):
    take = take or AsyncMock(return_value=False)
    give = give or AsyncMock(return_value=None)
    return take, give, [patch.object(main, "_take_items_from_bag", take), patch.object(main, "_give_item_to_bag", give)]


class _Patched:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        for p in self.patches:
            p.start()

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()


# ═══════════════════════════════════════════════════════════════════════════════ admin (D1 / D2 / D13 / D14)

class TestAdminSources:

    async def test_create_item_quest_links_items_and_forces_other_fields_off(self, db):
        created = await crud.create_quest(db, _payload(
            source_type="item", source_item_ids=[NOTE, LETTER, NOTE], board_id=5, customer_text="X",
            notice_style="seal", consume_source_item=False))
        assert (created.source_type, created.npc_id, created.board_id, created.customer_text,
                created.notice_style, created.consume_source_item) == ("item", None, None, None, None, False)
        view = schemas.QuestRead(**await crud.quest_admin_view(db, created))
        assert [(i.item_id, i.name, i.exists, i.has_read_text) for i in view.source_items] == [
            (NOTE, "Трава", True, False), (LETTER, "Меч", True, False)]
        assert crud.WARN_ITEM_NO_TEXT.format(item="Трава") in view.warnings
        listed = await crud.quest_admin_list_view(db, await crud.get_quests_admin(db, item_id=LETTER))
        assert [(q["id"], q["source_items_count"]) for q in listed] == [(created.id, 2)]

    @pytest.mark.parametrize("payload, message", [
        (dict(source_type="item"), crud.MSG_SOURCE_ITEMS_REQUIRED),
        (dict(source_type="item", source_item_ids=[999]), crud.MSG_SOURCE_ITEM_NOT_FOUND.format(item_id=999)),
        (dict(source_type="place", discovery_text="Следы"), crud.MSG_SOURCE_PLACE_REQUIRED),
        (dict(source_type="place", place_location_id=999, discovery_text="Следы"), crud.MSG_SOURCE_PLACE_NOT_FOUND),
        (dict(source_type="place", place_location_id=LOC_A), crud.MSG_DISCOVERY_TEXT_REQUIRED),
        (dict(source_type="item", source_item_ids=[NOTE], turn_in_mode="npc"), crud.MSG_TURN_IN_BOARD_NEEDS_NPC),
        (dict(source_type="item", source_item_ids=[NOTE], turn_in_mode="board"), crud.MSG_TURN_IN_BOARD_REQUIRED),
        (dict(source_type="item", source_item_ids=[NOTE], turn_in_mode="board", turn_in_board_id=999),
         crud.MSG_TURN_IN_BOARD_NOT_FOUND),
        (dict(source_type="place", place_location_id=LOC_A, discovery_text="Следы", objectives=[
            {"description": "Письмо", "objective_type": "deliver", "target_id": NOTE}]), crud.MSG_DELIVER_NEEDS_TARGET),
        (dict(npc_id=NPC, turn_in_mode="board"), crud.MSG_TURN_IN_BOARD_REQUIRED),
    ])
    async def test_create_cross_validation(self, db, payload, message):
        await _board(db)
        assert await _refused(crud.create_quest(db, _payload(**payload))) == (400, message)

    async def test_one_item_opens_one_quest(self, db):
        await _item_quest(db, 1, (NOTE,))
        status, detail = await _refused(crud.create_quest(db, _payload(source_type="item", source_item_ids=[NOTE])))
        assert status == 400 and detail == crud.MSG_SOURCE_ITEM_TAKEN.format(item="Трава", quest="Квест 1")
        # the quest itself may keep / re-send its own item
        updated = await crud.update_quest(db, 1, {"source_item_ids": [NOTE, RING]})
        assert (await crud.source_item_links(db, [updated.id]))[1] == [NOTE, RING]

    async def test_source_switch_clears_the_old_source(self, db):
        await _board(db)
        await _item_quest(db, 1, (NOTE,))
        moved = await crud.update_quest(db, 1, {"source_type": "place", "place_location_id": LOC_A,
                                                "discovery_text": "Следы", "discovery_hidden_until_met": False})
        assert (moved.source_type, moved.place_location_id, moved.discovery_hidden_until_met) == ("place", LOC_A, False)
        assert await crud.source_item_links(db, [1]) == {}
        back = await crud.update_quest(db, 1, {"source_type": "npc", "npc_id": NPC})
        assert (back.npc_id, back.place_location_id, back.discovery_text, back.discovery_hidden_until_met) == \
            (NPC, None, None, True)
        # an NPC quest may now be turned in at a board, with the board named
        board_mode = await crud.update_quest(db, 1, {"turn_in_mode": "board", "turn_in_board_id": BOARD})
        assert (board_mode.turn_in_mode, board_mode.turn_in_board_id) == ("board", BOARD)
        journal = await crud.update_quest(db, 1, {"turn_in_mode": "journal"})
        assert journal.turn_in_board_id is None  # stored only with mode 'board'
        assert await _refused(crud.update_quest(db, 1, {"source_type": "item"})) == \
            (400, crud.MSG_SOURCE_ITEMS_REQUIRED)

    async def test_source_none_filter_and_warnings(self, db):
        await _item_quest(db, 1, ())
        await _place_quest(db, 2, location=None)
        await _item_quest(db, 3, (NOTE,))
        assert [q.id for q in await crud.get_quests_admin(db, source="none")] == [1, 2]
        warnings = await crud.quest_admin_warnings(db, await crud.get_quests_admin(db), {2: [3]})
        assert crud.WARN_ITEMS_NONE in warnings[1]
        assert crud.WARN_PLACE_DELETED in warnings[2] and crud.WARN_HIDDEN_PLACE_IN_CHAIN in warnings[2]
        assert [q.id for q in await crud.get_quests_admin(db, source="place")] == [2]


# ═══════════════════════════════════════════════════════════════════════════════ generic accept closed (D5)

class TestGenericAcceptClosed:

    @pytest.mark.parametrize("board_id", [None, BOARD])
    async def test_item_and_place_quests_refuse_the_generic_accept(self, db, board_id):
        await _item_quest(db, 1)
        await _place_quest(db, 2)
        for qid, message in ((1, main.MSG_TAKE_BY_ITEM), (2, main.MSG_TAKE_BY_PLACE)):
            refused = await _refused(main.accept_quest(
                quest_id=qid, body=schemas.QuestAcceptRequest(character_id=CHAR, board_id=board_id), session=db,
                current_user=user()))
            assert refused == (409, message)
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_npc_quest_accept_unchanged(self, db):
        await quest(db, 5, [(51, "kill_mob", MOB, 1, False)], active=False)
        result = await main.accept_quest(quest_id=5, body=schemas.QuestAcceptRequest(character_id=CHAR),
                                         session=db, current_user=user())
        assert result["detail"] == "Квест принят" and result["party"] is None


# ═══════════════════════════════════════════════════════════════════════════════ reading (D4)

class TestReadItem:

    async def test_not_in_bag_is_404_for_linked_and_unlinked(self, db):
        await _item_quest(db, 1, (NOTE,))
        for item_id in (NOTE, RING):
            assert await _refused(main.read_quest_item(item_id=item_id, character_id=CHAR, session=db,
                                                       current_user=user())) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)

    async def test_read_pages_card_and_fallbacks(self, db):
        await _item_quest(db, 1, (NOTE,))
        await db.execute(text("UPDATE items SET read_pages = :p WHERE id = :i"), {"i": NOTE, "p": json.dumps(
            [{"title": "Глава I", "text": "Если ты читаешь это…"}, {"title": None, "text": "  "}, "мусор",
             {"title": "  ", "text": "Конец"}])})
        await db.execute(text("UPDATE items SET description = 'Простое кольцо' WHERE id = :i"), {"i": RING})
        await db.commit()
        await _bag(db, NOTE)
        await _bag(db, RING)
        await _bag(db, LETTER)
        with _Patched(_inventory()[2]):
            note = await main.read_quest_item(item_id=NOTE, character_id=CHAR, session=db, current_user=user())
            ring = await main.read_quest_item(item_id=RING, character_id=CHAR, session=db, current_user=user())
            letter = await main.read_quest_item(item_id=LETTER, character_id=CHAR, session=db, current_user=user())
        assert (note["pages"], note["text_is_description"], note["consume_item"]) == (
            [{"title": "Глава I", "text": "Если ты читаешь это…"}, {"title": None, "text": "Конец"}], False, True)
        assert note["active_riddles"] == []
        assert (note["quest"]["id"], note["quest"]["source_type"], note["quest"]["player_status"]) == \
            (1, "item", "available")
        assert note["bag_hint"] == quest_sources.MSG_ITEM_CONSUMED_HINT
        assert (ring["pages"], ring["text_is_description"], ring["quest"], ring["consume_item"]) == \
            ([{"title": None, "text": "Простое кольцо"}], True, None, False)
        assert (letter["pages"], letter["text_is_description"]) == (
            [{"title": None, "text": quest_sources.MSG_ITEM_TEXT_EMPTY}], False)

    async def test_stranger_cannot_read(self, db):
        await _bag(db, NOTE)
        status, _detail = await _refused(main.read_quest_item(item_id=NOTE, character_id=CHAR, session=db,
                                                              current_user=user(OTHER_USER)))
        assert status == 403

    async def test_readable_item_ids(self, db):
        await _item_quest(db, 1, (NOTE,))
        await _item_quest(db, 3, (LETTER,), is_active=False)
        await _bag(db, NOTE)
        await _bag(db, LETTER)
        with _Patched(_inventory()[2]):
            result = await main.get_readable_items(character_id=CHAR, session=db, current_user=user())
        assert result == {"item_ids": [NOTE]}


# ═══════════════════════════════════════════════════════════════════════════════ taking a note (D6 / D7)

class TestTakeItemQuest:

    async def test_consuming_take_writes_ledger_row_source_and_anchor(self, db):
        await _item_quest(db, 1, (NOTE,))
        await _bag(db, NOTE)
        take, give, patches = _inventory()
        with _Patched(patches):
            result = await _take_item(db, NOTE)
        key = take.await_args.args[2]
        assert key.startswith("quest_item_take:") and take.await_args.args[3] == [{"item_id": NOTE, "quantity": 1}]
        give.assert_not_awaited()
        row = (await db.execute(text("SELECT status, character_quest_id FROM quest_item_takes"))).first()
        assert tuple(row) == ("accepted", result["character_quest_id"])
        cq = (await db.execute(text("SELECT source_item_id, anchor_location_id FROM character_quests WHERE id = :i"),
                               {"i": result["character_quest_id"]})).first()
        assert tuple(cq) == (NOTE, LOC_A)  # D15: the journal anchor is fixed at accept

    async def test_non_consuming_take_touches_no_item(self, db):
        await _item_quest(db, 1, (NOTE,), consume=False)
        await _bag(db, NOTE)
        take, give, patches = _inventory()
        with _Patched(patches):
            await _take_item(db, NOTE)
        take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM quest_item_takes") == 0

    async def test_no_quest_no_bag_and_preflight_refusals_never_take(self, db):
        await _item_quest(db, 1, (NOTE,), min_level=99)
        take, _give, patches = _inventory()
        with _Patched(patches):
            # the bag is checked first: not held -> «not in the bag» whether the item opens a quest or not
            assert await _refused(_take_item(db, RING)) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)
            assert await _refused(_take_item(db, NOTE)) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)
            await _bag(db, RING)
            assert await _refused(_take_item(db, RING)) == (404, quest_sources.MSG_ITEM_NO_QUEST)
            await _bag(db, NOTE)
            status, _detail = await _refused(_take_item(db, NOTE))
        assert status == 403  # «Нужно: уровень 99»
        take.assert_not_awaited()

    async def test_failed_accept_after_take_gives_the_note_back(self, db):
        await _item_quest(db, 1, (NOTE,))
        await _bag(db, NOTE)
        take, give, patches = _inventory()
        boom = AsyncMock(side_effect=HTTPException(status_code=400, detail="Квест уже принят"))
        with _Patched(patches + [patch.object(crud, "accept_quest", boom)]):
            assert await _refused(_take_item(db, NOTE)) == (400, "Квест уже принят")
        op_key = await scalar(db, "SELECT op_key FROM quest_item_takes")
        give.assert_awaited_once_with(CHAR, NOTE, 1, f"quest_item_refund:{op_key}")
        assert await scalar(db, "SELECT status FROM quest_item_takes") == "refunded"

    async def test_refund_failure_is_retried_exactly_with_the_same_key(self, db):
        await _item_quest(db, 1, (NOTE,))
        await _bag(db, NOTE)
        take, give, patches = _inventory(give=AsyncMock(side_effect=RuntimeError("HTTP 503")))
        boom = AsyncMock(side_effect=HTTPException(status_code=400, detail="Квест уже принят"))
        with _Patched(patches + [patch.object(crud, "accept_quest", boom)]):
            await _refused(_take_item(db, NOTE))
        assert await scalar(db, "SELECT status FROM quest_item_takes") == "refund_failed"
        ok_give = AsyncMock(return_value=None)
        settled = await quest_sources.retry_item_refunds(db, CHAR, take, ok_give)
        op_key = await scalar(db, "SELECT op_key FROM quest_item_takes")
        assert settled == 1
        ok_give.assert_awaited_once_with(CHAR, NOTE, 1, f"quest_item_refund:{op_key}")
        assert await scalar(db, "SELECT status FROM quest_item_takes") == "refunded"

    async def test_shortage_marks_not_taken(self, db):
        await _item_quest(db, 1, (NOTE,))
        await _bag(db, NOTE)
        take = AsyncMock(side_effect=HTTPException(status_code=400, detail="Не хватает предметов: Трава (0 из 1)"))
        _t, give, patches = _inventory(take=take)
        with _Patched(patches):
            assert (await _refused(_take_item(db, NOTE)))[0] == 400
        give.assert_not_awaited()
        assert await scalar(db, "SELECT status FROM quest_item_takes") == "not_taken"
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_stale_taking_is_reconciled(self, db):
        await _item_quest(db, 1, (NOTE,))
        old = "2026-01-01 00:00:00"
        await db.execute(text(
            "INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, created_at) VALUES "
            "('a-key', :c, 1, :i, 'taking', :t), ('b-key', :c, 1, :i, 'taking', :t)"),
            {"c": CHAR, "i": NOTE, "t": old})
        await db.execute(text(  # 'b' did reach the accept
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, source_item_id) "
            "VALUES (77, :c, 1, 'active', '2026-01-01 00:00:05', :i)"), {"c": CHAR, "i": NOTE})
        await db.commit()
        # one accept settles ONE ledger row (the earliest unowned since it): 'a' -> accepted 77; 'b' has no accept
        # of its own -> re-taken with its key (replayed) and given back — never two notes for one quest row
        take, give = AsyncMock(return_value=True), AsyncMock(return_value=None)
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 2
        rows = (await db.execute(text("SELECT op_key, status, character_quest_id FROM quest_item_takes "
                                      "ORDER BY op_key"))).fetchall()
        assert [tuple(r) for r in rows] == [("a-key", "accepted", 77), ("b-key", "refunded", None)]
        give.assert_awaited_once_with(CHAR, NOTE, 1, "quest_item_refund:b-key")
        give.reset_mock()
        # without a quest row: re-take with the same key (replayed) and give back
        await db.execute(text("DELETE FROM character_quests"))
        await db.execute(text("INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, "
                              "created_at) VALUES ('c-key', :c, 1, :i, 'taking', :t)"), {"c": CHAR, "i": NOTE, "t": old})
        await db.commit()
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 1
        assert take.await_args.args[2] == "quest_item_take:c-key"
        give.assert_awaited_once_with(CHAR, NOTE, 1, "quest_item_refund:c-key")


# ═══════════════════════════════════════════════════════════════════════════════ places (D9 – D12)

class TestPlaceDiscoveries:

    async def test_listed_only_here_and_hidden_until_met(self, db):
        await _place_quest(db, 2, hidden=True)
        await _place_quest(db, 3, hidden=True, min_level=99)       # hidden: requirement not met
        await _place_quest(db, 4, hidden=False, min_level=99)      # shown locked
        await _place_quest(db, 5, location=LOC_B)                  # elsewhere
        view = await quest_sources.get_discoveries(db, CHAR, LOC_A)
        cards = {d["quest"]["id"]: d for d in view["discoveries"]}
        assert sorted(cards) == [2, 4]
        assert cards[2]["discovery_text"] == "У колодца свежие следы" and cards[2]["quest"]["source_type"] == "place"
        assert cards[4]["quest"]["locked_reason"]
        assert (await quest_sources.get_discoveries(db, CHAR, LOC_B))["discoveries"] == []  # not standing there
        assert await _refused(quest_sources.get_discoveries(db, CHAR, 999)) == (404, quest_sources.MSG_LOCATION_NOT_FOUND)
        # the silent claim: the takeable one listed has its push used up
        assert await scalar(db, "SELECT quest_id FROM character_quest_discoveries WHERE notified_at IS NOT NULL") == 2

    async def test_take_dismiss_and_arrival(self, db):
        await _place_quest(db, 2)
        await _place_quest(db, 3, hidden=True, min_level=99)
        assert await _refused(_take_place(db, LOC_A, 3)) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)  # hidden
        assert await _refused(_take_place(db, LOC_B, 2)) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)
        dismissed = await main.dismiss_location_discovery(
            location_id=LOC_A, quest_id=2, body=schemas.DiscoveryActionRequest(character_id=CHAR), session=db,
            current_user=user())
        assert dismissed == {"detail": quest_sources.MSG_DISMISSED}
        assert (await quest_sources.get_discoveries(db, CHAR, LOC_A))["discoveries"] == []
        # an arrival clears «Пройти мимо» and reports the arrival for the push
        arrivals: list = []
        await crud.process_quest_event_batch(
            db, None, [{"character_id": CHAR, "event_type": "visit_location", "target_id": LOC_A}], [], arrivals)
        assert arrivals == [(CHAR, LOC_A)]
        assert [d["quest"]["id"] for d in (await quest_sources.get_discoveries(db, CHAR, LOC_A))["discoveries"]] == [2]
        result = await _take_place(db, LOC_A, 2)
        assert result["detail"] == "Квест принят"
        assert (await quest_sources.get_discoveries(db, CHAR, LOC_A))["discoveries"] == []  # taken: block gone
        assert await _refused(main.dismiss_location_discovery(
            location_id=LOC_B, quest_id=2, body=schemas.DiscoveryActionRequest(character_id=CHAR), session=db,
            current_user=user())) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)

    async def test_arrival_push_once_per_quest(self, db):
        await _place_quest(db, 2)
        first = await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)])
        assert [(m["kind"], m["extra"], m["quest_id"]) for m in first] == [("discovered", {"location_id": LOC_A}, 2)]
        assert first[0]["message"] == quest_notify.MSG_DISCOVERED.format(location="Застава")
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)]) == []
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_B)]) == []

    async def test_unlock_push_keeps_secrets(self, db):
        await quest(db, 1, [], active=False)
        await _place_quest(db, 2, location=LOC_B)    # elsewhere: nothing at all
        await _item_quest(db, 3, (NOTE,))            # item quests are never announced
        await _place_quest(db, 4, location=LOC_A)    # here: the discovery push instead of «Доступно…»
        for qid in (2, 3, 4):
            await prereq(db, qid, 1)
        await completed(db, 90, 1)
        messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [(m["kind"], m["quest_id"]) for m in messages] == [("discovered", 4)]


# ═══════════════════════════════════════════════════════════════════════════════ turn-in board + anchor

class TestTurnInBoardAndAnchor:

    async def test_item_quest_turned_in_at_a_named_board(self, db):
        await _board(db)
        await _item_quest(db, 1, (NOTE,), turn_in_mode="board", turn_in_board_id=BOARD)
        quest_ = await crud.get_quest_by_id(db, 1)
        turn_in = await crud.resolve_turn_in(db, quest_)
        assert (turn_in["mode"], turn_in["board_id"], turn_in["location_id"]) == ("board", BOARD, LOC_B)
        assert await quest_anchor.anchor_location(db, quest_anchor.anchor_ref(quest_)) == LOC_B
        await crud.delete_board(db, BOARD)
        assert await scalar(db, "SELECT turn_in_board_id FROM quests WHERE id = 1") is None

    async def test_anchor_of_every_source(self, db):
        await _place_quest(db, 2, location=LOC_B)
        await _item_quest(db, 1, (NOTE,), turn_in_mode="npc", turn_in_npc_id=NPC_B)
        place = await crud.get_quest_by_id(db, 2)
        item = await crud.get_quest_by_id(db, 1)
        assert await quest_anchor.anchor_location(db, quest_anchor.anchor_ref(place)) == LOC_B
        assert await quest_anchor.anchor_location(db, quest_anchor.anchor_ref(item)) == LOC_B  # NPC_B's location
        item.turn_in_mode, item.turn_in_npc_id = "journal", None
        assert await quest_anchor.anchor_location(
            db, quest_anchor.anchor_ref(item, row_anchor_location_id=LOC_A)) == LOC_A
        assert await main._quest_reward_location(db, place) == LOC_B
