"""FEAT-271 «розыск за концовку»: a quest ending puts the completing character under the law.

* ``quest_stages.wanted_region_id`` / ``wanted_country_id`` / ``wanted_points`` — ending only, points + exactly one
  scope (schema), existence of the region / country checked on save (422), persistence through the admin CRUD;
* turn-in: after the COMMIT one ``POST /characters/internal/law/quest-crime`` per completed row with
  ``{character_id, points, region_id | country_id, event_key: "crime:quest:cq:{id}"}``; nothing for an ending without
  it / a stageless quest; a repeated turn-in sends nothing again; the retry reuses the key; a failure never fails the
  completion;
* the player sees it: ``reward_wanted`` in the journal (the reached ending), the turn-in response and the history;
* migration 096 up / down / up.
"""

import importlib.util
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, MOB, NPC, OTHER_CHAR, REGION_A, Network, db, event_loop, turn_in,
)
from stage220_helpers import batch, create_quest, edit, obj  # noqa: E402
from test_world_quests import wdb  # noqa: E402,F401

WANTED_PATH = "/characters/internal/law/quest-crime"
COUNTRY = 1  # quest219_sqlite: «Империя» with regions 501 «Долина», 502 «Предгорья»


def _notify():
    return patch.object(main.quest_notify, "notify_failures", AsyncMock())


def _wanted_calls(net):
    return [body for method, url, body in net.calls if method == "POST" and url.endswith(WANTED_PATH)]


async def _ready(db, qid):
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        await crud.accept_quest(db, qid, CHAR)
    await batch(db, [{"character_id": CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1, "meta": {}}])


async def _cq_id(db, qid):
    return int((await db.execute(text("SELECT id FROM character_quests WHERE quest_id = :q AND character_id = :c"),
                                 {"q": qid, "c": CHAR})).scalar())


async def _staged(db, wanted=None, **kw):
    ending = {"title": "Финал", "is_ending": True, "sort_order": 0, "ending_title": "Побег стоком"}
    ending.update(wanted or {})
    return await create_quest(db, [ending], [obj("kill_mob_any", 0, count=1, description="Шаг")], **kw)


# ═══════════════════════════════════════════════════════════════════════════════ pure rules

def test_ending_wanted_spec():
    end = {"is_ending": True, "wanted_points": 300}
    assert crud.ending_wanted({**end, "wanted_region_id": 5}) == {
        "scope": "region", "region_id": 5, "country_id": None, "points": 300}
    assert crud.ending_wanted({**end, "wanted_country_id": 7}) == {
        "scope": "country", "region_id": None, "country_id": 7, "points": 300}
    assert crud.ending_wanted(end) is None                                          # no scope
    assert crud.ending_wanted({"is_ending": True, "wanted_region_id": 5}) is None   # no points
    assert crud.ending_wanted({**end, "is_ending": False, "wanted_region_id": 5}) is None
    assert crud.ending_wanted(None) is None                                         # stageless


def test_snapshot_carries_the_wanted_only_when_set():
    view = {"scope": "country", "region_id": None, "country_id": 7, "name": "Шинзо"}
    assert crud.build_reward_snapshot(0, 0, [], None, wanted=view)["wanted"] == view
    assert "wanted" not in crud.build_reward_snapshot(0, 0, [], None)
    assert crud.snapshot_wanted(view) == view
    assert crud.snapshot_wanted({"scope": "nope"}) is None and crud.snapshot_wanted(None) is None


# ═══════════════════════════════════════════════════════════════════════════════ validation

def test_ending_wanted_schema():
    ok = schemas.QuestStageWrite(title="Ф", is_ending=True, wanted_country_id=7, wanted_points=300)
    assert (ok.wanted_country_id, ok.wanted_points) == (7, 300)
    for bad in ({"wanted_points": 300},                                            # no scope
                {"wanted_region_id": 5},                                           # no points
                {"wanted_region_id": 5, "wanted_country_id": 7, "wanted_points": 1},  # both scopes
                {"wanted_region_id": 5, "wanted_points": 0},
                {"wanted_region_id": 5, "wanted_points": schemas.ENDING_WANTED_POINTS_MAX + 1}):
        with pytest.raises(ValidationError):
            schemas.QuestStageWrite(title="Ф", is_ending=True, **bad)


def test_wanted_only_on_an_ending():
    with pytest.raises(ValidationError) as exc:
        schemas.QuestStageWrite(title="Шаг", is_ending=False, wanted_region_id=5, wanted_points=10)
    assert schemas.MSG_ENDING_WANTED_ONLY in str(exc.value)


