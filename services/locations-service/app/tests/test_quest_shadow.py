"""FEAT-228: quests and quest endings grant «тень» (character-service ``character_renown.infamy``).

* ``quests.shadow_reward`` (NULL / 0 = none, 0..1000) and ``quest_stages.reward_shadow`` (ending only, REPLACES the
  quest's value, 0 cancels it) — schema bounds, the ending-only rule, persistence through the admin CRUD;
* turn-in: after the COMMIT one ``POST /characters/internal/infamy/apply`` per completed row with
  ``{character_id, points, idempotency_key: "infamy:quest:cq:{id}", ref_id}``; no call for 0; one retry on network
  errors / 5xx only (same key — character-service dedupes it), a failure never fails the completion;
* the player sees it: ``reward_shadow`` on the quest card, the journal (the reached ending's value), the turn-in
  response and the history snapshot;
* migration 073 up / down / up.
"""

import importlib.util
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401
    CHAR, MOB, NPC, OTHER_CHAR, Network, db, event_loop, turn_in,
)
from stage220_helpers import batch, create_quest, edit, obj  # noqa: E402
from test_world_quests import wdb  # noqa: E402,F401

INFAMY_PATH = "/characters/internal/infamy/apply"


def _notify():
    return patch.object(main.quest_notify, "notify_failures", AsyncMock())


def _shadow_calls(net):
    return [body for method, url, body in net.calls if method == "POST" and url.endswith(INFAMY_PATH)]


async def _ready(db, qid):
    """Take the quest and finish its single kill objective."""
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        await crud.accept_quest(db, qid, CHAR)
    await batch(db, [{"character_id": CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1, "meta": {}}])


async def _cq_id(db, qid):
    return int((await db.execute(text("SELECT id FROM character_quests WHERE quest_id = :q AND character_id = :c"),
                                 {"q": qid, "c": CHAR})).scalar())


async def _stageless(db, **kw):
    return await create_quest(db, None, [obj("kill_mob_any", None, count=1, description="Шаг")], **kw)


async def _staged(db, ending_shadow=None, **kw):
    ending = {"title": "Финал", "is_ending": True, "sort_order": 0, "ending_title": "Тёмный путь"}
    if ending_shadow is not None:
        ending["reward_shadow"] = ending_shadow
    return await create_quest(db, [ending], [obj("kill_mob_any", 0, count=1, description="Шаг")], **kw)


# ═══════════════════════════════════════════════════════════════════════════════ pure rules

def test_ending_value_replaces_the_quest_value_even_with_zero():
    q = MagicMock(shadow_reward=10)
    assert crud.ending_shadow(q, {"is_ending": True, "reward_shadow": 60}) == 60
    assert crud.ending_shadow(q, {"is_ending": True, "reward_shadow": 0}) == 0     # 0 cancels the quest's shadow
    assert crud.ending_shadow(q, {"is_ending": True, "reward_shadow": None}) == 10
    assert crud.ending_shadow(q, {"is_ending": True}) == 10
    assert crud.ending_shadow(q, {"is_ending": False, "reward_shadow": 99}) == 10  # a non-ending never overrides
    assert crud.ending_shadow(q, None) == 10


def test_no_shadow_anywhere_is_zero():
    assert crud.ending_shadow(MagicMock(shadow_reward=None), None) == 0
    assert crud.ending_shadow(MagicMock(shadow_reward=0), {"is_ending": True}) == 0
    assert crud.ending_shadow(MagicMock(spec=[]), None) == 0                       # an object without the column
    assert crud.ending_shadow(MagicMock(), None) == 0                              # a non-int attribute is ignored


def test_ending_ref_and_snapshot_carry_the_shadow():
    stage = {"id": 5, "title": "Финал", "is_ending": True, "ending_title": "Тёмный путь", "reward_shadow": 30}
    assert crud.ending_ref(stage) == {"stage_id": 5, "title": "Тёмный путь", "shadow": 30}
    assert "shadow" not in crud.ending_ref({**stage, "reward_shadow": None})
    assert crud.build_reward_snapshot(0, 0, [], None, shadow=30)["shadow"] == 30
    assert "shadow" not in crud.build_reward_snapshot(0, 0, [], None, shadow=0)    # the old shape is kept
    assert "shadow" not in crud.build_reward_snapshot(0, 0, [], None)


