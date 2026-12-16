"""FEAT-225 task #6 (QA) — riddle objectives + book pages on the locations side: what the developer tests in
`test_quest_riddles.py` (task #2) do not cover yet.

* **answer leakage** — the answers (and the `answers` key) never appear in ANY player payload: journal active /
  completed / failed (HTTP, response models), NPC quest list, board cards + board turn-ins, NPC turn-in offers,
  item read (`quest` card + `active_riddles`), place discoveries, GM offers, answer responses of every outcome,
  error bodies (404 / 409 / 422 / 429), ready / objective / failure notifications; guesses and answers are
  never logged (any logger, any level);
* **wrong answers** — the whole response is identical for every wrong guess (same clock, same limits);
* **brute force** — the 5 s gap boundary, a 429 neither spends an attempt nor moves the cooldown, the cap and
  the gap enforced by the conditional UPDATE itself (a rival claim between the pre-check and the claim cannot
  overspend), party members share one counter (cap 409 for the other member), no answer is checked once
  exhausted;
* **scope** — completed / foreign quest's objective on own cq → the same 404 body; 401 without a token;
* **normalisation** over HTTP (case, ё/е, inner spaces, edge punctuation, inner punctuation matters, several
  answers, NFKC);
* **correct** — party: all rows done + ready notification for every member, stage advance for the whole run;
* **fail on exhaust** — retake cooldown / final failure, the failure notification with the retake rule, party
  rows all failed with reason `condition`;
* **admin** over HTTP — validation 422s, target_count forced 1, full params for staff only, answers editable
  without resetting, other type -> riddle resets, the moderator tick of a riddle over HTTP (+ RBAC);
* **events** never advance a riddle (every direct / fan-out event type);
* **books** — description / «Текст не разобрать.» fallbacks, defensive pages, `active_riddles` scope (solved,
  other character, other stage, inactive quest, unlinked item);
* **migration 071** — single head, chain, idempotent upgrade, downgrade turns riddles into `custom`;
* **security** — SQL-injection / XSS strings as answers and questions verbatim.

Runs on the FEAT-219 real-aiosqlite fixture; notifications are patched / built directly.
"""

import contextlib
import importlib.util
import json
import logging
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy import create_engine, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_assign  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import quest_riddles  # noqa: E402
import quest_sources  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, NPC, OTHER_CHAR, OTHER_USER, USER, completed, db, event_loop, quest, scalar, status,
)

pytestmark = pytest.mark.asyncio

T0 = datetime(2026, 12, 13, 12, 0, 0)
SECRET, SECRET_2 = "Полночныйключ", "Звёздная роса"
QUESTION = "Что открывает дверь без замка?"
RIDDLE = {"question": QUESTION, "answers": [SECRET, SECRET_2]}
NOTE = 31
BOARD = 70
SQLI = "'; DROP TABLE quests; --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"
VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


def _who(uid, role="user", permissions=()):
    return UserRead(id=uid, username=f"u{uid}", role=role, permissions=list(permissions))


class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@contextlib.asynccontextmanager
async def _api(db, who=None, clock=None, anonymous=False):
    """The real app; `who` = the user (default: the owner of CHAR); `anonymous` = no auth override (401)."""
    async def _session():
        yield db

    overrides = {get_db: _session}
    if not anonymous:
        who = who or _who(USER)
        overrides[get_current_user_via_http] = lambda: who
        overrides[main.get_optional_user] = lambda: who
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


async def _set_params(db, oid, params):
    await db.execute(text("UPDATE quest_objectives SET params = :p WHERE id = :o"),
                     {"p": json.dumps(params, ensure_ascii=False), "o": oid})
    await db.commit()


async def _riddle_quest(db, qid=1, *, char=CHAR, params=None, active=True, extra=(), **cols):
    """Quest `qid` with an open riddle objective (id qid*10+1) [+ extra objectives]; active row cq = qid."""
    oid = qid * 10 + 1
    await quest(db, qid, [(oid, "riddle", None, 1, False), *extra], char=char, active=active, **cols)
    await _set_params(db, oid, params if params is not None else RIDDLE)
    return oid


async def _answer(c, answer, cq=1, oid=11, char=CHAR):
    return await c.post(f"/locations/quests/{cq}/objectives/{oid}/answer",
                        json={"character_id": char, "answer": answer})


async def _progress(db, cq, oid=11):
    row = (await db.execute(text(
        "SELECT is_completed, current_count, attempts_used, last_attempt_at FROM character_quest_progress "
        "WHERE character_quest_id = :c AND objective_id = :o"), {"c": cq, "o": oid})).first()
    return (bool(row[0]), int(row[1]), int(row[2]), crud._as_datetime(row[3])) if row else None


def _dump(payload) -> str:
    if hasattr(payload, "dict"):
        payload = payload.dict()
    if isinstance(payload, list):
        payload = [p.dict() if hasattr(p, "dict") else p for p in payload]
    return json.dumps(payload, default=str, ensure_ascii=False)


def _assert_no_leak(payload, *, extra=()):
    blob = payload if isinstance(payload, str) else _dump(payload)
    low = blob.casefold()
    for secret in (SECRET, SECRET_2, *extra):
        assert secret.casefold() not in low, f"answer leaked: {secret!r} in {blob[:500]}"
    assert '"answers"' not in blob, f"`answers` key leaked in {blob[:500]}"


async def _party_run(db, params, *, extra=(), **cols):
    """Quest 1 (riddle 11) taken by a party run of CHAR (cq 1, leader) and OTHER_CHAR (cq 2)."""
    await _riddle_quest(db, params=params, extra=extra, **cols)
    await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                          "VALUES (2, :c, 1, 'active')"), {"c": OTHER_CHAR})
    for oid, *_rest in [(11,), *extra]:
        await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, "
                              "current_count, is_completed) VALUES (2, :o, 0, 0)"), {"o": oid})
    await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"), {"l": CHAR})
    for cid in (CHAR, OTHER_CHAR):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (1, :c, :lead, 'accepted')"), {"c": cid, "lead": int(cid == CHAR)})
    await db.execute(text("INSERT INTO quest_party_runs (id, quest_id, party_id, leader_character_id, status, "
                          "created_at) VALUES (1, 1, 1, :l, 'active', :now)"), {"l": CHAR, "now": T0})
    await db.execute(text("UPDATE character_quests SET party_run_id = 1"))
    await db.commit()


