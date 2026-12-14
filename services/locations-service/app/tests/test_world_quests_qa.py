"""FEAT-227 QA (task #8) — world quests / unique-mob consequences: the gaps left by `test_world_quests.py`.

* race: collected items are never taken from a loser (busy and closed), the claim lost inside the payout
  transaction pays nothing, own reservation refresh (double click), TTL edges, release on the refusals after the
  reservation (404 claim, expired timed quest), the party run wins as a whole;
* failure / abandon / timeout never close a world quest; ``world_closed`` / ``target_gone`` carry no cooldown and
  never make a quest final; a closed holder's retake after an admin reset;
* hidden everywhere (NPC list, boards, readable notes, place discoveries, GM offers + revoke, unlock push) and
  visible only to a current holder (dead first target, killer still holding it);
* unique-mob sync: later-stage targets keep the quest open, party run with a killer is spared, reset rows
  never fail anybody;
* the three condition kinds: `not`, broken refs (with and without `not`), wrong ending, target_gone close is no
  ending, faction secrecy; take_conditions gate accept and hidden discoveries;
* per-ending reputation / fame: replace (0 too), not add; non-ending stage ignored;
* weekly: Sunday 23:59 vs Monday 00:00 UTC; daily unchanged;
* save validation: world + weekly / repeatable, update type / flag switches, injection-like quest_type;
* HTTP: admin routes 401 / 403 / 422 on injection-like filters, internal sync route token.

Real aiosqlite harness (`quest219_sqlite`) + the `wdb` world tables of `test_world_quests.py`.
"""

import json
import os
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import auth_http  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_assign  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import quest_requirements as qr  # noqa: E402
import quest_sources  # noqa: E402
import quest_world  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, LOC_A, MOB, NPC, OTHER_CHAR, OTHER_USER, USER, Network, bag, db, event_loop, gold, quest, scalar,
    status, turn_in,
)
from stage220_helpers import INJECTION, batch, create_quest, edit, obj, refused  # noqa: E402
from test_world_quests import (  # noqa: E402,F401
    THIRD, WORLD_Q, _payload, death, fail_reason, holder, state, wdb, world_quest,
)

SECOND_MOB = 5
BOARD = 70


def _notify():
    return patch.object(main.quest_notify, "notify_failures", AsyncMock())


async def _close(db, qid=WORLD_Q, char=OTHER_CHAR, cq_id=9999):
    ok = await quest_world.close_turn_in(db, quest_id=qid, quest_title="Q", character_id=char, cq_id=cq_id,
                                         run_id=None, ending=None, participant_ids=[char])
    await db.commit()
    db.expunge_all()
    return ok


async def _bag_qty(db, item_id, char=CHAR):
    return await scalar(db, "SELECT COALESCE(SUM(quantity), 0) FROM character_inventory "
                            "WHERE character_id = :c AND item_id = :i", c=char, i=item_id)


# ═══════════════════════════════════════════════════════════════════════════════ the race

@pytest.mark.asyncio
async def test_busy_turn_in_takes_no_collected_items(wdb):
    await world_quest(wdb, objectives=[(5001, "collect", HERB, 2, True)])
    await bag(wdb, HERB, 2)
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    assert await quest_world.reserve(wdb, WORLD_Q, 601) is True
    net = Network()
    with _notify():
        assert await refused(turn_in(wdb, WORLD_Q, net=net)) == (409, quest_world.MSG_BUSY)
    assert net.takes() == []
    assert await _bag_qty(wdb, HERB) == 2
    st = await quest_world.state_of(wdb, WORLD_Q)
    assert (st["status"], st["reserved_cq_id"]) == ("reserved", 601)  # the other's reservation is untouched


@pytest.mark.asyncio
async def test_beaten_turn_in_takes_no_collected_items_and_notifies_the_loser(wdb):
    await world_quest(wdb, objectives=[(5001, "collect", HERB, 2, True)])
    await bag(wdb, HERB, 2)
    await _close(wdb)
    net = Network()
    with _notify() as notify, patch.object(main, "_refresh_quests", AsyncMock()):
        assert await refused(turn_in(wdb, WORLD_Q, net=net)) == (409, quest_world.MSG_BEATEN)
    assert net.takes() == []
    assert await _bag_qty(wdb, HERB) == 2
    assert await fail_reason(wdb, WORLD_Q) == quest_failure.REASON_WORLD_CLOSED
    notified = [f["character_id"] for call in notify.await_args_list for f in (call.args[0] or [])]
    assert notified == [CHAR]


