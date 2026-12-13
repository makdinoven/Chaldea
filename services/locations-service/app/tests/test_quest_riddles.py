"""FEAT-225 (task #2) — riddle objectives + book pages on the locations side (focused developer tests).

Real crud / route code on the shared aiosqlite fixture (`quest219_sqlite`); notifications are patched.
"""

import contextlib
import json
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_notify  # noqa: E402
import quest_riddles  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, OTHER_CHAR, OTHER_USER, USER, db, event_loop, quest, scalar, status,
)

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 13, 12, 0, 0)
RIDDLE_OID = 11
NOTE = 31
ANSWERS = ["Время", "вечность"]


def _who(uid):
    return UserRead(id=uid, username=f"u{uid}", role="user", permissions=[])


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@contextlib.asynccontextmanager
async def _api(db, uid=USER, clock=None):
    async def _session():
        yield db

    overrides = {get_db: _session, get_current_user_via_http: lambda: _who(uid),
                 main.get_optional_user: lambda: _who(uid)}
    main.app.dependency_overrides.update(overrides)
    clock = clock or _Clock(T0)
    try:
        with patch.object(crud, "_utcnow", clock), \
                patch.object(quest_notify, "notify_transitions", AsyncMock()) as transitions, \
                patch.object(quest_notify, "notify_failures", AsyncMock()) as failures:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
                c.clock, c.transitions, c.failures = clock, transitions, failures
                yield c
    finally:
        for key in overrides:
            main.app.dependency_overrides.pop(key, None)


async def _riddle_quest(db, qid=1, *, char=CHAR, params=None, extra=(), **cols):
    """Quest `qid` with a riddle objective (id qid*10+1, not solved) + optional extra objectives; an active row
    of `char` (cq id = qid)."""
    oid = qid * 10 + 1
    await quest(db, qid, [(oid, "riddle", None, 1, False), *extra], char=char, **cols)
    await db.execute(text("UPDATE quest_objectives SET params = :p WHERE id = :o"),
                     {"p": json.dumps(params if params is not None else {"question": "Что сильнее всего?",
                                                                         "answers": ANSWERS}), "o": oid})
    await db.commit()
    return oid


async def _answer(c, answer, cq=1, oid=RIDDLE_OID, char=CHAR):
    return await c.post(f"/locations/quests/{cq}/objectives/{oid}/answer",
                        json={"character_id": char, "answer": answer})


async def _progress(db, cq, oid=RIDDLE_OID):
    row = (await db.execute(text(
        "SELECT is_completed, current_count, attempts_used, last_attempt_at FROM character_quest_progress "
        "WHERE character_quest_id = :c AND objective_id = :o"), {"c": cq, "o": oid})).first()
    return (bool(row[0]), int(row[1]), int(row[2]), row[3]) if row else None


# ═══════════════════════════════════════════════════════════════════════════ schema (D5 / D6 / D7)

