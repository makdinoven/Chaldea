"""FEAT-233: quests and quest endings grant a title (character-service ``titles``).

* ``quests.reward_title_id`` and ``quest_stages.reward_title_id`` (ending only, granted IN ADDITION to the quest's
  title; the same id twice is granted once) — schema rules, 422 for a missing title on save (an unchanged reference
  to a since-deleted title stays editable), persistence through the admin CRUD;
* turn-in: after the COMMIT one ``POST /characters/internal/titles/grant`` per title per completed row with
  ``{character_id, title_id}``; one retry on network errors / 5xx only, a failure never fails the completion and
  never blocks the other rewards; a title deleted since the save is skipped; a replayed turn-in grants nothing;
* party quests: every participant gets the title;
* the player sees it: ``reward_titles`` on the quest card (quest-level only), the journal (quest + reached ending),
  the turn-in offers, the turn-in response and the history snapshot («Титул: <name>»);
* «Требует внимания» reports a deleted reward title;
* migration 078 up / down / up.
"""

import importlib.util
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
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
    CHAR, MOB, NPC, OTHER_CHAR, Network, db, event_loop, quest, turn_in,
)
from stage220_helpers import INJECTION, batch, create_quest, edit, obj  # noqa: E402
from test_world_quests import wdb  # noqa: E402,F401
from test_region_quests import rdb  # noqa: E402,F401

GRANT_PATH = "/characters/internal/titles/grant"
HERO, SMUGGLER, GONE = 11, 12, 999          # GONE: never stored in `titles`
TITLES = {HERO: "Спаситель Хопфенау", SMUGGLER: "Друг контрабандистов"}


async def _titles_table(session):
    await session.execute(text("CREATE TABLE IF NOT EXISTS titles (id_title INTEGER PRIMARY KEY, name TEXT)"))
    for tid, name in TITLES.items():
        await session.execute(text("INSERT INTO titles (id_title, name) VALUES (:i, :n)"), {"i": tid, "n": name})
    await session.commit()


@pytest_asyncio.fixture()
async def tdb(wdb):
    """The world-quest harness + character-service's `titles` table."""
    await _titles_table(wdb)
    yield wdb


def _notify():
    return patch.object(main.quest_notify, "notify_failures", AsyncMock())


def _grant_calls(net):
    return [body for method, url, body in net.calls if method == "POST" and url.endswith(GRANT_PATH)]


async def _ready(db, qid, char=CHAR):
    """Take the quest and finish its single kill objective."""
    with patch.object(crud, "check_action_gate", AsyncMock(return_value=True)):
        await crud.accept_quest(db, qid, char)
    await batch(db, [{"character_id": char, "event_type": "kill_mob", "target_id": MOB, "increment": 1, "meta": {}}])


async def _cq_id(db, qid, char=CHAR):
    return int((await db.execute(text("SELECT id FROM character_quests WHERE quest_id = :q AND character_id = :c"),
                                 {"q": qid, "c": char})).scalar())


async def _stageless(db, **kw):
    return await create_quest(db, None, [obj("kill_mob_any", None, count=1, description="Шаг")], **kw)


async def _staged(db, ending_title_id=None, **kw):
    ending = {"title": "Финал", "is_ending": True, "sort_order": 0, "ending_title": "Тёмный путь"}
    if ending_title_id is not None:
        ending["reward_title_id"] = ending_title_id
    return await create_quest(db, [ending], [obj("kill_mob_any", 0, count=1, description="Шаг")], **kw)


# ═══════════════════════════════════════════════════════════════════════════════ pure rules

def test_ending_title_is_added_to_the_quest_title():
    q = MagicMock(reward_title_id=HERO)
    assert crud.ending_title_ids(q, None) == [HERO]
    assert crud.ending_title_ids(q, {"is_ending": True, "reward_title_id": SMUGGLER}) == [HERO, SMUGGLER]
    assert crud.ending_title_ids(q, {"is_ending": True, "reward_title_id": HERO}) == [HERO]       # given once
    assert crud.ending_title_ids(q, {"is_ending": True, "reward_title_id": None}) == [HERO]
    assert crud.ending_title_ids(q, {"is_ending": False, "reward_title_id": SMUGGLER}) == [HERO]  # not an ending


