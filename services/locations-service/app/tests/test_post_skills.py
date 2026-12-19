"""FEAT-238 — the «Навык» gate: skills used in RP posts.

Covers, on a real aiosqlite session (only skills-service / character-attributes HTTP is patched):
* pure helpers: peaceful-row detection (attribute_key / alias / effect name, negative, enemy side, buffs),
  heal amount ``magnitude × duration`` (half-up), targeting, cooldown math (cd 0 / 2, boundaries), plural;
* the post counter: create / move bump it in the post's commit, auto-posts (``crud.create_post`` defaults —
  gathering start / quick move / NPC posts) do not; a cast failure bumps nothing;
* plan errors with exact Russian texts: duplicate, not owned, cooldown, no peaceful rows, self-only, another
  location, NPC target, same account (403), in battle, unconscious; foreign character (ownership 403);
* the budget (+300 × skills), stage-1b ``reserved_chars``; cast 400 → no post / no counter bump; cast network
  error → 503; post-commit failure → ``/recover`` refund;
* ``skill_marks`` in the create response and the feed batch; the options endpoint (auth + flags);
* edit ignores skills; schema limits; migration 080 shape; ``account_links``.
"""

import asyncio
import importlib.util
import inspect
import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import pytest_asyncio
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import account_links  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import post_skills  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead  # noqa: E402


@compiles(BigInteger, "sqlite")
def _bigint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


@compiles(MEDIUMTEXT, "sqlite")
def _mediumtext(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "TEXT"


@compiles(TINYINT, "sqlite")
def _tinyint(type_, compiler, **kw):  # pragma: no cover - DDL hook
    return "INTEGER"


CHAR, ALT, FRIEND, FAR_FRIEND, BUSY, KO, ZERO_HP, NPC, ORPHAN = 100, 101, 200, 201, 202, 203, 204, 9, 205
USER, USER2 = 5, 6
LOC_A, LOC_B = 1, 2
HEAL, BOLT, SELFIE, RAGE, PLAIN = 31, 12, 40, 50, 60
TEXT_600 = "ж" * 600

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', avatar TEXT, user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0, "
    "npc_role TEXT, npc_status TEXT NOT NULL DEFAULT 'alive', unconscious_until TIMESTAMP)",
    "CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, current_health INTEGER, "
    "max_health INTEGER)",
    "CREATE TABLE battles (id INTEGER PRIMARY KEY, status TEXT)",
    "CREATE TABLE battle_participants (battle_id INTEGER, character_id INTEGER, dropped_out_at TIMESTAMP)",
)
_MODELS = (models.Location, models.LocationNeighbor, models.Post, models.ActionGate, models.PostQuestObjective,
           models.CharacterPostCounter, models.PostSkillUse)


def _skill(sid, name, cost_mana=0, cost_energy=0, cooldown=0, effects=None, level=1, perks=None):
    return {"skill_id": sid, "name": name, "skill_image": f"{sid}.png", "skill_type": "support", "level": level,
            "selected_perk_ids": [], "perk_names": perks or [], "cost_mana": cost_mana,
            "cost_energy": cost_energy, "cooldown": cooldown, "effects": effects or []}


def _eff(name="StatModifier", side="ally", magnitude=15.0, duration=3, key="hp"):
    return {"id": 1, "effect_name": name, "target_side": side, "magnitude": magnitude, "duration": duration,
            "chance": 100, "attribute_key": key}


