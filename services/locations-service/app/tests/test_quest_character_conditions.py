"""FEAT-251 task #5 (QA) — character conditions in quests, dialogues and boards: `char_sex`, `char_class`,
`char_race`, `has_title`.

* every kind: met / unmet, with and without «НЕ», its text; deleted references (class / race / subrace / title)
  and malformed stored params are broken (unmet whatever «НЕ» says); a character without a class / subrace is
  plainly unmet; reads are batched for a whole dialogue node;
* schema normalisation: canonical form (sorted, de-duplicated, unknown keys dropped) and Russian 422s; the kinds
  are refused in fail conditions; the kind tuples of `schemas` and `quest_requirements` agree;
* existence on save: take conditions, board access conditions, dialogue options -> 422 «Класс не найден» …;
* usage: dialogue option «Я сам» (locked text, hidden, choose re-check), quest accept (solo + a party member
  skipped with the reason), board access;
* FEAT-249 leads: a sex / class / race lock is `never` (no lead, no «!»), a missing title is an ordinary «рано»
  with lock `other`;
* security: admin routes need a token and an admin role; injection-like values are 422 and never stored.

Runs on the FEAT-219 real-aiosqlite fixture (`quest219_sqlite`) with the character-service reference tables
(`classes`, `races`, `subraces`, `titles`, `character_titles`) and the identity columns added here.
"""

import os
import sys
from contextlib import ExitStack
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import event, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import quest_leads  # noqa: E402
import quest_leads_text as lt  # noqa: E402
import quest_requirements as qr  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, NPC, OTHER_CHAR, db, event_loop, quest, scalar,
)
from stage220_helpers import (  # noqa: E402
    INJECTION, choose, cond, create_quest, create_tree, get_dialogue, obj, refused, texts,
)
from test_quest_boards_qa import (  # noqa: E402
    ADMIN, BOARD, EDITOR, PLAYER, _api, _board_quest, _gate, _who, _world,
)
from test_quest_boards_qa import _accept as _board_accept  # noqa: E402
from test_quest_party import THIRD, _party, _party_quest, _rows, _third  # noqa: E402
from test_quest_party import _accept as _party_accept  # noqa: E402

WARRIOR, ROGUE, MAGE = 1, 2, 3
HUMAN, ELF = 1, 2
WOOD_ELF, HIGHLANDER = 11, 12          # WOOD_ELF belongs to ELF, HIGHLANDER to HUMAN
WIDOW_HAND, FORGOTTEN = 7, 8           # FORGOTTEN is switched off (is_active = 0)
GONE = 99                              # an id that exists in no reference table
BROKEN = "условие больше не выполнимо"
SQLI = "'; DROP TABLE characters; --"


# ═══════════════════════════════════════════════════════════════════════════════ world

@pytest.fixture(autouse=True)
async def _identity(db):
    """CHAR = male mage, elf / wood elf, level 10, no titles; OTHER_CHAR = female warrior, human, no subrace."""
    for sql in (
        "ALTER TABLE characters ADD COLUMN id_class INTEGER",
        "ALTER TABLE characters ADD COLUMN id_race INTEGER",
        "ALTER TABLE characters ADD COLUMN id_subrace INTEGER",
        "ALTER TABLE characters ADD COLUMN npc_role TEXT",  # FEAT-249 journal (role-flavoured texts)
        "CREATE TABLE classes (id_class INTEGER PRIMARY KEY, name TEXT NOT NULL)",
        "CREATE TABLE races (id_race INTEGER PRIMARY KEY, name TEXT NOT NULL)",
        "CREATE TABLE subraces (id_subrace INTEGER PRIMARY KEY, id_race INTEGER NOT NULL, name TEXT NOT NULL)",
        "CREATE TABLE titles (id_title INTEGER PRIMARY KEY, name TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE character_titles (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
        "title_id INTEGER NOT NULL, is_equipped INTEGER NOT NULL DEFAULT 0)",
        f"INSERT INTO classes VALUES ({WARRIOR}, 'Воин'), ({ROGUE}, 'Плут'), ({MAGE}, 'Маг')",
        f"INSERT INTO races VALUES ({HUMAN}, 'Человек'), ({ELF}, 'Эльф')",
        f"INSERT INTO subraces VALUES ({WOOD_ELF}, {ELF}, 'Лесной эльф'), ({HIGHLANDER}, {HUMAN}, 'Горец')",
        f"INSERT INTO titles VALUES ({WIDOW_HAND}, 'Рука Вдовы', 1), ({FORGOTTEN}, 'Забытый', 0)",
        f"UPDATE characters SET sex = 'male', id_class = {MAGE}, id_race = {ELF}, id_subrace = {WOOD_ELF} "
        f"WHERE id = {CHAR}",
        f"UPDATE characters SET sex = 'female', id_class = {WARRIOR}, id_race = {HUMAN}, id_subrace = NULL "
        f"WHERE id = {OTHER_CHAR}",
    ):
        await db.execute(text(sql))
    await db.commit()
    yield


