"""FEAT-231 — «Квесты краёв»: the region quest map, «Требует внимания» and the staff alerts.

* region mapping (source -> turn-in -> customer -> objectives; district / parent walk; «Без края»);
* groups / states, the per-quest aggregate counts, the page filters, the pool view;
* every attention rule with a positive and a negative case, the marks (accept / in progress / reopen / resolved);
* the staff alerts: one per event (turn-in close, unique-mob death), none for an admin reset, stale rows skipped,
  recipients = admins + moderators (+ legacy role), the «Продолжения нет» tail;
* the routes: 401 / 403 without `quests:monitor`, 422 on bad params.

Real aiosqlite harness (`quest219_sqlite`) + the world tables and stand-ins of the character-service / user-service
tables the feature reads from the shared DB.
"""

import json
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import auth_http  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_attention as qa  # noqa: E402
import quest_failure  # noqa: E402
import quest_world  # noqa: E402
import region_quests as rq  # noqa: E402
import world_alerts  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, LOC_A, LOC_B, MOB, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, REGION_A, REGION_B, db,
    event_loop, quest, scalar, turn_in, user,
)

LOC_C, LOC_SUB, DISTRICT = 3, 4, 77          # LOC_C sits in a district of REGION_B; LOC_SUB is a child of LOC_A
BOARD, BOARD_OFF = 1, 2
MOB_B = 5
ADMIN_UID, MOD_UID, EDITOR_UID, PLAYER_UID, LEGACY_UID = 1, 2, 3, 5, 7
STAFF = [ADMIN_UID, MOD_UID, LEGACY_UID]


# ------------------------------------------------------------------------------------------------- fixtures

@pytest_asyncio.fixture()
async def rdb(db):
    """The FEAT-219 harness + boards, world tables, FEAT-231 tables and the foreign tables the feature reads."""
    conn = await db.connection()
    for model in (models.QuestBoard, models.WorldQuestState, models.WorldEvent, models.QuestAttentionAck,
                  models.QuestAdminNote):
        await conn.run_sync(lambda c, m=model: m.__table__.create(c))
    for ddl in (
        "ALTER TABLE characters ADD COLUMN npc_role TEXT",
        "ALTER TABLE mob_templates ADD COLUMN name TEXT",
        "CREATE TABLE unique_mob_deaths (id INTEGER PRIMARY KEY AUTOINCREMENT, mob_template_id INTEGER NOT NULL, "
        "killer_character_ids TEXT, killed_at DATETIME, location_id INTEGER, battle_id INTEGER, reset_at DATETIME, "
        "reset_by_user_id INTEGER)",
        "CREATE TABLE location_mob_spawns (id INTEGER PRIMARY KEY AUTOINCREMENT, mob_template_id INTEGER, "
        "location_id INTEGER, is_enabled INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE mob_pack_members (id INTEGER PRIMARY KEY AUTOINCREMENT, pack_id INTEGER, mob_template_id INTEGER, "
        "quantity INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE active_mob_packs (id INTEGER PRIMARY KEY AUTOINCREMENT, pack_id INTEGER, location_id INTEGER, "
        "status TEXT NOT NULL DEFAULT 'alive', respawn_at DATETIME)",
        "CREATE TABLE active_mobs (id INTEGER PRIMARY KEY AUTOINCREMENT, mob_template_id INTEGER, location_id INTEGER, "
        "status TEXT NOT NULL DEFAULT 'alive', spawn_type TEXT NOT NULL DEFAULT 'manual', respawn_at DATETIME)",
        "CREATE TABLE econ_fences (npc_id INTEGER PRIMARY KEY, is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE roles (id INTEGER PRIMARY KEY, name TEXT, level INTEGER NOT NULL DEFAULT 0)",
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, role TEXT, role_id INTEGER)",
    ):
        await db.execute(text(ddl))
    await db.execute(text("UPDATE mob_templates SET name = 'Тролль-матриарх' WHERE id = :m"), {"m": MOB})
    await db.execute(text("INSERT INTO mob_templates (id, name) VALUES (:m, 'Волк')"), {"m": MOB_B})
    await db.execute(text("INSERT INTO Districts (id, name, region_id) VALUES (:d, 'Окраина', :r)"),
                     {"d": DISTRICT, "r": REGION_B})
    await db.execute(text("INSERT INTO Locations (id, name, district_id) VALUES (:l, 'Хутор', :d)"),
                     {"l": LOC_C, "d": DISTRICT})
    await db.execute(text("INSERT INTO Locations (id, name, parent_id) VALUES (:l, 'Погреб', :p)"),
                     {"l": LOC_SUB, "p": LOC_A})
    await db.execute(text("INSERT INTO roles VALUES (1, 'user', 0), (2, 'editor', 20), (3, 'moderator', 50), "
                          "(4, 'admin', 100)"))
    await db.execute(text(
        "INSERT INTO users VALUES (1, 'admin', 'admin', 4), (2, 'mod', 'moderator', 3), (3, 'ed', 'editor', 2), "
        "(5, 'player', 'user', 1), (7, 'old', 'admin', NULL)"))
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_B, name="Доска старосты", is_active=True))
    db.add(models.QuestBoard(id=BOARD_OFF, location_id=LOC_A, name="Старая доска", is_active=False))
    await db.commit()
    yield db


def factory(db):
    return db.info["sessionmaker"]


async def snapshot(db):
    return await rq.load_snapshot(db)


async def items_of(db, rule=None):
    snap = await snapshot(db)
    found = await qa.compute(db, snap)
    return [i for i in found if rule is None or i["rule"] == rule]


async def page(db, **kw):
    snap = await snapshot(db)
    return await rq.region_page(db, snap, **kw)


async def stage(db, sid, qid, sort, title, *, ending=False, ending_title=None):
    db.add(models.QuestStage(id=sid, quest_id=qid, sort_order=sort, title=title, is_ending=ending,
                             ending_title=ending_title))
    await db.commit()


async def close_world(db, qid, *, ending_stage=None, ending_title=None, winner=CHAR, at=None, by="turn_in"):
    at = at or datetime.utcnow() - timedelta(minutes=5)
    await quest_world.ensure_state(db, qid)
    await db.execute(text(
        "UPDATE world_quest_states SET status = 'closed', closed_at = :at, closed_by = :by, "
        "winner_character_id = :w, ending_stage_id = :s, ending_title = :t WHERE quest_id = :q"),
        {"at": at, "by": by, "w": winner, "s": ending_stage, "t": ending_title, "q": qid})
    await db.execute(text("UPDATE quests SET world_closed_at = :at WHERE id = :q"), {"at": at, "q": qid})
    await db.commit()


