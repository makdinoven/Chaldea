"""FEAT-258 QA (task #3) — «Показывать этапы заранее»: the stages a player sees before he reaches them.

* `quest_stages.visible_path` — the pure walk: up to and including the first fork, never past it, no loops;
* what the client gets (`stage_path` in the cards of all five surfaces and in the journal): an exact key set, no
  endings / branches / rewards / descriptions / riddles; a hidden quest answers the same `null` on every stage;
* the admin flag (`show_stages`): defaults, reset together with the world flag, access, validation;
* AI residents never get a future stage; no extra SQL; migration 092.

Real `crud` / routes on the FEAT-219 aiosqlite harness; the model client is a fake.
"""

import importlib.util
import json
import os
import re
import sys

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, event, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import models  # noqa: E402
import npc_ai_context  # noqa: E402
import schemas  # noqa: E402
from feat257_helpers import ai_env, ai_on, build, prompts_of, publish, talk_gate  # noqa: E402
from npc_ai_helpers import GOOD_MEMORY, GOOD_REPLY, resp  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, NPC, OTHER_CHAR, RING, bag, db, event_loop, scalar,
)
from quest_stages import Stage, StageGraph, visible_path  # noqa: E402
from stage220_helpers import accept, batch, create_quest, edit, kill, obj, stage, staged_ids  # noqa: E402
from test_quest_boards_qa import (  # noqa: E402
    ADMIN, BOARD, EDITOR, MODERATOR_READ, PLAYER, STRANGER, _api, _gate, _world,
)

VERSIONS_DIR = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")
REV = "092_quest_show_stages"
SECRET = "СЕКРЕТ"  # marks everything that must never leave the server before its time


# ═══════════════════════════════════════════════════════════════════════════════ visible_path (pure)

def _s(sid, *, objectives=1, ending=False, nxt=None, sort=None):
    return Stage(id=sid, title=f"Э{sid}", sort_order=sid if sort is None else sort, is_ending=ending,
                 next_stage_id=nxt, ending_title=f"{SECRET} {sid}" if ending else None,
                 objective_ids=[sid * 10 + i for i in range(objectives)],
                 objectives=[{"description": f"Цель {sid}.{i}", "target_count": i + 1} for i in range(objectives)])


def _walk(*stages, start=None):
    graph = StageGraph(1, sorted(stages, key=lambda s: (s.sort_order, s.id)))
    path = visible_path(graph, graph.by_id[start] if start else graph.first)
    return [s["title"] for s in path["stages"]], path["decision_ahead"]


class TestVisiblePath:

    def test_straight_quest_shows_the_last_stage_as_an_ordinary_step(self):
        stages = [_s(1), _s(2, objectives=2), _s(3, ending=True)]
        assert _walk(*stages) == (["Э1", "Э2", "Э3"], False)
        path = visible_path(StageGraph(1, stages), stages[0])
        assert path["stages"][1] == {"title": "Э2", "objectives": [
            {"description": "Цель 2.0", "target_count": 1}, {"description": "Цель 2.1", "target_count": 2}]}
        assert all(set(s) == {"title", "objectives"} for s in path["stages"])  # the last one looks the same

    def test_fork_first(self):
        assert _walk(_s(1, objectives=0), _s(2, ending=True), _s(3, ending=True)) == (["Э1"], True)

    def test_fork_later_is_shown_and_stops_the_walk(self):
        assert _walk(_s(1), _s(2, objectives=0), _s(3), _s(4, ending=True), _s(5, ending=True)) == (
            ["Э1", "Э2"], True)

    def test_first_stage_leads_straight_to_the_ending(self):
        assert _walk(_s(1), _s(2, ending=True)) == (["Э1", "Э2"], False)

    def test_a_quest_of_one_ending(self):
        assert _walk(_s(1, ending=True)) == (["Э1"], False)

    def test_explicit_next_stage_out_of_order(self):
        assert _walk(_s(1, nxt=4), _s(2, nxt=3), _s(3, ending=True), _s(4, nxt=2)) == (
            ["Э1", "Э4", "Э2", "Э3"], False)

    def test_next_stage_falls_back_to_sort_order_then_id(self):
        assert _walk(_s(9, sort=0), _s(5, sort=1), _s(7, sort=1), _s(1, sort=2, ending=True)) == (
            ["Э9", "Э5", "Э7", "Э1"], False)
        # a next_stage_id that is not a stage of this quest is ignored, as by the engine
        assert _walk(_s(1, nxt=777), _s(2, ending=True)) == (["Э1", "Э2"], False)

    def test_a_loop_in_old_data_stops(self):
        assert _walk(_s(1), _s(2, nxt=1), _s(3, ending=True)) == (["Э1", "Э2"], False)

    def test_branch_without_a_fork_stage_hides_the_ending(self):
        """1555 / 1559: an escort stage ends in one of two endings — the first must not look certain."""
        stages = [_s(1), _s(2, nxt=3), _s(3, ending=True), _s(4, ending=True)]
        assert _walk(*stages) == (["Э1", "Э2"], True)
        assert _walk(*stages, start=3) == (["Э3"], False)  # reached: the holder's own current stage

    def test_from_inside_a_chosen_branch(self):
        stages = [_s(1), _s(2, objectives=0), _s(3, nxt=5), _s(4, ending=True), _s(5, ending=True)]
        assert _walk(*stages, start=3) == (["Э3", "Э5"], False)
        assert _walk(*stages, start=2) == (["Э2"], True)

    def test_second_fork_after_a_chosen_branch(self):
        stages = [_s(1, objectives=0), _s(2), _s(3, objectives=0), _s(4, ending=True), _s(5, ending=True)]
        assert _walk(*stages, start=2) == (["Э2", "Э3"], True)

    def test_no_start_is_no_path_and_the_graph_is_not_shared(self):
        graph = StageGraph(1, [_s(1), _s(2, ending=True)])
        assert visible_path(graph, None) is None
        visible_path(graph, graph.first)["stages"][0]["objectives"][0]["description"] = "порча"
        assert graph.first.objectives[0]["description"] == "Цель 1.0"


