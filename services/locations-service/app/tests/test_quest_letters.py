"""FEAT-249 stage 3 — letters («письмо-зазывалка», source 3) and after-quest hints (source 4).

Runs on the FEAT-219 real-aiosqlite fixture (`quest219_sqlite`, which carries `quest_leads`, `quest_after_leads`
and `quest_letters_sent`). Covers: the triggers (enter_region on arrival, lazy reach_level, complete_quest),
exactly-once sending (sequential and concurrent claims), eligibility (repeatables / hidden source / held / never
locks get no letter, «рано» does), the SEALED letter (heard lead, no text, the notebook shows only the seal), the
RP opening (`open_in_post`: atomic with the post, idempotent, own letters only, the gendered plate), the
after-quest hints, content validation and security strings.
"""

import asyncio
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import models  # noqa: E402
import quest_leads  # noqa: E402
import quest_leads_text as lt  # noqa: E402
import quest_letters  # noqa: E402
import quest_notify  # noqa: E402
import reputation_read  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, OTHER_CHAR, REGION_A, REGION_B, USER, completed, db, event_loop, prereq,
    quest, scalar,
)

TITLE = "СЕКРЕТНОЕ НАЗВАНИЕ"
LETTER = "Приходи в Заставу. Дело не терпит. — Н."
SQLI = "'; DROP TABLE quest_letters_sent; --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"
WIDOW_HAND = 7


@pytest.fixture(autouse=True)
def _regions(monkeypatch):
    async def _region(_session, location_id):
        return {LOC_A: REGION_A, LOC_B: REGION_B}.get(location_id)
    monkeypatch.setattr(reputation_read, "location_region", _region)


@pytest.fixture(autouse=True)
async def _world(db):
    """The journal reads `characters.npc_role`; `has_title` needs the title tables; posts for the opening."""
    for sql in (
        "ALTER TABLE characters ADD COLUMN npc_role TEXT",
        "ALTER TABLE characters ADD COLUMN id_class INTEGER",
        "ALTER TABLE characters ADD COLUMN id_race INTEGER",
        "ALTER TABLE characters ADD COLUMN id_subrace INTEGER",
        "CREATE TABLE quest_boards (id INTEGER PRIMARY KEY, name TEXT, location_id INTEGER, "
        "is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE titles (id_title INTEGER PRIMARY KEY, name TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1)",
        "CREATE TABLE character_titles (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER NOT NULL, "
        "title_id INTEGER NOT NULL, is_equipped INTEGER NOT NULL DEFAULT 0)",
        f"INSERT INTO titles VALUES ({WIDOW_HAND}, 'Рука Вдовы', 1)",
    ):
        await db.execute(text(sql))
    await db.run_sync(lambda s: models.Post.__table__.create(s.connection()))
    await db.commit()
    yield


async def _letter_quest(db, qid, trigger, *, npc=NPC, letter=LETTER, **cols):
    cols.setdefault("title", f"{TITLE} {qid}")
    await quest(db, qid, [], npc_id=npc, active=False, lead_letter=letter, lead_letter_trigger=trigger, **cols)


async def _sent(db, char=CHAR):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT quest_id, seal_name, opened_at IS NULL FROM quest_letters_sent WHERE character_id = :c "
        "ORDER BY quest_id"), {"c": char})).fetchall()]


async def _leads(db, char=CHAR):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT quest_id, source, knowledge, source_quest_id FROM quest_leads WHERE character_id = :c "
        "ORDER BY quest_id"), {"c": char})).fetchall()]


async def _level(db, level, char=CHAR):
    await db.execute(text("UPDATE characters SET level = :l WHERE id = :c"), {"l": level, "c": char})
    await db.commit()


async def _post(db, char=CHAR, opener=None):
    post = await crud.create_post(db, schemas.PostCreate(character_id=char, location_id=LOC_A, content="ж" * 400),
                                  before_commit=opener)
    return post


def _entries(journal):
    return [e for r in journal["regions"] for l in r["locations"] for e in l["entries"]]


REACH_5 = {"kind": "reach_level", "level": 5}


# ═══════════════════════════════════════════════════════════════════════════════ triggers

