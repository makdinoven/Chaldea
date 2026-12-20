"""FEAT-253 QA (task #10) — «Сопроводить жителя» (`escort_npc` objectives) on the locations side.

Real aiosqlite harness (`quest219_sqlite`) + the `quest_escorts` table from `models` + the character-service
columns the escort reads (`npc_role`, `npc_follow_character_id`). character-service is replaced by `FakeCS`,
a stand-in that follows the CS contract (start sets the follow pointer, stop clears it and optionally sends the
NPC home) and writes through the SAME session as the code under test; a player move is simulated the way CS does
it (the player and his followers move in one commit, a jail move is not followed), then the real
`visit_location` batch route runs. Covered:

* objective schema (422 matrix) and the save-time reference checks + editor warnings;
* start: the location / quest / objective / stage state, idempotent restart, the NPC already escorted (also the
  unique-key race), CS refusals mapped, network error -> start_failed + owed stop, party leader rule, ownership,
  401 / 403 / 409 / 422 over HTTP;
* arrival: objective done (+ stage advance, party mirror), `on_success` stay / return, the NPC must be with the
  leader, NPC rows of the batch never count;
* SOFT ends: timeout, abandon, jail, admin fail, admin stage move, party leader change — the NPC goes home, the
  quest stays active (unless the admin failed it), a retry works and the timer restarts, the journal shows the
  last attempt, the leader gets an `escort` notice;
* HARD failure: NPC death / deletion -> quest failed with reason `escort` (non-penalising);
* admin / fate move (pointer cleared) -> attempt ends where the NPC stands, no failure;
* sweep: lost arrival, owed stop retried, stale `starting`, orphan pointers, deploy skew (no pointer column);
* journal block states and hints; `npc_attack` gate targets refused while escorted (409);
* migration 089 (chain, up / down / up on SQLite); security strings.
"""

import contextlib
import importlib.util
import json
import os
import sys
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import database  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_escort  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, OTHER_USER, USER, db, event_loop, quest,
    scalar, status,
)
from stage220_helpers import INJECTION, create_quest, obj, stage, staged_ids  # noqa: E402



T0 = datetime(2026, 12, 20, 12, 0, 0)
LOC_C = 3
NPC_MOB, NPC_GUARD, NPC_MERCHANT = 13, 14, 15
XSS = "<script>alert('x')</script>"
VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


# ------------------------------------------------------------------------------------------------- fixtures

class _Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture()
def clock(monkeypatch):
    c = _Clock(T0)
    monkeypatch.setattr(quest_escort, "_utcnow", c)
    monkeypatch.setattr(crud, "_utcnow", c)
    return c


class FakeCS:
    """character-service stand-in (`quest_escort.call_character_service`). Follows the CS contract on the shared
    `characters` table, writing through the code's own session; `forced` answers are returned first."""

    def __init__(self, db):
        self.db = db
        self.calls = []
        self.forced = []

    async def __call__(self, path, body):
        self.calls.append((path, dict(body)))
        if self.forced:
            return self.forced.pop(0)
        npc = (await self.db.execute(text(
            "SELECT current_location_id, npc_status, npc_follow_character_id, name FROM characters "
            "WHERE id = :n AND is_npc = 1"), {"n": body["npc_id"]})).first()
        if path == "start":
            if npc is None:
                return 404, {"detail": "Житель не найден"}
            if npc[1] == "dead":
                return 409, {"detail": "Житель погиб"}
            if npc[2] is not None and int(npc[2]) != int(body["character_id"]):
                return 409, {"detail": "Житель уже в пути с другим"}
            me = await scalar(self.db, "SELECT current_location_id FROM characters WHERE id = :c",
                              c=body["character_id"])
            if npc[2] is None and (me is None or npc[0] is None or int(me) != int(npc[0])):
                return 409, {"detail": "Житель в другой локации"}
            await self.db.execute(text("UPDATE characters SET npc_follow_character_id = :c WHERE id = :n"),
                                  {"c": body["character_id"], "n": body["npc_id"]})
            return 200, {"npc_id": body["npc_id"], "npc_name": npc[3], "home_location_id": npc[0],
                         "already": npc[2] is not None}
        if npc is None or npc[2] is None or int(npc[2]) != int(body["character_id"]):
            return 200, {"stopped": False, "returned": False, "reason": "not_following"}
        returned = False
        home = body.get("return_location_id")
        if home and npc[1] == "alive" and npc[0] != home:
            await self.db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :n"),
                                  {"l": home, "n": body["npc_id"]})
            returned = True
        await self.db.execute(text("UPDATE characters SET npc_follow_character_id = NULL WHERE id = :n"),
                              {"n": body["npc_id"]})
        return 200, {"stopped": True, "returned": returned, "reason": None}

    def stops(self):
        return [b for p, b in self.calls if p == "stop"]

    def starts(self):
        return [b for p, b in self.calls if p == "start"]


def _same_session(db):
    @contextlib.asynccontextmanager
    async def _factory():
        yield db
    return _factory


@pytest_asyncio.fixture()
async def edb(db, clock, monkeypatch):
    """Harness + `quest_escorts` + CS columns + a third location + mob / guard / merchant NPCs; CS faked, the
    notice side effects recorded (never the container's MySQL / RabbitMQ)."""
    conn = await db.connection()
    await conn.run_sync(lambda c: models.QuestEscort.__table__.create(c))
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_follow_character_id INTEGER"))
    await db.execute(text("INSERT INTO Locations (id, name) VALUES (:l, 'Пристань')"), {"l": LOC_C})
    await db.execute(text(
        "INSERT INTO characters (id, name, is_npc, current_location_id, npc_status, npc_role) VALUES "
        "(:m, 'Волк', 1, :la, 'alive', 'mob'), (:g, 'Стражник Отто', 1, :la, 'alive', 'guard'), "
        "(:t, 'Торговка Ида', 1, :la, 'alive', 'merchant')"),
        {"m": NPC_MOB, "g": NPC_GUARD, "t": NPC_MERCHANT, "la": LOC_A})
    await db.commit()
    fake = FakeCS(db)
    monkeypatch.setattr(quest_escort, "call_character_service", fake)
    monkeypatch.setattr(database, "async_session", _same_session(db))
    published = []

    async def _publish(user_id, message, character_id, quest_id, kind, extra=None):
        published.append({"uid": user_id, "message": message, "character_id": character_id,
                          "quest_id": quest_id, "kind": kind})

    monkeypatch.setattr(quest_notify, "_publish", _publish)
    monkeypatch.setattr(quest_notify, "notify_failures", AsyncMock())
    monkeypatch.setattr(quest_notify, "notify_transitions", AsyncMock())
    db.info["cs"], db.info["published"] = fake, published
    yield db


def _cs(db) -> FakeCS:
    return db.info["cs"]


def _who(uid=USER, role="user", permissions=()):
    return UserRead(id=uid, username=f"u{uid}", role=role, permissions=list(permissions))


