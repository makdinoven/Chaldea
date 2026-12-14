"""FEAT-227 tasks #3/#4 — world quests and unique mobs (locations-service side).

The world race (reserve before the item take, close in the payout transaction, the losers fail «Вас
опередили» with the non-penalising ``world_closed``), visibility of a gone quest (lists, take, GM assign),
the unique-mob death sync (chronicle idempotency, ``target_gone`` for non-killers, the killer side keeps
going, an untaken world quest closes), the three new condition kinds, take conditions, per-ending
reputation / fame, the weekly quest type, the save validation and the admin world endpoints.

Real aiosqlite harness (`quest219_sqlite`) + the world tables and a ``unique_mob_deaths`` stand-in.
"""

import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_assign  # noqa: E402
import quest_failure  # noqa: E402
import quest_requirements as qr  # noqa: E402
import quest_world  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, MOB, NPC, OTHER_CHAR, bag, db, event_loop, quest, scalar, status, turn_in,
)

THIRD = 102
WORLD_Q = 500


# ------------------------------------------------------------------------------------------------- fixtures

@pytest_asyncio.fixture()
async def wdb(db):
    """The FEAT-219 harness + the world tables, mob names and character-service's death table."""
    conn = await db.connection()
    await conn.run_sync(lambda c: models.WorldQuestState.__table__.create(c))
    await conn.run_sync(lambda c: models.WorldEvent.__table__.create(c))
    await db.execute(text("ALTER TABLE mob_templates ADD COLUMN name TEXT"))
    await db.execute(text("UPDATE mob_templates SET name = 'Древний змей' WHERE id = :m"), {"m": MOB})
    await db.execute(text(
        "CREATE TABLE unique_mob_deaths (id INTEGER PRIMARY KEY AUTOINCREMENT, mob_template_id INTEGER NOT NULL, "
        "killer_character_ids TEXT, killed_at DATETIME, location_id INTEGER, battle_id INTEGER, "
        "reset_at DATETIME, reset_by_user_id INTEGER)"))
    await db.execute(text("INSERT INTO characters (id, name, user_id, level, current_location_id) "
                          "VALUES (:c, 'Третий', 7, 10, 1)"), {"c": THIRD})
    await db.execute(text("INSERT INTO character_attributes VALUES (:c, 1000, 0)"), {"c": THIRD})
    await db.commit()
    yield db


async def world_quest(db, qid=WORLD_Q, objectives=(), *, active=True, char=CHAR, **cols):
    await quest(db, qid, objectives, active=active, char=char, is_world=True, **cols)
    await quest_world.ensure_state(db, qid)
    await db.commit()


async def holder(db, cq_id, qid, char, objectives=()):
    """One more active row of `qid` (objectives = [(oid, target_count, done)])."""
    db.add(models.CharacterQuest(id=cq_id, character_id=char, quest_id=qid, status="active"))
    for oid, count, done in objectives:
        db.add(models.CharacterQuestProgress(character_quest_id=cq_id, objective_id=oid,
                                             current_count=count if done else 0, is_completed=done))
    await db.commit()


async def death(db, template=MOB, killers=(CHAR,), reset=False):
    import json
    result = await db.execute(text(
        "INSERT INTO unique_mob_deaths (mob_template_id, killer_character_ids, killed_at, location_id, reset_at) "
        "VALUES (:t, :k, :at, 1, :r)"),
        {"t": template, "k": json.dumps(list(killers)), "at": datetime.utcnow() - timedelta(minutes=1),
         "r": datetime.utcnow() if reset else None})
    await db.commit()
    return result.lastrowid


async def state(db, qid=WORLD_Q):
    return (await db.execute(text("SELECT status, closed_by, winner_character_id FROM world_quest_states "
                                  "WHERE quest_id = :q"), {"q": qid})).first()


async def fail_reason(db, cq_id):
    return await scalar(db, "SELECT fail_reason FROM character_quests WHERE id = :i", i=cq_id)


def _notify():
    return patch.object(main.quest_notify, "notify_failures", AsyncMock())


# ------------------------------------------------------------------------------------------- the world race

