"""FEAT-223 task #5 (QA) — quests from items («записка») and places («находка»): what
`test_quest_sources_routes.py` (task #1) does not cover yet.

* generic accept closed over HTTP (item / place, with and without `board_id`, an existing board too);
* item take: foreign character, unlinked / inactive / non-item links answer one 404, consume true / false
  (a non-consumed note does not reopen the quest), every failure path of the D7 ledger (any exception after
  the take -> refunded exactly once, 502 -> stays `taking`, stale rows: shortage / unknown / fresh / another
  character, the retry through the journal route), party item quest (leader once, non-leader refused with the
  note untouched), busy checks (take refused, read / dismiss allowed);
* place: «not here» / hidden / unknown / wrong-location / item quest -> one identical 404 (HTTP body), a hidden
  discovery never leaks (GET, unlock push, arrival push, `client/details` contract), a visible locked one is
  listed locked and never pushed, «Пройти мимо» until the next arrival in THAT location, the push once ever,
  party place quests;
* the D15 anchor (place / item NPC / item board / item journal fixed at accept / party leader's location,
  reward treasury), the D13 turn-in board for NPC / item / place quests (place check, wrong board, switched-off
  board -> journal, ready push names the board);
* admin validation over HTTP (≤ 20 items, duplicates, `discovery_text` bounds, source switches clearing the old
  source, turn-in board rules, negative ids);
* journal / history / failed source fields over HTTP (response models);
* regression: the NPC quest list golden of FEAT-222 QA with item / place quests around, board lists, board
  accept / complete unchanged;
* security: SQL-injection / XSS strings verbatim, negative / huge ids, unauthenticated / stranger access.

Runs on the FEAT-219 real-aiosqlite fixture; inventory-service is mocked (`_take_items_from_bag` /
`_give_item_to_bag`).
"""

import inspect
import json
import os
import sys
from contextlib import ExitStack
from unittest.mock import AsyncMock, MagicMock, patch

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
    CHAR, HERB, LOC_A, LOC_B, MOB, NPC, NPC_B, OTHER_CHAR, OTHER_USER, REGION_A, REGION_B, RING, SWORD, USER,
    Network, completed, db, event_loop, prereq, quest, route_patches, scalar, user,
)
from test_quest_boards_qa import NPC_LIST_GOLDEN, _api, _normalised, _npc_scenario, _who  # noqa: E402

NOTE, LETTER = HERB, SWORD
BOARD, BOARD_OFF, BOARD_FAR = 70, 71, 73
HUGE_ID = 10 ** 12
SQLI = "'; DROP TABLE quests; --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"
PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")
ADMIN = _who(1, "admin", ["locations:read", "locations:update"])


# ═══════════════════════════════════════════════════════════════════════════════ helpers

async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _bag(db, item_id, qty=1, char=CHAR):
    await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, :q)"),
                     {"c": char, "i": item_id, "q": qty})
    await db.commit()


async def _item_quest(db, qid=1, items=(NOTE,), *, consume=True, objectives=None, **cols):
    await quest(db, qid, objectives if objectives is not None else [(qid * 10 + 1, "kill_mob", MOB, 1, False)],
                npc_id=None, active=False, source_type="item", consume_source_item=consume, **cols)
    for item_id in items:
        db.add(models.QuestSourceItem(quest_id=qid, item_id=item_id))
    await db.commit()


async def _place_quest(db, qid=2, location=LOC_A, *, hidden=True, objectives=None, **cols):
    await quest(db, qid, objectives if objectives is not None else [(qid * 10 + 1, "kill_mob", MOB, 1, False)],
                npc_id=None, active=False, source_type="place", place_location_id=location,
                discovery_text=cols.pop("discovery_text", "У колодца свежие следы"),
                discovery_hidden_until_met=hidden, **cols)


async def _boards(db):
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create, checkfirst=True)
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True))
    db.add(models.QuestBoard(id=BOARD_OFF, location_id=LOC_A, name="Старая доска", is_active=False))
    db.add(models.QuestBoard(id=BOARD_FAR, location_id=LOC_B, name="Дальняя доска", is_active=True))
    await db.commit()


async def _party(db, leader=CHAR, *members):
    pid = (await db.execute(text("INSERT INTO parties (name, leader_character_id) VALUES ('Отряд', :l)"),
                            {"l": leader})).lastrowid
    for i, cid in enumerate((leader,) + members):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (:p, :c, :lead, 'accepted')"), {"p": pid, "c": cid, "lead": int(i == 0)})
    await db.commit()
    return pid


async def _move(db, char, location):
    await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": location, "c": char})
    await db.commit()


async def _arrive(db, char, location):
    arrivals: list = []
    await crud.process_quest_event_batch(
        db, None, [{"character_id": char, "event_type": "visit_location", "target_id": location}], [], arrivals)
    return arrivals


class _Inv:
    """inventory-service stand-in for the note take / give-back (+ the usual after-accept side calls)."""

    def __init__(self, take=None, give=None, locked=None):
        self.take = take or AsyncMock(return_value=False)
        self.give = give or AsyncMock(return_value=None)
        self.locked = locked
        self.stack = ExitStack()

    def __enter__(self):
        self.stack.enter_context(patch.object(main, "_take_items_from_bag", self.take))
        self.stack.enter_context(patch.object(main, "_give_item_to_bag", self.give))
        self.stack.enter_context(patch.object(quest_notify, "notify_party_accepted", AsyncMock(return_value=None)))
        if self.locked is not None:
            self.stack.enter_context(patch.object(main, "check_not_activity_locked", self.locked))
            # FEAT-248: the discovery take goes through the prison-aware lock check
            self.stack.enter_context(patch.object(main, "check_not_locked_for_quest", self.locked))
        return self

    def __exit__(self, *exc):
        self.stack.close()


async def _take_item(db, item_id, char=CHAR, uid=USER):
    return await main.take_item_quest(item_id=item_id, body=schemas.ItemQuestTakeRequest(character_id=char),
                                      session=db, current_user=user(uid))


async def _take_place(db, location_id, quest_id, char=CHAR, uid=USER):
    return await main.take_location_discovery(
        location_id=location_id, quest_id=quest_id, body=schemas.DiscoveryActionRequest(character_id=char),
        session=db, current_user=user(uid))


async def _dismiss(db, location_id, quest_id, char=CHAR, uid=USER):
    return await main.dismiss_location_discovery(
        location_id=location_id, quest_id=quest_id, body=schemas.DiscoveryActionRequest(character_id=char),
        session=db, current_user=user(uid))


async def _ledger(db):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT op_key, status, character_quest_id FROM quest_item_takes ORDER BY id"))).fetchall()]


async def _listed(db, char=CHAR, location=LOC_A):
    return [d["quest"]["id"] for d in (await quest_sources.get_discoveries(db, char, location))["discoveries"]]


