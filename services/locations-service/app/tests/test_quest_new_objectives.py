"""FEAT-219 task #3 — quest engine: the 6 new objective types, params filters (incl. kill location / region),
per-event `source_key` receipts + `skipped`, the RP-post events, the gathering emitter and the notification
collector (quest_notify) on a real aiosqlite session. Only RabbitMQ and the region lookup are mocked.
QA task #9 extends this.
"""

import asyncio
import os
import sys
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_notify  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


CHAR, USER, NPC, NPC_B, MOB = 100, 5, 9, 10, 77
LOC_A, LOC_B, REGION_A, REGION_B = 1, 2, 501, 502
HERB, SWORD, DUNGEON = 31, 32, 3

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0, "
    "npc_status TEXT NOT NULL DEFAULT 'alive')",
    "CREATE TABLE character_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, "
    "item_id INTEGER, quantity INTEGER)",
    "CREATE TABLE Locations (id INTEGER PRIMARY KEY, name TEXT)",
)
_MODELS = (models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest, models.CharacterQuestProgress,
           models.QuestEventReceipt, models.QuestPrerequisite, models.QuestRewardOption,
           # FEAT-220: stages / stage path; dialogue options are scanned for quest references
           models.QuestStage, models.CharacterQuestStage, models.DialogueTree, models.DialogueNode, models.DialogueOption)


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'q219.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.execute(text("INSERT INTO characters (id, name, user_id, level) VALUES (:c, 'Ашари', :u, 10)"),
                           {"c": CHAR, "u": USER})
        await conn.execute(text("INSERT INTO characters (id, name, is_npc, current_location_id) VALUES "
                                "(:a, 'Наставник', 1, :la), (:b, 'Хранитель тропы', 1, :lb)"),
                           {"a": NPC, "b": NPC_B, "la": LOC_A, "lb": LOC_B})
        await conn.execute(text("INSERT INTO Locations VALUES (1, 'Застава'), (2, 'Перекрёсток')"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


@pytest.fixture(autouse=True)
def _regions(monkeypatch):
    regions = {LOC_A: REGION_A, LOC_B: REGION_B}
    calls = []

    async def _resolve(session, location_id):
        calls.append(location_id)
        return regions.get(int(location_id)), None

    monkeypatch.setattr(crud.econ_ledger, "resolve_location", _resolve)
    return calls


async def _quest(db, qid, objectives, turn_in_mode="journal", turn_in_npc_id=None, npc_id=NPC, active=True):
    """objectives = [(oid, type, target, count, params)]"""
    db.add(models.Quest(id=qid, npc_id=npc_id, title=f"Квест {qid}", description="", quest_type="standard",
                        min_level=1, reward_currency=0, reward_exp=0, is_active=True,
                        turn_in_mode=turn_in_mode, turn_in_npc_id=turn_in_npc_id))
    for i, (oid, otype, target, count, params) in enumerate(objectives):
        db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Цель {oid}", objective_type=otype,
                                     target_id=target, target_count=count, sort_order=i, params=params))
    if active:
        db.add(models.CharacterQuest(id=qid, character_id=CHAR, quest_id=qid, status="active"))
        for oid, *_ in objectives:
            db.add(models.CharacterQuestProgress(character_quest_id=qid, objective_id=oid,
                                                 current_count=0, is_completed=False))
    await db.commit()


async def _count(db, oid):
    row = (await db.execute(text("SELECT current_count, is_completed FROM character_quest_progress "
                                 "WHERE objective_id = :o"), {"o": oid})).first()
    return int(row[0]), bool(row[1])


def _ev(event_type, target=None, inc=1, meta=None, key=None):
    e = {"character_id": CHAR, "event_type": event_type, "target_id": target, "increment": inc, "meta": meta}
    if key:
        e["source_key"] = key
    return e


async def _batch(db, events, key=None, transitions=None):
    return await crud.process_quest_event_batch(db, key, events, transitions)


# ------------------------------------------------------------------------------------------------ matcher