def test_no_title_anywhere_is_empty():
    assert crud.ending_title_ids(MagicMock(reward_title_id=None), None) == []
    assert crud.ending_title_ids(MagicMock(spec=[]), None) == []                 # an object without the column
    assert crud.ending_title_ids(MagicMock(), None) == []                        # a non-int attribute is ignored
    assert crud.ending_title_ids(MagicMock(reward_title_id=True), None) == []    # bool is not an id
    assert crud.ending_title_ids(MagicMock(reward_title_id=None),
                                 {"is_ending": True, "reward_title_id": SMUGGLER}) == [SMUGGLER]


def test_snapshot_carries_the_titles_only_when_given():
    titles = [{"id": HERO, "name": TITLES[HERO]}]
    assert crud.build_reward_snapshot(0, 0, [], None, titles=titles)["titles"] == titles
    assert "titles" not in crud.build_reward_snapshot(0, 0, [], None, titles=[])   # the old shape is kept
    assert "titles" not in crud.build_reward_snapshot(0, 0, [], None)
    assert crud.snapshot_titles([{"id": 1, "name": "А"}, {"id": "x"}, "junk", {"name": "Б"}]) == [{"id": 1, "name": "А"}]
    assert crud.snapshot_titles(None) == []


# ═══════════════════════════════════════════════════════════════════════════════ schema

@pytest.mark.parametrize("value,ok", [(None, True), (1, True), (HERO, True), (0, False), (-1, False)])
def test_quest_title_bounds(value, ok):
    for model in (schemas.QuestCreate, schemas.QuestUpdate):
        data = {"title": "Т"} if model is schemas.QuestUpdate else {"title": "Т", "npc_id": 1}
        if ok:
            assert model(**data, reward_title_id=value).reward_title_id == value
        else:
            with pytest.raises(ValidationError):
                model(**data, reward_title_id=value)


def test_quest_title_rejects_text():
    with pytest.raises(ValidationError):
        schemas.QuestCreate(title="Т", npc_id=1, reward_title_id=INJECTION)


def test_ending_title_only_on_an_ending():
    assert schemas.QuestStageWrite(title="Финал", is_ending=True, reward_title_id=HERO).reward_title_id == HERO
    with pytest.raises(ValidationError) as exc:
        schemas.QuestStageWrite(title="Шаг", is_ending=False, reward_title_id=HERO)
    assert "Награда концовки задаётся только у этапа-концовки" in str(exc.value)
    with pytest.raises(ValidationError):
        schemas.QuestStageWrite(title="Финал", is_ending=True, reward_title_id=0)


def test_update_keeps_an_unsent_field_unset():
    assert "reward_title_id" not in schemas.QuestUpdate(title="Т").dict(exclude_unset=True)
    assert schemas.QuestUpdate(reward_title_id=None).dict(exclude_unset=True) == {"reward_title_id": None}


def test_read_schemas_carry_the_fields():
    assert "reward_title_id" in schemas.QuestRead.__fields__
    assert "reward_title_id" in schemas.QuestStageRead.__fields__
    for model in (schemas.QuestAvailableRead, schemas.ActiveQuestRead, schemas.QuestCompleteResponse,
                  schemas.TurnInOffer):
        assert model.__fields__["reward_titles"].default == []
    assert schemas.CompletedQuestRewards.__fields__["titles"].default == []
    assert schemas.QuestRewardTitleRead(id=1, name=None).dict() == {"id": 1, "name": None}


# ═══════════════════════════════════════════════════════════════════════════════ admin CRUD + validation