async def _complete(db, qid, *, board_id=None, npc_id=None):
    patches = route_patches(Network())
    for p in patches:
        p.start()
    try:
        return await main.complete_quest(
            quest_id=qid, body=schemas.QuestCompleteRequest(character_id=CHAR, board_id=board_id, npc_id=npc_id),
            request=MagicMock(), session=db, current_user=user())
    finally:
        for p in reversed(patches):
            p.stop()


def _locked():
    return AsyncMock(side_effect=HTTPException(status_code=409, detail="Персонаж в подземелье"))


# ═══════════════════════════════════════════════════════════════════════════════ generic accept closed (D5)

class TestGenericAcceptClosedHttp:

    @pytest.mark.parametrize("board_id", [None, BOARD, BOARD_FAR, HUGE_ID])
    async def test_item_and_place_refused_over_http(self, db, board_id):
        await _boards(db)
        await _item_quest(db, 1)
        await _place_quest(db, 2)
        await _bag(db, NOTE)
        with _Inv() as inv:
            async with _api(db, PLAYER) as c:
                for qid, message in ((1, main.MSG_TAKE_BY_ITEM), (2, main.MSG_TAKE_BY_PLACE)):
                    body = {"character_id": CHAR} if board_id is None else {"character_id": CHAR, "board_id": board_id}
                    resp = await c.post(f"/locations/quests/{qid}/accept", json=body)
                    assert (resp.status_code, resp.json()["detail"]) == (409, message)
        inv.take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0
        assert await scalar(db, "SELECT COUNT(*) FROM quest_item_takes") == 0

    async def test_unknown_quest_still_404(self, db):
        async with _api(db, PLAYER) as c:
            resp = await c.post(f"/locations/quests/{HUGE_ID}/accept", json={"character_id": CHAR})
        assert resp.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════════ item take (D6)

