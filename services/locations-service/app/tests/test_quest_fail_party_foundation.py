"""FEAT-221 task #1 — foundation of quest stage C: migration 067, admin fields / validations / warnings / 409s,
fail-condition kinds (`npc_dead`, `jailed`, virtual `party_leader`), `party_read`, the fail claim and the
expiry (`quest_failure`), run rows (`quest_party`), the `quest_fail` dialogue effect shape.

Real aiosqlite harness (`quest219_sqlite`); the behaviour of the player paths (deadline at accept, refresh,
sweep, party accept / mirror / payout) is tested by QA tasks #7 once tasks #2 / #3 land.
"""

import importlib.util
import os
import sys
from datetime import datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import party_read  # noqa: E402
import quest_failure  # noqa: E402
import quest_party  # noqa: E402
import quest_requirements as qr  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, HERB, NPC, NPC_B, NPC_DEAD, OTHER_CHAR, REGION_A, db, event_loop, quest, scalar, status,
)
from stage220_helpers import (  # noqa: E402
    amulet_objectives, amulet_stages, cond, create_payload, create_quest, edit, obj, refused, stage,
    staged_ids, tree_payload,
)

VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
REV = "067_quest_fail_party_c"
NOW = datetime(2026, 12, 14, 12, 0, 0)


