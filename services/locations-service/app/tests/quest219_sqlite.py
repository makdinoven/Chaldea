"""FEAT-219 QA (task #9) — shared real-aiosqlite fixture and helpers for the quest stage-A tests
(requirements, admin chains / options, NPC turn-in, reward choice, history).

Everything runs the real `crud` / route functions on a file-backed SQLite with the quest tables, the
cross-service tables they read (characters, items, inventory, Locations / Regions, dungeons, professions,
mob_templates) and the FEAT-181 ledger tables (real gold postings). Only the network (inventory-service:
XP multiplier, item take / add) and the after-commit side calls (stats, fame, faction, reputation HTTP) are
patched — see `turn_in`.
"""

import asyncio
import os
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import econ_contract_cases  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import schemas  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


CHAR, USER, OTHER_CHAR, OTHER_USER = 100, 5, 101, 6
NPC, NPC_B, NPC_DEAD, NPC_UNPLACED = 9, 10, 11, 12
LOC_A, LOC_B, REGION_A, REGION_B = 1, 2, 501, 502
HERB, SWORD, RING = 31, 32, 33
MOB, DUNGEON, PROFESSION = 4, 3, 2
START_XP = 1000

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, currency_balance BIGINT NOT NULL DEFAULT 0, "
    "current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0, npc_status TEXT NOT NULL DEFAULT 'alive', "
    "jailed_until DATETIME, avatar TEXT, sex TEXT DEFAULT 'genderless')",  # FEAT-221: `jailed`, avatars; FEAT-249: sex
    "CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, "
    "passive_experience INTEGER NOT NULL DEFAULT 0, active_experience INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE character_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, "
    "item_id INTEGER, quantity INTEGER)",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, image TEXT, read_pages TEXT, description TEXT)",
    "CREATE TABLE mob_templates (id INTEGER PRIMARY KEY)",
    "CREATE TABLE dungeons (id INTEGER PRIMARY KEY)",
    "CREATE TABLE professions (id INTEGER PRIMARY KEY)",
    # FEAT-221: party-service tables read by party_read (party quests)
    "CREATE TABLE parties (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '', "
    "leader_character_id INTEGER NOT NULL, created_at DATETIME)",
    "CREATE TABLE party_members (id INTEGER PRIMARY KEY AUTOINCREMENT, party_id INTEGER NOT NULL, "
    "character_id INTEGER NOT NULL, user_id INTEGER NOT NULL DEFAULT 0, is_leader INTEGER NOT NULL DEFAULT 0, "
    "status VARCHAR(10) NOT NULL DEFAULT 'invited', joined_at DATETIME)",
)
_MODELS = (models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest, models.CharacterQuestProgress,
           models.QuestRewardGrant, models.QuestEventReceipt, models.QuestPrerequisite, models.QuestRewardOption,
           # FEAT-220: stages / stage path; dialogue options are scanned for quest references
           models.QuestStage, models.CharacterQuestStage, models.DialogueTree, models.DialogueNode, models.DialogueOption,
           models.PostQuestChoice,  # FEAT-257: read by every dialogue
           # FEAT-221: party runs
           models.QuestPartyRun,
           # FEAT-223: item links, per-character discoveries, the note-take ledger
           models.QuestSourceItem, models.CharacterQuestDiscovery, models.QuestItemTake,
           # FEAT-224: GM assignments (offers + audit)
           models.QuestAssignment,
           # FEAT-249: quest leads + the notebook's read mark
           models.QuestLead, models.QuestLeadRead,
           # FEAT-249 stage 3: after-quest hints, letters
           models.QuestAfterLead, models.QuestLetterSent)


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


def _now_hook(engine):
    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))