async def death(db, template=MOB, killers=(CHAR,)):
    result = await db.execute(text(
        "INSERT INTO unique_mob_deaths (mob_template_id, killer_character_ids, killed_at, location_id) "
        "VALUES (:t, :k, :at, :l)"),
        {"t": template, "k": json.dumps(list(killers)), "at": datetime.utcnow() - timedelta(minutes=1), "l": LOC_A})
    await db.commit()
    return result.lastrowid


async def tree(db, tid, npc, conditions, *, active=True, option_text="Что с главарём?"):
    db.add(models.DialogueTree(id=tid, npc_id=npc, title=f"Дерево {tid}", is_active=active))
    db.add(models.DialogueNode(id=tid * 10, tree_id=tid, npc_text="…", is_root=True, sort_order=0))
    db.add(models.DialogueOption(id=tid * 100, node_id=tid * 10, text=option_text, sort_order=0,
                                 conditions=conditions))
    await db.commit()


def publish_mock():
    return patch.object(world_alerts.rabbitmq_publisher, "publish_notification", AsyncMock())


# ============================================================================================ region mapping

@pytest.mark.asyncio
async def test_npc_quest_maps_to_the_givers_region(rdb):
    await quest(rdb, 1, active=False)                                  # giver NPC at LOC_A
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[1]) == (REGION_A, rq.ANCHOR_SOURCE, LOC_A)


@pytest.mark.asyncio
async def test_board_and_place_quests_map_to_their_locations(rdb):
    await quest(rdb, 2, npc_id=None, active=False, source_type="board", board_id=BOARD)
    await quest(rdb, 3, npc_id=None, active=False, source_type="place", place_location_id=LOC_C)
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[2])[0] == REGION_B
    # LOC_C has no region of its own — its district's region
    assert rq.anchor_region(snap, snap.quests[3]) == (REGION_B, rq.ANCHOR_SOURCE, LOC_C)


@pytest.mark.asyncio
async def test_a_child_location_inherits_the_parents_region(rdb):
    await quest(rdb, 4, npc_id=None, active=False, source_type="place", place_location_id=LOC_SUB)
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[4])[0] == REGION_A


@pytest.mark.asyncio
async def test_item_quest_follows_its_turn_in_place_then_objectives(rdb):
    await quest(rdb, 5, npc_id=None, active=False, source_type="item", turn_in_mode="npc", turn_in_npc_id=NPC_B)
    await quest(rdb, 6, [(61, "kill_mob", MOB, 1)], npc_id=None, active=False, source_type="personal")
    await rdb.execute(text("UPDATE quest_objectives SET params = :p WHERE id = 61"),
                      {"p": json.dumps({"region_id": REGION_A})})
    await rdb.commit()
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[5]) == (REGION_B, rq.ANCHOR_TURN_IN, LOC_B)
    assert rq.anchor_region(snap, snap.quests[6]) == (REGION_A, rq.ANCHOR_OBJECTIVE, None)


@pytest.mark.asyncio
async def test_no_anchor_is_without_region(rdb):
    await quest(rdb, 7, npc_id=None, active=False, source_type="personal")
    await quest(rdb, 8, npc_id=NPC_UNPLACED, active=False)              # the giver stands nowhere
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[7]) == (None, None, None)
    assert rq.anchor_region(snap, snap.quests[8])[0] is None
    result = await page(rdb, region=rq.REGION_NONE)
    assert {i["quest_id"] for i in result["items"]} == {7, 8}
    assert (await page(rdb, region=str(REGION_A)))["items"] == []


@pytest.mark.asyncio
async def test_unplaced_giver_falls_back_to_the_customer_npc(rdb):
    await quest(rdb, 9, npc_id=NPC_UNPLACED, active=False, customer_npc_id=NPC_B)
    snap = await snapshot(rdb)
    assert rq.anchor_region(snap, snap.quests[9]) == (REGION_B, rq.ANCHOR_CUSTOMER, LOC_B)


# =================================================================================== groups, states, counts

@pytest.mark.asyncio
async def test_groups_and_states(rdb):
    await quest(rdb, 10, active=False, is_world=True)
    await close_world(rdb, 10)
    await quest(rdb, 11, active=False, is_active=False)
    await quest(rdb, 12, active=False, quest_type="daily")
    await quest(rdb, 13, active=False, issue_items=[{"item_id": HERB, "quantity": 1, "stolen_item_id": None}])
    await quest(rdb, 14, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": 99}])
    await quest(rdb, 15, [(151, "kill_mob", MOB, 1)], active=False)
    await quest(rdb, 16, active=False)
    await death(rdb, MOB)
    rows = {i["quest_id"]: i for i in (await page(rdb))["items"]}
    assert (rows[10]["group"], rows[10]["state"]) == ("world", "closed")
    assert (rows[11]["group"], rows[11]["state"]) == ("inactive", "off")
    assert (rows[12]["group"], rows[12]["state"]) == ("routine", "open")
    assert rows[13]["group"] == "courier"
    assert rows[14]["state"] == "waiting"
    assert rows[15]["state"] == "gone"
    assert (rows[16]["group"], rows[16]["state"]) == ("one_time", "open")


@pytest.mark.asyncio
async def test_take_condition_met_is_open_again(rdb):
    await quest(rdb, 20, active=False, is_world=True)
    await quest(rdb, 21, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": 20}])
    rows = {i["quest_id"]: i for i in (await page(rdb))["items"]}
    assert rows[21]["state"] == "waiting"
    await close_world(rdb, 20)
    rows = {i["quest_id"]: i for i in (await page(rdb))["items"]}
    assert rows[21]["state"] == "open"


@pytest.mark.asyncio
async def test_aggregate_counts_in_one_query(rdb):
    await quest(rdb, 30, active=False)
    rows = [
        (301, CHAR, "active", "2026-12-01 10:00:00", None),
        (302, OTHER_CHAR, "active", "2026-12-01 10:00:00", None),
        (303, CHAR, "completed", "2026-12-01 10:00:00", "2026-12-01 10:30:00"),
        (304, OTHER_CHAR, "completed", "2026-12-02 10:00:00", "2026-12-02 11:30:00"),
        (305, CHAR, "failed", "2026-12-03 10:00:00", None),
        (306, OTHER_CHAR, "abandoned", "2026-12-03 10:00:00", None),
    ]
    for cq, char, status, accepted, completed in rows:
        await rdb.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, completed_at) "
            "VALUES (:id, :c, 30, :s, :a, :d)"), {"id": cq, "c": char, "s": status, "a": accepted, "d": completed})
    await rdb.commit()
    statements = []
    real_execute = rdb.execute

    async def counting(stmt, *a, **kw):
        statements.append(str(stmt))
        return await real_execute(stmt, *a, **kw)

    with patch.object(rdb, "execute", counting):
        counts = await rq.quest_counts(rdb, [30, 31, 32])
    assert len(statements) == 1 and "GROUP BY" in statements[0]
    c = counts[30]
    assert (c["holders"], c["completed"], c["failed"]) == (2, 2, 1)
    assert c["avg_seconds"] == pytest.approx(60 * 60, rel=1e-3)           # 30 min and 90 min
    assert c["last_completed_at"].strftime("%Y-%m-%d %H:%M") == "2026-12-02 11:30"
    row = (await page(rdb))["items"][0]
    assert row["fail_rate"] == pytest.approx(1 / 3, rel=1e-2)
    assert row["avg_completion_minutes"] == pytest.approx(60.0)