@pytest.mark.asyncio
async def test_claim_lost_inside_the_payout_pays_nothing(wdb):
    """Our reservation went stale and somebody else closed the quest between our reserve and our claim
    (simulated concurrent close in a second session): no gold, no XP, own row failed, the winner stays."""
    await world_quest(wdb, reward_currency=50, reward_exp=20)
    Session = wdb.info["sessionmaker"]
    gold0 = await gold(wdb)
    original = crud.complete_quest_record

    async def close_first(session, *args, **kwargs):
        async with Session() as other:
            assert await quest_world.close_turn_in(other, quest_id=WORLD_Q, quest_title="Q", character_id=OTHER_CHAR,
                                                   cq_id=777, run_id=None, ending=None,
                                                   participant_ids=[OTHER_CHAR])
            await other.commit()
        return await original(session, *args, **kwargs)

    with _notify() as notify, patch.object(crud, "complete_quest_record", close_first):
        assert await refused(turn_in(wdb, WORLD_Q)) == (409, quest_world.MSG_BEATEN)
    assert await gold(wdb) == gold0
    assert await scalar(wdb, "SELECT COUNT(*) FROM econ_operations WHERE idempotency_key LIKE 'quest_reward:%'") == 0
    assert await status(wdb, WORLD_Q) == "failed"
    assert await fail_reason(wdb, WORLD_Q) == "world_closed"
    row = await state(wdb)
    assert (row[0], row[2]) == ("closed", OTHER_CHAR)
    assert await scalar(wdb, "SELECT COUNT(*) FROM world_events WHERE event_type = 'world_quest_closed'") == 1
    assert notify.await_count == 1


@pytest.mark.asyncio
async def test_own_reservation_is_refreshed_and_fresh_one_is_not_stolen(wdb):
    await world_quest(wdb)
    now = datetime.utcnow()
    assert await quest_world.reserve(wdb, WORLD_Q, 601, now=now) is True
    assert await quest_world.reserve(wdb, WORLD_Q, 601, now=now + timedelta(seconds=5)) is True  # double click
    # one second before the TTL runs out — still held
    almost = now + timedelta(seconds=5 + quest_world.RESERVATION_TTL_SECONDS - 1)
    assert await quest_world.reserve(wdb, WORLD_Q, 602, now=almost) is False
    # a reservation without a timestamp (manual edit / crash) is stealable
    await wdb.execute(text("UPDATE world_quest_states SET reserved_at = NULL WHERE quest_id = :q"), {"q": WORLD_Q})
    await wdb.commit()
    assert await quest_world.reserve(wdb, WORLD_Q, 602) is True
    assert (await quest_world.state_of(wdb, WORLD_Q))["reserved_cq_id"] == 602
    # releasing someone else's reservation does nothing
    await quest_world.release(wdb, WORLD_Q, 601)
    assert (await quest_world.state_of(wdb, WORLD_Q))["status"] == "reserved"
    # nothing reserves a closed quest
    await _close(wdb)
    assert await quest_world.reserve(wdb, WORLD_Q, 602) is False


@pytest.mark.asyncio
async def test_claim_refusal_404_gives_the_reservation_back(wdb):
    await world_quest(wdb)
    with _notify(), patch.object(crud, "complete_quest_record", AsyncMock(return_value=False)):
        assert await refused(turn_in(wdb, WORLD_Q)) == (404, "Активный квест не найден")
    assert (await state(wdb))[0] == "open"
    assert await scalar(wdb, "SELECT reserved_cq_id FROM world_quest_states WHERE quest_id = :q", q=WORLD_Q) is None


@pytest.mark.asyncio
async def test_expired_timed_turn_in_gives_the_reservation_back(wdb):
    await world_quest(wdb)
    await wdb.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = :q"),
                      {"d": datetime.utcnow() + timedelta(hours=1), "q": WORLD_Q})
    await wdb.commit()
    with _notify(), patch.object(crud, "reserve_turn_in", AsyncMock(return_value=False)), \
            patch.object(main, "_refresh_quests", AsyncMock()):
        with pytest.raises(HTTPException) as exc:
            await turn_in(wdb, WORLD_Q)
    assert exc.value.status_code in (404, 409)
    assert (await state(wdb))[0] == "open"


@pytest.mark.asyncio
async def test_wrong_place_refusal_never_reserves(wdb):
    await world_quest(wdb, turn_in_mode="npc")
    with _notify():
        status_code, _ = await refused(turn_in(wdb, WORLD_Q, npc_id=None))
    assert status_code == 409
    st = await quest_world.state_of(wdb, WORLD_Q)
    assert (st["status"], st["reserved_cq_id"]) == ("open", None)


@pytest.mark.asyncio
async def test_party_run_wins_as_a_whole(wdb):
    from test_quest_party_qa import _accept, _party, _rows, _turn_in
    qid = await create_quest(wdb, None, [obj("kill_mob_any", count=1, description="Облава")], is_party=True,
                             is_world=True, title="Облава", reward_currency=30)
    await _party(wdb, CHAR, OTHER_CHAR)
    await _accept(wdb, qid)
    await batch(wdb, [{"character_id": CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1,
                       "meta": {}}])
    result = await _turn_in(wdb, qid)
    assert sorted(r["character_id"] for r in result["party_rewards"]) == [CHAR, OTHER_CHAR]
    rows = await _rows(wdb, qid)
    assert {c: v[1] for c, v in rows.items()} == {CHAR: "completed", OTHER_CHAR: "completed"}
    st = await quest_world.state_of(wdb, qid)
    assert st["status"] == "closed" and st["winner_party_run_id"] is not None
    assert st["winner_character_id"] == CHAR
    raw = await scalar(wdb, "SELECT participant_ids FROM world_events WHERE quest_id = :q", q=qid)
    assert sorted(json.loads(raw)) == [CHAR, OTHER_CHAR]
    page = await quest_world.admin_world_quests(wdb, "closed")
    assert sorted(page["items"][0]["party_member_names"]) == sorted(["Ашари", "Чужой"])