def _load_migration(name):
    spec = importlib.util.spec_from_file_location(f"mig_{name}", os.path.join(VERSIONS_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _migrate(conn, mod, direction="upgrade"):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


_PRE067_DDL = (
    "CREATE TABLE quests (id INTEGER PRIMARY KEY, npc_id INTEGER, title TEXT)",
    "CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER, title TEXT)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, "
    "status TEXT)",
)


def _shape(conn):
    from sqlalchemy import inspect as sa_inspect
    insp = sa_inspect(conn)
    tables = set(insp.get_table_names())
    out = {"tables": tables}
    for t in ("quests", "quest_stages", "character_quests"):
        out[t] = {c["name"] for c in insp.get_columns(t)}
    out["cq:ix"] = {i["name"] for i in insp.get_indexes("character_quests")}
    return out


# ------------------------------------------------------------------------------------------------ migration

class TestMigration067:
    def test_revision_chain_and_length(self):
        mod = _load_migration(REV)
        assert (mod.revision, mod.down_revision) == (REV, "066_quest_stages_b")
        assert len(REV) <= 32

    def test_is_the_single_head(self):
        mods = [f[:-3] for f in os.listdir(VERSIONS_DIR) if f.endswith(".py") and not f.startswith("__")]
        revs, downs = set(), set()
        for name in mods:
            m = _load_migration(name)
            revs.add(m.revision)
            downs.add(m.down_revision)
        assert revs - downs == {"083_quest_hide_source_hint"}  # FEAT-245 (083 quest hide source hint) moved the head; 067 stays a parent
        assert REV in downs

    def test_upgrade_twice_then_downgrade(self, tmp_path):
        mod = _load_migration(REV)
        engine = create_engine(f"sqlite:///{tmp_path / 'm067.db'}")
        with engine.begin() as conn:
            for ddl in _PRE067_DDL:
                conn.execute(text(ddl))
            before = _shape(conn)
            _migrate(conn, mod)
            _migrate(conn, mod)  # idempotent (half-applied runs are repeated)
            shape = _shape(conn)
            assert {"time_limit_minutes", "retry_cooldown_minutes", "fail_is_final", "fail_conditions",
                    "is_party"} <= shape["quests"]
            assert "fail_conditions" in shape["quest_stages"]
            assert {"deadline_at", "failed_at", "fail_reason", "fail_text", "turn_in_started_at",
                    "fail_checked_at", "party_run_id"} <= shape["character_quests"]
            assert {"ix_cq_party_run", "ix_cq_char_status_failed", "ix_cq_status_deadline"} <= shape["cq:ix"]
            assert "quest_party_runs" in shape["tables"]
            conn.execute(text("INSERT INTO quests (id, npc_id, title) VALUES (1, 9, 'Старый')"))
            assert conn.execute(text("SELECT fail_is_final, is_party FROM quests")).first() == (0, 0)
            conn.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (1, 100, 1, 'failed'), (2, 100, 1, 'completed')"))
            _migrate(conn, mod, "downgrade")
            assert _shape(conn) == before
            assert [r[0] for r in conn.execute(text("SELECT status FROM character_quests ORDER BY id"))] == \
                ["abandoned", "completed"]
        engine.dispose()

    def test_upgrade_completes_a_half_applied_schema(self, tmp_path):
        mod = _load_migration(REV)
        engine = create_engine(f"sqlite:///{tmp_path / 'm067h.db'}")
        with engine.begin() as conn:
            for ddl in _PRE067_DDL:
                conn.execute(text(ddl))
            conn.execute(text("ALTER TABLE quests ADD COLUMN time_limit_minutes INTEGER"))
            conn.execute(text("ALTER TABLE character_quests ADD COLUMN deadline_at DATETIME"))
            conn.execute(text("CREATE INDEX ix_cq_status_deadline ON character_quests (status, deadline_at)"))
            _migrate(conn, mod)
            shape = _shape(conn)
            assert {"is_party", "fail_conditions"} <= shape["quests"]
            assert "party_run_id" in shape["character_quests"]
            assert "quest_party_runs" in shape["tables"]
        engine.dispose()

    def test_downgrade_drops_fk_before_its_index(self):
        import inspect
        src = inspect.getsource(_load_migration(REV).downgrade)
        assert src.index("drop_constraint") < src.index("drop_index")
        assert src.index("'failed'") < src.index("drop_column")


# ------------------------------------------------------------------------------------------------- schemas

class TestSchemas:
    def test_fail_conditions_normalised(self):
        data = create_payload(None, [obj("kill_mob_any")], fail_conditions=[
            {"kind": "npc_dead", "npc_id": NPC, "junk": 1}, {"kind": "jailed"},
            {"kind": "has_item", "item_id": HERB, "not": True}, {"kind": "jailed"}])
        assert data["fail_conditions"] == [
            {"kind": "npc_dead", "npc_id": NPC, "not": False}, {"kind": "jailed", "not": False},
            {"kind": "has_item", "item_id": HERB, "quantity": 1, "not": True}]

    @pytest.mark.parametrize("record", [
        {"kind": "quest_active", "quest_id": 1},  # a dialogue-only kind
        {"kind": "min_level", "level": 5},
        {"kind": "npc_dead"},                      # no NPC
        {"kind": "has_item", "item_id": "x"},
    ])
    def test_bad_fail_condition_is_422(self, record):
        with pytest.raises(ValidationError):
            schemas.QuestCreate(npc_id=NPC, title="Т", fail_conditions=[record])

    def test_at_most_ten_fail_conditions(self):
        with pytest.raises(ValidationError):
            schemas.QuestCreate(npc_id=NPC, title="Т", fail_conditions=[{"kind": "jailed"}] * 11)

    @pytest.mark.parametrize("field,value", [("time_limit_minutes", 0), ("time_limit_minutes", 43201),
                                             ("retry_cooldown_minutes", -1)])
    def test_time_bounds(self, field, value):
        with pytest.raises(ValidationError):
            schemas.QuestCreate(npc_id=NPC, title="Т", **{field: value})

    def test_stage_fail_conditions(self):
        st = schemas.QuestStageWrite(title="Этап", fail_conditions=[{"kind": "jailed"}])
        assert st.fail_conditions == [{"kind": "jailed", "not": False}]
        assert schemas.QuestStageWrite(title="Этап", fail_conditions=[]).fail_conditions is None

    def test_quest_fail_effect(self):
        assert schemas.normalize_quest_effect(
            {"type": "quest_fail", "quest_id": 7, "from_stage_ids": [3, 3], "fail_text": "  Вы украли амулет "}) == \
            {"type": "quest_fail", "quest_id": 7, "from_stage_ids": [3], "fail_text": "Вы украли амулет"}
        assert schemas.normalize_quest_effect({"type": "quest_fail", "quest_id": 7, "to_stage_id": 9}) == \
            {"type": "quest_fail", "quest_id": 7}
        with pytest.raises(ValueError):
            schemas.normalize_quest_effect({"type": "quest_fail", "quest_id": 7, "fail_text": "я" * 256})
        with pytest.raises(ValueError):
            schemas.normalize_quest_effect({"type": "quest_explode", "quest_id": 7})


# ------------------------------------------------------------------------------------------- admin (crud)

class TestAdminQuest:
    async def test_round_trip_of_new_fields(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], time_limit_minutes=90, retry_cooldown_minutes=30,
                                 is_party=True, fail_conditions=[cond("npc_dead", npc_id=NPC_B)])
        quest = await crud.get_quest_by_id(db, qid)
        view = schemas.QuestRead(**await crud.quest_admin_view(db, quest))
        assert (view.time_limit_minutes, view.retry_cooldown_minutes, view.fail_is_final, view.is_party) == \
            (90, 30, False, True)
        assert view.fail_conditions == [{"kind": "npc_dead", "npc_id": NPC_B, "not": False}]
        listed = (await crud.quest_admin_list_view(db, [quest]))[0]
        assert (listed["time_limit_minutes"], listed["is_party"]) == (90, True)
        # PUT: clear the limit, switch to a final failure, drop the conditions
        await edit(db, qid, time_limit_minutes=None, retry_cooldown_minutes=None, fail_is_final=True,
                   fail_conditions=[])
        row = (await db.execute(text("SELECT time_limit_minutes, retry_cooldown_minutes, fail_is_final, "
                                     "fail_conditions FROM quests WHERE id = :q"), {"q": qid})).first()
        assert (row[0], row[1], bool(row[2]), row[3]) == (None, None, True, None)

    async def test_plain_quest_unchanged(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")])
        view = schemas.QuestRead(**await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid)))
        assert (view.time_limit_minutes, view.retry_cooldown_minutes, view.fail_is_final, view.fail_conditions,
                view.is_party) == (None, None, False, None, False)
        assert view.warnings == []

    async def test_stage_fail_conditions_saved_and_shown(self, db):
        stages = amulet_stages()
        stages[1]["fail_conditions"] = [cond("has_item", True, item_id=HERB)]
        qid = await create_quest(db, stages, amulet_objectives())
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid))
        by_title = {s["title"]: s["fail_conditions"] for s in view["stages"]}
        assert by_title["Развилка"] == [{"kind": "has_item", "item_id": HERB, "quantity": 1, "not": True}]
        assert by_title["Находка"] is None
        # a PUT of objectives only keeps the stored stage conditions (stages re-read from the DB)
        await edit(db, qid, title="Амулет у дороги II")
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid))
        assert {s["title"]: s["fail_conditions"] for s in view["stages"]}["Развилка"]

    async def test_final_with_cooldown_is_422(self, db):
        code, detail = await refused(create_quest(db, None, [obj("kill_mob_any")], fail_is_final=True,
                                                  retry_cooldown_minutes=10))
        assert code == 422 and detail[0]["msg"] == crud.MSG_FAIL_FINAL_WITH_COOLDOWN
        qid = await create_quest(db, None, [obj("kill_mob_any")], retry_cooldown_minutes=10)
        code, detail = await refused(edit(db, qid, fail_is_final=True))  # the stored cooldown counts
        assert code == 422 and detail[0]["msg"] == crud.MSG_FAIL_FINAL_WITH_COOLDOWN
        await edit(db, qid, fail_is_final=True, retry_cooldown_minutes=0)

    async def test_party_quest_without_collect(self, db):
        code, detail = await refused(create_quest(db, None, [obj("kill_mob_any"), obj("collect", target=HERB)],
                                                  is_party=True))
        assert code == 422 and detail[0]["loc"] == ["body", "objectives", 1, "objective_type"]
        assert detail[0]["msg"] == crud.MSG_PARTY_COLLECT
        qid = await create_quest(db, None, [obj("collect", target=HERB)])
        code, detail = await refused(edit(db, qid, is_party=True))  # the stored objectives count
        assert code == 422 and detail == crud.MSG_PARTY_COLLECT

    @pytest.mark.parametrize("record,loc_msg", [
        ({"kind": "npc_dead", "npc_id": 999}, crud.MSG_FAIL_NPC_NOT_FOUND),
        ({"kind": "npc_dead", "npc_id": CHAR}, crud.MSG_FAIL_NPC_NOT_FOUND),  # a player, not an NPC
        ({"kind": "has_item", "item_id": 999}, crud.MSG_COND_ITEM_NOT_FOUND),
        ({"kind": "quest_completed", "quest_id": 999}, crud.MSG_COND_QUEST_NOT_FOUND),
        ({"kind": "reputation_tier", "tier": "trusted", "region_id": 999}, crud.MSG_COND_REGION_NOT_FOUND),
    ])
    async def test_dangling_references_are_422(self, db, record, loc_msg):
        payload = create_payload(None, [obj("kill_mob_any")], fail_conditions=[{"kind": "jailed"}, record])
        code, detail = await refused(crud.create_quest(db, payload))
        assert code == 422 and detail[0]["loc"] == ["body", "fail_conditions", 1]
        assert detail[0]["msg"] == loc_msg

    async def test_stage_level_reference_loc(self, db):
        stages = amulet_stages()
        stages[0]["fail_conditions"] = [cond("npc_dead", npc_id=999)]
        code, detail = await refused(create_quest(db, stages, amulet_objectives()))
        assert code == 422 and detail[0]["loc"] == ["body", "stages", 0, "fail_conditions", 0]

    async def test_warnings(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")], fail_conditions=[
            cond("npc_dead", npc_id=NPC_DEAD), cond("npc_dead", npc_id=NPC_B)])
        await db.execute(text("UPDATE quests SET fail_conditions = :c WHERE id = :q"),
                         {"q": qid, "c": '[{"kind": "npc_dead", "npc_id": 10}, {"kind": "npc_dead", "npc_id": 11}, '
                                         f'{{"kind": "quest_completed", "quest_id": {qid}}}]'})
        await db.execute(text("DELETE FROM characters WHERE id = :n"), {"n": NPC_B})
        await db.commit()
        warnings = (await crud.fail_condition_warnings(db, [qid]))[qid]
        assert crud.WARN_FAIL_NPC_GONE in warnings
        assert crud.WARN_FAIL_NPC_DEAD.format(npc="Павший страж") in warnings
        assert crud.WARN_FAIL_RIVAL_SELF in warnings

    async def test_delete_referenced_quest_is_409(self, db):
        rival = await create_quest(db, None, [obj("kill_mob_any")], title="Соперник")
        await create_quest(db, None, [obj("kill_mob_any")], title="Гонец",
                           fail_conditions=[cond("quest_completed", quest_id=rival)])
        code, detail = await refused(crud.delete_quest(db, rival))
        assert code == 409 and detail == crud.MSG_QUEST_IN_FAIL_CONDITIONS.format(quest="Гонец")

    async def test_self_reference_does_not_block_delete(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")])
        await edit(db, qid, fail_conditions=[cond("quest_completed", quest_id=qid)])
        assert await crud.delete_quest(db, qid) is True

    async def test_delete_referenced_ending_is_409(self, db):
        amulet = await create_quest(db, amulet_stages(), amulet_objectives())
        stage_ids, _ = await staged_ids(db, amulet)
        await create_quest(db, None, [obj("kill_mob_any")], title="Гонец",
                           fail_conditions=[cond("quest_ending", quest_id=amulet, stage_id=stage_ids["Выгода"])])
        kept = [dict(s, id=stage_ids[s["title"]]) for s in amulet_stages() if s["title"] != "Выгода"]
        code, detail = await refused(edit(db, amulet, stages=kept))
        assert code == 409 and detail == crud.MSG_STAGE_IN_FAIL_CONDITIONS.format(stage="Выгода", quest="Гонец")


# ------------------------------------------------------------------------------------------ dialogue effect

class TestDialogueQuestFailEffect:
    async def test_tree_with_quest_fail_saves(self, db):
        amulet = await create_quest(db, amulet_stages(), amulet_objectives())
        stage_ids, _ = await staged_ids(db, amulet)
        payload = tree_payload([{"npc_text": "Амулет?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Оставить себе", "quest_effect": {"type": "quest_fail", "quest_id": amulet,
                                                         "from_stage_ids": [stage_ids["Развилка"]]}}]}])
        tree = await crud.create_dialogue_tree(db, payload)
        effect = tree.nodes[0].options[0].quest_effect
        assert effect["type"] == "quest_fail" and "to_stage_id" not in effect

    async def test_quest_fail_with_foreign_stage_is_422(self, db):
        amulet = await create_quest(db, amulet_stages(), amulet_objectives())
        other = await create_quest(db, amulet_stages(), amulet_objectives(), title="Другой")
        foreign, _ = await staged_ids(db, other)
        payload = tree_payload([{"npc_text": "?", "is_root": True, "sort_order": 0, "options": [
            {"text": "Сжечь", "quest_effect": {"type": "quest_fail", "quest_id": amulet,
                                                "from_stage_ids": [foreign["Находка"]]}}]}])
        code, detail = await refused(crud.create_dialogue_tree(db, payload))
        assert code == 422 and detail[0]["msg"] == crud.MSG_EFFECT_FROM_NOT_OF_QUEST