class TestNewObjectiveTypes:

    @pytest.mark.parametrize("params, meta, counts", [
        ({"min_chars": 500}, {"chars": 499, "intents": []}, False),
        ({"min_chars": 500}, {"chars": 500, "intents": []}, True),
        ({"min_chars": 300, "intent": "npc_dialogue"}, {"chars": 900, "intents": []}, False),
        ({"min_chars": 300, "intent": "npc_dialogue"},
         {"chars": 900, "intents": [{"action_type": "combat", "targets": [NPC]}]}, False),
        ({"min_chars": 300, "intent": "npc_dialogue"},
         {"chars": 900, "intents": [{"action_type": "npc_dialogue", "targets": [NPC_B]}]}, True),
        ({"min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC},
         {"chars": 900, "intents": [{"action_type": "npc_dialogue", "targets": [NPC_B]}]}, False),
        ({"min_chars": 300, "intent": "npc_dialogue", "intent_target_id": NPC},
         {"chars": 900, "intents": [{"action_type": "npc_dialogue", "targets": [NPC_B, NPC]}]}, True),
        (None, {"chars": 299}, False),   # no params -> the general 300 minimum
        (None, {"chars": 300}, True),
    ])
    async def test_rp_post(self, db, params, meta, counts):
        await _quest(db, 1, [(11, "rp_post", LOC_A, 1, params)])
        # FEAT-237: the post selected this objective (strict mode — see test_post_quest_objectives.py)
        await _batch(db, [_ev("rp_post", LOC_A, meta={**meta, "quest_objective_ids": [11]})])
        assert (await _count(db, 11))[0] == (1 if counts else 0)

    async def test_rp_post_location_target(self, db):
        await _quest(db, 1, [(11, "rp_post", LOC_A, 2, {"min_chars": 300}), (12, "rp_post", None, 2, None)])
        await _batch(db, [_ev("rp_post", LOC_B, meta={"chars": 400, "quest_objective_ids": [11, 12]})])
        assert await _count(db, 11) == (0, False)
        assert await _count(db, 12) == (1, False)

    async def test_craft_item_counts_quantity_and_filters_profession(self, db):
        await _quest(db, 1, [(11, "craft_item", SWORD, 5, {"profession_id": 2}),
                             (12, "craft_item", None, 5, None),
                             (13, "craft_item", HERB, 5, None)])
        await _batch(db, [_ev("craft_item", SWORD, 3, {"profession_id": 2, "kind": "craft"}),
                          _ev("craft_item", SWORD, 1, {"profession_id": 1, "kind": "refine"})])
        assert await _count(db, 11) == (3, False)
        assert await _count(db, 12) == (4, False)
        assert await _count(db, 13) == (0, False)

    async def test_gather_resource_skill_filter(self, db):
        await _quest(db, 1, [(11, "gather_resource", None, 3, {"skill_slug": "herbalism"}),
                             (12, "gather_resource", HERB, 3, None)])
        await _batch(db, [_ev("gather_resource", HERB, 2, {"skill_slug": "herbalism"}),
                          _ev("gather_resource", HERB, 2, {"skill_slug": "mining"})])
        assert await _count(db, 11) == (2, False)
        assert await _count(db, 12) == (3, True)

    async def test_complete_dungeon(self, db):
        await _quest(db, 1, [(11, "complete_dungeon", DUNGEON, 1, None), (12, "complete_dungeon", 99, 1, None)])
        await _batch(db, [_ev("complete_dungeon", DUNGEON, meta={"location_id": LOC_A})])
        assert await _count(db, 11) == (1, True)
        assert await _count(db, 12) == (0, False)

    async def test_escort_and_cargo_regions(self, db):
        await _quest(db, 1, [(11, "escort_caravan", None, 3, {"from_region_id": REGION_A}),
                             (12, "escort_caravan", None, 3, {"to_region_id": REGION_A}),
                             (13, "deliver_cargo", None, 3, {"to_region_id": REGION_B}),
                             (14, "deliver_cargo", None, 3, None)])
        await _batch(db, [_ev("escort_caravan", meta={"from_region_id": REGION_A, "to_region_id": REGION_B,
                                                      "contraband": True}),
                          _ev("deliver_cargo", meta={"to_region_id": REGION_B, "port_location_id": LOC_B}),
                          _ev("deliver_cargo", meta={"to_region_id": None})])
        assert [(await _count(db, o))[0] for o in (11, 12, 13, 14)] == [1, 0, 1, 2]

    async def test_new_events_do_not_touch_old_types(self, db):
        await _quest(db, 1, [(11, "write_posts", None, 3, None), (12, "kill_mob_any", None, 3, None)])
        await _batch(db, [_ev("rp_post", LOC_A, meta={"chars": 900}), _ev("craft_item", SWORD),
                          _ev("complete_dungeon", DUNGEON)])
        assert await _count(db, 11) == (0, False)
        assert await _count(db, 12) == (0, False)


class TestKillPlaceFilters:

    async def test_location_filter(self, db):
        await _quest(db, 1, [(11, "kill_mob", MOB, 5, {"location_id": LOC_A}),
                             (12, "defeat_any", None, 5, {"location_id": LOC_A})])
        await _batch(db, [_ev("kill_mob", MOB, meta={"tier": "normal", "location_id": LOC_A}),
                          _ev("kill_mob", MOB, meta={"tier": "normal", "location_id": LOC_B}),
                          _ev("kill_mob", MOB, meta={"tier": "normal"})])  # no location -> no match
        assert await _count(db, 11) == (1, False)
        assert await _count(db, 12) == (1, False)

    async def test_region_filter_resolves_each_location_once_per_batch(self, db, _regions):
        await _quest(db, 1, [(11, "kill_mob_any", None, 9, {"region_id": REGION_A}),
                             (12, "kill_mob_tier", 3, 9, {"region_id": REGION_B}),
                             (13, "kill_mob_any", None, 9, None)])
        kill_a = _ev("kill_mob", MOB, meta={"tier": "boss", "location_id": LOC_A})
        kill_b = _ev("kill_mob", MOB, meta={"tier": "boss", "location_id": LOC_B})
        await _batch(db, [kill_a, kill_a, kill_b, _ev("kill_mob", MOB, meta={"tier": "boss"})])
        assert [(await _count(db, o))[0] for o in (11, 12, 13)] == [2, 1, 4]
        assert sorted(_regions) == [LOC_A, LOC_B]

    async def test_meta_garbage_never_raises(self, db):
        await _quest(db, 1, [(11, "kill_mob_any", None, 9, {"location_id": LOC_A})])
        await _batch(db, [_ev("kill_mob", MOB, meta={"location_id": "x"}), _ev("kill_mob", MOB, meta=None)])
        assert await _count(db, 11) == (0, False)


# ----------------------------------------------------------------------------------------- per-event keys

class TestPerEventKeys:

    async def test_same_key_twice_in_one_batch_and_across_batches(self, db):
        await _quest(db, 1, [(11, "complete_dungeon", None, 5, None)])
        first = await _batch(db, [_ev("complete_dungeon", DUNGEON, key="dungeon:1:20261213:100"),
                                  _ev("complete_dungeon", DUNGEON, key="dungeon:1:20261213:100"),
                                  _ev("complete_dungeon", DUNGEON, key="dungeon:2:20261213:100")])
        assert first == {"duplicate": False, "updated": 2, "skipped": 1}
        again = await _batch(db, [_ev("complete_dungeon", DUNGEON, key="dungeon:2:20261213:100"),
                                  _ev("complete_dungeon", DUNGEON)])  # no key -> always counts
        assert again == {"duplicate": False, "updated": 1, "skipped": 1}
        assert await _count(db, 11) == (3, False)

    async def test_batch_key_still_wins(self, db):
        await _quest(db, 1, [(11, "complete_dungeon", None, 5, None)])
        await _batch(db, [_ev("complete_dungeon", DUNGEON, key="e1")], key="b1")
        assert await _batch(db, [_ev("complete_dungeon", DUNGEON, key="e2")], key="b1") == \
            {"duplicate": True, "updated": 0, "skipped": 0}
        assert await _count(db, 11) == (1, False)

    async def test_a_skipped_event_leaves_a_receipt_only_once(self, db):
        await _batch(db, [_ev("craft_item", SWORD, key="k"), _ev("craft_item", SWORD, key="k")])
        assert (await db.execute(text("SELECT COUNT(*) FROM quest_event_receipts"))).scalar() == 1

    async def test_transitions_collect_only_fresh_completions(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 2, None), (12, "craft_item", None, 5, None)])
        transitions = []
        await _batch(db, [_ev("craft_item", SWORD, 2)], transitions=transitions)
        assert [(t["objective_id"], t["character_quest_id"], t["description"]) for t in transitions] == \
            [(11, 1, "Цель 11")]
        transitions.clear()
        await _batch(db, [_ev("craft_item", SWORD, 2)], transitions=transitions)
        assert transitions == []