class TestItemTake:

    async def test_foreign_character_refused_before_anything(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE, char=OTHER_CHAR)
        with _Inv() as inv:
            status, _ = await _refused(_take_item(db, NOTE, char=OTHER_CHAR, uid=USER))
        assert status == 403
        inv.take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM quest_item_takes") == 0

    async def test_unlinked_inactive_and_foreign_source_links_are_one_404(self, db):
        await _item_quest(db, 1, (NOTE,), is_active=False)
        await quest(db, 3, [(31, "kill_mob", MOB, 1, False)], active=False)  # an NPC quest with a stray link row
        db.add(models.QuestSourceItem(quest_id=3, item_id=LETTER))
        await db.commit()
        await _bag(db, RING)
        await _bag(db, NOTE)
        with _Inv() as inv:
            held = {await _refused(_take_item(db, item_id)) for item_id in (RING, NOTE)}
            # not held: the bag is checked first — one answer whatever the item opens (no oracle over item ids)
            not_held = {await _refused(_take_item(db, item_id)) for item_id in (LETTER, HUGE_ID)}
        assert held == {(404, quest_sources.MSG_ITEM_NO_QUEST)}
        assert not_held == {(404, quest_sources.MSG_ITEM_NOT_IN_BAG)}
        inv.take.assert_not_awaited()

    async def test_non_holder_cannot_tell_linked_from_unlinked_over_http(self, db):
        await _item_quest(db, 1, (NOTE,))                       # linked to an active quest, not held
        await _item_quest(db, 2, (LETTER,), is_active=False)   # linked to a switched-off quest, not held
        bodies = set()
        with _Inv() as inv:
            async with _api(db, PLAYER) as c:
                for item_id in (NOTE, LETTER, RING, HUGE_ID):
                    resp = await c.post(f"/locations/quests/items/{item_id}/take", json={"character_id": CHAR})
                    bodies.add((resp.status_code, resp.text))
        assert bodies == {(404, '{"detail":"Предмет не найден в сумке"}')}
        inv.take.assert_not_awaited()

    async def test_zero_quantity_stack_is_not_in_the_bag(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE, qty=0)
        with _Inv() as inv:
            assert await _refused(_take_item(db, NOTE)) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)
            assert await _refused(main.read_quest_item(item_id=NOTE, character_id=CHAR, session=db,
                                                       current_user=user())) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)
        inv.take.assert_not_awaited()

    async def test_consume_true_takes_exactly_one_note(self, db):
        await _item_quest(db, 1, (NOTE, LETTER))
        await _bag(db, LETTER, qty=3)
        with _Inv() as inv:
            result = await _take_item(db, LETTER)
        inv.take.assert_awaited_once()
        assert inv.take.await_args.args[1] == CHAR
        assert inv.take.await_args.args[3] == [{"item_id": LETTER, "quantity": 1}]
        assert await scalar(db, "SELECT source_item_id FROM character_quests WHERE id = :i",
                            i=result["character_quest_id"]) == LETTER

    async def test_consume_false_keeps_the_note_and_the_quest_is_not_retaken(self, db):
        await _item_quest(db, 1, (NOTE,), consume=False)
        await _bag(db, NOTE)
        with _Inv() as inv:
            await _take_item(db, NOTE)
            status, detail = await _refused(_take_item(db, NOTE))
            read = await main.read_quest_item(item_id=NOTE, character_id=CHAR, session=db, current_user=user())
        assert (status, detail) == (400, crud.MSG_QUEST_ALREADY_ACCEPTED)
        inv.take.assert_not_awaited()
        assert (read["consume_item"], read["bag_hint"], read["quest"]["player_status"]) == (False, None, "active")
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 1

    async def test_any_exception_after_the_take_refunds_exactly_once(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        boom = AsyncMock(side_effect=RuntimeError("db gone"))
        with _Inv() as inv, patch.object(crud, "accept_quest", boom):
            with pytest.raises(RuntimeError):
                await _take_item(db, NOTE)
        [(op_key, status, cq)] = await _ledger(db)
        assert (status, cq) == ("refunded", None)
        inv.give.assert_awaited_once_with(CHAR, NOTE, 1, f"quest_item_refund:{op_key}")
        # a settled row is never retried: the journal / read routes give nothing more
        with _Inv(give=inv.give):
            await main.get_active_quests(character_id=CHAR, session=db, current_user=user())
            await main.get_readable_items(character_id=CHAR, session=db, current_user=user())
        assert inv.give.await_count == 1

    async def test_inventory_unreachable_leaves_the_row_taking(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        take = AsyncMock(side_effect=HTTPException(status_code=502, detail="Не удалось забрать предметы"))
        with _Inv(take=take) as inv:
            assert (await _refused(_take_item(db, NOTE)))[0] == 502
        inv.give.assert_not_awaited()
        assert [s for _k, s, _c in await _ledger(db)] == ["taking"]
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0
        # fresh (< ITEM_TAKE_STALE_MINUTES): the retry leaves it alone — the take may still be running
        assert await quest_sources.retry_item_refunds(db, CHAR, take, inv.give) == 0
        assert take.await_count == 1

    async def test_refund_failed_retried_through_the_journal_once(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        failing = AsyncMock(side_effect=RuntimeError("HTTP 503"))
        boom = AsyncMock(side_effect=HTTPException(status_code=400, detail="Квест уже принят"))
        with _Inv(give=failing), patch.object(crud, "accept_quest", boom):
            await _refused(_take_item(db, NOTE))
        [(op_key, status, _cq)] = await _ledger(db)
        assert status == "refund_failed"
        assert await scalar(db, "SELECT last_error FROM quest_item_takes") == "RuntimeError"
        with _Inv() as inv:
            await main.get_active_quests(character_id=CHAR, session=db, current_user=user())
            await main.get_active_quests(character_id=CHAR, session=db, current_user=user())
        inv.give.assert_awaited_once_with(CHAR, NOTE, 1, f"quest_item_refund:{op_key}")
        assert [s for _k, s, _c in await _ledger(db)] == ["refunded"]

    async def test_stale_rows_shortage_unknown_and_other_characters(self, db):
        await _item_quest(db, 1)
        old = "2026-01-01 00:00:00"
        await db.execute(text(
            "INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, created_at) VALUES "
            "('a-short', :c, 1, :i, 'taking', :t), ('b-down', :c, 1, :i, 'taking', :t), "
            "('c-other', :o, 1, :i, 'taking', :t), ('d-done', :c, 1, :i, 'refunded', :t)"),
            {"c": CHAR, "o": OTHER_CHAR, "i": NOTE, "t": old})
        await db.commit()

        async def take(_session, _char, key, _items):
            if key == "quest_item_take:a-short":
                raise HTTPException(status_code=400, detail="Не хватает предметов: Трава (0 из 1)")
            raise HTTPException(status_code=502, detail="Не удалось забрать предметы")

        give = AsyncMock(return_value=None)
        take_mock = AsyncMock(side_effect=take)
        assert await quest_sources.retry_item_refunds(db, CHAR, take_mock, give) == 1
        rows = {k: s for k, s, _c in await _ledger(db)}
        assert rows == {"a-short": "not_taken", "b-down": "taking", "c-other": "taking", "d-done": "refunded"}
        assert sorted(c.args[2] for c in take_mock.await_args_list) == [
            "quest_item_take:a-short", "quest_item_take:b-down"]  # never another character's / a settled row
        give.assert_not_awaited()

    async def test_stale_taking_replayed_then_refunded_only_once(self, db):
        await _item_quest(db, 1)
        await db.execute(text("INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, "
                              "created_at) VALUES ('k', :c, 1, :i, 'taking', '2026-01-01 00:00:00')"),
                         {"c": CHAR, "i": NOTE})
        await db.commit()
        take, give = AsyncMock(return_value=True), AsyncMock(return_value=None)
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 1
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 0
        take.assert_awaited_once()
        assert take.await_args.args[2:] == ("quest_item_take:k", [{"item_id": NOTE, "quantity": 1}])
        give.assert_awaited_once_with(CHAR, NOTE, 1, "quest_item_refund:k")
        assert [s for _k, s, _c in await _ledger(db)] == ["refunded"]

    async def test_exception_after_the_accept_commit_does_not_refund(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        real_accept = crud.accept_quest

        async def accept_then_fail(*args, **kwargs):
            await real_accept(*args, **kwargs)
            raise RuntimeError("connection lost after commit")

        with _Inv() as inv, patch.object(crud, "accept_quest", AsyncMock(side_effect=accept_then_fail)):
            with pytest.raises(RuntimeError):
                await _take_item(db, NOTE)
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests WHERE status = 'active'") == 1
        inv.give.assert_not_awaited()
        assert [s for _k, s, _c in await _ledger(db)] == ["accepted"]

    async def test_stale_taking_with_an_accept_in_the_same_second(self, db):
        await _item_quest(db, 1)
        await db.execute(text("INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, "
                              "created_at) VALUES ('k', :c, 1, :i, 'taking', '2026-01-01 00:00:01')"),
                         {"c": CHAR, "i": NOTE})
        await db.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, source_item_id) "
            "VALUES (5, :c, 1, 'active', '2026-01-01 00:00:00', :i)"), {"c": CHAR, "i": NOTE})
        await db.commit()
        take, give = AsyncMock(return_value=True), AsyncMock(return_value=None)
        await quest_sources.retry_item_refunds(db, CHAR, take, give)
        give.assert_not_awaited()
        assert [s for _k, s, _c in await _ledger(db)] == ["accepted"]

    async def test_stale_rows_each_claim_their_own_accept(self, db):
        """Two stale takes of a repeatable note quest: each ledger row settles on ITS accept (the earliest unowned
        one since it was written) — a later accept is never taken twice, an older run is never claimed."""
        await _item_quest(db, 1)
        await db.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, source_item_id) VALUES "
            "(4, :c, 1, 'completed', '2025-06-01 00:00:00', :i), "      # an old run (no ledger row of ours)
            "(5, :c, 1, 'completed', '2026-01-01 00:00:00', :i), "
            "(6, :c, 1, 'active', '2026-01-02 00:00:00', :i)"), {"c": CHAR, "i": NOTE})
        await db.execute(text(
            "INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, created_at) VALUES "
            "('a', :c, 1, :i, 'taking', '2026-01-01 00:00:00'), ('b', :c, 1, :i, 'taking', '2026-01-02 00:00:01')"),
            {"c": CHAR, "i": NOTE})
        await db.commit()
        take, give = AsyncMock(return_value=True), AsyncMock(return_value=None)
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 2
        take.assert_not_awaited()
        give.assert_not_awaited()
        assert [(k, s, c) for k, s, c in await _ledger(db)] == [("a", "accepted", 5), ("b", "accepted", 6)]

    async def test_stale_row_without_its_own_accept_is_refunded(self, db):
        """The only accept since the ledger row is already owned by another ledger row -> this take never became
        a quest: re-take (replayed) + give back."""
        await _item_quest(db, 1)
        await db.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, source_item_id) "
            "VALUES (5, :c, 1, 'active', '2026-01-01 00:00:00', :i)"), {"c": CHAR, "i": NOTE})
        await db.execute(text(
            "INSERT INTO quest_item_takes (op_key, character_id, quest_id, item_id, status, character_quest_id, "
            "created_at) VALUES ('a', :c, 1, :i, 'accepted', 5, '2026-01-01 00:00:00'), "
            "('b', :c, 1, :i, 'taking', NULL, '2026-01-01 00:00:00')"), {"c": CHAR, "i": NOTE})
        await db.commit()
        take, give = AsyncMock(return_value=True), AsyncMock(return_value=None)
        assert await quest_sources.retry_item_refunds(db, CHAR, take, give) == 1
        give.assert_awaited_once_with(CHAR, NOTE, 1, "quest_item_refund:b")
        assert [(k, s) for k, s, _c in await _ledger(db)] == [("a", "accepted"), ("b", "refunded")]

    async def test_party_item_quest_leader_consumes_once(self, db):
        await _item_quest(db, 1, is_party=True)
        await _party(db, CHAR, OTHER_CHAR)
        await _move(db, CHAR, LOC_B)  # the leader reads it elsewhere — the anchor is the leader's location
        await _bag(db, NOTE)
        with _Inv() as inv:
            result = await _take_item(db, NOTE)
        inv.take.assert_awaited_once()
        assert sorted(p["character_id"] for p in result["party"]["participants"]) == [CHAR, OTHER_CHAR]
        rows = {int(r[0]): (r[1], r[2]) for r in (await db.execute(text(
            "SELECT character_id, source_item_id, anchor_location_id FROM character_quests"))).fetchall()}
        assert rows == {CHAR: (NOTE, LOC_B), OTHER_CHAR: (None, LOC_B)}
        assert [s for _k, s, _c in await _ledger(db)] == ["accepted"]

    async def test_party_item_quest_non_leader_refused_note_untouched(self, db):
        await _item_quest(db, 1, is_party=True)
        await _party(db, CHAR, OTHER_CHAR)
        await _bag(db, NOTE, char=OTHER_CHAR)
        with _Inv() as inv:
            assert await _refused(_take_item(db, NOTE, char=OTHER_CHAR, uid=OTHER_USER)) == \
                (403, crud.MSG_PARTY_NOT_LEADER)
            read = await main.read_quest_item(item_id=NOTE, character_id=OTHER_CHAR, session=db,
                                              current_user=user(OTHER_USER))
        inv.take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM quest_item_takes") == 0
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0
        assert read["quest"]["locked_reason"]  # the card says why («Нужно: лидер отряда…»)

    async def test_busy_character_cannot_take_but_can_read(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        with _Inv(locked=_locked()) as inv:
            assert await _refused(_take_item(db, NOTE)) == (409, "Персонаж в подземелье")
            read = await main.read_quest_item(item_id=NOTE, character_id=CHAR, session=db, current_user=user())
        assert read["quest"]["id"] == 1
        inv.take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM quest_item_takes") == 0


# ═══════════════════════════════════════════════════════════════════════════════ places (D9 – D12)

class TestPlaceDiscoveries:

    async def test_one_identical_404_over_http(self, db):
        await _place_quest(db, 2, location=LOC_B)                    # not here
        await _place_quest(db, 3, hidden=True, min_level=99)         # hidden
        await _place_quest(db, 4, is_active=False)                   # switched off
        await _item_quest(db, 5)                                     # not a place quest
        await quest(db, 6, [(61, "kill_mob", MOB, 1, False)], active=False)  # NPC quest
        bodies = set()
        async with _api(db, PLAYER) as c:
            for location, qid in ((LOC_B, 2), (LOC_A, 2), (LOC_A, 3), (LOC_A, 4), (LOC_A, 5), (LOC_A, 6),
                                  (LOC_A, HUGE_ID), (HUGE_ID, 3)):
                resp = await c.post(f"/locations/{location}/discoveries/{qid}/take", json={"character_id": CHAR})
                bodies.add((resp.status_code, resp.text))
        assert bodies == {(404, '{"detail":"Находка не найдена"}')}
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_dismiss_answers_one_identical_404_over_http(self, db):
        """«Пройти мимо» is no oracle either: a hidden discovery, one elsewhere, one taken, a switched-off / non-place
        / unknown quest all answer the take's 404 and leave no state row behind."""
        await _place_quest(db, 2, location=LOC_B)                    # not here
        await _place_quest(db, 3, hidden=True, min_level=99)         # hidden
        await _place_quest(db, 4, is_active=False)                   # switched off
        await _item_quest(db, 5)                                     # not a place quest
        await _place_quest(db, 7)                                    # visible, but already taken
        with _Inv():
            await _take_place(db, LOC_A, 7)
        bodies = set()
        async with _api(db, PLAYER) as c:
            for location, qid in ((LOC_B, 2), (LOC_A, 2), (LOC_A, 3), (LOC_A, 4), (LOC_A, 5), (LOC_A, 7),
                                  (LOC_A, HUGE_ID), (HUGE_ID, 3)):
                resp = await c.post(f"/locations/{location}/discoveries/{qid}/dismiss", json={"character_id": CHAR})
                bodies.add((resp.status_code, resp.text))
        assert bodies == {(404, '{"detail":"Находка не найдена"}')}
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_discoveries WHERE dismissed_at IS NOT NULL") == 0

    async def test_dismiss_of_a_hidden_discovery_once_it_shows(self, db):
        """The same quest: 404 while hidden, 200 (idempotent) once its requirements are met."""
        await _place_quest(db, 3, hidden=True, min_level=20)
        assert await _refused(_dismiss(db, LOC_A, 3)) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)
        await db.execute(text("UPDATE characters SET level = 25 WHERE id = :c"), {"c": CHAR})
        await db.commit()
        assert await _dismiss(db, LOC_A, 3) == {"detail": quest_sources.MSG_DISMISSED}
        assert await _dismiss(db, LOC_A, 3) == {"detail": quest_sources.MSG_DISMISSED}
        assert await _listed(db) == []

    async def test_hidden_until_met_never_leaks(self, db):
        await quest(db, 1, [], active=False)
        await _place_quest(db, 3, hidden=True, min_level=99, title="Тайна колодца")
        await prereq(db, 3, 1)
        await completed(db, 90, 1)
        assert await _listed(db) == []
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []   # standing right there
        assert await _arrive(db, CHAR, LOC_A) == [(CHAR, LOC_A)]
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)]) == []
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_discoveries WHERE notified_at IS NOT NULL") == 0
        npc_list = await crud.get_available_quests_for_npc(db, NPC, CHAR)  # the NPC of LOC_A does not list it
        assert 3 not in [q["id"] for q in npc_list]
        # the public location payload carries no discovery data at all (D12)
        fields = set(schemas.LocationClientDetails.__fields__)
        assert not {f for f in fields if "discover" in f or "place_quest" in f}
        source = inspect.getsource(crud.get_client_location_details)
        assert "discover" not in source and "place_location_id" not in source

    async def test_visible_locked_listed_but_never_pushed_until_takeable(self, db):
        await _place_quest(db, 4, hidden=False, min_level=20)
        view = (await quest_sources.get_discoveries(db, CHAR, LOC_A))["discoveries"]
        assert [d["quest"]["id"] for d in view] == [4] and view[0]["quest"]["locked_reason"]
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_discoveries WHERE notified_at IS NOT NULL") == 0
        await _arrive(db, CHAR, LOC_A)
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)]) == []
        status, _ = await _refused(_take_place(db, LOC_A, 4))
        assert status == 403  # the accept's own requirement refusal
        await db.execute(text("UPDATE characters SET level = 25 WHERE id = :c"), {"c": CHAR})
        await db.commit()
        pushed = await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)])
        assert [(m["kind"], m["quest_id"], m["extra"]) for m in pushed] == [("discovered", 4, {"location_id": LOC_A})]

    async def test_dismiss_until_the_next_arrival_in_that_location(self, db):
        await _place_quest(db, 2)
        assert await _dismiss(db, LOC_A, 2) == {"detail": quest_sources.MSG_DISMISSED}
        assert await _dismiss(db, LOC_A, 2) == {"detail": quest_sources.MSG_DISMISSED}  # idempotent
        assert await _listed(db) == []
        await _arrive(db, CHAR, LOC_B)              # an arrival elsewhere changes nothing here
        assert await _listed(db) == []
        await _arrive(db, OTHER_CHAR, LOC_A)        # nor another character's arrival
        assert await _listed(db) == []
        await _arrive(db, CHAR, LOC_A)
        assert await _listed(db) == [2]

    async def test_dismissed_can_still_be_taken_on_the_spot(self, db):
        await _place_quest(db, 2)
        await _dismiss(db, LOC_A, 2)
        assert (await _take_place(db, LOC_A, 2))["detail"] == "Квест принят"

    async def test_push_once_ever(self, db):
        await _place_quest(db, 2)
        assert [m["quest_id"] for m in await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)])] == [2]
        await _dismiss(db, LOC_A, 2)
        await _arrive(db, CHAR, LOC_A)
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)]) == []
        await _take_place(db, LOC_A, 2)
        assert await crud.abandon_quest(db, CHAR, 2) is True
        await _arrive(db, CHAR, LOC_A)
        assert await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)]) == []
        assert await _listed(db) == [2]  # the block is back (computed live), just no second push

    async def test_one_message_per_arrival_for_several_discoveries(self, db):
        await _place_quest(db, 2)
        await _place_quest(db, 3)
        messages = await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)])
        assert len(messages) == 1 and messages[0]["message"] == quest_notify.MSG_DISCOVERED.format(location="Застава")
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_discoveries WHERE notified_at IS NOT NULL") == 2

    async def test_npc_characters_and_unknown_characters_get_no_push(self, db):
        await _place_quest(db, 2)
        assert await quest_notify.build_discovery_messages(db, [(NPC, LOC_A), (HUGE_ID, LOC_A)]) == []

    async def test_arrival_batch_keeps_objective_progress(self, db):
        await quest(db, 7, [(71, "visit_location", LOC_A, 1, False)])
        await _place_quest(db, 2)
        await _dismiss(db, LOC_A, 2)
        assert await _arrive(db, CHAR, LOC_A) == [(CHAR, LOC_A)]
        assert await scalar(db, "SELECT is_completed FROM character_quest_progress WHERE objective_id = 71") == 1
        assert await _listed(db) == [2]

    async def test_party_place_quest(self, db):
        await _place_quest(db, 2, hidden=True, is_party=True)
        await _party(db, CHAR, OTHER_CHAR)
        # the non-leader still sees the secret (the party requirement does not hide it) but cannot take it
        assert await _listed(db, OTHER_CHAR) == [2]
        assert await _refused(_take_place(db, LOC_A, 2, char=OTHER_CHAR, uid=OTHER_USER)) == \
            (403, crud.MSG_PARTY_NOT_LEADER)
        await _move(db, OTHER_CHAR, LOC_B)  # members anywhere
        with _Inv():
            result = await _take_place(db, LOC_A, 2)
        assert sorted(p["character_id"] for p in result["party"]["participants"]) == [CHAR, OTHER_CHAR]
        assert await _listed(db) == []

    async def test_party_leader_elsewhere_cannot_take(self, db):
        await _place_quest(db, 2, is_party=True)
        await _party(db, CHAR, OTHER_CHAR)
        await _move(db, CHAR, LOC_B)
        assert await _refused(_take_place(db, LOC_A, 2)) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)

    async def test_busy_character_cannot_take_but_can_dismiss(self, db):
        await _place_quest(db, 2)
        with _Inv(locked=_locked()):
            assert await _refused(_take_place(db, LOC_A, 2)) == (409, "Персонаж в подземелье")
            assert await _dismiss(db, LOC_A, 2) == {"detail": quest_sources.MSG_DISMISSED}
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_completed_or_cooldown_discoveries_disappear(self, db):
        await _place_quest(db, 2)
        await _place_quest(db, 3, retry_cooldown_minutes=600)
        await completed(db, 90, 2)
        await db.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, failed_at, fail_reason) "
            "VALUES (91, :c, 3, 'failed', :t, :t, 'abandoned')"), {"c": CHAR, "t": crud._utcnow()})
        await db.commit()
        assert await _listed(db) == []
        assert await _refused(_take_place(db, LOC_A, 2)) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)