# ═══════════════════════════════════════════════════════════════════════════════ the quests

def _forked():
    """Лавка -> Погоня (+ a riddle) -> Развилка -> Верность (ending) | Тайник -> Выгода (ending)."""
    stages = [
        stage("Лавка", sort_order=0),
        stage("Погоня", sort_order=1, description=f"{SECRET} описание погони"),
        stage("Развилка", sort_order=2, description=f"{SECRET} описание развилки"),
        stage("Верность", True, sort_order=3, ending_title=f"{SECRET} концовка", reward_exp=98761,
              reward_items=[{"item_id": RING, "quantity": 1}], description=f"{SECRET} верность"),
        stage("Тайник", sort_order=4, next_index=5),
        stage("Выгода", True, sort_order=5, ending_title=f"{SECRET} выгода", reward_currency=98762),
    ]
    objectives = [
        obj("kill_mob_any", 0, count=2, description="Осмотреть лавку"),
        obj("kill_mob_any", 1, count=3, description="Догнать вора"),
        obj("riddle", 1, description="Ответить на загадку",
            params={"question": f"{SECRET} вопрос?", "answers": [f"{SECRET} ответ"]}),
        obj("custom", 3, description=f"{SECRET} цель верности"),
        obj("kill_mob_any", 4, description="Вскрыть тайник"),
        obj("custom", 5, description="Продать амулет"),
    ]
    return stages, objectives


FORKED_PATH = {"stages": [
    {"title": "Лавка", "objectives": [{"description": "Осмотреть лавку", "target_count": 2}]},
    {"title": "Погоня", "objectives": [{"description": "Догнать вора", "target_count": 3},
                                       {"description": "Ответить на загадку", "target_count": 1}]},
    {"title": "Развилка", "objectives": []}], "decision_ahead": True}


def _straight():
    return ([stage("Лавка", sort_order=0), stage("Письмо", sort_order=1, description=f"{SECRET} письмо"),
             stage("Возвращение", True, sort_order=2, ending_title=f"{SECRET} концовка", reward_exp=98761)],
            [obj("kill_mob_any", 0, description="Осмотреть лавку"),
             obj("kill_mob_any", 1, count=2, description="Отбить письмо"),
             obj("custom", 2, description="Вернуться к старосте")])


async def _card(db, qid):
    return {c["id"]: c for c in await crud.get_available_quests_for_npc(db, NPC, CHAR)}[qid]


async def _entry(db, qid, char=CHAR):
    """The journal entry as the route sends it (through the response model)."""
    entry = {q["quest_id"]: q for q in await crud.get_active_quests(db, char)}[qid]
    return json.loads(schemas.ActiveQuestRead(**entry).json())