def test_read_schemas_carry_the_fields():
    for f in ("wanted_region_id", "wanted_country_id", "wanted_points"):
        assert f in schemas.QuestStageRead.__fields__
    for model in (schemas.ActiveQuestRead, schemas.QuestCompleteResponse):
        assert model.__fields__["reward_wanted"].default is None
    assert schemas.CompletedQuestRewards.__fields__["wanted"].default is None


# ═══════════════════════════════════════════════════════════════════════════════ admin CRUD

@pytest.mark.asyncio
async def test_create_and_update_store_the_fields(wdb):
    qid = await _staged(wdb, {"wanted_country_id": COUNTRY, "wanted_points": 300})
    stage = (await wdb.execute(text("SELECT id, wanted_region_id, wanted_country_id, wanted_points FROM quest_stages "
                                    "WHERE quest_id = :q"), {"q": qid})).first()
    assert tuple(stage[1:]) == (None, COUNTRY, 300)
    # switch to a region, then clear it
    base = {"id": int(stage[0]), "title": "Финал", "is_ending": True, "sort_order": 0}
    await edit(wdb, qid, stages=[{**base, "wanted_region_id": REGION_A, "wanted_points": 100}])
    row = (await wdb.execute(text("SELECT wanted_region_id, wanted_country_id, wanted_points FROM quest_stages "
                                  "WHERE id = :s"), {"s": int(stage[0])})).first()
    assert tuple(row) == (REGION_A, None, 100)
    await edit(wdb, qid, stages=[base])
    row = (await wdb.execute(text("SELECT wanted_region_id, wanted_country_id, wanted_points FROM quest_stages "
                                  "WHERE id = :s"), {"s": int(stage[0])})).first()
    assert tuple(row) == (None, None, None)


@pytest.mark.asyncio
async def test_unknown_region_or_country_422(wdb):
    for wanted in ({"wanted_region_id": 9999, "wanted_points": 10}, {"wanted_country_id": 9999, "wanted_points": 10}):
        with pytest.raises(HTTPException) as exc:
            await _staged(wdb, wanted)
        assert exc.value.status_code == 422 and "9999" in exc.value.detail


# ═══════════════════════════════════════════════════════════════════════════════ turn-in -> law

@pytest.mark.asyncio
async def test_ending_wanted_is_sent_after_the_commit(wdb):
    qid = await _staged(wdb, {"wanted_country_id": COUNTRY, "wanted_points": 300}, title="Побег")
    await _ready(wdb, qid)
    cq = await _cq_id(wdb, qid)
    active = [a for a in await crud.get_active_quests(wdb, CHAR) if a["quest_id"] == qid]
    view = {"scope": "country", "region_id": None, "country_id": COUNTRY, "name": "Империя"}
    assert active[0]["reward_wanted"] == view                   # the journal shows it on the ending
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["success"] is True and result["reward_wanted"] == view
    assert _wanted_calls(net) == [{"character_id": CHAR, "points": 300, "country_id": COUNTRY,
                                   "event_key": f"crime:quest:cq:{cq}"}]
    snap = json.loads((await wdb.execute(text("SELECT reward_snapshot FROM character_quests WHERE id = :i"),
                                         {"i": cq})).scalar())
    assert snap["wanted"] == view
    history = await crud.get_completed_quests(wdb, CHAR)
    assert [h["rewards"]["wanted"] for h in history["items"] if h["quest_id"] == qid] == [view]