class TestTriggers:

    def test_trigger_fired_is_pure(self):
        f = quest_letters.trigger_fired
        assert f({"kind": "reach_level", "level": 5}, level=5, regions=(), completed=())
        assert not f({"kind": "reach_level", "level": 6}, level=5, regions=(), completed=())
        assert f({"kind": "enter_region", "region_id": 3}, level=1, regions=[3], completed=())
        assert not f({"kind": "enter_region", "region_id": 3}, level=1, regions=[4], completed=())
        assert f({"kind": "complete_quest", "quest_id": 9}, level=1, regions=(), completed={9})
        assert not f({"kind": "complete_quest", "quest_id": 9}, level=1, regions=(), completed=set())
        assert not f(None, level=99, regions=[1], completed=[1])
        assert not f({"kind": "boom"}, level=99, regions=[1], completed=[1])

    def test_parse_trigger_tolerates_text_and_garbage(self):
        assert quest_letters.parse_trigger('{"kind": "reach_level", "level": 3}') == {"kind": "reach_level", "level": 3}
        assert quest_letters.parse_trigger("not json") is None
        assert quest_letters.parse_trigger({"kind": "reach_level"}) is None
        # FEAT-255: the optional level of enter_region is kept; other foreign fields are dropped
        assert quest_letters.parse_trigger({"kind": "enter_region", "region_id": 2, "level": 9, "quest_id": 4}) == {
            "kind": "enter_region", "region_id": 2, "level": 9}
        assert quest_letters.parse_trigger({"kind": "reach_level", "level": 9, "region_id": 2}) == {
            "kind": "reach_level", "level": 9}

    async def test_reach_level_is_lazy_and_sent_once(self, db):
        await _letter_quest(db, 1, {"kind": "reach_level", "level": 20})
        assert await quest_letters.on_journal_open(db, CHAR) == []      # level 10 < 20
        await _level(db, 20)
        messages = await quest_letters.on_journal_open(db, CHAR)
        assert [(m["quest_id"], m["kind"], m["message"]) for m in messages] == [
            (1, "letter", "Вам письмо от Наставник")]
        assert messages[0]["user_id"] == USER
        assert await _sent(db) == [(1, "Наставник", 1)]
        assert await _leads(db) == [(1, "letter", "heard", None)]       # sealed: heard, no «!»
        assert await quest_letters.on_journal_open(db, CHAR) == []      # exactly once
        assert await scalar(db, "SELECT COUNT(*) FROM quest_letters_sent") == 1

    async def test_enter_region_on_arrival(self, db):
        await _letter_quest(db, 1, {"kind": "enter_region", "region_id": REGION_B})
        assert await quest_letters.on_journal_open(db, CHAR) == []      # CHAR stands in region A
        messages = await quest_letters.on_arrivals(db, [(CHAR, LOC_B)])
        assert [m["quest_id"] for m in messages] == [1]
        assert await quest_letters.on_arrivals(db, [(CHAR, LOC_B)]) == []

    async def test_enter_region_counts_the_current_region_lazily(self, db):
        await _letter_quest(db, 1, {"kind": "enter_region", "region_id": REGION_A})
        assert [m["quest_id"] for m in await quest_letters.on_journal_open(db, CHAR)] == [1]

    async def test_complete_quest_after_the_turn_in(self, db):
        await quest(db, 50, [], npc_id=NPC_B, active=False)
        await _letter_quest(db, 1, {"kind": "complete_quest", "quest_id": 50})
        assert await quest_letters.after_completion(db, CHAR, 50) == []
        await completed(db, 5000, 50)
        messages = await quest_letters.after_completion(db, CHAR, 50)
        assert [m["quest_id"] for m in messages] == [1]

    @pytest.mark.real_quest_notify
    async def test_notify_unlocks_publishes_the_letter(self, db):
        await quest(db, 50, [], npc_id=NPC_B, active=False)
        await _letter_quest(db, 1, {"kind": "complete_quest", "quest_id": 50})
        await completed(db, 5000, 50)
        published = AsyncMock()
        with patch.object(quest_notify, "async_session", lambda: _Ctx(db)), \
                patch.object(quest_notify, "build_unlock_messages", AsyncMock(return_value=[])), \
                patch.object(quest_notify, "_publish", published):
            await quest_notify.notify_unlocks(CHAR, 50)
        assert [c.args[1] for c in published.await_args_list] == ["Вам письмо от Наставник"]
        assert published.await_args_list[0].args[4] == "letter"

    async def test_board_letter_seal_is_the_customer(self, db):
        await db.execute(text(f"INSERT INTO quest_boards VALUES (3, 'Доска', {LOC_A}, 1)"))
        await db.commit()
        await _letter_quest(db, 1, REACH_5, npc=None, source_type="board", board_id=3, customer_text="Гильдия")
        with patch.object(quest_leads, "eligible_quests",
                          AsyncMock(return_value={1: quest_leads.LeadVerdict(True, False)})):
            messages = await quest_letters.on_journal_open(db, CHAR)
        assert [m["message"] for m in messages] == ["Вам письмо от Гильдия"]