@pytest.mark.asyncio
async def test_filters_search_state_group_and_closed_within(rdb):
    await quest(rdb, 40, active=False, is_world=True, title="Слово стражи")
    await close_world(rdb, 40, at=datetime.utcnow() - timedelta(days=2))
    await quest(rdb, 41, active=False, is_world=True, title="Старое дело")
    await close_world(rdb, 41, at=datetime.utcnow() - timedelta(days=30))
    await quest(rdb, 42, active=False, quest_type="daily", title="Дрова")
    ids = lambda res: {i["quest_id"] for i in res["items"]}  # noqa: E731
    assert ids(await page(rdb, closed_within_days=7)) == {40}
    assert ids(await page(rdb, search="стражи")) == {40}
    assert ids(await page(rdb, search="42")) == {42}
    assert ids(await page(rdb, state="closed")) == {40, 41}
    result = await page(rdb, group="routine")
    assert ids(result) == {42}
    assert result["counts"]["world"] == 2 and result["counts"]["routine"] == 1


@pytest.mark.asyncio
async def test_closed_world_quest_row_names_winner_and_ending(rdb):
    await quest(rdb, 45, active=False, is_world=True)
    await stage(rdb, 451, 45, 0, "Финал", ending=True, ending_title="Ж2")
    await close_world(rdb, 45, ending_stage=451, ending_title="Ж2")
    row = (await page(rdb))["items"][0]
    assert row["world"]["winner_name"] == "Ашари" and row["world"]["ending_title"] == "Ж2"
    assert row["world"]["closed_by"] == "turn_in"


@pytest.mark.asyncio
async def test_pool_view_marks_todays_subset_and_pinned(rdb):
    for qid in (50, 51, 52):
        await quest(rdb, qid, npc_id=None, active=False, source_type="board", board_id=BOARD, quest_type="daily")
    await quest(rdb, 53, npc_id=None, active=False, source_type="board", board_id=BOARD, quest_type="daily",
                pool_pinned=True)
    rdb.add(models.QuestSourcePool(source_kind="board", source_id=BOARD, daily_size=1))
    await rdb.commit()
    rows = {i["quest_id"]: i["pool"] for i in (await page(rdb))["items"]}
    assert sum(1 for q in (50, 51, 52) if rows[q]["in_today"]) == 1
    assert rows[53] == {"rotation": "daily", "in_today": True, "pinned": True}


@pytest.mark.asyncio
async def test_admin_note_roundtrip(rdb):
    await quest(rdb, 55, active=False)
    saved = await rq.save_note(rdb, 55, "  Ждёт арта  ", ADMIN_UID)
    assert saved["note"] == "Ждёт арта"
    assert (await page(rdb))["items"][0]["admin_note"] == "Ждёт арта"
    await rq.save_note(rdb, 55, "", ADMIN_UID)
    assert (await page(rdb))["items"][0]["admin_note"] is None
    with pytest.raises(HTTPException) as exc:
        await rq.save_note(rdb, 999, "x", ADMIN_UID)
    assert exc.value.status_code == 404


# ======================================================================================= attention: rules

@pytest.mark.asyncio
async def test_no_continuation_fires_for_a_closed_world_quest_nobody_names(rdb):
    await quest(rdb, 60, active=False, is_world=True, title="Слово стражи")
    await close_world(rdb, 60)
    found = await items_of(rdb, qa.RULE_NO_CONTINUATION)
    assert [(i["quest_id"], i["severity"], i["region_id"]) for i in found] == [(60, "red", REGION_A)]
    assert "пора писать продолжение" in found[0]["message"]


@pytest.mark.asyncio
async def test_no_continuation_is_quiet_while_open(rdb):
    await quest(rdb, 61, active=False, is_world=True)
    assert await items_of(rdb, qa.RULE_NO_CONTINUATION) == []


@pytest.mark.parametrize("how", ["prereq", "take", "board", "dialogue"])
@pytest.mark.asyncio
async def test_no_continuation_is_quiet_when_something_continues_it(rdb, how):
    await quest(rdb, 62, active=False, is_world=True)
    await close_world(rdb, 62)
    if how == "prereq":
        await quest(rdb, 63, active=False)
        rdb.add(models.QuestPrerequisite(quest_id=63, required_quest_id=62))
        await rdb.commit()
    elif how == "take":
        await quest(rdb, 63, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": 62}])
    elif how == "board":
        await rdb.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                          {"c": json.dumps([{"kind": "world_quest_closed", "quest_id": 62}]), "b": BOARD})
        await rdb.commit()
    else:
        await tree(rdb, 1, NPC, [{"kind": "world_quest_closed", "quest_id": 62}])
    assert await items_of(rdb, qa.RULE_NO_CONTINUATION) == []


@pytest.mark.asyncio
async def test_an_inactive_dialogue_tree_is_no_continuation(rdb):
    await quest(rdb, 64, active=False, is_world=True)
    await close_world(rdb, 64)
    await tree(rdb, 2, NPC, [{"kind": "world_quest_closed", "quest_id": 64}], active=False)
    assert [i["quest_id"] for i in await items_of(rdb, qa.RULE_NO_CONTINUATION)] == [64]


@pytest.mark.asyncio
async def test_a_new_closure_is_a_new_item(rdb):
    await quest(rdb, 65, active=False, is_world=True)
    await close_world(rdb, 65, at=datetime(2026, 12, 1, 10, 0, 0))
    first = (await items_of(rdb, qa.RULE_NO_CONTINUATION))[0]["key"]
    await close_world(rdb, 65, at=datetime(2026, 12, 5, 10, 0, 0))
    second = (await items_of(rdb, qa.RULE_NO_CONTINUATION))[0]["key"]
    assert first != second and first.startswith("cont:q65:")