# ═══════════════════════════════════════════════════════════════════════ failure never closes the world

@pytest.mark.asyncio
async def test_abandon_and_timeout_keep_the_world_quest_open(wdb):
    await world_quest(wdb, retry_cooldown_minutes=60)
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    await crud.abandon_quest(wdb, CHAR, WORLD_Q)
    await quest_failure.fail_rows(wdb, [601], quest_failure.REASON_TIMEOUT, quest_failure.TEXT_TIMEOUT,
                                  now=datetime.utcnow())
    await wdb.commit()
    wdb.expunge_all()
    st = await quest_world.state_of(wdb, WORLD_Q)
    assert st["status"] == "open"
    assert await scalar(wdb, "SELECT world_closed_at FROM quests WHERE id = :q", q=WORLD_Q) is None
    listed = await crud.get_available_quests_for_npc(wdb, NPC, THIRD)
    assert WORLD_Q in [q["id"] for q in listed]  # free for the others


@pytest.mark.asyncio
async def test_world_reasons_carry_no_cooldown_and_never_final(wdb):
    await world_quest(wdb, fail_is_final=True, retry_cooldown_minutes=600)
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    await holder(wdb, 602, WORLD_Q, THIRD)
    with _notify():
        await turn_in(wdb, WORLD_Q)  # CHAR wins; OTHER / THIRD fail world_closed
    assert await fail_reason(wdb, 601) == "world_closed"
    # target_gone counts the same way
    await wdb.execute(text("UPDATE character_quests SET fail_reason = 'target_gone' WHERE id = 602"))
    await wdb.commit()
    assert await quest_failure.last_failures(wdb, OTHER_CHAR) == {}
    assert await quest_failure.last_failures(wdb, THIRD) == {}
    await quest_world.admin_reset_quest(wdb, WORLD_Q, 1)
    wdb.expunge_all()
    cards = {q["id"]: q for q in await crud.get_available_quests_for_npc(wdb, NPC, OTHER_CHAR)}
    assert cards[WORLD_Q]["player_status"] == "available"
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        row = await crud.accept_quest(wdb, WORLD_Q, OTHER_CHAR)
    assert row.status == "active"


# ═══════════════════════════════════════════════════════════════════════════════ visibility

async def _mark_closed(db, qid=WORLD_Q):
    await db.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                     {"now": datetime.utcnow(), "q": qid})
    await db.commit()
    db.expunge_all()


@pytest.mark.asyncio
async def test_dead_target_quest_visible_only_to_its_holder(wdb):
    await quest(wdb, 510, [(5101, "kill_mob", MOB, 1, False)])  # CHAR holds it
    await death(wdb, killers=[CHAR])
    mine = {q["id"]: q for q in await crud.get_available_quests_for_npc(wdb, NPC, CHAR)}
    assert mine[510]["player_status"] == "active"
    assert 510 not in [q["id"] for q in await crud.get_available_quests_for_npc(wdb, NPC, THIRD)]
    assert await quest_world.dead_target_quest_ids(wdb, [510]) == {510}


@pytest.mark.asyncio
async def test_later_stage_target_does_not_hide_the_quest(wdb):
    qid = await create_quest(wdb, [{"title": "Тропа", "is_ending": False, "sort_order": 0},
                                   {"title": "Логово", "is_ending": True, "sort_order": 1}],
                             [obj("kill_mob_any", 0, count=1, description="Тропа"),
                              obj("kill_mob", 1, target=MOB, count=1, description="Змей")],
                             is_world=True, title="Поход")
    await death(wdb, killers=[OTHER_CHAR])
    assert await quest_world.dead_target_quest_ids(wdb, [qid]) == set()
    listed = await crud.get_available_quests_for_npc(wdb, NPC, THIRD)
    assert qid in [q["id"] for q in listed]
    # nobody holds it, but only a later stage asks for the kill — the sync keeps it open
    death_id = await scalar(wdb, "SELECT MAX(id) FROM unique_mob_deaths")
    await quest_world.sync_unique_death(wdb, death_id)
    assert (await quest_world.state_of(wdb, qid))["status"] == "open"