@contextlib.asynccontextmanager
async def _api(db, who=None, anonymous=False):
    async def _session():
        yield db

    overrides = {get_db: _session}
    if not anonymous:
        who = who or _who()
        overrides[get_current_user_via_http] = lambda: who
        overrides[main.get_optional_user] = lambda: who
    main.app.dependency_overrides.update(overrides)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
            yield c
    finally:
        for key in overrides:
            main.app.dependency_overrides.pop(key, None)


# ------------------------------------------------------------------------------------------------- seeding

async def _escort_quest(db, qid=1, *, npc=NPC, dest=LOC_B, limit=60, on_success="stay", char=CHAR, active=True,
                        extra=(), **cols):
    """Quest `qid` (cq id = qid when active) with an open escort objective `qid*10+1` [+ extra objectives]."""
    oid = qid * 10 + 1
    await quest(db, qid, [(oid, "escort_npc", dest, 1, False), *extra], char=char, active=active, **cols)
    await db.execute(text("UPDATE quest_objectives SET target_npc_id = :n, params = :p WHERE id = :o"),
                     {"n": npc, "p": json.dumps({"time_limit_minutes": limit, "on_success": on_success}), "o": oid})
    await db.commit()
    return oid


async def _party(db, qid=1, oid=11, leader=CHAR, member=OTHER_CHAR):
    """Turn quest `qid` (cq `qid` of `leader`) into a party run with `member` (cq 900)."""
    await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                          "VALUES (900, :c, :q, 'active')"), {"c": member, "q": qid})
    await db.execute(text("INSERT INTO character_quest_progress (character_quest_id, objective_id, current_count, "
                          "is_completed) VALUES (900, :o, 0, 0)"), {"o": oid})
    await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"),
                     {"l": leader})
    for cid in (leader, member):
        await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                              "VALUES (1, :c, :lead, 'accepted')"), {"c": cid, "lead": int(cid == leader)})
    await db.execute(text("INSERT INTO quest_party_runs (id, quest_id, party_id, leader_character_id, status, "
                          "created_at) VALUES (1, :q, 1, :l, 'active', :now)"), {"q": qid, "l": leader, "now": T0})
    await db.execute(text("UPDATE character_quests SET party_run_id = 1 WHERE id IN (:a, 900)"), {"a": qid})
    await db.commit()


async def _start(db, cq=1, oid=11, char=CHAR):
    return await quest_escort.start(db, char, cq, oid)


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _move(db, loc, char=CHAR, *, jail=False, event=True):
    """What character-service does on a player move: the player and (unless it is a jail move) his followers in
    one commit, then the `visit_location` batch to this service."""
    await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": loc, "c": char})
    if jail:
        await db.execute(text("UPDATE characters SET jailed_until = :u WHERE id = :c"),
                         {"u": T0 + timedelta(days=1), "c": char})
    else:
        await db.execute(text(
            "UPDATE characters SET current_location_id = :l WHERE is_npc = 1 AND npc_status = 'alive' "
            "AND npc_follow_character_id = :c"), {"l": loc, "c": char})
    await db.commit()
    if not event:
        return None
    tasks = BackgroundTasks()
    body = schemas.QuestProgressBatchRequest(
        events=[{"character_id": char, "event_type": "visit_location", "target_id": loc}])
    return await main.auto_progress_quests_batch_internal(body, tasks, session=db)


async def _escorts(db):
    return [dict(r) for r in (await db.execute(text(
        "SELECT id, character_quest_id, objective_id, quest_id, party_run_id, npc_id, leader_character_id, "
        "home_location_id, destination_location_id, status, end_reason, started_at, deadline_at, ended_at, "
        "returned_home, stop_pending, active_slot FROM quest_escorts ORDER BY id"))).mappings().all()]


async def _npc(db, npc=NPC):
    row = (await db.execute(text(
        "SELECT current_location_id, npc_status, npc_follow_character_id FROM characters WHERE id = :n"),
        {"n": npc})).first()
    return None if row is None else (row[0], row[1], row[2])


async def _progress(db, cq, oid=11):
    row = (await db.execute(text(
        "SELECT is_completed, current_count FROM character_quest_progress WHERE character_quest_id = :c "
        "AND objective_id = :o"), {"c": cq, "o": oid})).first()
    return None if row is None else (bool(row[0]), int(row[1]))


async def _journal_block(db, char=CHAR, qid=1, oid=11):
    for q in await crud.get_active_quests(db, char):
        if q["quest_id"] == qid:
            for o in q["objectives"]:
                if o["objective_id"] == oid:
                    return o["escort"]
    return None


async def _sweep(db, now=None):
    await quest_escort.sweep_step(_same_session(db), now=now)
    await db.commit()


def _dt(value):
    return crud._as_datetime(value)


# ═══════════════════════════════════════════════════════════════════════════════ objective schema

def _objective(**kw):
    data = {"description": "Сопроводить Наставника", "objective_type": "escort_npc", "target_id": LOC_B,
            "target_npc_id": NPC, "params": {"time_limit_minutes": 60}}
    data.update(kw)
    return schemas.QuestObjectiveCreate(**data)