@pytest.mark.asyncio
async def test_solo_win_closes_the_quest_and_fails_the_others(wdb):
    await world_quest(wdb, title="Змеиное логово")
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    with _notify() as notify:
        result = await turn_in(wdb, WORLD_Q)
    assert result["success"] is True
    row = await state(wdb)
    assert (row[0], row[1], row[2]) == ("closed", "turn_in", CHAR)
    assert await scalar(wdb, "SELECT world_closed_at IS NOT NULL FROM quests WHERE id = :q", q=WORLD_Q) == 1
    assert await status(wdb, WORLD_Q) == "completed"
    assert await status(wdb, 601) == "failed"
    assert await fail_reason(wdb, 601) == quest_failure.REASON_WORLD_CLOSED
    # the loser is notified, never a global announcement
    notified = [f for call in notify.await_args_list for f in (call.args[0] or [])]
    assert [f["character_id"] for f in notified] == [OTHER_CHAR]
    events = (await wdb.execute(text("SELECT event_type, quest_title, character_name FROM world_events"))).fetchall()
    assert [tuple(e) for e in events] == [("world_quest_closed", "Змеиное логово", "Ашари")]


@pytest.mark.asyncio
async def test_world_closed_is_not_penalising():
    assert quest_failure.REASON_WORLD_CLOSED in quest_failure.FAIL_REASONS
    assert quest_failure.REASON_TARGET_GONE in quest_failure.FAIL_REASONS
    assert quest_failure.REASON_WORLD_CLOSED not in quest_failure.PENALISING_REASONS
    assert quest_failure.REASON_TARGET_GONE not in quest_failure.PENALISING_REASONS
    assert quest_failure.failure_detail({"reason": "world_closed", "fail_text": quest_failure.TEXT_WORLD_CLOSED}) \
        == "Вас опередили: дело уже сделано"


@pytest.mark.asyncio
async def test_closed_quest_turn_in_is_beaten_and_fails_own_row(wdb):
    await world_quest(wdb)
    # closed by somebody else; the safety net never ran for this row
    await wdb.execute(text("UPDATE world_quest_states SET status = 'closed', closed_by = 'turn_in' "
                           "WHERE quest_id = :q"), {"q": WORLD_Q})
    await wdb.commit()
    with _notify(), patch.object(main, "_refresh_quests", AsyncMock()):
        with pytest.raises(HTTPException) as exc:
            await turn_in(wdb, WORLD_Q)
    assert exc.value.status_code == 409
    assert exc.value.detail == quest_world.MSG_BEATEN
    assert await status(wdb, WORLD_Q) == "failed"
    assert await fail_reason(wdb, WORLD_Q) == "world_closed"


@pytest.mark.asyncio
async def test_reserved_by_another_turn_in_is_busy_and_changes_nothing(wdb):
    await world_quest(wdb)
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    assert await quest_world.reserve(wdb, WORLD_Q, 601) is True
    with _notify():
        with pytest.raises(HTTPException) as exc:
            await turn_in(wdb, WORLD_Q)
    assert exc.value.status_code == 409 and exc.value.detail == quest_world.MSG_BUSY
    assert await status(wdb, WORLD_Q) == "active"
    assert (await state(wdb))[0] == "reserved"


@pytest.mark.asyncio
async def test_stale_reservation_is_taken_over(wdb):
    await world_quest(wdb)
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR)
    old = datetime.utcnow() - timedelta(seconds=quest_world.RESERVATION_TTL_SECONDS + 5)
    await wdb.execute(text("UPDATE world_quest_states SET status = 'reserved', reserved_cq_id = 601, "
                           "reserved_at = :at WHERE quest_id = :q"), {"at": old, "q": WORLD_Q})
    await wdb.commit()
    with _notify():
        result = await turn_in(wdb, WORLD_Q)
    assert result["success"] is True
    assert (await state(wdb))[0] == "closed"


@pytest.mark.asyncio
async def test_refusal_after_reservation_gives_it_back(wdb):
    # the reservation comes BEFORE the item take; the take refuses -> the reservation is given back
    await world_quest(wdb, objectives=[(5001, "collect", 31, 1, True)])
    await bag(wdb, 31, 1)
    with _notify(), patch.object(main, "_take_items_from_bag",
                                 AsyncMock(side_effect=HTTPException(status_code=400, detail="Не хватает"))):
        with pytest.raises(HTTPException) as exc:
            await turn_in(wdb, WORLD_Q)
    assert exc.value.status_code == 400
    assert (await state(wdb))[0] == "open"
    assert await status(wdb, WORLD_Q) == "active"