# ------------------------------------------------------------------------------- requirement / fail kinds

async def _party(db, party_id, leader, *members, invited=()):
    await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (:p, 'Отряд', :l)"),
                     {"p": party_id, "l": leader})
    for cid in (leader,) + members:
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (:p, :c, :lead, 'accepted')"),
                         {"p": party_id, "c": cid, "lead": int(cid == leader)})
    for cid in invited:
        await db.execute(text("INSERT INTO party_members (party_id, character_id, status) VALUES (:p, :c, 'invited')"),
                         {"p": party_id, "c": cid})
    await db.commit()


async def _eval(db, kind, character_id=CHAR, now=NOW, **params):
    ctx = qr.RequirementContext(db, character_id, now=now)
    return await qr.evaluate(ctx, [qr.Requirement(kind, params)], dialogue=True)


class TestNewKinds:
    def test_fail_condition_kinds_match_the_schema(self):
        assert set(qr.FAIL_CONDITION_KINDS) == set(schemas.FAIL_CONDITION_KINDS)

    async def test_npc_dead(self, db):
        assert [(r.met, r.text) for r in await _eval(db, qr.REQ_NPC_DEAD, npc_id=NPC_DEAD)] == \
            [(True, "погиб «Павший страж»")]
        assert not (await _eval(db, qr.REQ_NPC_DEAD, npc_id=NPC))[0].met
        # a deleted NPC never fails a quest, even with `not`
        assert not (await _eval(db, qr.REQ_NPC_DEAD, npc_id=999))[0].met
        assert not (await _eval(db, qr.REQ_NPC_DEAD, npc_id=999, **{"not": True}))[0].met

    async def test_jailed(self, db):
        assert not (await _eval(db, qr.REQ_JAILED))[0].met
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": NOW + timedelta(hours=1), "c": CHAR})
        await db.commit()
        result = (await _eval(db, qr.REQ_JAILED))[0]
        assert (result.met, result.text) == (True, qr.TEXT_JAILED)
        assert not (await _eval(db, qr.REQ_JAILED, now=NOW + timedelta(hours=2)))[0].met

    async def test_party_leader(self, db):
        assert not (await _eval(db, qr.REQ_PARTY_LEADER))[0].met  # no party
        await _party(db, 1, CHAR, invited=(OTHER_CHAR,))
        assert not (await _eval(db, qr.REQ_PARTY_LEADER))[0].met  # alone (the invite is not a member)
        await db.execute(text("UPDATE party_members SET status = 'accepted' WHERE character_id = :c"),
                         {"c": OTHER_CHAR})
        await db.commit()
        result = (await _eval(db, qr.REQ_PARTY_LEADER))[0]
        assert result.met and result.text == "лидер отряда (от 2 участников)"
        assert not (await _eval(db, qr.REQ_PARTY_LEADER, character_id=OTHER_CHAR))[0].met  # member, not leader
        assert qr.party_leader_requirement().kind == qr.REQ_PARTY_LEADER


