"""FEAT-220 QA task #6 — admin side of stage B.

* migration 066 (revision chain / single head, FK-backing indexes, up / down / up on SQLite, half-applied run);
* admin stage save: schema bounds, every 422 of §3.7 with its `loc`, diff by id, reorder, `stages: []`,
  dialogue references (409 on deleting a referenced stage / quest), warnings;
* `reconcile_holders` for every kind of edit of a quest players hold (§3.2.4), paging;
* admin move route (+ permission) and the progress panel fields;
* dialogue tree save: condition / effect normalisation and existence checks (422 `loc` down to the condition),
  tree warnings.
"""

import importlib.util
import inspect
import os
import re
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import auth_http  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_stages  # noqa: E402
import schemas  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, NPC, NPC_B, OTHER_CHAR, REGION_A, RING, SWORD, USER, db, event_loop, quest, scalar, user,
)
from stage220_helpers import (  # noqa: E402
    INJECTION, accept, amulet_objectives, amulet_stages, batch, cond, create_amulet, create_payload,
    create_quest, create_tree, current, edit, effect, journal, kill, obj, path, progress, refused, stage,
    stage_rows, staged_ids, stages_payload_of, tick_custom, tree_payload,
)

APP_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
VERSIONS_DIR = os.path.join(APP_DIR, "alembic", "versions")
REV = "066_quest_stages_b"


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


_PRE066_DDL = (
    "CREATE TABLE quests (id INTEGER PRIMARY KEY, npc_id INTEGER, title TEXT)",
    "CREATE TABLE quest_objectives (id INTEGER PRIMARY KEY, quest_id INTEGER, objective_type TEXT)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, "
    "status TEXT)",
    "CREATE TABLE dialogue_options (id INTEGER PRIMARY KEY, node_id INTEGER, text TEXT, condition JSON)",
)


def _shape(conn):
    from sqlalchemy import inspect as sa_inspect
    insp = sa_inspect(conn)
    tables = set(insp.get_table_names())
    shape = {"tables": tables}
    for t in ("quest_objectives", "character_quests", "dialogue_options", "quest_stages",
              "character_quest_stages"):
        if t in tables:
            shape[t] = {c["name"] for c in insp.get_columns(t)}
            shape[t + ":ix"] = {i["name"] for i in insp.get_indexes(t)}
    return shape


# ══════════════════════════════════════════════════════════════════════════════════════ migration 066

class TestMigration066:

    def test_revision_chain_and_single_head(self):
        mod = _load_migration(REV)
        assert (mod.revision, mod.down_revision) == (REV, "065_quest_mechanics_a")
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
        heads = revisions - downs
        assert len(heads) == 1
        assert heads == {REV} or REV in downs  # 066 is the head, or a later migration builds on it

    def test_every_fk_has_a_backing_index_with_its_column_first(self):
        src = inspect.getsource(_load_migration(REV).upgrade)
        # quest_stages.quest_id (fk_qs_quest) <- ix_qs_quest (quest_id, sort_order)
        assert "sa.Index(STAGE_QUEST_INDEX, 'quest_id', 'sort_order')" in src
        # quest_objectives.stage_id: own index BEFORE the FK (MySQL errno 1553 / 1822 otherwise)
        assert src.index("op.create_index(OBJECTIVE_STAGE_INDEX") < src.index("op.create_foreign_key(OBJECTIVE_STAGE_FK")
        # character_quest_stages.character_quest_id (fk_cqs_cq) <- ix_cqs_cq (character_quest_id, entered_at)
        assert "sa.Index(CQS_CQ_INDEX, 'character_quest_id', 'entered_at')" in src
        assert src.count("ondelete='CASCADE'") == 3
        down = inspect.getsource(_load_migration(REV).downgrade)
        assert down.index("drop_constraint(OBJECTIVE_STAGE_FK") < down.index("drop_index(OBJECTIVE_STAGE_INDEX")

    def test_no_fk_on_current_ending_stage_history_stage(self):
        src = inspect.getsource(_load_migration(REV).upgrade)
        for col in ("current_stage_id", "ending_stage_id", "next_stage_id"):
            line = next(ln for ln in src.splitlines() if f"'{col}'" in ln)
            assert "ForeignKey" not in line, col
        assert "sa.Column('stage_id', sa.BigInteger(), nullable=False)" in src  # history: no FK

    def test_models_match_the_migration(self):
        assert {i.name for i in models.QuestStage.__table__.indexes} == {"ix_qs_quest"}
        assert "ix_qo_stage" in {i.name for i in models.QuestObjective.__table__.indexes}
        assert "ix_cqs_cq" in {i.name for i in models.CharacterQuestStage.__table__.indexes}
        fk = next(iter(models.QuestObjective.__table__.c.stage_id.foreign_keys))
        assert (fk.name, fk.ondelete) == ("fk_qo_stage", "CASCADE")
        assert not models.CharacterQuest.__table__.c.current_stage_id.foreign_keys
        assert not models.CharacterQuest.__table__.c.ending_stage_id.foreign_keys
        assert models.DialogueOption.__table__.c.show_locked.server_default is not None

    def test_up_down_up_on_sqlite(self, tmp_path):
        mod = _load_migration(REV)
        engine = create_engine(f"sqlite:///{tmp_path / 'm066.db'}")
        with engine.begin() as conn:
            for ddl in _PRE066_DDL:
                conn.execute(text(ddl))
            conn.execute(text("INSERT INTO quests VALUES (1, 9, 'Старый квест')"))
            conn.execute(text("INSERT INTO quest_objectives VALUES (11, 1, 'custom')"))
            conn.execute(text("INSERT INTO character_quests VALUES (1, 100, 1, 'active')"))
            conn.execute(text("INSERT INTO dialogue_options VALUES (1, 1, 'Привет', NULL)"))
            before = _shape(conn)
            _migrate(conn, mod)
            once = _shape(conn)
            assert {"quest_stages", "character_quest_stages"} <= once["tables"]
            assert "stage_id" in once["quest_objectives"] and "ix_qo_stage" in once["quest_objectives:ix"]
            assert {"current_stage_id", "ending_stage_id"} <= once["character_quests"]
            assert {"conditions", "quest_effect", "show_locked"} <= once["dialogue_options"]
            assert "ix_qs_quest" in once["quest_stages:ix"] and "ix_cqs_cq" in once["character_quest_stages:ix"]
            # no backfill: existing rows stay stageless / plain
            assert conn.execute(text("SELECT stage_id FROM quest_objectives")).scalar() is None
            assert tuple(conn.execute(text(
                "SELECT current_stage_id, ending_stage_id FROM character_quests")).first()) == (None, None)
            assert tuple(conn.execute(text(
                "SELECT conditions, quest_effect, show_locked FROM dialogue_options")).first()) == (None, None, 0)
            _migrate(conn, mod)  # idempotent
            assert _shape(conn) == once
            _migrate(conn, mod, "downgrade")
            assert _shape(conn) == before
            _migrate(conn, mod, "downgrade")  # a repeated downgrade is a no-op
            assert _shape(conn) == before
            _migrate(conn, mod)  # and up again
            assert _shape(conn) == once
            assert conn.execute(text("SELECT title FROM quests")).scalar() == "Старый квест"
            assert conn.execute(text("SELECT text FROM dialogue_options")).scalar() == "Привет"
        engine.dispose()

    def test_upgrade_completes_a_half_applied_schema(self, tmp_path):
        mod = _load_migration(REV)
        engine = create_engine(f"sqlite:///{tmp_path / 'm066h.db'}")
        with engine.begin() as conn:
            for ddl in _PRE066_DDL:
                conn.execute(text(ddl))
            # MySQL DDL is not transactional: a crash left some steps applied
            conn.execute(text("CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER NOT NULL, "
                              "sort_order INTEGER NOT NULL DEFAULT 0, title VARCHAR(255) NOT NULL)"))
            conn.execute(text("ALTER TABLE quest_objectives ADD COLUMN stage_id BIGINT"))  # index missing
            conn.execute(text("ALTER TABLE character_quests ADD COLUMN current_stage_id BIGINT"))
            conn.execute(text("ALTER TABLE dialogue_options ADD COLUMN conditions JSON"))
            _migrate(conn, mod)
            shape = _shape(conn)
            assert "ix_qo_stage" in shape["quest_objectives:ix"]
            assert {"current_stage_id", "ending_stage_id"} <= shape["character_quests"]
            assert {"conditions", "quest_effect", "show_locked"} <= shape["dialogue_options"]
            assert "character_quest_stages" in shape["tables"]
            _migrate(conn, mod)
            assert _shape(conn) == shape
        engine.dispose()

    def test_upgrade_without_a_dialogue_options_table(self, tmp_path):
        mod = _load_migration(REV)
        engine = create_engine(f"sqlite:///{tmp_path / 'm066n.db'}")
        with engine.begin() as conn:
            for ddl in _PRE066_DDL[:3]:
                conn.execute(text(ddl))
            _migrate(conn, mod)
            _migrate(conn, mod, "downgrade")
            assert "quest_stages" not in _shape(conn)["tables"]
        engine.dispose()