class TestRiddleParams:

    def _obj(self, **params):
        return schemas.QuestObjectiveCreate(description="Загадка", objective_type="riddle", target_count=7,
                                            params=params)

    def test_normalised_params_and_forced_count(self):
        obj = self._obj(question="  Что?  ", answers=[" Время ", "время!", "", "ВРЕМЯ", "Вечность"],
                        max_attempts="3", cooldown_minutes=10, fail_on_exhaust=True)
        assert obj.target_count == 1
        assert obj.params == {"question": "Что?", "answers": ["Время", "Вечность"], "max_attempts": 3,
                              "cooldown_minutes": 10, "fail_on_exhaust": True}
        assert self._obj(answers=["a"], fail_on_exhaust=False).params == {"answers": ["a"]}

    @pytest.mark.parametrize("params, message", [
        ({}, "Укажите хотя бы один правильный ответ"),
        ({"answers": ["", "  "]}, "Укажите хотя бы один правильный ответ"),
        ({"answers": "Время"}, "Правильные ответы — список строк"),
        ({"answers": [5]}, "Правильные ответы — список строк"),
        ({"answers": ["!!!"]}, "пустой после очистки"),
        ({"answers": ["x" * 201]}, "Ответ длиннее 200 символов"),
        ({"answers": [f"a{i}" for i in range(21)]}, "Не больше 20 правильных ответов"),
        ({"answers": ["a"], "question": "q" * 1001}, "не длиннее 1000"),
        ({"answers": ["a"], "max_attempts": 0}, "допустимо от 1 до 100"),
        ({"answers": ["a"], "max_attempts": 101}, "допустимо от 1 до 100"),
        ({"answers": ["a"], "cooldown_minutes": 10081}, "допустимо от 1 до 10080"),
        ({"answers": ["a"], "fail_on_exhaust": True}, "только при ограниченном числе попыток"),
        ({"answers": ["a"], "fail_on_exhaust": "yes"}, "нужно да / нет"),
        ({"answers": ["a"], "location_id": 1}, "Недопустимые параметры"),
    ])
    def test_invalid(self, params, message):
        with pytest.raises(ValidationError) as err:
            self._obj(**params)
        assert message in str(err.value)

    def test_riddle_takes_no_target(self):
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(description="x", objective_type="riddle", target_id=5,
                                         params={"answers": ["a"]})

    @pytest.mark.parametrize("raw, expected", [
        ("  ВРЕМЯ ", "время"), ("Ёлка", "елка"), ("«Время»!", "время"), ("...время?!…", "время"),
        ("мост  -  ловушка", "мост - ловушка"), ("мост-ловушка", "мост-ловушка"), ("ＡＢＣ", "abc"),
        ("Straße", "strasse"), ("\tдва\n слова ", "два слова"), ("!!!", ""),
    ])
    def test_normalize(self, raw, expected):
        assert schemas.normalize_riddle_answer(raw) == expected

    def test_public_params(self):
        assert schemas.public_objective_params("riddle", {"answers": ["a"]}) is None
        assert schemas.public_objective_params("rp_post", {"min_chars": 300}) == {"min_chars": 300}

    def test_riddle_never_advanced_by_events(self):
        assert "riddle" in crud.QUEST_EVENTS_IGNORED

    def test_answer_request(self):
        assert schemas.RiddleAnswerRequest(character_id=1, answer="  да  ").answer == "да"
        for bad in ({"character_id": 1, "answer": "   "}, {"character_id": 1, "answer": "x" * 201},
                    {"character_id": 0, "answer": "x"}, {"character_id": 1, "answer": "x", "extra": 1}):
            with pytest.raises(ValidationError):
                schemas.RiddleAnswerRequest(**bad)


# ═══════════════════════════════════════════════════════════════════════════ journal (D7 / D12)

class TestJournal:

    async def test_no_answers_and_riddle_block(self, db):
        await _riddle_quest(db, params={"question": "Что?", "answers": ANSWERS, "max_attempts": 3,
                                        "cooldown_minutes": 10, "fail_on_exhaust": True})
        await db.execute(text("UPDATE character_quest_progress SET attempts_used = 1, last_attempt_at = :t"),
                         {"t": T0 - timedelta(minutes=4)})
        await db.commit()
        with patch.object(crud, "_utcnow", _Clock(T0)):
            journal = await crud.get_active_quests(db, CHAR)
        [entry] = [schemas.ActiveQuestRead(**q) for q in journal]
        [obj] = entry.objectives
        assert obj.params is None
        assert obj.riddle.dict() == {
            "question": "Что?", "max_attempts": 3, "attempts_used": 1, "attempts_left": 2, "cooldown_minutes": 10,
            "retry_at": (T0 + timedelta(minutes=6)).replace(tzinfo=obj.riddle.retry_at.tzinfo),
            "fail_on_exhaust": True, "exhausted": False}
        assert "Время" not in json.dumps(journal, default=str, ensure_ascii=False)

    async def test_other_types_keep_params_and_no_riddle_block(self, db):
        await quest(db, 1, [(11, "rp_post", None, 1, False)])
        await db.execute(text("UPDATE quest_objectives SET params = :p"), {"p": json.dumps({"min_chars": 500})})
        await db.commit()
        [entry] = await crud.get_active_quests(db, CHAR)
        assert (entry["objectives"][0]["params"], entry["objectives"][0]["riddle"]) == ({"min_chars": 500}, None)


# ═══════════════════════════════════════════════════════════════════════════ answer route (D9 / D10 / D11)