# ═══════════════════════════════════════════════════════════════════════════════ answer leakage

class TestNoLeak:

    async def test_journal_active_completed_failed_over_http(self, db):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 3, "cooldown_minutes": 5})
        await _riddle_quest(db, 2)
        await db.execute(text("UPDATE character_quests SET status = 'failed', fail_reason = 'condition', "
                              "fail_text = 'Провал: Загадка не разгадана', failed_at = :t WHERE id = 2"),
                         {"t": T0 - timedelta(hours=1)})
        await db.commit()
        await _riddle_quest(db, 3, active=False)
        await completed(db, 3, 3)
        async with _api(db) as c:
            active = await c.get("/locations/quests/active", params={"character_id": CHAR})
            done = await c.get("/locations/quests/completed", params={"character_id": CHAR})
            failed = await c.get("/locations/quests/failed", params={"character_id": CHAR})
        for resp in (active, done, failed):
            assert resp.status_code == 200, resp.text
            _assert_no_leak(resp.text)
        [entry] = active.json()
        [obj] = entry["objectives"]
        assert obj["params"] is None and obj["riddle"]["question"] == QUESTION
        assert set(obj["riddle"]) == {"question", "max_attempts", "attempts_used", "attempts_left",
                                      "cooldown_minutes", "retry_at", "fail_on_exhaust", "exhausted"}

    async def test_npc_list_and_npc_turn_in_offers(self, db):
        await _riddle_quest(db, active=False)
        await _riddle_quest(db, 2, turn_in_mode="npc")
        async with _api(db) as c:
            listed = await c.get(f"/locations/npcs/{NPC}/quests", params={"character_id": CHAR})
            assert listed.status_code == 200, listed.text
            with patch.object(crud, "_utcnow", _Clock(T0)):
                offers = await crud.get_npc_turn_in_offers(db, CHAR, NPC)
        assert {q["id"] for q in listed.json()} == {1, 2}
        assert any(o["objective_type"] == "riddle" for q in listed.json() for o in q["objectives"])
        _assert_no_leak(listed.text)
        assert offers and offers[0]["quest_id"] == 2
        _assert_no_leak(offers)

    async def test_board_cards_and_board_turn_ins(self, db):
        from test_quest_boards_qa import _board_quest, _world
        await _world(db)
        await _board_quest(db, 1, objectives=((1, "riddle", None, 1, False),))
        await _set_params(db, 11, RIDDLE)
        await _board_quest(db, 2, objectives=((1, "riddle", None, 1, False),), active=True)
        await _set_params(db, 21, RIDDLE)
        with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)), \
                patch.object(crud, "_utcnow", _Clock(T0)):
            board = await crud.get_board_quests(db, BOARD, CHAR)
            turn_ins = await crud.get_board_turn_in_offers(db, CHAR, [BOARD])
        assert {q["id"] for q in board["quests"]} >= {1}
        _assert_no_leak(board)
        assert turn_ins.get(BOARD)
        _assert_no_leak(turn_ins)

    async def test_item_read_card_and_active_riddles(self, db):
        await _riddle_quest(db, source_type="item", npc_id=None, consume_source_item=False,
                            params={**RIDDLE, "max_attempts": 2, "fail_on_exhaust": True})
        db.add(models.QuestSourceItem(quest_id=1, item_id=NOTE))
        await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, 1)"),
                         {"c": CHAR, "i": NOTE})
        await db.commit()
        async with _api(db) as c:
            resp = await c.get(f"/locations/quests/items/{NOTE}/read", params={"character_id": CHAR})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["quest"] is not None and body["active_riddles"]
        _assert_no_leak(resp.text)

    async def test_place_discovery_card(self, db):
        from test_quest_sources_qa import _place_quest
        await _place_quest(db, 2, LOC_A, hidden=False, objectives=[(21, "riddle", None, 1, False)])
        await _set_params(db, 21, RIDDLE)
        with patch.object(crud, "_utcnow", _Clock(T0)):
            view = await quest_sources.get_discoveries(db, CHAR, LOC_A)
        assert [d["quest"]["id"] for d in view["discoveries"]] == [2]
        _assert_no_leak(view)

    async def test_gm_offer_card(self, db):
        await db.execute(text("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, avatar TEXT)"))
        await db.execute(text("INSERT INTO users (id, username) VALUES (1, 'ГМ'), (:u, 'Игрок')"), {"u": USER})
        await db.commit()
        await _riddle_quest(db, npc_id=None, active=False, source_type="personal")
        body = schemas.QuestAssignRequest(character_ids=[CHAR], mode="offer", ignore_requirements=False)
        out = await quest_assign.assign(db, 1, body, 1, main._accept_and_notify, AsyncMock())
        assert out["results"][0]["status"] == "offered", out
        offers = await quest_assign.list_offers(db, CHAR)
        assert len(offers["offers"]) == 1
        _assert_no_leak(offers)

    async def test_answer_responses_and_error_bodies(self, db):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 2})
        await _riddle_quest(db, 2, params={**RIDDLE, "max_attempts": 1})
        bodies = []
        async with _api(db) as c:
            bodies.append(await _answer(c, "Не то"))                           # 200 wrong
            bodies.append(await _answer(c, SECRET))                            # 429 too soon
            c.clock.now = T0 + timedelta(seconds=5)
            bodies.append(await _answer(c, SECRET.upper()))                    # 200 correct
            bodies.append(await _answer(c, SECRET))                            # 409 solved
            bodies.append(await _answer(c, "x", cq=2, oid=21))                 # 200 wrong, exhausted
            bodies.append(await _answer(c, SECRET, cq=2, oid=21))              # 409 exhausted
            bodies.append(await _answer(c, SECRET, cq=1, oid=21))              # 404 foreign objective
            bodies.append(await c.post("/locations/quests/1/objectives/11/answer",
                                       json={"character_id": CHAR, "answer": SECRET, "answers": [SECRET]}))  # 422
        assert [b.status_code for b in bodies] == [200, 429, 200, 409, 200, 409, 404, 422]
        for b in bodies[:-1]:
            _assert_no_leak(b.text)
        # the 422 echoes only what the client itself sent — never the stored answers of the objective
        assert SECRET_2 not in bodies[-1].text

    async def test_notifications_carry_no_answers(self, db):
        await _party_run(db, {**RIDDLE, "max_attempts": 1, "fail_on_exhaust": True})
        await _riddle_quest(db, 3, params=RIDDLE)
        await db.execute(text("UPDATE quest_objectives SET description = 'Назовите пароль' WHERE id = 31"))
        await db.commit()
        async with _api(db) as c:
            assert (await _answer(c, SECRET, cq=3, oid=31)).json()["correct"] is True
            transitions = c.transitions.await_args.args[0]
            assert (await _answer(c, "мимо")).json()["quest_failed"] is True
            failures = c.failures.await_args.args[0]
            ready = await quest_notify.build_transition_messages(db, transitions)
            failed = await quest_notify.build_failure_messages(db, failures)
        assert ready and failed
        _assert_no_leak(ready)
        _assert_no_leak(failed)
        _assert_no_leak(transitions)
        _assert_no_leak(failures)

    async def test_answers_and_guesses_never_logged(self, db, caplog):
        guess = "ДогадкаИгрока"
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 2, "fail_on_exhaust": True})
        await _riddle_quest(db, 2)
        caplog.set_level(logging.DEBUG)
        async with _api(db) as c:
            await _answer(c, guess)
            await _answer(c, guess)  # 429
            c.clock.now = T0 + timedelta(seconds=10)
            await _answer(c, guess)  # exhausted + failed
            await _answer(c, SECRET, cq=2, oid=21)  # correct
            await _answer(c, SECRET, cq=2, oid=21)  # 409
            await c.get("/locations/quests/active", params={"character_id": CHAR})
        assert caplog.records, "the verdict line is expected"
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert "Riddle answer" in logged
        for secret in (SECRET, SECRET_2, guess):
            assert secret.casefold() not in logged.casefold()