@pytest.mark.asyncio
async def test_closed_quest_hidden_on_boards(wdb):
    conn = await wdb.connection()
    await conn.run_sync(models.QuestBoard.__table__.create, checkfirst=True)
    wdb.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True))
    await wdb.commit()
    await world_quest(wdb, active=False, npc_id=None, source_type="board", board_id=BOARD)
    await quest(wdb, 511, [(5111, "kill_mob", MOB, 1, False)], active=False, npc_id=None, source_type="board",
                board_id=BOARD)
    assert sorted(q.id for q in await crud.active_board_quests(wdb, [BOARD])) == [WORLD_Q, 511]
    await _mark_closed(wdb)
    assert [q.id for q in await crud.active_board_quests(wdb, [BOARD])] == [511]
    # a «Разыскивается» poster of a dead unique leaves the board cards
    await death(wdb, killers=[OTHER_CHAR])
    cards = await crud._quest_cards(wdb, await crud.active_board_quests(wdb, [BOARD]), THIRD, datetime.utcnow(),
                                    board_fields=True)
    assert cards == []


@pytest.mark.asyncio
async def test_closed_quest_note_is_not_readable_and_shows_no_card(wdb):
    await world_quest(wdb, active=False, npc_id=None, source_type="item")
    wdb.add(models.QuestSourceItem(quest_id=WORLD_Q, item_id=HERB))
    await wdb.commit()
    await bag(wdb, HERB, 1, char=THIRD)
    assert await quest_sources.readable_item_ids(wdb, THIRD) == [HERB]
    await _mark_closed(wdb)
    assert await quest_sources.readable_item_ids(wdb, THIRD) == []
    view = await quest_sources.read_item(wdb, THIRD, HERB)  # reading still works, nothing to take
    assert view["quest"] is None and view["consume_item"] is False


@pytest.mark.asyncio
async def test_dead_target_note_is_not_readable(wdb):
    await quest(wdb, 512, [(5121, "kill_mob", MOB, 1, False)], active=False, npc_id=None, source_type="item")
    wdb.add(models.QuestSourceItem(quest_id=512, item_id=HERB))
    await wdb.commit()
    await bag(wdb, HERB, 1, char=THIRD)
    await death(wdb, killers=[OTHER_CHAR])
    assert await quest_sources.readable_item_ids(wdb, THIRD) == []


@pytest.mark.asyncio
async def test_closed_quest_is_no_discovery(wdb):
    await world_quest(wdb, active=False, npc_id=None, source_type="place", place_location_id=LOC_A,
                      discovery_text="Следы змея", discovery_hidden_until_met=False)
    found = await quest_sources.visible_discoveries(wdb, THIRD, LOC_A)
    assert [int(e["quest"].id) for e in found] == [WORLD_Q]
    assert found[0]["card"]["is_world"] is True
    await _mark_closed(wdb)
    assert await quest_sources.visible_discoveries(wdb, THIRD, LOC_A) == []


@pytest.mark.asyncio
async def test_take_conditions_hide_a_secret_discovery_until_met(wdb):
    await quest(wdb, 513, [(5131, "kill_mob_any", None, 1, False)], active=False, npc_id=None, source_type="place",
                place_location_id=LOC_A, discovery_text="Пепелище", discovery_hidden_until_met=True,
                take_conditions=[{"kind": "unique_mob_dead", "mob_template_id": MOB}])
    assert await quest_sources.visible_discoveries(wdb, THIRD, LOC_A) == []
    await death(wdb, killers=[OTHER_CHAR])
    found = await quest_sources.visible_discoveries(wdb, THIRD, LOC_A)
    assert [int(e["quest"].id) for e in found] == [513] and found[0]["takeable"] is True


@pytest.mark.asyncio
async def test_gm_offer_hidden_after_close_and_revoked_by_the_win(wdb):
    await world_quest(wdb)
    body = schemas.QuestAssignRequest(character_ids=[THIRD], mode="offer")
    await quest_assign.assign(wdb, WORLD_Q, body, 1, main._accept_and_notify, AsyncMock())
    assert len((await quest_assign.list_offers(wdb, THIRD))["offers"]) == 1
    with _notify():
        await turn_in(wdb, WORLD_Q)
    wdb.expunge_all()
    assert (await quest_assign.list_offers(wdb, THIRD))["offers"] == []
    row = (await wdb.execute(text("SELECT status, fail_reason, revoked_by_user_id FROM quest_assignments "
                                  "WHERE quest_id = :q"), {"q": WORLD_Q})).first()
    assert tuple(row) == ("revoked", quest_world.OFFER_REVOKED_REASON, None)


@pytest.mark.asyncio
async def test_gm_cannot_assign_a_dead_target_quest(wdb):
    await quest(wdb, 514, [(5141, "kill_mob", MOB, 1, False)], active=False)
    await death(wdb, killers=[OTHER_CHAR])
    body = schemas.QuestAssignRequest(character_ids=[THIRD], mode="direct", ignore_requirements=True)
    assert await refused(quest_assign.assign(wdb, 514, body, 1, main._accept_and_notify, AsyncMock())) == (
        409, quest_world.MSG_TARGET_DEAD)