class TestPartyRead:
    async def test_party_of_and_members(self, db):
        assert await party_read.party_of(db, CHAR) is None
        await _party(db, 7, CHAR, OTHER_CHAR)
        info = await party_read.party_of(db, OTHER_CHAR)
        assert (info.party_id, info.leader_character_id, info.members) == (7, CHAR, frozenset({CHAR, OTHER_CHAR}))
        await db.execute(text("DELETE FROM party_members WHERE character_id = :c"), {"c": OTHER_CHAR})
        await db.commit()
        assert await party_read.party_members(db, 7) == frozenset({CHAR})
        await db.execute(text("DELETE FROM party_members"))
        await db.execute(text("DELETE FROM parties"))
        await db.commit()
        assert await party_read.party_members(db, 7) is None  # disbanded


# ----------------------------------------------------------------------------- fail claim / expiry / runs

async def _run(db, run_id, quest_id, *cq_ids):
    await db.execute(text("INSERT INTO quest_party_runs (id, quest_id, party_id, leader_character_id, status, "
                          "created_at) VALUES (:r, :q, 1, :l, 'active', :now)"),
                     {"r": run_id, "q": quest_id, "l": CHAR, "now": NOW})
    for cq in cq_ids:
        await db.execute(text("UPDATE character_quests SET party_run_id = :r WHERE id = :c"), {"r": run_id, "c": cq})
    await db.commit()