# ═══════════════════════════════════════════════════════════════════════════════ wrong answers

class TestWrongAnswerIsOpaque:

    @pytest.mark.parametrize("params", [RIDDLE, {**RIDDLE, "max_attempts": 3, "cooldown_minutes": 2}])
    async def test_full_body_identical_for_any_guess(self, db, params):
        guesses = ["Полночный ключ", "Полночныйклю", "полночныйключи", SECRET[::-1], "Звёздная",
                   "x" * 200, SQLI, XSS, "1", "Ключ"]
        for i in range(len(guesses)):
            await _riddle_quest(db, i + 1, params=params)
        bodies = set()
        async with _api(db) as c:
            for i, guess in enumerate(guesses):
                resp = await _answer(c, guess, cq=i + 1, oid=(i + 1) * 10 + 1)
                assert resp.status_code == 200, resp.text
                assert resp.json()["correct"] is False
                bodies.add(resp.content)
        assert len(bodies) == 1, bodies


# ═══════════════════════════════════════════════════════════════════════════════ brute force

class TestBruteForce:

    async def test_gap_boundary_and_429_keeps_state(self, db):
        await _riddle_quest(db)
        async with _api(db) as c:
            assert (await _answer(c, "нет")).status_code == 200
            c.clock.now = T0 + timedelta(seconds=4)
            soon = await _answer(c, SECRET)
            assert soon.status_code == 429
            _assert_no_leak(soon.text)
            assert (await _progress(db, 1))[2:] == (1, T0)  # no attempt, the clock was not moved
            c.clock.now = T0 + timedelta(seconds=5)
            assert (await _answer(c, "нет")).status_code == 200
            assert (await _progress(db, 1))[2:] == (2, T0 + timedelta(seconds=5))

    async def test_author_cooldown_429_does_not_extend(self, db):
        await _riddle_quest(db, params={**RIDDLE, "cooldown_minutes": 30})
        async with _api(db) as c:
            await _answer(c, "нет")
            for minutes in (1, 10, 29):
                c.clock.now = T0 + timedelta(minutes=minutes, seconds=59)
                assert (await _answer(c, SECRET)).status_code == 429
            assert (await _progress(db, 1))[2:] == (1, T0)
            c.clock.now = T0 + timedelta(minutes=30)
            assert (await _answer(c, SECRET)).json()["correct"] is True

    async def test_journal_retry_at_matches_the_gate(self, db):
        await _riddle_quest(db, params={**RIDDLE, "cooldown_minutes": 3})
        async with _api(db) as c:
            await _answer(c, "нет")
            c.clock.now = T0 + timedelta(minutes=1)
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
            assert entry["objectives"][0]["riddle"]["retry_at"].startswith("2026-12-13T12:03:00")
            c.clock.now = T0 + timedelta(minutes=3)
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
            assert entry["objectives"][0]["riddle"]["retry_at"] is None

    async def _race(self, db, rival_sql, rival_params):
        """A rival claim lands between the pre-check read and the conditional UPDATE (same DB, committed)."""
        real = quest_riddles._claim_row
        calls = {"n": 0}

        async def racing(session, progress_id):
            row = await real(session, progress_id)
            calls["n"] += 1
            if calls["n"] == 1:
                await session.execute(text(rival_sql), {"p": progress_id, **rival_params})
                await session.commit()
            return row
        return patch.object(quest_riddles, "_claim_row", racing)

    async def test_cap_enforced_by_the_update_itself(self, db):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 1})
        race = await self._race(db, "UPDATE character_quest_progress SET attempts_used = attempts_used + 1, "
                                    "last_attempt_at = :t WHERE id = :p", {"t": T0 - timedelta(hours=1)})
        async with _api(db) as c:
            with race:
                resp = await _answer(c, SECRET)
        assert (resp.status_code, resp.json()["detail"]) == (409, "Попытки закончились")
        assert (await _progress(db, 1))[:3] == (False, 0, 1)  # never 2, the right answer was not checked

    async def test_gap_enforced_by_the_update_itself(self, db):
        await _riddle_quest(db)
        race = await self._race(db, "UPDATE character_quest_progress SET attempts_used = attempts_used + 1, "
                                    "last_attempt_at = :t WHERE id = :p", {"t": T0})
        async with _api(db) as c:
            with race:
                resp = await _answer(c, SECRET)
        assert resp.status_code == 429
        assert (await _progress(db, 1))[:3] == (False, 0, 1)

    async def test_party_cap_shared_and_exhausted_for_everyone(self, db):
        await _party_run(db, {**RIDDLE, "max_attempts": 2})
        async with _api(db) as c:
            assert (await _answer(c, "нет")).json()["attempts_left"] == 1
        async with _api(db, who=_who(OTHER_USER), clock=_Clock(T0 + timedelta(seconds=5))) as c:
            last = (await _answer(c, "нет", cq=2, char=OTHER_CHAR)).json()
            assert (last["attempts_used"], last["attempts_left"], last["quest_failed"]) == (2, 0, False)
            c.clock.now = T0 + timedelta(hours=1)
            assert (await _answer(c, SECRET, cq=2, char=OTHER_CHAR)).json()["detail"] == "Попытки закончились"
        async with _api(db, clock=_Clock(T0 + timedelta(hours=1))) as c:
            over = await _answer(c, SECRET)
            assert (over.status_code, over.json()["detail"]) == (409, "Попытки закончились")
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
        assert entry["objectives"][0]["riddle"]["exhausted"] is True
        assert (await _progress(db, 1))[:3] == (False, 0, 2) and (await _progress(db, 2))[:3] == (False, 0, 2)
        assert (await status(db, 1), await status(db, 2)) == ("active", "active")

    async def test_member_claims_on_the_lowest_row(self, db):
        """Even when the higher row was tampered to look fresh, the claim row (lowest cq) decides."""
        await _party_run(db, {**RIDDLE, "max_attempts": 1})
        await db.execute(text("UPDATE character_quest_progress SET attempts_used = 1, last_attempt_at = :t "
                              "WHERE character_quest_id = 1"), {"t": T0 - timedelta(hours=1)})
        await db.commit()
        async with _api(db, who=_who(OTHER_USER)) as c:
            resp = await _answer(c, SECRET, cq=2, char=OTHER_CHAR)
        assert (resp.status_code, resp.json()["detail"]) == (409, "Попытки закончились")
        assert (await _progress(db, 2))[0] is False