# ------------------------------------------------------------------------------------------- emitters

class TestEmitters:

    def test_post_events_carry_counters_and_rp_post(self):
        # FEAT-237: one rp_post per objective selected in the post, keyed per post + objective;
        # stage 1b: the counters only for selected chips too — none here
        events = main._post_quest_events(LOC_A, 640, [{"action_type": "npc_dialogue", "targets": [NPC]}], 7, [11])
        assert [e["event_type"] for e in events] == ["rp_post"]
        sel = [{"objective_id": 11, "objective_type": "rp_post", "min_chars": 300},
               {"objective_id": 12, "objective_type": "write_posts", "min_chars": 300}]
        assert [e["event_type"] for e in main._post_quest_events(LOC_A, 640, [], 7, sel)] == [
            "rp_post", "write_posts"]
        assert events[-1] == {"event_type": "rp_post", "target_id": LOC_A, "source_key": "rpq:7:11",
                              "meta": {"chars": 640, "intents": [{"action_type": "npc_dialogue",
                                                                  "targets": [NPC]}],
                                       "quest_objective_ids": [11]}}

    @pytest.mark.real_quest_emit
    async def test_emit_runs_one_batch_in_its_own_session_and_notifies(self, db):
        await _quest(db, 1, [(11, "rp_post", LOC_A, 1, {"min_chars": 300, "intent": "npc_dialogue"}),
                             (12, "write_posts", None, 1, None)])

        class _Own:
            async def __aenter__(self_inner):
                return db

            async def __aexit__(self_inner, *exc):
                return False

        notify = AsyncMock()
        with patch.object(main, "async_session", lambda: _Own()), \
                patch.object(main.quest_notify, "notify_transitions", notify):
            await main._emit_quest_events(CHAR, main._post_quest_events(
                LOC_A, 700, [{"action_type": "npc_dialogue", "targets": [NPC]}], 1,
                [{"objective_id": 11, "objective_type": "rp_post", "min_chars": 300},
                 {"objective_id": 12, "objective_type": "write_posts", "min_chars": 300}]))
        assert await _count(db, 11) == (1, True)
        assert await _count(db, 12) == (1, True)
        assert sorted(t["objective_id"] for t in notify.await_args.args[0]) == [11, 12]

    async def test_emit_swallows_errors(self):
        class _Boom:
            async def __aenter__(self_inner):
                raise RuntimeError("db down")

            async def __aexit__(self_inner, *exc):
                return False

        with patch.object(main, "async_session", lambda: _Boom()):
            await main._emit_quest_events(CHAR, [{"event_type": "write_posts"}])  # no exception

    async def test_gather_emitter_keys_and_quantity(self, db):
        await db.execute(text("CREATE TABLE gathering_nodes (id INTEGER PRIMARY KEY, location_id INTEGER)"))
        await db.execute(text("CREATE TABLE gathering_sessions (id INTEGER PRIMARY KEY, node_id INTEGER, "
                              "started_at TEXT)"))
        await db.execute(text("INSERT INTO gathering_nodes VALUES (4, :l)"), {"l": LOC_A})
        await db.execute(text("INSERT INTO gathering_sessions VALUES (7, 4, '2026-12-13 10:00:00'), "
                              "(8, 4, '2026-12-13 11:00:00')"))
        await db.commit()
        await _quest(db, 1, [(11, "gather_resource", HERB, 10, {"skill_slug": "herbalism"})])
        summaries = [
            {"session_id": 7, "character_id": CHAR, "status": "completed", "result_quantity": 3,
             "result_item_id": HERB, "skill_slug": "herbalism"},
            {"session_id": 8, "character_id": CHAR, "status": "inventory_full", "result_quantity": 0,
             "result_item_id": HERB, "skill_slug": "herbalism"},
        ]
        await crud.emit_gather_quest_events(db, summaries)
        await crud.emit_gather_quest_events(db, summaries)  # replay -> skipped by the key
        assert await _count(db, 11) == (3, False)
        keys = [r[0] for r in (await db.execute(text("SELECT source_key FROM quest_event_receipts"))).fetchall()]
        assert keys == ["gather:7:20261213100000"]

    async def test_gather_emitter_never_raises(self, db):
        await crud.emit_gather_quest_events(db, [{"session_id": 1, "character_id": CHAR, "status": "completed",
                                                   "result_quantity": 2, "result_item_id": HERB}])


# --------------------------------------------------------------------------------------- notifications