def _titles(entry):
    path = entry["stage_path"]
    return None if path is None else ([s["title"] for s in path["stages"]], path["decision_ahead"])


def _raw(value):
    return json.dumps(value, ensure_ascii=False, default=str)


# ═══════════════════════════════════════════════════════════════════════════════ cards

class TestCards:

    async def test_shown_forked_quest_sends_exactly_the_whitelist(self, db):
        card = await _card(db, await create_quest(db, *_forked()))
        assert card["has_stages"] is True and card["stage_path"] == FORKED_PATH
        assert [o["description"] for o in card["objectives"]] == ["Осмотреть лавку"]  # unchanged: the first stage
        raw = _raw(card)
        for leak in (SECRET, "98761", "98762", "Верность", "Тайник", "Выгода", "Вскрыть", "Продать", "Кольцо"):
            assert leak not in raw, leak

    async def test_straight_quest_does_not_mark_its_last_stage(self, db):
        card = await _card(db, await create_quest(db, *_straight()))
        assert [s["title"] for s in card["stage_path"]["stages"]] == ["Лавка", "Письмо", "Возвращение"]
        assert card["stage_path"]["decision_ahead"] is False
        assert SECRET not in _raw(card) and "98761" not in _raw(card) and "ending" not in _raw(card["stage_path"])

    async def test_hidden_quest_is_the_first_stage_only(self, db):
        card = await _card(db, await create_quest(db, *_forked(), show_stages=False))
        assert (card["has_stages"], card["stage_path"]) == (True, None)
        assert "Погоня" not in _raw(card) and "Догнать" not in _raw(card) and SECRET not in _raw(card)

    async def test_stageless_quest(self, db):
        card = await _card(db, await create_quest(db, None, [obj()]))
        assert (card["has_stages"], card["stage_path"]) == (False, None)

    async def test_taken_quest_keeps_the_start_path_on_the_card(self, db):
        qid = await create_quest(db, *_straight())
        await accept(db, qid)
        await batch(db, [kill()])
        card = await _card(db, qid)
        assert card["player_status"] == "active" and card["stage_path"]["stages"][0]["title"] == "Лавка"

    async def test_sql_in_a_title_is_plain_text(self, db):
        stages, objectives = _straight()
        stages[1]["title"] = "'; DROP TABLE quests; --"
        qid = await create_quest(db, stages, objectives)
        assert (await _card(db, qid))["stage_path"]["stages"][1]["title"] == "'; DROP TABLE quests; --"
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1


class TestSurfacesHttp:
    """The five places a card is read from — through the real routes (response models included)."""

    async def _seed(self, db, surface, show):
        await _world(db)
        await db.commit()
        qid = await create_quest(db, *_forked(), show_stages=show)
        if surface == "board":
            await db.execute(text("UPDATE quests SET source_type = 'board', npc_id = NULL, board_id = :b"),
                             {"b": BOARD})
            await _gate(db)
        elif surface == "item":
            await db.execute(text("UPDATE quests SET source_type = 'item', npc_id = NULL"))
            db.add(models.QuestSourceItem(quest_id=qid, item_id=HERB))
            await bag(db, HERB, 1)
        elif surface == "place":
            await db.execute(text("UPDATE quests SET source_type = 'place', npc_id = NULL, place_location_id = :l, "
                                  "discovery_text = 'Следы у колодца'"), {"l": LOC_A})
        elif surface == "offer":
            await db.execute(text("UPDATE quests SET source_type = 'personal', npc_id = NULL"))
            db.add(models.QuestAssignment(quest_id=qid, quest_title="Амулет", character_id=CHAR, mode="offer",
                                          status="offered", assigned_by_user_id=1, created_at=crud._utcnow()))
        await db.commit()
        db.expunge_all()
        return qid

    SURFACES = {
        "npc": (f"/locations/npcs/{NPC}/quests", lambda body: body[0]),
        "board": (f"/locations/boards/{BOARD}/quests", lambda body: body["quests"][0]),
        "item": (f"/locations/quests/items/{HERB}/read", lambda body: body["quest"]),
        "place": (f"/locations/{LOC_A}/discoveries", lambda body: body["discoveries"][0]["quest"]),
        "offer": ("/locations/quests/offers", lambda body: body["offers"][0]["quest"]),
    }

    @pytest.mark.parametrize("show", [True, False], ids=["shown", "hidden"])
    @pytest.mark.parametrize("surface", list(SURFACES))
    async def test_card(self, db, surface, show):
        qid = await self._seed(db, surface, show)
        url, pick = self.SURFACES[surface]
        async with _api(db, PLAYER) as c:
            res = await c.get(url, params={"character_id": CHAR})
        assert res.status_code == 200, res.text
        card = pick(res.json())
        assert card["id"] == qid and card["has_stages"] is True
        assert card["stage_path"] == (FORKED_PATH if show else None)
        assert SECRET not in res.text and "Тайник" not in res.text
        if not show:
            assert "Погоня" not in res.text and "Догнать" not in res.text

    @pytest.mark.parametrize("surface", ["npc", "offer"])
    async def test_a_stranger_gets_nothing(self, db, surface):
        await self._seed(db, surface, True)
        async with _api(db, STRANGER) as c:
            res = await c.get(self.SURFACES[surface][0], params={"character_id": CHAR})
        assert res.status_code == 403 and "Погоня" not in res.text