async def _set(db, char=CHAR, **cols):
    sets = ", ".join(f"{k} = :{k}" for k in cols)
    await db.execute(text(f"UPDATE characters SET {sets} WHERE id = :cid"), {**cols, "cid": char})
    await db.commit()


async def _give_title(db, title_id, char=CHAR, equipped=False):
    await db.execute(text("INSERT INTO character_titles (character_id, title_id, is_equipped) VALUES (:c, :t, :e)"),
                     {"c": char, "t": title_id, "e": int(equipped)})
    await db.commit()


async def _eval(db, *records, char=CHAR):
    """[(text, met)] of stored records, evaluated the way dialogue options / take conditions are."""
    ctx = qr.RequirementContext(db, char)
    reqs = [qr.requirement_from_dict(r, qr.DIALOGUE_CONDITION_KINDS) for r in records]
    return [(r.text, r.met) for r in await qr.evaluate(ctx, reqs, dialogue=True)]


def _both(kind, **params):
    return [cond(kind, **params), cond(kind, not_=True, **params)]


# ═══════════════════════════════════════════════════════════════════════════════ evaluation × «НЕ»

class TestCharSex:

    async def test_met_unmet_and_texts(self, db):
        assert await _eval(db, *_both("char_sex", sex="male")) == [("пол: мужской", True), ("пол не мужской", False)]
        assert await _eval(db, *_both("char_sex", sex="female")) == [("пол: женский", False), ("пол не женский", True)]
        assert await _eval(db, *_both("char_sex", sex="genderless")) == [
            ("пол: бесполый", False), ("пол не бесполый", True)]
        assert await _eval(db, cond("char_sex", sex="female"), char=OTHER_CHAR) == [("пол: женский", True)]

    async def test_null_sex_is_unmet(self, db):
        await _set(db, sex=None)
        assert await _eval(db, *_both("char_sex", sex="male")) == [("пол: мужской", False), ("пол не мужской", True)]

    @pytest.mark.parametrize("raw", [None, "MALE", "robot", 1, SQLI, ["male"], {"sex": "male"}])
    async def test_malformed_stored_sex_is_broken_both_ways(self, db, raw):
        assert await _eval(db, *_both("char_sex", sex=raw)) == [(BROKEN, False), (BROKEN, False)]

    async def test_unknown_character_is_unmet_not_an_error(self, db):
        assert await _eval(db, cond("char_sex", sex="male"), char=987654) == [("пол: мужской", False)]


class TestCharClass:

    async def test_single_and_any_of(self, db):
        assert await _eval(db, *_both("char_class", class_ids=[MAGE])) == [("класс: Маг", True), ("класс не Маг", False)]
        assert await _eval(db, *_both("char_class", class_ids=[WARRIOR, ROGUE])) == [
            ("класс: Воин или Плут", False), ("класс не Воин и не Плут", True)]
        assert await _eval(db, cond("char_class", class_ids=[WARRIOR, ROGUE]), char=OTHER_CHAR) == [
            ("класс: Воин или Плут", True)]

    async def test_character_without_a_class_is_plainly_unmet(self, db):
        await _set(db, id_class=None)
        assert await _eval(db, *_both("char_class", class_ids=[MAGE])) == [("класс: Маг", False), ("класс не Маг", True)]

    async def test_deleted_class_breaks_the_record(self, db):
        both = _both("char_class", class_ids=[MAGE, GONE])
        assert await _eval(db, *both) == [(BROKEN, False), (BROKEN, False)]
        await db.execute(text(f"DELETE FROM classes WHERE id_class = {MAGE}"))
        await db.commit()
        assert await _eval(db, *_both("char_class", class_ids=[MAGE])) == [(BROKEN, False), (BROKEN, False)]

    @pytest.mark.parametrize("raw", [None, [], "3", [0], [-3], ["x"], [SQLI], {"a": 1}])
    async def test_malformed_stored_ids_are_broken(self, db, raw):
        assert await _eval(db, *_both("char_class", class_ids=raw)) == [(BROKEN, False), (BROKEN, False)]