# ═════════════════════════════════════════════════════════════════════════════════════ stage schema

class TestStageSchema:

    @pytest.mark.parametrize("data, message", [
        ({"title": "  "}, "Укажите название этапа"),
        ({"title": "x" * 256}, "at most 255"),
        ({"title": "Конец", "is_ending": True, "ending_title": "x" * 101}, "at most 100"),
        ({"title": "Путь", "reward_currency": 5}, "Награда концовки задаётся только у этапа-концовки"),
        ({"title": "Путь", "reward_exp": 1}, "Награда концовки задаётся только у этапа-концовки"),
        ({"title": "Путь", "reward_items": [{"item_id": RING}]}, "Награда концовки задаётся только у этапа-концовки"),
        ({"title": "Конец", "is_ending": True, "next_stage_index": 0}, "У концовки не бывает следующего этапа"),
        ({"title": "Конец", "is_ending": True, "reward_currency": 1_000_001}, "less than or equal"),
        ({"title": "Конец", "is_ending": True, "reward_exp": -1}, "greater than or equal"),
        ({"title": "Конец", "is_ending": True, "reward_items": [{"item_id": RING, "quantity": 0}]},
         "greater than or equal"),
        ({"title": "Конец", "is_ending": True, "reward_items": [{"item_id": RING, "quantity": 1001}]},
         "less than or equal"),
        ({"title": "Конец", "is_ending": True, "reward_items": [{"item_id": RING}] * 6}, "at most 5"),
        ({"title": "Путь", "next_stage_index": 21}, "less than or equal"),
        ({"title": "Путь", "next_stage_index": -1}, "greater than or equal"),
    ])
    def test_invalid_stage(self, data, message):
        with pytest.raises(ValidationError) as exc:
            schemas.QuestStageWrite(**data)
        assert message in str(exc.value)

    def test_normalisation(self):
        st = schemas.QuestStageWrite(title="  Путь ", description="  ", ending_title="Не концовка",
                                     reward_items=None)
        assert (st.title, st.description, st.ending_title, st.reward_items) == ("Путь", None, None, [])
        end = schemas.QuestStageWrite(title="Конец", is_ending=True, ending_title="  ")
        assert end.ending_title is None  # default = the stage title (ending_label)

    def test_stage_count_and_none_vs_empty(self):
        too_many = [{"title": f"Э{i}"} for i in range(21)]
        with pytest.raises(ValidationError) as exc:
            schemas.QuestUpdate(stages=too_many)
        assert "Не больше 20 этапов" in str(exc.value)
        assert schemas.QuestUpdate().stages is None
        assert schemas.QuestUpdate(stages=[]).stages == []
        assert "stages" not in schemas.QuestUpdate(title="x").dict(exclude_unset=True)
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(description="d", objective_type="custom", stage_index=21)


# ═════════════════════════════════════════════════════════════════════════════ stage plan validation

def _loc(detail):
    return detail[0]["loc"], detail[0]["msg"]