# ═══════════════════════════════════════════════════════════════════════════════ journal

class TestJournal:

    async def _taken(self, db, build_, **kw):
        qid = await create_quest(db, *build_(), **kw)
        cq = await accept(db, qid)
        return qid, cq, (await staged_ids(db, qid))[0]

    async def test_straight_from_the_current_stage(self, db):
        qid, _cq, _ = await self._taken(db, _straight)
        assert _titles(await _entry(db, qid)) == (["Лавка", "Письмо", "Возвращение"], False)
        await batch(db, [kill()])
        entry = await _entry(db, qid)
        assert _titles(entry) == (["Письмо", "Возвращение"], False)
        assert [p["title"] for p in entry["past_stages"]] == ["Лавка"]
        assert "98761" not in _raw(entry) and f"{SECRET} концовка" not in _raw(entry)
        await batch(db, [kill(inc=2)])
        entry = await _entry(db, qid)
        assert _titles(entry) == (["Возвращение"], False) and entry["at_ending"] is True

    async def test_before_on_and_after_the_fork(self, db):
        qid, cq, sids = await self._taken(db, _forked)
        entry = await _entry(db, qid)
        assert entry["stage_path"] == FORKED_PATH
        for leak in (SECRET, "98761", "98762", "Верность", "Тайник", "Выгода"):
            assert leak not in _raw(entry), leak
        await crud.admin_move_to_stage(db, cq, sids["Развилка"])
        entry = await _entry(db, qid)
        assert _titles(entry) == (["Развилка"], True) and entry["current_stage"]["awaiting_choice"] is True
        assert "Тайник" not in _raw(entry) and "Верность" not in _raw(entry)
        await crud.admin_move_to_stage(db, cq, sids["Тайник"])  # the chosen branch goes on, the other stays secret
        entry = await _entry(db, qid)
        assert _titles(entry) == (["Тайник", "Выгода"], False)
        assert "Верность" not in _raw(entry) and f"{SECRET} выгода" not in _raw(entry)

    async def test_hidden_quest_is_the_same_null_on_every_stage(self, db):
        qid, _cq, _ = await self._taken(db, _straight, show_stages=False)
        seen = []
        for step in (None, kill(), kill(inc=2)):
            if step:
                await batch(db, [step])
            entry = await _entry(db, qid)
            seen.append(entry["current_stage"]["title"])
            assert (entry["has_stages"], entry["stage_path"]) == (True, None)
            if len(seen) < 3:
                assert "Возвращение" not in _raw(entry) and "Вернуться" not in _raw(entry)
        assert seen == ["Лавка", "Письмо", "Возвращение"]

    async def test_the_switch_applies_at_once_to_a_taken_quest(self, db):
        qid, _cq, _ = await self._taken(db, _straight)
        await edit(db, qid, show_stages=False)
        assert _titles(await _entry(db, qid)) is None
        await edit(db, qid, show_stages=True)
        assert _titles(await _entry(db, qid)) == (["Лавка", "Письмо", "Возвращение"], False)

    async def test_stageless_and_lost_stage(self, db):
        qid = await create_quest(db, None, [obj()], title="Без этапов")
        await accept(db, qid)
        entry = await _entry(db, qid)
        assert (entry["has_stages"], entry["stage_path"]) == (False, None)
        staged, cq, _ = await self._taken(db, _straight)
        await db.execute(text("UPDATE character_quests SET current_stage_id = 9999 WHERE id = :c"), {"c": cq})
        await db.commit()
        entry = await _entry(db, staged)
        assert (entry["has_stages"], entry["current_stage"], entry["stage_path"]) == (True, None, None)

    async def test_party_member_sees_the_path_too(self, db):
        qid = await create_quest(db, *_straight(), is_party=True)
        await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"),
                         {"l": CHAR})
        for cid, lead in ((CHAR, 1), (OTHER_CHAR, 0)):
            await db.execute(text("INSERT INTO party_members (party_id, character_id, is_leader, status) "
                                  "VALUES (1, :c, :lead, 'accepted')"), {"c": cid, "lead": lead})
        await db.commit()
        await accept(db, qid)
        await batch(db, [kill()])
        for char in (CHAR, OTHER_CHAR):
            assert _titles(await _entry(db, qid, char)) == (["Письмо", "Возвращение"], False)

    async def test_journal_over_http(self, db):
        await _world(db)
        await db.commit()
        qid, _cq, _ = await self._taken(db, _forked)
        async with _api(db, PLAYER) as c:
            res = await c.get("/locations/quests/active", params={"character_id": CHAR})
        assert res.status_code == 200, res.text
        [entry] = res.json()
        assert entry["quest_id"] == qid and entry["stage_path"] == FORKED_PATH
        assert SECRET not in res.text and "Тайник" not in res.text
        async with _api(db, STRANGER) as c:
            res = await c.get("/locations/quests/active", params={"character_id": CHAR})
        assert res.status_code == 403 and "Погоня" not in res.text