@pytest.mark.asyncio
async def test_unreachable_ending_in_take_conditions(rdb):
    await quest(rdb, 70, active=False, is_world=True)
    await stage(rdb, 701, 70, 0, "Ветка Лотты", ending=True, ending_title="Ж1")
    await stage(rdb, 702, 70, 1, "Ветка стражи", ending=True, ending_title="Ж2")
    await quest(rdb, 71, active=False, title="Клуб Лотты",
                take_conditions=[{"kind": "world_quest_ending", "quest_id": 70, "stage_id": 701}])
    assert await items_of(rdb, qa.RULE_UNREACHABLE) == []                 # still open: waiting, not unreachable
    await close_world(rdb, 70, ending_stage=702, ending_title="Ж2")
    found = await items_of(rdb, qa.RULE_UNREACHABLE)
    assert [(i["quest_id"], i["severity"]) for i in found] == [(71, "orange")]
    assert "Ж2" in found[0]["message"]


@pytest.mark.asyncio
async def test_matching_ending_is_reachable(rdb):
    await quest(rdb, 72, active=False, is_world=True)
    await stage(rdb, 721, 72, 0, "Ветка", ending=True, ending_title="Ж1")
    await quest(rdb, 73, active=False, take_conditions=[{"kind": "world_quest_ending", "quest_id": 72,
                                                        "stage_id": 721}])
    await close_world(rdb, 72, ending_stage=721, ending_title="Ж1")
    assert await items_of(rdb, qa.RULE_UNREACHABLE) == []


@pytest.mark.asyncio
async def test_personal_ending_record_of_a_closed_world_quest(rdb):
    await quest(rdb, 74, active=False, is_world=True)
    await stage(rdb, 741, 74, 0, "А", ending=True, ending_title="Ж1")
    await quest(rdb, 75, active=False, take_conditions=[{"kind": "quest_ending", "quest_id": 74, "stage_id": 741}])
    await close_world(rdb, 74, by="target_gone")
    found = await items_of(rdb, qa.RULE_UNREACHABLE)
    assert [i["quest_id"] for i in found] == [75] and "без концовки" in found[0]["message"]


@pytest.mark.asyncio
async def test_requires_a_dead_unique_mob_alive(rdb):
    await quest(rdb, 76, active=False, take_conditions=[{"kind": "unique_mob_dead", "mob_template_id": MOB,
                                                        "not": True}])
    assert await items_of(rdb, qa.RULE_UNREACHABLE) == []
    await death(rdb, MOB)
    found = await items_of(rdb, qa.RULE_UNREACHABLE)
    assert [i["quest_id"] for i in found] == [76] and "Тролль-матриарх" in found[0]["message"]


