"""FEAT-257 QA (tasks #8, #9) — shared harness: decisions made by a post, their gifts, `talk_to` of a post, the NPC's
reaction and the single offer.

The FEAT-219 aiosqlite database (`quest219_sqlite`) plus the tables the publishing routes and the AI replies touch.
The REAL routes / crud / quest engine run; only the network (`httpx.AsyncClient`, recorded by `Net`), the after-commit
pushes and the model client are fake. Every module that opens its own session gets the test database.
"""

import json
import os
import re
import shutil
import sys
import tempfile
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import fame_read  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import npc_ai  # noqa: E402
import npc_ai_context  # noqa: E402
import npc_capabilities  # noqa: E402
import post_skills  # noqa: E402
import quest_choices  # noqa: E402
import schemas  # noqa: E402
from config import settings  # noqa: E402
from npc_ai_helpers import DDL as AI_DDL, _mysql_to_sqlite  # noqa: E402
from quest219_sqlite import (  # noqa: E402
    CHAR, LOC_A, LOC_B, NPC, OTHER_CHAR, OTHER_USER, USER, _now_hook, build_schema, scalar, user,
)
from stage220_helpers import (  # noqa: E402
    accept, amulet_objectives, amulet_stages, batch, create_quest, create_tree, effect, kill, staged_ids, tree_payload,
)

SELL, RETURN, BYE = "Хочу продать амулет", "Я принёс амулет", "Прощай"
ANSWER_SELL = "По рукам. Держи задаток и помалкивай."
ANSWER_RETURN = "Старосте скажу сам. Спасибо тебе."
SKILL = 700

EXTRA_COLUMNS = ("unconscious_until TIMESTAMP", "npc_ai_enabled INTEGER NOT NULL DEFAULT 0", "npc_role TEXT",
                 "age INTEGER", "biography TEXT", "personality TEXT", "appearance TEXT", "background TEXT",
                 "npc_romance TEXT", "jail_district_id INTEGER")


_TEMPLATE = {}   # the schema is built once per run, every test gets a copy of the file


def _engine(path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)
    _now_hook(engine)
    event.listen(engine.sync_engine, "before_cursor_execute", _mysql_to_sqlite, retval=True)
    return engine


async def build(path):
    """(engine, sessionmaker) of a fresh database with everything FEAT-257 touches."""
    template = _TEMPLATE.get("path")
    if not template or not os.path.exists(template):
        template = os.path.join(tempfile.mkdtemp(prefix="feat257_"), "template.db")
        engine = _engine(template)
        await _build_template(engine)
        await engine.dispose()
        _TEMPLATE["path"] = template
    shutil.copyfile(template, path)
    engine = _engine(path)
    return engine, sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def _build_template(engine):
    await build_schema(engine)
    async with engine.begin() as conn:
        await _extend(conn)


async def _add_column(conn, table, column):
    names = {r[1] for r in (await conn.execute(text(f"PRAGMA table_info({table})"))).fetchall()}
    if column.split()[0] not in names:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column}"))


async def _extend(conn):
    """The quest219 schema -> everything the publishing routes and the AI replies read."""
    await conn.execute(text("DROP TABLE Locations"))  # the full model instead of the ledger's short mirror
    await conn.run_sync(models.Base.metadata.create_all)
    for ddl in AI_DDL:  # factions, renown, battles: only those the harness above does not have
        await conn.execute(text(ddl.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)))
    for column in ("item_rarity TEXT", "item_type TEXT", "price INTEGER", "armor_subclass TEXT", "weapon_subclass TEXT",
                   "primary_damage_type TEXT"):
        await _add_column(conn, "items", column)
    for column in EXTRA_COLUMNS:
        await _add_column(conn, "characters", column)
    await conn.execute(text(
        "INSERT INTO Locations (id, name, type, description, recommended_level, quick_travel_marker, marker_type, "
        "sort_order, region_id) VALUES (:a, 'Застава', 'location', '', 1, 0, 'safe', 0, 501), "
        "(:b, 'Перекрёсток', 'location', '', 1, 0, 'safe', 0, 502)"), {"a": LOC_A, "b": LOC_B})
    await conn.execute(text("INSERT INTO LocationNeighbors (location_id, neighbor_id, energy_cost, is_auto_arrow) "
                            "VALUES (1, 2, 5, 0), (2, 1, 5, 0)"))
    await conn.execute(text("INSERT INTO npc_ai_settings (id, enabled, monthly_limit_usd, model) "
                            "VALUES (1, 1, 25.00, 'claude-haiku-5-5')"))