class TestObjectiveSchema:

    def test_defaults_and_forced_count(self):
        o = _objective(target_count=5)
        assert o.target_count == 1
        assert o.params == {"time_limit_minutes": 60, "on_success": "stay"}
        assert _objective(params={"time_limit_minutes": 10, "on_success": "return"}).params["on_success"] == "return"
        assert _objective(params={"time_limit_minutes": 7 * 24 * 60}).params["time_limit_minutes"] == 10080

    @pytest.mark.parametrize("kw", [
        {"target_id": None},                                               # destination required
        {"target_npc_id": None},                                           # NPC required
        {"params": None},                                                  # time limit required
        {"params": {}},
        {"params": {"on_success": "stay"}},
        {"params": {"time_limit_minutes": 9}},                             # < 10
        {"params": {"time_limit_minutes": 10081}},                         # > 7 days
        {"params": {"time_limit_minutes": 0}},
        {"params": {"time_limit_minutes": -5}},
        {"params": {"time_limit_minutes": "abc"}},
        {"params": {"time_limit_minutes": INJECTION}},
        {"params": {"time_limit_minutes": 60, "on_success": "vanish"}},
        {"params": {"time_limit_minutes": 60, "on_success": XSS}},
        {"params": {"time_limit_minutes": 60, "min_chars": 300}},          # a foreign key
        {"params": "60"},
    ])
    def test_invalid_422(self, kw):
        with pytest.raises(ValidationError):
            _objective(**kw)

    def test_target_npc_only_for_deliver_and_escort(self):
        with pytest.raises(ValidationError):
            schemas.QuestObjectiveCreate(description="x", objective_type="visit_location", target_id=LOC_B,
                                         target_npc_id=NPC)

    def test_type_lists(self):
        assert "escort_npc" in schemas.QUEST_OBJECTIVE_TYPES
        assert "escort_npc" in schemas.QUEST_OBJECTIVE_TARGET_REQUIRED
        assert schemas.QUEST_OBJECTIVE_PARAM_KEYS["escort_npc"] == {"time_limit_minutes", "on_success"}
        assert "escort_npc" in crud.QUEST_EVENTS_IGNORED                 # never advanced by generic events

    async def test_save_time_checks(self, edb):
        async def _save(**kw):
            return await _refused(create_quest(edb, None, [obj("escort_npc", None, target=kw.pop("dest", LOC_B),
                                                               target_npc_id=kw.pop("npc", NPC),
                                                               params={"time_limit_minutes": 60})],
                                               title="Побег"))
        code, detail = await _save(npc=NPC_GUARD)
        assert code == 422 and "Стражника или моба" in json.dumps(detail, ensure_ascii=False)
        code, detail = await _save(npc=NPC_MOB)
        assert code == 422 and "Стражника или моба" in json.dumps(detail, ensure_ascii=False)
        code, detail = await _save(npc=CHAR)                                # a player, not an NPC
        assert code == 422 and "Житель не найден" in json.dumps(detail, ensure_ascii=False)
        code, detail = await _save(npc=999_999)
        assert code == 422 and "Житель не найден" in json.dumps(detail, ensure_ascii=False)
        code, _ = await _save(dest=999_999)                                 # unknown destination
        assert code == 422
        assert await scalar(edb, "SELECT COUNT(*) FROM quests WHERE title = 'Побег'") == 0

    async def test_one_escort_per_stage(self, edb):
        two = [obj("escort_npc", None, target=LOC_B, target_npc_id=NPC, params={"time_limit_minutes": 60}),
               obj("escort_npc", None, target=LOC_C, target_npc_id=NPC_B, params={"time_limit_minutes": 60},
                   description="второй")]
        code, detail = await _refused(create_quest(edb, None, two, title="Два"))
        assert code == 422 and "не больше одной задачи сопровождения" in json.dumps(detail, ensure_ascii=False)
        # different stages are fine
        staged = [obj("escort_npc", 0, target=LOC_B, target_npc_id=NPC, params={"time_limit_minutes": 60}),
                  obj("escort_npc", 1, target=LOC_C, target_npc_id=NPC_B, params={"time_limit_minutes": 60},
                      description="второй")]
        qid = await create_quest(edb, [stage("Туда"), stage("Обратно", True)], staged, title="Два этапа")
        assert qid

    async def test_valid_save_and_editor_warnings(self, edb):
        qid = await create_quest(edb, None, [obj("escort_npc", None, target=LOC_B, target_npc_id=NPC_MERCHANT,
                                                 params={"time_limit_minutes": 30, "on_success": "return"})],
                                 title="Ярмарка")
        row = (await edb.execute(text("SELECT target_npc_id, target_id, target_count, params FROM quest_objectives "
                                      "WHERE quest_id = :q"), {"q": qid})).first()
        assert (row[0], row[1], row[2]) == (NPC_MERCHANT, LOC_B, 1)
        assert json.loads(row[3]) == {"time_limit_minutes": 30, "on_success": "return"}
        hints = (await quest_escort.admin_warnings(edb, [qid]))[qid]
        assert any("торговец" in h for h in hints)
        assert any("один на весь мир" in h for h in hints)                # personal quest

    async def test_warnings_dead_unplaced_at_destination(self, edb):
        await _escort_quest(edb, 1, npc=NPC_DEAD, active=False)
        await _escort_quest(edb, 2, npc=NPC_UNPLACED, active=False)
        await _escort_quest(edb, 3, npc=NPC, dest=LOC_A, active=False)
        w = await quest_escort.admin_warnings(edb, [1, 2, 3])
        assert any("мёртв" in h for h in w[1])
        assert any("не стоит ни в одной локации" in h for h in w[2])
        assert any("уже стоит в месте назначения" in h for h in w[3])


# ═══════════════════════════════════════════════════════════════════════════════ start