# ═══════════════════════════════════════════════════════════════════════════════ scope

class TestScope:

    async def test_completed_quest_and_foreign_objective_same_404(self, db):
        await _riddle_quest(db)
        await _riddle_quest(db, 2)
        await db.execute(text("UPDATE character_quests SET status = 'completed' WHERE id = 2"))
        await _riddle_quest(db, 3, active=False)  # a riddle of a quest the character does not hold
        await db.commit()
        bodies = set()
        async with _api(db) as c:
            for cq, oid in ((2, 21), (1, 31), (3, 31), (-1, 11), (10 ** 12, 11), (1, 10 ** 12)):
                resp = await _answer(c, SECRET, cq=cq, oid=oid)
                assert resp.status_code == 404, (cq, oid, resp.text)
                bodies.add(resp.content)
        assert bodies == {'{"detail":"Загадка не найдена"}'.encode()}
        assert (await _progress(db, 1))[2] == 0

    async def test_no_token_is_401_and_nothing_spent(self, db):
        await _riddle_quest(db)
        async with _api(db, anonymous=True) as c:
            resp = await _answer(c, SECRET)
        assert resp.status_code == 401
        assert (await _progress(db, 1))[2] == 0

    async def test_foreign_character_403_spends_nothing(self, db):
        await _riddle_quest(db, char=OTHER_CHAR)
        async with _api(db) as c:  # USER owns CHAR, not OTHER_CHAR
            resp = await _answer(c, SECRET, char=OTHER_CHAR)
        assert resp.status_code == 403
        assert (await _progress(db, 1))[:3] == (False, 0, 0)

    @pytest.mark.parametrize("body", [
        {"character_id": CHAR},
        {"answer": "x"},
        {"character_id": CHAR, "answer": ""},
        {"character_id": CHAR, "answer": "x" * 201},
        {"character_id": CHAR, "answer": "x", "objective_id": 11},
        {"character_id": -1, "answer": "x"},
        {"character_id": CHAR, "answer": ["x"]},
    ])
    async def test_body_validation_422(self, db, body):
        await _riddle_quest(db)
        async with _api(db) as c:
            resp = await c.post("/locations/quests/1/objectives/11/answer", json=body)
        assert resp.status_code == 422
        assert (await _progress(db, 1))[2] == 0

    async def test_200_chars_accepted(self, db):
        await _riddle_quest(db, params={"answers": ["я" * 200]})
        async with _api(db) as c:
            resp = await _answer(c, "Я" * 200)
        assert resp.json()["correct"] is True


# ═══════════════════════════════════════════════════════════════════════════════ normalisation over HTTP

class TestNormalisation:

    @pytest.mark.parametrize("answers, guess, correct", [
        (["Полночный ключ"], "ПОЛНОЧНЫЙ КЛЮЧ", True),
        (["Полночный ключ"], "  полночный    ключ  ", True),
        (["Ёж"], "еж", True),
        (["еж"], "ЁЖ", True),
        (["Полночный ключ"], "«Полночный ключ»!?…", True),
        (["Полночный ключ"], "—Полночный ключ.", True),
        (["Полночный ключ"], "Полночныйключ", False),
        (["мост-ловушка"], "мост ловушка", False),
        (["мост-ловушка"], "Мост-Ловушка!", True),
        (["мост ловушка"], "мост-ловушка", False),
        (["Время", "Вечность", "Тень"], "тень", True),
        (["Время", "Вечность", "Тень"], "свет", False),
        (["ABC"], "ＡＢＣ", True),
        (["42"], "42.", True),
        (["42"], "４２", True),
        (["Полночный ключ"], "!!!", False),
    ])
    async def test_compare(self, db, answers, guess, correct):
        await _riddle_quest(db, params={"answers": answers})
        async with _api(db) as c:
            resp = await _answer(c, guess)
        assert resp.status_code == 200, resp.text
        assert resp.json()["correct"] is correct
        assert (await _progress(db, 1))[0] is correct

    async def test_verbatim_sqli_and_xss_answers(self, db):
        await _riddle_quest(db, params={"question": XSS, "answers": [SQLI, XSS]})
        async with _api(db) as c:
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
            assert entry["objectives"][0]["riddle"]["question"] == XSS
            wrong = await _answer(c, "' OR 1=1 --")
            assert wrong.json()["correct"] is False
            c.clock.now = T0 + timedelta(seconds=5)
            right = await _answer(c, SQLI)
        assert right.json()["correct"] is True
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1
        stored = json.loads(await scalar(db, "SELECT params FROM quest_objectives WHERE id = 11"))
        assert stored["answers"] == [SQLI, XSS]


