"""FEAT-249 stage 3 — «Вскрыть письмо» through the real post routes (`create_new_post`, `move_and_post`):
the 300-symbol cost, own sealed letters only (400 / 409 before anything is spent), the opening commits WITH the post
(a failed opening leaves no post), the plate in the response (gendered, never the letter text).

Runs on the FEAT-237 post fixture (`test_post_quest_objectives`) plus the stage-3 tables.
"""

import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import models  # noqa: E402
import quest_letters  # noqa: E402
import schemas  # noqa: E402
from test_post_quest_objectives import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, CHAR2, LOC_A, NPC, TEXT_1000, _create_post, db, event_loop,
)
from test_post_quest_objectives import TestMoveAndPost as _MovePost  # noqa: E402  (a helper, not collected here)

LETTER = "Тайный текст письма"
SEAL = "Наставник"


@pytest.fixture(autouse=True)
async def _letters(db):
    for column in ("sex", "avatar", "npc_role"):
        await db.execute(text(f"ALTER TABLE characters ADD COLUMN {column} TEXT"))
    await db.execute(text(f"UPDATE characters SET sex = 'female' WHERE id = {CHAR}"))
    for model in (models.QuestLead, models.QuestLetterSent):
        await db.run_sync(lambda s, m=model: m.__table__.create(s.connection(), checkfirst=True))
    db.add(models.Quest(id=1, npc_id=NPC, title="Письмо", description="", quest_type="standard", min_level=1,
                        reward_currency=0, reward_exp=0, is_active=True, lead_letter=LETTER,
                        lead_letter_trigger={"kind": "reach_level", "level": 1}))
    await db.flush()
    await db.execute(text("INSERT INTO quest_letters_sent (character_id, quest_id, seal_name, sent_at) "
                          "VALUES (:c, 1, :s, :t)"), {"c": CHAR, "s": SEAL, "t": crud._utcnow()})
    await db.commit()
    yield


async def _opened(db):
    return (await db.execute(text("SELECT opened_at IS NOT NULL, opened_post_id FROM quest_letters_sent "
                                  "WHERE character_id = :c AND quest_id = 1"), {"c": CHAR})).first()


async def _posts(db):
    return (await db.execute(text("SELECT COUNT(*) FROM posts"))).scalar()


def _plate(result):
    data = result if isinstance(result, dict) else result.__dict__
    return data.get("letter_marks")


async def _post_opening(db, content=TEXT_1000, quest_id=1):
    body = {"character_id": CHAR, "location_id": LOC_A, "content": content, "gates": [],
            "open_letter_quest_id": quest_id}
    from types import SimpleNamespace
    from fastapi import BackgroundTasks
    import main
    bg = BackgroundTasks()
    with patch("main.verify_character_ownership", new_callable=AsyncMock), \
         patch("main.check_not_locked_for_post", new_callable=AsyncMock), \
         patch("main.check_not_in_battle", new_callable=AsyncMock), \
         patch("main.check_not_gathering", new_callable=AsyncMock):
        return await main.create_new_post(schemas.PostCreate(**body), bg, session=db,
                                          current_user=SimpleNamespace(id=5, role="user"))


class TestOpenInPost:

    async def test_a_post_opens_the_letter(self, db):
        result = await _post_opening(db)
        opened, post_id = await _opened(db)
        assert opened == 1 and post_id == result["id"]
        assert _plate(result) == [{"seal_name": SEAL, "text": f"вскрыла письмо с печатью «{SEAL}»"}]
        assert LETTER not in str(result)
        lead = (await db.execute(text("SELECT source, knowledge FROM quest_leads WHERE character_id = :c"),
                                 {"c": CHAR})).first()
        assert tuple(lead) == ("letter", "knows")
        view = await quest_letters.letter_view(db, CHAR, 1)
        assert view["text"] == LETTER

    async def test_the_cost_is_300_symbols_on_top(self, db):
        with pytest.raises(HTTPException) as err:
            await _post_opening(db, content="ж" * 299)
        assert err.value.status_code == 400
        assert (await _opened(db))[0] == 0 and await _posts(db) == 0

    async def test_already_opened_409_and_no_post(self, db):
        await _post_opening(db)
        before = await _posts(db)
        with pytest.raises(HTTPException) as err:
            await _post_opening(db)
        assert err.value.status_code == 409 and err.value.detail == "Это письмо уже вскрыто"
        assert await _posts(db) == before

    async def test_foreign_or_missing_letter_400(self, db):
        with pytest.raises(HTTPException) as err:
            await _post_opening(db, quest_id=777)
        assert err.value.status_code == 400 and err.value.detail == "Запечатанное письмо не найдено"
        assert await _posts(db) == 0

    async def test_a_failed_opening_rolls_the_post_back(self, db):
        async def _boom(session, post_id):
            raise HTTPException(status_code=409, detail=quest_letters.MSG_LETTER_ALREADY_OPENED)

        with patch.object(quest_letters, "opener", lambda c, q: _boom):
            with pytest.raises(HTTPException) as err:
                await _post_opening(db)
        assert err.value.status_code == 409
        await db.rollback()
        assert await _posts(db) == 0 and (await _opened(db))[0] == 0

    async def test_a_failing_lead_upgrade_never_fails_the_post(self, db):
        import quest_leads
        with patch.object(quest_leads, "upsert_leads", AsyncMock(side_effect=RuntimeError("boom"))):
            result = await _post_opening(db)
        assert result["id"] and (await _opened(db))[0] == 1 and await _posts(db) == 1

    async def test_no_letter_action_no_plate(self, db):
        result, _bg = await _create_post(db)
        assert not _plate(result)
        assert (await _opened(db))[0] == 0

    def test_schema(self):
        assert schemas.PostCreate(character_id=1, location_id=1, content="x").open_letter_quest_id is None
        with pytest.raises(Exception):
            schemas.PostCreate(character_id=1, location_id=1, content="x", open_letter_quest_id=0)
        with pytest.raises(Exception):
            schemas.MovementPostRequest(character_id=1, content="x", open_letter_quest_id="'; DROP TABLE x; --")


class TestMoveAndPostOpening:

    async def test_move_and_post_opens(self, db):
        helper = _MovePost()
        original = schemas.MovementPostRequest

        def _with_letter(**kw):
            return original(**kw, open_letter_quest_id=1)

        with patch.object(schemas, "MovementPostRequest", _with_letter):
            result, _bg = await helper._move(db, [])
        assert (await _opened(db))[0] == 1
        assert _plate(result) == [{"seal_name": SEAL, "text": f"вскрыла письмо с печатью «{SEAL}»"}]

    async def test_move_and_post_refuses_an_opened_letter(self, db):
        await db.execute(text("UPDATE quest_letters_sent SET opened_at = :t"), {"t": crud._utcnow()})
        await db.commit()
        original = schemas.MovementPostRequest

        def _with_letter(**kw):
            return original(**kw, open_letter_quest_id=1)

        with patch.object(schemas, "MovementPostRequest", _with_letter):
            with pytest.raises(HTTPException) as err:
                await _MovePost()._move(db, [])
        assert err.value.status_code == 409