class TestStart:

    async def test_start_happy_path(self, edb):
        await _escort_quest(edb, limit=90)
        out = await _start(edb)
        assert out["detail"] == "«Наставник» идёт с вами"
        block = out["escort"]
        assert block["state"] == "active" and block["leader_character_id"] == CHAR
        assert block["can_start"] is False
        [e] = await _escorts(edb)
        assert (e["status"], e["home_location_id"], e["destination_location_id"], e["leader_character_id"]) == \
            ("active", LOC_A, LOC_B, CHAR)
        assert _dt(e["deadline_at"]) == T0 + timedelta(minutes=90)
        assert e["active_slot"] == 1 and not e["stop_pending"]
        assert await _npc(edb) == (LOC_A, "alive", CHAR)
        assert _cs(edb).starts() == [{"npc_id": NPC, "character_id": CHAR}]

    async def test_same_leader_again_is_idempotent(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        out = await _start(edb)
        assert out["detail"] == "Житель уже идёт с вами"
        assert len(await _escorts(edb)) == 1
        assert len(_cs(edb).starts()) == 1

    async def test_not_found_variants(self, edb):
        await _escort_quest(edb, extra=[(12, "custom", None, 1, False)])
        await _escort_quest(edb, 2, char=OTHER_CHAR)
        assert await _refused(_start(edb, 1, 12)) == (404, "Задача сопровождения не найдена")  # not an escort
        assert await _refused(_start(edb, 2, 21)) == (404, "Задача сопровождения не найдена")  # foreign row
        assert await _refused(_start(edb, 1, 21)) == (404, "Задача сопровождения не найдена")  # other quest's obj
        assert await _refused(_start(edb, 999, 11)) == (404, "Задача сопровождения не найдена")
        await edb.execute(text("UPDATE character_quests SET status = 'failed' WHERE id = 1"))
        await edb.commit()
        assert await _refused(_start(edb)) == (404, "Задача сопровождения не найдена")         # inactive
        assert _cs(edb).calls == [] and await _escorts(edb) == []

    async def test_overdue_row_is_not_startable(self, edb):
        await _escort_quest(edb)
        await edb.execute(text("UPDATE character_quests SET deadline_at = :d WHERE id = 1"),
                          {"d": T0 - timedelta(minutes=1)})
        await edb.commit()
        assert (await _refused(_start(edb)))[0] == 404

    async def test_objective_on_another_stage_is_404(self, edb):
        qid = await create_quest(edb, [stage("Сборы"), stage("Побег"), stage("Финал", True)],
                                 [obj("custom", 0, description="Собраться"),
                                  obj("escort_npc", 1, target=LOC_B, target_npc_id=NPC, description="Довести",
                                      params={"time_limit_minutes": 60})], title="Отречение")
        cq = (await crud.accept_quest(edb, qid, CHAR)).id
        _stages, objs = await staged_ids(edb, qid)
        assert await _refused(_start(edb, cq, objs["Довести"])) == (404, "Задача сопровождения не найдена")

    async def test_completed_objective_409(self, edb):
        await _escort_quest(edb)
        await edb.execute(text("UPDATE character_quest_progress SET is_completed = 1, current_count = 1"))
        await edb.commit()
        assert await _refused(_start(edb)) == (409, "Житель уже доставлен")

    async def test_npc_already_escorted_by_another_player(self, edb):
        await _escort_quest(edb, 1)
        await _escort_quest(edb, 2, char=OTHER_CHAR)
        await _start(edb, 2, 21, char=OTHER_CHAR)
        assert await _refused(_start(edb)) == (409, "Житель уже в пути с другим")
        rows = await _escorts(edb)
        assert len(rows) == 1 and rows[0]["leader_character_id"] == OTHER_CHAR
        assert await _npc(edb) == (LOC_A, "alive", OTHER_CHAR)

    async def test_unique_key_race_is_409(self, edb):
        """A rival `starting` claim for the same NPC slipped in (no row of ours yet) -> the INSERT loses."""
        await _escort_quest(edb, 1)
        await edb.execute(text(
            "INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, npc_id, leader_character_id, "
            "destination_location_id, status, started_at) VALUES (77, 771, 77, :n, :c, :d, 'starting', :t)"),
            {"n": NPC, "c": OTHER_CHAR, "d": LOC_B, "t": T0})
        await edb.commit()
        assert await _refused(_start(edb)) == (409, "Житель уже в пути с другим")
        assert _cs(edb).calls == []
        assert len(await _escorts(edb)) == 1

    async def test_second_live_attempt_of_the_same_objective_blocked(self, edb):
        await _escort_quest(edb, 1)
        await _party(edb)
        await _start(edb)
        # the member's row is in the same run: the run key finds the leader's live attempt
        assert await _refused(_start(edb, 900, 11, char=OTHER_CHAR)) == (403, "Вести жителя может только лидер отряда")

    @pytest.mark.parametrize("answer,code,detail", [
        ((409, {"detail": "Житель сейчас в бою"}), 409, "Житель сейчас в бою"),
        ((409, {"detail": "Персонаж в тюрьме — осталось 3 ч"}), 409, "Персонаж в тюрьме — осталось 3 ч"),
        ((404, {"detail": "Житель не найден"}), 404, "Житель не найден"),
        ((409, None), 409, "Не удалось взять жителя с собой — попробуйте позже"),
        ((409, {"detail": {"nested": 1}}), 409, "Не удалось взять жителя с собой — попробуйте позже"),
    ])
    async def test_cs_refusal_removes_the_claim(self, edb, answer, code, detail):
        await _escort_quest(edb)
        _cs(edb).forced.append(answer)
        assert await _refused(_start(edb)) == (code, detail)
        assert await _escorts(edb) == []
        assert await _npc(edb) == (LOC_A, "alive", None)
        # a refusal leaves no trace: the next start works
        out = await _start(edb)
        assert out["escort"]["state"] == "active"

    async def test_player_elsewhere_refused_by_cs(self, edb):
        await _escort_quest(edb)
        await edb.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_C, "c": CHAR})
        await edb.commit()
        assert await _refused(_start(edb)) == (409, "Житель в другой локации")
        assert await _escorts(edb) == []

    async def test_dead_npc_refused_by_cs(self, edb):
        await _escort_quest(edb, npc=NPC_DEAD)
        assert await _refused(_start(edb)) == (409, "Житель погиб")
        assert await _escorts(edb) == []

    @pytest.mark.parametrize("answer", [(0, None), (500, {"detail": "boom"}), (502, None)])
    async def test_network_error_owes_a_stop(self, edb, answer):
        await _escort_quest(edb)
        _cs(edb).forced.append(answer)
        assert await _refused(_start(edb)) == (502, "Не удалось взять жителя с собой — попробуйте позже")
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"], bool(e["stop_pending"]), e["active_slot"]) == \
            ("failed", "start_failed", True, None)
        # the sweep pays the owed stop (no move: the home is unknown) and the player may start again
        await _sweep(edb)
        assert not (await _escorts(edb))[0]["stop_pending"]
        assert _cs(edb).stops()[-1] == {"npc_id": NPC, "character_id": CHAR, "return_location_id": None}
        assert (await _start(edb))["escort"]["state"] == "active"


class TestStartRoute:
    URL = "/locations/quests/escort/start"

    async def test_over_http(self, edb):
        await _escort_quest(edb)
        async with _api(edb) as c:
            r = await c.post(self.URL, json={"character_id": CHAR, "character_quest_id": 1, "objective_id": 11})
        assert r.status_code == 200, r.text
        assert r.json()["escort"]["state"] == "active"
        assert r.json()["escort"]["deadline_at"]

    async def test_anonymous_401(self, edb):
        await _escort_quest(edb)
        async with _api(edb, anonymous=True) as c:
            r = await c.post(self.URL, json={"character_id": CHAR, "character_quest_id": 1, "objective_id": 11})
        assert r.status_code == 401
        assert await _escorts(edb) == []

    async def test_foreign_character_403(self, edb):
        await _escort_quest(edb)
        async with _api(edb, who=_who(OTHER_USER)) as c:
            r = await c.post(self.URL, json={"character_id": CHAR, "character_quest_id": 1, "objective_id": 11})
        assert r.status_code == 403
        assert await _escorts(edb) == [] and _cs(edb).calls == []

    async def test_activity_locked_409(self, edb):
        await _escort_quest(edb)
        with patch.object(main, "check_not_activity_locked",
                          AsyncMock(side_effect=HTTPException(409, "Персонаж в подземелье"))):
            async with _api(edb) as c:
                r = await c.post(self.URL, json={"character_id": CHAR, "character_quest_id": 1, "objective_id": 11})
        assert r.status_code == 409 and r.json()["detail"] == "Персонаж в подземелье"
        assert await _escorts(edb) == []

    @pytest.mark.parametrize("body", [
        {},
        {"character_id": CHAR, "character_quest_id": 1},
        {"character_id": 0, "character_quest_id": 1, "objective_id": 11},
        {"character_id": CHAR, "character_quest_id": -1, "objective_id": 11},
        {"character_id": CHAR, "character_quest_id": 1, "objective_id": INJECTION},
        {"character_id": XSS, "character_quest_id": 1, "objective_id": 11},
    ])
    async def test_bad_body_422(self, edb, body):
        await _escort_quest(edb)
        async with _api(edb) as c:
            r = await c.post(self.URL, json=body)
        assert r.status_code == 422
        assert await _escorts(edb) == []
        assert await scalar(edb, "SELECT COUNT(*) FROM quests") == 1         # nothing dropped


# ═══════════════════════════════════════════════════════════════════════════════ follow + arrival