@pytest.mark.asyncio
async def test_close_turn_in_claims_once(wdb):
    await world_quest(wdb)
    first = await quest_world.close_turn_in(wdb, quest_id=WORLD_Q, quest_title="Q", character_id=CHAR, cq_id=1,
                                            run_id=None, ending=None, participant_ids=[CHAR])
    second = await quest_world.close_turn_in(wdb, quest_id=WORLD_Q, quest_title="Q", character_id=OTHER_CHAR,
                                             cq_id=2, run_id=None, ending=None, participant_ids=[OTHER_CHAR])
    await wdb.commit()
    assert (first, second) == (True, False)
    assert (await state(wdb))[2] == CHAR


@pytest.mark.asyncio
async def test_safety_net_fails_holders_of_a_closed_quest(wdb):
    await world_quest(wdb)
    await wdb.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                      {"now": datetime.utcnow(), "q": WORLD_Q})
    await wdb.commit()
    failures = await quest_world.fail_closed_holders(wdb)
    await wdb.commit()
    assert [f["character_quest_id"] for f in failures] == [WORLD_Q]
    assert await fail_reason(wdb, WORLD_Q) == "world_closed"


# ------------------------------------------------------------------------------------------- visibility

@pytest.mark.asyncio
async def test_closed_world_quest_is_hidden_and_cannot_be_taken(wdb):
    await world_quest(wdb, active=False)
    listed = await crud.get_available_quests_for_npc(wdb, NPC, THIRD)
    assert WORLD_Q in [q["id"] for q in listed]
    await wdb.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                      {"now": datetime.utcnow(), "q": WORLD_Q})
    await wdb.commit()
    wdb.expunge_all()
    listed = await crud.get_available_quests_for_npc(wdb, NPC, THIRD)
    assert WORLD_Q not in [q["id"] for q in listed]
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        with pytest.raises(HTTPException) as exc:
            await crud.accept_quest(wdb, WORLD_Q, THIRD)
    assert exc.value.status_code == 409 and exc.value.detail == quest_world.MSG_GONE


@pytest.mark.asyncio
async def test_gm_cannot_assign_a_closed_world_quest(wdb):
    await world_quest(wdb, active=False)
    await wdb.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                      {"now": datetime.utcnow(), "q": WORLD_Q})
    await wdb.commit()
    wdb.expunge_all()
    body = schemas.QuestAssignRequest(character_ids=[THIRD], mode="direct", ignore_requirements=True)
    with pytest.raises(HTTPException) as exc:
        await quest_assign.assign(wdb, WORLD_Q, body, 1, main._accept_and_notify, AsyncMock())
    assert exc.value.status_code == 409 and exc.value.detail == quest_world.MSG_ASSIGN_CLOSED


@pytest.mark.asyncio
async def test_dead_unique_target_hides_an_untaken_quest(wdb):
    await quest(wdb, 510, [(5101, "kill_mob", MOB, 1, False)], active=False)
    await death(wdb, killers=[OTHER_CHAR])
    listed = await crud.get_available_quests_for_npc(wdb, NPC, THIRD)
    assert 510 not in [q["id"] for q in listed]
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        with pytest.raises(HTTPException) as exc:
            await crud.accept_quest(wdb, 510, THIRD)
    assert exc.value.detail == quest_world.MSG_TARGET_DEAD


# ------------------------------------------------------------------------------------------- unique mobs

@pytest.mark.asyncio
async def test_death_sync_fails_non_killers_and_closes_an_untaken_world_quest(wdb):
    await world_quest(wdb, objectives=[(5001, "kill_mob", MOB, 1, False)])
    death_id = await death(wdb, killers=[OTHER_CHAR])
    processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert processed is True
    assert [f["character_quest_id"] for f in failures] == [WORLD_Q]
    assert await fail_reason(wdb, WORLD_Q) == "target_gone"
    row = await state(wdb)
    assert (row[0], row[1], row[2]) == ("closed", "target_gone", OTHER_CHAR)
    types = sorted(r[0] for r in (await wdb.execute(text("SELECT event_type FROM world_events"))).fetchall())
    assert types == ["unique_mob_killed", "world_quest_closed"]
    # idempotent
    again = await quest_world.sync_unique_death(wdb, death_id)
    assert again == (False, [])
    assert await scalar(wdb, "SELECT COUNT(*) FROM world_events") == 2