@pytest.mark.real_quest_notify
class TestNotifications:

    async def _done(self, db, events):
        transitions = []
        await _batch(db, events, transitions=transitions)
        return transitions

    async def test_objective_done_then_ready_exactly_once(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None), (12, "gather_resource", None, 1, None)])
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert [(m["kind"], m["message"], m["user_id"]) for m in msgs] == [
            ("objective_done", "Цель выполнена: Цель 11 — «Квест 1»", USER)]
        msgs = await quest_notify.build_transition_messages(
            db, await self._done(db, [_ev("gather_resource", HERB)]))
        assert [(m["kind"], m["message"]) for m in msgs] == [("ready", "Задание «Квест 1» можно сдать")]
        # the same transition list again (a concurrent batch) -> no second «можно сдать»
        assert await quest_notify.build_transition_messages(
            db, [{"character_quest_id": 1, "description": "Цель 12"}]) == []

    async def test_several_objectives_in_one_batch_one_message(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None), (12, "craft_item", None, 1, None),
                             (13, "complete_dungeon", None, 1, None)])
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert [m["message"] for m in msgs] == ["Цели выполнены: Цель 11; Цель 12 — «Квест 1»"]

    async def test_ready_in_npc_mode_names_npc_and_place(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert msgs[0]["message"] == "Задание «Квест 1» можно сдать у НПС «Хранитель тропы» (Перекрёсток)"

    async def test_dead_turn_in_npc_falls_back_to_plain_text(self, db):
        await db.execute(text("UPDATE characters SET npc_status = 'dead' WHERE id = :n"), {"n": NPC_B})
        await _quest(db, 1, [(11, "craft_item", None, 1, None)], turn_in_mode="npc", turn_in_npc_id=NPC_B)
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert msgs[0]["message"] == "Задание «Квест 1» можно сдать"

    async def test_admin_objective_edit_resets_the_ready_claim(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert (await db.execute(text("SELECT ready_notified_at FROM character_quests"))).scalar() is not None
        quest = (await db.execute(
            crud.select(models.Quest).options(crud.selectinload(models.Quest.objectives))
            .where(models.Quest.id == 1))).scalars().first()
        payload = [{"id": 11, "description": "Цель 11", "objective_type": "craft_item", "target_count": 2}]
        await crud._sync_quest_objectives(db, quest, payload)
        await db.commit()
        assert (await db.execute(text("SELECT ready_notified_at FROM character_quests"))).scalar() is None

    async def test_npc_characters_and_deliver_rows_resolve(self, db):
        await _quest(db, 1, [(11, "deliver", HERB, 1, None), (12, "craft_item", None, 1, None)])
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                              "WHERE objective_id = 11"))
        await db.commit()
        msgs = await quest_notify.build_transition_messages(
            db, [{"character_id": CHAR, "quest_id": 1, "objective_id": 11}])
        assert [m["message"] for m in msgs] == ["Цель выполнена: Цель 11 — «Квест 1»"]
        await db.execute(text("UPDATE characters SET is_npc = 1 WHERE id = :c"), {"c": CHAR})
        await db.commit()
        assert await quest_notify.build_transition_messages(
            db, [{"character_quest_id": 1, "description": "Цель 12"}]) == []

    async def test_publish_payload(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        transitions = await self._done(db, [_ev("craft_item", SWORD)])

        class _Own:
            async def __aenter__(self_inner):
                return db

            async def __aexit__(self_inner, *exc):
                return False

        publish = AsyncMock()
        with patch.object(quest_notify, "async_session", lambda: _Own()), \
                patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            await quest_notify.notify_transitions(transitions)
        publish.assert_awaited_once_with(
            USER, "Задание «Квест 1» можно сдать", category="progress", ws_type="quest_update",
            ws_data={"character_id": CHAR, "quest_id": 1, "kind": "ready"})

    async def test_unlock_only_on_first_completion_and_when_all_met(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await _quest(db, 2, [(21, "craft_item", None, 1, None)], npc_id=NPC_B, active=False)
        await _quest(db, 3, [(31, "craft_item", None, 1, None)], active=False)
        await _quest(db, 4, [(41, "craft_item", None, 1, None)], active=False)
        db.add_all([models.QuestPrerequisite(quest_id=2, required_quest_id=1),
                    models.QuestPrerequisite(quest_id=3, required_quest_id=1),
                    models.QuestPrerequisite(quest_id=3, required_quest_id=4)])  # 3 still needs quest 4
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 1"))
        await db.commit()
        msgs = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [(m["quest_id"], m["message"], m["kind"]) for m in msgs] == [
            (2, "Доступно новое задание «Квест 2» — Хранитель тропы (Перекрёсток)", "unlocked")]
        # a second completion of the same quest (repeatable) announces nothing
        db.add(models.CharacterQuest(id=9, character_id=CHAR, quest_id=1, status="completed"))
        await db.commit()
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []

    async def test_unlock_skips_taken_quests(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await _quest(db, 2, [(21, "craft_item", None, 1, None)])  # already active
        db.add(models.QuestPrerequisite(quest_id=2, required_quest_id=1))
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 1"))
        await db.commit()
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []

    async def test_errors_are_swallowed(self):
        class _Boom:
            async def __aenter__(self_inner):
                raise RuntimeError("db down")

            async def __aexit__(self_inner, *exc):
                return False

        with patch.object(quest_notify, "async_session", lambda: _Boom()):
            await quest_notify.notify_transitions([{"character_quest_id": 1, "description": "x"}])
            await quest_notify.notify_unlocks(CHAR, 1)


class TestPublisher:

    def test_defaults_keep_the_old_payload(self):
        import rabbitmq_publisher
        sent = []
        with patch.object(rabbitmq_publisher, "_publish_sync", sent.append):
            rabbitmq_publisher.publish_notification_sync(7, "hi")
            rabbitmq_publisher.publish_notification_sync(7, "q", category="progress", ws_type="quest_update",
                                                          ws_data={"kind": "ready"})
        assert sent == [
            {"target_type": "user", "target_value": 7, "message": "hi", "category": "world"},
            {"target_type": "user", "target_value": 7, "message": "q", "category": "progress",
             "ws_type": "quest_update", "ws_data": {"kind": "ready"}},
        ]


# ═════════════════════════════════════════════════════════════════════════════════════════════════════
# QA task #9 — extensions: engine matrix gaps, batch route + internal token, more notification cases,
# schema-copy parity, migration 065, security
# ═════════════════════════════════════════════════════════════════════════════════════════════════════

import importlib.util  # noqa: E402
import inspect  # noqa: E402
import re  # noqa: E402

from fastapi import BackgroundTasks, HTTPException  # noqa: E402
from pydantic import ValidationError  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402

import schemas  # noqa: E402

INJECTION = "x' OR '1'='1'; DROP TABLE quest_event_receipts; --"


class TestEngineMatrixQA:

    @pytest.mark.parametrize("otype, target, params, event, ev_target, meta, counts", [
        # kill_mob_tier + location filter
        ("kill_mob_tier", 3, {"location_id": LOC_A}, "kill_mob", MOB, {"tier": "boss", "location_id": LOC_A}, 1),
        ("kill_mob_tier", 3, {"location_id": LOC_A}, "kill_mob", MOB, {"tier": "elite", "location_id": LOC_A}, 0),
        # defeat_npc + region filter
        ("defeat_npc", NPC, {"region_id": REGION_B}, "defeat_npc", NPC, {"location_id": LOC_B}, 1),
        ("defeat_npc", NPC, {"region_id": REGION_B}, "defeat_npc", NPC, {"location_id": LOC_A}, 0),
        ("defeat_npc", NPC, {"region_id": REGION_B}, "defeat_npc", NPC, None, 0),
        ("defeat_any", None, {"region_id": REGION_A}, "defeat_npc", NPC_B, {"location_id": LOC_A}, 1),
        # a location without a region never matches a region filter
        ("kill_mob_any", None, {"region_id": REGION_A}, "kill_mob", MOB, {"location_id": 99}, 0),
        # rp_post: a target filter of the intent ignores other intents' targets
        ("rp_post", None, {"min_chars": 300, "intent": "combat", "intent_target_id": MOB}, "rp_post", LOC_A,
         {"chars": 400, "intents": [{"action_type": "npc_dialogue", "targets": [MOB]}]}, 0),
        ("rp_post", None, {"min_chars": 300, "intent": "combat", "intent_target_id": MOB}, "rp_post", LOC_A,
         {"chars": 400, "intents": [{"action_type": "npc_dialogue", "targets": [MOB]},
                                    {"action_type": "combat", "targets": [MOB]}]}, 1),
        ("rp_post", None, {"min_chars": 300}, "rp_post", LOC_A, {"chars": "much"}, 0),     # garbage meta
        ("rp_post", None, {"min_chars": 300}, "rp_post", LOC_A, None, 0),
        # craft: a profession filter needs the event's profession
        ("craft_item", None, {"profession_id": 2}, "craft_item", SWORD, None, 0),
        # gather: an item target
        ("gather_resource", HERB, None, "gather_resource", SWORD, {"skill_slug": "mining"}, 0),
        # escort / cargo with missing meta
        ("escort_caravan", None, {"to_region_id": REGION_B}, "escort_caravan", None, None, 0),
        ("escort_caravan", None, None, "escort_caravan", None, None, 1),
        ("deliver_cargo", None, {"to_region_id": REGION_B}, "deliver_cargo", None, {"to_region_id": "502"}, 1),
        # the new events never count for each other
        ("escort_caravan", None, None, "deliver_cargo", None, {"to_region_id": REGION_B}, 0),
        ("deliver_cargo", None, None, "escort_caravan", None, {"to_region_id": REGION_B}, 0),
        ("complete_dungeon", None, None, "craft_item", SWORD, None, 0),
        ("craft_item", None, None, "gather_resource", HERB, None, 0),
    ])
    async def test_one_event(self, db, otype, target, params, event, ev_target, meta, counts):
        await _quest(db, 1, [(11, otype, target, 5, params)])
        if event == "rp_post" and isinstance(meta, dict):
            meta = {**meta, "quest_objective_ids": [11]}  # FEAT-237: selected in the post
        await _batch(db, [_ev(event, ev_target, meta=meta)])
        assert (await _count(db, 11))[0] == counts

    async def test_increment_is_clamped_and_finished_never_moves(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 3, None)])
        await _batch(db, [_ev("craft_item", SWORD, 50)])
        assert await _count(db, 11) == (3, True)
        assert (await _batch(db, [_ev("craft_item", SWORD, 1)]))["updated"] == 0

    async def test_other_characters_and_finished_quests_untouched(self, db):
        await _quest(db, 1, [(11, "complete_dungeon", None, 5, None)])
        await db.execute(text("UPDATE character_quests SET status = 'completed'"))
        await db.commit()
        result = await _batch(db, [_ev("complete_dungeon", DUNGEON),
                                   {**_ev("complete_dungeon", DUNGEON), "character_id": 4242}])
        assert result["updated"] == 0 and await _count(db, 11) == (0, False)

    async def test_injection_like_keys_and_events_are_inert(self, db):
        await _quest(db, 1, [(11, "complete_dungeon", None, 5, None)])
        first = await _batch(db, [_ev("complete_dungeon", DUNGEON, key=INJECTION), _ev(INJECTION, DUNGEON)])
        again = await _batch(db, [_ev("complete_dungeon", DUNGEON, key=INJECTION)], key=INJECTION + "b")
        assert (first["updated"], first["skipped"], again["skipped"]) == (1, 0, 1)
        keys = {r[0] for r in (await db.execute(text("SELECT source_key FROM quest_event_receipts"))).fetchall()}
        assert keys == {INJECTION, INJECTION + "b"}

    def test_batch_schema_accepts_new_events_and_bounds_keys(self):
        body = schemas.QuestProgressBatchRequest(events=[
            {"character_id": 1, "event_type": t, "source_key": "k"} for t in
            ("rp_post", "craft_item", "gather_resource", "complete_dungeon", "escort_caravan", "deliver_cargo")])
        assert len(body.events) == 6
        for bad in ("", "x" * 129):
            with pytest.raises(ValidationError):
                schemas.QuestAutoProgressRequest(character_id=1, event_type="craft_item", source_key=bad)
        assert schemas.QuestProgressBatchResponse().skipped == 0


class TestBatchRoute:

    async def test_route_runs_the_engine_and_schedules_notifications(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        tasks = BackgroundTasks()
        body = schemas.QuestProgressBatchRequest(events=[
            {"character_id": CHAR, "event_type": "craft_item", "target_id": SWORD, "source_key": "craft:1"},
            {"character_id": CHAR, "event_type": "craft_item", "target_id": SWORD, "source_key": "craft:1"}])
        result = await main.auto_progress_quests_batch_internal(body, tasks, session=db)
        assert result == {"duplicate": False, "updated": 1, "skipped": 1}
        assert [t.func for t in tasks.tasks] == [quest_notify.notify_transitions]
        assert [r["objective_id"] for r in tasks.tasks[0].args[0]] == [11]

    async def test_no_transition_no_task(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 5, None)])
        tasks = BackgroundTasks()
        body = schemas.QuestProgressBatchRequest(events=[
            {"character_id": CHAR, "event_type": "craft_item", "target_id": SWORD}])
        await main.auto_progress_quests_batch_internal(body, tasks, session=db)
        assert tasks.tasks == []