class TestArrival:

    async def test_walk_follow_and_arrival_stay(self, edb):
        await _escort_quest(edb, dest=LOC_C, extra=[(12, "custom", None, 1, False)])
        await _start(edb)
        await _move(edb, LOC_B)                                              # an intermediate stop
        assert await _npc(edb) == (LOC_B, "alive", CHAR)
        assert (await _escorts(edb))[0]["status"] == "active"
        assert await _progress(edb, 1) == (False, 0)
        await _move(edb, LOC_C)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"], bool(e["stop_pending"]), bool(e["returned_home"])) == \
            ("arrived", "arrived", False, False)
        assert await _progress(edb, 1) == (True, 1)
        assert await _npc(edb) == (LOC_C, "alive", None)                     # stays, pointer cleared
        assert _cs(edb).stops() == [{"npc_id": NPC, "character_id": CHAR, "return_location_id": None}]
        assert await status(edb, 1) == "active"                              # the custom objective is still open

    async def test_arrival_on_success_return(self, edb):
        await _escort_quest(edb, on_success="return")
        await _start(edb)
        await _move(edb, LOC_B)
        [e] = await _escorts(edb)
        assert e["status"] == "arrived" and bool(e["returned_home"]) is True
        assert await _npc(edb) == (LOC_A, "alive", None)
        assert _cs(edb).stops() == [{"npc_id": NPC, "character_id": CHAR, "return_location_id": LOC_A}]

    async def test_npc_left_behind_does_not_count(self, edb):
        """The NPC did not follow (e.g. the move was not seen by CS) -> no arrival; the leader comes back for it."""
        await _escort_quest(edb)
        await _start(edb)
        await edb.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_B, "c": CHAR})
        await edb.commit()
        await main.auto_progress_quests_batch_internal(schemas.QuestProgressBatchRequest(
            events=[{"character_id": CHAR, "event_type": "visit_location", "target_id": LOC_B}]),
            BackgroundTasks(), session=edb)
        assert (await _escorts(edb))[0]["status"] == "active"
        assert await _progress(edb, 1) == (False, 0)

    async def test_npc_events_never_count(self, edb):
        """Only the leader's arrival completes; a visit_location event of the NPC itself is ignored."""
        await _escort_quest(edb)
        await _start(edb)
        await main.auto_progress_quests_batch_internal(schemas.QuestProgressBatchRequest(
            events=[{"character_id": NPC, "event_type": "visit_location", "target_id": LOC_B}]),
            BackgroundTasks(), session=edb)
        assert (await _escorts(edb))[0]["status"] == "active"

    async def test_generic_events_never_advance_escort(self, edb):
        await _escort_quest(edb)
        await main.auto_progress_quests_batch_internal(schemas.QuestProgressBatchRequest(
            events=[{"character_id": CHAR, "event_type": "visit_location", "target_id": LOC_B}]),
            BackgroundTasks(), session=edb)
        assert await _progress(edb, 1) == (False, 0)                         # no escort running -> nothing

    async def test_jail_move_not_followed_then_soft_end(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_C, jail=True)
        assert await _npc(edb) == (LOC_A, "alive", CHAR)                     # did not walk into prison
        await _sweep(edb)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("failed", "jailed")
        assert await status(edb, 1) == "active"
        assert await _npc(edb) == (LOC_A, "alive", None)
        assert _cs(edb).stops()[-1]["return_location_id"] == LOC_A

    async def test_staged_arrival_advances_the_stage(self, edb):
        qid = await create_quest(edb, [stage("Побег"), stage("Финал", True)],
                                 [obj("escort_npc", 0, target=LOC_B, target_npc_id=NPC, description="Довести",
                                      params={"time_limit_minutes": 60}),
                                  obj("custom", 1, description="Отчитаться")], title="Отречение")
        cq = (await crud.accept_quest(edb, qid, CHAR)).id
        stages, objs = await staged_ids(edb, qid)
        assert await scalar(edb, "SELECT current_stage_id FROM character_quests WHERE id = :c", c=cq) == \
            stages["Побег"]
        await _start(edb, cq, objs["Довести"])
        await _move(edb, LOC_B)
        assert await scalar(edb, "SELECT current_stage_id FROM character_quests WHERE id = :c", c=cq) == \
            stages["Финал"]
        assert (await _escorts(edb))[0]["status"] == "arrived"


# ═══════════════════════════════════════════════════════════════════════════════ soft ends + retry

class TestSoftEnds:

    async def test_timeout_returns_home_and_retry_restarts_timer(self, edb, clock):
        await _escort_quest(edb, limit=30)
        await _start(edb)
        await _move(edb, LOC_C)
        assert await _npc(edb) == (LOC_C, "alive", CHAR)
        clock.now = T0 + timedelta(minutes=31)
        await _sweep(edb, now=clock.now)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"], bool(e["returned_home"]), bool(e["stop_pending"])) == \
            ("failed", "timeout", True, False)
        assert await _npc(edb) == (LOC_A, "alive", None)                     # home
        assert await status(edb, 1) == "active"                              # SOFT
        notices = edb.info["published"]
        assert len(notices) == 1 and notices[0]["kind"] == "escort" and notices[0]["uid"] == USER
        assert "время сопровождения вышло" in notices[0]["message"] and "не провалено" in notices[0]["message"]
        # the journal explains the retry
        await _move(edb, LOC_A, event=False)
        block = await _journal_block(edb)
        assert block["state"] == "waiting" and block["can_start"] is True
        assert block["last_attempt_text"] == "Прошлая попытка: время сопровождения вышло — «Наставник» вернулся домой"
        # retry: a fresh attempt with a fresh deadline
        clock.now = T0 + timedelta(minutes=45)
        await _start(edb)
        rows = await _escorts(edb)
        assert len(rows) == 2 and rows[1]["status"] == "active"
        assert _dt(rows[1]["deadline_at"]) == T0 + timedelta(minutes=75)
        await _move(edb, LOC_B)
        assert (await _escorts(edb))[1]["status"] == "arrived"
        assert await _progress(edb, 1) == (True, 1)

    async def test_not_yet_due_is_kept(self, edb, clock):
        await _escort_quest(edb, limit=30)
        await _start(edb)
        await _sweep(edb, now=T0 + timedelta(minutes=29))
        assert (await _escorts(edb))[0]["status"] == "active"

    async def test_lazy_reconcile_on_player_read(self, edb, clock):
        """The leader's own paths reconcile too (no sweep needed)."""
        await _escort_quest(edb, limit=10)
        await _start(edb)
        clock.now = T0 + timedelta(minutes=11)
        await main._refresh_quests(edb, CHAR)
        assert (await _escorts(edb))[0]["end_reason"] == "timeout"

    async def test_abandon_returns_home_quest_gone(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_C)
        async with _api(edb) as c:
            r = await c.post("/locations/quests/1/abandon", json={"character_id": CHAR})
        assert r.status_code == 200, r.text
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("released", "quest_closed")
        assert await _npc(edb) == (LOC_A, "alive", None)
        assert edb.info["published"] == []                                   # quiet: the player did it himself

    async def test_admin_fail_returns_home(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_C)
        await main.fail_quest_holder_admin(1, schemas.AdminQuestFailRequest(), session=edb,
                                           admin=_who(1, "admin", ["quests:progress"]))
        assert await status(edb, 1) == "failed"
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("released", "quest_closed")
        assert await _npc(edb) == (LOC_A, "alive", None)

    async def test_admin_stage_move_returns_home(self, edb):
        qid = await create_quest(edb, [stage("Побег"), stage("Финал", True)],
                                 [obj("escort_npc", 0, target=LOC_B, target_npc_id=NPC, description="Довести",
                                      params={"time_limit_minutes": 60}),
                                  obj("custom", 1, description="Отчитаться")], title="Отречение")
        cq = (await crud.accept_quest(edb, qid, CHAR)).id
        stages, objs = await staged_ids(edb, qid)
        await _start(edb, cq, objs["Довести"])
        await _move(edb, LOC_C)
        await main.move_quest_holder_stage_admin(cq, schemas.AdminStageMoveRequest(stage_id=stages["Финал"]),
                                                 session=edb, admin=_who(1, "admin", ["quests:progress"]))
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("released", "stage_changed")
        assert await _npc(edb) == (LOC_A, "alive", None)
        assert await status(edb, cq) == "active"

    async def test_dialogue_stage_change_releases_on_reconcile(self, edb):
        qid = await create_quest(edb, [stage("Побег"), stage("Финал", True)],
                                 [obj("escort_npc", 0, target=LOC_B, target_npc_id=NPC, description="Довести",
                                      params={"time_limit_minutes": 60}),
                                  obj("custom", 1, description="Отчитаться")], title="Отречение")
        cq = (await crud.accept_quest(edb, qid, CHAR)).id
        stages, objs = await staged_ids(edb, qid)
        await _start(edb, cq, objs["Довести"])
        await edb.execute(text("UPDATE character_quests SET current_stage_id = :s WHERE id = :c"),
                          {"s": stages["Финал"], "c": cq})
        await edb.commit()
        await _sweep(edb)
        assert (await _escorts(edb))[0]["end_reason"] == "stage_changed"
        assert await _npc(edb) == (LOC_A, "alive", None)