# ═══════════════════════════════════════════════════════════════════════════════ anchor (D15)

class TestAnchor:

    async def test_place_quest_anchor_is_the_place_wherever_the_character_is(self, db):
        await _place_quest(db, 2, location=LOC_B)
        q = await crud.get_quest_by_id(db, 2)
        ref = quest_anchor.anchor_ref(q, row_anchor_location_id=LOC_A)
        assert await quest_anchor.anchor_location(db, ref) == LOC_B
        assert await quest_anchor.anchor_region(db, ref) == REGION_B
        assert await main._quest_reward_location(db, q, LOC_A) == LOC_B

    @pytest.mark.parametrize("mode, extra, expected", [
        ("npc", {"turn_in_npc_id": NPC_B}, LOC_B),
        ("npc", {"turn_in_npc_id": NPC}, LOC_A),
        ("board", {"turn_in_board_id": BOARD_FAR}, LOC_B),
        ("board", {"turn_in_board_id": BOARD_OFF}, LOC_A),  # switched off: still its location
        ("journal", {}, REGION_A),                          # the row's accept-time anchor (see below)
    ])
    async def test_item_quest_anchor(self, db, mode, extra, expected):
        await _boards(db)
        await _item_quest(db, 1, turn_in_mode=mode, **extra)
        q = await crud.get_quest_by_id(db, 1)
        if mode == "journal":
            ref = quest_anchor.anchor_ref(q, row_anchor_location_id=LOC_A)
            assert await quest_anchor.anchor_region(db, ref) == expected
            assert await quest_anchor.anchor_location(db, quest_anchor.anchor_ref(q)) is None  # no row: fallback
        else:
            assert await quest_anchor.anchor_location(db, quest_anchor.anchor_ref(q, row_anchor_location_id=999)) \
                == expected

    async def test_item_journal_anchor_fixed_at_accept(self, db):
        await _item_quest(db, 1)
        await _bag(db, NOTE)
        await _move(db, CHAR, LOC_B)
        with _Inv():
            result = await _take_item(db, NOTE)
        await _move(db, CHAR, LOC_A)  # walking elsewhere before the turn-in changes nothing
        cq_id = result["character_quest_id"]
        q = await crud.get_quest_by_id(db, 1)
        row_anchor = await crud.row_anchor_location(db, cq_id, q)
        assert row_anchor == LOC_B
        assert await main._quest_reward_location(db, q, row_anchor) == LOC_B

    async def test_npc_and_place_rows_carry_no_anchor(self, db):
        await quest(db, 5, [(51, "kill_mob", MOB, 1, False)], active=False)
        await _place_quest(db, 2)
        await main.accept_quest(quest_id=5, body=schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                                current_user=user())
        await _take_place(db, LOC_A, 2)
        assert [r[0] for r in (await db.execute(text(
            "SELECT anchor_location_id FROM character_quests"))).fetchall()] == [None, None]


