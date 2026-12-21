"""FEAT-246 test helpers: a SQLite database file shaped like the tables the AI-replies code touches, and a fake
Anthropic client. NO test may ever reach the real API: the pipeline tests patch ``npc_ai.get_client`` with
:class:`FakeClient` and ``npc_ai.async_session`` with the factory built here (conftest additionally clears
``ANTHROPIC_API_KEY`` and makes ``npc_ai.get_client`` raise for every test).

Mirrors (column names checked against the real models — character-service ``characters``, ``factions``,
``faction_members``, ``faction_ranks``, ``character_renown``, ``renown_tiers``; locations-service ``quests``,
``character_quests``, ``quest_stages``) carry only the columns the code reads. The FEAT-246 tables themselves are
created from ``models`` (``test_migration_084_matches_models`` keeps them equal to migration 084).

MySQL-only SQL used by the feature (``INSERT … ON DUPLICATE KEY UPDATE … VALUES(col)`` and ``NOW()``) is
translated to the SQLite upsert on the fly, so the REAL statements of ``npc_ai_state.add_spend``,
``npc_ai._upsert_memory`` and the admin memory PUT run unchanged.
"""

import re
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import BigInteger, create_engine, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

import models


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


USER, USER2, ADMIN_ID = 5, 6, 1
LOC_A, LOC_B = 1, 2
CHAR, MINOR, STRANGER_CHAR = 100, 101, 102
NPC, NPC_OFF, NPC_FAR, NPC_DEAD, BANDIT, NPC_YOUNG, BANKER = 9, 10, 11, 12, 13, 14, 15
SECRET_BACKGROUND = "ТАЙНОЕ-ПРОШЛОЕ-ГРЕТХЕН"

DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', avatar TEXT, user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, sex TEXT, age INTEGER, biography TEXT, personality TEXT, appearance TEXT, "
    "background TEXT, current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0, npc_role TEXT, "
    "npc_status TEXT NOT NULL DEFAULT 'alive', unconscious_until TIMESTAMP, "
    "npc_ai_enabled INTEGER NOT NULL DEFAULT 0, npc_romance TEXT)",
    "CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, current_health INTEGER, "
    "max_health INTEGER)",
    "CREATE TABLE battles (id INTEGER PRIMARY KEY, status TEXT)",
    "CREATE TABLE battle_participants (battle_id INTEGER, character_id INTEGER, dropped_out_at TIMESTAMP)",
    "CREATE TABLE factions (id INTEGER PRIMARY KEY, name TEXT NOT NULL, is_secret INTEGER NOT NULL DEFAULT 0, "
    "is_active INTEGER NOT NULL DEFAULT 1)",
    "CREATE TABLE faction_ranks (id INTEGER PRIMARY KEY, faction_id INTEGER NOT NULL, name TEXT NOT NULL, "
    "sort_order INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE faction_members (id INTEGER PRIMARY KEY, character_id INTEGER NOT NULL, "
    "faction_id INTEGER NOT NULL, status TEXT NOT NULL, rank_id INTEGER)",
    "CREATE TABLE character_renown (character_id INTEGER PRIMARY KEY, fame INTEGER NOT NULL DEFAULT 0, "
    "infamy INTEGER NOT NULL DEFAULT 0, updated_at TIMESTAMP)",
    "CREATE TABLE renown_tiers (scale TEXT NOT NULL, code TEXT NOT NULL, sort_order INTEGER NOT NULL, "
    "name TEXT NOT NULL, min_value INTEGER NOT NULL, PRIMARY KEY (scale, code))",
    "CREATE TABLE quests (id INTEGER PRIMARY KEY, npc_id INTEGER, title TEXT, description TEXT, npc_secrets TEXT)",
    "CREATE TABLE quest_stages (id INTEGER PRIMARY KEY, quest_id INTEGER, title TEXT, description TEXT)",
    "CREATE TABLE character_quests (id INTEGER PRIMARY KEY, character_id INTEGER, quest_id INTEGER, "
    "status TEXT, current_stage_id INTEGER, completed_at TIMESTAMP)",
    "CREATE TABLE quest_objectives (id INTEGER PRIMARY KEY, quest_id INTEGER, description TEXT, "
    "objective_type TEXT, target_count INTEGER NOT NULL DEFAULT 1, sort_order INTEGER NOT NULL DEFAULT 0, "
    "stage_id INTEGER)",
    "CREATE TABLE character_quest_progress (id INTEGER PRIMARY KEY, character_quest_id INTEGER, "
    "objective_id INTEGER, current_count INTEGER NOT NULL DEFAULT 0, is_completed INTEGER NOT NULL DEFAULT 0)",
)
MODELS = (models.Location, models.LocationNeighbor, models.Post, models.ActionGate, models.PostQuestObjective,
          models.CharacterPostCounter, models.PostSkillUse, models.QuestLetterSent, models.PostNpcPurpose, models.NpcAiReply,
          models.NpcAiMemory, models.NpcAiSettings, models.NpcAiSpend)

# (id, name, user_id, location, is_npc, role, sex, age, ai, romance, status)
CHARACTERS = (
    (CHAR, "Ашари", USER, LOC_A, 0, None, "female", 25, 0, None, "alive"),
    (MINOR, "Юнец", USER2, LOC_A, 0, None, "male", 16, 0, None, "alive"),
    (STRANGER_CHAR, "Чужак", USER2, LOC_A, 0, None, "male", 30, 0, None, "alive"),
    (NPC, "Гретхен", None, LOC_A, 1, "merchant", "female", 30, 1, "open", "alive"),
    (NPC_OFF, "Ульрих", None, LOC_A, 1, "guard", "male", 40, 0, None, "alive"),
    (NPC_FAR, "Дальний", None, LOC_B, 1, "sage", "male", 60, 1, None, "alive"),
    (NPC_DEAD, "Павший", None, LOC_A, 1, "hunter", "male", 35, 1, None, "dead"),
    (BANDIT, "Шрам", None, LOC_A, 1, "bandit", "male", 33, 1, None, "alive"),
    (NPC_YOUNG, "Лиса", None, LOC_A, 1, "bard", "female", 15, 1, "open", "alive"),
    (BANKER, "Меняла", None, LOC_A, 1, "banker", "male", 50, 1, None, "alive"),
)