class TestCharRace:

    async def test_race_subrace_and_mixed(self, db):
        assert await _eval(db, *_both("char_race", race_ids=[ELF])) == [("раса: Эльф", True), ("раса не Эльф", False)]
        assert await _eval(db, *_both("char_race", subrace_ids=[WOOD_ELF])) == [
            ("подраса: Лесной эльф", True), ("подраса не Лесной эльф", False)]
        assert await _eval(db, *_both("char_race", race_ids=[HUMAN, ELF])) == [
            ("раса: Человек или Эльф", True), ("раса не Человек и не Эльф", False)]
        mixed = _both("char_race", race_ids=[HUMAN], subrace_ids=[WOOD_ELF])
        assert await _eval(db, *mixed) == [("раса: Человек или подраса: Лесной эльф", True),
                                           ("раса не Человек и подраса не Лесной эльф", False)]

    async def test_subrace_of_another_race_is_an_or_not_an_error(self, db):
        """«раса Человек ИЛИ подраса Лесной эльф» — a human passes by race, a wood elf by subrace."""
        record = cond("char_race", race_ids=[HUMAN], subrace_ids=[WOOD_ELF])
        assert [m for _t, m in await _eval(db, record, char=OTHER_CHAR)] == [True]
        assert [m for _t, m in await _eval(db, record)] == [True]
        assert [m for _t, m in await _eval(db, cond("char_race", race_ids=[HUMAN], subrace_ids=[HIGHLANDER]))] \
            == [False]

    async def test_character_without_a_subrace_is_unmet(self, db):
        assert await _eval(db, *_both("char_race", subrace_ids=[HIGHLANDER]), char=OTHER_CHAR) == [
            ("подраса: Горец", False), ("подраса не Горец", True)]

    @pytest.mark.parametrize("params", [
        {"race_ids": [GONE]}, {"subrace_ids": [GONE]}, {"race_ids": [ELF], "subrace_ids": [GONE]},
        {"race_ids": [GONE], "subrace_ids": [WOOD_ELF]},
    ])
    async def test_deleted_race_or_subrace_breaks_the_record(self, db, params):
        assert await _eval(db, *_both("char_race", **params)) == [(BROKEN, False), (BROKEN, False)]

    @pytest.mark.parametrize("params", [
        {}, {"race_ids": [], "subrace_ids": []}, {"race_ids": "2"}, {"race_ids": [ELF], "subrace_ids": "x"},
        {"race_ids": [SQLI]},
    ])
    async def test_malformed_stored_ids_are_broken(self, db, params):
        assert await _eval(db, *_both("char_race", **params)) == [(BROKEN, False), (BROKEN, False)]


class TestHasTitle:

    async def test_held_or_not_and_texts(self, db):
        both = _both("has_title", title_id=WIDOW_HAND)
        assert await _eval(db, *both) == [("титул «Рука Вдовы»", False), ("нет титула «Рука Вдовы»", True)]
        await _give_title(db, WIDOW_HAND)  # held, not equipped — counts
        assert await _eval(db, *both) == [("титул «Рука Вдовы»", True), ("нет титула «Рука Вдовы»", False)]
        assert await _eval(db, cond("has_title", title_id=WIDOW_HAND), char=OTHER_CHAR) == [
            ("титул «Рука Вдовы»", False)]  # titles are personal

    async def test_switched_off_title_still_counts(self, db):
        await _give_title(db, FORGOTTEN, equipped=True)
        assert await _eval(db, cond("has_title", title_id=FORGOTTEN)) == [("титул «Забытый»", True)]

    async def test_deleted_title_breaks_the_record(self, db):
        await _give_title(db, WIDOW_HAND)
        await db.execute(text(f"DELETE FROM titles WHERE id_title = {WIDOW_HAND}"))
        await db.commit()
        assert await _eval(db, *_both("has_title", title_id=WIDOW_HAND)) == [(BROKEN, False), (BROKEN, False)]

    @pytest.mark.parametrize("raw", [None, 0, -1, "x", SQLI, [WIDOW_HAND]])
    async def test_malformed_stored_id_is_broken(self, db, raw):
        assert await _eval(db, *_both("has_title", title_id=raw)) == [(BROKEN, False), (BROKEN, False)]

    async def test_unreadable_titles_table_is_unmet_never_met(self, db):
        await db.execute(text("DROP TABLE titles"))
        await db.commit()
        assert await _eval(db, *_both("has_title", title_id=WIDOW_HAND)) == [(BROKEN, False), (BROKEN, False)]

    async def test_unreadable_character_titles_reads_as_no_titles(self, db):
        await db.execute(text("DROP TABLE character_titles"))
        await db.commit()
        assert await _eval(db, cond("has_title", title_id=WIDOW_HAND)) == [("титул «Рука Вдовы»", False)]


class TestLockedReason:

    async def test_lady_justina_branch_text(self, db):
        """Карточка 15: «Я сам» — мужчина-маг 35+."""
        records = [cond("min_level", level=35), cond("char_sex", sex="male"), cond("char_class", class_ids=[MAGE])]
        ctx = qr.RequirementContext(db, OTHER_CHAR)
        reqs = [qr.requirement_from_dict(r, qr.DIALOGUE_CONDITION_KINDS) for r in records]
        results = await qr.evaluate(ctx, reqs, dialogue=True)
        assert qr.locked_reason(results) == "Нужно: уровень 35; пол: мужской; класс: Маг"
        await _set(db, level=35)
        results = await qr.evaluate(qr.RequirementContext(db, CHAR), reqs, dialogue=True)
        assert qr.locked_reason(results) is None

    async def test_result_dicts_carry_the_kind(self, db):
        """FEAT-249 reads `kind` from the card requirements — the new kinds must keep it."""
        records = _both("char_sex", sex="female") + [cond("has_title", title_id=WIDOW_HAND)]
        ctx = qr.RequirementContext(db, CHAR)
        reqs = [qr.requirement_from_dict(r, qr.DIALOGUE_CONDITION_KINDS) for r in records]
        kinds = [r.as_dict()["kind"] for r in await qr.evaluate(ctx, reqs, dialogue=True)]
        assert kinds == ["char_sex", "char_sex", "has_title"]


