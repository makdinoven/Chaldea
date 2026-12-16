"""FEAT-245 — «Где взять: …» next to an unmet «задание «X»» requirement.

Real aiosqlite (the FEAT-219 fixture + the `quest_boards` table): the hint for an NPC / board / place source,
every «no hint» rule (admin «Скрыть, где берут», faction quest, inactive, closed world quest, hidden find,
item / personal / board-less source, dead / unplaced NPC, inactive / faction board), met and negated lines,
dialogue-text lines, the NPC quest board output (key present / absent, nothing leaks) and the one-query batch.
"""

import os
import sys
from datetime import datetime

import pytest
import pytest_asyncio
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import models  # noqa: E402
import quest_requirements as qr  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (event_loop is a fixture)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, _now_hook, build_schema, completed, event_loop,
    prereq, quest,
)

BOARD, BOARD_OFF, BOARD_FACTION = 70, 71, 72
TARGET = 1  # the quest that requires the others
HINT_NPC_B = "Где взять: Перекрёсток — Хранитель тропы"


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'q245.db'}", poolclass=NullPool)
    _now_hook(engine)
    await build_schema(engine)
    async with engine.begin() as conn:
        await conn.run_sync(models.QuestBoard.__table__.create)
        await conn.execute(text(
            "INSERT INTO quest_boards (id, location_id, name, is_active, faction_id, sort_order) VALUES "
            "(:b, :la, 'Доска объявлений', 1, NULL, 0), (:off, :la, 'Старая доска', 0, NULL, 0), "
            "(:f, :la, 'Доска Ордена', 1, 7, 0)"),
            {"b": BOARD, "off": BOARD_OFF, "f": BOARD_FACTION, "la": LOC_A})
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


def _req(quest_id, **params):
    return qr.Requirement(qr.REQ_QUEST_COMPLETED, {"quest_id": quest_id, **params})


async def _eval(db, *requirements, dialogue=False):
    return await qr.evaluate(qr.RequirementContext(db, CHAR), list(requirements), dialogue=dialogue)


async def _hint(db, **cols):
    """The hint of one required quest (id 2) created with `cols`."""
    await quest(db, 2, active=False, title="Знак Скитальца", **cols)
    results = await _eval(db, _req(2))
    assert results[0].met is False
    return results[0].source_hint


# ════════════════════════════════════════════════════════════════════════════════════ sources

class TestSources:

    async def test_npc_source_names_location_and_npc(self, db):
        assert await _hint(db, npc_id=NPC_B) == HINT_NPC_B

    async def test_board_source_names_location_and_board(self, db):
        assert await _hint(db, npc_id=None, source_type="board", board_id=BOARD) == \
            "Где взять: Застава — доска «Доска объявлений»"

    async def test_visible_find_names_its_location(self, db):
        assert await _hint(db, npc_id=None, source_type="place", place_location_id=LOC_B,
                           discovery_hidden_until_met=False) == "Где взять: Перекрёсток"

    async def test_text_and_dict_shape(self, db):
        await quest(db, 2, active=False, title="Знак Скитальца", npc_id=NPC_B)
        result = (await _eval(db, _req(2)))[0]
        assert result.text == "задание «Знак Скитальца»"  # the line itself is unchanged
        assert result.as_dict() == {"kind": "quest_completed", "text": "задание «Знак Скитальца»", "met": False,
                                    "source_hint": HINT_NPC_B}

    async def test_dialogue_text_line_gets_the_hint_too(self, db):
        await quest(db, 2, active=False, title="Знак Скитальца", npc_id=NPC_B)
        result = (await _eval(db, _req(2), dialogue=True))[0]
        assert result.text == "задание «Знак Скитальца» выполнено"
        assert result.source_hint == HINT_NPC_B


# ════════════════════════════════════════════════════════════════════════════════════ no hint