OWNED = [
    _skill(HEAL, "Исцеляющий свет", cost_mana=30, cooldown=2, perks=["Тёплый свет"],
           effects=[_eff(side="ally", magnitude=15, duration=3), _eff(side="self", key="mana", magnitude=5,
                                                                        duration=1)]),
    _skill(BOLT, "Молния", cost_mana=10, cost_energy=5, cooldown=0,
           effects=[_eff(side="enemy", magnitude=20, key="hp")]),
    _skill(SELFIE, "Медитация", cost_energy=4, cooldown=1, effects=[_eff(side="self", key="energy", magnitude=7)]),
    _skill(RAGE, "Ярость", cost_energy=10, cooldown=3),
    _skill(PLAIN, "Прыжок"),
]


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'psu.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    future = (datetime.utcnow() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        chars = [
            (CHAR, "Ашари", USER, LOC_A, 0, None), (ALT, "Твин", USER, LOC_A, 0, None),
            (FRIEND, "Ариэль", USER2, LOC_A, 0, None), (FAR_FRIEND, "Далёкий", USER2, LOC_B, 0, None),
            (BUSY, "Боец", 8, LOC_A, 0, None), (KO, "Нокаут", 9, LOC_A, 0, future),
            (ZERO_HP, "Раненый", 10, LOC_A, 0, None), (NPC, "Наставник", None, LOC_A, 1, None),
            (ORPHAN, "Без хозяина", None, LOC_A, 0, None),
        ]
        for cid, name, uid, loc, npc, ko in chars:
            await conn.execute(text(
                "INSERT INTO characters (id, name, avatar, user_id, current_location_id, is_npc, unconscious_until) "
                "VALUES (:i, :n, :a, :u, :l, :npc, :ko)"),
                {"i": cid, "n": name, "a": f"{cid}.webp", "u": uid, "l": loc, "npc": npc, "ko": ko})
            await conn.execute(text("INSERT INTO character_attributes VALUES (:i, :h, 100)"),
                               {"i": cid, "h": 0 if cid == ZERO_HP else 80})
        await conn.execute(text("INSERT INTO battles VALUES (1, 'in_progress')"))
        await conn.execute(text("INSERT INTO battle_participants VALUES (1, :c, NULL)"), {"c": BUSY})
        await conn.execute(text(
            "INSERT INTO Locations (id, name, type, description, recommended_level, quick_travel_marker, "
            "marker_type, sort_order) VALUES (1, 'Река', 'location', '', 1, 0, 'safe', 0), "
            "(2, 'Брод', 'location', '', 1, 0, 'safe', 0)"))
        await conn.execute(text(
            "INSERT INTO LocationNeighbors (location_id, neighbor_id, energy_cost, is_auto_arrow) "
            "VALUES (1, 2, 0, 0), (2, 1, 0, 0)"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


def _cast_ok(mana_before=100, energy_before=50):
    async def _cast(character_id, cost_mana, cost_energy, restores):
        _cast.calls.append({"caster": character_id, "mana": cost_mana, "energy": cost_energy,
                            "restores": restores})
        applied = []
        for r in restores:
            amount = r["amount"]
            if r["resource"] == "hp":
                amount = min(amount, 20)  # target at 80/100 → capped
            applied.append({"character_id": r["character_id"], "resource": r["resource"],
                            "requested": r["amount"], "applied": amount})
        return {"caster": {"mana_before": mana_before, "mana_after": mana_before - cost_mana,
                           "energy_before": energy_before, "energy_after": energy_before - cost_energy},
                "applied": applied}
    _cast.calls = []
    return _cast


@pytest.fixture()
def remote(monkeypatch):
    state = SimpleNamespace(owned=list(OWNED), cast=_cast_ok(), refund=AsyncMock(return_value=True))

    async def _fetch(character_id):
        return state.owned

    async def _cast(*a):
        return await state.cast(*a)

    monkeypatch.setattr(post_skills, "fetch_resolved_skills", _fetch)
    monkeypatch.setattr(post_skills, "cast", _cast)
    monkeypatch.setattr(post_skills, "refund", state.refund)
    return state


def _uses(*pairs):
    return [{"skill_id": s, "target_character_id": t} for s, t in pairs]


async def _create_post(db, uses=None, content=TEXT_600, character_id=CHAR, location_id=LOC_A, gates=None,
                       quest_ids=None):
    body = {"character_id": character_id, "location_id": location_id, "content": content,
            "gates": gates or [], "skill_uses": uses or []}
    if quest_ids is not None:
        body["quest_objective_ids"] = quest_ids
    bg = BackgroundTasks()
    user = SimpleNamespace(id=USER, role="user")
    with patch("main.check_not_locked_for_post", new_callable=AsyncMock), \
         patch("main.check_not_in_battle", new_callable=AsyncMock), \
         patch("main.check_not_gathering", new_callable=AsyncMock):
        result = await main.create_new_post(schemas.PostCreate(**body), bg, session=db, current_user=user)
    return result, bg


async def _move(db, uses=None, content=TEXT_600, dest=LOC_B):
    bg = BackgroundTasks()
    user = SimpleNamespace(id=USER, role="user")
    profile = MagicMock(status_code=200)
    profile.json.return_value = {"current_location_id": LOC_A, "travel_cooldown_until": None}
    ok = MagicMock(status_code=200)
    ok.json.return_value = {"current_stamina": 100}
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.__aexit__.return_value = False
    client.get.return_value = ok
    client.post.return_value = ok
    body = schemas.MovementPostRequest(character_id=CHAR, content=content, skill_uses=uses or [])
    with patch("main.check_not_locked_for_post", new=AsyncMock(return_value=main.POST_FREE)), \
         patch("main.check_not_in_battle", new_callable=AsyncMock), \
         patch("main.check_not_gathering", new_callable=AsyncMock), \
         patch("main._get_character_profile", new=AsyncMock(return_value=profile)), \
         patch("main._refuse_sea_zone_destination", new_callable=AsyncMock), \
         patch("main.faction_read.location_access", new=AsyncMock(return_value=None)), \
         patch("main.httpx.AsyncClient", return_value=client), \
         patch("main._update_character_location", new=AsyncMock(return_value=main.NO_LAW_ARRIVAL)), \
         patch("main.crud.archive_draft_on_post", new_callable=AsyncMock), \
         patch("main.crud.get_favorite_user_ids", new=AsyncMock(return_value=[])), \
         patch("main.crud.expire_action_gates", new_callable=AsyncMock), \
         patch("main.crud.expire_gate_requests", new_callable=AsyncMock), \
         patch("main._count_unique_locations", new=AsyncMock(return_value=0)):
        result = await main.move_and_post(dest, body, bg, session=db, current_user=user)
    return result, bg


async def _seq(db, cid=CHAR):
    return await post_skills.read_post_seq(db, cid)


async def _count(db, table):
    return int((await db.execute(text(f"SELECT COUNT(*) FROM {table}"))).scalar())


async def _expect(coro, status, detail=None):
    with pytest.raises(HTTPException) as e:
        await coro
    assert e.value.status_code == status, e.value.detail
    if detail is not None:
        assert e.value.detail == detail
    return e.value


# ------------------------------------------------------------------------------------------------ pure

class TestPure:

    def test_peaceful_rows_detection(self):
        effects = [
            _eff(side="ally", key="hp", magnitude=15, duration=3),        # → target hp 45
            _eff(side="all_allies", key="hp", magnitude=5, duration=1),   # → target hp +5 = 50
            _eff(side="self", key="mana", magnitude=10, duration=1),      # → self mana 10
            {"effect_name": "Stamina", "target_side": "self", "magnitude": 2.5, "duration": 1},  # name → stamina 3
            _eff(side="enemy", key="hp", magnitude=20),                   # enemy → RP only
            _eff(side="ally", key="hp", magnitude=-5),                    # negative → RP only
            _eff(side="ally", key="strength", magnitude=5),               # buff → RP only
            {"effect_name": "buff:fire", "target_side": "self", "magnitude": 10, "duration": 2},
        ]
        assert post_skills.peaceful_rows(effects) == {
            "self": [{"resource": "mana", "amount": 10}, {"resource": "stamina", "amount": 3}],
            "target": [{"resource": "hp", "amount": 50}],
        }

    @pytest.mark.parametrize("magnitude, duration, amount", [
        (15, 3, 45), (2.5, 1, 3), (2.4, 1, 2), (0.5, 3, 2), (10, 0, 10), (10, None, 10), (7, 1, 7)])
    def test_heal_amount(self, magnitude, duration, amount):
        assert post_skills.heal_amount(magnitude, duration) == amount

    def test_targeting(self):
        assert post_skills.targeting_of(post_skills.peaceful_rows(OWNED[0]["effects"])) == "any"
        assert post_skills.targeting_of(post_skills.peaceful_rows(OWNED[2]["effects"])) == "self"
        assert post_skills.targeting_of(post_skills.peaceful_rows(OWNED[1]["effects"])) == "none"

    @pytest.mark.parametrize("last, cd, current, left", [
        (10, 2, 10, 2), (10, 2, 11, 1), (10, 2, 12, 0), (10, 2, 20, 0), (10, 0, 10, 0), (5, 1, 5, 1),
        (5, 1, 6, 0)])
    def test_cooldown_math(self, last, cd, current, left):
        assert post_skills.cooldown_remaining(last, cd, current) == left

    @pytest.mark.parametrize("n, text_", [(1, "ещё 1 пост"), (2, "ещё 2 поста"), (5, "ещё 5 постов"),
                                          (11, "ещё 11 постов"), (21, "ещё 21 пост"), (22, "ещё 22 поста")])
    def test_plural(self, n, text_):
        assert post_skills.cooldown_left_text(n) == text_

    def test_budget(self):
        main._validate_intent_post(600, [], 0, 2)
        with pytest.raises(HTTPException) as e:
            main._validate_intent_post(599, [], 0, 2)
        assert e.value.detail == "Для выбранных действий нужно минимум 600 символов (сейчас: 599)"
        with pytest.raises(HTTPException) as e:   # gates + skill + a quest chip add up
            main._validate_intent_post(999, [{"action_type": "combat", "targets": [1]}], 500, 1)
        assert e.value.detail == "Для выбранных действий и заданий нужно минимум 1000 символов (сейчас: 999)"
        main._validate_intent_post(300, [], 0, 1)   # one skill = the 300 floor

    def test_reserved_chars_in_counter_share(self):
        selected = [{"objective_id": 1, "objective_type": "write_chars", "min_chars": 300}]
        assert crud.post_char_counter_share(1000, [], selected) == 1000
        assert crud.post_char_counter_share(1000, [], selected, reserved_chars=600) == 400
        events = main._post_quest_events(LOC_A, 1000, [], 7, selected, 600)
        assert [e["increment"] for e in events] == [400]

    def test_schema_limits(self):
        assert schemas.PostCreate(character_id=1, location_id=1, content="x").skill_uses == []
        for bad in ([{"skill_id": 0}], [{"skill_id": 1, "target_character_id": 0}],
                    [{"skill_id": i} for i in range(1, 12)], [{"skill_id": "1 OR 1=1"}]):
            with pytest.raises(Exception):
                schemas.PostCreate(character_id=1, location_id=1, content="x", skill_uses=bad)
            with pytest.raises(Exception):
                schemas.MovementPostRequest(character_id=1, content="x", skill_uses=bad)

    def test_edit_request_ignores_skills(self):
        body = schemas.PostEditRequest(content="x", skill_uses=[{"skill_id": 1}])
        assert not hasattr(body, "skill_uses")


# ------------------------------------------------------------------------------------------------ counter

class TestCounter:

    @pytest.mark.asyncio
    async def test_old_payload_bumps_counter(self, db, remote):
        result, _bg = await _create_post(db)
        assert await _seq(db) == 1
        assert schemas.PostResponse.from_orm(result).skill_marks == []
        await _create_post(db)
        assert await _seq(db) == 2
        assert remote.cast.calls == []   # no skills — no cast

    @pytest.mark.asyncio
    async def test_move_bumps_counter(self, db, remote):
        await _move(db)
        assert await _seq(db) == 1

    @pytest.mark.asyncio
    async def test_auto_posts_do_not_bump(self, db):
        await crud.create_post(db, schemas.PostCreate(character_id=CHAR, location_id=LOC_A, content="auto"))
        assert await _seq(db) == 0 and await _count(db, "posts") == 1

    def test_auto_post_callers_keep_defaults(self):
        # FEAT-250: quick_move creates no post at all any more
        assert "create_post" not in inspect.getsource(main.quick_move)
        for fn in (main.create_post_as_npc,):
            src = inspect.getsource(fn)
            assert "crud.create_post(session, post_in)" in src and "count_as_written" not in src, fn.__name__
        src = inspect.getsource(crud)
        assert src.count("count_as_written=True") == 0   # only main's written-post paths ask for it
        assert inspect.getsource(main).count("count_as_written=True") == 1   # _create_written_post

    @pytest.mark.asyncio
    async def test_counter_bump_in_the_post_commit(self, db, remote):
        await _create_post(db, _uses((HEAL, None)))
        row = (await db.execute(text("SELECT post_id, post_seq FROM post_skill_uses"))).fetchone()
        post_id = (await db.execute(text("SELECT id FROM posts"))).scalar()
        assert tuple(row) == (post_id, 1) and await _seq(db) == 1


# ------------------------------------------------------------------------------------------------ plan / post

class TestSkillPost:

    @pytest.mark.asyncio
    async def test_narrative_use_spends_and_marks(self, db, remote):
        result, _bg = await _create_post(db, _uses((HEAL, None), (BOLT, None)))
        assert remote.cast.calls == [{"caster": CHAR, "mana": 40, "energy": 5, "restores": []}]
        marks = result["skill_marks"]
        assert [m["skill_id"] for m in marks] == [HEAL, BOLT]
        assert marks[0] == {"skill_id": HEAL, "name": "Исцеляющий свет", "image": f"{HEAL}.png", "level": 1,
                            "perk_names": ["Тёплый свет"], "target_character_id": None, "target_name": None,
                            "applied": []}
        schemas.PostResponse(**result)   # the response model accepts it
        feed = await post_skills.skill_marks_for_posts(db, [result["id"]])
        assert feed[result["id"]] == marks

    @pytest.mark.asyncio
    async def test_targeted_heal_on_other_player(self, db, remote):
        result, _bg = await _create_post(db, _uses((HEAL, FRIEND)))
        call = remote.cast.calls[0]
        assert call["mana"] == 30
        assert sorted(call["restores"], key=lambda r: r["character_id"]) == [
            {"character_id": CHAR, "resource": "mana", "amount": 5},
            {"character_id": FRIEND, "resource": "hp", "amount": 45}]
        mark = result["skill_marks"][0]
        assert mark["target_character_id"] == FRIEND and mark["target_name"] == "Ариэль"
        assert {(a["character_id"], a["resource"], a["amount"]) for a in mark["applied"]} == {
            (CHAR, "mana", 5), (FRIEND, "hp", 20)}   # capped by attributes

    @pytest.mark.asyncio
    async def test_self_target(self, db, remote):
        await _create_post(db, _uses((SELFIE, CHAR), (HEAL, CHAR)))
        restores = {(r["character_id"], r["resource"]): r["amount"] for r in remote.cast.calls[0]["restores"]}
        assert restores == {(CHAR, "energy"): 21, (CHAR, "hp"): 45, (CHAR, "mana"): 5}

    @pytest.mark.asyncio
    async def test_budget_300_per_skill(self, db, remote):
        await _expect(_create_post(db, _uses((HEAL, None), (BOLT, None)), content="ж" * 599), 400,
                      "Для выбранных действий нужно минимум 600 символов (сейчас: 599)")
        assert remote.cast.calls == [] and await _count(db, "posts") == 0

    @pytest.mark.asyncio
    async def test_reserved_chars_passed_to_quest_events(self, db, remote):
        with patch("main._post_quest_events", return_value=[]) as pqe:
            await _create_post(db, _uses((HEAL, None), (BOLT, None)))
        assert pqe.call_args.args[-1] == 600

    @pytest.mark.parametrize("uses, status, detail", [
        (_uses((HEAL, None), (HEAL, FRIEND)), 400, "Навык можно применить в посте только один раз"),
        (_uses((999, None)), 400, "У персонажа нет этого навыка"),
        (_uses((BOLT, FRIEND)), 400,
         "Навык «Молния» нельзя направить на цель — у него нет лечения или восстановления"),
        (_uses((PLAIN, CHAR)), 400, "Навык «Прыжок» нельзя направить на цель — у него нет лечения или восстановления"),
        (_uses((SELFIE, FRIEND)), 400, "Навык «Медитация» действует только на самого персонажа"),
        (_uses((HEAL, FAR_FRIEND)), 400, "Цель не находится на этой локации"),
        (_uses((HEAL, NPC)), 400, "Цель не находится на этой локации"),
        (_uses((HEAL, ORPHAN)), 400, "Цель не находится на этой локации"),
        (_uses((HEAL, 987654)), 400, "Цель не находится на этой локации"),
        (_uses((HEAL, ALT)), 403, "Нельзя со своим персонажем"),
        (_uses((HEAL, BUSY)), 400, "Цель сейчас в бою"),
        (_uses((HEAL, KO)), 400, "Цель без сознания — навык на неё не подействует"),
        (_uses((HEAL, ZERO_HP)), 400, "Цель без сознания — навык на неё не подействует"),
    ])
    @pytest.mark.asyncio
    async def test_plan_errors(self, db, remote, uses, status, detail):
        await _expect(_create_post(db, uses, content="ж" * 900), status, detail)
        assert remote.cast.calls == []
        assert await _count(db, "posts") == 0 and await _seq(db) == 0

    @pytest.mark.asyncio
    async def test_foreign_character_refused(self, db, remote):
        await _expect(_create_post(db, _uses((HEAL, None)), character_id=FRIEND), 403)
        assert remote.cast.calls == []

    @pytest.mark.asyncio
    async def test_cooldown_counts_own_posts(self, db, remote):
        await _create_post(db, _uses((HEAL, None)))          # post 1, cd 2
        detail = "Навык «Исцеляющий свет» перезаряжается: ещё 2 поста"
        await _expect(_create_post(db, _uses((HEAL, None))), 400, detail)
        await _create_post(db)                                # post 2
        await _expect(_create_post(db, _uses((HEAL, None))), 400,
                      "Навык «Исцеляющий свет» перезаряжается: ещё 1 пост")
        await _create_post(db, _uses((BOLT, None)))           # post 3 (cd 0 — usable in every post)
        await _create_post(db, _uses((BOLT, None)))           # post 4
        assert await _seq(db) == 4
        await _create_post(db, _uses((HEAL, None)))           # post 5 (usable since post 4)
        assert await _seq(db) == 5

    @pytest.mark.asyncio
    async def test_cooldown_boundary_exact(self, db, remote):
        await _create_post(db, _uses((HEAL, None)))          # post 1
        await _create_post(db)                                # post 2 (1 left after it)
        await _create_post(db)                                # post 3
        await _create_post(db, _uses((HEAL, None)))          # post 4 = 1 + cd 2 + 1 → usable
        current, left = await post_skills.cooldowns(db, CHAR)
        assert current == 4 and left == {HEAL: 2}

    @pytest.mark.asyncio
    async def test_stored_cooldown_counts(self, db, remote):
        await _create_post(db, _uses((RAGE, None)))          # cd 3 at use time
        remote.owned = [dict(s, cooldown=0) if s["skill_id"] == RAGE else s for s in OWNED]  # perk changed it
        await _expect(_create_post(db, _uses((RAGE, None))), 400, "Навык «Ярость» перезаряжается: ещё 3 поста")

    @pytest.mark.asyncio
    async def test_house_post_style_bump_advances_cooldown(self, db, remote):
        await _create_post(db, _uses((SELFIE, None)))        # cd 1
        await post_skills.bump_post_counter(db, CHAR)          # a house post
        await db.commit()
        await _create_post(db, _uses((SELFIE, None)))

    @pytest.mark.asyncio
    async def test_cast_refusal_no_post_no_bump(self, db, remote):
        async def _refuse(*_a):
            raise HTTPException(status_code=400, detail="Не хватает маны: нужно 30, есть 10")
        remote.cast = _refuse
        await _expect(_create_post(db, _uses((HEAL, None))), 400, "Не хватает маны: нужно 30, есть 10")
        assert await _count(db, "posts") == 0 and await _seq(db) == 0
        assert await _count(db, "post_skill_uses") == 0
        remote.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_cast_unexpected_error_503(self, db, remote):
        async def _boom(*_a):
            raise RuntimeError("boom")
        remote.cast = _boom
        await _expect(_create_post(db, _uses((HEAL, None))), 503, "Не удалось применить навык, попробуйте ещё раз")
        assert await _count(db, "posts") == 0

    @pytest.mark.asyncio
    async def test_post_commit_failure_refunds(self, db, remote):
        real = crud.create_post

        async def _fail(session, post_data, **kw):
            raise RuntimeError("deadlock")
        with patch("main.crud.create_post", new=_fail):
            await _expect(_create_post(db, _uses((HEAL, FRIEND), (BOLT, None))), 500, "Не удалось опубликовать пост")
        remote.refund.assert_awaited_once_with(CHAR, 40, 5)
        assert await _count(db, "posts") == 0
        assert real is crud.create_post

    @pytest.mark.asyncio
    async def test_post_commit_failure_without_skills_no_refund(self, db, remote):
        async def _fail(session, post_data, **kw):
            raise RuntimeError("deadlock")
        with patch("main.crud.create_post", new=_fail):
            with pytest.raises(RuntimeError):
                await _create_post(db)
        remote.refund.assert_not_called()

    @pytest.mark.asyncio
    async def test_counter_race_409(self, db, remote):
        real_plan = post_skills.plan_skill_uses

        async def _stale_plan(session, *a):
            plan = await real_plan(session, *a)
            await post_skills.bump_post_counter(session, CHAR)   # another post landed meanwhile
            await session.commit()
            return plan
        with patch("main.post_skills.plan_skill_uses", new=_stale_plan):
            await _expect(_create_post(db, _uses((HEAL, None))), 409,
                          "Персонаж уже публикует другой пост — попробуйте ещё раз")
        assert remote.cast.calls == []

    @pytest.mark.asyncio
    async def test_double_submit_second_refused_by_cooldown(self, db, remote):
        await _create_post(db, _uses((HEAL, FRIEND)))
        await _expect(_create_post(db, _uses((HEAL, FRIEND))), 400)
        assert len(remote.cast.calls) == 1 and await _count(db, "posts") == 1

    @pytest.mark.asyncio
    async def test_move_and_post_destination_targets(self, db, remote):
        await _expect(_move(db, _uses((HEAL, FRIEND))), 400, "Цель не находится на этой локации")
        assert await _count(db, "posts") == 0
        result, _bg = await _move(db, _uses((HEAL, FAR_FRIEND)))
        assert result["skill_marks"][0]["target_name"] == "Далёкий"
        assert await _seq(db) == 1


# ------------------------------------------------------------------------------------------------ remote calls

class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


def _client(get=None, post=None, exc=None):
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.__aexit__.return_value = False
    if exc:
        client.get.side_effect = exc
        client.post.side_effect = exc
    else:
        client.get.return_value = get
        client.post.return_value = post
    return client


class TestRemote:

    @pytest.mark.asyncio
    async def test_fetch_resolved_503(self):
        with patch("post_skills.httpx.AsyncClient", return_value=_client(exc=httpx.ConnectError("x"))):
            await _expect(post_skills.fetch_resolved_skills(CHAR), 503,
                          "Не удалось проверить навыки, попробуйте ещё раз")
        with patch("post_skills.httpx.AsyncClient", return_value=_client(get=_Resp(500, {}))):
            await _expect(post_skills.fetch_resolved_skills(CHAR), 503)

    @pytest.mark.asyncio
    async def test_cast_maps_errors(self):
        with patch("post_skills.httpx.AsyncClient",
                   return_value=_client(post=_Resp(400, {"detail": "Не хватает энергии: нужно 5, есть 1"}))):
            await _expect(post_skills.cast(CHAR, 0, 5, []), 400, "Не хватает энергии: нужно 5, есть 1")
        with patch("post_skills.httpx.AsyncClient", return_value=_client(exc=httpx.ReadTimeout("x"))):
            await _expect(post_skills.cast(CHAR, 0, 5, []), 503, "Не удалось применить навык, попробуйте ещё раз")
        with patch("post_skills.httpx.AsyncClient", return_value=_client(post=_Resp(502, {}))):
            await _expect(post_skills.cast(CHAR, 0, 5, []), 503)

    @pytest.mark.asyncio
    async def test_cast_sends_token(self, monkeypatch):
        monkeypatch.setattr(post_skills, "INTERNAL_SERVICE_TOKEN", "tkn")
        client = _client(post=_Resp(200, {"caster": {}, "applied": []}))
        with patch("post_skills.httpx.AsyncClient", return_value=client):
            await post_skills.cast(CHAR, 3, 0, [])
        kwargs = client.post.call_args.kwargs
        assert kwargs["headers"] == {"X-Internal-Token": "tkn"}
        assert kwargs["json"] == {"caster_id": CHAR, "cost_mana": 3, "cost_energy": 0, "restores": []}
        assert client.post.call_args.args[0].endswith("/attributes/internal/skill-cast")

    @pytest.mark.asyncio
    async def test_refund_calls_recover(self, monkeypatch):
        monkeypatch.setattr(post_skills, "INTERNAL_SERVICE_TOKEN", "tkn")
        client = _client(post=_Resp(200, {}))
        with patch("post_skills.httpx.AsyncClient", return_value=client):
            assert await post_skills.refund(CHAR, 30, 5) is True
        assert client.post.call_args.args[0].endswith(f"/attributes/{CHAR}/recover")
        assert client.post.call_args.kwargs["json"] == {"mana_recovery": 30, "energy_recovery": 5}
        with patch("post_skills.httpx.AsyncClient", return_value=_client(exc=httpx.ConnectError("x"))):
            assert await post_skills.refund(CHAR, 30, 5) is False


# ------------------------------------------------------------------------------------------------ options

class TestOptions:

    @pytest.mark.asyncio
    async def test_flags(self, db, remote, monkeypatch):
        monkeypatch.setattr(post_skills, "_attributes_now",
                            AsyncMock(return_value={"current_mana": 20, "current_energy": 50}))
        await _create_post(db, _uses((SELFIE, None)))       # cd 1 → 1 post left
        owner = UserRead(id=USER, username="o", role="user", permissions=[])
        res = await main.post_skill_options(LOC_A, CHAR, session=db, current_user=owner)
        schemas.PostSkillOptionsResponse(**res)
        by_id = {s["skill_id"]: s for s in res["skills"]}
        assert by_id[HEAL]["unavailable_reason"] == "не хватает маны" and by_id[HEAL]["targeting"] == "any"
        assert by_id[HEAL]["peaceful"] == {"self": [{"resource": "mana", "amount": 5}],
                                           "target": [{"resource": "hp", "amount": 45}]}
        assert by_id[SELFIE]["unavailable_reason"] == "ещё 1 пост" and by_id[SELFIE]["cooldown_remaining"] == 1
        assert by_id[SELFIE]["targeting"] == "self"
        assert by_id[BOLT]["unavailable_reason"] is None and by_id[BOLT]["targeting"] == "none"
        assert res["current_mana"] == 20
        targets = {t["character_id"]: t for t in res["targets"]}
        assert res["targets"][0]["character_id"] == CHAR and res["targets"][0]["is_self"] is True
        assert targets[ALT]["disabled_reason"] == "Нельзя со своим персонажем"
        assert targets[BUSY]["disabled_reason"] == "В бою"
        assert targets[KO]["disabled_reason"] == "Без сознания"
        assert targets[ZERO_HP]["disabled_reason"] == "Без сознания"
        assert targets[FRIEND]["disabled_reason"] is None
        assert NPC not in targets and FAR_FRIEND not in targets and ORPHAN not in targets
        # the response model serialises the alias «self»
        dumped = schemas.PostSkillOptionsResponse(**res).dict(by_alias=True)
        assert dumped["skills"][0]["peaceful"].keys() == {"self", "target"}

    @pytest.mark.asyncio
    async def test_energy_reason(self, db, remote, monkeypatch):
        monkeypatch.setattr(post_skills, "_attributes_now",
                            AsyncMock(return_value={"current_mana": 100, "current_energy": 3}))
        res = await post_skills.post_skill_options(db, CHAR, LOC_A)
        assert {s["skill_id"]: s["unavailable_reason"] for s in res["skills"]}[SELFIE] == "не хватает энергии"

    @pytest.mark.asyncio
    async def test_auth(self, db, remote, monkeypatch):
        monkeypatch.setattr(post_skills, "_attributes_now",
                            AsyncMock(return_value={"current_mana": 100, "current_energy": 100}))
        admin = UserRead(id=1, username="a", role="admin", permissions=["characters:read"])
        await main.post_skill_options(LOC_A, CHAR, session=db, current_user=admin)
        for user in (UserRead(id=USER2, username="s", role="user", permissions=[]), None):
            await _expect(main.post_skill_options(LOC_A, CHAR, session=db, current_user=user), 403)

    @pytest.mark.asyncio
    async def test_remote_failure_503(self, db, monkeypatch):
        monkeypatch.setattr(post_skills, "fetch_resolved_skills",
                            AsyncMock(side_effect=HTTPException(503, "x")))
        await _expect(post_skills.post_skill_options(db, CHAR, LOC_A), 503, "Не удалось загрузить навыки")


# ------------------------------------------------------------------------------------------------ account links

class TestAccountLinks:

    @pytest.mark.asyncio
    async def test_share_account(self, db):
        assert await account_links.characters_share_account(db, CHAR, ALT) is True
        assert await account_links.characters_share_account(db, CHAR, FRIEND) is False
        assert await account_links.characters_share_account(db, CHAR, CHAR) is False
        assert await account_links.characters_share_account(db, CHAR, NPC) is False     # NULL user_id
        assert await account_links.characters_share_account(db, CHAR, 987654) is False

    @pytest.mark.asyncio
    async def test_batch(self, db):
        assert await account_links.same_account_character_ids(db, CHAR, [CHAR, ALT, FRIEND, NPC]) == {ALT}
        assert await account_links.same_account_character_ids(db, NPC, [CHAR]) == set()
        assert await account_links.same_account_character_ids(db, CHAR, []) == set()

    def test_message(self):
        assert account_links.SAME_ACCOUNT_MESSAGE == "Нельзя со своим персонажем"


# ------------------------------------------------------------------------------------------------ migration

def test_migration_080_shape():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "080_post_skill_uses.py")
    spec = importlib.util.spec_from_file_location("m080", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "080_post_skill_uses" and len(mod.revision) <= 32
    assert mod.down_revision == "079_post_quest_objectives"
    uses = models.PostSkillUse.__table__
    assert not uses.foreign_keys and not models.CharacterPostCounter.__table__.foreign_keys
    uniques = [c for c in uses.constraints if c.__class__.__name__ == "UniqueConstraint"]
    assert [[col.name for col in u.columns] for u in uniques] == [["post_id", "skill_id"]]
    assert [[c.name for c in i.columns] for i in uses.indexes] == [["character_id", "skill_id", "post_seq"]]