# ------------------------------------------------------------------------------------------------- the network

class Net:
    """Every outgoing HTTP call, recorded as (method, url, json). `inventory` = the status of the item grant (or an
    exception), `stamina` / `consume` — the move."""

    def __init__(self, inventory=200, consume=200, stamina=100, location=LOC_A):
        self.inventory, self.consume, self.stamina, self.location = inventory, consume, stamina, location
        self.calls = []

    def _answer(self, method, url, body):
        self.calls.append((method, url, body))
        status, data = 200, {}
        if "/inventory/internal/" in url:
            if isinstance(self.inventory, Exception):
                raise self.inventory
            status = self.inventory
        elif url.endswith("/consume_stamina"):
            status = self.consume
        elif "/attributes/internal/" in url:
            data = {"current_stamina": self.stamina}
        elif "/profile" in url or "/characters/" in url:
            data = {"current_location_id": self.location, "travel_cooldown_until": None, "location_name": "Брод"}
        resp = MagicMock(status_code=status)
        resp.json = MagicMock(return_value=data)
        return resp

    def client(self, *_a, **_kw):
        async def _get(url, **kw):
            return self._answer("GET", url, kw.get("params"))

        async def _post(url, **kw):
            return self._answer("POST", url, kw.get("json"))
        c = MagicMock()
        c.get, c.post, c.put = _get, _post, _post
        c.__aenter__ = AsyncMock(return_value=c)
        c.__aexit__ = AsyncMock(return_value=False)
        return c

    def items(self):
        return [b for m, u, b in self.calls if m == "POST" and "/inventory/internal/" in u]

    def urls(self, part):
        return [u for _m, u, _b in self.calls if part in u]


def patches(stack, db, net):
    """Own sessions -> the test database; pushes recorded; no network. Returns the recorders."""
    factory = db.info["sessionmaker"]
    spies = SimpleNamespace(transitions=AsyncMock(), failures=AsyncMock(), publish=AsyncMock(), refund=AsyncMock(),
                            move=AsyncMock(return_value=main.NO_LAW_ARRIVAL), cast=AsyncMock(return_value={}))
    for module in (main, quest_choices, npc_ai):
        stack.enter_context(patch.object(module, "async_session", factory))
    stack.enter_context(patch.object(httpx, "AsyncClient", net.client))
    stack.enter_context(patch.object(main.quest_notify, "notify_transitions", spies.transitions))
    stack.enter_context(patch.object(main.quest_notify, "notify_failures", spies.failures))
    stack.enter_context(patch.object(quest_choices, "publish_notification", spies.publish))
    stack.enter_context(patch.object(npc_ai, "publish_notification", spies.publish))
    stack.enter_context(patch.object(main, "_update_character_location", spies.move))
    stack.enter_context(patch.object(post_skills, "refund", spies.refund))
    stack.enter_context(patch.object(post_skills, "cast", spies.cast))
    stack.enter_context(patch.object(post_skills, "fetch_resolved_skills", AsyncMock(return_value=[{
        "skill_id": SKILL, "name": "Искра", "level": 1, "cooldown": 0, "cost_mana": 7, "cost_energy": 3}])))
    stack.enter_context(patch.object(main, "check_not_in_battle", AsyncMock()))
    stack.enter_context(patch.object(main, "check_not_gathering", AsyncMock()))
    stack.enter_context(patch.object(main, "_refuse_sea_zone_destination", AsyncMock()))
    stack.enter_context(patch.object(main.faction_read, "location_access", AsyncMock(return_value=None)))
    stack.enter_context(patch.object(main.crud, "archive_draft_on_post", AsyncMock()))
    stack.enter_context(patch.object(main.crud, "get_favorite_user_ids", AsyncMock(return_value=[])))
    stack.enter_context(patch.object(main.crud, "expire_gate_requests", AsyncMock()))
    stack.enter_context(patch.object(main, "_count_unique_locations", AsyncMock(return_value=0)))
    return spies