# ═══════════════════════════════════════════════════════════════════════════════ the number of queries

class TestQueryCount:

    async def _count(self, db, fn):
        statements = []

        def _on(conn, cursor, statement, *args):
            statements.append(statement)

        engine = db.bind.sync_engine
        event.listen(engine, "before_cursor_execute", _on)
        try:
            await fn()
        finally:
            event.remove(engine, "before_cursor_execute", _on)
        return len(statements)

    async def test_same_for_shown_hidden_and_many(self, db):
        first = await create_quest(db, *_straight())
        await accept(db, first)

        async def cards():
            await crud.get_available_quests_for_npc(db, NPC, CHAR)

        async def journal():
            await crud.get_active_quests(db, CHAR)

        async def both():
            db.expunge_all()
            return await self._count(db, cards), await self._count(db, journal)

        shown = await both()
        await db.execute(text("UPDATE quests SET show_stages = 0"))
        await db.commit()
        assert await both() == shown
        await db.execute(text("UPDATE quests SET show_stages = 1"))
        for i in range(4):
            await accept(db, await create_quest(db, *_straight(), title=f"Дело {i}"))
        assert await both() == shown


# ═══════════════════════════════════════════════════════════════════════════════ admin flag (§3.3)

async def _flags(db, qid):
    return tuple(bool(v) for v in (await db.execute(text(
        "SELECT is_world, show_stages FROM quests WHERE id = :q"), {"q": qid})).first())


@pytest_asyncio.fixture()
async def wdb(tmp_path):
    """The full schema (world quests need their state table, publishing needs the post tables)."""
    engine, Session = await build(tmp_path / "f258.db")
    async with Session() as s:
        s.info["sessionmaker"] = Session
        yield s
    await engine.dispose()