class TestAnswer:

    async def test_wrong_then_too_soon_then_correct_then_solved(self, db):
        await _riddle_quest(db)
        async with _api(db) as c:
            wrong = await _answer(c, "Ветер")
            assert wrong.status_code == 200, wrong.text
            body = wrong.json()
            assert (body["correct"], body["detail"], body["attempts_used"], body["attempts_left"],
                    body["quest_failed"]) == (False, "Неверно", 1, None, False)
            assert body["retry_at"].startswith("2026-12-13T12:00:05")
            assert "Время" not in wrong.text and "Ветер" not in wrong.text
            soon = await _answer(c, "Время")
            assert soon.status_code == 429 and soon.json()["detail"].startswith("Следующая попытка — после ")
            assert (await _progress(db, 1))[2] == 1  # no attempt spent
            c.clock.now = T0 + timedelta(seconds=5)
            right = await _answer(c, "  «ВРЕМЯ»! ")
            assert right.status_code == 200
            assert (right.json()["correct"], right.json()["detail"], right.json()["retry_at"]) == (True, "Верно!", None)
            assert (await _progress(db, 1))[:3] == (True, 1, 2)
            c.transitions.assert_awaited()
            c.clock.now = T0 + timedelta(minutes=1)
            again = await _answer(c, "Время")
        assert (again.status_code, again.json()["detail"]) == (409, "Загадка уже разгадана")

    async def test_same_response_for_any_wrong_guess(self, db):
        await _riddle_quest(db)
        bodies = []
        async with _api(db) as c:
            for i, guess in enumerate(("Врем", "x" * 200, "'; DROP TABLE quests; --", "<script>alert(1)</script>")):
                c.clock.now = T0 + timedelta(seconds=10 * i)
                resp = await _answer(c, guess)
                assert resp.status_code == 200
                body = resp.json()
                body.pop("attempts_used")
                body.pop("retry_at")
                bodies.append(body)
        assert all(b == bodies[0] for b in bodies)
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1

    async def test_scope_is_one_404(self, db):
        await _riddle_quest(db)
        await quest(db, 2, [(21, "kill_mob_any", None, 1, False)])
        await _riddle_quest(db, 3, char=OTHER_CHAR)
        await _riddle_quest(db, 4)
        await db.execute(text("UPDATE character_quests SET status = 'failed' WHERE id = 4"))
        await _riddle_quest(db, 5)
        await db.execute(text("UPDATE character_quests SET deadline_at = :t WHERE id = 5"),
                         {"t": T0 - timedelta(minutes=1)})
        await db.commit()
        async with _api(db) as c:
            for cq, oid in ((2, 21), (3, 31), (4, 41), (1, 21), (1, 999), (999, RIDDLE_OID), (5, 51)):
                resp = await _answer(c, "Время", cq=cq, oid=oid)
                assert (resp.status_code, resp.json()["detail"]) == (404, "Загадка не найдена"), (cq, oid)
        async with _api(db, uid=OTHER_USER) as c:
            assert (await _answer(c, "Время")).status_code == 403
        async with _api(db) as c:
            assert (await c.post("/locations/quests/1/objectives/11/answer",
                                 json={"character_id": CHAR, "answer": "x", "hint": 1})).status_code == 422
            assert (await _answer(c, "   ")).status_code == 422
            assert (await _answer(c, "x" * 201)).status_code == 422

    async def test_other_stage_is_404(self, db):
        await _riddle_quest(db)
        db.add(models.QuestStage(id=7, quest_id=1, title="Второй", sort_order=1))
        db.add(models.QuestStage(id=6, quest_id=1, title="Первый", sort_order=0))
        await db.commit()
        await db.execute(text("UPDATE quest_objectives SET stage_id = 7 WHERE id = :o"), {"o": RIDDLE_OID})
        await db.execute(text("UPDATE character_quests SET current_stage_id = 6 WHERE id = 1"))
        await db.commit()
        async with _api(db) as c:
            assert (await _answer(c, "Время")).status_code == 404

    async def test_cap_cooldown_and_exhaust_without_fail(self, db):
        await _riddle_quest(db, params={"answers": ANSWERS, "max_attempts": 2, "cooldown_minutes": 10})
        async with _api(db) as c:
            first = (await _answer(c, "нет")).json()
            assert (first["attempts_used"], first["attempts_left"]) == (1, 1)
            assert first["retry_at"].startswith("2026-12-13T12:10:00")
            c.clock.now = T0 + timedelta(minutes=9)
            soon = await _answer(c, "Время")
            assert soon.status_code == 429 and "12:10 (МСК)" not in soon.json()["detail"]  # МСК = UTC+3
            assert "15:10 (МСК)" in soon.json()["detail"]
            c.clock.now = T0 + timedelta(minutes=10)
            last = (await _answer(c, "нет")).json()
            assert (last["detail"], last["attempts_left"], last["quest_failed"], last["retry_at"]) == \
                ("Неверно. Попытки закончились", 0, False, None)
            c.clock.now = T0 + timedelta(days=1)
            over = await _answer(c, "Время")
            assert (over.status_code, over.json()["detail"]) == (409, "Попытки закончились")
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
        assert entry["objectives"][0]["riddle"]["exhausted"] is True
        assert await status(db, 1) == "active"

    async def test_fail_on_exhaust_fails_with_condition(self, db):
        await _riddle_quest(db, params={"answers": ANSWERS, "max_attempts": 1, "fail_on_exhaust": True})
        async with _api(db) as c:
            resp = (await _answer(c, "нет")).json()
            c.failures.assert_awaited()
        assert (resp["quest_failed"], resp["detail"], resp["attempts_left"]) == \
            (True, "Задание провалено: Загадка не разгадана", 0)
        row = (await db.execute(text("SELECT status, fail_reason, fail_text FROM character_quests WHERE id = 1"))).first()
        assert tuple(row) == ("failed", "condition", "Провал: Загадка не разгадана")

    async def test_correct_answer_advances_the_stage(self, db):
        await _riddle_quest(db, extra=[(12, "kill_mob_any", None, 1, False)])
        db.add(models.QuestStage(id=6, quest_id=1, title="Первый", sort_order=0, next_stage_id=7))
        db.add(models.QuestStage(id=7, quest_id=1, title="Второй", sort_order=1, is_ending=True))
        await db.commit()
        await db.execute(text("UPDATE quest_objectives SET stage_id = 6 WHERE id = :o"), {"o": RIDDLE_OID})
        await db.execute(text("UPDATE quest_objectives SET stage_id = 7 WHERE id = 12"))
        await db.execute(text("UPDATE character_quests SET current_stage_id = 6 WHERE id = 1"))
        await db.commit()
        async with _api(db) as c:
            assert (await _answer(c, "вечность")).json()["correct"] is True
        assert await scalar(db, "SELECT current_stage_id FROM character_quests WHERE id = 1") == 7