# ═══════════════════════════════════════════════════════════════════════════════ validation

@pytest.mark.parametrize("value,ok", [(None, True), (0, True), (1, True), (1000, True), (-1, False), (1001, False)])
def test_quest_shadow_bounds(value, ok):
    for model in (schemas.QuestCreate, schemas.QuestUpdate):
        data = {"title": "Т"} if model is schemas.QuestUpdate else {"title": "Т", "npc_id": 1}
        if ok:
            assert model(**data, shadow_reward=value).shadow_reward == value
        else:
            with pytest.raises(ValidationError):
                model(**data, shadow_reward=value)


@pytest.mark.parametrize("value,ok", [(None, True), (0, True), (1000, True), (-1, False), (1001, False)])
def test_ending_shadow_bounds(value, ok):
    if ok:
        assert schemas.QuestStageWrite(title="Финал", is_ending=True, reward_shadow=value).reward_shadow == value
    else:
        with pytest.raises(ValidationError):
            schemas.QuestStageWrite(title="Финал", is_ending=True, reward_shadow=value)


def test_shadow_only_on_an_ending():
    with pytest.raises(ValidationError) as exc:
        schemas.QuestStageWrite(title="Шаг", is_ending=False, reward_shadow=5)
    assert schemas.MSG_ENDING_REP_ONLY in str(exc.value)
    assert schemas.QuestStageWrite(title="Шаг", is_ending=False, reward_shadow=None).reward_shadow is None


def test_update_keeps_an_unsent_field_unset():
    assert "shadow_reward" not in schemas.QuestUpdate(title="Т").dict(exclude_unset=True)
    assert schemas.QuestUpdate(shadow_reward=None).dict(exclude_unset=True) == {"shadow_reward": None}


def test_read_schemas_carry_the_fields():
    assert "shadow_reward" in schemas.QuestRead.__fields__
    assert "reward_shadow" in schemas.QuestStageRead.__fields__
    assert "shadow" in schemas.QuestEndingRead.__fields__
    for model in (schemas.QuestAvailableRead, schemas.ActiveQuestRead, schemas.QuestCompleteResponse):
        assert model.__fields__["reward_shadow"].default == 0
    assert schemas.CompletedQuestRewards.__fields__["shadow"].default == 0


# ═══════════════════════════════════════════════════════════════════════════════ admin CRUD

@pytest.mark.asyncio
async def test_create_and_update_store_the_fields(wdb):
    qid = await _staged(wdb, ending_shadow=60, shadow_reward=10)
    row = (await wdb.execute(text("SELECT shadow_reward FROM quests WHERE id = :q"), {"q": qid})).first()
    assert row[0] == 10
    stage = (await wdb.execute(text("SELECT id, reward_shadow FROM quest_stages WHERE quest_id = :q"),
                               {"q": qid})).first()
    assert stage[1] == 60
    # the admin save clears the quest value and sets the ending to 0 (= no shadow for this ending)
    await edit(wdb, qid, shadow_reward=None,
               stages=[{"id": int(stage[0]), "title": "Финал", "is_ending": True, "sort_order": 0,
                        "reward_shadow": 0}])
    assert (await wdb.execute(text("SELECT shadow_reward FROM quests WHERE id = :q"), {"q": qid})).scalar() is None
    assert (await wdb.execute(text("SELECT reward_shadow FROM quest_stages WHERE id = :s"),
                              {"s": int(stage[0])})).scalar() == 0


@pytest.mark.asyncio
async def test_create_without_the_field_is_null(wdb):
    qid = await _stageless(wdb)
    assert (await wdb.execute(text("SELECT shadow_reward FROM quests WHERE id = :q"), {"q": qid})).scalar() is None


# ═══════════════════════════════════════════════════════════════════════════════ turn-in -> infamy apply