class TestStagePlanValidation:

    async def test_round_trip(self, db):
        qid = await create_amulet(db)
        view = schemas.QuestRead(**await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid))).dict()
        stages = view["stages"]
        assert [(s["title"], s["sort_order"], s["is_ending"]) for s in stages] == [
            ("Находка", 0, False), ("Развилка", 1, False), ("Верность", 2, True), ("Выгода", 3, True)]
        assert stages[2]["reward_items"] == [{"item_id": RING, "quantity": 1, "item_name": "Кольцо",
                                              "item_image": "ring.png"}]
        assert (stages[2]["ending_title"], stages[2]["reward_exp"]) == ("Амулет возвращён старосте", 120)
        assert (stages[3]["reward_currency"], stages[0]["next_stage_id"], stages[0]["next_stage_index"]) == (150, None, None)
        by_id = {s["id"]: s["title"] for s in stages}
        assert [(o["description"], by_id[o["stage_id"]]) for o in view["objectives"]] == [
            ("Отбить амулет", "Находка"), ("Рассказать старосте", "Верность")]
        # Развилка has no dialogue leading out of it yet -> both endings are unreachable too
        assert view["warnings"] == [crud.WARN_FORK_WITHOUT_DIALOGUE.format(stage="Развилка"),
                                    crud.WARN_STAGE_UNREACHABLE.format(stage="Верность"),
                                    crud.WARN_STAGE_UNREACHABLE.format(stage="Выгода")]
        listing = await crud.quest_admin_list_view(db, await crud.get_quests_admin(db))
        assert [(q["id"], q["stages_count"]) for q in listing] == [(qid, 4)]
        assert listing[0]["warnings"] == view["warnings"]

    async def test_explicit_next_resolves_to_ids(self, db):
        qid = await create_quest(db, [stage("Начало", next_index=2), stage("Тупик", True),
                                      stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("custom", 1), obj("custom", 2)])
        rows = await stage_rows(db, qid)
        assert rows[0][4] == rows[2][0] and rows[1][4] is None
        view = await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid))
        assert view["stages"][0]["next_stage_index"] == 2
        # Тупик is reached by nothing (Начало jumps to Финал, no dialogue) -> unreachable warning
        assert crud.WARN_STAGE_UNREACHABLE.format(stage="Тупик") in view["warnings"]

    @pytest.mark.parametrize("stages, objectives, loc, message", [
        # no ending
        ([stage("А"), stage("Б")], [obj("custom", 0), obj("custom", 1)], ["body", "stages"],
         crud.MSG_STAGE_NEEDS_ENDING),
        # objective without a stage / with an index out of range
        ([stage("А", True)], [obj("custom", None)], ["body", "objectives", 0, "stage_index"],
         crud.MSG_OBJECTIVE_STAGE_REQUIRED),
        ([stage("А", True)], [obj("custom", 0), obj("custom", 3)], ["body", "objectives", 1, "stage_index"],
         crud.MSG_OBJECTIVE_STAGE_NOT_FOUND),
        # collect only in endings
        ([stage("А"), stage("Б", True)], [obj("collect", 0, target=HERB)],
         ["body", "objectives", 0, "stage_index"], crud.MSG_COLLECT_ONLY_IN_ENDING),
        # next: out of range / self / on a fork
        ([stage("А", next_index=5), stage("Б", True)], [obj("custom", 0)], ["body", "stages", 0, "next_stage_index"],
         crud.MSG_STAGE_NEXT_NOT_FOUND),
        ([stage("А", next_index=0), stage("Б", True)], [obj("custom", 0)], ["body", "stages", 0, "next_stage_index"],
         crud.MSG_STAGE_NEXT_SELF),
        ([stage("Развилка", next_index=1), stage("Б", True)], [], ["body", "stages", 0, "next_stage_index"],
         crud.MSG_STAGE_NEXT_ON_FORK),
        # the last normal stage must be an ending
        ([stage("А", True), stage("Б")], [obj("custom", 1)], ["body", "stages", 1, "is_ending"],
         crud.MSG_STAGE_LAST_NOT_ENDING),
        # by sort_order the normal stage ends up last
        ([stage("А", sort_order=5), stage("Б", True, sort_order=1)], [obj("custom", 0)],
         ["body", "stages", 0, "is_ending"], crud.MSG_STAGE_LAST_NOT_ENDING),
        # a cycle of normal stages
        ([stage("А", next_index=1), stage("Б", next_index=0), stage("В", True)],
         [obj("custom", 0), obj("custom", 1)], ["body", "stages", 0, "next_stage_index"], crud.MSG_STAGE_CYCLE),
        ([stage("А", next_index=1), stage("Б", next_index=2), stage("В", next_index=0), stage("Г", True)],
         [obj("custom", 0), obj("custom", 1), obj("custom", 2)], ["body", "stages", 0, "next_stage_index"],
         crud.MSG_STAGE_CYCLE),
    ])
    async def test_422_on_create(self, db, stages, objectives, loc, message):
        status, detail = await refused(crud.create_quest(db, create_payload(stages, objectives)))
        assert status == 422 and _loc(detail) == (loc, message)
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0

    async def test_collect_in_an_ending_and_a_jump_over_a_fork_are_fine(self, db):
        qid = await create_quest(db, [stage("А", next_index=2), stage("Развилка"), stage("Финал", True)],
                                 [obj("deliver", 0, target=HERB), obj("collect", 2, target=HERB)])
        assert len(await stage_rows(db, qid)) == 3

    async def test_reward_item_of_an_ending_must_exist(self, db):
        stages = [stage("Финал", True, reward_items=[{"item_id": 999, "quantity": 1}])]
        status, detail = await refused(crud.create_quest(db, create_payload(stages, [obj("custom", 0)])))
        assert status == 422 and detail == f"{crud.MSG_STAGE_REWARD_ITEM_NOT_FOUND}: id 999"

    async def test_stage_index_is_ignored_on_a_stageless_quest(self, db):
        qid = await create_quest(db, None, [obj("custom", 3)])
        assert await scalar(db, "SELECT stage_id FROM quest_objectives WHERE quest_id = :q", q=qid) is None
        assert await stage_rows(db, qid) == []

    async def test_422_on_update_and_nothing_changes(self, db):
        qid = await create_amulet(db)
        before = await stage_rows(db, qid)
        ids, _ = await staged_ids(db, qid)
        # make every stage non-ending
        stages = stages_payload_of(ids, [stage("Находка"), stage("Развилка"), stage("Верность"), stage("Выгода")])
        status, detail = await refused(crud.update_quest(db, qid, {"stages": stages}))
        assert status == 422
        db.expunge_all()
        assert await stage_rows(db, qid) == before

    async def test_unflagging_an_ending_that_holds_a_collect_is_422(self, db):
        qid = await create_quest(db, [stage("Бой"), stage("Сбор", True), stage("Финал", True)],
                                 [obj("kill_mob_any", 0), obj("collect", 1, target=HERB)])
        ids, _ = await staged_ids(db, qid)
        stages = stages_payload_of(ids, [stage("Бой"), stage("Сбор"), stage("Финал", True)])
        status, detail = await refused(crud.update_quest(db, qid, {"stages": stages}))
        assert status == 422 and _loc(detail) == (["body", "objectives", 1, "stage_index"],
                                                  crud.MSG_COLLECT_ONLY_IN_ENDING)

    async def test_objectives_only_on_a_staged_quest_need_a_stage(self, db):
        qid = await create_amulet(db)
        _, oids = await staged_ids(db, qid)
        payload = [obj("kill_mob_any", 0, count=2, description="Отбить амулет", id=oids["Отбить амулет"]),
                   obj("custom", None, description="Новая")]
        status, detail = await refused(crud.update_quest(db, qid, {"objectives": payload}))
        assert status == 422 and _loc(detail) == (["body", "objectives", 1, "stage_index"],
                                                  crud.MSG_OBJECTIVE_STAGE_REQUIRED)

    async def test_objectives_only_index_into_the_current_stages(self, db):
        qid = await create_amulet(db)
        sids, oids = await staged_ids(db, qid)
        await edit(db, qid, objectives=[
            obj("kill_mob_any", 0, count=2, description="Отбить амулет", id=oids["Отбить амулет"]),
            obj("custom", 2, description="Рассказать старосте", id=oids["Рассказать старосте"]),
            obj("custom", 3, description="Продать")])
        rows = dict((await db.execute(text(
            "SELECT description, stage_id FROM quest_objectives WHERE quest_id = :q"), {"q": qid})).fetchall())
        assert rows["Продать"] == sids["Выгода"]

    async def test_stageless_to_staged_without_objectives_payload_is_422(self, db):
        qid = await create_quest(db, None, [obj("custom", None, description="Старая цель")])
        status, detail = await refused(crud.update_quest(db, qid, {"stages": [stage("Финал", True)]}))
        assert (status, detail) == (422, crud.MSG_OBJECTIVE_WITHOUT_STAGE.format(description="Старая цель"))


# ══════════════════════════════════════════════════════════════════════════════ diff by id / reorder