@pytest.mark.asyncio
async def test_killer_keeps_the_world_quest_and_can_win(wdb):
    await world_quest(wdb, objectives=[(5001, "kill_mob", MOB, 1, False)])
    await holder(wdb, 601, WORLD_Q, OTHER_CHAR, [(5001, 1, False)])
    death_id = await death(wdb, killers=[CHAR])
    processed, failures = await quest_world.sync_unique_death(wdb, death_id)
    assert processed is True
    assert [f["character_quest_id"] for f in failures] == [601]
    assert await status(wdb, WORLD_Q) == "active"
    assert await scalar(wdb, "SELECT is_completed FROM character_quest_progress WHERE character_quest_id = :c",
                        c=WORLD_Q) == 1
    assert (await state(wdb))[0] == "open"  # the killer still holds it


@pytest.mark.asyncio
async def test_reset_is_chronicled_once_and_unknown_death_is_ignored(wdb):
    death_id = await death(wdb, killers=[CHAR], reset=True)
    assert (await quest_world.sync_unique_death(wdb, death_id))[0] is True
    assert (await quest_world.sync_unique_death(wdb, death_id))[0] is False
    types = sorted(r[0] for r in (await wdb.execute(text("SELECT event_type FROM world_events"))).fetchall())
    assert types == ["unique_mob_killed", "unique_mob_reset"]
    assert await quest_world.sync_unique_death(wdb, 999999) == (False, [])


@pytest.mark.asyncio
async def test_reconcile_picks_up_lost_nudges(wdb):
    await death(wdb, killers=[CHAR])
    failures = await quest_world.reconcile_deaths(wdb.info["sessionmaker"])
    assert failures == []
    assert await scalar(wdb, "SELECT COUNT(*) FROM world_events WHERE event_type = 'unique_mob_killed'") == 1
    await quest_world.reconcile_deaths(wdb.info["sessionmaker"])
    assert await scalar(wdb, "SELECT COUNT(*) FROM world_events") == 1


@pytest.mark.asyncio
async def test_missing_death_table_reads_as_alive(db):
    assert await quest_world.open_deaths(db) == {}


@pytest.mark.asyncio
async def test_internal_sync_route_notifies_failures(wdb):
    await world_quest(wdb, objectives=[(5001, "kill_mob", MOB, 1, False)])
    death_id = await death(wdb, killers=[OTHER_CHAR])
    with patch.object(main.quest_notify, "notify_failures", AsyncMock()) as notify:
        result = await main.unique_mob_sync_internal(body=schemas.UniqueMobSyncRequest(death_id=death_id),
                                                     session=wdb)
    assert result == {"ok": True, "processed": True}
    assert notify.await_count == 1
    with pytest.raises(ValidationError):
        schemas.UniqueMobSyncRequest(death_id=0)


def test_routes_are_registered_with_their_guards():
    paths = {(r.path, tuple(sorted(r.methods))) for r in main.app.routes if hasattr(r, "methods")}
    assert ("/locations/admin/world/quests", ("GET",)) in paths
    assert ("/locations/admin/world/quests/{quest_id}/reset", ("POST",)) in paths
    assert ("/locations/admin/world/events", ("GET",)) in paths
    assert ("/locations/quests/internal/world/unique-mob-sync", ("POST",)) in paths
    route = next(r for r in main.app.routes if getattr(r, "path", "") ==
                 "/locations/quests/internal/world/unique-mob-sync")
    assert any(d.call is main.verify_internal_token for d in route.dependant.dependencies)


# ------------------------------------------------------------------------------------------- conditions

async def _results(db, records, char=CHAR):
    ctx = qr.RequirementContext(db, char)
    reqs = [qr.requirement_from_dict(r, qr.DIALOGUE_CONDITION_KINDS) for r in records]
    return [(r.met, r.text) for r in await qr.evaluate(ctx, reqs, dialogue=True)]