# ------------------------------------------------------------------------------------------------- publishing

def talk_gate(*npc_ids):
    return {"action_type": "npc_dialogue", "targets": list(npc_ids or (NPC,))}


async def key_of(db, option_text, npc_id=NPC):
    """The option key the server would give for this answer of the NPC's active tree."""
    tree = await quest_choices.load_active_tree(db, npc_id)
    for node in tree.values():
        for o in node.options:
            if o.text == option_text:
                return quest_choices.option_key(o.quest_effect, o.text)
    raise AssertionError(f"no option {option_text!r}")


async def choice_body(db, option_text, quest_id, npc_id=NPC):
    return {"npc_id": npc_id, "quest_id": quest_id, "option_key": await key_of(db, option_text, npc_id)}


REAL_EMIT = main._emit_quest_events  # some suites replace it in `main` with a no-op


async def publish(db, *, route="move", choice=None, gates=(), chars=1100, char=CHAR, uid=USER, loc=LOC_A, frm=None,
                  net=None, letter=None, skills=(), content=None, purposes=(), spies_out=None, chips=(), deliver=None,
                  extra=()):
    """A post through a real publishing route. `frm` = where the character stands for move_and_post (default: at
    `loc`). `chips` = quest objective ids of the post; their quest events run here, as the background task does BEFORE
    the AI one. `deliver` = progress ids of «Передать» chips (FEAT-259); `extra` = more context managers around the
    route. -> (response dict, [handle_post kwargs], net)."""
    net = net or Net()
    net.location = loc if frm is None else frm
    bg = BackgroundTasks()
    body = {"character_id": char, "content": content or "ж" * chars, "gates": list(gates), "quest_choice": choice,
            "open_letter_quest_id": letter, "npc_purposes": list(purposes),
            "skill_uses": [{"skill_id": s} for s in skills], "quest_objective_ids": list(chips)}
    if deliver is not None:
        body["deliver_progress_ids"] = list(deliver)
    with ExitStack() as stack:
        spies = patches(stack, db, net)
        if spies_out is not None:
            spies_out.append(spies)
        for manager in extra:
            stack.enter_context(manager)
        if route == "create":
            result = await main.create_new_post(schemas.PostCreate(location_id=loc, **body), bg, session=db,
                                                current_user=user(uid), authorization=None)
        else:
            result = await main.move_and_post(loc, schemas.MovementPostRequest(**body), bg, session=db,
                                              current_user=user(uid), authorization=None)
        for task in bg.tasks if chips else ():
            if task.func is main._emit_quest_events:
                await REAL_EMIT(*task.args, **task.kwargs)
    if chips:
        await db.commit()
    data = result if isinstance(result, dict) else schemas.PostResponse.from_orm(result).dict()
    ai = [t.kwargs for t in bg.tasks if t.func is npc_ai.handle_post]
    return data, ai, net


async def run_action(db, node_id, *, char=CHAR, uid=USER, npc_id=NPC, net=None):
    with ExitStack() as stack:
        patches(stack, db, net or Net())
        return await main.run_dialogue_action(npc_id, node_id, schemas.DialogueActionRequest(character_id=char),
                                              session=db, current_user=user(uid))


async def open_dialogue(db, *, char=CHAR, uid=USER, npc_id=NPC):
    with ExitStack() as stack:
        patches(stack, db, Net())
        return await main.get_npc_dialogue(npc_id, character_id=char, session=db, current_user=user(uid))