# ═══════════════════════════════════════════════════════════════════════════ party (D9)

async def _party_run(db, params):
    await _riddle_quest(db, params=params)
    await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) VALUES (2, :c, 1, 'active')"),
                     {"c": OTHER_CHAR})
    await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, "
                          "is_completed) VALUES (2, :o, 0, 0)"), {"o": RIDDLE_OID})
    await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"), {"l": CHAR})
    for cid in (CHAR, OTHER_CHAR):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (1, :c, :lead, 'accepted')"), {"c": cid, "lead": int(cid == CHAR)})
    await db.execute(text("INSERT INTO quest_party_runs (id, quest_id, party_id, leader_character_id, status, "
                          "created_at) VALUES (1, 1, 1, :l, 'active', :now)"), {"l": CHAR, "now": T0})
    await db.execute(text("UPDATE character_quests SET party_run_id = 1"))
    await db.commit()


class TestParty:

    async def test_member_answer_counts_for_all(self, db):
        await _party_run(db, {"answers": ANSWERS})
        async with _api(db, uid=OTHER_USER) as c:
            resp = await _answer(c, "время", cq=2, char=OTHER_CHAR)
        assert resp.json()["correct"] is True
        assert (await _progress(db, 1))[:2] == (True, 1) and (await _progress(db, 2))[:2] == (True, 1)

    async def test_shared_counter_and_party_fail(self, db):
        await _party_run(db, {"answers": ANSWERS, "max_attempts": 2, "fail_on_exhaust": True})
        async with _api(db) as c:
            assert (await _answer(c, "нет")).json()["attempts_used"] == 1
        assert (await _progress(db, 1))[2] == 1 and (await _progress(db, 2))[2] == 1  # copied for display
        async with _api(db, uid=OTHER_USER, clock=_Clock(T0)) as c:
            soon = await _answer(c, "нет", cq=2, char=OTHER_CHAR)
            assert soon.status_code == 429  # the gap is shared too
            c.clock.now = T0 + timedelta(seconds=6)
            last = (await _answer(c, "нет", cq=2, char=OTHER_CHAR)).json()
        assert (last["attempts_used"], last["quest_failed"]) == (2, True)
        assert (await status(db, 1), await status(db, 2)) == ("failed", "failed")

    async def test_member_who_left_gets_404(self, db):
        await _party_run(db, {"answers": ANSWERS})
        await db.execute(text("DELETE FROM party_members WHERE character_id = :c"), {"c": OTHER_CHAR})
        await db.commit()
        async with _api(db, uid=OTHER_USER) as c:
            assert (await _answer(c, "время", cq=2, char=OTHER_CHAR)).status_code == 404
        assert (await _progress(db, 1))[0] is False


# ═══════════════════════════════════════════════════════════════════════════ admin (D13)

def _objective(oid=None, otype="riddle", params=None, **kw):
    data = dict(id=oid, description="Загадка", objective_type=otype, params=params)
    data.update(kw)
    return schemas.QuestObjectiveCreate(**data).dict()