@pytest.mark.asyncio
async def test_world_condition_kinds(wdb):
    await world_quest(wdb, active=False, title="Змеиное логово")
    stage = models.QuestStage(quest_id=WORLD_Q, title="Финал", is_ending=True, ending_title="Змей пал",
                              sort_order=0)
    wdb.add(stage)
    await wdb.commit()
    closed = {"kind": "world_quest_closed", "quest_id": WORLD_Q}
    ending = {"kind": "world_quest_ending", "quest_id": WORLD_Q, "stage_id": stage.id}
    mob = {"kind": "unique_mob_dead", "mob_template_id": MOB}
    # dialogue texts name the state; `met` says whether it holds
    assert await _results(wdb, [closed, ending, mob]) == [
        (False, "свершилось: «Змеиное логово»"),
        (False, "«Змеиное логово» завершилось: «Змей пал»"),
        (False, "повержен «Древний змей»")]
    await quest_world.close_turn_in(wdb, quest_id=WORLD_Q, quest_title="Змеиное логово", character_id=CHAR,
                                    cq_id=1, run_id=None, ending={"stage_id": stage.id, "title": "Змей пал"},
                                    participant_ids=[CHAR])
    await wdb.commit()
    await death(wdb)
    results = await _results(wdb, [closed, ending, mob, dict(mob, **{"not": True})])
    assert results[:3] == [
        (True, "свершилось: «Змеиное логово»"),
        (True, "«Змеиное логово» завершилось: «Змей пал»"),
        (True, "повержен «Древний змей»")]
    assert results[3][0] is False  # `not` honoured


def test_world_kinds_in_the_schema():
    for kind in ("world_quest_closed", "world_quest_ending", "unique_mob_dead"):
        assert kind in schemas.DIALOGUE_CONDITION_KINDS
        assert kind in schemas.FAIL_CONDITION_KINDS
        assert kind in qr.FAIL_CONDITION_KINDS
        assert kind not in qr.FAIL_PERSONAL_KINDS
    with pytest.raises(ValueError):
        schemas.normalize_dialogue_condition({"kind": "unique_mob_dead"}, schemas.DIALOGUE_CONDITION_KINDS)


@pytest.mark.asyncio
async def test_take_conditions_gate_the_quest(wdb):
    await quest(wdb, 520, active=False, take_conditions=[{"kind": "unique_mob_dead", "mob_template_id": MOB}])
    q = await crud.get_quest_by_id(wdb, 520)
    results = (await crud.quest_requirement_results(wdb, THIRD, [q]))[520]
    assert [r.met for r in results][-1] is False
    await death(wdb)
    results = (await crud.quest_requirement_results(wdb, THIRD, [q]))[520]
    assert [r.met for r in results][-1] is True


# ------------------------------------------------------------------------------------------- rewards / types

def test_ending_reputation_and_fame_replace_the_quest_values():
    q = SimpleNamespace(reputation_reward=10, fame_reward=None)
    assert crud.ending_reputation(q, None) == 10
    assert crud.ending_reputation(q, {"is_ending": True, "reward_reputation": -50}) == -50
    assert crud.ending_reputation(q, {"is_ending": True, "reward_reputation": None}) == 10
    assert crud.ending_fame(q, {"is_ending": True, "reward_fame": 7}) == 7
    assert crud.ending_fame(q, {"is_ending": True, "reward_fame": None}) is None


def test_ending_reward_only_on_endings():
    with pytest.raises(ValidationError):
        schemas.QuestStageWrite(title="Шаг", is_ending=False, reward_reputation=5)
    ok = schemas.QuestStageWrite(title="Финал", is_ending=True, reward_reputation=-5, reward_fame=3)
    assert (ok.reward_reputation, ok.reward_fame) == (-5, 3)
    with pytest.raises(ValidationError):
        schemas.QuestStageWrite(title="Финал", is_ending=True, reward_reputation=5000)