@pytest.mark.asyncio
async def test_region_scope_payload(wdb):
    qid = await _staged(wdb, {"wanted_region_id": REGION_A, "wanted_points": 150}, title="Доля")
    await _ready(wdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["reward_wanted"]["name"] == "Долина"
    assert [(c["region_id"], c["points"], "country_id" in c) for c in _wanted_calls(net)] == [(REGION_A, 150, False)]


@pytest.mark.asyncio
async def test_no_wanted_no_call(wdb):
    staged = await _staged(wdb, title="Честный путь")
    stageless = await create_quest(wdb, None, [obj("kill_mob_any", None, count=1, description="Шаг")], title="Просто")
    for qid in (staged, stageless):
        await _ready(wdb, qid)
        assert [a["reward_wanted"] for a in await crud.get_active_quests(wdb, CHAR) if a["quest_id"] == qid] == [None]
        net = Network()
        with _notify():
            result = await turn_in(wdb, qid, net=net)
        assert result["success"] is True and result["reward_wanted"] is None
        assert _wanted_calls(net) == []


@pytest.mark.asyncio
async def test_repeated_turn_in_sends_nothing_again(wdb):
    qid = await _staged(wdb, {"wanted_region_id": REGION_A, "wanted_points": 150}, title="Дважды")
    await _ready(wdb, qid)
    net = Network()
    with _notify():
        await turn_in(wdb, qid, net=net)
        with pytest.raises(HTTPException):
            await turn_in(wdb, qid, net=net)
    assert len(_wanted_calls(net)) == 1


@pytest.mark.asyncio
async def test_failed_wanted_call_never_fails_the_completion(wdb):
    qid = await _staged(wdb, {"wanted_region_id": REGION_A, "wanted_points": 150}, title="Сбой")
    await _ready(wdb, qid)
    with _notify(), patch.object(main, "_apply_quest_wanted", AsyncMock(return_value=False)) as apply:
        result = await turn_in(wdb, qid)
    assert result["success"] is True
    apply.assert_awaited_once()
    status = (await wdb.execute(text("SELECT status FROM character_quests WHERE quest_id = :q"), {"q": qid})).scalar()
    assert status == "completed"


# ═══════════════════════════════════════════════════════════════════════════════ the HTTP helper

class _Answers:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []
        client = MagicMock()
        client.post = AsyncMock(side_effect=self._post)
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)
        self.factory = MagicMock(return_value=cm)

    async def _post(self, url, json=None, headers=None, **kw):
        self.calls.append((url, json, headers))
        answer = self.answers.pop(0) if self.answers else 200
        if isinstance(answer, Exception):
            raise answer
        return MagicMock(status_code=answer)


@pytest.mark.asyncio
@pytest.mark.parametrize("answers,calls,ok", [
    ((200,), 1, True),
    ((503, 200), 2, True),
    ((httpx.ConnectError("down"), 200), 2, True),
    ((500, 500), 2, False),
    ((404,), 1, False),
    ((RuntimeError("boom"),), 1, False),
])
async def test_helper_retry_policy(answers, calls, ok):
    http = _Answers(answers)
    spec = {"scope": "region", "region_id": 5, "country_id": None, "points": 40}
    with patch.object(main.httpx, "AsyncClient", http.factory), patch.object(main, "logger"):
        assert await main._apply_quest_wanted(CHAR, 7, spec) is ok
    assert len(http.calls) == calls
    assert {c[0] for c in http.calls} == {f"{main.settings.CHARACTER_SERVICE_URL}{WANTED_PATH}"}
    assert {c[1]["event_key"] for c in http.calls} == {"crime:quest:cq:7"}   # the retry reuses the key
    assert all("X-Internal-Token" in c[2] for c in http.calls)


# ═══════════════════════════════════════════════════════════════════════════════ party turn-in

@pytest.mark.asyncio
async def test_party_turn_in_gives_every_participant_the_wanted(db):
    from test_quest_party import _taken, _turn_in  # helpers only
    ending = {"title": "Финал", "is_ending": True, "sort_order": 0, "wanted_region_id": REGION_A,
              "wanted_points": 200}
    qid = await create_quest(db, [ending], [obj("kill_mob_any", 0, count=1, description="Облава")],
                             is_party=True, title="Розыск отряда")
    _pid, cqs = await _taken(db, qid)
    await batch(db, [{"character_id": OTHER_CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1,
                      "meta": {}}])
    net = Network()
    result = await _turn_in(db, qid, net=net)
    assert result["success"] is True and result["reward_wanted"]["scope"] == "region"
    calls = sorted(_wanted_calls(net), key=lambda c: c["character_id"])
    assert calls == sorted([{"character_id": c, "points": 200, "region_id": REGION_A,
                             "event_key": f"crime:quest:cq:{cqs[c]}"} for c in (CHAR, OTHER_CHAR)],
                           key=lambda c: c["character_id"])


# ═══════════════════════════════════════════════════════════════════════════════ migration 096

def _load_096():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "096_quest_ending_wanted.py")
    spec = importlib.util.spec_from_file_location("mig096", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_096_chain():
    mod = _load_096()
    assert mod.revision == "096_quest_ending_wanted" and len(mod.revision) <= 32
    assert mod.down_revision == "095_consultant"


def test_migration_096_upgrade_downgrade_upgrade(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_096()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    cols = lambda conn: {c["name"]: c for c in inspect(conn).get_columns("quest_stages")}  # noqa: E731
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER)"))
        for _ in range(2):  # the second run is a no-op
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        assert all(cols(conn)[c]["nullable"] for c in mod.COLUMNS)
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
        assert set(cols(conn)) == {"id", "quest_id"}
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        assert set(mod.COLUMNS) <= set(cols(conn))
    engine.dispose()


def test_models_carry_the_columns():
    for c in ("wanted_region_id", "wanted_country_id", "wanted_points"):
        assert models.QuestStage.__table__.c[c].nullable