async def build_schema(engine):
    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        for ddl in econ_contract_cases.SQLITE_DDL:  # ledger + world hierarchy (`characters` above wins)
            await conn.execute(text(ddl))
        await conn.execute(text("INSERT INTO Countries VALUES (1, 'Империя')"))
        await conn.execute(text("INSERT INTO Regions VALUES (:a, 'Долина', 1), (:b, 'Предгорья', 1)"),
                           {"a": REGION_A, "b": REGION_B})
        await conn.execute(text("INSERT INTO Locations (id, name, region_id) VALUES "
                                "(:la, 'Застава', :ra), (:lb, 'Перекрёсток', :rb)"),
                           {"la": LOC_A, "lb": LOC_B, "ra": REGION_A, "rb": REGION_B})
        await conn.execute(text(
            "INSERT INTO characters (id, name, user_id, level, current_location_id) VALUES "
            "(:c, 'Ашари', :u, 10, :la), (:oc, 'Чужой', :ou, 10, :la)"),
            {"c": CHAR, "u": USER, "oc": OTHER_CHAR, "ou": OTHER_USER, "la": LOC_A})
        await conn.execute(text(
            "INSERT INTO characters (id, name, is_npc, current_location_id, npc_status) VALUES "
            "(:a, 'Наставник', 1, :la, 'alive'), (:b, 'Хранитель тропы', 1, :lb, 'alive'), "
            "(:d, 'Павший страж', 1, :la, 'dead'), (:u, 'Бродяга', 1, NULL, 'alive')"),
            {"a": NPC, "b": NPC_B, "d": NPC_DEAD, "u": NPC_UNPLACED, "la": LOC_A, "lb": LOC_B})
        for cid in (CHAR, OTHER_CHAR):
            await conn.execute(text("INSERT INTO character_attributes VALUES (:c, :xp, 0)"), {"c": cid, "xp": START_XP})
        await conn.execute(text("INSERT INTO items (id, name, image) VALUES (31, 'Трава', 'herb.png'), (32, 'Меч', NULL), "
                                "(33, 'Кольцо', 'ring.png')"))
        await conn.execute(text("INSERT INTO mob_templates VALUES (4)"))
        await conn.execute(text("INSERT INTO dungeons VALUES (3)"))
        await conn.execute(text("INSERT INTO professions VALUES (2)"))


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'q219qa.db'}", poolclass=NullPool)
    _now_hook(engine)
    await build_schema(engine)
    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        s.info["sessionmaker"] = Session  # a second, independent session for the concurrency tests
        yield s
    await engine.dispose()


# ------------------------------------------------------------------------------------------------- seeding

async def quest(db, qid, objectives=(), *, npc_id=NPC, active=True, char=CHAR, title=None, **cols):
    """A quest; objectives = [(oid, type, target, count, done)]; an active row of `char` when `active`."""
    data = dict(min_level=1, reward_currency=0, reward_exp=0, quest_type="standard", is_active=True,
                turn_in_mode="journal")
    data.update(cols)
    db.add(models.Quest(id=qid, npc_id=npc_id, title=title or f"Квест {qid}", description="", **data))
    for i, (oid, otype, target, count, *rest) in enumerate(objectives):
        db.add(models.QuestObjective(id=oid, quest_id=qid, description=f"Цель {oid}", objective_type=otype,
                                     target_id=target, target_count=count, sort_order=i))
    if active:
        db.add(models.CharacterQuest(id=qid, character_id=char, quest_id=qid, status="active"))
        for oid, _t, _g, count, *rest in objectives:
            done = bool(rest[0]) if rest else True
            db.add(models.CharacterQuestProgress(character_quest_id=qid, objective_id=oid,
                                                 current_count=count if done else 0, is_completed=done))
    await db.commit()


async def option(db, oid, qid, *, title=None, currency=0, exp=0, items=None, sort=0):
    db.add(models.QuestRewardOption(id=oid, quest_id=qid, title=title, reward_currency=currency, reward_exp=exp,
                                    reward_items=items, sort_order=sort))
    await db.commit()