async def _second_row(db, cq_id, quest_id, char=OTHER_CHAR):
    await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                          "VALUES (:i, :c, :q, 'active')"), {"i": cq_id, "c": char, "q": quest_id})
    await db.commit()


class TestFailClaim:
    async def test_fail_rows_claims_once(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 2, False)])
        failures = await quest_failure.fail_rows(db, [1], quest_failure.REASON_DIALOGUE, "Вы украли амулет", now=NOW)
        await db.commit()
        assert [(f["character_quest_id"], f["character_id"], f["reason"], f["fail_text"]) for f in failures] == \
            [(1, CHAR, "dialogue", "Вы украли амулет")]
        row = (await db.execute(text("SELECT status, fail_reason, fail_text, failed_at, active_slot "
                                     "FROM character_quests WHERE id = 1"))).first()
        assert (row[0], row[1], row[2], row[4]) == ("failed", "dialogue", "Вы украли амулет", None)
        assert await quest_failure.fail_rows(db, [1], quest_failure.REASON_ADMIN, now=NOW) == []  # not active
        with pytest.raises(ValueError):
            await quest_failure.fail_rows(db, [1], "bored")

    async def test_failure_closes_the_open_stage_row(self, db):
        qid = await create_quest(db, amulet_stages(), amulet_objectives())
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await quest_failure.fail_rows(db, [cq], quest_failure.REASON_ADMIN, None, now=NOW)
        await db.commit()
        assert await scalar(db, "SELECT COUNT(*) FROM character_quest_stages WHERE character_quest_id = :c "
                                "AND completed_at IS NULL", c=cq) == 0
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=cq) is None

    async def test_failed_quest_can_be_taken_again(self, db):
        qid = await create_quest(db, None, [obj("kill_mob_any")])
        cq = (await crud.accept_quest(db, qid, CHAR)).id
        await quest_failure.fail_rows(db, [cq], quest_failure.REASON_TIMEOUT, quest_failure.TEXT_TIMEOUT, now=NOW)
        await db.commit()
        again = (await crud.accept_quest(db, qid, CHAR)).id  # active_slot NULL: no unique clash
        assert again != cq and await status(db, again) == "active"

    async def test_expire_due(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 2, False)])
        await quest(db, 2, [(21, "kill_mob_any", None, 2, False)])
        await quest(db, 3, [(31, "kill_mob_any", None, 2, False)])
        deadline = NOW - timedelta(minutes=1)
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id IN (1, 2)"), {"d": deadline})
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = 3"),
                         {"d": NOW + timedelta(hours=1)})
        # quest 2: a turn-in reserved 3 minutes ago — skipped for now
        await db.execute(text("UPDATE character_quests SET turn_in_started_at = :t WHERE id = 2"),
                         {"t": NOW - timedelta(minutes=3)})
        await db.commit()
        failures = await quest_failure.expire_due(db, now=NOW)
        await db.commit()
        assert [f["character_quest_id"] for f in failures] == [1]
        assert failures[0]["reason"] == "timeout" and failures[0]["fail_text"] == quest_failure.TEXT_TIMEOUT
        assert [await status(db, i) for i in (1, 2, 3)] == ["failed", "active", "active"]
        # the reservation window is over -> expires; failed_at = the deadline
        later = NOW + timedelta(minutes=quest_failure.TURN_IN_RESERVATION_MINUTES)
        assert [f["character_quest_id"] for f in await quest_failure.expire_due(db, character_id=CHAR, now=later)] == [2]
        await db.commit()
        assert str(await scalar(db, "SELECT failed_at FROM character_quests WHERE id = 2")).startswith(
            deadline.strftime("%Y-%m-%d %H:%M"))
        assert await quest_failure.expire_due(db, character_id=OTHER_CHAR, now=later) == []

    async def test_party_run_expires_whole_and_closes(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 2, False)])
        await _second_row(db, 2, 1)
        await _run(db, 50, 1, 1, 2)
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = 1"),
                         {"d": NOW - timedelta(minutes=1)})
        await db.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = 2"),
                         {"d": NOW - timedelta(minutes=1)})
        await db.commit()
        assert await quest_party.run_rows(db, 2) == [1, 2]
        failures = await quest_failure.expire_due(db, character_id=CHAR, now=NOW)
        await db.commit()
        assert sorted(f["character_quest_id"] for f in failures) == [1, 2]  # the run-mate goes too
        assert await scalar(db, "SELECT status FROM quest_party_runs WHERE id = 50") == "failed"
        assert await scalar(db, "SELECT fail_reason FROM quest_party_runs WHERE id = 50") == "timeout"
        assert await quest_party.run_rows(db, 1) == []

    async def test_one_member_leaving_keeps_the_run(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 2, False)])
        await _second_row(db, 2, 1)
        await _run(db, 50, 1, 1, 2)
        await quest_failure.fail_rows(db, [2], quest_failure.REASON_PARTY_LEFT, quest_failure.TEXT_PARTY_LEFT, now=NOW)
        await db.commit()
        assert await scalar(db, "SELECT status FROM quest_party_runs WHERE id = 50") == "active"
        assert await quest_party.run_rows(db, 1) == [1]
        assert quest_failure.REASON_PARTY_LEFT not in quest_failure.PENALISING_REASONS

    async def test_run_rows_of_a_solo_row(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 2, False)])
        assert await quest_party.run_rows(db, 1) == [1]