class TestBatchedReads:

    async def test_one_query_per_reference_table_for_a_whole_node(self, db):
        options = [
            {"text": f"o{i}", "show_locked": True, "conditions": [
                cond("char_sex", sex="female"), cond("char_class", class_ids=[WARRIOR, ROGUE + (i % 2)]),
                cond("char_race", race_ids=[HUMAN], subrace_ids=[HIGHLANDER]),
                cond("has_title", title_id=WIDOW_HAND if i % 2 else FORGOTTEN)]}
            for i in range(6)]
        await create_tree(db, [{"npc_text": "?", "is_root": True, "options": options}])
        node = await crud.get_active_dialogue_for_npc(db, NPC)
        statements = []

        def _count(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db.bind
        event.listen(engine.sync_engine, "before_cursor_execute", _count)
        try:
            await crud.filter_dialogue_options(db, node, CHAR, NPC)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", _count)
        tables = [s.split(" FROM ")[1].split()[0] for s in statements if " FROM " in s]
        for table in ("classes", "races", "subraces", "titles", "character_titles"):
            assert tables.count(table) == 1, (table, statements)
        identity = [s for s in statements if "id_class" in s and "FROM characters" in s]
        assert len(identity) == 1, statements


# ═══════════════════════════════════════════════════════════════════════════════ schema normalisation

def _norm(raw):
    return schemas.normalize_dialogue_condition(raw)


def _norm_error(raw):
    with pytest.raises(ValueError) as exc:
        _norm(raw)
    return str(exc.value)


class TestSchema:

    def test_canonical_forms(self):
        assert _norm({"kind": "char_sex", "sex": "female", "junk": 1}) == {"kind": "char_sex", "sex": "female",
                                                                           "not": False}
        assert _norm({"kind": "char_class", "class_ids": [3, 1, 3, 1.0], "not": True}) == {
            "kind": "char_class", "class_ids": [1, 3], "not": True}
        assert _norm({"kind": "char_race", "race_ids": [2, 2], "extra": "x"}) == {
            "kind": "char_race", "race_ids": [2], "subrace_ids": [], "not": False}
        assert _norm({"kind": "char_race", "subrace_ids": [12, 11], "race_ids": None}) == {
            "kind": "char_race", "race_ids": [], "subrace_ids": [11, 12], "not": False}
        assert _norm({"kind": "has_title", "title_id": 7, "not": None}) == {"kind": "has_title", "title_id": 7,
                                                                             "not": False}

    def test_duplicates_collapse_before_the_limit(self):
        assert _norm({"kind": "char_class", "class_ids": [1] * 10})["class_ids"] == [1]
        assert _norm({"kind": "char_class", "class_ids": [5, 4, 3, 2, 1]})["class_ids"] == [1, 2, 3, 4, 5]
        assert len(_norm({"kind": "char_race", "race_ids": list(range(1, 11)),
                          "subrace_ids": list(range(1, 21))})["subrace_ids"]) == 20

    @pytest.mark.parametrize("raw, message", [
        ({"kind": "char_sex"}, "Выберите пол"),
        ({"kind": "char_sex", "sex": "MALE"}, "Выберите пол"),
        ({"kind": "char_sex", "sex": "robot"}, "Выберите пол"),
        ({"kind": "char_sex", "sex": 1}, "Выберите пол"),
        ({"kind": "char_sex", "sex": ["male"]}, "Выберите пол"),
        ({"kind": "char_sex", "sex": SQLI}, "Выберите пол"),
        ({"kind": "char_class"}, "Выберите хотя бы один класс"),
        ({"kind": "char_class", "class_ids": []}, "Выберите хотя бы один класс"),
        ({"kind": "char_class", "class_ids": [1, 2, 3, 4, 5, 6]}, "Не больше 5 классов"),
        ({"kind": "char_class", "class_ids": "1"}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": ["1"]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [0]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [-1]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [True]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [1.5]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [10 ** 12]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": [SQLI]}, "Неверный класс"),
        ({"kind": "char_race"}, "Выберите расу или подрасу"),
        ({"kind": "char_race", "race_ids": [], "subrace_ids": []}, "Выберите расу или подрасу"),
        ({"kind": "char_race", "race_ids": list(range(1, 12))}, "Не больше 10 рас"),
        ({"kind": "char_race", "subrace_ids": list(range(1, 22))}, "Не больше 20 подрас"),
        ({"kind": "char_race", "race_ids": ["2"]}, "Неверная раса"),
        ({"kind": "char_race", "race_ids": {"id": 2}}, "Неверная раса"),
        ({"kind": "char_race", "subrace_ids": [0]}, "Неверная подраса"),
        ({"kind": "char_race", "race_ids": [2], "subrace_ids": [INJECTION]}, "Неверная подраса"),
        ({"kind": "has_title"}, "Выберите титул"),
        ({"kind": "has_title", "title_id": 0}, "Выберите титул"),
        ({"kind": "has_title", "title_id": "7"}, "Выберите титул"),
        ({"kind": "has_title", "title_id": 7.5}, "Выберите титул"),
        ({"kind": "has_title", "title_id": SQLI}, "Выберите титул"),
        ({"kind": "char_sex", "sex": "male", "not": "yes"}, "Флаг «НЕ» должен быть true или false"),
    ])
    def test_bad_payloads_have_russian_messages(self, raw, message):
        assert _norm_error(raw) == message

    @pytest.mark.parametrize("record", [
        {"kind": "char_sex", "sex": "male"}, {"kind": "char_class", "class_ids": [1]},
        {"kind": "char_race", "race_ids": [1]}, {"kind": "has_title", "title_id": 7},
    ])
    def test_refused_in_fail_conditions(self, record):
        with pytest.raises(ValueError) as exc:
            schemas.normalize_fail_condition(record)
        assert str(exc.value) == "Неизвестный вид условия"
        with pytest.raises(ValidationError) as exc:
            schemas.QuestCreate(npc_id=NPC, title="Т", objectives=[], fail_conditions=[record])
        assert "Неизвестный вид условия" in str(exc.value)

    def test_char_sex_never_a_fail_kind_anywhere(self):
        new = {"char_sex", "char_class", "char_race", "has_title"}
        assert not new & set(schemas.FAIL_CONDITION_KINDS)

    def test_kind_lists_agree(self):
        """A kind missing on one side saves but never evaluates (or evaluates but never saves)."""
        assert set(schemas.DIALOGUE_CONDITION_KINDS) == set(qr.DIALOGUE_CONDITION_KINDS)
        assert len(schemas.DIALOGUE_CONDITION_KINDS) == len(set(schemas.DIALOGUE_CONDITION_KINDS))
        assert {"char_sex", "char_class", "char_race", "has_title"} <= set(qr.DIALOGUE_CONDITION_KINDS)
        assert set(qr.DIALOGUE_CONDITION_KINDS) <= set(qr._EVALUATORS)
        assert set(qr.IDENTITY_KINDS) == {"char_sex", "char_class", "char_race"}

    def test_limits_and_sexes_agree(self):
        assert schemas.CHARACTER_SEXES == tuple(qr.SEX_TEXT)
        assert (schemas.CHARACTER_CLASS_IDS_MAX, schemas.CHARACTER_RACE_IDS_MAX,
                schemas.CHARACTER_SUBRACE_IDS_MAX) == (qr.CLASS_IDS_MAX, qr.RACE_IDS_MAX, qr.SUBRACE_IDS_MAX)