class _Ctx:
    """`async with async_session()` stand-in that hands out the test session (never closes it)."""

    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *exc):
        return False


# ═══════════════════════════════════════════════════════════════════════════════ exactly once

class TestExactlyOnce:

    async def test_concurrent_checks_send_one_letter(self, db):
        await _letter_quest(db, 1, REACH_5)
        Session = db.info["sessionmaker"]
        async with Session() as s1, Session() as s2:
            results = await asyncio.gather(quest_letters.send_due_letters(s1, CHAR),
                                           quest_letters.send_due_letters(s2, CHAR), return_exceptions=True)
        sent = [m for r in results if isinstance(r, list) for m in r]
        assert len(sent) == 1
        assert await scalar(db, "SELECT COUNT(*) FROM quest_letters_sent") == 1

    async def test_a_lost_claim_writes_nothing(self, db):
        await _letter_quest(db, 1, REACH_5)
        await db.execute(text("INSERT INTO quest_letters_sent (character_id, quest_id, seal_name, sent_at) "
                              "VALUES (:c, 1, 'x', :t)"), {"c": CHAR, "t": crud._utcnow()})
        await db.commit()
        # the candidate query already skips it; force the race: the claim itself must refuse
        with patch.object(quest_letters, "due_letters", AsyncMock(return_value=[1])):
            assert await quest_letters.send_due_letters(db, CHAR) == []
        assert await _leads(db) == []

    async def test_each_character_gets_their_own(self, db):
        await _letter_quest(db, 1, REACH_5)
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 1
        assert len(await quest_letters.on_journal_open(db, OTHER_CHAR)) == 1

    async def test_npc_characters_get_nothing(self, db):
        await _letter_quest(db, 1, REACH_5)
        assert await quest_letters.on_journal_open(db, NPC) == []

    async def test_a_failure_is_swallowed(self, db):
        await _letter_quest(db, 1, REACH_5)
        with patch.object(quest_letters, "due_letters", AsyncMock(side_effect=RuntimeError("db down"))):
            assert await quest_letters.on_journal_open(db, CHAR) == []


# ═══════════════════════════════════════════════════════════════════════════════ eligibility

class TestEligibility:

    @pytest.mark.parametrize("cols", [
        {"quest_type": "daily"}, {"quest_type": "repeatable"}, {"hide_source_hint": True}, {"is_active": False},
    ])
    async def test_no_letter(self, db, cols):
        await _letter_quest(db, 1, REACH_5, **cols)
        assert await quest_letters.on_journal_open(db, CHAR) == []
        assert await _sent(db) == []

    async def test_held_quest_gets_no_letter(self, db):
        await quest(db, 1, [], npc_id=NPC, active=True, lead_letter=LETTER, lead_letter_trigger=REACH_5)
        assert await quest_letters.on_journal_open(db, CHAR) == []

    @pytest.mark.parametrize("record", [{"kind": "char_sex", "sex": "female"},
                                        {"kind": "char_sex", "sex": "genderless", "not": True}])
    async def test_identity_lock_never_gets_a_letter(self, db, record):
        await _letter_quest(db, 1, REACH_5, take_conditions=[record])
        assert await quest_letters.on_journal_open(db, CHAR) == []
        assert await _sent(db) == []   # not claimed either

    async def test_early_level_lock_still_gets_a_letter(self, db):
        await _letter_quest(db, 1, REACH_5, min_level=50)
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 1

    async def test_missing_title_is_early_and_gets_a_letter(self, db):
        await _letter_quest(db, 1, REACH_5, take_conditions=[{"kind": "has_title", "title_id": WIDOW_HAND}])
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 1

    async def test_chain_only_lock_gets_no_letter(self, db):
        await quest(db, 40, [], npc_id=NPC_B, active=False)
        await _letter_quest(db, 1, REACH_5)
        await prereq(db, 1, 40)
        assert await quest_letters.on_journal_open(db, CHAR) == []

    async def test_ineligible_now_may_go_out_later(self, db):
        await _letter_quest(db, 1, REACH_5, take_conditions=[{"kind": "char_sex", "sex": "female"}])
        assert await quest_letters.on_journal_open(db, CHAR) == []
        await db.execute(text("UPDATE quests SET take_conditions = NULL WHERE id = 1"))
        await db.commit()
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 1

    async def test_never_eligible_letters_do_not_block_the_cap(self, db):
        """More never-eligible fired letters than the per-check cap must not starve the eligible ones."""
        locked = quest_letters.LETTER_EVAL_MAX + 5
        for qid in range(1, locked + 1):
            await _letter_quest(db, qid, REACH_5, take_conditions=[{"kind": "char_sex", "sex": "female"}])
        await _letter_quest(db, 900, REACH_5)
        await _letter_quest(db, 901, REACH_5)
        sent = await quest_letters.on_journal_open(db, CHAR)
        assert sorted(m["quest_id"] for m in sent) == [900, 901]
        assert [r[0] for r in await _sent(db)] == [900, 901]

    async def test_at_most_the_cap_per_check_the_rest_next_time(self, db):
        total = quest_letters.LETTER_EVAL_MAX + 3
        for qid in range(1, total + 1):
            await _letter_quest(db, qid, REACH_5)
        assert len(await quest_letters.on_journal_open(db, CHAR)) == quest_letters.LETTER_EVAL_MAX
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 3
        assert len(await _sent(db)) == total