@pytest.mark.asyncio
async def test_create_and_update_store_the_fields(tdb):
    qid = await _staged(tdb, ending_title_id=SMUGGLER, reward_title_id=HERO)
    assert (await tdb.execute(text("SELECT reward_title_id FROM quests WHERE id = :q"), {"q": qid})).scalar() == HERO
    stage = (await tdb.execute(text("SELECT id, reward_title_id FROM quest_stages WHERE quest_id = :q"),
                               {"q": qid})).first()
    assert stage[1] == SMUGGLER
    view = await crud.quest_stages_view(tdb, qid)
    assert view[0]["reward_title_id"] == SMUGGLER
    # the admin save clears both (null)
    await edit(tdb, qid, reward_title_id=None,
               stages=[{"id": int(stage[0]), "title": "Финал", "is_ending": True, "sort_order": 0}])
    assert (await tdb.execute(text("SELECT reward_title_id FROM quests WHERE id = :q"), {"q": qid})).scalar() is None
    assert (await tdb.execute(text("SELECT reward_title_id FROM quest_stages WHERE id = :s"),
                              {"s": int(stage[0])})).scalar() is None


@pytest.mark.asyncio
async def test_create_without_the_field_is_null(tdb):
    qid = await _stageless(tdb)
    assert (await tdb.execute(text("SELECT reward_title_id FROM quests WHERE id = :q"), {"q": qid})).scalar() is None


@pytest.mark.asyncio
async def test_missing_quest_title_is_422(tdb):
    with pytest.raises(HTTPException) as exc:
        await _stageless(tdb, reward_title_id=GONE, title="Нет титула")
    assert exc.value.status_code == 422
    assert exc.value.detail == crud.MSG_QUEST_TITLE_NOT_FOUND == "Титул за задание не найден"


@pytest.mark.asyncio
async def test_missing_ending_title_is_422(tdb):
    with pytest.raises(HTTPException) as exc:
        await _staged(tdb, ending_title_id=GONE, title="Нет титула концовки")
    assert exc.value.status_code == 422
    assert exc.value.detail.startswith("Титул концовки не найден") and str(GONE) in exc.value.detail


@pytest.mark.asyncio
async def test_update_to_a_missing_title_is_422_and_changes_nothing(tdb):
    qid = await _stageless(tdb, reward_title_id=HERO, title="Правка")
    with pytest.raises(HTTPException) as exc:
        await edit(tdb, qid, reward_title_id=GONE)
    assert exc.value.status_code == 422
    await tdb.rollback()
    assert (await tdb.execute(text("SELECT reward_title_id FROM quests WHERE id = :q"), {"q": qid})).scalar() == HERO


@pytest.mark.asyncio
async def test_an_unchanged_reference_to_a_deleted_title_stays_editable(tdb):
    qid = await _staged(tdb, ending_title_id=SMUGGLER, reward_title_id=HERO, title="Старое задание")
    stage_id = int((await tdb.execute(text("SELECT id FROM quest_stages WHERE quest_id = :q"), {"q": qid})).scalar())
    await tdb.execute(text("DELETE FROM titles"))
    await tdb.commit()
    # the admin re-saves the quest as it is (other fields changed) — no 422
    await edit(tdb, qid, title="Старое задание (правка)", reward_title_id=HERO,
               stages=[{"id": stage_id, "title": "Финал", "is_ending": True, "sort_order": 0,
                        "reward_title_id": SMUGGLER}])
    assert (await tdb.execute(text("SELECT title FROM quests WHERE id = :q"), {"q": qid})).scalar() \
        == "Старое задание (правка)"


# ═══════════════════════════════════════════════════════════════════════════════ turn-in -> title grant