# ═══════════════════════════════════════════════════════════════════════════════ correct answer

class TestCorrect:

    async def test_party_ready_for_every_member(self, db):
        await _party_run(db, RIDDLE)
        async with _api(db, who=_who(OTHER_USER)) as c:
            resp = await _answer(c, SECRET_2.replace("ё", "е"), cq=2, char=OTHER_CHAR)
            transitions = c.transitions.await_args.args[0]
            messages = await quest_notify.build_transition_messages(db, transitions)
        assert resp.json() == {"correct": True, "detail": "Верно!", "attempts_used": 1, "attempts_left": None,
                               "retry_at": None, "quest_failed": False}
        assert (await _progress(db, 1))[:2] == (True, 1) and (await _progress(db, 2))[:2] == (True, 1)
        assert sorted((m["user_id"], m["kind"]) for m in messages) == \
            [(USER, quest_notify.KIND_READY), (OTHER_USER, quest_notify.KIND_READY)]
        assert all("можно сдать" in m["message"] for m in messages)

    async def test_party_stage_advance_for_the_whole_run(self, db):
        await _party_run(db, RIDDLE, extra=[(12, "kill_mob_any", None, 1, False)])
        db.add(models.QuestStage(id=6, quest_id=1, title="Загадка", sort_order=0, next_stage_id=7))
        db.add(models.QuestStage(id=7, quest_id=1, title="Охота", sort_order=1, is_ending=True))
        await db.commit()
        await db.execute(text("UPDATE quest_objectives SET stage_id = 6 WHERE id = 11"))
        await db.execute(text("UPDATE quest_objectives SET stage_id = 7 WHERE id = 12"))
        await db.execute(text("UPDATE character_quests SET current_stage_id = 6"))
        await db.commit()
        async with _api(db) as c:
            assert (await _answer(c, SECRET)).json()["correct"] is True
            kinds = {t.get("kind") for t in c.transitions.await_args.args[0]}
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests WHERE current_stage_id = 7") == 2
        assert "stage" in kinds

    async def test_other_objectives_untouched_and_not_ready(self, db):
        await _riddle_quest(db, extra=[(12, "kill_mob_any", None, 2, False)])
        async with _api(db) as c:
            assert (await _answer(c, SECRET)).json()["correct"] is True
            messages = await quest_notify.build_transition_messages(db, c.transitions.await_args.args[0])
        assert await scalar(db, "SELECT current_count FROM character_quest_progress WHERE objective_id = 12") == 0
        assert [m["kind"] for m in messages] == [quest_notify.KIND_OBJECTIVE_DONE]


# ═══════════════════════════════════════════════════════════════════════════════ fail on exhaust

class TestFailOnExhaust:

    async def _exhaust(self, db, **cols):
        await _riddle_quest(db, active=True, params={**RIDDLE, "max_attempts": 1, "fail_on_exhaust": True}, **cols)
        async with _api(db) as c:
            resp = (await _answer(c, "нет")).json()
            failures = c.failures.await_args.args[0]
            messages = await quest_notify.build_failure_messages(db, failures)
            cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert resp["quest_failed"] is True
        return messages, cards

    async def test_retake_cooldown(self, db):
        messages, cards = await self._exhaust(db, retry_cooldown_minutes=60)
        [card] = cards
        assert card["player_status"] == quest_failure.PLAYER_STATUS_COOLDOWN
        [m] = messages
        assert "Загадка не разгадана" in m["message"] and "Взять снова можно после" in m["message"]

    async def test_final_failure(self, db):
        messages, cards = await self._exhaust(db, fail_is_final=True)
        assert cards[0]["player_status"] == quest_failure.PLAYER_STATUS_FAILED_FINAL
        assert "Задание закрыто навсегда." in messages[0]["message"]

    async def test_party_run_fails_whole_with_condition(self, db):
        await _party_run(db, {**RIDDLE, "max_attempts": 1, "fail_on_exhaust": True})
        async with _api(db, who=_who(OTHER_USER)) as c:
            resp = (await _answer(c, "нет", cq=2, char=OTHER_CHAR)).json()
        assert resp["quest_failed"] is True
        rows = (await db.execute(text("SELECT id, status, fail_reason, fail_text FROM character_quests "
                                      "ORDER BY id"))).fetchall()
        assert [tuple(r) for r in rows] == [(1, "failed", "condition", "Провал: Загадка не разгадана"),
                                            (2, "failed", "condition", "Провал: Загадка не разгадана")]
        async with _api(db, who=_who(OTHER_USER), clock=_Clock(T0 + timedelta(minutes=1))) as c:
            again = await _answer(c, SECRET, cq=2, char=OTHER_CHAR)
        assert (again.status_code, again.json()["detail"]) == (404, "Загадка не найдена")

    async def test_wrong_before_last_does_not_fail(self, db):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 3, "fail_on_exhaust": True})
        async with _api(db) as c:
            for i in range(2):
                c.clock.now = T0 + timedelta(seconds=10 * i)
                body = (await _answer(c, "нет")).json()
                assert body["quest_failed"] is False and body["detail"] == "Неверно"
            c.clock.now = T0 + timedelta(seconds=20)
            assert (await _answer(c, SECRET)).json()["correct"] is True  # the last attempt can still win
        assert await status(db, 1) == "active"


# ═══════════════════════════════════════════════════════════════════════════════ admin over HTTP