# ═══════════════════════════════════════════════════════════════════════════════ hard failure + admin / fate

class TestNpcDeathAndRemoval:

    async def test_death_fails_the_quest_non_penalising(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_C)
        # CS: a death clears the pointer
        await edb.execute(text("UPDATE characters SET npc_status = 'dead', npc_follow_character_id = NULL "
                               "WHERE id = :n"), {"n": NPC})
        await edb.commit()
        await _sweep(edb)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("failed", "npc_dead")
        row = (await edb.execute(text("SELECT status, fail_reason, fail_text FROM character_quests WHERE id = 1"))
               ).first()
        assert (row[0], row[1]) == ("failed", "escort")
        assert row[2] == "Житель «Наставник» погиб"
        assert quest_failure.REASON_ESCORT in quest_failure.FAIL_REASONS
        assert quest_failure.REASON_ESCORT not in quest_failure.PENALISING_REASONS
        assert await _npc(edb) == (LOC_C, "dead", None)                      # a dead NPC is not moved
        assert all(s["return_location_id"] is None for s in _cs(edb).stops())

    async def test_deleted_npc_fails_the_quest(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await edb.execute(text("DELETE FROM characters WHERE id = :n"), {"n": NPC})
        await edb.commit()
        await _sweep(edb)
        assert (await _escorts(edb))[0]["end_reason"] == "npc_gone"
        row = (await edb.execute(text("SELECT status, fail_reason, fail_text FROM character_quests WHERE id = 1"))
               ).first()
        assert tuple(row) == ("failed", "escort", "Житель «житель» пропал")

    async def test_party_death_fails_the_whole_run(self, edb):
        await _escort_quest(edb)
        await _party(edb)
        await _start(edb)
        await edb.execute(text("UPDATE characters SET npc_status = 'dead', npc_follow_character_id = NULL "
                               "WHERE id = :n"), {"n": NPC})
        await edb.commit()
        await _sweep(edb)
        assert await status(edb, 1) == "failed" and await status(edb, 900) == "failed"

    async def test_admin_or_fate_move_ends_without_failure(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_B, event=False)                                  # on the way...
        await edb.execute(text("UPDATE characters SET current_location_id = :l, npc_follow_character_id = NULL "
                               "WHERE id = :n"), {"l": LOC_C, "n": NPC})      # ...the admin / a fate moved him
        await edb.commit()
        await _sweep(edb)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("failed", "npc_moved")
        assert await status(edb, 1) == "active"
        assert await _npc(edb) == (LOC_C, "alive", None)                     # left where the admin put him
        assert all(s["return_location_id"] is None for s in _cs(edb).stops())
        assert "житель ушёл" in edb.info["published"][0]["message"]
        block = await _journal_block(edb)
        assert block["last_attempt_text"] == "Прошлая попытка: житель ушёл"

    async def test_fate_hide_unplaced_blocks_restart(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await edb.execute(text("UPDATE characters SET current_location_id = NULL, npc_follow_character_id = NULL "
                               "WHERE id = :n"), {"n": NPC})
        await edb.commit()
        await _sweep(edb)
        assert (await _escorts(edb))[0]["end_reason"] == "npc_moved"
        block = await _journal_block(edb)
        assert block["can_start"] is False and block["start_hint"] == "Житель сейчас не в мире"


# ═══════════════════════════════════════════════════════════════════════════════ party

class TestParty:

    async def test_member_cannot_lead(self, edb):
        await _escort_quest(edb)
        await _party(edb)
        assert await _refused(_start(edb, 900, 11, char=OTHER_CHAR)) == (403, "Вести жителя может только лидер отряда")
        block = await _journal_block(edb, char=OTHER_CHAR)
        assert block["can_start"] is False and block["start_hint"] == "Вести жителя может только лидер отряда"

    async def test_leader_arrival_mirrors_to_the_run(self, edb):
        await _escort_quest(edb)
        await _party(edb)
        await _start(edb)
        assert (await _escorts(edb))[0]["party_run_id"] == 1
        # the member sees the running attempt
        member_block = await _journal_block(edb, char=OTHER_CHAR)
        assert member_block["state"] == "active" and member_block["leader_name"] == "Ашари"
        await _move(edb, LOC_B)
        assert await _progress(edb, 1) == (True, 1)
        assert await _progress(edb, 900) == (True, 1)

    async def test_leader_change_returns_home_new_leader_restarts(self, edb):
        await _escort_quest(edb)
        await _party(edb)
        await _start(edb)
        await _move(edb, LOC_C)
        await edb.execute(text("UPDATE parties SET leader_character_id = :c WHERE id = 1"), {"c": OTHER_CHAR})
        await edb.commit()
        await _sweep(edb)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"]) == ("released", "leader_changed")
        assert await _npc(edb) == (LOC_A, "alive", None)
        assert await status(edb, 1) == "active" and await status(edb, 900) == "active"
        out = await _start(edb, 900, 11, char=OTHER_CHAR)                    # OTHER_CHAR stands at LOC_A
        assert out["escort"]["state"] == "active"
        assert (await _escorts(edb))[1]["leader_character_id"] == OTHER_CHAR


# ═══════════════════════════════════════════════════════════════════════════════ sweep repairs

class TestSweepRepairs:

    async def test_lost_arrival_event(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await _move(edb, LOC_B, event=False)
        assert (await _escorts(edb))[0]["status"] == "active"
        await _sweep(edb)
        assert (await _escorts(edb))[0]["status"] == "arrived"
        assert await _progress(edb, 1) == (True, 1)

    async def test_owed_stop_retried_after_409(self, edb, clock):
        """The retry mechanism itself (the orphan-pointer step held off — see the next test)."""
        await _escort_quest(edb, limit=10)
        await _start(edb)
        await _move(edb, LOC_C)
        # both stop calls of the pass (the reconcile's own and the «owed stops» step) answer 409
        _cs(edb).forced += [(409, {"detail": "Житель сейчас в бою"})] * 2
        with patch.object(quest_escort, "_orphan_pointers", AsyncMock(return_value=0)):
            await _sweep(edb, now=T0 + timedelta(minutes=11))
        [e] = await _escorts(edb)
        assert e["status"] == "failed" and bool(e["stop_pending"]) is True
        assert await _npc(edb) == (LOC_C, "alive", CHAR)
        await _sweep(edb, now=T0 + timedelta(minutes=12))
        [e] = await _escorts(edb)
        assert bool(e["stop_pending"]) is False and bool(e["returned_home"]) is True
        assert await _npc(edb) == (LOC_A, "alive", None)

    async def test_owed_stop_not_preempted_by_the_orphan_step(self, edb, clock):
        await _escort_quest(edb, limit=10)
        await _start(edb)
        await _move(edb, LOC_C)
        _cs(edb).forced += [(409, {"detail": "Житель сейчас в бою"})] * 2   # the NPC fights during the pass
        await _sweep(edb, now=T0 + timedelta(minutes=11))
        await _sweep(edb, now=T0 + timedelta(minutes=12))                  # the battle is over
        assert await _npc(edb) == (LOC_A, "alive", None)                     # home, as the timeout promises

    async def test_restart_while_previous_stop_is_owed(self, edb, clock):
        await _escort_quest(edb, limit=10)
        await _start(edb)
        await _move(edb, LOC_C)
        _cs(edb).forced += [(409, {"detail": "Житель сейчас в бою"})] * 2
        with patch.object(quest_escort, "_orphan_pointers", AsyncMock(return_value=0)):
            await _sweep(edb, now=T0 + timedelta(minutes=11))
        clock.now = T0 + timedelta(minutes=12)
        await _start(edb)                                                    # the player tries again at LOC_C
        await _sweep(edb, now=clock.now)                                     # the old stop is finally paid
        rows = await _escorts(edb)
        assert rows[1]["status"] == "active"
        assert await _npc(edb) == (LOC_C, "alive", CHAR)                     # still walking with the player

    async def test_stale_starting_claim(self, edb):
        await _escort_quest(edb)
        await edb.execute(text(
            "INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, npc_id, leader_character_id, "
            "destination_location_id, status, started_at) VALUES (1, 11, 1, :n, :c, :d, 'starting', :t)"),
            {"n": NPC, "c": CHAR, "d": LOC_B, "t": T0 - timedelta(minutes=3)})
        await edb.commit()
        await _sweep(edb)
        [e] = await _escorts(edb)
        assert (e["status"], e["end_reason"], bool(e["stop_pending"])) == ("failed", "start_failed", False)
        assert (await _start(edb))["escort"]["state"] == "active"

    async def test_fresh_starting_claim_is_kept(self, edb):
        await _escort_quest(edb)
        await edb.execute(text(
            "INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, npc_id, leader_character_id, "
            "destination_location_id, status, started_at) VALUES (1, 11, 1, :n, :c, :d, 'starting', :t)"),
            {"n": NPC, "c": CHAR, "d": LOC_B, "t": T0 - timedelta(seconds=30)})
        await edb.commit()
        await _sweep(edb, now=T0)
        assert (await _escorts(edb))[0]["status"] == "starting"

    async def test_orphan_pointer_cleared(self, edb):
        await edb.execute(text("UPDATE characters SET npc_follow_character_id = :c WHERE id = :n"),
                          {"c": CHAR, "n": NPC_B})
        await edb.commit()
        await _sweep(edb)
        assert await _npc(edb, NPC_B) == (LOC_B, "alive", None)
        assert _cs(edb).stops() == [{"npc_id": NPC_B, "character_id": CHAR, "return_location_id": None}]

    async def test_sweep_once_runs_the_escort_step(self, edb):
        step = AsyncMock()
        with patch.object(quest_escort, "sweep_step", step):
            await quest_failure.sweep_once(_same_session(edb), now=T0)
        step.assert_awaited_once()

    async def test_failing_step_never_raises(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        with patch.object(quest_escort, "reconcile", AsyncMock(side_effect=RuntimeError("boom"))):
            await quest_escort.sweep_step(_same_session(edb), now=T0)        # logged, not raised

    async def test_deploy_skew_without_the_pointer_column(self, tmp_path):
        """character-service 061 not applied: the pointer is unknown -> never «the NPC wandered off»."""
        from quest219_sqlite import build_schema, _now_hook
        from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import NullPool
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'skew.db'}", poolclass=NullPool)
        _now_hook(engine)
        await build_schema(engine)
        Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with Session() as s:
            conn = await s.connection()
            await conn.run_sync(lambda c: models.QuestEscort.__table__.create(c))
            await s.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
            await s.commit()
            states, known = await quest_escort.npc_states(s, [NPC])
            assert known is False and states[NPC]["follow"] is None and states[NPC]["location_id"] == LOC_A
            await _escort_quest(s)
            await s.execute(text(
                "INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, npc_id, leader_character_id, "
                "home_location_id, destination_location_id, status, started_at, deadline_at) VALUES "
                "(1, 11, 1, :n, :c, :la, :lb, 'active', :t, :d)"),
                {"n": NPC, "c": CHAR, "la": LOC_A, "lb": LOC_B, "t": T0, "d": T0 + timedelta(hours=1)})
            await s.commit()
            with patch.object(quest_escort, "call_character_service", AsyncMock(return_value=(200, {}))), \
                    patch.object(quest_escort, "_notify", AsyncMock()):
                failures, _t, notices = await quest_escort.reconcile(s, now=T0)
                assert failures == [] and notices == []
                status_ = await scalar(s, "SELECT status FROM quest_escorts")
                assert status_ == "active"
                await quest_escort._orphan_pointers(s)                         # no column -> nothing
        await engine.dispose()


# ═══════════════════════════════════════════════════════════════════════════════ journal

class TestJournal:

    async def test_waiting_here_can_start(self, edb):
        await _escort_quest(edb, limit=120, on_success="return")
        block = await _journal_block(edb)
        assert block["state"] == "waiting" and block["can_start"] is True and block["start_hint"] is None
        assert block["npc_name"] == "Наставник" and block["npc_location_name"] == "Застава"
        assert block["destination_location_name"] == "Перекрёсток"
        assert block["time_limit_minutes"] == 120 and block["on_success"] == "return"
        assert block["deadline_at"] is None and block["last_attempt_text"] is None

    async def test_waiting_elsewhere_hint(self, edb):
        await _escort_quest(edb)
        await edb.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_C, "c": CHAR})
        await edb.commit()
        block = await _journal_block(edb)
        assert block["can_start"] is False and block["start_hint"] == "«Наставник» ждёт в «Застава»"

    async def test_dead_and_busy_hints(self, edb):
        await _escort_quest(edb, 1, npc=NPC_DEAD)
        assert (await _journal_block(edb))["start_hint"] == "Житель погиб"
        await _escort_quest(edb, 2, npc=NPC_MERCHANT)
        await edb.execute(text("UPDATE characters SET npc_follow_character_id = :c WHERE id = :n"),
                          {"c": OTHER_CHAR, "n": NPC_MERCHANT})
        await edb.commit()
        block = await _journal_block(edb, qid=2, oid=21)
        assert block["can_start"] is False and block["start_hint"] == "Житель уже в пути с другим"

    async def test_active_and_arrived(self, edb):
        await _escort_quest(edb, extra=[(12, "custom", None, 1, False)])
        await _start(edb)
        block = await _journal_block(edb)
        assert block["state"] == "active" and block["leader_name"] == "Ашари"
        assert block["deadline_at"] is not None and block["escort_id"]
        await _move(edb, LOC_B)
        block = await _journal_block(edb)
        assert block["state"] == "arrived" and block["can_start"] is False

    async def test_non_escort_objectives_have_no_block(self, edb):
        await _escort_quest(edb, extra=[(12, "custom", None, 1, False)])
        [q] = await crud.get_active_quests(edb, CHAR)
        blocks = {o["objective_id"]: o["escort"] for o in q["objectives"]}
        assert blocks[12] is None and blocks[11] is not None


# ═══════════════════════════════════════════════════════════════════════════════ attack via post gate

class TestAttackGate:

    async def test_escorted_npc_refused_409(self, edb):
        await _escort_quest(edb)
        gates = [{"action_type": "npc_attack", "targets": [NPC]}]
        await crud.validate_character_gate_targets(edb, gates, LOC_A, CHAR)  # free: allowed
        await _start(edb)
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(edb, gates, LOC_A, OTHER_CHAR)
        assert (exc.value.status_code, exc.value.detail) == (409, "Житель сейчас в пути под охраной")
        # after the attempt ends the NPC is a normal target again
        await _move(edb, LOC_B)
        await crud.validate_character_gate_targets(edb, [{"action_type": "npc_attack", "targets": [NPC]}],
                                                   LOC_B, CHAR)

    async def test_other_gate_types_unaffected(self, edb):
        await _escort_quest(edb)
        await _start(edb)
        await crud.validate_character_gate_targets(edb, [{"action_type": "npc_dialogue", "targets": [NPC]}],
                                                   LOC_A, CHAR)
        await crud.validate_character_gate_targets(edb, [{"action_type": "npc_attack",
                                                          "targets": [NPC_MERCHANT]}], LOC_A, CHAR)

    async def test_escorted_lookup_tolerates_missing_table(self, db):
        assert await quest_escort.escorted_npc_ids(db, [NPC]) == set()


# ═══════════════════════════════════════════════════════════════════════════════ migration 089

def _migration():
    spec = importlib.util.spec_from_file_location("mig089", os.path.join(VERSIONS, "089_quest_escorts.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_migration(engine, fn_name):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()
    with engine.begin() as conn:
        mod.op = Operations(MigrationContext.configure(conn))
        getattr(mod, fn_name)()


class TestMigration089:

    def test_revision_chain(self):
        mod = _migration()
        assert mod.revision == "089_quest_escorts" and len(mod.revision) <= 32
        assert mod.down_revision == "088_npc_fates"

    def test_single_head(self):
        revs, downs = set(), set()
        for name in os.listdir(VERSIONS):
            if not name.endswith(".py"):
                continue
            spec = importlib.util.spec_from_file_location(f"m_{name[:-3]}", os.path.join(VERSIONS, name))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            revs.add(mod.revision)
            down = mod.down_revision
            for d in (down if isinstance(down, (tuple, list)) else (down,)):
                if d:
                    downs.add(d)
        assert revs - downs == {"090_quest_lead_letters"}  # FEAT-249 stage 3 moved the head

    def test_up_down_up_on_sqlite(self, tmp_path):
        engine = create_engine(f"sqlite:///{tmp_path / 'm089.db'}")
        _run_migration(engine, "upgrade")
        insp = inspect(engine)
        assert "quest_escorts" in insp.get_table_names()
        assert {c["name"] for c in insp.get_columns("quest_escorts")} == \
            {c.name for c in models.QuestEscort.__table__.columns}
        uniques = {u["name"]: tuple(u["column_names"]) for u in insp.get_unique_constraints("quest_escorts")}
        assert uniques.get("uq_qe_npc_active") == ("npc_id", "active_slot")
        assert uniques.get("uq_qe_cq_obj_active") == ("character_quest_id", "objective_id", "active_slot")
        assert {"ix_qe_status_deadline", "ix_qe_leader", "ix_qe_stop_pending", "ix_qe_cq"} <= \
            {i["name"] for i in insp.get_indexes("quest_escorts")}
        # the generated slot: one live row per NPC, ended rows never collide
        with engine.begin() as conn:
            ins = ("INSERT INTO quest_escorts (character_quest_id, objective_id, quest_id, npc_id, "
                   "leader_character_id, destination_location_id, status, started_at) "
                   "VALUES (:cq, 1, 1, 9, 100, 2, :st, '2026-12-20 12:00:00')")
            conn.execute(text(ins), {"cq": 1, "st": "failed"})
            conn.execute(text(ins), {"cq": 2, "st": "released"})
            conn.execute(text(ins), {"cq": 3, "st": "active"})
            assert conn.execute(text("SELECT active_slot FROM quest_escorts ORDER BY id")).scalars().all() == \
                [None, None, 1]
        with pytest.raises(Exception):
            with engine.begin() as conn:
                conn.execute(text(ins), {"cq": 4, "st": "starting"})
        _run_migration(engine, "upgrade")                                     # a re-run changes nothing
        _run_migration(engine, "downgrade")
        assert "quest_escorts" not in inspect(engine).get_table_names()
        _run_migration(engine, "upgrade")
        assert "quest_escorts" in inspect(engine).get_table_names()
        engine.dispose()