class TestStageDiff:

    async def test_update_insert_delete_by_id_keeps_ids(self, db):
        qid = await create_amulet(db)
        ids, oids = await staged_ids(db, qid)
        stages = stages_payload_of(ids, [stage("Находка"), stage("Развилка"),
                                         stage("Верность", True, ending_title="Верность до конца"),
                                         stage("Новая концовка", True, reward_currency=7)])
        await edit(db, qid, stages=stages, objectives=[
            obj("kill_mob_any", 0, count=2, description="Отбить амулет", id=oids["Отбить амулет"]),
            obj("custom", 2, description="Рассказать старосте", id=oids["Рассказать старосте"])])
        after, _ = await staged_ids(db, qid)
        assert after["Находка"] == ids["Находка"] and after["Верность"] == ids["Верность"]
        assert "Выгода" not in after and after["Новая концовка"] not in ids.values()
        assert await scalar(db, "SELECT ending_title FROM quest_stages WHERE id = :i",
                            i=ids["Верность"]) == "Верность до конца"

    async def test_stages_none_keeps_everything(self, db):
        qid = await create_amulet(db)
        before = await stage_rows(db, qid)
        await edit(db, qid, title="Переименован")
        assert await stage_rows(db, qid) == before

    async def test_foreign_or_repeated_stage_id_is_a_new_stage(self, db):
        other = await create_amulet(db, title="Чужой")
        foreign = (await stage_rows(db, other))[0][0]
        qid = await create_quest(db, [stage("Финал", True)], [obj("custom", 0)])
        own = (await stage_rows(db, qid))[0][0]
        await edit(db, qid, stages=[stage("Шаг", id=foreign), stage("Финал", True, id=own),
                                    stage("Дубль", True, id=own)],
                   objectives=[obj("custom", 0, description="c")])
        rows = await stage_rows(db, qid)
        assert [r[1] for r in rows] == ["Шаг", "Финал", "Дубль"]
        assert rows[1][0] == own and rows[0][0] != foreign and rows[2][0] not in (own, foreign)
        assert len(await stage_rows(db, other)) == 4  # the other quest is untouched

    async def test_reorder_by_sort_order_stores_the_rank(self, db):
        qid = await create_quest(db, [stage("А", sort_order=0), stage("Б", sort_order=1), stage("В", True, sort_order=2)],
                                 [obj("custom", 0, description="a"), obj("custom", 1, description="b")])
        ids, oids = await staged_ids(db, qid)
        await edit(db, qid, stages=stages_payload_of(ids, [stage("А", sort_order=10), stage("Б", sort_order=-3),
                                                           stage("В", True, sort_order=50)]),
                   objectives=[obj("custom", 0, description="a", id=oids["a"]),
                               obj("custom", 1, description="b", id=oids["b"])])
        assert [(r[1], r[2]) for r in await stage_rows(db, qid)] == [("Б", 0), ("А", 1), ("В", 2)]
        graph = await quest_stages.stage_graph(db, qid)
        assert graph.first.title == "Б" and graph.next_of(graph.first).title == "А"

    async def test_make_stageless_clears_stage_ids(self, db):
        qid = await create_amulet(db)
        await edit(db, qid, stages=[])
        assert await stage_rows(db, qid) == []
        assert await scalar(db, "SELECT COUNT(*) FROM quest_objectives WHERE quest_id = :q AND stage_id IS NOT NULL",
                            q=qid) == 0
        assert await scalar(db, "SELECT COUNT(*) FROM quest_objectives WHERE quest_id = :q", q=qid) == 2

    async def test_deleting_a_stage_deletes_its_objectives_and_their_progress(self, db):
        qid = await create_amulet(db)
        cq = await accept(db, qid)
        ids, oids = await staged_ids(db, qid)
        await edit(db, qid, stages=stages_payload_of(ids, [stage("Находка"), stage("Развилка"),
                                                           stage("Выгода", True, reward_currency=150)]))
        assert "Рассказать старосте" not in (await staged_ids(db, qid))[1]
        assert await progress(db, cq, oids["Рассказать старосте"]) is None
        assert await progress(db, cq, oids["Отбить амулет"]) == (0, False)

    async def test_injection_like_titles_are_stored_verbatim(self, db):
        qid = await create_quest(db, [stage(INJECTION, description=INJECTION), stage("Финал", True, ending_title=INJECTION[:100])],
                                 [obj("custom", 0, description=INJECTION)])
        rows = await stage_rows(db, qid)
        assert rows[0][1] == INJECTION
        assert await scalar(db, "SELECT ending_title FROM quest_stages WHERE id = :i", i=rows[1][0]) == INJECTION[:100]
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1


# ═══════════════════════════════════════════════════════════════════════════ dialogue references (409)

async def _branch_tree(db, qid, *, conditions=None, quest_effect=None, is_active=True, npc_id=NPC):
    option = {"text": "Ветка"}
    if conditions:
        option["conditions"] = conditions
    if quest_effect:
        option["quest_effect"] = quest_effect
    return await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [option]}],
                             is_active=is_active, npc_id=npc_id, title="Амулет")


class TestDialogueReferenceGuards:

    async def test_deleting_a_stage_named_by_a_condition_is_409(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, conditions=[cond("quest_stage", quest_id=qid, stage_id=ids["Выгода"])])
        before = await stage_rows(db, qid)
        status, detail = await refused(crud.update_quest(db, qid, {"stages": stages_payload_of(ids, amulet_stages()[:3])}))
        assert (status, detail) == (409, crud.MSG_STAGE_IN_DIALOGUE.format(stage="Выгода", tree="Амулет", npc="Наставник"))
        db.expunge_all()
        assert await stage_rows(db, qid) == before

    @pytest.mark.parametrize("which", ["to", "from"])
    async def test_deleting_a_stage_named_by_an_effect_is_409(self, db, which):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, quest_effect=effect(qid, ids["Выгода"], [ids["Развилка"]]), is_active=False)
        keep = ["Находка", "Верность", "Выгода"] if which == "from" else ["Находка", "Развилка", "Верность"]
        stages = stages_payload_of(ids, [s for s in amulet_stages() if s["title"] in keep])
        objectives = [obj("kill_mob_any", 0, count=2, description="Отбить амулет"),
                      obj("custom", keep.index("Верность"), description="Рассказать старосте")]
        status, detail = await refused(crud.update_quest(db, qid, {"stages": stages, "objectives": objectives}))
        assert status == 409 and "используется в диалоге «Амулет»" in detail  # inactive trees count too

    async def test_making_a_referenced_quest_stageless_is_409(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, conditions=[cond("quest_ending", quest_id=qid, stage_id=ids["Выгода"])])
        status, _detail = await refused(crud.update_quest(db, qid, {"stages": []}))
        assert status == 409

    async def test_unreferenced_stage_of_a_referenced_quest_can_go(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, conditions=[cond("quest_active", quest_id=qid)])
        await edit(db, qid, stages=stages_payload_of(ids, amulet_stages()[:3]))
        assert "Выгода" not in (await staged_ids(db, qid))[0]

    @pytest.mark.parametrize("kind", ["condition", "effect"])
    async def test_deleting_a_referenced_quest_is_409(self, db, kind):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        if kind == "condition":
            await _branch_tree(db, qid, conditions=[cond("quest_completed", quest_id=qid)], is_active=False)
        else:
            await _branch_tree(db, qid, quest_effect=effect(qid, ids["Выгода"]))
        status, detail = await refused(crud.delete_quest(db, qid))
        assert (status, detail) == (409, crud.MSG_QUEST_IN_DIALOGUE.format(tree="Амулет", npc="Наставник"))
        assert await scalar(db, "SELECT COUNT(*) FROM quests WHERE id = :q", q=qid) == 1

    async def test_unreferenced_quest_is_deleted(self, db):
        qid = await create_amulet(db)
        other = await create_quest(db, None, [obj("custom", None)], title="Другой")
        await _branch_tree(db, other, conditions=[cond("quest_active", quest_id=other)])
        assert await crud.delete_quest(db, qid) is True
        # stages go by the FK CASCADE (passive_deletes) — MySQL only; SQLite here does not enforce FKs
        assert await scalar(db, "SELECT COUNT(*) FROM quests WHERE id = :q", q=qid) == 0


# ═══════════════════════════════════════════════════════════════════════════════════════ warnings

async def _warnings(db, qid):
    db.expunge_all()
    return (await crud.quest_admin_view(db, await crud.get_quest_by_id(db, qid)))["warnings"]