ADMIN = _who(1, "admin", ["quests:progress"])
MODERATOR = _who(2, "moderator", ["quests:progress"])
EDITOR = _who(3, "editor", [])


def _quest_body(params, **objective):
    obj = {"description": "Загадка", "objective_type": "riddle", "target_count": 1, "params": params}
    obj.update(objective)
    return {"npc_id": NPC, "title": "Загадка сфинкса", "objectives": [obj]}


class TestAdmin:

    @pytest.mark.parametrize("params", [
        {},
        {"answers": []},
        {"answers": [f"ответ{i}" for i in range(21)]},
        {"answers": ["x" * 201]},
        {"answers": ["ok"], "question": "q" * 1001},
        {"answers": ["ok"], "fail_on_exhaust": True},
        {"answers": ["ok"], "max_attempts": 0},
        {"answers": ["ok"], "cooldown_minutes": 0},
        {"answers": ["ok"], "secret": "x"},
        {"answers": ["...", "ok"]},
    ])
    async def test_create_422(self, db, params):
        async with _api(db, who=ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(params))
        assert resp.status_code == 422, resp.text
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0

    async def test_create_limits_ok_count_forced_and_staff_sees_params(self, db):
        params = {"question": "q" * 1000, "answers": [f"ответ{i}" for i in range(20)] + ["ОТВЕТ1"],
                  "max_attempts": 100, "cooldown_minutes": 10080, "fail_on_exhaust": True}
        async with _api(db, who=ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(params, target_count=9))
        assert resp.status_code == 200, resp.text
        [obj] = resp.json()["objectives"]
        assert obj["target_count"] == 1 and len(obj["params"]["answers"]) == 20  # «ОТВЕТ1» = duplicate
        assert obj["params"]["fail_on_exhaust"] is True

    async def test_admin_routes_need_staff(self, db):
        async with _api(db, who=_who(USER)) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body({"answers": ["a"]}))
        assert resp.status_code == 403

    async def test_editing_answers_keeps_solved_and_attempts_over_http(self, db):
        await _riddle_quest(db)
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1, "
                              "attempts_used = 2, last_attempt_at = :t"), {"t": T0})
        await db.commit()
        body = {"objectives": [{"id": 11, "description": "Загадка", "objective_type": "riddle",
                                "params": {"answers": ["Совсем другое"], "max_attempts": 1, "cooldown_minutes": 5,
                                           "fail_on_exhaust": True}}]}
        async with _api(db, who=ADMIN) as c:
            resp = await c.put("/locations/admin/quests/1", json=body)
        assert resp.status_code == 200, resp.text
        assert (await _progress(db, 1))[:3] == (True, 1, 2)
        assert await status(db, 1) == "active"

    async def test_open_riddle_edit_keeps_attempts(self, db):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 3})
        await db.execute(text("UPDATE character_quest_progress SET attempts_used = 2, last_attempt_at = :t"),
                         {"t": T0})
        await db.commit()
        await crud.update_quest(db, 1, {"objectives": [schemas.QuestObjectiveCreate(
            id=11, description="Загадка", objective_type="riddle", params={"answers": ["Новое"], "max_attempts": 5}
        ).dict()]})
        await db.commit()
        assert (await _progress(db, 1))[:3] == (False, 0, 2)
        async with _api(db, clock=_Clock(T0 + timedelta(minutes=1))) as c:
            assert (await _answer(c, SECRET)).json()["correct"] is False  # the old answer no longer counts
            c.clock.now = T0 + timedelta(minutes=2)
            assert (await _answer(c, "новое")).json()["correct"] is True

    async def test_other_type_to_riddle_resets(self, db):
        await quest(db, 1, [(11, "kill_mob_any", None, 3, False)])
        await db.execute(text("UPDATE character_quest_progress SET current_count = 3, is_completed = 1"))
        await db.commit()
        await crud.update_quest(db, 1, {"objectives": [schemas.QuestObjectiveCreate(
            id=11, description="Загадка", objective_type="riddle", params={"answers": ["a"]}).dict()]})
        await db.commit()
        assert (await _progress(db, 1)) == (False, 0, 0, None)
        assert await scalar(db, "SELECT target_count FROM quest_objectives WHERE id = 11") == 1

    @pytest.mark.parametrize("who, expected", [(ADMIN, 200), (MODERATOR, 200), (EDITOR, 403), (_who(USER), 403)])
    async def test_manual_tick_rbac_over_http(self, db, who, expected):
        await _riddle_quest(db, params={**RIDDLE, "max_attempts": 1})
        await db.execute(text("UPDATE character_quest_progress SET attempts_used = 1"))
        await db.commit()
        pid = await scalar(db, "SELECT id FROM character_quest_progress")
        async with _api(db, who=who) as c:
            resp = await c.post(f"/locations/admin/quests/progress/{pid}", json={"completed": True})
            if expected == 200:
                c.transitions.assert_awaited()
        assert resp.status_code == expected, resp.text
        assert (await _progress(db, 1))[0] is (expected == 200)
        if expected == 200:
            assert resp.json()["attempts_used"] == 1

    async def test_manual_untick_reopens(self, db):
        await _riddle_quest(db)
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1"))
        await db.commit()
        pid = await scalar(db, "SELECT id FROM character_quest_progress")
        async with _api(db, who=ADMIN) as c:
            resp = await c.post(f"/locations/admin/quests/progress/{pid}", json={"completed": False})
            assert resp.status_code == 200, resp.text
            assert (await _answer(c, SECRET)).status_code == 403  # admin does not own CHAR
        async with _api(db) as c:
            assert (await _answer(c, SECRET)).json()["correct"] is True

    async def test_admin_warning_in_list(self, db):
        await _riddle_quest(db, params={"answers": ["a"]})
        async with _api(db, who=ADMIN) as c:
            resp = await c.get("/locations/admin/quests")
        assert resp.status_code == 200, resp.text
        [item] = resp.json()
        assert crud.WARN_RIDDLE_NO_QUESTION in json.dumps(item, ensure_ascii=False)


# ═══════════════════════════════════════════════════════════════════════════════ events