# ═══════════════════════════════════════════════════════════════════════════════ sealed + opening

class TestSealedAndOpening:

    async def _sent_letter(self, db, **cols):
        await _letter_quest(db, 1, REACH_5, lead_hint="Наставник ищет помощника для ночного дозора", **cols)
        assert len(await quest_letters.on_journal_open(db, CHAR)) == 1

    async def test_sealed_letter_has_no_text_and_no_marker(self, db):
        await self._sent_letter(db)
        view = await quest_letters.letter_view(db, CHAR, 1)
        assert view["sealed"] is True and view["text"] is None and view["seal_name"] == "Наставник"
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []      # heard -> no «!»
        entry = _entries(await quest_leads.journal(db, CHAR, "active"))[0]
        assert entry["text"] == "Запечатанное письмо от Наставник"
        assert entry["letter"] == {"sealed": True, "seal_name": "Наставник"}
        assert entry["gist"] is None and entry["npc_id"] is None and entry["status_note"] is None
        journal = await quest_leads.journal(db, CHAR, "active")
        assert journal["regions"][0]["region_name"] == quest_leads.SEALED_REGION_NAME
        assert TITLE not in str(journal) and "Застава" not in str(journal)

    async def test_letters_list_never_has_the_text(self, db):
        await self._sent_letter(db)
        letters = await quest_letters.letters_of(db, CHAR)
        assert [(l["quest_id"], l["sealed"], l["seal_name"]) for l in letters] == [(1, True, "Наставник")]
        assert LETTER not in str(letters)

    async def test_open_in_a_post(self, db):
        await self._sent_letter(db)
        assert await quest_letters.check_sealed(db, CHAR, 1) == 1
        post = await _post(db, opener=quest_letters.opener(CHAR, 1))
        row = (await db.execute(text("SELECT opened_post_id, opened_at FROM quest_letters_sent WHERE quest_id = 1")
                                )).first()
        assert row[0] == post.id and row[1] is not None
        assert await _leads(db) == [(1, "letter", "knows", None)]
        view = await quest_letters.letter_view(db, CHAR, 1)
        assert view["sealed"] is False and view["text"] == LETTER
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": True, "turn_in": None}]
        entry = _entries(await quest_leads.journal(db, CHAR, "active"))[0]
        assert entry["letter"] == {"sealed": False, "seal_name": "Наставник"}
        assert entry["text"] != "Запечатанное письмо от Наставник" and "Наставник" in entry["text"]
        assert entry["gist"] == "Наставник ищет помощника для ночного дозора"
        assert TITLE not in str(entry)
        # the unread note says the letter was read, not «seen with my own eyes» (reviewer fix)
        letter_notes = {n for v in lt.CHANGE_NOTES[lt.CHANGE_NOTE_LETTER] for n in v.values()}
        assert entry["change_kind"] == "knows" and entry["change_note"] in letter_notes

    @pytest.mark.parametrize("sex, verb", [("female", "вскрыла"), ("male", "вскрыл"), ("genderless", "вскрыл(а)")])
    async def test_plate_is_gendered_and_never_the_text(self, db, sex, verb):
        await db.execute(text("UPDATE characters SET sex = :s WHERE id = :c"), {"s": sex, "c": CHAR})
        await db.commit()
        await self._sent_letter(db)
        post = await _post(db, opener=quest_letters.opener(CHAR, 1))
        marks = await quest_letters.letter_marks_for_posts(db, [post.id, 999])
        assert marks == {post.id: [{"seal_name": "Наставник", "text": f"{verb} письмо с печатью «Наставник»"}]}
        assert LETTER not in str(marks)

    async def test_open_twice_is_refused_and_the_second_post_is_rolled_back(self, db):
        await self._sent_letter(db)
        await _post(db, opener=quest_letters.opener(CHAR, 1))
        with pytest.raises(HTTPException) as err:
            await quest_letters.check_sealed(db, CHAR, 1)
        assert err.value.status_code == 409 and err.value.detail == "Это письмо уже вскрыто"
        before = await scalar(db, "SELECT COUNT(*) FROM posts")
        with pytest.raises(HTTPException) as err:   # a concurrent opener that passed the check
            await _post(db, opener=quest_letters.opener(CHAR, 1))
        assert err.value.status_code == 409
        await db.rollback()
        assert await scalar(db, "SELECT COUNT(*) FROM posts") == before

    async def test_only_own_letters(self, db):
        await self._sent_letter(db)
        with pytest.raises(HTTPException) as err:
            await quest_letters.check_sealed(db, OTHER_CHAR, 1)
        assert err.value.status_code == 400 and err.value.detail == "Запечатанное письмо не найдено"
        with pytest.raises(HTTPException) as err:
            await quest_letters.letter_view(db, OTHER_CHAR, 1)
        assert err.value.status_code == 404
        with pytest.raises(HTTPException):
            await _post(db, char=OTHER_CHAR, opener=quest_letters.opener(OTHER_CHAR, 1))
        await db.rollback()

    async def test_no_action_is_no_check(self, db):
        assert await quest_letters.check_sealed(db, CHAR, None) is None
        assert quest_letters.opener(CHAR, None) is None

    async def test_post_cost_constant(self):
        assert quest_letters.LETTER_OPEN_SYMBOL_COST == 300