# ═══════════════════════════════════════════════════════════════════════════════ existence on save

async def _refused_save(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


class TestReferencesOnSave:

    @pytest.mark.parametrize("record, message", [
        ({"kind": "char_class", "class_ids": [MAGE, GONE]}, "Класс не найден"),
        ({"kind": "char_race", "race_ids": [GONE]}, "Раса не найдена"),
        ({"kind": "char_race", "race_ids": [ELF], "subrace_ids": [GONE]}, "Подраса не найдена"),
        ({"kind": "has_title", "title_id": GONE}, "Титул не найден"),
    ])
    async def test_take_conditions(self, db, record, message):
        code, detail = await _refused_save(create_quest(
            db, None, [obj()], take_conditions=[{"kind": "min_level", "level": 2}, record]))
        assert code == 422
        assert detail == [{"loc": ["body", "take_conditions", 1], "msg": message, "type": "value_error"}]
        await db.rollback()
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0

    async def test_take_conditions_valid_are_stored_canonical(self, db):
        qid = await create_quest(db, None, [obj()], take_conditions=[
            {"kind": "char_sex", "sex": "male"}, {"kind": "char_class", "class_ids": [MAGE, WARRIOR, MAGE]},
            {"kind": "char_race", "subrace_ids": [WOOD_ELF], "not": True}, {"kind": "has_title", "title_id": FORGOTTEN}])
        quest_row = await db.get(crud.Quest, qid)
        assert quest_row.take_conditions == [
            {"kind": "char_sex", "sex": "male", "not": False},
            {"kind": "char_class", "class_ids": [WARRIOR, MAGE], "not": False},
            {"kind": "char_race", "race_ids": [], "subrace_ids": [WOOD_ELF], "not": True},
            {"kind": "has_title", "title_id": FORGOTTEN, "not": False}]

    @pytest.mark.parametrize("record, message", [
        ({"kind": "char_class", "class_ids": [GONE]}, "Класс не найден"),
        ({"kind": "char_race", "subrace_ids": [GONE]}, "Подраса не найдена"),
        ({"kind": "has_title", "title_id": GONE}, "Титул не найден"),
    ])
    async def test_dialogue_options(self, db, record, message):
        code, detail = await _refused_save(create_tree(db, [{"npc_text": "?", "is_root": True, "options": [
            {"text": "Привет"}, {"text": "Я сам", "conditions": [record]}]}]))
        assert code == 422
        assert detail[0]["msg"] == message
        assert detail[0]["loc"][:5] == ["body", "nodes", 0, "options", 1]

    async def test_board_access_over_http(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            bad = await c.post(f"/locations/admin/locations/{LOC_A}/boards", json={
                "name": "Гильдия магов", "access_conditions": [{"kind": "char_class", "class_ids": [GONE]}]})
            assert bad.status_code == 422, bad.text
            assert bad.json()["detail"][0]["msg"] == "Класс не найден"
            ok = await c.put(f"/locations/admin/boards/{BOARD}", json={
                "access_conditions": [{"kind": "char_class", "class_ids": [MAGE, MAGE]},
                                      {"kind": "char_sex", "sex": "female", "not": True}]})
            assert ok.status_code == 200, ok.text
            assert ok.json()["access_conditions"] == [{"kind": "char_class", "class_ids": [MAGE], "not": False},
                                                      {"kind": "char_sex", "sex": "female", "not": True}]


# ═══════════════════════════════════════════════════════════════════════════════ usage

async def _justina_tree(db):
    return await create_tree(db, [{"npc_text": "Мне нужен супруг.", "is_root": True, "options": [
        {"text": "Я сам", "show_locked": True, "next_node_index": 1,
         "conditions": [cond("min_level", level=35), cond("char_sex", sex="male"),
                        cond("char_class", class_ids=[MAGE])]},
        {"text": "Тайный путь", "next_node_index": 1, "conditions": [cond("has_title", title_id=WIDOW_HAND)]},
        {"text": "Не моё дело"},
    ]}, {"npc_text": "Вот как?", "options": [{"text": "Пока"}]}])


class TestDialogue:

    async def test_locked_text_for_a_woman_and_hidden_title_branch(self, db):
        await _justina_tree(db)
        node = await get_dialogue(db, character_id=OTHER_CHAR)
        assert texts(node) == ["Я сам", "Не моё дело"]
        mine = node["options"][0]
        assert mine["locked"] is True
        assert mine["locked_reason"] == "Нужно: уровень 35; пол: мужской; класс: Маг"
        schemas.DialogueNodeResponse(**node)

    async def test_male_mage_35_takes_the_branch(self, db):
        _tree_id, ids, opts = await _justina_tree(db)
        node = await get_dialogue(db)
        assert node["options"][0]["locked_reason"] == "Нужно: уровень 35"
        code, _detail = await refused(choose(db, ids[0], opts["Я сам"]))
        assert code == 403
        await _set(db, level=35)
        node = await get_dialogue(db)
        assert node["options"][0]["locked"] is False
        assert (await choose(db, ids[0], opts["Я сам"]))["npc_text"] == "Вот как?"

    async def test_hidden_title_branch_is_403_until_held(self, db):
        _tree_id, ids, opts = await _justina_tree(db)
        assert (await refused(choose(db, ids[0], opts["Тайный путь"])))[0] == 403
        await _give_title(db, WIDOW_HAND)
        assert "Тайный путь" in texts(await get_dialogue(db))
        assert (await choose(db, ids[0], opts["Тайный путь"]))["npc_text"] == "Вот как?"


def _gate_open():
    return patch.object(crud, "check_action_gate", AsyncMock(return_value=True))


class TestTakeConditions:

    async def test_accept_is_refused_with_the_reason(self, db):
        qid = await create_quest(db, None, [obj()], title="Поиски супруга",
                                 take_conditions=[{"kind": "char_sex", "sex": "male"},
                                                  {"kind": "char_race", "race_ids": [ELF]}])
        with _gate_open():
            code, detail = await refused(crud.accept_quest(db, qid, OTHER_CHAR))
            assert (code, detail) == (403, "Нужно: пол: мужской; раса: Эльф")
            assert (await crud.accept_quest(db, qid, CHAR)).status == "active"

    async def test_negated_title_blocks_the_holder(self, db):
        qid = await create_quest(db, None, [obj()], take_conditions=[
            {"kind": "has_title", "title_id": WIDOW_HAND, "not": True}])
        await _give_title(db, WIDOW_HAND)
        with _gate_open():
            assert await refused(crud.accept_quest(db, qid, CHAR)) == (403, "Нужно: нет титула «Рука Вдовы»")
            assert (await crud.accept_quest(db, qid, OTHER_CHAR)).status == "active"

    async def test_party_member_failing_it_is_skipped_with_the_reason(self, db):
        qid = await _party_quest(db, take_conditions=[{"kind": "char_sex", "sex": "female", "not": True}])
        await _third(db)
        await _set(db, char=THIRD, sex="genderless")
        await _party(db, CHAR, OTHER_CHAR, THIRD)
        result = await _party_accept(db, qid)
        assert set(await _rows(db, qid)) == {CHAR, THIRD}
        assert result["party"]["skipped"] == [
            {"character_id": OTHER_CHAR, "name": "Чужой", "reason": "Нужно: пол не женский"}]

    async def test_party_leader_failing_it_is_refused(self, db):
        qid = await _party_quest(db, take_conditions=[{"kind": "char_class", "class_ids": [WARRIOR]}])
        await _party(db, CHAR, OTHER_CHAR)
        assert await refused(_party_accept(db, qid)) == (403, "Нужно: класс: Воин")
        assert await _rows(db, qid) == {}


class TestBoardAccess:

    async def test_locked_board_and_accept(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "char_sex", "sex": "female"}, {"kind": "has_title", "title_id": 7}]',
                          "b": BOARD})
        await db.commit()
        await _board_quest(db, 1)
        await _gate(db)
        board = next(b for b in (await crud.get_location_boards(db, LOC_A, CHAR))["boards"] if b["id"] == BOARD)
        assert board["locked_reason"] == "Нужно: пол: женский; титул «Рука Вдовы»"
        code, detail = await refused(_board_accept(db, 1, BOARD))
        assert code == 403 and "пол: женский" in detail

    async def test_deleted_reference_keeps_the_board_closed(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": f'[{{"kind": "char_race", "race_ids": [{GONE}], "not": true}}]', "b": BOARD})
        await db.commit()
        board = next(b for b in (await crud.get_location_boards(db, LOC_A, CHAR))["boards"] if b["id"] == BOARD)
        assert board["locked_reason"] == f"Нужно: {BROKEN}"


# ═══════════════════════════════════════════════════════════════════════════════ FEAT-249 leads

async def _lead_quest(db, qid, take_conditions, **cols):
    await quest(db, qid, [], npc_id=NPC, active=False, title=f"Секрет {qid}", take_conditions=take_conditions,
                **cols)


async def _verdicts(db, qids, char=CHAR):
    quests = await quest_leads.load_lead_quests(db, qids)
    return await quest_leads.eligible_quests(db, char, quests, include_early=True)


async def _details(db, qids, char=CHAR):
    quests = await quest_leads.load_lead_quests(db, qids)
    return await quest_leads.gate_details(db, char, quests)


class TestLeads:

    @pytest.mark.parametrize("record", [
        {"kind": "char_sex", "sex": "female"},
        {"kind": "char_sex", "sex": "male", "not": True},
        {"kind": "char_class", "class_ids": [WARRIOR, ROGUE]},
        {"kind": "char_race", "race_ids": [HUMAN]},
        {"kind": "char_race", "subrace_ids": [WOOD_ELF], "not": True},
    ])
    async def test_identity_lock_is_never_a_lead(self, db, record):
        await _lead_quest(db, 1, [record])
        assert await _details(db, [1]) == {1: quest_leads.GateDetail(quest_leads.STATUS_NEVER)}
        assert await _verdicts(db, [1]) == {}
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []
        assert await scalar(db, "SELECT COUNT(*) FROM quest_leads") == 0

    async def test_identity_lock_wins_over_a_level_lock(self, db):
        await _lead_quest(db, 1, [{"kind": "char_sex", "sex": "female"}], min_level=50)
        assert (await _details(db, [1]))[1].status == quest_leads.STATUS_NEVER
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_met_identity_plus_level_lock_is_early_level(self, db):
        await _lead_quest(db, 1, [{"kind": "char_sex", "sex": "male"}], min_level=50)
        assert await _details(db, [1]) == {1: quest_leads.GateDetail(quest_leads.STATUS_EARLY, lt.LOCK_LEVEL)}
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]

    async def test_missing_title_is_an_ordinary_early_lead(self, db):
        await _lead_quest(db, 1, [{"kind": "has_title", "title_id": WIDOW_HAND}])
        assert await _details(db, [1]) == {1: quest_leads.GateDetail(quest_leads.STATUS_EARLY, lt.LOCK_OTHER)}
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = [e for r in journal["regions"] for l in r["locations"] for e in l["entries"]][0]
        assert entry["status"] == "early" and "Секрет" not in entry["text"]

    async def test_met_identity_is_ready_and_gives_the_offer_marker(self, db):
        await _lead_quest(db, 1, [{"kind": "char_class", "class_ids": [MAGE]}])
        assert (await _details(db, [1]))[1].status == quest_leads.STATUS_READY
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": True, "turn_in": None}]

    async def test_known_lead_of_an_identity_locked_quest_has_no_marker(self, db):
        """Q3: an old lead stays in the notebook (re-read as open), but never a «!»."""
        await _lead_quest(db, 1, [{"kind": "char_race", "race_ids": [HUMAN]}])
        now = crud._utcnow()
        await db.execute(text(
            "INSERT INTO quest_leads (character_id, quest_id, npc_id, location_id, source, knowledge, pinned, "
            "created_at, updated_at) VALUES (:c, 1, :n, :l, 'seen', 'knows', 0, :t, :t)"),
            {"c": CHAR, "n": NPC, "l": LOC_A, "t": now})
        await db.commit()
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []
        assert (await quest_leads.journal(db, CHAR, "active"))["counts"]["active"] == 1

    async def test_other_character_sees_it_the_other_way(self, db):
        await _lead_quest(db, 1, [{"kind": "char_sex", "sex": "female"}])
        assert (await _details(db, [1], char=OTHER_CHAR))[1].status == quest_leads.STATUS_READY
        assert (await _details(db, [1], char=CHAR))[1].status == quest_leads.STATUS_NEVER