class TestEventsNeverAdvance:

    @pytest.mark.parametrize("event_type", sorted(crud.QUEST_DIRECT_EVENTS | {"kill_mob", "defeat_npc", "collect",
                                                                              "deliver", "custom", "riddle"}))
    async def test_no_event_type_touches_a_riddle(self, db, event_type):
        await _riddle_quest(db)
        events = [{"character_id": CHAR, "event_type": event_type, "target_id": None, "increment": 5,
                   "meta": {"tier": "elite"}},
                  {"character_id": CHAR, "event_type": event_type, "target_id": 11, "increment": 1, "meta": None}]
        transitions: list = []
        await crud.process_quest_event_batch(db, None, events, transitions)
        await db.commit()
        assert (await _progress(db, 1))[:3] == (False, 0, 0)
        assert transitions == []

    async def test_internal_progress_update_refuses_a_riddle(self, db):
        """Reviewer guard: the internal progress route (X-Internal-Token) must not solve a riddle either —
        only the player's answer or a moderator tick does."""
        await _riddle_quest(db, extra=[(12, "custom", None, 2, False)])
        assert await crud.update_quest_progress(db, CHAR, 1, 11, 1) is None
        assert (await _progress(db, 1))[:3] == (False, 0, 0)
        # other objectives of the same quest still advance through the internal route
        result = await crud.update_quest_progress(db, CHAR, 1, 12, 1)
        assert result is not None and result["current_count"] == 1


# ═══════════════════════════════════════════════════════════════════════════════ books

class TestBookPages:

    async def _note(self, db, pages=None, description=None, linked=True, held=True):
        await db.execute(text("UPDATE items SET read_pages = :p, description = :d WHERE id = :i"),
                         {"p": json.dumps(pages, ensure_ascii=False) if pages is not None else None,
                          "d": description, "i": NOTE})
        if held:
            await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) "
                                  "VALUES (:c, :i, 1)"), {"c": CHAR, "i": NOTE})
        await db.commit()

    async def _read(self, db, who=None):
        async with _api(db, who=who) as c:
            return await c.get(f"/locations/quests/items/{NOTE}/read", params={"character_id": CHAR})

    @pytest.mark.parametrize("pages, description, expected, is_description", [
        (None, "Пыльный корешок", [{"title": None, "text": "Пыльный корешок"}], True),
        (None, None, [{"title": None, "text": "Текст не разобрать."}], False),
        ([], "Описание", [{"title": None, "text": "Описание"}], True),
        ([{"title": "Только заголовок", "text": "  "}], None, [{"title": None, "text": "Текст не разобрать."}], False),
        ({"text": "не список"}, "Описание", [{"title": None, "text": "Описание"}], True),
        ([{"title": "I", "text": "Раз"}, "мусор", {"text": "Два"}], "Описание",
         [{"title": "I", "text": "Раз"}, {"title": None, "text": "Два"}], False),
    ])
    async def test_pages_and_fallbacks(self, db, pages, description, expected, is_description):
        await self._note(db, pages, description)
        resp = await self._read(db)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["pages"], body["text_is_description"]) == (expected, is_description)
        assert body["quest"] is None and body["active_riddles"] == []

    async def test_fifty_pages_cap_and_verbatim_html(self, db):
        await self._note(db, [{"title": XSS, "text": f"{SQLI} {i}"} for i in range(60)])
        body = (await self._read(db)).json()
        assert len(body["pages"]) == schemas.READ_PAGES_MAX
        assert body["pages"][0] == {"title": XSS, "text": f"{SQLI} 0"}

    async def test_not_held_404_same_as_unknown(self, db):
        await self._note(db, [{"text": "секрет записки"}], held=False)
        a = await self._read(db)
        async with _api(db) as c:
            b = await c.get("/locations/quests/items/999999/read", params={"character_id": CHAR})
        assert a.status_code == b.status_code == 404 and a.content == b.content
        assert "секрет записки" not in a.text

    async def _book_quest(self, db, **cols):
        await _riddle_quest(db, source_type="item", npc_id=None, consume_source_item=False, **cols)
        db.add(models.QuestSourceItem(quest_id=1, item_id=NOTE))
        await db.commit()
        await self._note(db, [{"text": "Страница"}])

    async def test_active_riddles_only_open_ones_of_my_active_row(self, db):
        await self._book_quest(db, extra=[(12, "riddle", None, 1, False), (13, "kill_mob_any", None, 1, False)])
        await _set_params(db, 12, {"answers": ["a"]})
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1 "
                              "WHERE objective_id = 12"))
        await db.commit()
        body = (await self._read(db)).json()
        assert [(r["objective_id"], r["character_quest_id"]) for r in body["active_riddles"]] == [(11, 1)]

    async def test_no_active_riddles_for_inactive_overdue_or_other_stage(self, db):
        await self._book_quest(db)
        await db.execute(text("UPDATE character_quests SET status = 'failed'"))
        await db.commit()
        assert (await self._read(db)).json()["active_riddles"] == []
        await db.execute(text("UPDATE character_quests SET status = 'active', deadline_at = :t"),
                         {"t": T0 - timedelta(minutes=1)})
        await db.commit()
        with patch.object(quest_failure, "refresh_character", AsyncMock(return_value=[])):
            assert (await self._read(db)).json()["active_riddles"] == []
        await db.execute(text("UPDATE character_quests SET deadline_at = NULL"))
        db.add(models.QuestStage(id=6, quest_id=1, title="I", sort_order=0))
        db.add(models.QuestStage(id=7, quest_id=1, title="II", sort_order=1))
        await db.commit()
        await db.execute(text("UPDATE quest_objectives SET stage_id = 7 WHERE id = 11"))
        await db.execute(text("UPDATE character_quests SET current_stage_id = 6"))
        await db.commit()
        assert (await self._read(db)).json()["active_riddles"] == []

    async def test_other_characters_row_is_not_mine(self, db):
        await self._book_quest(db, char=OTHER_CHAR)
        body = (await self._read(db)).json()
        assert body["active_riddles"] == []

    async def test_unlinked_book_has_no_riddles_even_if_quest_is_active(self, db):
        await _riddle_quest(db)
        await self._note(db, [{"text": "Страница"}])
        body = (await self._read(db)).json()
        assert (body["quest"], body["active_riddles"]) == (None, [])

    async def test_book_answer_counts_like_the_journal(self, db):
        await self._book_quest(db)
        async with _api(db) as c:
            [riddle] = (await c.get(f"/locations/quests/items/{NOTE}/read",
                                    params={"character_id": CHAR})).json()["active_riddles"]
            resp = await _answer(c, SECRET, cq=riddle["character_quest_id"], oid=riddle["objective_id"])
            assert resp.json()["correct"] is True
            after = (await c.get(f"/locations/quests/items/{NOTE}/read", params={"character_id": CHAR})).json()
        assert after["active_riddles"] == []