# ═══════════════════════════════════════════════════════════════════════════════ turn-in board (D13)

class TestTurnInBoard:

    async def test_npc_quest_turned_in_at_a_far_board_needs_presence(self, db):
        await _boards(db)
        await quest(db, 5, [(51, "kill_mob", MOB, 1)], turn_in_mode="board", turn_in_board_id=BOARD_FAR)
        assert (await _refused(_complete(db, 5)))[0] == 409
        assert (await _refused(_complete(db, 5, board_id=BOARD)))[0] == 409
        assert await _refused(_complete(db, 5, board_id=BOARD_FAR)) == (403, main.MSG_BOARD_NOT_HERE)
        await _move(db, CHAR, LOC_B)
        await _complete(db, 5, board_id=BOARD_FAR)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 5") == "completed"

    async def test_place_quest_turned_in_at_a_board(self, db):
        await _boards(db)
        await _place_quest(db, 2, turn_in_mode="board", turn_in_board_id=BOARD,
                           objectives=[(21, "kill_mob", MOB, 1, True)])
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (2, :c, 2, 'active')"), {"c": CHAR})
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, "
                              "is_completed) VALUES (2, 21, 1, 1)"))
        await db.commit()
        active = (await crud.get_active_quests(db, CHAR))[0]
        assert (active["turn_in_mode"], active["turn_in_board_id"], active["turn_in_board_name"],
                active["can_turn_in_from_journal"]) == ("board", BOARD, "Доска старосты", False)
        assert (await _refused(_complete(db, 2)))[0] == 409
        await _complete(db, 2, board_id=BOARD)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 2") == "completed"

    async def test_item_quest_switched_off_board_falls_back_to_the_journal(self, db):
        await _boards(db)
        await _item_quest(db, 1, turn_in_mode="board", turn_in_board_id=BOARD_OFF,
                          objectives=[(11, "kill_mob", MOB, 1, True)])
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (1, :c, 1, 'active')"), {"c": CHAR})
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, "
                              "is_completed) VALUES (1, 11, 1, 1)"))
        await db.commit()
        active = (await crud.get_active_quests(db, CHAR))[0]
        assert (active["turn_in_mode"], active["turn_in_board_id"], active["can_turn_in_from_journal"]) == \
            ("journal", None, True)
        view = schemas.QuestRead(**await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 1)))
        assert crud.WARN_TURN_IN_BOARD_GONE in view.warnings
        await _complete(db, 1)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_ready_push_names_the_effective_board(self, db):
        await _boards(db)
        await _item_quest(db, 1, turn_in_mode="board", turn_in_board_id=BOARD_FAR,
                          objectives=[(11, "kill_mob", MOB, 1, True)])
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (1, :c, 1, 'active')"), {"c": CHAR})
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, "
                              "is_completed) VALUES (1, 11, 1, 1)"))
        await db.commit()
        [message] = await quest_notify.build_transition_messages(
            db, [{"character_quest_id": 1, "description": "Цель 11"}])
        assert message["kind"] == "ready" and "«Дальняя доска»" in message["message"]

    async def test_board_quest_without_turn_in_board_keeps_its_own(self, db):
        await _boards(db)
        await quest(db, 8, [(81, "kill_mob", MOB, 1)], npc_id=None, source_type="board", board_id=BOARD,
                    turn_in_mode="board")
        turn_in = await crud.resolve_turn_in(db, await crud.get_quest_by_id(db, 8))
        assert (turn_in["mode"], turn_in["board_id"]) == ("board", BOARD)
        await db.execute(text("UPDATE quests SET turn_in_board_id = :b WHERE id = 8"), {"b": BOARD_FAR})
        await db.commit()
        turn_in = await crud.resolve_turn_in(db, await crud.get_quest_by_id(db, 8))
        assert (turn_in["mode"], turn_in["board_id"]) == ("board", BOARD_FAR)