@pytest.mark.asyncio
async def test_quest_title_is_granted_after_the_commit(tdb):
    qid = await _stageless(tdb, reward_title_id=HERO, title="Спасение")
    await _ready(tdb, qid)
    cq = await _cq_id(tdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert result["success"] is True
    assert result["reward_titles"] == [{"id": HERO, "name": TITLES[HERO]}]
    assert _grant_calls(net) == [{"character_id": CHAR, "title_id": HERO}]
    snap = json.loads((await tdb.execute(text("SELECT reward_snapshot FROM character_quests WHERE id = :i"),
                                         {"i": cq})).scalar())
    assert snap["titles"] == [{"id": HERO, "name": TITLES[HERO]}]
    history = await crud.get_completed_quests(tdb, CHAR)
    assert [h["rewards"]["titles"] for h in history["items"] if h["quest_id"] == qid] == [
        [{"id": HERO, "name": TITLES[HERO]}]]
    # the response model accepts it
    assert schemas.QuestCompleteResponse(**result).reward_titles[0].name == TITLES[HERO]


@pytest.mark.asyncio
async def test_no_title_no_call(tdb):
    qid = await _stageless(tdb, title="Без титула")
    await _ready(tdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert result["success"] is True and result["reward_titles"] == []
    assert _grant_calls(net) == []
    history = await crud.get_completed_quests(tdb, CHAR)
    assert [h["rewards"]["titles"] for h in history["items"] if h["quest_id"] == qid] == [[]]


@pytest.mark.asyncio
async def test_ending_title_is_granted_in_addition(tdb):
    qid = await _staged(tdb, ending_title_id=SMUGGLER, reward_title_id=HERO, title="Новая хозяйка")
    await _ready(tdb, qid)
    # the journal already shows both
    active = [a for a in await crud.get_active_quests(tdb, CHAR) if a["quest_id"] == qid]
    assert [t["id"] for t in active[0]["reward_titles"]] == [HERO, SMUGGLER]
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert [t["id"] for t in result["reward_titles"]] == [HERO, SMUGGLER]
    assert [c["title_id"] for c in _grant_calls(net)] == [HERO, SMUGGLER]


@pytest.mark.asyncio
async def test_ending_only_title(tdb):
    qid = await _staged(tdb, ending_title_id=SMUGGLER, title="Только концовка")
    await _ready(tdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert result["reward_titles"] == [{"id": SMUGGLER, "name": TITLES[SMUGGLER]}]
    assert _grant_calls(net) == [{"character_id": CHAR, "title_id": SMUGGLER}]


@pytest.mark.asyncio
async def test_the_same_title_on_quest_and_ending_is_granted_once(tdb):
    qid = await _staged(tdb, ending_title_id=HERO, reward_title_id=HERO, title="Дубль")
    await _ready(tdb, qid)
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert [t["id"] for t in result["reward_titles"]] == [HERO]
    assert len(_grant_calls(net)) == 1


@pytest.mark.asyncio
async def test_card_shows_the_quest_level_title_only(tdb):
    plain = await _stageless(tdb, reward_title_id=HERO, title="Карточка")
    hidden = await _staged(tdb, ending_title_id=SMUGGLER, title="Сюрприз")
    cards = {c["id"]: c for c in await crud.get_available_quests_for_npc(tdb, NPC, CHAR)}
    assert cards[plain]["reward_titles"] == [{"id": HERO, "name": TITLES[HERO]}]
    assert cards[hidden]["reward_titles"] == []        # an ending's own title is not revealed in advance
    assert schemas.QuestRewardTitleRead(**cards[plain]["reward_titles"][0]).name == TITLES[HERO]


@pytest.mark.asyncio
async def test_a_title_deleted_since_the_save_is_skipped(tdb):
    qid = await _stageless(tdb, reward_title_id=HERO, shadow_reward=10, title="Удалённый титул")
    await _ready(tdb, qid)
    await tdb.execute(text("DELETE FROM titles WHERE id_title = :t"), {"t": HERO})
    await tdb.commit()
    net = Network()
    with _notify():
        result = await turn_in(tdb, qid, net=net)
    assert result["success"] is True and result["reward_titles"] == []
    assert _grant_calls(net) == []
    assert result["reward_shadow"] == 10                # the other rewards are paid as usual


@pytest.mark.asyncio
async def test_failed_title_call_never_fails_the_completion_nor_the_other_rewards(tdb):
    qid = await _stageless(tdb, reward_title_id=HERO, shadow_reward=40, reward_currency=25, title="Сбой")
    await _ready(tdb, qid)
    shadow = AsyncMock(return_value=True)
    with _notify(), patch.object(main, "_apply_quest_title", AsyncMock(return_value=False)) as apply, \
            patch.object(main, "_apply_quest_shadow", shadow):
        result = await turn_in(tdb, qid)
    assert result["success"] is True and result["reward_currency"] == 25
    apply.assert_awaited_once()
    shadow.assert_awaited_once()                        # the shadow after it is still sent
    status = (await tdb.execute(text("SELECT status FROM character_quests WHERE quest_id = :q"), {"q": qid})).scalar()
    assert status == "completed"


@pytest.mark.asyncio
async def test_a_replayed_turn_in_grants_nothing_twice(tdb):
    qid = await _stageless(tdb, reward_title_id=HERO, title="Повтор")
    await _ready(tdb, qid)
    net = Network()
    with _notify():
        assert (await turn_in(tdb, qid, net=net))["success"] is True
        with pytest.raises(HTTPException) as exc:
            await turn_in(tdb, qid, net=net)
    assert exc.value.status_code in (404, 409)
    assert len(_grant_calls(net)) == 1


@pytest.mark.asyncio
async def test_turn_in_offer_shows_the_titles(tdb):
    qid = await _staged(tdb, ending_title_id=SMUGGLER, reward_title_id=HERO, title="Сдача у НПС",
                        turn_in_mode="npc")
    await _ready(tdb, qid)
    offers = [o for o in await crud.get_npc_turn_in_offers(tdb, CHAR, NPC) if o["quest_id"] == qid]
    assert [t["id"] for t in offers[0]["reward_titles"]] == [HERO, SMUGGLER]
    assert schemas.TurnInOffer(**offers[0]).reward_titles[1].name == TITLES[SMUGGLER]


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
    ((404,), 1, False),                           # a deleted title / unknown character is not retried
    ((422,), 1, False),
    ((RuntimeError("boom"),), 1, False),          # unexpected: logged, never raised
])
async def test_helper_retry_policy(answers, calls, ok):
    http = _Answers(answers)
    with patch.object(main.httpx, "AsyncClient", http.factory), patch.object(main, "logger"):
        assert await main._apply_quest_title(CHAR, 7, HERO) is ok
    assert len(http.calls) == calls
    assert {c[0] for c in http.calls} == {f"{main.settings.CHARACTER_SERVICE_URL}{GRANT_PATH}"}
    assert all(c[1] == {"character_id": CHAR, "title_id": HERO} for c in http.calls)  # the retry is the same call
    assert all("X-Internal-Token" in c[2] for c in http.calls)


def test_attempts_constant():
    assert main.QUEST_TITLE_ATTEMPTS == 2


# ═══════════════════════════════════════════════════════════════════════════════ party turn-in

@pytest.mark.asyncio
async def test_party_turn_in_gives_every_participant_the_title(db):
    """FEAT-221 party path: one grant per participant (quest title + ending title for everyone)."""
    from test_quest_party import _party_quest, _rows, _taken, _turn_in  # helpers only (no test collection)
    await _titles_table(db)
    qid = await _party_quest(db, objectives=[obj("kill_mob_any", count=1, description="Облава")],
                             reward_title_id=HERO, title="Облава героев")
    _pid, cqs = await _taken(db, qid)
    await batch(db, [{"character_id": OTHER_CHAR, "event_type": "kill_mob", "target_id": MOB, "increment": 1,
                      "meta": {}}])
    net = Network()
    result = await _turn_in(db, qid, net=net)
    assert result["success"] is True and result["reward_titles"] == [{"id": HERO, "name": TITLES[HERO]}]
    calls = sorted(_grant_calls(net), key=lambda c: c["character_id"])
    assert calls == [{"character_id": CHAR, "title_id": HERO}, {"character_id": OTHER_CHAR, "title_id": HERO}]
    for cq in cqs.values():
        snap = json.loads((await db.execute(text("SELECT reward_snapshot FROM character_quests WHERE id = :i"),
                                            {"i": cq})).scalar())
        assert snap["titles"] == [{"id": HERO, "name": TITLES[HERO]}]
    assert {v[1] for v in (await _rows(db, qid)).values()} == {"completed"}


# ═══════════════════════════════════════════════════════════════════════════════ «Требует внимания»

@pytest.mark.asyncio
async def test_attention_reports_a_deleted_reward_title(rdb):
    import quest_attention as qa
    import region_quests as rq
    await _titles_table(rdb)
    await quest(rdb, 301, active=False, reward_title_id=HERO, title="Живой титул")
    await quest(rdb, 302, active=False, title="Титул концовки удалят")
    rdb.add(models.QuestStage(id=3021, quest_id=302, sort_order=0, title="Финал", is_ending=True,
                              ending_title="Тёмный путь", reward_title_id=SMUGGLER))
    await quest(rdb, 303, active=False, reward_title_id=GONE, title="Титула не было")
    await rdb.commit()
    await rdb.execute(text("DELETE FROM titles WHERE id_title = :t"), {"t": SMUGGLER})
    await rdb.commit()
    snap = await rq.load_snapshot(rdb)
    assert snap.quests[301].reward_title_id == HERO
    assert [s.reward_title_id for s in snap.stages[302]] == [SMUGGLER]
    blocked = {i["quest_id"]: i["message"] for i in await qa.compute(rdb, snap) if i["rule"] == qa.RULE_BLOCKED}
    assert 301 not in blocked
    assert f"титула-награды #{SMUGGLER} больше нет" in blocked[302]
    assert f"титула-награды #{GONE} больше нет" in blocked[303]


@pytest.mark.asyncio
async def test_attention_skips_the_title_check_without_the_table(rdb):
    import quest_attention as qa
    import region_quests as rq
    await quest(rdb, 304, active=False, reward_title_id=GONE, title="Без таблицы")
    items = await qa.compute(rdb, await rq.load_snapshot(rdb))
    assert not any("титула-награды" in i["message"] for i in items)


# ═══════════════════════════════════════════════════════════════════════════════ migration 078

def _load_078():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "078_quest_title_reward.py")
    spec = importlib.util.spec_from_file_location("mig078", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_078_chain():
    mod = _load_078()
    assert mod.revision == "078_quest_title_reward" and len(mod.revision) <= 32
    assert mod.down_revision == "077_region_quest_admin"


def test_migration_078_upgrade_downgrade_upgrade(tmp_path):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _load_078()
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    cols = lambda conn, t: {c["name"]: c for c in inspect(conn).get_columns(t)}  # noqa: E731
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT)"))
        conn.execute(text("CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER)"))
        conn.execute(text("INSERT INTO quests (id, title) VALUES (1, 'Старый')"))
        for _ in range(2):  # the second run is a no-op (schema checked first)
            with Operations.context(MigrationContext.configure(conn)):
                mod.upgrade()
        assert cols(conn, "quests")["reward_title_id"]["nullable"]
        assert cols(conn, "quest_stages")["reward_title_id"]["nullable"]
        assert conn.execute(text("SELECT reward_title_id FROM quests")).scalar() is None
        with Operations.context(MigrationContext.configure(conn)):
            mod.downgrade()
        assert set(cols(conn, "quests")) == {"id", "title"}
        assert set(cols(conn, "quest_stages")) == {"id", "quest_id"}
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        assert "reward_title_id" in cols(conn, "quests") and "reward_title_id" in cols(conn, "quest_stages")
    engine.dispose()


def test_models_carry_the_columns():
    assert models.Quest.__table__.c.reward_title_id.nullable
    assert models.QuestStage.__table__.c.reward_title_id.nullable