def _mysql_to_sqlite(conn, cursor, statement, parameters, context, executemany):
    """``INSERT … ON DUPLICATE KEY UPDATE a = VALUES(a)`` → ``INSERT … ON CONFLICT(<unique>) DO UPDATE SET
    a = excluded.a`` (the unique key is the one MySQL would hit for that table)."""
    if "ON DUPLICATE KEY UPDATE" in statement:
        table = re.search(r"INSERT INTO (\w+)", statement).group(1)
        target = {"npc_ai_spend": "month", "npc_ai_memories": "character_id, npc_id"}[table]
        statement = statement.replace("ON DUPLICATE KEY UPDATE", f"ON CONFLICT({target}) DO UPDATE SET")
        statement = re.sub(r"VALUES\((\w+)\)", r"excluded.\1", statement)
    return statement, parameters


def _now_sql():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def build_db(path, *, settings_row=True) -> str:
    """Create + seed the database file synchronously (usable from sync and async tests)."""
    engine = create_engine(f"sqlite:///{path}", poolclass=NullPool)
    with engine.begin() as conn:
        for m in MODELS:
            m.__table__.create(bind=conn)
        for ddl in DDL:
            conn.execute(text(ddl))
        for cid, name, uid, loc, npc, role, sex, age, ai, romance, status in CHARACTERS:
            conn.execute(text(
                "INSERT INTO characters (id, name, avatar, user_id, current_location_id, is_npc, npc_role, sex, age, "
                "biography, personality, appearance, background, npc_ai_enabled, npc_romance, npc_status) VALUES "
                "(:i, :n, :a, :u, :l, :npc, :r, :s, :age, :bio, :pers, :app, :bg, :ai, :rom, :st)"),
                {"i": cid, "n": name, "a": f"{cid}.webp", "u": uid, "l": loc, "npc": npc, "r": role, "s": sex,
                 "age": age, "bio": f"<p>Биография {name}</p>", "pers": f"Характер {name}",
                 "app": f"Внешность {name}", "bg": SECRET_BACKGROUND if cid == NPC else f"Прошлое {name}",
                 "ai": ai, "rom": romance, "st": status})
            conn.execute(text("INSERT INTO character_attributes VALUES (:i, 80, 100)"), {"i": cid})
        conn.execute(text(
            "INSERT INTO Locations (id, name, type, description, recommended_level, quick_travel_marker, "
            "marker_type, sort_order) VALUES (1, 'Река', 'location', '<p>Тихая река у мельницы</p>', 1, 0, 'safe', 0), "
            "(2, 'Брод', 'location', 'Каменистый брод', 1, 0, 'safe', 0)"))
        conn.execute(text(
            "INSERT INTO LocationNeighbors (location_id, neighbor_id, energy_cost, is_auto_arrow) "
            "VALUES (1, 2, 0, 0), (2, 1, 0, 0)"))
        if settings_row:
            conn.execute(text("INSERT INTO npc_ai_settings (id, enabled, monthly_limit_usd, model) "
                              "VALUES (1, 1, 25.00, 'claude-haiku-5-5')"))
    engine.dispose()
    return str(path)


def session_factory(path):
    """Async session factory on the file (the MySQL→SQLite upsert translation and ``NOW()`` registered)."""
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _fns(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, _now_sql)

    event.listen(engine.sync_engine, "before_cursor_execute", _mysql_to_sqlite, retval=True)
    factory = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    factory.engine = engine
    return factory


async def scalar(factory, sql, params=None):
    async with factory() as s:
        return (await s.execute(text(sql), params or {})).scalar()


async def rows(factory, sql, params=None):
    async with factory() as s:
        return [dict(r) for r in (await s.execute(text(sql), params or {})).mappings().all()]


async def execute(factory, sql, params=None):
    async with factory() as s:
        await s.execute(text(sql), params or {})
        await s.commit()


async def add_post(factory, character_id=CHAR, location_id=LOC_A, content="<p>Пост</p>") -> int:
    async with factory() as s:
        post = models.Post(character_id=character_id, location_id=location_id, content=content,
                           post_type="regular")
        s.add(post)
        await s.commit()
        return int(post.id)


# ------------------------------------------------------------------------------------------------ fake LLM

def resp(text_="", stop="end_turn", i=1000, o=200, cr=0, cw=0):
    """A ``messages.create`` result shaped like the SDK's (only the fields the pipeline reads)."""
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text_)], stop_reason=stop,
        usage=SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=cr,
                              cache_creation_input_tokens=cw))


class FakeClient:
    """``get_client()`` stand-in: ``messages.create`` is an AsyncMock with a side-effect sequence."""

    def __init__(self, *effects):
        self.messages = SimpleNamespace(create=AsyncMock(side_effect=list(effects)))

    @property
    def calls(self):
        return self.messages.create.await_args_list


GOOD_REPLY = ("Гретхен отложила пучок полыни и подняла глаза на гостя.\n"
              "Что ж, скиталец, травы нынче в цене, а волки у реки совсем обнаглели. "
              "Возьмёшься прогнать их — отплачу честно.")
GOOD_MEMORY = ("Скиталец Ашари заходил ко мне за травами. Я предложила прогнать волков у реки. "
               "Отношусь к нему пока ровно.")