# ═══════════════════════════════════════════════════════════════════════════════ admin validation (HTTP)

def _body(**kw):
    data = {"title": "Записка", "objectives": [], "turn_in_mode": "journal"}
    data.update(kw)
    return data


async def _many_items(db, count):
    ids = list(range(100, 100 + count))
    for i in ids:
        await db.execute(text("INSERT INTO items (id, name) VALUES (:i, :n)"), {"i": i, "n": f"Записка {i}"})
    await db.commit()
    return ids


class TestAdminValidationHttp:

    async def test_item_list_bounds_and_duplicates(self, db):
        ids = await _many_items(db, 21)
        async with _api(db, ADMIN) as c:
            too_many = await c.post("/locations/admin/quests", json=_body(source_type="item", source_item_ids=ids))
            assert too_many.status_code == 422
            ok = await c.post("/locations/admin/quests", json=_body(source_type="item", source_item_ids=ids[:20]))
            assert ok.status_code == 200, ok.text
            assert len(ok.json()["source_items"]) == 20
            dup = await c.post("/locations/admin/quests", json=_body(source_type="item",
                                                                     source_item_ids=[NOTE, NOTE, LETTER, NOTE]))
            assert dup.status_code == 200, dup.text
            assert [i["item_id"] for i in dup.json()["source_items"]] == [NOTE, LETTER]
            for bad in ([0], [-1], ["x"]):
                assert (await c.post("/locations/admin/quests",
                                     json=_body(source_type="item", source_item_ids=bad))).status_code == 422
            empty = await c.post("/locations/admin/quests", json=_body(source_type="item", source_item_ids=[]))
            assert (empty.status_code, empty.json()["detail"]) == (400, crud.MSG_SOURCE_ITEMS_REQUIRED)
            # a PUT re-sending an empty list is refused too; the links stay
            qid = dup.json()["id"]
            resp = await c.put(f"/locations/admin/quests/{qid}", json={"source_item_ids": []})
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_SOURCE_ITEMS_REQUIRED)
        assert await crud.source_item_links(db, [qid]) == {qid: [NOTE, LETTER]}

    async def test_discovery_text_bounds(self, db):
        place = dict(source_type="place", place_location_id=LOC_A)
        async with _api(db, ADMIN) as c:
            assert (await c.post("/locations/admin/quests", json=_body(
                **place, discovery_text="Я" * (schemas.DISCOVERY_TEXT_MAX + 1)))).status_code == 422
            ok = await c.post("/locations/admin/quests", json=_body(**place, discovery_text="Я" * schemas.DISCOVERY_TEXT_MAX))
            assert ok.status_code == 200 and len(ok.json()["discovery_text"]) == schemas.DISCOVERY_TEXT_MAX
            blank = await c.post("/locations/admin/quests", json=_body(**place, discovery_text="   \n  "))
            assert (blank.status_code, blank.json()["detail"]) == (400, crud.MSG_DISCOVERY_TEXT_REQUIRED)
            stripped = await c.post("/locations/admin/quests", json=_body(**place, discovery_text="  Следы  "))
            assert stripped.json()["discovery_text"] == "Следы"
            assert stripped.json()["discovery_hidden_until_met"] is True  # default: hidden
            for bad in (0, -3):
                assert (await c.post("/locations/admin/quests", json=_body(
                    source_type="place", place_location_id=bad, discovery_text="Следы"))).status_code == 422

    async def test_source_switches_clear_the_old_source(self, db):
        await _boards(db)
        async with _api(db, ADMIN) as c:
            created = await c.post("/locations/admin/quests", json=_body(
                source_type="board", board_id=BOARD, customer_text="Староста", notice_style="seal"))
            qid = created.json()["id"]
            to_place = (await c.put(f"/locations/admin/quests/{qid}", json={
                "source_type": "place", "place_location_id": LOC_B, "discovery_text": "Следы",
                "discovery_hidden_until_met": False})).json()
            assert (to_place["board_id"], to_place["customer_text"], to_place["notice_style"], to_place["npc_id"],
                    to_place["place_location_id"]) == (None, None, None, None, LOC_B)
            to_item = (await c.put(f"/locations/admin/quests/{qid}", json={
                "source_type": "item", "source_item_ids": [NOTE]})).json()
            assert (to_item["place_location_id"], to_item["discovery_text"], to_item["discovery_hidden_until_met"],
                    [i["item_id"] for i in to_item["source_items"]]) == (None, None, True, [NOTE])
            to_board = (await c.put(f"/locations/admin/quests/{qid}", json={
                "source_type": "board", "board_id": BOARD})).json()
            assert to_board["source_items"] == [] and to_board["board_id"] == BOARD
            # the freed note may now open another quest
            other = await c.post("/locations/admin/quests", json=_body(source_type="item", source_item_ids=[NOTE]))
            assert other.status_code == 200, other.text

    async def test_place_to_item_switch_leaves_taken_rows_alone(self, db):
        await _place_quest(db, 2)
        await _take_place(db, LOC_A, 2)
        async with _api(db, ADMIN) as c:
            resp = await c.put("/locations/admin/quests/2", json={"source_type": "item", "source_item_ids": [NOTE]})
        assert resp.status_code == 200, resp.text
        assert await scalar(db, "SELECT status FROM character_quests WHERE quest_id = 2") == "active"

    async def test_turn_in_board_rules(self, db):
        await _boards(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_body(
                source_type="place", place_location_id=LOC_A, discovery_text="Следы", turn_in_mode="board"))
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_TURN_IN_BOARD_REQUIRED)
            resp = await c.post("/locations/admin/quests", json=_body(
                source_type="place", place_location_id=LOC_A, discovery_text="Следы", turn_in_mode="npc"))
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_TURN_IN_BOARD_NEEDS_NPC)
            resp = await c.post("/locations/admin/quests", json=_body(
                source_type="item", source_item_ids=[NOTE], turn_in_mode="journal", turn_in_board_id=BOARD))
            assert resp.status_code == 200 and resp.json()["turn_in_board_id"] is None  # only with mode 'board'
            for bad in (0, -1):
                assert (await c.post("/locations/admin/quests", json=_body(
                    source_type="item", source_item_ids=[LETTER], turn_in_mode="board",
                    turn_in_board_id=bad))).status_code == 422
            resp = await c.post("/locations/admin/quests", json=_body(
                source_type="item", source_item_ids=[LETTER], turn_in_mode="board", turn_in_board_id=BOARD_FAR))
            assert resp.status_code == 200 and resp.json()["turn_in_board_id"] == BOARD_FAR

    async def test_list_filters_item_and_place(self, db):
        await _item_quest(db, 1, (NOTE, LETTER))
        await _place_quest(db, 2, location=LOC_B)
        await _place_quest(db, 3, location=LOC_A)
        async with _api(db, ADMIN) as c:
            ids = lambda r: [q["id"] for q in r.json()]  # noqa: E731
            assert ids(await c.get("/locations/admin/quests", params={"item_id": LETTER})) == [1]
            assert ids(await c.get("/locations/admin/quests", params={"place_location_id": LOC_B})) == [2]
            assert ids(await c.get("/locations/admin/quests", params={"source": "place"})) == [2, 3]
            assert ids(await c.get("/locations/admin/quests", params={"source": "item"})) == [1]
            assert ids(await c.get("/locations/admin/quests", params={"item_id": RING})) == []

    async def test_admin_routes_refuse_players(self, db):
        async with _api(db, PLAYER) as c:
            resp = await c.post("/locations/admin/quests", json=_body(source_type="item", source_item_ids=[NOTE]))
        assert resp.status_code == 403
        assert await scalar(db, "SELECT COUNT(*) FROM quest_source_items") == 0