def test_weekly_boundaries():
    wednesday = datetime(2026, 12, 16, 15, 0)
    assert crud.quest_week_start(wednesday) == datetime(2026, 12, 14)
    assert crud.quest_week_start(datetime(2026, 12, 20, 23, 59)) == datetime(2026, 12, 14)
    assert crud.quest_week_start(datetime(2026, 12, 21, 0, 0)) == datetime(2026, 12, 21)
    again = crud.available_again_after_completion("weekly", wednesday)
    assert again.replace(tzinfo=None) == datetime(2026, 12, 21)
    day_start = crud.quest_day_start(wednesday)
    assert crud._completed_blocks("weekly", datetime(2026, 12, 14, 0, 1), day_start) is True
    assert crud._completed_blocks("weekly", datetime(2026, 12, 13, 23, 59), day_start) is False
    assert crud._completed_blocks("weekly", None, day_start) is False


@pytest.mark.asyncio
async def test_weekly_take_message(wdb):
    await quest(wdb, 530, active=False, quest_type="weekly")
    await wdb.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, "
                           "completed_at) VALUES (531, :c, 530, 'completed', :at, :at)"),
                      {"c": THIRD, "at": datetime.utcnow()})
    await wdb.commit()
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        with pytest.raises(HTTPException) as exc:
            await crud.accept_quest(wdb, 530, THIRD)
    assert exc.value.detail == crud.MSG_WEEKLY_DONE


def _payload(**kw):
    data = dict(npc_id=NPC, title="Новое", description="", quest_type="standard", min_level=1,
                reward_currency=0, reward_exp=0, objectives=[{"description": "Цель", "objective_type": "kill_mob_any",
                                                              "target_count": 1}])
    data.update(kw)
    body = schemas.QuestCreate(**data)
    out = body.dict()
    out["objectives"] = [o.dict() for o in body.objectives]
    return out


@pytest.mark.asyncio
async def test_save_validation(wdb):
    with pytest.raises(HTTPException) as exc:
        await crud.create_quest(wdb, _payload(quest_type="monthly"))
    assert exc.value.status_code == 422 and exc.value.detail == crud.MSG_UNKNOWN_QUEST_TYPE
    with pytest.raises(HTTPException) as exc:
        await crud.create_quest(wdb, _payload(quest_type="daily", is_world=True))
    assert exc.value.status_code == 422 and exc.value.detail == quest_world.MSG_WORLD_ONLY_STANDARD
    await wdb.rollback()
    created = await crud.create_quest(wdb, _payload(is_world=True, take_conditions=[
        {"kind": "unique_mob_dead", "mob_template_id": MOB}]))
    assert (await state(wdb, created.id))[0] == "open"
    with pytest.raises(HTTPException) as exc:
        await crud.create_quest(wdb, _payload(take_conditions=[{"kind": "unique_mob_dead", "mob_template_id": 777}]))
    assert exc.value.status_code == 422


# ------------------------------------------------------------------------------------------- admin

@pytest.mark.asyncio
async def test_admin_list_reset_and_events(wdb):
    await world_quest(wdb, title="Змеиное логово")
    page = await quest_world.admin_world_quests(wdb, "open")
    assert page["total"] == 1 and page["items"][0]["status"] == "open"
    assert page["items"][0]["active_holders"] == 1
    with pytest.raises(HTTPException) as exc:
        await quest_world.admin_reset_quest(wdb, WORLD_Q, 1)
    assert exc.value.status_code == 409
    with _notify():
        await turn_in(wdb, WORLD_Q)
    closed = await quest_world.admin_world_quests(wdb, "closed")
    assert closed["items"][0]["winner"]["name"] == "Ашари"
    assert closed["items"][0]["closed_by"] == "turn_in"
    reset = await quest_world.admin_reset_quest(wdb, WORLD_Q, 1)
    assert reset == {"ok": True, "quest_id": WORLD_Q, "status": "open"}
    assert await scalar(wdb, "SELECT world_closed_at FROM quests WHERE id = :q", q=WORLD_Q) is None
    events = await quest_world.admin_events(wdb)
    assert sorted(e["event_type"] for e in events["items"]) == ["world_quest_closed", "world_quest_reset"]
    assert events["items"][0]["event_type"] == "world_quest_reset"  # newest first
    only = await quest_world.admin_events(wdb, "world_quest_reset")
    assert only["total"] == 1
    with pytest.raises(HTTPException) as exc:
        await quest_world.admin_reset_quest(wdb, 99999, 1)
    assert exc.value.status_code == 404
    schemas.WorldQuestAdminPage(**closed)
    schemas.WorldEventPage(**events)