async def in_app(db, coro_fn, net=None):
    """Run `await coro_fn()` with the harness patches; -> (result, spies)."""
    with ExitStack() as stack:
        spies = patches(stack, db, net or Net())
        return await coro_fn(), spies


# ------------------------------------------------------------------------------------------------- the fork

async def fork_tree(db, qid, stages, *, sell_action=None, npc_id=NPC, extra_nodes=()):
    """Root: the two branches + «Прощай». `sell_action` = (type, data) of the answer node of «продать»."""
    frm = [stages["Развилка"]]
    sell = {"npc_text": ANSWER_SELL, "sort_order": 1, "options": [
        {"text": "Спросить о другом", "next_node_index": 0, "sort_order": 0}]}
    if sell_action:
        sell["action_type"], sell["action_data"] = sell_action
    return await create_tree(db, [
        {"npc_text": "Что скажешь об амулете?", "is_root": True, "sort_order": 0, "options": [
            {"text": RETURN, "sort_order": 0, "next_node_index": 2, "quest_effect": effect(qid, stages["Верность"], frm)},
            {"text": SELL, "sort_order": 1, "next_node_index": 1, "quest_effect": effect(qid, stages["Выгода"], frm)},
            {"text": BYE, "sort_order": 2}]},
        sell,
        {"npc_text": ANSWER_RETURN, "sort_order": 2, "options": []},
        *extra_nodes], npc_id=npc_id)


async def at_fork(db, *, sell_action=None, npc_id=NPC, tree=True, **quest_kw):
    """The amulet quest on its fork stage -> namespace(qid, cq, stages, tree_id, nodes, options)."""
    qid = await create_quest(db, amulet_stages(), amulet_objectives(), **quest_kw)
    stages, objectives = await staged_ids(db, qid)
    cq = await accept(db, qid)
    await batch(db, [kill(), kill()])
    tree_id, nodes, options = (None, [], {})
    if tree:
        tree_id, nodes, options = await fork_tree(db, qid, stages, sell_action=sell_action, npc_id=npc_id)
    return SimpleNamespace(qid=qid, cq=cq, stages=stages, objectives=objectives, tree_id=tree_id, nodes=nodes,
                           options=options)


async def row_of(db, post_id):
    return (await db.execute(text("SELECT * FROM post_quest_choices WHERE post_id = :p"),
                             {"p": post_id})).mappings().first()


async def count(db, table, where="1=1", **params):
    return int(await scalar(db, f"SELECT COUNT(*) FROM {table} WHERE {where}", **params))


async def open_gate(db, npc_id=NPC, char=CHAR, loc=LOC_A, post_id=None):
    db.add(models.ActionGate(character_id=char, location_id=loc, post_id=post_id, action_type="npc_dialogue",
                             target_ref=npc_id, status="open"))
    await db.commit()


async def execute(db, sql, **params):
    await db.execute(text(sql), params)
    await db.commit()


def words(value):
    return re.sub(r"\s+", " ", str(value))


async def resave_tree(db, tree_id, nodes):
    """An admin save of the tree. MySQL deletes the old options by the FK cascade; SQLite runs with FKs off and reuses
    ids, so the old options are removed here the way the cascade does."""
    await execute(db, "DELETE FROM dialogue_options WHERE node_id IN (SELECT id FROM dialogue_nodes WHERE tree_id = :t)",
                  t=tree_id)
    await crud.update_dialogue_tree(db, tree_id, tree_payload(nodes))
    db.expunge_all()


# ------------------------------------------------------------------------------------------------- the model client