# ═══════════════════════════════════════════════════════════════════════════════ after-quest hints

class TestAfterQuest:

    async def _setup(self, db):
        await quest(db, 10, [], npc_id=NPC_B, active=False)                       # the completed quest
        await quest(db, 11, [], npc_id=NPC, active=False, title=TITLE)            # ready
        await quest(db, 12, [], npc_id=NPC, active=False, min_level=50)           # «рано»
        await quest(db, 13, [], npc_id=NPC, active=False,
                    take_conditions=[{"kind": "char_sex", "sex": "female"}])      # never
        await quest(db, 14, [], npc_id=NPC, active=False, quest_type="daily")     # repeatable
        await quest(db, 15, [], npc_id=NPC, active=False)
        await quest(db, 16, [], npc_id=NPC, active=False)                         # chain-only: needs 15
        await prereq(db, 16, 15)
        await quest_letters.set_after_leads(db, 10, [11, 12, 13, 14, 16])
        await db.commit()

    async def test_hints_after_the_turn_in(self, db):
        await self._setup(db)
        assert await quest_letters.record_after_quest(db, CHAR, 10) == 2
        await db.commit()
        assert await _leads(db) == [(11, "after_quest", "knows", 10), (12, "after_quest", "knows", 10)]
        statuses = {e["quest_id"]: (e["status"], e["source"]) for e in _entries(await quest_leads.journal(db, CHAR, "active"))}
        assert statuses == {11: ("ready", "after_quest"), 12: ("early", "after_quest")}
        assert TITLE not in str(await quest_leads.journal(db, CHAR, "active"))

    async def test_idempotent_and_never_downgrades(self, db):
        await self._setup(db)
        await quest_letters.record_after_quest(db, CHAR, 10)
        await db.commit()
        assert await quest_letters.record_after_quest(db, CHAR, 10) == 0

    async def test_upgrades_a_rumour(self, db):
        await self._setup(db)
        await quest_leads.upsert_leads(db, CHAR, [{"quest_id": 11, "npc_id": NPC, "location_id": LOC_A,
                                                    "source": "rumour", "knowledge": "heard"}])
        await db.commit()
        await quest_letters.record_after_quest(db, CHAR, 10)
        await db.commit()
        assert (await _leads(db))[0] == (11, "after_quest", "knows", 10)

    async def test_no_list_no_work(self, db):
        await quest(db, 10, [], npc_id=NPC_B, active=False)
        assert await quest_letters.record_after_quest(db, CHAR, 10) == 0

    async def test_after_completion_swallows_errors(self, db):
        await self._setup(db)
        with patch.object(quest_letters, "record_after_quest", AsyncMock(side_effect=RuntimeError("x"))):
            assert await quest_letters.after_completion(db, CHAR, 10) == []

    async def test_deleting_a_quest_cascades(self, db):
        await self._setup(db)
        await db.execute(text("PRAGMA foreign_keys = ON"))
        await db.execute(text("DELETE FROM quests WHERE id = 11"))
        await db.commit()
        assert (await quest_letters.after_lead_ids(db, [10]))[10] == [12, 13, 14, 16]