async def prereq(db, qid, *required):
    for r in required:
        db.add(models.QuestPrerequisite(quest_id=qid, required_quest_id=r))
    await db.commit()


async def completed(db, cq_id, qid, *, char=CHAR, completed_at="2026-12-01 10:00:00", snapshot=None):
    await db.execute(text(
        "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, completed_at, "
        "reward_snapshot) VALUES (:id, :c, :q, 'completed', '2026-11-30 10:00:00', :at, :s)"),
        {"id": cq_id, "c": char, "q": qid, "at": completed_at, "s": snapshot})
    await db.commit()


async def bag(db, item_id, qty, char=CHAR):
    await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, :i, :q)"),
                     {"c": char, "i": item_id, "q": qty})
    await db.commit()


async def scalar(db, sql, **params):
    return (await db.execute(text(sql), params)).scalar()


async def status(db, cq_id):
    return await scalar(db, "SELECT status FROM character_quests WHERE id = :i", i=cq_id)


async def gold(db, char=CHAR):
    return int(await scalar(db, "SELECT currency_balance FROM characters WHERE id = :c", c=char))


async def xp(db, char=CHAR):
    return int(await scalar(db, "SELECT passive_experience FROM character_attributes WHERE character_id = :c",
                            c=char))


def user(uid=USER, role="user", permissions=()):
    return SimpleNamespace(id=uid, role=role, permissions=list(permissions))


# ------------------------------------------------------------------------------------------- the network

class Network:
    """inventory-service stand-in: XP multiplier GET, item take / add POSTs (all recorded)."""

    def __init__(self, multiplier=1.0, add_status=200):
        self.multiplier, self.add_status = multiplier, add_status
        self.calls = []

    async def get(self, url, params=None, headers=None):
        self.calls.append(("GET", url, params))
        resp = MagicMock(status_code=200)
        resp.raise_for_status = MagicMock()
        resp.json = MagicMock(return_value={"multiplier": self.multiplier})
        return resp

    async def post(self, url, json=None, headers=None):
        self.calls.append(("POST", url, json))
        resp = MagicMock(status_code=self.add_status if "/inventory/internal/characters/" in url else 200)
        resp.json = MagicMock(return_value={})
        return resp

    def factory(self):
        client = MagicMock()
        client.get, client.post = self.get, self.post
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)
        return MagicMock(return_value=cm)

    def takes(self):
        return [body for m, url, body in self.calls if m == "POST" and url.endswith("/items/take")]

    def adds(self):
        return [body for m, url, body in self.calls if m == "POST" and url.endswith("/items")]


def route_patches(net, gate=True):
    factory = net.factory()
    gate_mock = gate if isinstance(gate, AsyncMock) else AsyncMock(return_value=gate)
    return [
        patch.object(main.httpx, "AsyncClient", factory),
        patch.object(crud.httpx, "AsyncClient", factory),
        patch.object(crud, "check_action_gate", gate_mock),
        patch.object(main, "_track_cumulative_stats", AsyncMock(return_value=None)),
        patch.object(main, "_auto_progress_quest", AsyncMock(return_value=None)),
        patch.object(main, "_apply_quest_fame", AsyncMock(return_value=True)),
        patch.object(main, "_apply_quest_faction", AsyncMock(return_value=True)),
        patch.object(main.faction_read, "in_any_faction", AsyncMock(return_value=False)),
    ]


async def turn_in(db, qid, *, npc_id=None, option_id=None, char=CHAR, uid=USER, net=None, gate=True):
    net = net or Network()
    patches = route_patches(net, gate)
    for p in patches:
        p.start()
    try:
        return await main.complete_quest(
            quest_id=qid,
            body=schemas.QuestCompleteRequest(character_id=char, npc_id=npc_id, reward_option_id=option_id),
            request=MagicMock(), session=db, current_user=user(uid))
    finally:
        for p in reversed(patches):
            p.stop()