@pytest.mark.asyncio
async def test_negated_closed_on_a_closed_quest(rdb):
    await quest(rdb, 77, active=False, is_world=True)
    await quest(rdb, 78, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": 77, "not": True}])
    assert await items_of(rdb, qa.RULE_UNREACHABLE) == []
    await close_world(rdb, 77)
    assert [i["quest_id"] for i in await items_of(rdb, qa.RULE_UNREACHABLE)] == [78]


@pytest.mark.asyncio
async def test_dead_unique_kill_target_first_and_later_stage(rdb):
    await quest(rdb, 80, [(801, "kill_mob", MOB, 1)], active=False)          # stageless: the first ask
    await quest(rdb, 81, active=False)
    await stage(rdb, 811, 81, 0, "Разведка")
    await stage(rdb, 812, 81, 1, "Логово")
    rdb.add(models.QuestObjective(id=813, quest_id=81, description="Убить", objective_type="kill_mob",
                                  target_id=MOB, target_count=1, stage_id=812))
    await rdb.commit()
    assert await items_of(rdb, qa.RULE_UNREACHABLE) == []
    await death(rdb, MOB)
    found = {i["quest_id"]: i["message"] for i in await items_of(rdb, qa.RULE_UNREACHABLE)}
    assert "исчезло у игроков" in found[80]
    assert "этап «Логово»" in found[81]


@pytest.mark.asyncio
async def test_unreachable_dialogue_branch(rdb):
    await quest(rdb, 82, active=False, is_world=True)
    await stage(rdb, 821, 82, 0, "А", ending=True, ending_title="Ж1")
    await tree(rdb, 3, NPC, [{"kind": "world_quest_ending", "quest_id": 82, "stage_id": 821}],
               option_text="Лотта держит клуб?")
    await close_world(rdb, 82, ending_stage=None, ending_title=None, by="target_gone")
    found = [i for i in await items_of(rdb, qa.RULE_UNREACHABLE) if i["key"].startswith("unreach:t3:")]
    assert len(found) == 1 and "Лотта держит клуб?" in found[0]["message"] and found[0]["region_id"] == REGION_A


@pytest.mark.asyncio
async def test_blocked_dead_or_unplaced_giver(rdb):
    await quest(rdb, 90, npc_id=NPC_DEAD, active=False)
    await quest(rdb, 91, npc_id=NPC_UNPLACED, active=False)
    await quest(rdb, 92, active=False)                                      # healthy giver
    found = {i["quest_id"]: i["message"] for i in await items_of(rdb, qa.RULE_BLOCKED)}
    assert "мёртв" in found[90] and "не размещён" in found[91] and 92 not in found


@pytest.mark.asyncio
async def test_blocked_missing_item_and_board(rdb):
    await quest(rdb, 93, active=False, reward_items=[{"item_id": 999, "quantity": 1}])
    await quest(rdb, 94, npc_id=None, active=False, source_type="board", board_id=BOARD_OFF)
    await quest(rdb, 95, npc_id=None, active=False, source_type="board", board_id=None)
    await quest(rdb, 96, active=False, reward_items=[{"item_id": HERB, "quantity": 1}])
    found = {i["quest_id"]: i["message"] for i in await items_of(rdb, qa.RULE_BLOCKED)}
    assert "#999" in found[93] and "выключена" in found[94] and "удалена" in found[95] and 96 not in found


@pytest.mark.asyncio
async def test_blocked_turn_in_npc_missing(rdb):
    await quest(rdb, 97, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_DEAD)
    await quest(rdb, 98, active=False, turn_in_mode="npc", turn_in_npc_id=NPC_B)
    found = {i["quest_id"]: i["message"] for i in await items_of(rdb, qa.RULE_BLOCKED)}
    assert "НПС сдачи" in found[97] and 98 not in found


@pytest.mark.asyncio
async def test_blocked_deliver_receiver_without_dialogue(rdb):
    await quest(rdb, 100, [(1001, "deliver", HERB, 1)], active=False)
    await rdb.execute(text("UPDATE quest_objectives SET target_npc_id = :n WHERE id = 1001"), {"n": NPC_B})
    await rdb.commit()
    found = {i["quest_id"]: i["message"] for i in await items_of(rdb, qa.RULE_BLOCKED)}
    assert "нет активного диалога" in found[100]
    await tree(rdb, 4, NPC_B, None)
    assert await items_of(rdb, qa.RULE_BLOCKED) == []


@pytest.mark.parametrize("placement, blocked", [
    (None, True),
    ("spawn", False),
    ("spawn_disabled", True),
    ("pack_alive", False),
    ("pack_dead_no_respawn", True),
    ("mob_respawning", False),
    ("mob_dungeon", True),
    ("dialogue", False),
])
@pytest.mark.asyncio
async def test_blocked_kill_target_placed_nowhere(rdb, placement, blocked):
    await quest(rdb, 110, [(1101, "kill_mob", MOB_B, 3)], active=False)
    if placement == "spawn":
        await rdb.execute(text("INSERT INTO location_mob_spawns (mob_template_id, location_id) VALUES (5, 2)"))
    elif placement == "spawn_disabled":
        await rdb.execute(text("INSERT INTO location_mob_spawns (mob_template_id, location_id, is_enabled) "
                               "VALUES (5, 2, 0)"))
    elif placement in ("pack_alive", "pack_dead_no_respawn"):
        await rdb.execute(text("INSERT INTO mob_pack_members (pack_id, mob_template_id) VALUES (8, 5)"))
        status = "alive" if placement == "pack_alive" else "dead"
        await rdb.execute(text("INSERT INTO active_mob_packs (pack_id, location_id, status) VALUES (8, 2, :s)"),
                          {"s": status})
    elif placement == "mob_respawning":
        await rdb.execute(text("INSERT INTO active_mobs (mob_template_id, location_id, status, respawn_at) "
                               "VALUES (5, 2, 'dead', '2026-12-31 00:00:00')"))
    elif placement == "mob_dungeon":
        await rdb.execute(text("INSERT INTO active_mobs (mob_template_id, location_id, status, spawn_type) "
                               "VALUES (5, 2, 'alive', 'dungeon')"))
    elif placement == "dialogue":
        db_tree = models.DialogueTree(id=5, npc_id=NPC_B, title="Бой", is_active=True)
        rdb.add(db_tree)
        rdb.add(models.DialogueNode(id=50, tree_id=5, npc_text="Защищайся", is_root=True, sort_order=0,
                                    action_type="start_battle", action_data={"mob_template_id": MOB_B}))
    await rdb.commit()
    found = await items_of(rdb, qa.RULE_BLOCKED)
    assert bool(found) is blocked
    if blocked:
        assert "Волк" in found[0]["message"]


async def _dungeon_tables(db):
    for ddl in (
        "DROP TABLE dungeons",  # the FEAT-219 harness has an id-only stub
        "CREATE TABLE dungeons (id INTEGER PRIMARY KEY, location_id INTEGER, is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE dungeon_rooms (id INTEGER PRIMARY KEY, dungeon_id INTEGER, room_config TEXT)",
        "CREATE TABLE dungeon_corridors (id INTEGER PRIMARY KEY, dungeon_id INTEGER, random_battle_chance REAL "
        "NOT NULL DEFAULT 0, random_battle_mob_ids TEXT)",
        "CREATE TABLE sea_pirate_seas (region_id INTEGER PRIMARY KEY, is_enabled INTEGER NOT NULL DEFAULT 0, "
        "mob_template_ids TEXT)",
    ):
        await db.execute(text(ddl))


@pytest.mark.parametrize("placement, blocked", [
    ("dungeon_room", False),
    ("dungeon_room_inactive", True),
    ("dungeon_corridor", False),
    ("dungeon_corridor_no_chance", True),
    ("pirates", False),
    ("pirates_off", True),
])
@pytest.mark.asyncio
async def test_kill_target_in_a_dungeon_or_at_sea_is_placed(rdb, placement, blocked):
    """Review fix: dungeon bosses / corridor ambushes and sea pirates are kill targets too — no false alarm."""
    await quest(rdb, 113, [(1131, "kill_mob", MOB_B, 1)], active=False)
    await _dungeon_tables(rdb)
    if placement.startswith("dungeon"):
        active = 0 if placement == "dungeon_room_inactive" else 1
        await rdb.execute(text("INSERT INTO dungeons (id, location_id, is_active) VALUES (9, :l, :a)"),
                          {"l": LOC_A, "a": active})
        if placement.startswith("dungeon_room"):
            await rdb.execute(text("INSERT INTO dungeon_rooms (id, dungeon_id, room_config) VALUES (91, 9, :c)"),
                              {"c": json.dumps({"mob_template_ids": [MOB_B]})})
        else:
            chance = 0 if placement == "dungeon_corridor_no_chance" else 0.3
            await rdb.execute(text("INSERT INTO dungeon_corridors (id, dungeon_id, random_battle_chance, "
                                   "random_battle_mob_ids) VALUES (92, 9, :ch, :m)"),
                              {"ch": chance, "m": json.dumps([MOB_B])})
    else:
        await rdb.execute(text("INSERT INTO sea_pirate_seas (region_id, is_enabled, mob_template_ids) "
                               "VALUES (:r, :e, :m)"),
                          {"r": REGION_B, "e": 1 if placement == "pirates" else 0, "m": json.dumps([MOB_B])})
    await rdb.commit()
    assert bool(await items_of(rdb, qa.RULE_BLOCKED)) is blocked


@pytest.mark.asyncio
async def test_sea_pirates_satisfy_a_region_scope_only_in_their_sea(rdb):
    await quest(rdb, 114, [(1141, "kill_mob", MOB_B, 1)], active=False)
    await rdb.execute(text("UPDATE quest_objectives SET params = :p WHERE id = 1141"),
                      {"p": json.dumps({"region_id": REGION_A})})
    await _dungeon_tables(rdb)
    await rdb.execute(text("INSERT INTO sea_pirate_seas (region_id, is_enabled, mob_template_ids) VALUES (:r, 1, :m)"),
                      {"r": REGION_B, "m": json.dumps([MOB_B])})
    await rdb.commit()
    assert len(await items_of(rdb, qa.RULE_BLOCKED)) == 1
    await rdb.execute(text("UPDATE sea_pirate_seas SET region_id = :r"), {"r": REGION_A})
    await rdb.commit()
    assert await items_of(rdb, qa.RULE_BLOCKED) == []


@pytest.mark.asyncio
async def test_kill_target_scope_location(rdb):
    await quest(rdb, 111, [(1111, "kill_mob", MOB_B, 1)], active=False)
    await rdb.execute(text("UPDATE quest_objectives SET params = :p WHERE id = 1111"),
                      {"p": json.dumps({"location_id": LOC_A})})
    await rdb.execute(text("INSERT INTO location_mob_spawns (mob_template_id, location_id) VALUES (5, :l)"),
                      {"l": LOC_B})
    await rdb.commit()
    found = await items_of(rdb, qa.RULE_BLOCKED)
    assert len(found) == 1 and "Застава" in found[0]["message"]
    await rdb.execute(text("INSERT INTO location_mob_spawns (mob_template_id, location_id) VALUES (5, :l)"),
                      {"l": LOC_A})
    await rdb.commit()
    assert await items_of(rdb, qa.RULE_BLOCKED) == []


@pytest.mark.asyncio
async def test_missing_mob_tables_skip_the_placement_check(rdb):
    await quest(rdb, 112, [(1121, "kill_mob", MOB_B, 1)], active=False)
    await rdb.execute(text("DROP TABLE location_mob_spawns"))
    await rdb.commit()
    assert await items_of(rdb, qa.RULE_BLOCKED) == []


@pytest.mark.asyncio
async def test_closed_or_switched_off_quests_are_never_blocked(rdb):
    await quest(rdb, 113, npc_id=NPC_DEAD, active=False, is_active=False)
    await quest(rdb, 114, npc_id=NPC_DEAD, active=False, is_world=True)
    await close_world(rdb, 114)
    assert await items_of(rdb, qa.RULE_BLOCKED) == []


@pytest.mark.asyncio
async def test_pool_pointless(rdb):
    for qid in (120, 121):
        await quest(rdb, qid, npc_id=None, active=False, source_type="board", board_id=BOARD, quest_type="daily")
    rdb.add(models.QuestSourcePool(source_kind="board", source_id=BOARD, daily_size=2))
    await rdb.commit()
    found = await items_of(rdb, qa.RULE_POOL)
    assert [(i["key"], i["region_id"]) for i in found] == [("pool:board1:daily:2:2", REGION_B)]
    await quest(rdb, 122, npc_id=None, active=False, source_type="board", board_id=BOARD, quest_type="daily")
    assert await items_of(rdb, qa.RULE_POOL) == []


async def _courier(db, qid=130, stolen=True):
    await quest(db, qid, active=False, fail_is_final=True,
                issue_items=[{"item_id": HERB, "quantity": 1, "stolen_item_id": SWORD_STOLEN if stolen else None}])


SWORD_STOLEN = 32


@pytest.mark.asyncio
async def test_fence_missing_in_a_courier_region(rdb):
    await _courier(rdb)
    found = await items_of(rdb, qa.RULE_FENCE)
    assert [(i["key"], i["region_id"]) for i in found] == [(f"nofence:r{REGION_A}", REGION_A)]


@pytest.mark.asyncio
async def test_fence_states(rdb):
    await _courier(rdb)
    await rdb.execute(text("INSERT INTO characters (id, name, is_npc, current_location_id, npc_role, currency_balance) "
                           "VALUES (40, 'Скупщик', 1, :l, 'fence', 0)"), {"l": LOC_A})
    await rdb.commit()
    assert [i["key"] for i in await items_of(rdb, qa.RULE_FENCE)] == ["fence:n40:nocash"]
    await rdb.execute(text("UPDATE characters SET currency_balance = 500 WHERE id = 40"))
    await rdb.commit()
    assert await items_of(rdb, qa.RULE_FENCE) == []
    await rdb.execute(text("INSERT INTO econ_fences (npc_id, is_active) VALUES (40, 0)"))
    await rdb.commit()
    assert [i["key"] for i in await items_of(rdb, qa.RULE_FENCE)] == ["fence:n40:off"]


@pytest.mark.asyncio
async def test_no_fence_alarm_without_stolen_versions(rdb):
    await _courier(rdb, stolen=False)
    assert await items_of(rdb, qa.RULE_FENCE) == []


@pytest.mark.asyncio
async def test_negative_treasury(rdb):
    await rdb.execute(text("INSERT INTO econ_accounts (kind, ref_id, balance) VALUES ('region_treasury', :r, -50)"),
                      {"r": REGION_B})
    await rdb.execute(text("INSERT INTO econ_accounts (kind, ref_id, balance) VALUES ('region_treasury', :r, 10)"),
                      {"r": REGION_A})
    await rdb.commit()
    found = await items_of(rdb, qa.RULE_TREASURY)
    assert [(i["key"], i["region_id"]) for i in found] == [(f"treasury:r{REGION_B}", REGION_B)]


@pytest.mark.asyncio
async def test_items_are_severity_ordered(rdb):
    await quest(rdb, 140, active=False, is_world=True)
    await close_world(rdb, 140)
    await quest(rdb, 141, npc_id=NPC_DEAD, active=False)
    await rdb.execute(text("INSERT INTO econ_accounts (kind, ref_id, balance) VALUES ('region_treasury', :r, -1)"),
                      {"r": REGION_A})
    await rdb.commit()
    assert [i["severity"] for i in await items_of(rdb)] == ["red", "orange", "yellow"]


# ============================================================================================ marks (acks)

@pytest.mark.asyncio
async def test_accept_in_progress_and_reopen(rdb):
    await quest(rdb, 150, active=False, is_world=True)
    await close_world(rdb, 150)
    _s, _r, found = await qa.world_view(rdb)
    key = found[0]["key"]
    assert found[0]["state"] == "new" and qa.counts(found)["new"] == 1
    await qa.save_ack(rdb, key, "in_progress", "Пишу продолжение", REGION_A, ADMIN_UID)
    _s, _r, found = await qa.world_view(rdb)
    assert (found[0]["state"], found[0]["note"], found[0]["updated_by"]) == ("in_progress", "Пишу продолжение",
                                                                            "admin")
    await qa.save_ack(rdb, key, "accepted", "Готово", None, MOD_UID)
    _s, _r, found = await qa.world_view(rdb)
    assert found[0]["state"] == "accepted" and qa.counts(found) == {"new": 0, "in_progress": 0, "accepted": 1}
    await qa.save_ack(rdb, key, "open", "Вернул", None, MOD_UID)
    _s, _r, found = await qa.world_view(rdb)
    assert found[0]["state"] == "new" and found[0]["note"] == "Вернул"
    assert await scalar(rdb, "SELECT COUNT(*) FROM quest_attention_acks") == 1


@pytest.mark.asyncio
async def test_ack_validation(rdb):
    for bad in ("", "no-colon", "cont:q1; DROP TABLE x", "x" * 200 + ":1"):
        with pytest.raises(HTTPException) as exc:
            await qa.save_ack(rdb, bad, "accepted", None, None, ADMIN_UID)
        assert exc.value.status_code == 422
    with pytest.raises(HTTPException):
        await qa.save_ack(rdb, "cont:q1:0", "done", None, None, ADMIN_UID)


@pytest.mark.asyncio
async def test_an_accepted_item_comes_back_when_the_fact_returns(rdb):
    await rdb.execute(text("INSERT INTO econ_accounts (id, kind, ref_id, balance) VALUES (900, 'region_treasury', :r, "
                           "-5)"), {"r": REGION_A})
    await rdb.commit()
    key = f"treasury:r{REGION_A}"
    await qa.save_ack(rdb, key, "accepted", None, REGION_A, ADMIN_UID)
    _s, _r, found = await qa.world_view(rdb)
    assert [i["state"] for i in found] == ["accepted"]
    await rdb.execute(text("UPDATE econ_accounts SET balance = 100 WHERE id = 900"))
    await rdb.commit()
    _s, _r, found = await qa.world_view(rdb)                      # the fact is gone -> the mark is resolved
    assert found == []
    assert await scalar(rdb, "SELECT resolved_at IS NOT NULL FROM quest_attention_acks") == 1
    await rdb.execute(text("UPDATE econ_accounts SET balance = -1 WHERE id = 900"))
    await rdb.commit()
    _s, _r, found = await qa.world_view(rdb)
    assert [i["state"] for i in found] == ["new"]


@pytest.mark.asyncio
async def test_a_new_closure_is_not_hidden_by_an_old_accept(rdb):
    await quest(rdb, 151, active=False, is_world=True)
    await close_world(rdb, 151, at=datetime(2026, 12, 1, 10, 0, 0))
    _s, _r, found = await qa.world_view(rdb)
    await qa.save_ack(rdb, found[0]["key"], "accepted", None, None, ADMIN_UID)
    await close_world(rdb, 151, at=datetime(2026, 12, 9, 10, 0, 0))
    _s, _r, found = await qa.world_view(rdb)
    assert [i["state"] for i in found] == ["new"]


@pytest.mark.asyncio
async def test_region_counters_and_tree(rdb):
    await quest(rdb, 160, active=False, is_world=True)
    await close_world(rdb, 160)                                     # REGION_A
    await quest(rdb, 161, npc_id=None, active=False, source_type="board", board_id=BOARD)  # REGION_B
    await quest(rdb, 162, npc_id=None, active=False, source_type="personal")              # no region
    result = await main.region_quests_regions_admin(session=rdb, admin=user(ADMIN_UID, "admin"))
    regions = {r["id"]: r for c in result["countries"] for r in c["regions"]}
    assert (regions[REGION_A]["quest_count"], regions[REGION_A]["attention_new"]) == (1, 1)
    assert (regions[REGION_B]["quest_count"], regions[REGION_B]["attention_new"]) == (1, 0)
    assert result["no_region"]["quest_count"] == 1 and result["attention_new"] == 1
    count = await main.region_quests_attention_count_admin(session=rdb, admin=user(ADMIN_UID, "admin"))
    assert count == {"new": 1, "in_progress": 0}
    att = await main.region_quests_attention_admin(region=str(REGION_B), session=rdb, admin=user(ADMIN_UID))
    assert att["items"] == [] and att["new"] == 0
    rows = await main.region_quests_admin(region=str(REGION_A), group=None, state=None, closed_within_days=None,
                                          q=None, session=rdb, admin=user(ADMIN_UID))
    assert rows["region"]["name"] == "Долина" and rows["items"][0]["attention_count"] == 1


# ============================================================================================ staff alerts

async def _world_ready(db, qid=170, title="Слово стражи"):
    await quest(db, qid, active=True, is_world=True, title=title)       # CHAR holds it, objectives done
    await quest_world.ensure_state(db, qid)
    await db.commit()


@pytest.mark.asyncio
async def test_turn_in_close_alerts_every_staff_member_once(rdb):
    await _world_ready(rdb)
    with publish_mock() as pub:
        with patch.object(main.quest_notify, "notify_failures", AsyncMock()):
            result = await turn_in(rdb, 170)
        assert result["success"] is True
        assert sorted(c.args[0] for c in pub.await_args_list) == STAFF
        message = pub.await_args_list[0].args[1]
        assert message.startswith("Долина: закрыто «Слово стражи»")
        assert "победитель — Ашари" in message and message.endswith("Продолжения нет")
        kwargs = pub.await_args_list[0].kwargs
        assert kwargs["category"] == "system" and kwargs["ws_type"] == "world_admin_alert"
        assert kwargs["ws_data"]["region_id"] == REGION_A and kwargs["ws_data"]["quest_id"] == 170
        # a second pass (the sweep) sends nothing more
        assert await world_alerts.notify_pending(factory(rdb)) == 0
        assert pub.await_count == len(STAFF)
    assert await scalar(rdb, "SELECT staff_notified_at IS NOT NULL FROM world_events") == 1


@pytest.mark.asyncio
async def test_alert_with_continuation_and_ending(rdb):
    await _world_ready(rdb, 171)
    await quest(rdb, 172, active=False, take_conditions=[{"kind": "world_quest_closed", "quest_id": 171}])
    await quest_world._event(rdb, quest_world.EVENT_QUEST_CLOSED, "wq_close:171:1", datetime.utcnow(),
                             quest_id=171, quest_title="Слово стражи", character_id=CHAR, character_name="Ашари",
                             ending_title="Ж2", closed_by="turn_in")
    await rdb.commit()
    with publish_mock() as pub:
        assert await world_alerts.notify_pending(factory(rdb)) == 1
    assert pub.await_args_list[0].args[1] == "Долина: закрыто «Слово стражи» (Ж2), победитель — Ашари"


@pytest.mark.asyncio
async def test_admin_reset_does_not_alert(rdb):
    await _world_ready(rdb, 173)
    with publish_mock() as pub, patch.object(main.quest_notify, "notify_failures", AsyncMock()):
        await turn_in(rdb, 173)
        assert pub.await_count == len(STAFF)
        pub.reset_mock()
        await quest_world.admin_reset_quest(rdb, 173, ADMIN_UID)
        assert await world_alerts.notify_pending(factory(rdb)) == 0
        assert pub.await_count == 0


@pytest.mark.asyncio
async def test_unique_mob_death_alerts_once(rdb):
    death_id = await death(rdb, MOB, killers=(CHAR,))
    with publish_mock() as pub, patch.object(main.quest_notify, "notify_failures", AsyncMock()):
        body = MagicMock(death_id=death_id)
        assert (await main.unique_mob_sync_internal(body=body, session=rdb))["processed"] is True
        assert pub.await_count == len(STAFF)
        assert pub.await_args_list[0].args[1] == "Долина: убит уникальный «Тролль-матриарх» — Ашари"
        # the nudge repeated: already processed, nothing new
        assert (await main.unique_mob_sync_internal(body=body, session=rdb))["processed"] is False
        assert await world_alerts.notify_pending(factory(rdb)) == 0
        assert pub.await_count == len(STAFF)


@pytest.mark.asyncio
async def test_target_gone_closure_alerts(rdb):
    await quest(rdb, 174, [(1741, "kill_mob", MOB, 1)], active=False, is_world=True, title="Голова тролля")
    await quest_world.ensure_state(rdb, 174)
    await rdb.commit()
    death_id = await death(rdb, MOB, killers=(OTHER_CHAR,))
    with publish_mock() as pub:
        await quest_world.sync_unique_death(rdb, death_id)
        assert await world_alerts.notify_pending(factory(rdb)) == 2
    texts = sorted({c.args[1] for c in pub.await_args_list})
    assert texts == ["Долина: закрыто «Голова тролля» — цель убита другими (Чужой). Продолжения нет",
                     "Долина: убит уникальный «Тролль-матриарх» — Чужой"]


@pytest.mark.asyncio
async def test_stale_events_are_claimed_silently(rdb):
    await quest_world._event(rdb, quest_world.EVENT_MOB_KILLED, "unique_mob_death:77",
                             datetime.utcnow() - timedelta(days=3), mob_template_id=MOB, mob_name="Старый")
    await rdb.commit()
    with publish_mock() as pub:
        assert await world_alerts.notify_pending(factory(rdb)) == 0
    assert pub.await_count == 0
    assert await scalar(rdb, "SELECT staff_notified_at IS NOT NULL FROM world_events") == 1


@pytest.mark.asyncio
async def test_recipient_failure_keeps_the_event_pending(rdb):
    await quest_world._event(rdb, quest_world.EVENT_MOB_KILLED, "unique_mob_death:78", datetime.utcnow(),
                             mob_template_id=MOB, mob_name="Тролль-матриарх", location_id=LOC_A)
    await rdb.execute(text("DROP TABLE roles"))
    await rdb.commit()
    with publish_mock() as pub:
        assert await world_alerts.notify_pending(factory(rdb)) == 0
    assert pub.await_count == 0
    assert await scalar(rdb, "SELECT staff_notified_at IS NULL FROM world_events") == 1


@pytest.mark.asyncio
async def test_recipients_seam_unions_resolvers(rdb):
    async def region_gms(session, region_id):
        return [MOD_UID, 42] if region_id == REGION_A else []

    with patch.object(world_alerts, "RECIPIENT_RESOLVERS", world_alerts.RECIPIENT_RESOLVERS + [region_gms]):
        assert await world_alerts.staff_recipients(rdb, REGION_A) == STAFF + [42]
        assert await world_alerts.staff_recipients(rdb, REGION_B) == STAFF


@pytest.mark.asyncio
async def test_the_sweep_sends_what_a_lost_call_left(rdb):
    await quest_world._event(rdb, quest_world.EVENT_MOB_KILLED, "unique_mob_death:79", datetime.utcnow(),
                             mob_template_id=MOB, mob_name="Тролль-матриарх", location_id=LOC_B)
    await rdb.commit()
    with publish_mock() as pub:
        await quest_failure.sweep_once(session_factory=factory(rdb))
    assert pub.await_count == len(STAFF)
    assert pub.await_args_list[0].args[1].startswith("Предгорья: убит уникальный")


# ============================================================================================= routes / auth

def _who(role="user", permissions=()):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"id": 42, "username": "tester", "role": role, "permissions": list(permissions)}
    return resp