# ═══════════════════════════════════════════════════════════════════════════════ security over HTTP

_QUEST_BODY = {"npc_id": NPC, "title": "Поиски супруга", "description": "", "objectives": [
    {"description": "Цель", "objective_type": "kill_mob_any", "target_count": 1}],
    "take_conditions": [{"kind": "char_sex", "sex": "male"}]}
_TREE_BODY = {"npc_id": NPC, "title": "Джестина", "nodes": [{"npc_text": "?", "is_root": True, "options": [
    {"text": "Я сам", "conditions": [{"kind": "char_class", "class_ids": [MAGE]}]}]}]}


class TestSecurity:

    @pytest.mark.parametrize("method, path, body", [
        ("POST", "/locations/admin/quests", _QUEST_BODY),
        ("PUT", "/locations/admin/quests/1", {"take_conditions": [{"kind": "char_sex", "sex": "male"}]}),
        ("POST", "/locations/admin/dialogues", _TREE_BODY),
        ("PUT", f"/locations/admin/boards/{BOARD}", {"access_conditions": [{"kind": "char_sex", "sex": "male"}]}),
    ])
    async def test_no_token_is_401(self, db, method, path, body):
        await _world(db)
        async with _api(db) as c:
            assert (await c.request(method, path, json=body)).status_code == 401
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0
        assert await scalar(db, "SELECT COUNT(*) FROM dialogue_trees") == 0
        assert await scalar(db, "SELECT access_conditions FROM quest_boards WHERE id = :b", b=BOARD) is None

    @pytest.mark.parametrize("who", [PLAYER, EDITOR, _who(9, "user", ["locations:update"])])
    async def test_players_and_editors_are_403(self, db, who):
        await _world(db)
        await quest(db, 1, [], active=False)
        async with _api(db, who) as c:
            assert (await c.post("/locations/admin/quests", json=_QUEST_BODY)).status_code == 403
            assert (await c.put("/locations/admin/quests/1", json={
                "take_conditions": [{"kind": "char_sex", "sex": "male"}]})).status_code == 403
            assert (await c.post("/locations/admin/dialogues", json=_TREE_BODY)).status_code == 403
        assert await scalar(db, "SELECT take_conditions FROM quests WHERE id = 1") is None
        assert await scalar(db, "SELECT COUNT(*) FROM dialogue_trees") == 0

    async def test_board_edit_needs_locations_update(self, db):
        await _world(db)
        async with _api(db, PLAYER) as c:
            resp = await c.put(f"/locations/admin/boards/{BOARD}",
                               json={"access_conditions": [{"kind": "char_sex", "sex": "male"}]})
        assert resp.status_code == 403
        assert await scalar(db, "SELECT access_conditions FROM quest_boards WHERE id = :b", b=BOARD) is None

    @pytest.mark.parametrize("record, message", [
        ({"kind": "char_sex", "sex": SQLI}, "Выберите пол"),
        ({"kind": "char_class", "class_ids": [SQLI]}, "Неверный класс"),
        ({"kind": "char_class", "class_ids": "1) OR 1=1 --"}, "Неверный класс"),
        ({"kind": "char_race", "race_ids": ["2 OR 1=1"]}, "Неверная раса"),
        ({"kind": "has_title", "title_id": "7; DROP TABLE titles"}, "Выберите титул"),
        ({"kind": "char_sex' OR '1'='1", "sex": "male"}, "Неизвестный вид условия"),
    ])
    async def test_injection_like_values_are_422_and_not_stored(self, db, record, message):
        await _world(db)
        body = dict(_QUEST_BODY, take_conditions=[record])
        async with _api(db, ADMIN) as c:
            quest_resp = await c.post("/locations/admin/quests", json=body)
            tree_resp = await c.post("/locations/admin/dialogues", json=dict(
                _TREE_BODY, nodes=[{"npc_text": "?", "is_root": True, "options": [
                    {"text": "Я сам", "conditions": [record]}]}]))
            board_resp = await c.put(f"/locations/admin/boards/{BOARD}", json={"access_conditions": [record]})
        for resp in (quest_resp, tree_resp, board_resp):
            assert resp.status_code == 422, resp.text
            assert message in [d["msg"] for d in resp.json()["detail"]]
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0
        assert await scalar(db, "SELECT COUNT(*) FROM dialogue_trees") == 0
        assert await scalar(db, "SELECT access_conditions FROM quest_boards WHERE id = :b", b=BOARD) is None
        assert await scalar(db, "SELECT COUNT(*) FROM titles") == 2
        assert await scalar(db, "SELECT COUNT(*) FROM characters WHERE id = :c", c=CHAR) == 1

    async def test_xss_like_names_come_back_verbatim_as_text(self, db):
        """Names come from character-service tables; the requirement text only quotes them (the frontend
        renders text, never HTML) — and a name is never interpreted as SQL."""
        xss = "<script>alert(1)</script>'; DROP TABLE classes; --"
        await db.execute(text("UPDATE classes SET name = :n WHERE id_class = :c"), {"n": xss, "c": WARRIOR})
        await db.commit()
        assert await _eval(db, cond("char_class", class_ids=[WARRIOR])) == [(f"класс: {xss}", False)]
        assert await scalar(db, "SELECT COUNT(*) FROM classes") == 3