class TestNoHint:

    async def test_admin_hide_checkbox(self, db):
        assert await _hint(db, npc_id=NPC_B, hide_source_hint=True) is None

    async def test_faction_quest(self, db):
        await quest(db, 2, active=False, title="Тайный обряд Ордена", npc_id=NPC_B, faction_id=7)
        result = (await _eval(db, _req(2)))[0]
        assert (result.text, result.source_hint) == ("предыдущее задание", None)
        assert "source_hint" not in result.as_dict()

    async def test_inactive_quest(self, db):
        assert await _hint(db, npc_id=NPC_B, is_active=False) is None

    async def test_closed_world_quest(self, db):
        assert await _hint(db, npc_id=NPC_B, world_closed_at=datetime(2026, 12, 1)) is None

    async def test_hidden_find(self, db):
        assert await _hint(db, npc_id=None, source_type="place", place_location_id=LOC_B,
                           discovery_hidden_until_met=True) is None

    @pytest.mark.parametrize("cols", [
        {"npc_id": None, "source_type": "item"},
        {"npc_id": None, "source_type": "personal"},
        {"npc_id": None, "source_type": "board", "board_id": None},       # board deleted
        {"npc_id": None, "source_type": "board", "board_id": BOARD_OFF},  # board switched off
        {"npc_id": None, "source_type": "board", "board_id": BOARD_FACTION},
        {"npc_id": NPC_DEAD},
        {"npc_id": NPC_UNPLACED},
        {"npc_id": 999},                                                  # NPC deleted
    ])
    async def test_sources_without_a_place(self, db, cols):
        assert await _hint(db, **cols) is None

    async def test_completed_requirement_has_no_hint(self, db):
        await quest(db, 2, active=False, npc_id=NPC_B)
        await completed(db, 50, 2)
        result = (await _eval(db, _req(2)))[0]
        assert (result.met, result.source_hint) == (True, None)

    async def test_negated_requirement_has_no_hint(self, db):
        await quest(db, 2, active=False, npc_id=NPC_B)
        result = (await _eval(db, _req(2, **{"not": True}), dialogue=True))[0]
        assert result.met is True and result.source_hint is None

    async def test_deleted_quest(self, db):
        result = (await _eval(db, _req(999)))[0]
        assert (result.text, result.source_hint) == ("предыдущее задание", None)

    async def test_other_kinds_never_carry_the_key(self, db):
        result = (await _eval(db, qr.Requirement(qr.REQ_MIN_LEVEL, {"level": 50})))[0]
        assert result.as_dict() == {"kind": "min_level", "text": "уровень 50", "met": False}


# ════════════════════════════════════════════════════════════════════════════════════ NPC quest board

class TestNpcBoard:

    async def _cards(self, db):
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        return {c["id"]: c for c in cards}

    async def test_board_card_shows_hint_and_hides_the_hidden_one(self, db):
        await quest(db, 2, active=False, title="Открытое начало", npc_id=NPC_B)
        await quest(db, 3, active=False, title="Тайное начало", npc_id=NPC_B, hide_source_hint=True)
        await quest(db, 4, active=False, title="С доски", npc_id=None, source_type="board", board_id=BOARD)
        await quest(db, TARGET, active=False, title="Цель", npc_id=NPC)
        await prereq(db, TARGET, 2, 3, 4)
        card = (await self._cards(db))[TARGET]
        assert card["requirements"] == [
            {"kind": "quest_completed", "text": "задание «Открытое начало»", "met": False,
             "source_hint": HINT_NPC_B},
            {"kind": "quest_completed", "text": "задание «Тайное начало»", "met": False},
            {"kind": "quest_completed", "text": "задание «С доски»", "met": False,
             "source_hint": "Где взять: Застава — доска «Доска объявлений»"},
        ]
        # the «Нужно: …» line itself is unchanged and never carries a place
        assert card["locked_reason"] == "Нужно: задание «Открытое начало»; задание «Тайное начало»; задание «С доски»"

    async def test_hidden_quest_leaks_nothing(self, db):
        await quest(db, 3, active=False, title="Тайное начало", npc_id=NPC_B, hide_source_hint=True)
        await quest(db, 5, active=False, title="Обряд", npc_id=NPC_B, faction_id=7)
        await quest(db, TARGET, active=False, title="Цель", npc_id=NPC)
        await prereq(db, TARGET, 3, 5)
        dump = repr(await self._cards(db))
        for leak in ("Перекрёсток", "Хранитель тропы", "source_hint", "Обряд"):
            assert leak not in dump

    async def test_one_hint_query_for_the_whole_list(self, db):
        for qid in (2, 3, 4):
            await quest(db, qid, active=False, npc_id=NPC_B)
        for target in (10, 11, 12):
            await quest(db, target, active=False, npc_id=NPC)
            await prereq(db, target, 2, 3, 4)
        statements = []

        def _count(conn, cursor, statement, *args):
            if "LEFT JOIN quest_boards b" in statement:  # the FEAT-245 hint read
                statements.append(statement)

        engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.get_bind()
        event.listen(engine, "before_cursor_execute", _count)
        try:
            cards = await self._cards(db)
        finally:
            event.remove(engine, "before_cursor_execute", _count)
        assert all(c["requirements"][0].get("source_hint") == HINT_NPC_B for c in cards.values())
        assert len(statements) == 1