class TestAdmin:

    async def test_answer_edit_keeps_progress_type_change_resets(self, db):
        await _riddle_quest(db)
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1, "
                              "attempts_used = 3, last_attempt_at = :t"), {"t": T0})
        await db.commit()
        await crud.update_quest(db, 1, {"objectives": [_objective(RIDDLE_OID, params={
            "answers": ["Новое"], "question": "Другой вопрос", "max_attempts": 5})]})
        await db.commit()
        assert (await _progress(db, 1))[:3] == (True, 1, 3)
        await crud.update_quest(db, 1, {"objectives": [_objective(RIDDLE_OID, otype="custom")]})
        await db.commit()
        assert (await _progress(db, 1)) == (False, 0, 0, None)

    async def test_manual_tick_and_attempts_in_holders(self, db):
        await _riddle_quest(db)
        await db.execute(text("UPDATE character_quest_progress SET attempts_used = 2"))
        await db.commit()
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE character_quest_id = 1")
        result = await crud.set_custom_objective_progress(db, pid, True)
        assert (result["is_completed"], result["attempts_used"]) == (True, 2)
        holders = await crud.get_quest_progress_holders(db, 1, None, 1, 20)
        [obj] = holders["items"][0]["objectives"]
        assert (obj["objective_type"], obj["is_completed"], obj["attempts_used"]) == ("riddle", True, 2)

    async def test_tick_refuses_other_types(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 1, False)])
        pid = await scalar(db, "SELECT id FROM character_quest_progress")
        with pytest.raises(Exception) as err:
            await crud.set_custom_objective_progress(db, pid, True)
        assert getattr(err.value, "detail", None) == crud.MSG_MANUAL_TICK_ONLY

    async def test_warning_without_question(self, db):
        await _riddle_quest(db, params={"answers": ANSWERS})
        await _riddle_quest(db, 2, params={"answers": ANSWERS, "question": "Что?"})
        assert await crud.riddles_without_question(db, [1, 2]) == [1]
        q = await crud.get_quest_by_id(db, 1)
        warnings = await crud.quest_admin_warnings(db, [q], {})
        assert crud.WARN_RIDDLE_NO_QUESTION in warnings.get(1, [])


# ═══════════════════════════════════════════════════════════════════════════ book (D4)

class TestBook:

    async def test_active_riddles_in_the_book(self, db):
        await _riddle_quest(db, source_type="item", npc_id=None, consume_source_item=False,
                            params={"question": "Что?", "answers": ANSWERS, "max_attempts": 2})
        db.add(models.QuestSourceItem(quest_id=1, item_id=NOTE))
        await db.execute(text("UPDATE items SET read_pages = :p WHERE id = :i"),
                         {"i": NOTE, "p": json.dumps([{"title": "I", "text": "Страница"}, {"text": "x" * 3500}])})
        await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 1)"),
                         {"c": CHAR, "i": NOTE})
        await db.commit()
        async with _api(db) as c:
            resp = await c.get(f"/locations/quests/items/{NOTE}/read", params={"character_id": CHAR})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["pages"][0] == {"title": "I", "text": "Страница"} and len(body["pages"][1]["text"]) == 3000
        [riddle] = body["active_riddles"]
        assert (riddle["character_quest_id"], riddle["objective_id"], riddle["question"], riddle["attempts_left"]) == \
            (1, RIDDLE_OID, "Что?", 2)
        assert "Время" not in resp.text and "answers" not in resp.text

    def test_parse_read_pages_defensive(self):
        assert crud.parse_read_pages(None) == [] and crud.parse_read_pages("not json") == []
        assert crud.parse_read_pages('{"text": "x"}') == []
        assert crud.parse_read_pages(json.dumps([{"title": " T ", "text": " a "}, {"text": ""}, 3])) == \
            [{"title": "T", "text": "a"}]
        assert len(crud.parse_read_pages([{"text": "a"}] * 60)) == schemas.READ_PAGES_MAX

    def test_riddle_state_pure(self):
        state = quest_riddles.riddle_state({"answers": ["a"], "max_attempts": 2}, 2, T0, False, T0)
        assert (state["exhausted"], state["attempts_left"], state["retry_at"]) == (True, 0, None)
        state = quest_riddles.riddle_state('{"answers": ["a"]}', 1, T0, False, T0 + timedelta(seconds=6))
        assert (state["exhausted"], state["attempts_left"], state["retry_at"]) == (False, None, None)
        assert "answers" not in state