class TestStageWarnings:

    async def test_fork_warning_goes_away_with_an_active_branch(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        fork_warning = crud.WARN_FORK_WITHOUT_DIALOGUE.format(stage="Развилка")
        await _branch_tree(db, qid, quest_effect=effect(qid, ids["Выгода"], [ids["Развилка"]]), is_active=False)
        assert fork_warning in await _warnings(db, qid)  # an inactive tree does not count
        await _branch_tree(db, qid, quest_effect=effect(qid, ids["Верность"], [ids["Развилка"]]))
        warnings = await _warnings(db, qid)
        assert fork_warning not in warnings
        # Верность is now reached by the active branch; Выгода only by the inactive tree
        assert warnings == [crud.WARN_STAGE_UNREACHABLE.format(stage="Выгода")]

    async def test_a_branch_from_another_stage_does_not_resolve_the_fork(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, quest_effect=effect(qid, ids["Выгода"], [ids["Находка"]]))
        assert crud.WARN_FORK_WITHOUT_DIALOGUE.format(stage="Развилка") in await _warnings(db, qid)

    async def test_branch_targets_make_stages_reachable(self, db):
        # Начало -> (explicit) Финал; Тайник is only reachable by a dialogue jump
        qid = await create_quest(db, [stage("Начало", next_index=2), stage("Тайник", True), stage("Финал", True)],
                                 [obj("custom", 0)])
        ids, _ = await staged_ids(db, qid)
        unreachable = crud.WARN_STAGE_UNREACHABLE.format(stage="Тайник")
        assert unreachable in await _warnings(db, qid)
        await _branch_tree(db, qid, quest_effect=effect(qid, ids["Тайник"]))
        assert unreachable not in await _warnings(db, qid)

    async def test_dangling_dialogue_references(self, db):
        qid = await create_amulet(db)
        ids, _ = await staged_ids(db, qid)
        await _branch_tree(db, qid, conditions=[cond("quest_ending", quest_id=qid, stage_id=ids["Выгода"])])
        # the ending is no longer one (raw edit — the admin save would refuse nothing here)
        await db.execute(text("UPDATE quest_stages SET is_ending = 0 WHERE id = :i"), {"i": ids["Выгода"]})
        # a stage deleted behind the guard's back (legacy data)
        await db.execute(text("UPDATE dialogue_options SET quest_effect = :e"),
                         {"e": '{"type": "quest_set_stage", "quest_id": %d, "to_stage_id": 99999}' % qid})
        await db.commit()
        warnings = await _warnings(db, qid)
        assert crud.WARN_DIALOGUE_ENDING_NOT_ENDING.format(tree="Амулет", npc="Наставник", stage="Выгода") in warnings
        assert crud.WARN_DIALOGUE_STAGE_GONE.format(tree="Амулет", npc="Наставник") in warnings

    async def test_stageless_quest_has_no_stage_warnings(self, db):
        qid = await create_quest(db, None, [obj("custom", None)])
        assert await _warnings(db, qid) == []


# ══════════════════════════════════════════════════════════════════════ reconcile_holders (§3.2.4)

async def _three_stage(db):
    """Путь (2 custom: a1, a2) -> Середина (custom b) -> Финал (ending, custom c). Returns (qid, sids, oids)."""
    qid = await create_quest(db, [stage("Путь"), stage("Середина"), stage("Финал", True)],
                             [obj("custom", 0, description="a1"), obj("custom", 0, description="a2"),
                              obj("custom", 1, description="b"), obj("custom", 2, description="c")])
    sids, oids = await staged_ids(db, qid)
    return qid, sids, oids


def _three_payload(sids, oids, *, moves=None, stages=None):
    """Objectives payload of `_three_stage` (moves: {description: stage_index})."""
    moves = moves or {}
    default = {"a1": 0, "a2": 0, "b": 1, "c": 2}
    return [obj("custom", moves.get(d, default[d]), description=d, id=oids[d]) for d in ("a1", "a2", "b", "c")
            if d in oids]


class TestReconcile:

    async def test_stageless_to_staged_seats_and_advances_by_existing_progress(self, db):
        qid = await create_quest(db, None, [obj("custom", None, description="a"), obj("custom", None, description="b"),
                                            obj("custom", None, description="c")])
        _, oids = await staged_ids(db, qid)
        fresh = await accept(db, qid)
        far = await accept(db, qid, OTHER_CHAR)
        await tick_custom(db, far, oids["a"])
        await tick_custom(db, far, oids["b"])
        transitions = await edit(db, qid, stages=[stage("Один"), stage("Два"), stage("Три", True)],
                                 objectives=[obj("custom", i, description=d, id=oids[d])
                                             for i, d in enumerate(("a", "b", "c"))])
        sids, _ = await staged_ids(db, qid)
        assert await current(db, fresh) == sids["Один"]
        assert await current(db, far) == sids["Три"]  # walked through the stages it had already done
        assert await path(db, far) == [(sids["Один"], "edit", True), (sids["Два"], "objectives", True),
                                       (sids["Три"], "objectives", False)]
        assert await progress(db, far, oids["a"]) == (1, True)  # progress rows kept
        assert sorted((t["character_quest_id"], t["stage_id"], t["via"]) for t in transitions) == sorted([
            (fresh, sids["Один"], "edit"), (far, sids["Один"], "edit"), (far, sids["Два"], "objectives"),
            (far, sids["Три"], "objectives")])

    async def test_staged_to_stageless_clears_the_stage_and_keeps_the_path(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["a1"])
        await tick_custom(db, cq, oids["a2"])
        assert await current(db, cq) == sids["Середина"]
        assert await edit(db, qid, stages=[]) == []
        assert await current(db, cq) is None
        assert [p[2] for p in await path(db, cq)] == [True, True]  # closed, kept
        entry = (await journal(db))[qid]
        assert (entry["has_stages"], entry["at_ending"], entry["current_stage"]) == (False, True, None)
        assert len(entry["objectives"]) == 4  # every objective counts again
        check = await crud.check_quest_completable(db, CHAR, qid)
        assert (check["all_completed"], check["has_stages"]) == (False, False)

    async def test_current_stage_deleted_goes_back_to_the_latest_existing_stage(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["a1"])
        await tick_custom(db, cq, oids["a2"])  # -> Середина
        transitions = await edit(db, qid, stages=stages_payload_of(sids, [stage("Путь"), stage("Финал", True)]),
                                 objectives=[obj("custom", 0, description=d, id=oids[d]) for d in ("a1", "a2")]
                                 + [obj("custom", 1, description="c", id=oids["c"])])
        # back on Путь (latest existing stage of the path) — its objectives are done -> straight on to Финал
        assert await current(db, cq) == sids["Финал"]
        assert [(t["stage_id"], t["via"]) for t in transitions] == [(sids["Путь"], "edit"), (sids["Финал"], "objectives")]
        assert await progress(db, cq, oids["b"]) is None  # deleted with its stage

    async def test_current_stage_deleted_without_history_goes_to_the_first_stage(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await db.execute(text("DELETE FROM character_quest_stages"))
        await db.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                         {"s": sids["Середина"], "c": cq})
        await db.commit()
        await edit(db, qid, stages=stages_payload_of(sids, [stage("Путь"), stage("Финал", True)]),
                   objectives=[obj("custom", 0, description=d, id=oids[d]) for d in ("a1", "a2")]
                   + [obj("custom", 1, description="c", id=oids["c"])])
        assert await current(db, cq) == sids["Путь"]

    async def test_reseated_on_a_fork_waits_for_the_choice_again(self, db):
        qid = await create_amulet(db)
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await batch(db, [kill(), kill()])  # -> Развилка
        await crud.admin_move_to_stage(db, cq, sids["Верность"])
        await edit(db, qid, stages=stages_payload_of(sids, [s for s in amulet_stages() if s["title"] != "Верность"]),
                   objectives=[obj("kill_mob_any", 0, count=2, description="Отбить амулет", id=oids["Отбить амулет"])])
        assert await current(db, cq) == sids["Развилка"]
        entry = (await journal(db))[qid]
        assert entry["current_stage"]["awaiting_choice"] is True

    async def test_moving_objectives_keeps_progress_and_advances_a_finished_stage(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["a1"])
        await tick_custom(db, cq, oids["a2"])  # -> Середина (b open)
        # a2 (done) moves into Середина: still b open -> stays; progress of a2 kept
        await edit(db, qid, objectives=_three_payload(sids, oids, moves={"a2": 1}))
        assert await current(db, cq) == sids["Середина"] and await progress(db, cq, oids["a2"]) == (1, True)
        # b moves out to Финал: Середина now holds only the done a2 -> the save advances the holder
        transitions = await edit(db, qid, objectives=_three_payload(sids, oids, moves={"a2": 1, "b": 2}))
        assert await current(db, cq) == sids["Финал"]
        assert [(t["stage_id"], t["via"]) for t in transitions] == [(sids["Финал"], "objectives")]
        assert await progress(db, cq, oids["b"]) == (0, False)

    async def test_added_objective_in_the_current_stage(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await db.execute(text("UPDATE character_quests SET ready_notified_at = '2026-12-14 10:00:00'"))
        await db.commit()
        await edit(db, qid, objectives=_three_payload(sids, oids) + [obj("custom", 0, description="новая")])
        _, after = await staged_ids(db, qid)
        assert await progress(db, cq, after["новая"]) == (0, False)
        assert await scalar(db, "SELECT ready_notified_at FROM character_quests WHERE id = :c", c=cq) is None

    async def test_ending_flag_removed_moves_a_ready_holder_on(self, db):
        qid = await create_quest(db, [stage("Первая концовка", True), stage("Вторая концовка", True)],
                                 [obj("custom", 0, description="x"), obj("custom", 1, description="y")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["x"])
        assert (await crud.check_quest_completable(db, CHAR, qid))["all_completed"] is True
        transitions = await edit(db, qid, stages=stages_payload_of(sids, [stage("Первая концовка"),
                                                                          stage("Вторая концовка", True)]))
        assert await current(db, cq) == sids["Вторая концовка"]
        assert [(t["stage_id"], t["via"], t["is_ending"]) for t in transitions] == [
            (sids["Вторая концовка"], "objectives", True)]
        assert (await crud.check_quest_completable(db, CHAR, qid))["all_completed"] is False

    async def test_next_changed_moves_holders_along_the_new_chain(self, db):
        qid = await create_quest(db, [stage("Путь"), stage("Ловушка", True), stage("Награда", True)],
                                 [obj("custom", 0, description="p"), obj("custom", 1, description="t")])
        sids, oids = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await tick_custom(db, cq, oids["p"])
        assert await current(db, cq) == sids["Ловушка"]  # by order
        # admin re-points Путь -> Награда; the holder already left Путь and keeps their stage
        await edit(db, qid, stages=stages_payload_of(sids, [stage("Путь", next_index=2), stage("Ловушка", True),
                                                            stage("Награда", True)]))
        assert await current(db, cq) == sids["Ловушка"]
        fresh = await accept(db, qid, OTHER_CHAR)
        await tick_custom(db, fresh, oids["p"])
        assert await current(db, fresh) == sids["Награда"]

    async def test_completed_holders_are_not_touched(self, db):
        qid, sids, oids = await _three_stage(db)
        cq = await accept(db, qid)
        await db.execute(text("UPDATE character_quests SET status = 'completed', ending_stage_id = :s WHERE id = :c"),
                         {"s": sids["Финал"], "c": cq})
        await db.commit()
        await edit(db, qid, stages=[])
        assert await current(db, cq) == sids["Путь"]  # history row of a completed quest is left as is
        assert await scalar(db, "SELECT ending_stage_id FROM character_quests WHERE id = :c", c=cq) == sids["Финал"]

    async def test_holders_are_processed_in_pages(self, db, monkeypatch):
        monkeypatch.setattr(quest_stages, "RECONCILE_PAGE_SIZE", 2)
        qid = await create_quest(db, None, [obj("custom", None, description="a")])
        for cid in range(200, 205):
            await db.execute(text("INSERT INTO characters (id, name, user_id, level) VALUES (:c, 'x', 1, 10)"),
                             {"c": cid})
        await db.commit()
        cqs = [await accept(db, qid, cid) for cid in range(200, 205)]
        _, oids = await staged_ids(db, qid)
        transitions = await edit(db, qid, stages=[stage("Финал", True)],
                                 objectives=[obj("custom", 0, description="a", id=oids["a"])])
        sid = (await stage_rows(db, qid))[0][0]
        assert [await current(db, c) for c in cqs] == [sid] * 5
        assert len(transitions) == 5

    async def test_edit_transitions_are_notified_after_the_commit(self, db):
        qid = await create_quest(db, None, [obj("custom", None, description="a")])
        _, oids = await staged_ids(db, qid)
        await accept(db, qid)
        notify = AsyncMock(return_value=None)
        body = schemas.QuestUpdate(stages=[{"title": "Финал", "is_ending": True}],
                                   objectives=[{"id": oids["a"], "description": "a", "objective_type": "custom",
                                                "stage_index": 0}])
        with patch.object(main.quest_notify, "notify_transitions", notify):
            view = await main.update_quest_admin(qid, body, session=db, admin=user(1, "admin"))
        assert [s["title"] for s in view["stages"]] == ["Финал"]
        (sent,), _ = notify.await_args
        assert [(t["kind"], t["via"]) for t in sent] == [("stage", "edit")]


# ═══════════════════════════════════════════════════════════════════════════ admin move + progress panel

class TestAdminMove:

    async def test_move_to_a_fork_and_back(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        result, transitions = await crud.admin_move_to_stage(db, cq, sids["Развилка"])
        assert result == {"character_quest_id": cq, "current_stage_id": sids["Развилка"],
                          "current_stage_title": "Развилка"}
        assert [(t["stage_id"], t["via"]) for t in transitions] == [(sids["Развилка"], "admin")]
        assert await path(db, cq) == [(sids["Находка"], "start", True), (sids["Развилка"], "admin", False)]

    async def test_same_stage_is_a_no_op(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        result, transitions = await crud.admin_move_to_stage(db, cq, sids["Находка"])
        assert transitions == [] and result["current_stage_id"] == sids["Находка"]
        assert len(await path(db, cq)) == 1

    async def test_move_onto_a_finished_stage_walks_on(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        await batch(db, [kill(), kill()])
        await crud.admin_move_to_stage(db, cq, sids["Выгода"])
        result, transitions = await crud.admin_move_to_stage(db, cq, sids["Находка"])  # kills already done
        assert result["current_stage_id"] == sids["Развилка"]
        assert [(t["stage_id"], t["via"]) for t in transitions] == [(sids["Находка"], "admin"),
                                                                    (sids["Развилка"], "objectives")]

    async def test_errors(self, db):
        qid = await create_amulet(db)
        other = await create_amulet(db, title="Другой")
        stageless = await create_quest(db, None, [obj("custom", None)], title="Простой")
        foreign = (await stage_rows(db, other))[0][0]
        cq = await accept(db, qid)
        assert await refused(crud.admin_move_to_stage(db, cq, foreign)) == (422, crud.MSG_ADMIN_STAGE_NOT_OF_QUEST)
        assert await refused(crud.admin_move_to_stage(db, 99999, foreign)) == (404, crud.MSG_ADMIN_STAGE_CQ_NOT_FOUND)
        plain = await accept(db, stageless)
        assert await refused(crud.admin_move_to_stage(db, plain, foreign)) == (422, crud.MSG_ADMIN_STAGE_NOT_OF_QUEST)
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = :c"), {"c": cq})
        await db.commit()
        own = (await stage_rows(db, qid))[1][0]
        assert await refused(crud.admin_move_to_stage(db, cq, own)) == (404, crud.MSG_ADMIN_STAGE_CQ_NOT_FOUND)

    async def test_route_notifies(self, db):
        qid = await create_amulet(db)
        sids, _ = await staged_ids(db, qid)
        cq = await accept(db, qid)
        notify = AsyncMock(return_value=None)
        with patch.object(main.quest_notify, "notify_transitions", notify):
            result = await main.move_quest_holder_stage_admin(
                cq, schemas.AdminStageMoveRequest(stage_id=sids["Выгода"]), session=db,
                admin=user(1, "moderator", ["quests:progress"]))
        assert result["current_stage_title"] == "Выгода"
        (sent,), _ = notify.await_args
        assert [t["stage_id"] for t in sent] == [sids["Выгода"]]

    def test_move_request_bounds(self):
        with pytest.raises(ValidationError):
            schemas.AdminStageMoveRequest(stage_id=0)

    async def test_progress_panel_shows_the_stage(self, db):
        qid = await create_amulet(db)
        sids, oids = await staged_ids(db, qid)
        await accept(db, qid)
        page = await crud.get_quest_progress_holders(db, qid, None, 1, 20)
        holder = page["items"][0]
        assert (holder["current_stage_id"], holder["current_stage_title"]) == (sids["Находка"], "Находка")
        assert {o["objective_id"]: o["stage_id"] for o in holder["objectives"]} == {
            oids["Отбить амулет"]: sids["Находка"], oids["Рассказать старосте"]: sids["Верность"]}
        schemas.AdminQuestProgressPage(**page)

    async def test_progress_panel_of_a_stageless_quest(self, db):
        qid = await create_quest(db, None, [obj("custom", None)])
        await accept(db, qid)
        holder = (await crud.get_quest_progress_holders(db, qid, None, 1, 20))["items"][0]
        assert (holder["current_stage_id"], holder["current_stage_title"]) == (None, None)


@pytest.fixture()
def http():
    async def _fake_db():
        yield None
    main.app.dependency_overrides[get_db] = _fake_db
    with TestClient(main.app) as client:
        yield client
    main.app.dependency_overrides.clear()


def _as(role, permissions=()):
    main.app.dependency_overrides[auth_http.get_current_user_via_http] = \
        lambda: auth_http.UserRead(id=5, username="u", role=role, permissions=list(permissions))


class TestRouteGuards:

    MOVE = ("put", "/locations/admin/quests/progress/cq/1/stage", {"stage_id": 1})
    ROUTES = [MOVE,
              ("post", "/locations/admin/dialogues", {"npc_id": NPC, "title": "x", "nodes": []}),
              ("put", "/locations/admin/dialogues/1", {"title": "x"}),
              ("get", "/locations/admin/dialogues/1", None)]

    @pytest.mark.parametrize("method, url, body", ROUTES)
    def test_no_token_is_401(self, http, method, url, body):
        kwargs = {"json": body} if body is not None else {}
        assert getattr(http, method)(url, **kwargs).status_code == 401

    @pytest.mark.parametrize("method, url, body", ROUTES)
    def test_player_is_403(self, http, method, url, body):
        _as("user")
        kwargs = {"json": body} if body is not None else {}
        assert getattr(http, method)(url, **kwargs).status_code == 403

    @pytest.mark.parametrize("role", ["admin", "moderator", "editor"])
    def test_move_needs_the_progress_permission(self, http, role):
        _as(role, ["quests:read"])
        method, url, body = self.MOVE
        assert getattr(http, method)(url, json=body).status_code == 403

    def test_move_body_is_validated(self, http):
        _as("admin", ["quests:progress"])
        assert http.put("/locations/admin/quests/progress/cq/1/stage", json={"stage_id": "x"}).status_code == 422
        assert http.put("/locations/admin/quests/progress/cq/1/stage", json={}).status_code == 422


# ═══════════════════════════════════════════════════════════════════════════ dialogue tree save (§3.3)

def _tree_with(option, npc_id=NPC):
    return tree_payload([{"npc_text": "?", "is_root": True, "options": [option]}], npc_id=npc_id)


class TestConditionSchema:

    @pytest.mark.parametrize("raw, expected", [
        (cond("quest_active", quest_id=1, junk="x"), {"kind": "quest_active", "quest_id": 1, "not": False}),
        ({"kind": "min_level", "level": 5.0}, {"kind": "min_level", "level": 5, "not": False}),
        ({"kind": "has_item", "item_id": 3}, {"kind": "has_item", "item_id": 3, "quantity": 1, "not": False}),
        ({"kind": "quest_stage", "quest_id": 1, "stage_id": 2, "not": None},
         {"kind": "quest_stage", "quest_id": 1, "stage_id": 2, "not": False}),
        ({"kind": "reputation_tier", "tier": "familiar"}, {"kind": "reputation_tier", "tier": "familiar", "not": False}),
        ({"kind": "reputation_tier", "tier": "familiar", "region_id": REGION_A, "not": True},
         {"kind": "reputation_tier", "tier": "familiar", "region_id": REGION_A, "not": True}),
        ({"kind": "fame_tier", "tier": "known"}, {"kind": "fame_tier", "tier": "known", "not": False}),
        ({"kind": "quest_ending", "quest_id": 1, "stage_id": 2}, {"kind": "quest_ending", "quest_id": 1, "stage_id": 2,
                                                                   "not": False}),
        ({"kind": "quest_completed", "quest_id": 7, "not": True}, {"kind": "quest_completed", "quest_id": 7, "not": True}),
    ])
    def test_normalised(self, raw, expected):
        option = schemas.DialogueOptionCreate(text="t", conditions=[raw])
        assert option.conditions == [expected]

    @pytest.mark.parametrize("raw", [
        "quest_active",
        {"kind": "no_such"},
        {"kind": "quest_active"},
        {"kind": "quest_active", "quest_id": "1 OR 1=1"},
        {"kind": "quest_active", "quest_id": True},
        {"kind": "quest_active", "quest_id": 0},
        {"kind": "quest_stage", "quest_id": 1},
        {"kind": "min_level", "level": 1001},
        {"kind": "min_level", "level": 2.5},
        {"kind": "has_item", "item_id": 3, "quantity": 0},
        {"kind": "has_item", "item_id": 3, "quantity": 1001},
        {"kind": "reputation_tier", "tier": "'; DROP TABLE quests; --"},
        {"kind": "reputation_tier"},
        {"kind": "fame_tier", "tier": "emperor"},
        {"kind": "quest_active", "quest_id": 1, "not": "yes"},
    ])
    def test_invalid_condition_is_422_with_its_index(self, raw):
        with pytest.raises(ValidationError) as exc:
            schemas.DialogueOptionCreate(text="t", conditions=[cond("min_level", level=2), raw])
        assert exc.value.errors()[0]["loc"] == ("conditions", 1)

    def test_at_most_ten_conditions(self):
        ok = [cond("min_level", level=2)] * 10
        assert len(schemas.DialogueOptionCreate(text="t", conditions=ok).conditions) == 10
        with pytest.raises(ValidationError) as exc:
            schemas.DialogueOptionCreate(text="t", conditions=ok + [cond("min_level", level=2)])
        assert "Не больше 10 условий" in str(exc.value)

    def test_empty_and_null(self):
        assert schemas.DialogueOptionCreate(text="t", conditions=[]).conditions is None
        option = schemas.DialogueOptionCreate(text="t", quest_effect={}, show_locked=None)
        assert (option.quest_effect, option.show_locked) == (None, False)

    @pytest.mark.parametrize("raw, message", [
        ({"type": "teleport", "quest_id": 1, "to_stage_id": 2}, "Неизвестное действие ответа"),
        ("quest_set_stage", "value is not a valid dict"),  # pydantic rejects it before the normaliser
        ({"type": "quest_set_stage", "quest_id": 1}, "Выберите этап"),
        ({"type": "quest_set_stage", "to_stage_id": 2}, "Выберите задание"),
        ({"type": "quest_set_stage", "quest_id": 1, "to_stage_id": 2, "from_stage_ids": [2]},
         "Этап назначения не может быть среди этапов «с»"),
        ({"type": "quest_set_stage", "quest_id": 1, "to_stage_id": 2, "from_stage_ids": list(range(3, 14))},
         "Не больше 10 этапов «с»"),
        ({"type": "quest_set_stage", "quest_id": 1, "to_stage_id": 2, "from_stage_ids": "3"},
         "Этапы «с» должны быть списком"),
        ({"type": "quest_set_stage", "quest_id": 1, "to_stage_id": 2, "from_stage_ids": ["3; DROP"]},
         "Неверный этап «с»"),
    ])
    def test_invalid_effect(self, raw, message):
        with pytest.raises(ValidationError) as exc:
            schemas.DialogueOptionCreate(text="t", quest_effect=raw)
        assert message in str(exc.value)

    def test_effect_normalised(self):
        option = schemas.DialogueOptionCreate(text="t", quest_effect={
            "type": "quest_set_stage", "quest_id": 1, "to_stage_id": 5, "from_stage_ids": [3, 3, 4.0], "x": 1})
        assert option.quest_effect == {"type": "quest_set_stage", "quest_id": 1, "to_stage_id": 5,
                                       "from_stage_ids": [3, 4]}


class TestTreeSaveExistence:

    async def _ids(self, db):
        qid = await create_amulet(db)
        other = await create_amulet(db, title="Другой")
        sids, _ = await staged_ids(db, qid)
        foreign = (await stage_rows(db, other))[0][0]
        return qid, sids, foreign

    async def test_valid_tree_round_trip(self, db):
        qid, sids, _ = await self._ids(db)
        option = {"text": "Продать", "show_locked": True, "condition": {"legacy": 1},
                  "conditions": [cond("quest_stage", quest_id=qid, stage_id=sids["Развилка"]),
                                 cond("has_item", item_id=RING, quantity=2, not_=True),
                                 cond("reputation_tier", tier="familiar", region_id=REGION_A)],
                  "quest_effect": effect(qid, sids["Выгода"], [sids["Развилка"]])}
        tree = await crud.create_dialogue_tree(db, _tree_with(option))
        view = schemas.DialogueTreeRead(**await crud.dialogue_tree_view(db, tree)).dict()
        stored = view["nodes"][0]["options"][0]
        assert stored["show_locked"] is True and stored["condition"] == {"legacy": 1}
        assert stored["conditions"][1] == {"kind": "has_item", "item_id": RING, "quantity": 2, "not": True}
        assert stored["quest_effect"]["from_stage_ids"] == [sids["Развилка"]]
        assert view["warnings"] == []

    async def test_plain_option_keeps_null_columns(self, db):
        tree = await crud.create_dialogue_tree(db, _tree_with({"text": "Привет"}))
        row = (await db.execute(text("SELECT conditions, quest_effect, show_locked FROM dialogue_options"))).first()
        assert tuple(row) == (None, None, 0)
        assert crud.option_logic(tree.nodes[0].options[0]) is None

    @pytest.mark.parametrize("make, tail, message", [
        (lambda q, s, f: {"conditions": [cond("quest_active", quest_id=99999)]}, ["conditions", 0],
         crud.MSG_COND_QUEST_NOT_FOUND),
        (lambda q, s, f: {"conditions": [cond("min_level", level=2), cond("quest_stage", quest_id=q, stage_id=f)]},
         ["conditions", 1], crud.MSG_COND_STAGE_NOT_OF_QUEST),
        (lambda q, s, f: {"conditions": [cond("quest_stage", quest_id=q, stage_id=99999)]}, ["conditions", 0],
         crud.MSG_COND_STAGE_NOT_OF_QUEST),
        (lambda q, s, f: {"conditions": [cond("quest_ending", quest_id=q, stage_id=s["Развилка"])]},
         ["conditions", 0], crud.MSG_COND_STAGE_NOT_ENDING.format(stage="Развилка")),
        (lambda q, s, f: {"conditions": [cond("has_item", item_id=99999)]}, ["conditions", 0],
         crud.MSG_COND_ITEM_NOT_FOUND),
        (lambda q, s, f: {"conditions": [cond("reputation_tier", tier="familiar", region_id=99999)]},
         ["conditions", 0], crud.MSG_COND_REGION_NOT_FOUND),
        (lambda q, s, f: {"conditions": [cond("quest_completed", quest_id=99999)]}, ["conditions", 0],
         crud.MSG_COND_QUEST_NOT_FOUND),
        (lambda q, s, f: {"quest_effect": effect(99999, s["Выгода"])}, ["quest_effect"], crud.MSG_COND_QUEST_NOT_FOUND),
        (lambda q, s, f: {"quest_effect": effect(q, f)}, ["quest_effect"], crud.MSG_EFFECT_TO_NOT_OF_QUEST),
        (lambda q, s, f: {"quest_effect": effect(q, s["Выгода"], [s["Развилка"], f])}, ["quest_effect"],
         crud.MSG_EFFECT_FROM_NOT_OF_QUEST),
    ])
    async def test_422_with_the_loc_of_the_condition(self, db, make, tail, message):
        qid, sids, foreign = await self._ids(db)
        nodes = [{"npc_text": "a", "is_root": True, "options": [{"text": "plain"}]},
                 {"npc_text": "b", "options": [{"text": "x"}, {"text": "bad", **make(qid, sids, foreign)}]}]
        trees_before = await scalar(db, "SELECT COUNT(*) FROM dialogue_trees")
        status, detail = await refused(crud.create_dialogue_tree(db, tree_payload(nodes)))
        assert status == 422
        assert _loc(detail) == (["body", "nodes", 1, "options", 1] + tail, message)
        assert await scalar(db, "SELECT COUNT(*) FROM dialogue_trees") == trees_before

    async def test_update_validates_too(self, db):
        qid, sids, foreign = await self._ids(db)
        tree_id, _ids, _opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [{"text": "a"}]}])
        nodes = schemas.DialogueTreeUpdate(nodes=[{"npc_text": "?", "is_root": True, "options": [
            {"text": "a", "quest_effect": effect(qid, foreign)}]}])
        data = {"nodes": [n.dict() for n in nodes.nodes]}
        status, detail = await refused(crud.update_dialogue_tree(db, tree_id, data))
        assert status == 422 and detail[0]["loc"][-1] == "quest_effect"

    async def test_tree_warnings_for_dangling_references(self, db):
        qid, sids, _ = await self._ids(db)
        tree_id, _ids, _opts = await create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "Эпилог", "conditions": [cond("quest_ending", quest_id=qid, stage_id=sids["Выгода"])]},
            {"text": "Меч", "conditions": [cond("has_item", item_id=SWORD)]},
            {"text": "Ветка", "quest_effect": effect(qid, sids["Верность"], [sids["Развилка"]])},
        ]}])
        await db.execute(text("UPDATE quest_stages SET is_ending = 0 WHERE id = :s"), {"s": sids["Выгода"]})
        await db.execute(text("DELETE FROM quest_stages WHERE id = :s"), {"s": sids["Развилка"]})
        await db.execute(text("DELETE FROM items WHERE id = :i"), {"i": SWORD})
        await db.commit()
        db.expunge_all()
        view = await crud.dialogue_tree_view(db, await crud.get_dialogue_tree(db, tree_id))
        assert view["warnings"] == [crud.WARN_OPTION_NOT_ENDING.format(option="Эпилог", stage="Выгода"),
                                    crud.WARN_OPTION_ITEM_GONE.format(option="Меч"),
                                    crud.WARN_OPTION_STAGE_GONE.format(option="Ветка")]
        await db.execute(text("DELETE FROM quests WHERE id = :q"), {"q": qid})
        await db.commit()
        db.expunge_all()
        view = await crud.dialogue_tree_view(db, await crud.get_dialogue_tree(db, tree_id))
        assert crud.WARN_OPTION_QUEST_GONE.format(option="Эпилог") in view["warnings"]

    async def test_injection_like_option_text_stored_verbatim(self, db):
        qid, sids, _ = await self._ids(db)
        tree_id, _ids, opts = await create_tree(db, [{"npc_text": INJECTION, "is_root": True, "options": [
            {"text": INJECTION, "conditions": [cond("quest_active", quest_id=qid)]}]}])
        assert INJECTION in opts
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 2