class TestBatchingReview:
    """Review fixes: take conditions and board conditions are warmed for the whole list (no read per quest /
    per board); verdict-only callers (dialogue options, unlock notices) skip the hint read."""

    @staticmethod
    def _hint_reads(db):
        statements = []

        def _count(conn, cursor, statement, *args):
            if "LEFT JOIN quest_boards b" in statement:
                statements.append(statement)

        engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.get_bind()
        event.listen(engine, "before_cursor_execute", _count)
        return engine, _count, statements

    async def test_take_conditions_of_the_list_in_one_read(self, db):
        import json
        for qid in (2, 3, 4):
            await quest(db, qid, active=False, npc_id=NPC_B)
        for target, required in ((10, 2), (11, 3), (12, 4)):
            await quest(db, target, active=False, npc_id=NPC, take_conditions=json.dumps(
                [{"kind": "quest_completed", "quest_id": required}]))
        engine, hook, statements = self._hint_reads(db)
        try:
            cards = await TestNpcBoard()._cards(db)
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        hints = [r.get("source_hint") for t in (10, 11, 12) for r in cards[t]["requirements"]
                 if r["kind"] == "quest_completed"]
        assert hints == [HINT_NPC_B] * 3
        assert len(statements) == 1

    async def test_board_access_conditions_in_one_read(self, db):
        import json
        for qid in (2, 3):
            await quest(db, qid, active=False, npc_id=NPC_B)
        for bid, required in ((BOARD, 2), (BOARD_OFF, 3)):
            await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                             {"c": json.dumps([{"kind": "quest_completed", "quest_id": required}]), "b": bid})
        await db.commit()
        boards = (await db.execute(
            models.QuestBoard.__table__.select().where(models.QuestBoard.id.in_([BOARD, BOARD_OFF])))).fetchall()
        engine, hook, statements = self._hint_reads(db)
        try:
            access = await crud.board_access(db, CHAR, boards)
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        assert [access[b].requirements[0].get("source_hint") for b in (BOARD, BOARD_OFF)] == [HINT_NPC_B] * 2
        assert len(statements) == 1

    async def test_verdict_only_callers_skip_the_read(self, db):
        await quest(db, 2, active=False, npc_id=NPC_B)
        engine, hook, statements = self._hint_reads(db)
        try:
            result = (await qr.evaluate(qr.RequirementContext(db, CHAR), [_req(2)], dialogue=True,
                                        source_hints=False))[0]
        finally:
            event.remove(engine, "before_cursor_execute", hook)
        assert (result.met, result.source_hint, statements) == (False, None, [])


# ════════════════════════════════════════════════════════════════════════════════════ admin flag

class TestAdminFlag:

    def test_schemas_carry_the_flag(self):
        import schemas
        assert "hide_source_hint" in schemas.QuestCreate.__fields__
        assert "hide_source_hint" in schemas.QuestUpdate.__fields__
        assert schemas.QuestRead.__fields__["hide_source_hint"].default is False

    async def test_create_update_and_admin_view(self, db):
        import schemas
        data = schemas.QuestCreate(npc_id=NPC, title="Новое", hide_source_hint=True).dict()
        created = await crud.create_quest(db, data)
        await db.commit()
        view = schemas.QuestRead(**await crud.quest_admin_view(db, created)).dict()
        assert view["hide_source_hint"] is True
        await crud.update_quest(db, created.id, schemas.QuestUpdate(hide_source_hint=False).dict(exclude_unset=True))
        await db.commit()
        assert bool(await db.scalar(text("SELECT hide_source_hint FROM quests WHERE id = :i"),
                                    {"i": created.id})) is False
        # not sent = unchanged; a quest created without the flag has it off
        other = await crud.create_quest(db, schemas.QuestCreate(npc_id=NPC, title="Другое").dict())
        await db.commit()
        assert bool(await db.scalar(text("SELECT hide_source_hint FROM quests WHERE id = :i"),
                                    {"i": other.id})) is False