class TestAdminFlag:

    @pytest.mark.parametrize("world, sent, stored", [
        (False, {}, True), (True, {}, False), (False, {"show_stages": None}, True), (True, {"show_stages": None}, False),
        (False, {"show_stages": False}, False), (True, {"show_stages": True}, True),
        (False, {"show_stages": True}, True), (True, {"show_stages": False}, False)])
    async def test_create(self, wdb, world, sent, stored):
        qid = await create_quest(wdb, *_straight(), is_world=world, **sent)
        assert await _flags(wdb, qid) == (world, stored)

    @pytest.mark.parametrize("world, start, body, expected", [
        # absent / null, the world flag does not change -> unchanged
        (False, False, {"title": "Новое"}, (False, False)),
        (True, True, {"title": "Новое"}, (True, True)),
        (False, False, {"show_stages": None}, (False, False)),
        (False, False, {"is_world": False}, (False, False)),
        (True, True, {"is_world": True, "show_stages": None}, (True, True)),
        # absent / null, the world flag changes -> reset to its opposite
        (False, True, {"is_world": True}, (True, False)),
        (True, False, {"is_world": False}, (False, True)),
        (False, True, {"is_world": True, "show_stages": None}, (True, False)),
        # an explicit value always wins
        (False, True, {"show_stages": False}, (False, False)),
        (True, False, {"show_stages": True}, (True, True)),
        (False, True, {"is_world": True, "show_stages": True}, (True, True)),
        (True, False, {"is_world": False, "show_stages": False}, (False, False)),
    ])
    async def test_update(self, wdb, world, start, body, expected):
        qid = await create_quest(wdb, *_straight(), is_world=world, show_stages=start)
        await edit(wdb, qid, **body)
        assert await _flags(wdb, qid) == expected

    def test_read_model_treats_null_as_on(self):
        field = schemas.QuestRead.__fields__["show_stages"]
        assert field.default is True
        assert field.validate(None, {}, loc="show_stages", cls=schemas.QuestRead) == (True, None)


class TestAdminHttp:

    async def test_put_of_one_field_changes_only_it(self, wdb):
        """The after-deploy call: 23 quests get exactly this body."""
        qid = await create_quest(wdb, *_forked())
        await accept(wdb, qid)
        tables = ("quests", "quest_stages", "quest_objectives", "character_quests", "character_quest_stages",
                  "character_quest_progress")

        async def dump():
            return {t: [dict(r._mapping) for r in (await wdb.execute(text(f"SELECT * FROM {t} ORDER BY 1"))).fetchall()]
                    for t in tables}

        before = await dump()
        async with _api(wdb, ADMIN) as c:
            res = await c.put(f"/locations/admin/quests/{qid}", json={"show_stages": False})
            assert res.status_code == 200, res.text
            assert res.json()["show_stages"] is False
            got = await c.get(f"/locations/admin/quests/{qid}")
        assert got.status_code == 200 and got.json()["show_stages"] is False
        after = await dump()
        assert (before["quests"][0].pop("show_stages"), after["quests"][0].pop("show_stages")) == (1, 0)
        assert after == before

    async def test_post_creates_with_the_defaults(self, wdb):
        body = {"npc_id": NPC, "title": "Лавка", "objectives": [obj()]}
        async with _api(wdb, ADMIN) as c:
            ordinary = await c.post("/locations/admin/quests", json=body)
            world = await c.post("/locations/admin/quests", json={**body, "is_world": True})
        assert ordinary.status_code < 300 and world.status_code < 300, (ordinary.text, world.text)
        assert (ordinary.json()["show_stages"], world.json()["show_stages"]) == (True, False)

    @pytest.mark.parametrize("who, code", [
        (None, 401), (PLAYER, 403), (EDITOR, 403), (MODERATOR_READ, 200), (ADMIN, 200)],
        ids=["guest", "player", "editor", "moderator", "admin"])
    async def test_access(self, wdb, who, code):
        qid = await create_quest(wdb, *_straight())
        async with _api(wdb, who) as c:
            res = await c.put(f"/locations/admin/quests/{qid}", json={"show_stages": False})
        assert res.status_code == code
        assert (await _flags(wdb, qid))[1] is (code != 200)

    @pytest.mark.parametrize("value", ["может быть", 2, [], {}, "' OR 1=1 --"])
    async def test_not_a_boolean_is_422(self, wdb, value):
        qid = await create_quest(wdb, *_straight())
        async with _api(wdb, ADMIN) as c:
            put = await c.put(f"/locations/admin/quests/{qid}", json={"show_stages": value})
            post = await c.post("/locations/admin/quests", json={"npc_id": NPC, "title": "Лавка", "objectives": [],
                                                                 "show_stages": value})
        assert (put.status_code, post.status_code) == (422, 422)
        assert (await _flags(wdb, qid))[1] is True


# ═══════════════════════════════════════════════════════════════════════════════ AI residents (§3.6)