@pytest.mark.asyncio
async def test_gm_offer_of_a_dead_target_quest_is_hidden(wdb):
    """Review fix (§3.4): an offer of an ordinary quest whose first unique target died is hidden like a closed
    world quest's, not shown as «недоступно»."""
    await quest(wdb, 522, [(5221, "kill_mob", MOB, 1, False)], active=False)
    body = schemas.QuestAssignRequest(character_ids=[THIRD], mode="offer")
    await quest_assign.assign(wdb, 522, body, 1, main._accept_and_notify, AsyncMock())
    assert [o["quest_id"] for o in (await quest_assign.list_offers(wdb, THIRD))["offers"]] == [522]
    death_id = await death(wdb, killers=[OTHER_CHAR])
    assert (await quest_assign.list_offers(wdb, THIRD))["offers"] == []
    await wdb.execute(text("UPDATE unique_mob_deaths SET reset_at = :now WHERE id = :d"),
                      {"now": datetime.utcnow(), "d": death_id})  # the admin reset brings the offer back
    await wdb.commit()
    assert [o["quest_id"] for o in (await quest_assign.list_offers(wdb, THIRD))["offers"]] == [522]


@pytest.mark.asyncio
async def test_unlock_push_skips_gone_quests(wdb):
    await quest(wdb, 520, active=False)
    await wdb.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status, completed_at) "
                           "VALUES (5200, :c, 520, 'completed', :at)"), {"c": CHAR, "at": datetime.utcnow()})
    await world_quest(wdb, active=False)
    await quest(wdb, 521, [(5211, "kill_mob", MOB, 1, False)], active=False)
    for dep in (WORLD_Q, 521):
        wdb.add(models.QuestPrerequisite(quest_id=dep, required_quest_id=520))
    await wdb.commit()
    msgs = await quest_notify.build_unlock_messages(wdb, CHAR, 520)
    assert sorted(m["quest_id"] for m in msgs) == [WORLD_Q, 521]
    await _mark_closed(wdb)
    await death(wdb, killers=[OTHER_CHAR])
    assert await quest_notify.build_unlock_messages(wdb, CHAR, 520) == []


# ═══════════════════════════════════════════════════════════════════════════════ unique-mob sync

@pytest.mark.asyncio
async def test_party_run_with_a_killer_is_spared(wdb):
    from test_quest_party_qa import _accept, _party, _rows
    qid = await create_quest(wdb, None, [obj("kill_mob", target=MOB, count=1, description="Змей")], is_party=True,
                             title="Змеиная охота")
    await _party(wdb, CHAR, OTHER_CHAR)
    await _accept(wdb, qid)
    death_id = await death(wdb, killers=[OTHER_CHAR])  # the member killed it, not the leader
    processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert processed is True and failures == []
    rows = await _rows(wdb, qid)
    assert {v[1] for v in rows.values()} == {"active"}
    done = await scalar(wdb, "SELECT MIN(is_completed) FROM character_quest_progress p JOIN character_quests cq "
                             "ON cq.id = p.character_quest_id WHERE cq.quest_id = :q", q=qid)
    assert done == 1  # the kill is mirrored to the whole run


@pytest.mark.asyncio
async def test_completed_kill_objective_is_not_failed(wdb):
    await quest(wdb, 515, [(5151, "kill_mob", MOB, 1, True)])  # CHAR already did it
    death_id = await death(wdb, killers=[OTHER_CHAR])
    _processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert failures == [] and await status(wdb, 515) == "active"


@pytest.mark.asyncio
async def test_reset_death_fails_nobody_and_unhides(wdb):
    await quest(wdb, 516, [(5161, "kill_mob", MOB, 1, False)])
    death_id = await death(wdb, killers=[OTHER_CHAR], reset=True)
    processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert processed is True and failures == []
    assert await status(wdb, 516) == "active"
    assert await quest_world.dead_target_quest_ids(wdb, [516]) == set()


@pytest.mark.asyncio
async def test_other_template_death_changes_nothing(wdb):
    await wdb.execute(text("INSERT INTO mob_templates (id, name) VALUES (:m, 'Волк')"), {"m": SECOND_MOB})
    await wdb.commit()
    await world_quest(wdb, objectives=[(5001, "kill_mob", MOB, 1, False)])
    death_id = await death(wdb, template=SECOND_MOB, killers=[OTHER_CHAR])
    _processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert failures == [] and (await state(wdb))[0] == "open"


@pytest.mark.asyncio
async def test_garbage_killers_json_is_tolerated(wdb):
    await world_quest(wdb, objectives=[(5001, "kill_mob", MOB, 1, False)])
    await wdb.execute(text("INSERT INTO unique_mob_deaths (mob_template_id, killer_character_ids, killed_at) "
                           "VALUES (:t, :k, :at)"), {"t": MOB, "k": "not json'; DROP TABLE quests; --",
                                                     "at": datetime.utcnow()})
    await wdb.commit()
    death_id = await scalar(wdb, "SELECT MAX(id) FROM unique_mob_deaths")
    processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert processed is True
    assert [f["character_quest_id"] for f in failures] == [WORLD_Q]  # no killers -> nobody is spared
    assert await scalar(wdb, "SELECT COUNT(*) FROM quests") >= 1


# ═══════════════════════════════════════════════════════════════════════════════ condition kinds