# ═══════════════════════════════════════════════════════════════════════════════ migration 071

def _load(name):
    spec = importlib.util.spec_from_file_location(f"mig_{name}", os.path.join(VERSIONS_DIR, f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _migrate(conn, mod, direction="upgrade"):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


class TestMigration071:

    def test_single_head_and_chain(self):
        from alembic.script import ScriptDirectory
        from alembic.config import Config
        cfg = Config()
        cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
        script = ScriptDirectory.from_config(cfg)
        assert script.get_heads() == ["082_repeat_quest_deadlines"]  # FEAT-242 (082 repeat quest deadlines) moved the head
        rev = script.get_revision("071_riddle_attempts")
        assert rev.down_revision == "070_quest_assignments" and len(rev.revision) <= 32

    def test_upgrade_idempotent_and_downgrade(self, tmp_path):
        mod = _load("071_riddle_attempts")
        engine = create_engine(f"sqlite:///{tmp_path / 'm071.db'}")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE quest_objectives (id INTEGER PRIMARY KEY, objective_type TEXT, "
                              "params TEXT)"))
            conn.execute(text("CREATE TABLE character_quest_progress (id INTEGER PRIMARY KEY, "
                              "character_quest_id INTEGER, objective_id INTEGER, current_count INTEGER, "
                              "is_completed INTEGER)"))
            conn.execute(text("INSERT INTO character_quest_progress VALUES (1, 1, 1, 0, 0)"))
            conn.execute(text("INSERT INTO quest_objectives VALUES (1, 'riddle', :p), (2, 'kill_mob', '{}')"),
                         {"p": json.dumps(RIDDLE)})
        with engine.begin() as conn:
            _migrate(conn, mod)
        with engine.begin() as conn:
            _migrate(conn, mod)  # a repeated (half-applied) run changes nothing
            row = conn.execute(text("SELECT attempts_used, last_attempt_at FROM character_quest_progress")).first()
            assert tuple(row) == (0, None)
            conn.execute(text("INSERT INTO character_quest_progress (id, character_quest_id, objective_id, "
                              "current_count, is_completed) VALUES (2, 1, 2, 0, 0)"))
            assert conn.execute(text("SELECT attempts_used FROM character_quest_progress WHERE id = 2")).scalar() == 0
        with engine.begin() as conn:
            _migrate(conn, mod, "downgrade")
            _migrate(conn, mod, "downgrade")
            cols = {r[1] for r in conn.execute(text("PRAGMA table_info(character_quest_progress)"))}
            assert not ({"attempts_used", "last_attempt_at"} & cols)
            objs = conn.execute(text("SELECT id, objective_type, params FROM quest_objectives ORDER BY id")).fetchall()
            assert [tuple(o) for o in objs] == [(1, "custom", None), (2, "kill_mob", "{}")]
        engine.dispose()


# ═══════════════════════════════════════════════════════════════════════════════ regression

class TestRegression:

    async def test_other_types_journal_params_unchanged(self, db):
        await quest(db, 1, [(11, "rp_post", None, 1, False), (12, "kill_mob_tier", None, 2, False)])
        await _set_params(db, 11, {"min_chars": 300})
        await _set_params(db, 12, {"tier": "elite"})
        async with _api(db) as c:
            [entry] = (await c.get("/locations/quests/active", params={"character_id": CHAR})).json()
        objs = {o["objective_id"]: o for o in entry["objectives"]}
        assert objs[11]["params"] == {"min_chars": 300} and objs[12]["params"] == {"tier": "elite"}
        assert objs[11]["riddle"] is None and objs[12]["riddle"] is None

    async def test_custom_tick_still_works_and_events_still_advance_others(self, db):
        await quest(db, 1, [(11, "custom", None, 1, False), (12, "kill_mob_any", None, 1, False)])
        pid = await scalar(db, "SELECT id FROM character_quest_progress WHERE objective_id = 11")
        result = await crud.set_custom_objective_progress(db, pid, True)
        assert result["is_completed"] is True and result["attempts_used"] == 0
        await crud.process_quest_event_batch(db, None, [{"character_id": CHAR, "event_type": "kill_mob",
                                                         "target_id": 4, "increment": 1, "meta": None}], [])
        await db.commit()
        assert await scalar(db, "SELECT is_completed FROM character_quest_progress WHERE objective_id = 12") == 1

    async def test_answer_route_refuses_non_riddle_without_touching_it(self, db):
        await quest(db, 1, [(11, "custom", None, 1, False)])
        async with _api(db) as c:
            resp = await _answer(c, "что угодно")
        assert resp.status_code == 404
        assert (await _progress(db, 1))[:3] == (False, 0, 0)

    async def test_riddle_quest_turn_in_after_correct(self, db):
        from quest219_sqlite import turn_in
        await _riddle_quest(db, reward_currency=10)
        async with _api(db) as c:
            assert (await _answer(c, SECRET)).json()["correct"] is True
        with patch.object(crud, "_utcnow", _Clock(T0 + timedelta(minutes=1))):
            await turn_in(db, 1)
        assert await status(db, 1) == "completed"

    async def test_unsolved_riddle_blocks_turn_in(self, db):
        from fastapi import HTTPException
        from quest219_sqlite import turn_in
        await _riddle_quest(db)
        with pytest.raises(HTTPException) as err:
            await turn_in(db, 1)
        assert err.value.status_code in (400, 409)
        _assert_no_leak(json.dumps(err.value.detail, ensure_ascii=False, default=str))
        assert await status(db, 1) == "active"