class TestAiPrompt:

    FUTURE = (SECRET, "Погоня", "Догнать вора", "Развилка", "Ответить на загадку", "Верность", "Тайник")

    @pytest.mark.parametrize("show", [True, False], ids=["shown", "hidden"])
    async def test_future_stages_never_reach_the_prompt(self, wdb, monkeypatch, show):
        env = ai_env(monkeypatch, wdb)
        await ai_on(wdb)
        await create_quest(wdb, *_forked(), show_stages=show)
        [offer] = await npc_ai_context._offerable_quests(wdb, NPC, CHAR)
        assert "Осмотреть лавку" in str(offer) and not any(leak in str(offer) for leak in self.FUTURE)
        _d, ai, _n = await publish(wdb, gates=[talk_gate()], purposes=[{"npc_id": NPC, "purpose": "quests"}])
        client = env.use(resp(GOOD_REPLY + "\n[задание 1]"), resp(GOOD_MEMORY))
        await env.run(ai)
        [prompt] = [str(p) for p in prompts_of(client)]
        assert "Осмотреть лавку" in prompt  # the quest itself is offered
        for leak in self.FUTURE:
            assert leak not in prompt, leak

    async def test_nor_when_the_quest_is_taken(self, wdb, monkeypatch):
        env = ai_env(monkeypatch, wdb)
        await ai_on(wdb)
        await accept(wdb, await create_quest(wdb, *_forked()))
        _d, ai, _n = await publish(wdb, gates=[talk_gate()])
        client = env.use(resp(GOOD_REPLY), resp(GOOD_MEMORY))
        await env.run(ai)
        prompt = str(prompts_of(client)[0])
        assert "Лавка" in prompt  # the current stage is known to the resident
        for leak in self.FUTURE:
            assert leak not in prompt, leak


# ═══════════════════════════════════════════════════════════════════════════════ migration 092

def _load():
    spec = importlib.util.spec_from_file_location("mig_092", os.path.join(VERSIONS_DIR, f"{REV}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(conn, mod, direction="upgrade"):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    with Operations.context(MigrationContext.configure(conn)):
        getattr(mod, direction)()


def _stored(conn):
    return [tuple(r) for r in conn.execute(text("SELECT id, show_stages FROM quests ORDER BY id")).fetchall()]


@pytest.fixture()
def conn(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'm092.db'}")
    with engine.begin() as c:
        yield c
    engine.dispose()


class TestMigration092:

    def _seed(self, conn):
        conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT, "
                          "is_world BOOLEAN NOT NULL DEFAULT 0)"))
        conn.execute(text("INSERT INTO quests VALUES (1, 'Обычное', 0), (2, 'Мировое', 1)"))

    def test_chain_and_single_head(self):
        mod = _load()
        assert (mod.revision, mod.down_revision) == (REV, "091_post_quest_choices") and len(REV) <= 32
        revisions, downs = set(), set()
        for name in os.listdir(VERSIONS_DIR):
            if name.endswith(".py"):
                with open(os.path.join(VERSIONS_DIR, name), encoding="utf-8") as fh:
                    src = fh.read()
                revisions.update(re.findall(r"^revision\s*(?::[^=]+)?=\s*['\"]([^'\"]+)['\"]", src, re.M))
                downs.update(re.findall(r"^down_revision\s*(?::[^=]+)?=\s*['\"]([^'\"]+)['\"]", src, re.M))
        assert len(revisions - downs) == 1

    def test_up_down_up(self, conn):
        mod = _load()
        self._seed(conn)
        _run(conn, mod)
        assert _stored(conn) == [(1, 1), (2, 0)]
        conn.execute(text("INSERT INTO quests (id, title) VALUES (3, 'Новое')"))  # the server default = on
        assert _stored(conn)[2] == (3, 1)
        _run(conn, mod, "downgrade")
        assert "show_stages" not in {c["name"] for c in inspect(conn).get_columns("quests")}
        _run(conn, mod, "downgrade")  # a repeated downgrade is a no-op
        _run(conn, mod)
        assert _stored(conn) == [(1, 1), (2, 0), (3, 1)]

    def test_half_applied_run_still_hides_the_world_quests(self, conn):
        self._seed(conn)
        conn.execute(text("ALTER TABLE quests ADD COLUMN show_stages BOOLEAN NOT NULL DEFAULT 1"))
        assert _stored(conn) == [(1, 1), (2, 1)]  # MySQL committed the column, the run died before the UPDATE
        _run(conn, _load())
        assert _stored(conn) == [(1, 1), (2, 0)]

    def test_no_quests_table(self, conn):
        _run(conn, _load())
        _run(conn, _load(), "downgrade")

    def test_model_matches(self):
        column = models.Quest.__table__.c.show_stages
        assert column.nullable is False and column.server_default.arg.text == "1"