async def _results(db, records, char=CHAR):
    ctx = qr.RequirementContext(db, char)
    reqs = [qr.requirement_from_dict(r, qr.DIALOGUE_CONDITION_KINDS) for r in records]
    return [(r.met, r.text) for r in await qr.evaluate(ctx, reqs, dialogue=True)]


@pytest.mark.asyncio
async def test_not_texts_and_broken_refs(wdb):
    await world_quest(wdb, active=False, title="Змеиное логово")
    nots = [{"kind": "world_quest_closed", "quest_id": WORLD_Q, "not": True},
            {"kind": "unique_mob_dead", "mob_template_id": MOB, "not": True}]
    assert await _results(wdb, nots) == [(True, "ещё не свершилось: «Змеиное логово»"),
                                         (True, "«Древний змей» ещё жив")]
    broken = [{"kind": "world_quest_closed", "quest_id": 98765},
              {"kind": "world_quest_closed", "quest_id": 98765, "not": True},
              {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": 98765},
              {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": 98765, "not": True},
              {"kind": "unique_mob_dead", "mob_template_id": 98765},
              {"kind": "unique_mob_dead", "mob_template_id": 98765, "not": True}]
    assert [met for met, _ in await _results(wdb, broken)] == [False] * 6  # broken is unmet, `not` too


@pytest.mark.asyncio
async def test_ending_of_another_quest_is_broken(wdb):
    await world_quest(wdb, active=False)
    await quest(wdb, 517, active=False)
    foreign = models.QuestStage(quest_id=517, title="Чужой финал", is_ending=True, sort_order=0)
    wdb.add(foreign)
    await wdb.commit()
    res = await _results(wdb, [{"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": foreign.id,
                                "not": True}])
    assert res[0][0] is False


@pytest.mark.asyncio
async def test_other_ending_and_target_gone_close_are_not_the_ending(wdb):
    await world_quest(wdb, active=False, title="Змеиное логово")
    a = models.QuestStage(quest_id=WORLD_Q, title="Мир", is_ending=True, ending_title="Мир", sort_order=0)
    b = models.QuestStage(quest_id=WORLD_Q, title="Война", is_ending=True, ending_title="Война", sort_order=1)
    wdb.add_all([a, b])
    await wdb.commit()
    want_b = {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": b.id}
    await quest_world.close_turn_in(wdb, quest_id=WORLD_Q, quest_title="Змеиное логово", character_id=CHAR, cq_id=1,
                                    run_id=None, ending={"stage_id": a.id, "title": "Мир"}, participant_ids=[CHAR])
    await wdb.commit()
    res = await _results(wdb, [want_b, dict(want_b, **{"not": True})])
    assert res == [(False, "«Змеиное логово» завершилось: «Война»"),
                   (True, "«Змеиное логово» завершилось не так")]
    # closed by a death (no ending) — «свершилось» holds, no ending matches
    await wdb.execute(text("UPDATE world_quest_states SET closed_by = 'target_gone', ending_stage_id = NULL "
                           "WHERE quest_id = :q"), {"q": WORLD_Q})
    await wdb.commit()
    res = await _results(wdb, [{"kind": "world_quest_closed", "quest_id": WORLD_Q},
                               {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": a.id}])
    assert [m for m, _ in res] == [True, False]


@pytest.mark.asyncio
async def test_faction_world_quest_is_a_secret_event(wdb):
    await world_quest(wdb, active=False, title="Тайный сговор", faction_id=3)
    stage = models.QuestStage(quest_id=WORLD_Q, title="Финал", is_ending=True, ending_title="Тайна", sort_order=0)
    wdb.add(stage)
    await wdb.commit()
    res = await _results(wdb, [{"kind": "world_quest_closed", "quest_id": WORLD_Q},
                               {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": stage.id}])
    texts = [t for _, t in res]
    assert all("Тайный сговор" not in t and "Тайна" not in t for t in texts)
    assert texts[0] == "свершилось: секретное событие"


@pytest.mark.asyncio
async def test_take_conditions_gate_accept(wdb):
    await world_quest(wdb, active=False)
    await quest(wdb, 518, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": WORLD_Q},
                                                         {"kind": "unique_mob_dead", "mob_template_id": MOB,
                                                          "not": True}])
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        code, detail = await refused(crud.accept_quest(wdb, 518, THIRD))
    assert code == 403 and "Нужно" in detail
    await _close(wdb)
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        assert (await crud.accept_quest(wdb, 518, THIRD)).status == "active"


@pytest.mark.asyncio
async def test_take_condition_refs_are_validated_on_save(wdb):
    for bad in ([{"kind": "world_quest_closed", "quest_id": 98765}],
                [{"kind": "world_quest_ending", "quest_id": 1, "stage_id": 98765}]):
        with pytest.raises(HTTPException) as exc:
            await crud.create_quest(wdb, _payload(take_conditions=bad))
        assert exc.value.status_code in (404, 422)
        await wdb.rollback()
    with pytest.raises(Exception):  # > 10 records
        _payload(take_conditions=[{"kind": "unique_mob_dead", "mob_template_id": MOB}] * 11)


# ═══════════════════════════════════════════════════════════════════════════════ ending rep / fame

def test_ending_values_replace_even_with_zero():
    q = MagicMock(reputation_reward=10, fame_reward=50)
    assert crud.ending_reputation(q, {"is_ending": True, "reward_reputation": 0}) == 0
    assert crud.ending_fame(q, {"is_ending": True, "reward_fame": 0}) == 0
    # a non-ending stage never overrides; a missing key = the quest value
    assert crud.ending_reputation(q, {"is_ending": False, "reward_reputation": -99}) == 10
    assert crud.ending_fame(q, {"is_ending": True}) == 50
    assert crud.ending_reputation(q, {"is_ending": True, "reward_reputation": -2000}) == -2000


def test_ending_value_bounds():
    for bad in ({"reward_reputation": 2001}, {"reward_reputation": -2001}, {"reward_fame": -1},
                {"reward_fame": 1001}):
        with pytest.raises(Exception):
            schemas.QuestStageWrite(title="Финал", is_ending=True, **bad)
    ok = schemas.QuestStageWrite(title="Финал", is_ending=True, reward_reputation=None, reward_fame=None)
    assert (ok.reward_reputation, ok.reward_fame) == (None, None)


@pytest.mark.asyncio
async def test_turn_in_passes_the_ending_reputation(wdb):
    qid = await create_quest(wdb, [{"title": "Финал", "is_ending": True, "sort_order": 0, "ending_title": "Итог",
                                    "reward_reputation": -30, "reward_fame": 7}],
                             [obj("kill_mob_any", 0, count=1, description="Шаг")], reputation_reward=10,
                             fame_reward=100, title="Выбор")
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        await crud.accept_quest(wdb, qid, CHAR)
    await batch(wdb, [{"character_id": CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1,
                       "meta": {}}])
    after = AsyncMock(return_value=[])
    with _notify(), patch.object(main, "_after_quest_completion", after):
        result = await turn_in(wdb, qid)
    assert result["success"] is True
    kwargs = after.await_args.kwargs
    assert (kwargs["reputation_delta"], kwargs["fame_points"]) == (-30, 7)


# ═══════════════════════════════════════════════════════════════════════════════ weekly

def test_weekly_boundary_monday_midnight():
    sunday_late = datetime(2026, 12, 20, 23, 59)
    monday = datetime(2026, 12, 21, 0, 0)
    # seen on Monday 00:00: a completion on Sunday 23:59 no longer blocks, one at Monday 00:00 does
    day = crud.quest_day_start(monday)
    assert crud._completed_blocks("weekly", sunday_late, day) is False
    assert crud._completed_blocks("weekly", monday, day) is True
    # seen on Sunday 23:59: the same Sunday completion still blocks
    assert crud._completed_blocks("weekly", sunday_late, crud.quest_day_start(sunday_late)) is True
    assert crud.next_quest_week_start(monday).replace(tzinfo=None) == datetime(2026, 12, 28)
    assert crud.next_quest_week_start(sunday_late).replace(tzinfo=None) == monday
    # daily / repeatable / standard unchanged
    assert crud._completed_blocks("daily", sunday_late, day) is False
    assert crud._completed_blocks("repeatable", monday, day) is False
    assert crud._completed_blocks("standard", sunday_late, day) is True
    assert crud.available_again_after_completion("standard", monday) is None


@pytest.mark.asyncio
async def test_weekly_done_last_week_may_be_taken(wdb):
    await quest(wdb, 530, active=False, quest_type="weekly")
    last_week = crud.quest_week_start(datetime.utcnow()) - timedelta(minutes=1)
    await wdb.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, "
                           "completed_at) VALUES (531, :c, 530, 'completed', :at, :at)"), {"c": THIRD, "at": last_week})
    await wdb.commit()
    cards = {q["id"]: q for q in await crud.get_available_quests_for_npc(wdb, NPC, THIRD)}
    assert cards[530]["player_status"] == "available"
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        assert (await crud.accept_quest(wdb, 530, THIRD)).status == "active"


# ═══════════════════════════════════════════════════════════════════════════════ save validation

@pytest.mark.asyncio
@pytest.mark.parametrize("qtype", ["weekly", "repeatable", "daily"])
async def test_world_only_standard_on_create(wdb, qtype):
    with pytest.raises(HTTPException) as exc:
        await crud.create_quest(wdb, _payload(quest_type=qtype, is_world=True))
    assert (exc.value.status_code, exc.value.detail) == (422, quest_world.MSG_WORLD_ONLY_STANDARD)


@pytest.mark.asyncio
@pytest.mark.parametrize("qtype", [INJECTION, "WEEKLY", " weekly", "standard; DROP TABLE quests"])
async def test_injection_like_quest_type_is_422(wdb, qtype):
    with pytest.raises(HTTPException) as exc:
        await crud.create_quest(wdb, _payload(quest_type=qtype))
    assert exc.value.status_code == 422
    assert await scalar(wdb, "SELECT COUNT(*) FROM quests") == 0


@pytest.mark.asyncio
async def test_update_switches_are_validated(wdb):
    created = await crud.create_quest(wdb, _payload(is_world=True))
    qid = created.id
    wdb.expunge_all()
    for kw in ({"quest_type": "weekly"}, {"quest_type": "daily"}, {"quest_type": "repeatable"}):
        with pytest.raises(HTTPException) as exc:
            await edit(wdb, qid, **kw)
        assert (exc.value.status_code, exc.value.detail) == (422, quest_world.MSG_WORLD_ONLY_STANDARD)
        await wdb.rollback()
    with pytest.raises(HTTPException) as exc:
        await edit(wdb, qid, quest_type="monthly")
    assert exc.value.detail == crud.MSG_UNKNOWN_QUEST_TYPE
    await wdb.rollback()
    # switching the flag off and the type to weekly together is fine
    await edit(wdb, qid, is_world=False, quest_type="weekly")
    assert await scalar(wdb, "SELECT quest_type FROM quests WHERE id = :q", q=qid) == "weekly"
    # ...and the flag back on a weekly quest is refused
    with pytest.raises(HTTPException) as exc:
        await edit(wdb, qid, is_world=True)
    assert exc.value.status_code == 422
    await wdb.rollback()
    # a daily quest turned standard + world in one save gets its state row
    await edit(wdb, qid, is_world=True, quest_type="standard")
    assert (await quest_world.state_of(wdb, qid))["status"] == "open"


# ═══════════════════════════════════════════════════════════════════════════════ HTTP: auth / params

def _who(role="user", permissions=()):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"id": 42, "username": "tester", "role": role, "permissions": list(permissions)}
    return resp


AUTH = {"Authorization": "Bearer t"}


@pytest.mark.parametrize("method,url", [
    ("get", "/locations/admin/world/quests"),
    ("get", "/locations/admin/world/events"),
    ("post", "/locations/admin/world/quests/1/reset"),
])
def test_admin_world_routes_need_a_token(client, method, url):
    assert getattr(client, method)(url).status_code == 401


def test_admin_world_routes_reject_a_bad_token(client):
    with patch.object(auth_http.requests, "get", return_value=MagicMock(status_code=401)):
        assert client.get("/locations/admin/world/quests", headers=AUTH).status_code == 401


def test_admin_world_routes_reject_players_and_editors(client):
    with patch.object(auth_http.requests, "get", return_value=_who("user")):
        assert client.get("/locations/admin/world/quests", headers=AUTH).status_code == 403
        assert client.get("/locations/admin/world/events", headers=AUTH).status_code == 403
        assert client.post("/locations/admin/world/quests/1/reset", headers=AUTH).status_code == 403
    with patch.object(auth_http.requests, "get", return_value=_who("editor", ["quests:read"])):
        assert client.get("/locations/admin/world/quests", headers=AUTH).status_code == 403


def test_reset_needs_quests_progress(client):
    with patch.object(auth_http.requests, "get", return_value=_who("moderator", ["quests:read"])):
        assert client.post("/locations/admin/world/quests/1/reset", headers=AUTH).status_code == 403


@pytest.mark.parametrize("params", [
    {"status": "open' OR '1'='1"}, {"status": "closed; DROP TABLE quests"}, {"status": "OPEN"},
    {"page": 0}, {"page_size": 101}, {"page_size": 0},
])
def test_world_quests_filter_injection_is_422(client, params):
    with patch.object(auth_http.requests, "get", return_value=_who("admin")):
        assert client.get("/locations/admin/world/quests", params=params, headers=AUTH).status_code == 422


@pytest.mark.parametrize("params", [
    {"type": "unique_mob_killed' OR 1=1 --"}, {"type": "world_quest_closed; DROP TABLE world_events"},
    {"type": "bogus"}, {"page_size": 1000},
])
def test_world_events_filter_injection_is_422(client, params):
    with patch.object(auth_http.requests, "get", return_value=_who("admin")):
        assert client.get("/locations/admin/world/events", params=params, headers=AUTH).status_code == 422


def test_reset_with_non_int_id_is_422(client):
    with patch.object(auth_http.requests, "get", return_value=_who("admin", ["quests:progress"])):
        assert client.post("/locations/admin/world/quests/1%20OR%201=1/reset", headers=AUTH).status_code == 422


def test_internal_sync_route_token(client, monkeypatch):
    monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "secret-token")
    url = "/locations/quests/internal/world/unique-mob-sync"
    assert client.post(url, json={"death_id": 1}).status_code == 401
    assert client.post(url, json={"death_id": 1}, headers={"X-Internal-Token": "wrong"}).status_code == 401
    ok = {"X-Internal-Token": "secret-token"}
    assert client.post(url, json={"death_id": -1}, headers=ok).status_code == 422
    assert client.post(url, json={"death_id": "1 OR 1=1"}, headers=ok).status_code == 422
    monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "")
    assert client.post(url, json={"death_id": 1}, headers={"X-Internal-Token": ""}).status_code in (401, 503)