@pytest.mark.asyncio
async def test_quest_shadow_is_sent_after_the_commit(wdb):
    qid = await _stageless(wdb, shadow_reward=40)
    await _ready(wdb, qid)
    cq = await _cq_id(wdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["success"] is True and result["reward_shadow"] == 40
    assert _shadow_calls(net) == [{"character_id": CHAR, "points": 40,
                                   "idempotency_key": f"infamy:quest:cq:{cq}", "ref_id": cq}]
    snap = json.loads((await wdb.execute(text("SELECT reward_snapshot FROM character_quests WHERE id = :i"),
                                         {"i": cq})).scalar())
    assert snap["shadow"] == 40
    history = await crud.get_completed_quests(wdb, CHAR)
    assert [h["rewards"]["shadow"] for h in history["items"] if h["quest_id"] == qid] == [40]


@pytest.mark.asyncio
async def test_no_shadow_no_call(wdb):
    for reward in (None, 0):
        qid = await _stageless(wdb, shadow_reward=reward, title=f"Без тени {reward}")
        await _ready(wdb, qid)
        net = Network()
        with _notify():
            result = await turn_in(wdb, qid, net=net)
        assert result["success"] is True and result["reward_shadow"] == 0
        assert _shadow_calls(net) == []


@pytest.mark.asyncio
async def test_ending_shadow_overrides_the_quest_value(wdb):
    qid = await _staged(wdb, ending_shadow=60, shadow_reward=10, title="Новая хозяйка")
    await _ready(wdb, qid)
    # the journal already shows the reached ending's value
    active = [a for a in await crud.get_active_quests(wdb, CHAR) if a["quest_id"] == qid]
    assert active[0]["reward_shadow"] == 60
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["reward_shadow"] == 60
    assert result["ending"]["shadow"] == 60
    assert [c["points"] for c in _shadow_calls(net)] == [60]


@pytest.mark.asyncio
async def test_ending_zero_cancels_the_quest_shadow(wdb):
    qid = await _staged(wdb, ending_shadow=0, shadow_reward=25, title="Честный путь")
    await _ready(wdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["success"] is True and result["reward_shadow"] == 0
    assert _shadow_calls(net) == []


@pytest.mark.asyncio
async def test_ending_without_override_uses_the_quest_value(wdb):
    qid = await _staged(wdb, ending_shadow=None, shadow_reward=25, title="Обычный путь")
    await _ready(wdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(wdb, qid, net=net)
    assert result["reward_shadow"] == 25
    assert "shadow" not in (result["ending"] or {})
    assert [c["points"] for c in _shadow_calls(net)] == [25]


@pytest.mark.asyncio
async def test_card_shows_the_quest_level_shadow_only(wdb):
    plain = await _stageless(wdb, shadow_reward=15, title="Карточка")
    hidden = await _staged(wdb, ending_shadow=60, title="Сюрприз")
    cards = {c["id"]: c for c in await crud.get_available_quests_for_npc(wdb, NPC, CHAR)}
    assert cards[plain]["reward_shadow"] == 15
    assert cards[hidden]["reward_shadow"] == 0          # an ending's own value is not revealed in advance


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
    ((500, 500), 2, False),                       # one retry only
    ((404,), 1, False),                           # 4xx is not retried
    ((422,), 1, False),
    ((RuntimeError("boom"),), 1, False),          # unexpected: logged, never raised
])
async def test_helper_retry_policy(answers, calls, ok):
    http = _Answers(answers)
    with patch.object(main.httpx, "AsyncClient", http.factory), patch.object(main, "logger"):
        assert await main._apply_quest_shadow(CHAR, 7, 40) is ok
    assert len(http.calls) == calls
    assert {c[0] for c in http.calls} == {f"{main.settings.CHARACTER_SERVICE_URL}{INFAMY_PATH}"}
    assert {c[1]["idempotency_key"] for c in http.calls} == {"infamy:quest:cq:7"}   # the retry reuses the key
    assert all("X-Internal-Token" in c[2] for c in http.calls)


@pytest.mark.asyncio
async def test_failed_shadow_call_never_fails_the_completion(wdb):
    qid = await _stageless(wdb, shadow_reward=40, title="Сбой")
    await _ready(wdb, qid)
    with _notify(), patch.object(main, "_apply_quest_shadow", AsyncMock(side_effect=[False])) as apply:
        result = await turn_in(wdb, qid)
    assert result["success"] is True
    apply.assert_awaited_once()
    status = (await wdb.execute(text("SELECT status FROM character_quests WHERE quest_id = :q"), {"q": qid})).scalar()
    assert status == "completed"


def test_attempts_constant():
    assert main.QUEST_SHADOW_ATTEMPTS == 2


# ═══════════════════════════════════════════════════════════════════════════════ party turn-in

@pytest.mark.asyncio
async def test_party_turn_in_gives_every_participant_the_shadow_once(db):
    """FEAT-221 party path: one infamy call per participant, each keyed by his own character quest."""
    from test_quest_party import _party_quest, _rows, _taken, _turn_in  # helpers only (no test collection)
    qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")],
                             shadow_reward=30, title="Тёмная облава")
    _pid, cqs = await _taken(db, qid)
    await batch(db, [{"character_id": OTHER_CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1,
                      "meta": {}}])
    net = Network()
    result = await _turn_in(db, qid, net=net)
    assert result["success"] is True and result["reward_shadow"] == 30
    calls = sorted(_shadow_calls(net), key=lambda c: c["character_id"])
    assert calls == sorted([
        {"character_id": c, "points": 30, "idempotency_key": f"infamy:quest:cq:{cqs[c]}", "ref_id": cqs[c]}
        for c in (CHAR, OTHER_CHAR)], key=lambda c: c["character_id"])
    for cq in cqs.values():
        snap = json.loads((await db.execute(text("SELECT reward_snapshot FROM character_quests WHERE id = :i"),
                                            {"i": cq})).scalar())
        assert snap["shadow"] == 30
    assert {v[1] for v in (await _rows(db, qid)).values()} == {"completed"}