AUTH = {"Authorization": "Bearer t"}
ROUTES = [
    ("get", "/locations/admin/region-quests", None),
    ("get", "/locations/admin/region-quests/regions", None),
    ("get", "/locations/admin/region-quests/attention", None),
    ("get", "/locations/admin/region-quests/attention/count", None),
    ("post", "/locations/admin/region-quests/attention/ack", {"key": "cont:q1:0", "status": "accepted"}),
    ("put", "/locations/admin/region-quests/quests/1/note", {"note": "x"}),
]


def _call(client, method, url, body, headers=None):
    kwargs = {"headers": headers or {}}
    if body is not None:
        kwargs["json"] = body
    return getattr(client, method)(url, **kwargs)


@pytest.mark.parametrize("method,url,body", ROUTES)
def test_routes_need_a_token(client, method, url, body):
    assert _call(client, method, url, body).status_code == 401


@pytest.mark.parametrize("method,url,body", ROUTES)
def test_routes_need_quests_monitor(client, method, url, body):
    # a moderator without the permission (revoked) and an editor are refused
    with patch.object(auth_http.requests, "get", return_value=_who("moderator", ["quests:progress"])):
        assert _call(client, method, url, body, AUTH).status_code == 403
    with patch.object(auth_http.requests, "get", return_value=_who("editor", ["quests:read"])):
        assert _call(client, method, url, body, AUTH).status_code == 403