def ai_env(monkeypatch, db):
    """The AI replies switched on for NPC (key, toggle), with a fake client. `st.use(*effects)` sets its answers."""
    from npc_ai_helpers import FakeClient
    st = SimpleNamespace(client=FakeClient(), spies=None)
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key-not-real")
    monkeypatch.setattr(npc_ai, "_npc_locks", {})
    monkeypatch.setattr(npc_ai, "_semaphore", None)
    monkeypatch.setattr(npc_ai, "get_client", lambda: st.client)
    monkeypatch.setattr(npc_capabilities, "probe_quartermaster", AsyncMock(return_value=None))
    monkeypatch.setattr(npc_ai_context, "fetch_law_summary", AsyncMock(return_value=None))
    monkeypatch.setattr(fame_read, "fame_tier", AsyncMock(return_value=SimpleNamespace(name="Безвестный")))

    def use(*effects):
        st.client = FakeClient(*effects)
        return st.client

    async def run(ai):
        """The background task of a published post."""
        [kwargs] = ai
        with ExitStack() as stack:
            st.spies = patches(stack, db, Net())
            await npc_ai.handle_post(**kwargs)
        await db.commit()
        return st.spies
    st.use, st.run = use, run
    return st


async def ai_on(db, *npc_ids):
    for npc_id in npc_ids or (NPC,):
        await execute(db, "UPDATE characters SET npc_ai_enabled = 1 WHERE id = :n", n=npc_id)


def prompts_of(client):
    """The user messages of the reply calls (the memory rewrite has a smaller token cap)."""
    return [c.kwargs["messages"][0]["content"] for c in client.calls
            if c.kwargs["max_tokens"] == npc_ai.NPC_AI_MAX_TOKENS]


async def npc_posts(db, npc_id=NPC):
    return [dict(r) for r in (await db.execute(text("SELECT * FROM posts WHERE character_id = :n ORDER BY id"),
                                               {"n": npc_id})).mappings().all()]


async def replies(db):
    return [dict(r) for r in (await db.execute(text("SELECT * FROM npc_ai_replies ORDER BY id"))).mappings().all()]


# ------------------------------------------------------------------------------- a decision on any quest219 database

async def ensure_post_schema(db):
    """Extend a live `quest219_sqlite` database in place, once, so a post can be published in it."""
    if db.info.get("feat257"):
        return
    await db.commit()
    event.listen(db.bind.sync_engine, "before_cursor_execute", _mysql_to_sqlite, retval=True)
    async with db.bind.begin() as conn:
        await _extend(conn)
    db.info["feat257"] = True


async def _quest_state(db):
    return [tuple(r) for r in (await db.execute(text(
        "SELECT cq.id, cq.current_stage_id, cq.ending_stage_id, (SELECT COUNT(*) FROM character_quest_stages s "
        "WHERE s.character_quest_id = cq.id) FROM character_quests cq ORDER BY cq.id"))).fetchall()]


async def decide(db, option_id, *, char=CHAR, uid=USER, npc_id=NPC, click=True, route="create", spies_out=None):
    """The decision of answer `option_id`, the way a player makes it: the click itself is refused and moves nothing
    (`click=False` skips that part), then a post with the chip applies it. HTTPException of the post is raised.
    -> the response of the publishing route; `spies_out` gets the recorders of `patches`."""
    from quest219_sqlite import user as _user
    await ensure_post_schema(db)
    node_id, option_text, raw = (await db.execute(text(
        "SELECT node_id, text, quest_effect FROM dialogue_options WHERE id = :o"), {"o": option_id})).first()
    quest_effect = json.loads(raw) if isinstance(raw, str) else raw
    if click:
        before = await _quest_state(db)
        with ExitStack() as stack:
            patches(stack, db, Net())
            with pytest.raises(HTTPException) as exc:
                await main.choose_dialogue_option(
                    npc_id, node_id, schemas.DialogueChooseRequest(option_id=option_id, character_id=char),
                    session=db, current_user=_user(uid))
        assert (exc.value.status_code, exc.value.detail) == (409, main.MSG_CHOICE_BY_POST)
        assert await _quest_state(db) == before
    choice = {"npc_id": npc_id, "quest_id": int(quest_effect["quest_id"]),
              "option_key": quest_choices.option_key(quest_effect, option_text)}
    data, _ai, _net = await publish(db, route=route, choice=choice, gates=[talk_gate(npc_id)], char=char, uid=uid,
                                    spies_out=spies_out)
    return data