# ═══════════════════════════════════════════════════════════════════════════════ migration 073

def _load_073():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "073_quest_shadow.py")
    spec = importlib.util.spec_from_file_location("mig073", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_073_chain():
    mod = _load_073()
    assert mod.revision == "073_quest_shadow" and len(mod.revision) <= 32
    assert mod.down_revision == "072_world_quests"


def test_migration_073_upgrade_downgrade_upgrade(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_073()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    cols = lambda conn, t: {c["name"]: c for c in inspect(conn).get_columns(t)}  # noqa: E731
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER)"))
        conn.execute(text("INSERT INTO quests (id, title) VALUES (1, 'Старый')"))
        for _ in range(2):  # the second run is a no-op (schema checked first)
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        assert cols(conn, "quests")["shadow_reward"]["nullable"]
        assert cols(conn, "quest_stages")["reward_shadow"]["nullable"]
        assert conn.execute(text("SELECT shadow_reward FROM quests")).scalar() is None
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
        assert set(cols(conn, "quests")) == {"id", "title"}
        assert set(cols(conn, "quest_stages")) == {"id", "quest_id"}
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        assert "shadow_reward" in cols(conn, "quests") and "reward_shadow" in cols(conn, "quest_stages")
    engine.dispose()


def test_models_carry_the_columns():
    assert models.Quest.__table__.c.shadow_reward.nullable
    assert models.QuestStage.__table__.c.reward_shadow.nullable


def test_single_alembic_head():
    versions = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
    revisions, downs = set(), set()
    for name in os.listdir(versions):
        if not name.endswith(".py"):
            continue
        spec = importlib.util.spec_from_file_location(f"m_{name[:-3]}", os.path.join(versions, name))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        revisions.add(mod.revision)
        down = mod.down_revision
        downs.update(down if isinstance(down, (tuple, list)) else [down])
    assert revisions - downs == {"083_quest_hide_source_hint"}  # FEAT-245 (083 quest hide source hint) moved the head