@pytest.mark.parametrize("params", [
    {"region": "1 OR 1=1"}, {"region": "-1"}, {"region": "ALL"}, {"group": "bogus"}, {"state": "open'--"},
    {"closed_within_days": 0}, {"closed_within_days": 366}, {"q": "x" * 101},
])
def test_region_page_params_are_validated(client, params):
    with patch.object(auth_http.requests, "get", return_value=_who("admin", ["quests:monitor"])):
        assert client.get("/locations/admin/region-quests", params=params, headers=AUTH).status_code == 422


@pytest.mark.parametrize("body", [
    {"key": "cont:q1:0", "status": "done"}, {"key": "", "status": "accepted"},
    {"key": "cont:q1:0", "status": "accepted", "note": "x" * 2001},
])
def test_ack_body_is_validated(client, body):
    with patch.object(auth_http.requests, "get", return_value=_who("admin", ["quests:monitor"])):
        assert client.post("/locations/admin/region-quests/attention/ack", json=body,
                           headers=AUTH).status_code == 422


def test_note_with_non_int_id_is_422(client):
    with patch.object(auth_http.requests, "get", return_value=_who("admin", ["quests:monitor"])):
        assert client.put("/locations/admin/region-quests/quests/1%20OR%201=1/note", json={"note": "x"},
                          headers=AUTH).status_code == 422