BATCH_URL = "/locations/quests/internal/auto-progress/batch"
_BATCH_BODY = {"events": [{"character_id": CHAR, "event_type": "craft_item", "target_id": SWORD}]}


class TestInternalToken:

    def test_missing_token_is_401(self, client, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "secret-219")
        assert client.post(BATCH_URL, json=_BATCH_BODY).status_code == 401

    def test_wrong_token_is_401(self, client, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "secret-219")
        resp = client.post(BATCH_URL, json=_BATCH_BODY, headers={"X-Internal-Token": INJECTION})
        assert resp.status_code == 401
        assert "secret-219" not in resp.text

    def test_unconfigured_token_refuses_everything(self, client, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "")
        assert client.post(BATCH_URL, json=_BATCH_BODY, headers={"X-Internal-Token": ""}).status_code == 503

    def test_valid_token_reaches_validation(self, client, monkeypatch):
        monkeypatch.setattr(main, "INTERNAL_SERVICE_TOKEN", "secret-219")
        resp = client.post(BATCH_URL, json={"events": [{"character_id": CHAR, "event_type": "craft_item",
                                                        "source_key": "x" * 129}]},
                           headers={"X-Internal-Token": "secret-219"})
        assert resp.status_code == 422


@pytest.mark.real_quest_notify
class TestNotificationsQA:

    async def _done(self, db, events):
        transitions = []
        await _batch(db, events, transitions=transitions)
        return transitions

    async def test_ready_waits_for_the_collect_items_in_the_bag(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None), (12, "collect", HERB, 2, None)])
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert [m["kind"] for m in msgs] == ["objective_done"]
        assert (await db.execute(text("SELECT ready_notified_at FROM character_quests"))).scalar() is None

    async def test_ready_when_the_bag_already_holds_the_items(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None), (12, "collect", HERB, 2, None)])
        await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) "
                              "VALUES (:c, :i, 2)"), {"c": CHAR, "i": HERB})
        await db.commit()
        msgs = await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        assert [m["kind"] for m in msgs] == ["ready"]

    async def test_no_ready_for_a_quest_that_is_no_longer_active(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        transitions = await self._done(db, [_ev("craft_item", SWORD)])
        await db.execute(text("UPDATE character_quests SET status = 'abandoned'"))
        await db.commit()
        msgs = await quest_notify.build_transition_messages(db, transitions)
        assert "ready" not in [m["kind"] for m in msgs]

    async def test_reset_then_ready_again_after_the_new_objective(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await quest_notify.build_transition_messages(db, await self._done(db, [_ev("craft_item", SWORD)]))
        quest = (await db.execute(
            crud.select(models.Quest).options(crud.selectinload(models.Quest.objectives))
            .where(models.Quest.id == 1))).scalars().first()
        await crud._sync_quest_objectives(db, quest, [
            {"id": 11, "description": "Цель 11", "objective_type": "craft_item", "target_count": 1},
            {"description": "Новая", "objective_type": "complete_dungeon", "target_count": 1}])
        await db.commit()
        new_oid = (await db.execute(text("SELECT id FROM quest_objectives WHERE description = 'Новая'"))).scalar()
        msgs = await quest_notify.build_transition_messages(
            db, await self._done(db, [_ev("complete_dungeon", DUNGEON)]))
        assert [m["kind"] for m in msgs] == ["ready"], new_oid

    async def test_unlock_respects_the_other_requirements(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await _quest(db, 2, [(21, "craft_item", None, 1, None)], active=False)
        await db.execute(text("UPDATE quests SET min_level = 50 WHERE id = 2"))   # the character is level 10
        db.add(models.QuestPrerequisite(quest_id=2, required_quest_id=1))
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 1"))
        await db.commit()
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []

    async def test_unlock_skips_inactive_quests_and_npc_characters(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await _quest(db, 2, [(21, "craft_item", None, 1, None)], active=False)
        await db.execute(text("UPDATE quests SET is_active = 0 WHERE id = 2"))
        db.add(models.QuestPrerequisite(quest_id=2, required_quest_id=1))
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 1"))
        await db.commit()
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []
        await db.execute(text("UPDATE quests SET is_active = 1 WHERE id = 2"))
        await db.execute(text("UPDATE characters SET user_id = NULL WHERE id = :c"), {"c": CHAR})
        await db.commit()
        assert await quest_notify.build_unlock_messages(db, CHAR, 1) == []

    async def test_unlock_publish_payload(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        await _quest(db, 2, [(21, "craft_item", None, 1, None)], active=False, npc_id=NPC_B)
        db.add(models.QuestPrerequisite(quest_id=2, required_quest_id=1))
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 1"))
        await db.commit()

        class _Own:
            async def __aenter__(self_inner):
                return db

            async def __aexit__(self_inner, *exc):
                return False

        publish = AsyncMock()
        with patch.object(quest_notify, "async_session", lambda: _Own()), \
                patch.object(quest_notify.rabbitmq_publisher, "publish_notification", publish):
            await quest_notify.notify_unlocks(CHAR, 1)
        publish.assert_awaited_once_with(
            USER, "Доступно новое задание «Квест 2» — Хранитель тропы (Перекрёсток)", category="progress",
            ws_type="quest_update", ws_data={"character_id": CHAR, "quest_id": 2, "kind": "unlocked"})

    async def test_publish_failure_is_swallowed(self, db):
        await _quest(db, 1, [(11, "craft_item", None, 1, None)])
        transitions = await self._done(db, [_ev("craft_item", SWORD)])

        class _Own:
            async def __aenter__(self_inner):
                return db

            async def __aexit__(self_inner, *exc):
                return False

        with patch.object(quest_notify, "async_session", lambda: _Own()), \
                patch.object(quest_notify.rabbitmq_publisher, "publish_notification",
                             AsyncMock(side_effect=RuntimeError("rabbit down"))):
            await quest_notify.notify_transitions(transitions)   # no exception


class TestEmittersQA:

    def test_post_without_intents(self):
        events = main._post_quest_events(LOC_B, 450, [], 3, [11])
        assert events[-1]["meta"] == {"chars": 450, "intents": [], "quest_objective_ids": [11]}
        assert main._post_quest_events(LOC_B, 450, None, 3, [11])[-1]["meta"]["intents"] == []

    def test_post_intent_without_targets(self):
        events = main._post_quest_events(LOC_B, 450, [{"action_type": "combat"}], 3, [11])
        assert events[-1]["meta"]["intents"] == [{"action_type": "combat", "targets": []}]

    def test_post_routes_use_one_in_process_batch(self):
        for fn in (main.create_new_post, main.move_and_post):
            src = inspect.getsource(fn)
            assert "_emit_quest_events" in src and "_post_quest_events" in src, fn.__name__
            assert '"write_posts"' not in src, fn.__name__

    def test_finalizer_emits_gather_events_after_its_commit(self):
        src = inspect.getsource(crud.finalize_due_sessions)
        assert "emit_gather_quest_events" in src
        assert src.rindex("commit()") < src.rindex("emit_gather_quest_events"), \
            "the gather events must be sent after the session results are committed"

    def test_gather_key_is_stable_and_timestamped(self):
        assert crud.gather_quest_key(7, datetime(2026, 12, 13, 10, 0, 5)) == "gather:7:20261213100005"
        assert crud.gather_quest_key(7, "2026-12-13 10:00:05") == "gather:7:20261213100005"

    async def test_gather_skips_failed_sessions(self, db):
        await db.execute(text("CREATE TABLE gathering_nodes (id INTEGER PRIMARY KEY, location_id INTEGER)"))
        await db.execute(text("CREATE TABLE gathering_sessions (id INTEGER PRIMARY KEY, node_id INTEGER, "
                              "started_at TEXT)"))
        await db.execute(text("INSERT INTO gathering_nodes VALUES (4, 1)"))
        await db.execute(text("INSERT INTO gathering_sessions VALUES (7, 4, '2026-12-13 10:00:00')"))
        await db.commit()
        await _quest(db, 1, [(11, "gather_resource", None, 10, None)])
        await crud.emit_gather_quest_events(db, [
            {"session_id": 7, "character_id": CHAR, "status": "failed", "result_quantity": 3,
             "result_item_id": HERB, "skill_slug": "herbalism"}])
        assert await _count(db, 11) == (0, False)


class TestSchemaCopyParity:
    """schemas.py keeps copies of crud constants (no crud import there) — they must not drift."""

    def test_rp_post_intents_mirror_the_gated_post_types(self):
        assert set(schemas.QUEST_RP_POST_INTENTS) == set(crud.GATED_POST_TYPES)
        assert len(schemas.QUEST_RP_POST_INTENTS) == len(set(schemas.QUEST_RP_POST_INTENTS))

    def test_gather_skill_slugs_mirror_the_gathering_categories(self):
        assert set(schemas.QUEST_GATHER_SKILL_SLUGS) == set(crud._CATEGORY_TO_SKILL_SLUG.values())

    def test_every_param_type_is_a_saveable_objective_type(self):
        assert set(schemas.QUEST_OBJECTIVE_PARAM_KEYS) <= set(schemas.QUEST_OBJECTIVE_TYPES)
        assert schemas.QUEST_KILL_OBJECTIVE_TYPES == crud.QUEST_PLACE_FILTERED_TYPES

    def test_rp_post_minimum_matches_the_engine_default(self):
        assert schemas.QUEST_RP_POST_MIN_CHARS == crud.QUEST_RP_POST_DEFAULT_MIN_CHARS

    def test_every_new_event_is_known_to_the_engine(self):
        for event_type in ("rp_post", "craft_item", "gather_resource", "complete_dungeon", "escort_caravan",
                           "deliver_cargo"):
            assert event_type in crud._quest_event_types(event_type, {}), event_type


# ------------------------------------------------------------------------------------------- migration 065

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VERSIONS_DIR = os.path.join(APP_DIR, "alembic", "versions")


def _load_migration(name):
    spec = importlib.util.spec_from_file_location(f"mig_{name}", os.path.join(VERSIONS_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_PRE065_DDL = (
    "CREATE TABLE quests (id INTEGER PRIMARY KEY, npc_id INTEGER, title TEXT)",
    "CREATE TABLE quest_objectives (id INTEGER PRIMARY KEY, quest_id INTEGER, objective_type TEXT)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, "
    "status TEXT, completed_at TEXT)",
)


def _migrate(conn, mod, direction="upgrade"):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


def _shape(conn):
    from sqlalchemy import inspect as sa_inspect
    insp = sa_inspect(conn)
    tables = set(insp.get_table_names())
    return {
        "tables": tables,
        "quests": {c["name"] for c in insp.get_columns("quests")},
        "objectives": {c["name"] for c in insp.get_columns("quest_objectives")},
        "cq": {c["name"] for c in insp.get_columns("character_quests")},
        "cq_indexes": {i["name"] for i in insp.get_indexes("character_quests")},
    }


class TestMigration065:

    def test_revision_chain_and_single_head(self):
        mod = _load_migration("065_quest_mechanics_a")
        assert (mod.revision, mod.down_revision) == ("065_quest_mechanics_a", "064_quest_progress_repair")
        assert len(mod.revision) <= 32
        revisions, downs = set(), set()
        for name in os.listdir(VERSIONS_DIR):
            if not name.endswith(".py"):
                continue
            src = open(os.path.join(VERSIONS_DIR, name), encoding="utf-8").read()
            rev = re.search(r"^revision\s*(?::\s*str\s*)?=\s*['\"]([^'\"]+)['\"]", src, re.M)
            down = re.search(r"^down_revision\s*(?::[^=]+)?=\s*['\"]([^'\"]+)['\"]", src, re.M)
            if rev:
                revisions.add(rev.group(1))
            if down:
                downs.add(down.group(1))
        assert "065_quest_mechanics_a" in downs          # FEAT-220: 066 builds on it
        assert len(revisions - downs) == 1              # still a single head

    def test_every_fk_column_has_its_own_index(self):
        src = inspect.getsource(_load_migration("065_quest_mechanics_a").upgrade)
        assert "PrimaryKeyConstraint('quest_id', 'required_quest_id')" in src     # backs fk_qp_quest
        assert "sa.Index(PREREQ_REQUIRED_INDEX, 'required_quest_id')" in src     # backs fk_qp_required
        assert "sa.Index(OPTION_QUEST_INDEX, 'quest_id')" in src                 # backs fk_qro_quest
        assert "ondelete='RESTRICT'" in src and src.count("ondelete='CASCADE'") == 2
        assert "reward_option_id', sa.BigInteger(), nullable=True)" in src
        assert "ForeignKey" not in src.split("reward_option_id")[1].split(")")[0], "no FK on purpose"

    def test_models_match_the_migration(self):
        assert models.Quest.__table__.c.turn_in_mode.server_default is not None
        assert {i.name for i in models.CharacterQuest.__table__.indexes} >= {"ix_cq_char_status_done"}
        assert {i.name for i in models.QuestPrerequisite.__table__.indexes} == {"ix_qp_required"}
        assert {i.name for i in models.QuestRewardOption.__table__.indexes} == {"ix_qro_quest"}

    def test_upgrade_twice_then_downgrade_twice(self, tmp_path):
        mod = _load_migration("065_quest_mechanics_a")
        engine = create_engine(f"sqlite:///{tmp_path / 'm065.db'}")
        with engine.begin() as conn:
            for ddl in _PRE065_DDL:
                conn.execute(text(ddl))
            conn.execute(text("INSERT INTO quests VALUES (1, 9, 'Старый квест')"))
            conn.execute(text("INSERT INTO character_quests VALUES (1, 100, 1, 'completed', '2026-12-01')"))
            before = _shape(conn)
            _migrate(conn, mod)
            once = _shape(conn)
            _migrate(conn, mod)                       # idempotent: a repeated run changes nothing
            assert _shape(conn) == once
            assert {"quest_prerequisites", "quest_reward_options"} <= once["tables"]
            assert {"turn_in_mode", "turn_in_npc_id"} <= once["quests"]
            assert "params" in once["objectives"]
            assert {"reward_option_id", "reward_snapshot", "ready_notified_at"} <= once["cq"]
            assert "ix_cq_char_status_done" in once["cq_indexes"]
            # existing rows: defaulted / NULL, no backfill
            assert conn.execute(text("SELECT turn_in_mode, turn_in_npc_id FROM quests")).first() == ("journal", None)
            assert tuple(conn.execute(text(
                "SELECT reward_option_id, reward_snapshot, ready_notified_at FROM character_quests")).first()) == \
                (None, None, None)
            _migrate(conn, mod, "downgrade")
            assert _shape(conn) == before
            _migrate(conn, mod, "downgrade")          # a repeated downgrade is a no-op too
            assert _shape(conn) == before
            assert conn.execute(text("SELECT title FROM quests")).scalar() == "Старый квест"
        engine.dispose()

    def test_upgrade_completes_a_half_applied_schema(self, tmp_path):
        mod = _load_migration("065_quest_mechanics_a")
        engine = create_engine(f"sqlite:///{tmp_path / 'm065h.db'}")
        with engine.begin() as conn:
            for ddl in _PRE065_DDL:
                conn.execute(text(ddl))
            # MySQL DDL is not transactional: a crash left some of the steps applied
            conn.execute(text("ALTER TABLE quests ADD COLUMN turn_in_mode VARCHAR(10) NOT NULL DEFAULT 'journal'"))
            conn.execute(text("ALTER TABLE character_quests ADD COLUMN reward_snapshot JSON"))
            conn.execute(text("CREATE TABLE quest_prerequisites (quest_id INTEGER NOT NULL, "
                              "required_quest_id INTEGER NOT NULL, PRIMARY KEY (quest_id, required_quest_id))"))
            _migrate(conn, mod)
            shape = _shape(conn)
            assert {"turn_in_mode", "turn_in_npc_id"} <= shape["quests"]
            assert {"reward_option_id", "reward_snapshot", "ready_notified_at"} <= shape["cq"]
            assert "quest_reward_options" in shape["tables"]
        engine.dispose()

    def test_test_fixtures_pin_the_new_head(self):
        for name in ("test_customs_posts.py", "test_pirate_havens.py"):
            src = open(os.path.join(os.path.dirname(__file__), name), encoding="utf-8").read()
            assert 'HEAD_REVISION = "082_repeat_quest_deadlines"' in src, name  # FEAT-242 (082 repeat quest deadlines) moved the head