# ═══════════════════════════════════════════════════════════════════════════════ journal / history (D16)

class TestJournalSourceFieldsHttp:

    async def test_active_completed_failed(self, db):
        await _item_quest(db, 1, (LETTER, NOTE))
        await _item_quest(db, 3, ())
        await _place_quest(db, 2, location=LOC_B)
        await _bag(db, NOTE)
        with _Inv():
            await _take_item(db, NOTE)                                   # the note read -> its name
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) VALUES "
                              "(30, :c, 3, 'active'), (20, :c, 2, 'active')"), {"c": CHAR})
        await db.commit()
        async with _api(db, PLAYER) as c:
            active = {q["quest_id"]: q for q in (await c.get("/locations/quests/active",
                                                              params={"character_id": CHAR})).json()}
        assert (active[1]["source_type"], active[1]["source_item_id"], active[1]["source_item_name"]) == \
            ("item", NOTE, "Трава")
        assert (active[3]["source_item_id"], active[3]["source_item_name"]) == (None, "записка")  # no links left
        assert (active[2]["source_type"], active[2]["source_location_id"], active[2]["source_location_name"],
                active[2]["source_item_name"]) == ("place", LOC_B, "Перекрёсток", None)
        # history: rows without the note read fall back to the first linked item
        await db.execute(text("UPDATE character_quests SET status = 'completed', completed_at = :t WHERE quest_id = 1"),
                         {"t": "2026-12-02 10:00:00"})
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, "
                              "completed_at) VALUES (40, :c, 1, 'completed', '2026-11-01 10:00:00', "
                              "'2026-11-02 10:00:00')"), {"c": CHAR})
        await db.execute(text("UPDATE character_quests SET status = 'failed', failed_at = :t, fail_reason = 'abandoned' "
                              "WHERE id = 20"), {"t": "2026-12-03 10:00:00"})
        await db.commit()
        async with _api(db, PLAYER) as c:
            done = (await c.get("/locations/quests/completed", params={"character_id": CHAR}))
            failed = (await c.get("/locations/quests/failed", params={"character_id": CHAR}))
        assert done.status_code == 200 and failed.status_code == 200, (done.text, failed.text)
        names = [(e["quest_id"], e["source_item_id"], e["source_item_name"]) for e in done.json()["items"]]
        assert names == [(1, NOTE, "Трава"), (1, LETTER, "Меч")]
        [fail] = failed.json()["items"]
        assert (fail["source_type"], fail["source_location_id"], fail["source_location_name"]) == \
            ("place", LOC_B, "Перекрёсток")