# ═══════════════════════════════════════════════════════════════════════════════ content validation

def _validate(db, quest_id=1, **kw):
    params = dict(source_type="npc", quest_type="standard", hide_source_hint=False, lead_letter=LETTER,
                  trigger=REACH_5)
    params.update(kw)
    return quest_letters.validate_lead_content(db, quest_id, **params)


class TestValidation:

    async def test_valid(self, db):
        await _validate(db)
        await _validate(db, lead_letter=None, trigger=None)

    @pytest.mark.parametrize("kw, message", [
        ({"lead_letter": None}, "Укажите текст письма-зазывалки или уберите условие отправки"),
        ({"trigger": None}, "Выберите, когда отправить письмо-зазывалку"),
        ({"quest_type": "daily"}, quest_letters.MSG_LETTER_WRONG_QUEST),
        ({"source_type": "place"}, quest_letters.MSG_LETTER_WRONG_QUEST),
        ({"source_type": "item"}, quest_letters.MSG_LETTER_WRONG_QUEST),
        ({"hide_source_hint": True}, quest_letters.MSG_LETTER_WRONG_QUEST),
        ({"trigger": {"kind": "enter_region", "region_id": 999}}, "Условие письма: край не найден"),
        ({"trigger": {"kind": "complete_quest", "quest_id": 1}}, "Условие письма: нельзя ждать сдачи этого же задания"),
        ({"trigger": {"kind": "complete_quest", "quest_id": 999}}, "Условие письма: задание не найдено"),
    ])
    async def test_letter_errors(self, db, kw, message):
        with pytest.raises(HTTPException) as err:
            await _validate(db, **kw)
        assert err.value.status_code == 422 and err.value.detail == message

    async def test_after_lead_errors(self, db):
        await quest(db, 2, [], npc_id=NPC, active=False)
        await quest(db, 3, [], npc_id=NPC, active=False, quest_type="weekly")
        await _validate(db, after_ids=[2])
        for ids, needle in (([1], "само на себя"), ([2, 777], "777"), ([3], "3")):
            with pytest.raises(HTTPException) as err:
                await _validate(db, after_ids=ids)
            assert err.value.status_code == 422 and needle in err.value.detail

    def test_trigger_schema(self):
        assert schemas.LeadLetterTrigger(kind="reach_level", level=5, region_id=3).dict() == {
            "kind": "reach_level", "region_id": None, "level": 5, "quest_id": None}
        # FEAT-255: enter_region keeps its optional level, still drops the foreign quest_id
        assert schemas.LeadLetterTrigger(kind="enter_region", region_id=3, level=7, quest_id=2).dict() == {
            "kind": "enter_region", "region_id": 3, "level": 7, "quest_id": None}
        assert schemas.LeadLetterTrigger(kind="enter_region", region_id=3).dict()["level"] is None
        for bad in ({"kind": "boom"}, {"kind": "reach_level"}, {"kind": "reach_level", "level": 0},
                    {"kind": "enter_region", "region_id": SQLI}, {"kind": XSS, "level": 1}):
            with pytest.raises(ValidationError):
                schemas.LeadLetterTrigger(**bad)

    def test_content_schemas(self):
        item = schemas.QuestLeadContentItem(quest_id=1, lead_hint="  ", lead_letter=" текст ")
        assert item.lead_hint is None and item.lead_letter == "текст"
        with pytest.raises(ValidationError):
            schemas.QuestLeadContentItem(quest_id=1, lead_hint="x" * (schemas.LEAD_HINT_MAX + 1))
        with pytest.raises(ValidationError):
            schemas.QuestLeadContentItem(quest_id=1, after_lead_quest_ids=list(range(1, 12)))
        with pytest.raises(ValidationError):
            schemas.QuestLeadContentBulk(items=[{"quest_id": 1}, {"quest_id": 1}])
        with pytest.raises(ValidationError):
            schemas.QuestLeadContentBulk(items=[])

    async def test_security_strings_are_stored_verbatim_and_the_gist_is_clean(self, db):
        await _letter_quest(db, 1, REACH_5, letter=SQLI, lead_hint=XSS + " Помоги с дозором на заставе")
        await quest_letters.on_journal_open(db, CHAR)
        await _post(db, opener=quest_letters.opener(CHAR, 1))
        assert (await quest_letters.letter_view(db, CHAR, 1))["text"] == SQLI
        assert await scalar(db, "SELECT COUNT(*) FROM quest_letters_sent") == 1   # the table is still there
        entry = _entries(await quest_leads.journal(db, CHAR, "active"))[0]
        assert "<script" not in (entry["gist"] or "") and "onerror" not in (entry["gist"] or "")

    async def test_apply_lead_content_and_bulk(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        await quest(db, 2, [], npc_id=NPC, active=False)
        result = await quest_letters.bulk_apply(db, [
            {"quest_id": 1, "lead_hint": "Намёк", "lead_letter": LETTER, "lead_letter_trigger": REACH_5,
             "after_lead_quest_ids": [2]},
            {"quest_id": 2, "lead_hint": "Второй"}])
        assert result == {"updated": 2, "quest_ids": [1, 2]}
        row = (await db.execute(text("SELECT lead_hint, lead_letter, lead_letter_trigger FROM quests WHERE id = 1"))).first()
        assert row[0] == "Намёк" and row[1] == LETTER and quest_letters.parse_trigger(row[2]) == REACH_5
        assert (await quest_letters.after_lead_ids(db, [1]))[1] == [2]
        # absent = unchanged; null clears; [] clears the list
        await quest_letters.bulk_apply(db, [{"quest_id": 1, "lead_hint": None, "after_lead_quest_ids": []}])
        row = (await db.execute(text("SELECT lead_hint, lead_letter FROM quests WHERE id = 1"))).first()
        assert row[0] is None and row[1] == LETTER
        assert await quest_letters.after_lead_ids(db, [1]) == {}

    async def test_bulk_is_all_or_nothing(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        await quest(db, 2, [], npc_id=NPC, active=False, quest_type="daily")
        with pytest.raises(HTTPException) as err:
            await quest_letters.bulk_apply(db, [
                {"quest_id": 1, "lead_hint": "Намёк"},
                {"quest_id": 2, "lead_letter": LETTER, "lead_letter_trigger": REACH_5}])
        assert err.value.status_code == 422 and err.value.detail.startswith("Задание #2:")
        await db.rollback()
        assert await scalar(db, "SELECT lead_hint FROM quests WHERE id = 1") is None
        with pytest.raises(HTTPException) as err:
            await quest_letters.bulk_apply(db, [{"quest_id": 404, "lead_hint": "x"}])
        assert err.value.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════════ FEAT-255: region + level

REGION_B_FROM_20 = {"kind": "enter_region", "region_id": REGION_B, "level": 20}
REGION_A_FROM_20 = {"kind": "enter_region", "region_id": REGION_A, "level": 20}


async def _move(db, location_id, char=CHAR):
    await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"),
                     {"l": location_id, "c": char})
    await db.commit()


class TestRegionLevelTrigger:

    def test_trigger_fired_needs_both(self):
        f = quest_letters.trigger_fired
        t = {"kind": "enter_region", "region_id": 3, "level": 10}
        assert f(t, level=10, regions=[3], completed=())
        assert f(t, level=11, regions=[3], completed=())
        assert not f(t, level=9, regions=[3], completed=())        # in the region, too low
        assert not f(t, level=99, regions=[4], completed=())       # high enough, elsewhere
        assert not f(t, level=None, regions=[3], completed=())
        # the old format (no level) = any level
        assert f({"kind": "enter_region", "region_id": 3}, level=1, regions=[3], completed=())

    async def test_arrival_too_low_then_arrival_high_enough(self, db):
        await _letter_quest(db, 1, REGION_B_FROM_20)
        await _move(db, LOC_B)
        assert await quest_letters.on_arrivals(db, [(CHAR, LOC_B)]) == []       # level 10 < 20
        assert await _sent(db) == []
        await _level(db, 20)
        assert [m["quest_id"] for m in await quest_letters.on_arrivals(db, [(CHAR, LOC_B)])] == [1]
        assert await quest_letters.on_arrivals(db, [(CHAR, LOC_B)]) == []       # exactly once

    async def test_high_level_elsewhere_gets_nothing(self, db):
        """The reason for FEAT-255: a high level alone never fires a region letter."""
        await _letter_quest(db, 1, REGION_B_FROM_20)
        await _level(db, 50)
        assert await quest_letters.on_journal_open(db, CHAR) == []              # CHAR stands in region A
        assert await quest_letters.after_completion(db, CHAR, 999) == []
        assert await _sent(db) == []

    async def test_level_gained_in_the_region_fires_on_journal_open(self, db):
        await _letter_quest(db, 1, REGION_A_FROM_20)
        assert await quest_letters.on_journal_open(db, CHAR) == []              # in region A, level 10
        await _level(db, 20)
        messages = await quest_letters.on_journal_open(db, CHAR)
        assert [(m["quest_id"], m["kind"]) for m in messages] == [(1, "letter")]
        assert await _leads(db) == [(1, "letter", "heard", None)]
        assert await quest_letters.on_journal_open(db, CHAR) == []

    async def test_level_gained_in_the_region_fires_after_a_turn_in(self, db):
        await quest(db, 50, [], npc_id=NPC_B, active=False)
        await _letter_quest(db, 1, REGION_A_FROM_20)
        await completed(db, 5000, 50)
        assert await quest_letters.after_completion(db, CHAR, 50) == []
        await _level(db, 21)                                                    # the turn-in levelled them up
        assert [m["quest_id"] for m in await quest_letters.after_completion(db, CHAR, 50)] == [1]

    async def test_the_region_is_the_current_one(self, db):
        """Levelled up after leaving: the lazy check uses where the character stands NOW."""
        await _letter_quest(db, 1, REGION_A_FROM_20)
        await _move(db, LOC_B)
        await _level(db, 20)
        assert await quest_letters.on_journal_open(db, CHAR) == []              # now in region B
        await _move(db, LOC_A)
        assert [m["quest_id"] for m in await quest_letters.on_journal_open(db, CHAR)] == [1]

    async def test_old_format_still_fires_at_any_level(self, db):
        await _letter_quest(db, 1, {"kind": "enter_region", "region_id": REGION_A})
        await _level(db, 1)
        assert [m["quest_id"] for m in await quest_letters.on_journal_open(db, CHAR)] == [1]

    async def test_stored_garbage_level_is_ignored_not_fatal(self, db):
        await _letter_quest(db, 1, {"kind": "enter_region", "region_id": REGION_A, "level": "abc"})
        assert quest_letters.parse_trigger({"kind": "enter_region", "region_id": 1, "level": 0}) == {
            "kind": "enter_region", "region_id": 1}
        assert [m["quest_id"] for m in await quest_letters.on_journal_open(db, CHAR)] == [1]

    @pytest.mark.parametrize("level", [0, -1, 1001, "abc", 2.5, True, [3]])
    def test_schema_rejects_a_bad_level_in_russian(self, level):
        with pytest.raises(ValidationError) as err:
            schemas.LeadLetterTrigger(kind="enter_region", region_id=1, level=level)
        assert schemas.MSG_LEAD_TRIGGER_LEVEL in str(err.value)

    def test_schema_accepts_the_bounds(self):
        for level in (1, schemas.LEAD_TRIGGER_LEVEL_MAX, "7"):
            assert schemas.LeadLetterTrigger(kind="enter_region", region_id=1, level=level).level == int(level)
        with pytest.raises(ValidationError) as err:
            schemas.LeadLetterTrigger(kind="reach_level", level=0)
        assert schemas.MSG_LEAD_TRIGGER_LEVEL in str(err.value)

    async def test_bulk_apply_stores_the_level(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        await quest_letters.bulk_apply(db, [{"quest_id": 1, "lead_letter": LETTER,
                                             "lead_letter_trigger": REGION_B_FROM_20}])
        raw = await scalar(db, "SELECT lead_letter_trigger FROM quests WHERE id = 1")
        assert quest_letters.parse_trigger(raw) == REGION_B_FROM_20


class TestTexts:

    def test_sealed_text_and_plate(self):
        assert lt.sealed_letter_text("Барон") == "Запечатанное письмо от Барон"
        assert lt.sealed_letter_text(None) == "Запечатанное письмо от неизвестного отправителя"
        assert lt.letter_opened_plate("Барон", "female") == "вскрыла письмо с печатью «Барон»"

    @pytest.mark.parametrize("source, kind, key", [
        ("letter", "npc", "letter_npc"), ("letter", "board", "letter_board"),
        ("after_quest", "npc", "after_npc"), ("after_quest", "board", "after_board")])
    def test_pools_are_used(self, source, kind, key):
        texts = {lt.lead_text(source=source, status="ready", kind=kind, character_sex="female", npc_name="Барон",
                              location_name="Порт", board_name="Объявления", character_id=c, quest_id=c)
                 for c in range(200)}
        pool = {v["female"].format(npc="Барон", loc="Порт", pron="этого жителя", board="доска «Объявления»")
                for v in lt.ALL_POOLS[key]}
        assert texts == pool
        early = lt.lead_text(source=source, status="early", kind=kind, character_sex="male", npc_name="Барон",
                             location_name="Порт", lock_kind="reputation", character_id=1, quest_id=1)
        assert early and "{" not in early