# ═══════════════════════════════════════════════════════════════════════════════ regression (NPC / board)

class TestRegression:

    async def test_npc_list_golden_with_item_and_place_quests_around(self, db):
        await _npc_scenario(db)
        await _item_quest(db, 20, (NOTE,))
        await _place_quest(db, 21, location=LOC_A, hidden=False)
        await _place_quest(db, 22, location=LOC_A, hidden=True, min_level=99)
        assert _normalised(await crud.get_available_quests_for_npc(db, NPC, CHAR)) == NPC_LIST_GOLDEN

    async def test_board_lists_never_show_item_or_place_quests(self, db):
        await _boards(db)
        await quest(db, 8, [(81, "kill_mob", MOB, 1)], npc_id=None, active=False, source_type="board",
                    board_id=BOARD, turn_in_mode="board")
        await _item_quest(db, 1, turn_in_mode="board", turn_in_board_id=BOARD)
        await _place_quest(db, 2, turn_in_mode="board", turn_in_board_id=BOARD)
        await db.execute(text("DROP TABLE mob_templates"))  # the board card shows mob posters
        await db.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, tier TEXT)"))
        await db.execute(text("INSERT INTO mob_templates VALUES (:m, 'Волк', NULL, 'normal')"), {"m": MOB})
        await db.commit()
        with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
            board = await crud.get_board_quests(db, BOARD, CHAR)
        assert [q["id"] for q in board["quests"]] == [8]

    async def test_board_accept_and_complete_unchanged(self, db):
        await _boards(db)
        await quest(db, 8, [(81, "kill_mob", MOB, 1)], npc_id=None, active=False, source_type="board",
                    board_id=BOARD, turn_in_mode="board")
        with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
            assert (await _refused(main.accept_quest(
                quest_id=8, body=schemas.QuestAcceptRequest(character_id=CHAR), session=db,
                current_user=user())))[0] == 409
            result = await main.accept_quest(
                quest_id=8, body=schemas.QuestAcceptRequest(character_id=CHAR, board_id=BOARD), session=db,
                current_user=user())
        assert result["detail"] == "Квест принят" and result["party"] is None
        await db.execute(text("UPDATE character_quest_progress SET current_count = 1, is_completed = 1"))
        await db.commit()
        assert (await _refused(_complete(db, 8, board_id=BOARD_FAR)))[0] == 409
        await _complete(db, 8, board_id=BOARD)
        assert await scalar(db, "SELECT status FROM character_quests WHERE quest_id = 8") == "completed"
        assert await scalar(db, "SELECT anchor_location_id FROM character_quests WHERE quest_id = 8") is None


# ═══════════════════════════════════════════════════════════════════════════════ security

class TestSecurity:

    async def test_injection_and_xss_verbatim(self, db):
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_body(
                title=XSS, source_type="place", place_location_id=LOC_A, discovery_text=f"{SQLI}\n{XSS}",
                discovery_hidden_until_met=False))
            assert resp.status_code == 200, resp.text
        qid = resp.json()["id"]
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1
        await db.execute(text("UPDATE items SET read_pages = :t WHERE id = :i"),
                         {"t": json.dumps([{"title": XSS, "text": f"{XSS} {SQLI}"}]), "i": NOTE})
        await db.commit()
        await _bag(db, NOTE)
        async with _api(db, PLAYER) as c:
            found = (await c.get(f"/locations/{LOC_A}/discoveries", params={"character_id": CHAR})).json()
            read = (await c.get(f"/locations/quests/items/{NOTE}/read", params={"character_id": CHAR})).json()
        [entry] = found["discoveries"]
        assert (entry["quest"]["id"], entry["quest"]["title"], entry["discovery_text"]) == (qid, XSS, f"{SQLI}\n{XSS}")
        assert read["pages"] == [{"title": XSS, "text": f"{XSS} {SQLI}"}]

    async def test_negative_and_huge_ids(self, db):
        await _place_quest(db, 2)
        with _Inv():
            async with _api(db, PLAYER) as c:
                for item_id in (-1, 0, HUGE_ID):
                    resp = await c.get(f"/locations/quests/items/{item_id}/read", params={"character_id": CHAR})
                    assert (resp.status_code, resp.json()["detail"]) == (404, quest_sources.MSG_ITEM_NOT_IN_BAG)
                    resp = await c.post(f"/locations/quests/items/{item_id}/take", json={"character_id": CHAR})
                    assert resp.status_code == 404
                for location in (-1, HUGE_ID):
                    resp = await c.get(f"/locations/{location}/discoveries", params={"character_id": CHAR})
                    assert (resp.status_code, resp.json()["detail"]) == (404, quest_sources.MSG_LOCATION_NOT_FOUND)
                for qid in (-1, HUGE_ID):
                    resp = await c.post(f"/locations/{LOC_A}/discoveries/{qid}/dismiss", json={"character_id": CHAR})
                    assert (resp.status_code, resp.json()["detail"]) == (404, quest_sources.MSG_DISCOVERY_NOT_FOUND)
                resp = await c.get(f"/locations/{LOC_A}/discoveries", params={"character_id": HUGE_ID})
                assert resp.status_code == 404  # unknown character
                resp = await c.post(f"/locations/{LOC_A}/discoveries/2/take", json={"character_id": "x"})
                assert resp.status_code == 422

    async def test_unauthenticated_and_stranger(self, db):
        await _item_quest(db, 1)
        await _place_quest(db, 2)
        await _bag(db, NOTE)
        reads = [("get", f"/locations/quests/items/{NOTE}/read", {"character_id": CHAR}),
                 ("get", "/locations/quests/readable-items", {"character_id": CHAR}),
                 ("get", f"/locations/{LOC_A}/discoveries", {"character_id": CHAR})]
        writes = [f"/locations/quests/items/{NOTE}/take", f"/locations/{LOC_A}/discoveries/2/take",
                  f"/locations/{LOC_A}/discoveries/2/dismiss"]
        with _Inv() as inv:
            async with _api(db) as c:  # no token
                for _m, url, params in reads:
                    assert (await c.get(url, params=params)).status_code in (401, 403)
                for url in writes:
                    assert (await c.post(url, json={"character_id": CHAR})).status_code == 401
            async with _api(db, STRANGER) as c:
                for _m, url, params in reads:
                    assert (await c.get(url, params=params)).status_code == 403
                for url in writes:
                    assert (await c.post(url, json={"character_id": CHAR})).status_code == 403
        inv.take.assert_not_awaited()
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_discoveries") == 0
