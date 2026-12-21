"""FEAT-218 task #9 — dialogue actions, one-off claims, deliveries (R7 / R14), on a real aiosqlite session.

Tree save validation + `claim_key` kept by node id, `choose` hardening, every server action of
`POST /npcs/{npc}/dialogue/{node}/action` (downstream services mocked by URL), the once-per-character
claims (also after a tree re-save), `deliveries` in GET dialogue and `POST /npcs/{npc}/deliver`.
QA task #15 extends this.
"""

import asyncio
import os
import re
import sys
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import BigInteger, event, text
from sqlalchemy.dialects.mysql import MEDIUMTEXT, TINYINT
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import crud  # noqa: E402
import econ_core  # noqa: E402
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


CHAR, USER, NPC, OTHER_NPC = 100, 5, 9, 10
LOC, FAR_LOC = 1, 2
PELT, SWORD = 31, 32
WOLF_TEMPLATE, FIREBALL = 4, 7

_DDL = (
    "CREATE TABLE characters (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT '', user_id INTEGER, "
    "level INTEGER NOT NULL DEFAULT 1, currency_balance BIGINT NOT NULL DEFAULT 0, "
    "current_location_id INTEGER, is_npc INTEGER NOT NULL DEFAULT 0)",
    "CREATE TABLE character_attributes (character_id INTEGER PRIMARY KEY, "
    "passive_experience INTEGER NOT NULL DEFAULT 0, active_experience INTEGER NOT NULL DEFAULT 0, "
    "current_health INTEGER NOT NULL DEFAULT 100, max_health INTEGER NOT NULL DEFAULT 100)",
    "CREATE TABLE character_inventory (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, "
    "item_id INTEGER, quantity INTEGER)",
    "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT, image TEXT)",
    "CREATE TABLE mob_templates (id INTEGER PRIMARY KEY)",
    "CREATE TABLE Locations (id INTEGER PRIMARY KEY)",
    "CREATE TABLE skills (id INTEGER PRIMARY KEY, name TEXT)",
    "CREATE TABLE character_skills (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, skill_id INTEGER)",
    "CREATE TABLE active_mobs (id INTEGER PRIMARY KEY AUTOINCREMENT, character_id INTEGER, location_id INTEGER, "
    "status TEXT)",
    "CREATE TABLE battles (id INTEGER PRIMARY KEY, status TEXT)",
    "CREATE TABLE battle_participants (id INTEGER PRIMARY KEY AUTOINCREMENT, battle_id INTEGER, "
    "character_id INTEGER, dropped_out_at TEXT)",
)

_MODELS = (models.Quest, models.QuestSourcePool, models.QuestObjective, models.CharacterQuest, models.CharacterQuestProgress, models.QuestEventReceipt,
           models.DialogueTree, models.DialogueNode, models.DialogueOption, models.DialogueNodeClaim,
           # FEAT-219: read by the player quest crud (requirements, reward options)
           models.QuestPrerequisite, models.QuestRewardOption,
           # FEAT-220: stages / stage path; dialogue options are scanned for quest references
           models.QuestStage, models.CharacterQuestStage,
           models.PostQuestChoice)  # FEAT-257: read by every dialogue


@pytest.fixture()
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


@pytest_asyncio.fixture()
async def db(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'dialogue.db'}", poolclass=NullPool)

    @event.listens_for(engine.sync_engine, "connect")
    def _now(dbapi_conn, _record):  # pragma: no cover - DDL hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))

    async with engine.begin() as conn:
        for m in _MODELS:
            await conn.run_sync(m.__table__.create)
        for ddl in _DDL:
            await conn.execute(text(ddl))
        await conn.execute(text(
            "INSERT INTO characters (id, name, user_id, level, currency_balance, current_location_id) "
            "VALUES (:c, 'Ашари', :u, 10, 500, :l)"), {"c": CHAR, "u": USER, "l": LOC})
        for npc in (NPC, OTHER_NPC):
            await conn.execute(text("INSERT INTO characters (id, name, is_npc, current_location_id) "
                                    "VALUES (:n, 'НПС', 1, :l)"), {"n": npc, "l": LOC})
        await conn.execute(text("INSERT INTO character_attributes (character_id, current_health, max_health) "
                                "VALUES (:c, 40, 100)"), {"c": CHAR})
        await conn.execute(text("INSERT INTO items VALUES (31, 'Шкура волка', 'pelt.png'), (32, 'Меч', NULL)"))
        await conn.execute(text("INSERT INTO mob_templates VALUES (4)"))
        await conn.execute(text("INSERT INTO Locations VALUES (1), (2)"))
        await conn.execute(text("INSERT INTO skills VALUES (7, 'Огненный шар')"))

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        yield s
    await engine.dispose()


# ── helpers ──────────────────────────────────────────────────────────────────

def _user(uid=USER):
    return SimpleNamespace(id=uid, role="user", permissions=[])


def _node(npc_text="Привет", action_type=None, action_data=None, node_id=None, is_root=True):
    payload = {"npc_text": npc_text, "is_root": is_root, "action_type": action_type, "action_data": action_data}
    if node_id is not None:
        payload["id"] = node_id
    return schemas.DialogueNodeCreate(**payload).dict()


async def _tree(db, action_type, action_data, npc=NPC, active=True):
    tree = await crud.create_dialogue_tree(db, {"npc_id": npc, "title": "Т", "is_active": active,
                                               "nodes": [_node(action_type=action_type, action_data=action_data)]})
    return tree.id, tree.nodes[0].id


async def _resave(db, tree_id, nodes):
    """Admin re-save; the test session keeps loaded objects (expire_on_commit=False), so re-read."""
    await crud.update_dialogue_tree(db, tree_id, {"nodes": nodes})
    db.expire_all()
    return await crud.get_dialogue_tree(db, tree_id)


class _Downstream:
    """Other services by URL: inventory add / take, character-service, battle-service, skills, attributes."""

    def __init__(self, **statuses):
        self.statuses = statuses
        self.calls = []
        self.next_mob = 900

    async def post(self, url, json=None, headers=None):
        self.calls.append((url, json))
        resp = MagicMock()
        body = {}
        if url.endswith("/items/take"):
            key = "take"
            body = {"detail": "мало", "shortages": self.statuses.get("shortages", [])}
        elif url.endswith("/items"):
            key = "add"
        elif url.endswith("/npc-teleport"):
            key = "teleport"
            body = {"location_id": json["location_id"], "location_name": "Пристань"}
        elif url.endswith("/mobs/spawn"):
            key = "spawn"
            self.next_mob += 1
            body = {"mob_character_id": self.next_mob}
        elif url.endswith("/dialogue-battle"):
            key = "battle"
            body = {"battle_id": 77}
        elif url.endswith("/assign_multiple"):
            key = "skill"
        elif url.endswith("/recover"):
            key = "recover"
        else:
            key = "other"
        resp.status_code = self.statuses.get(key, 201 if key in ("spawn", "battle") else 200)
        if resp.status_code >= 400:
            body = {"detail": self.statuses.get(f"{key}_detail", "Отказ")} if key != "take" else body
        resp.json = MagicMock(return_value=body)
        return resp

    def factory(self):
        client = MagicMock()
        client.post = self.post
        cm = MagicMock()
        cm.__aenter__ = AsyncMock(return_value=client)
        cm.__aexit__ = AsyncMock(return_value=False)
        return MagicMock(return_value=cm)

    def urls(self, suffix):
        return [body for url, body in self.calls if url.endswith(suffix)]


async def _act(db, node_id, ds=None, npc=NPC, user=USER, gate=True, extra=()):
    ds = ds or _Downstream()
    patches = [
        patch.object(main.httpx, "AsyncClient", ds.factory()),
        patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)),
        patch.object(main.crud, "check_action_gate", AsyncMock(return_value=gate)),
        patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)),
        *extra,
    ]
    for p in patches:
        p.start()
    try:
        return await main.run_dialogue_action(
            npc_id=npc, node_id=node_id, body=schemas.DialogueActionRequest(character_id=CHAR),
            session=db, current_user=_user(user))
    finally:
        for p in reversed(patches):
            p.stop()


async def _claims(db):
    return (await db.execute(text("SELECT action_type, status, ref_id FROM dialogue_node_claims"))).fetchall()


def _ledger_mocks(balance=600):
    pay = AsyncMock(return_value=balance)
    charge = AsyncMock(return_value=balance)
    gold = AsyncMock(return_value="50 золотых")
    return pay, charge, [patch.object(main.crud, "pay_character", pay),
                         patch.object(main.crud, "charge_character", charge),
                         patch.object(main.crud, "format_gold", gold)]


# ═══════════════════════════════════════════════════════════════════════════
# Tree save: whitelist, action_data shape, targets, claim_key kept by node id
# ═══════════════════════════════════════════════════════════════════════════

class TestTreeSave:

    def test_unknown_action_is_rejected(self):
        with pytest.raises(ValidationError):
            _node(action_type="summon_dragon")

    @pytest.mark.parametrize("action_type, data, expected", [
        ("give_item", {"item_id": 31}, {"item_id": 31, "quantity": 1}),
        ("heal", {}, {"price": 0, "amount": None}),
        ("heal", {"price": 25, "amount": 30}, {"price": 25, "amount": 30}),
        ("open_shop", {"junk": 1}, {}),
        ("give_gold", {"amount": 50, "extra": "x"}, {"amount": 50}),
        (None, {"amount": 1}, None),
    ])
    def test_action_data_is_normalised(self, action_type, data, expected):
        assert _node(action_type=action_type, action_data=data)["action_data"] == expected

    @pytest.mark.parametrize("action_type, data", [
        ("give_item", {"item_id": 31, "quantity": 101}),
        ("give_item", {"quantity": 1}),
        ("give_gold", {"amount": 0}),
        ("give_xp", {"amount": 100001}),
        ("heal", {"price": -1}),
        ("heal", {"amount": 0}),
        ("teleport", {}),
        ("give_quest", {"quest_id": True}),
        ("start_battle", {"mob_template_id": "4"}),
    ])
    def test_bad_action_data_is_rejected(self, action_type, data):
        with pytest.raises(ValidationError):
            _node(action_type=action_type, action_data=data)

    @pytest.mark.parametrize("action_type, data", [
        ("teleport", {"location_id": 99}), ("give_item", {"item_id": 99}),
        ("start_battle", {"mob_template_id": 99}), ("train_skill", {"skill_id": 99}),
        ("give_quest", {"quest_id": 1}),
    ])
    async def test_missing_targets_are_a_422_naming_the_node(self, db, action_type, data):
        db.add(models.Quest(id=1, npc_id=OTHER_NPC, title="Чужой", quest_type="standard"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _tree(db, action_type, data)
        assert exc.value.status_code == 422
        assert exc.value.detail[0]["loc"] == ["body", "nodes", 0, "action_data"]

    async def test_claim_key_survives_a_resave_by_id(self, db):
        tree = await crud.create_dialogue_tree(db, {"npc_id": NPC, "title": "Т", "nodes": [
            _node("A"), _node("B", is_root=False)]})
        keys = {n.npc_text: n.claim_key for n in tree.nodes}
        ids = {n.npc_text: n.id for n in tree.nodes}
        other = await crud.create_dialogue_tree(db, {"npc_id": OTHER_NPC, "title": "Чужое", "nodes": [_node("X")]})
        other_id, other_key = other.nodes[0].id, other.nodes[0].claim_key
        saved = await _resave(db, tree.id, [
            _node("A2", node_id=ids["A"]),
            _node("B2", node_id=ids["B"], is_root=False),
            _node("A-copy", node_id=ids["A"], is_root=False),    # the same id twice: only the first keeps it
            _node("New", is_root=False),
            _node("Foreign", node_id=other_id, is_root=False),  # another tree's id is ignored
        ])
        new = {n.npc_text: n for n in saved.nodes}
        assert new["A2"].claim_key == keys["A"] and new["A2"].id != ids["A"]
        assert new["B2"].claim_key == keys["B"]
        fresh = {new["A-copy"].claim_key, new["New"].claim_key, new["Foreign"].claim_key}
        assert len(fresh) == 3 and not fresh & set(keys.values()) and other_key not in fresh


# ═══════════════════════════════════════════════════════════════════════════
# choose hardening
# ═══════════════════════════════════════════════════════════════════════════

class TestChoose:

    async def test_node_of_another_npc_or_inactive_tree_is_404(self, db):
        _t, node_id = await _tree(db, None, None, npc=OTHER_NPC)
        _t2, off_id = await _tree(db, None, None, active=False)
        for nid in (node_id, off_id):
            with pytest.raises(HTTPException) as exc:
                await main.choose_dialogue_option(NPC, nid, schemas.DialogueChooseRequest(option_id=1),
                                                  session=db, current_user=_user())
            assert exc.value.status_code == 404
        assert await crud.get_dialogue_node(db, node_id, npc_id=OTHER_NPC) is not None


# ═══════════════════════════════════════════════════════════════════════════
# Common checks of the action route
# ═══════════════════════════════════════════════════════════════════════════

class TestActionChecks:

    async def test_foreign_character_is_403(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, user=USER + 1)
        assert exc.value.status_code == 403

    async def test_node_of_another_npc_is_404(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5}, npc=OTHER_NPC)
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 404

    async def test_no_intent_post_is_403_and_grants_nothing(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, gate=False)
        assert exc.value.status_code == 403
        assert await _claims(db) == []

    async def test_activity_lock_is_409(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5})
        locked = AsyncMock(side_effect=HTTPException(status_code=409, detail="Персонаж в тюрьме"))
        # FEAT-248: the entry gate is the quest-aware lock check (prisoners: give_quest inside their prison)
        with patch.object(main, "check_not_locked_for_quest", locked):
            with pytest.raises(HTTPException) as exc:
                await main.run_dialogue_action(NPC, node_id, schemas.DialogueActionRequest(character_id=CHAR),
                                               session=db, current_user=_user())
        assert exc.value.status_code == 409

    async def test_in_battle_is_409(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 5})
        await db.execute(text("INSERT INTO battles VALUES (1, 'in_progress')"))
        await db.execute(text("INSERT INTO battle_participants (battle_id, character_id) VALUES (1, :c)"),
                         {"c": CHAR})
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 409

    async def test_legacy_misconfigured_node_is_400(self, db):
        _t, node_id = await _tree(db, None, None)
        await db.execute(text("UPDATE dialogue_nodes SET action_type = 'give_item', action_data = '{}'"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 400

    def test_routes_are_registered(self):
        paths = {r.path for r in main.router.routes}
        assert "/locations/npcs/{npc_id}/dialogue/{node_id}/action" in paths
        assert "/locations/npcs/{npc_id}/deliver" in paths


# ═══════════════════════════════════════════════════════════════════════════
# One-off gifts
# ═══════════════════════════════════════════════════════════════════════════

class TestGifts:

    async def test_gold_once_per_character_and_after_a_resave(self, db):
        tree_id, node_id = await _tree(db, "give_gold", {"amount": 50})
        pay, _charge, ledger = _ledger_mocks()
        result = await _act(db, node_id, extra=ledger)
        assert result["gold"] == 50 and result["new_balance"] == 600
        kwargs = pay.await_args.kwargs
        assert kwargs["op_type"] == econ_core.OP_NPC_DIALOGUE_GIFT == "npc_dialogue_gift"
        assert kwargs["location_id"] == LOC
        claim_key = (await db.execute(text("SELECT claim_key FROM dialogue_node_claims"))).scalar()
        # FEAT-218 review: stable key (character + the node's claim_key UUID), never the AUTO_INCREMENT claim id
        assert kwargs["idempotency_key"] == f"dialogue_gift:{CHAR}:{claim_key}"
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, extra=_ledger_mocks()[2])
        assert exc.value.status_code == 409
        # the admin edits the tree: the node is re-created with a new id but keeps its claim key
        saved = await _resave(db, tree_id, [
            _node("Новый текст", "give_gold", {"amount": 50}, node_id=node_id)])
        new_id = saved.nodes[0].id   # a re-created row (SQLite may hand out the same rowid again)
        assert saved.nodes[0].npc_text == "Новый текст"
        with pytest.raises(HTTPException) as exc:
            await _act(db, new_id, extra=_ledger_mocks()[2])
        assert exc.value.status_code == 409
        assert pay.await_count == 1

    async def test_a_node_saved_without_its_id_is_a_new_gift(self, db):
        tree_id, node_id = await _tree(db, "give_xp", {"amount": 5})
        await _act(db, node_id)
        saved = await _resave(db, tree_id, [_node("Т", "give_xp", {"amount": 5})])
        await _act(db, saved.nodes[0].id)
        xp = (await db.execute(text("SELECT passive_experience FROM character_attributes"))).scalar()
        assert xp == 10

    async def test_xp_once(self, db):
        _t, node_id = await _tree(db, "give_xp", {"amount": 25})
        result = await _act(db, node_id)
        assert result["xp"] == 25
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 409
        assert (await db.execute(text("SELECT passive_experience FROM character_attributes"))).scalar() == 25
        # FEAT-241: the dialogue gift brings the same active XP, once
        assert (await db.execute(text("SELECT active_experience FROM character_attributes"))).scalar() == 25

    async def test_item_failure_stays_pending_and_the_retry_reuses_the_key(self, db):
        _t, node_id = await _tree(db, "give_item", {"item_id": SWORD, "quantity": 2})
        broken = _Downstream(add=500)
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, broken)
        assert exc.value.status_code == 502
        assert await _claims(db) == [("give_item", "pending", None)]
        ok = _Downstream()
        result = await _act(db, node_id, ok)
        assert result["item"] == {"item_id": SWORD, "item_name": "Меч", "quantity": 2}
        assert broken.urls("/items")[0]["operation_key"] == ok.urls("/items")[0]["operation_key"]
        assert ok.urls("/items")[0]["quantity"] == 2
        assert await _claims(db) == [("give_item", "done", None)]
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, _Downstream())
        assert exc.value.status_code == 409


# ═══════════════════════════════════════════════════════════════════════════
# Heal, teleport, skill, quest, battle
# ═══════════════════════════════════════════════════════════════════════════

class TestOtherActions:

    async def test_paid_heal(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 30, "amount": 20})
        _pay, charge, ledger = _ledger_mocks(balance=470)
        ds = _Downstream()
        result = await _act(db, node_id, ds, extra=ledger)
        assert ds.urls("/recover") == [{"health_recovery": 20}]
        assert result["healed"] == 20 and result["price_paid"] == 30 and result["new_balance"] == 470
        assert charge.await_args.kwargs["op_type"] == econ_core.OP_NPC_HEAL
        assert charge.await_args.kwargs["location_id"] == LOC

    async def test_free_full_heal_charges_nothing(self, db):
        _t, node_id = await _tree(db, "heal", {})
        _pay, charge, ledger = _ledger_mocks()
        ds = _Downstream()
        result = await _act(db, node_id, ds, extra=ledger)
        assert ds.urls("/recover") == [{"health_recovery": 100}]
        assert result["healed"] == 60 and result["price_paid"] == 0
        charge.assert_not_awaited()

    async def test_full_health_and_no_money_are_refused_before_healing(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 1000})
        ds = _Downstream()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == 400
        await db.execute(text("UPDATE character_attributes SET current_health = 100"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.detail == "Вы полностью здоровы"
        assert ds.urls("/recover") == []

    async def test_heal_settles_regeneration_before_the_full_hp_check(self, db):
        """FEAT-218 review: stored HP lags behind lazy regen; attributes-service settles it first, and a
        character that regenerated to full is refused instead of healed (and charged) for nothing."""
        _t, node_id = await _tree(db, "heal", {"price": 30})
        ds = _Downstream()
        real_post = ds.post

        async def _settle_to_full(url, json=None, headers=None):
            if url.endswith("/attributes/internal/settle-regen"):
                await db.execute(text("UPDATE character_attributes SET current_health = max_health"))
                await db.commit()
            return await real_post(url, json=json, headers=headers)

        ds.post = _settle_to_full
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.detail == "Вы полностью здоровы"
        assert ds.urls("/settle-regen") == [{"character_ids": [CHAR]}]
        assert ds.urls("/recover") == []

    async def test_heal_without_a_settled_clock_is_502(self, db):
        _t, node_id = await _tree(db, "heal", {"price": 30})
        ds = _Downstream(other=503)
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == 502
        assert ds.urls("/recover") == []

    async def test_teleport(self, db):
        _t, node_id = await _tree(db, "teleport", {"location_id": FAR_LOC})
        ds = _Downstream()
        result = await _act(db, node_id, ds)
        assert result["location_id"] == FAR_LOC
        assert ds.urls("/npc-teleport") == [{"location_id": FAR_LOC, "npc_id": NPC}]

    async def test_teleport_refusal_is_passed_through(self, db):
        _t, node_id = await _tree(db, "teleport", {"location_id": FAR_LOC})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, _Downstream(teleport=409, teleport_detail="Территория закрыта"))
        assert (exc.value.status_code, exc.value.detail) == (409, "Территория закрыта")

    async def test_train_skill(self, db):
        _t, node_id = await _tree(db, "train_skill", {"skill_id": FIREBALL})
        ds = _Downstream()
        result = await _act(db, node_id, ds)
        assert result["skill_id"] == FIREBALL
        assert ds.urls("/assign_multiple") == [{"character_id": CHAR, "skills": [{"skill_id": FIREBALL}]}]
        await db.execute(text("INSERT INTO character_skills (character_id, skill_id) VALUES (:c, 7)"), {"c": CHAR})
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == 409

    async def test_give_quest_accepts_the_npc_quest(self, db):
        db.add(models.Quest(id=1, npc_id=NPC, title="Свой", quest_type="standard", min_level=1))
        await db.commit()
        _t, node_id = await _tree(db, "give_quest", {"quest_id": 1})
        with patch.object(crud.reputation_read, "quest_gates",
                          AsyncMock(return_value=MagicMock(reason=MagicMock(return_value=None)))), \
                patch.object(crud.fame_read, "quest_fame_gates",
                             AsyncMock(return_value=MagicMock(reason=MagicMock(return_value=None)))):
            result = await _act(db, node_id)
        assert result["quest_id"] == 1
        assert (await db.execute(text("SELECT status FROM character_quests"))).scalar() == "active"

    async def test_battle_spawns_once_and_reuses_the_live_mob(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        ds = _Downstream()
        first = await _act(db, node_id, ds)
        assert first["battle_id"] == 77 and first["location_id"] == LOC
        assert ds.urls("/mobs/spawn") == [{"mob_template_id": WOLF_TEMPLATE, "location_id": LOC,
                                           "spawn_type": "dialogue"}]
        assert ds.urls("/dialogue-battle")[0] == {"character_id": CHAR, "mob_character_id": 901, "location_id": LOC}
        # the player lost; the mob is still alive at the location -> the next click re-uses it
        await db.execute(text("INSERT INTO active_mobs (character_id, location_id, status) VALUES (901, :l, 'alive')"),
                         {"l": LOC})
        await db.commit()
        await _act(db, node_id, ds)
        assert len(ds.urls("/mobs/spawn")) == 1
        assert ds.urls("/dialogue-battle")[1]["mob_character_id"] == 901
        # someone else is fighting it -> 409, no new mob
        await db.execute(text("UPDATE active_mobs SET status = 'in_battle'"))
        await db.commit()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == 409
        # it died -> a new one is summoned
        await db.execute(text("UPDATE active_mobs SET status = 'dead'"))
        await db.commit()
        await _act(db, node_id, ds)
        assert len(ds.urls("/mobs/spawn")) == 2
        assert await _claims(db) == [("start_battle", "active", 902)]

    async def test_battle_far_from_the_npc_spawns_nothing(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"),
                         {"l": FAR_LOC, "c": CHAR})
        await db.commit()
        ds = _Downstream()
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, ds)
        assert exc.value.status_code == 400
        assert ds.calls == []

    async def test_failed_spawn_releases_the_marker(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id, _Downstream(spawn=500))
        assert exc.value.status_code == 502
        assert await _claims(db) == [("start_battle", "active", None)]
        assert (await _act(db, node_id, _Downstream()))["battle_id"] == 77

    async def test_a_spawn_in_flight_blocks_a_second_one(self, db):
        _t, node_id = await _tree(db, "start_battle", {"mob_template_id": WOLF_TEMPLATE})
        claim_id, _ref, _u = await crud.battle_claim(db, CHAR, (await crud.get_dialogue_node(db, node_id)).claim_key,
                                                     node_id)
        assert await crud.lock_battle_spawn(db, claim_id, None) is True
        assert await crud.lock_battle_spawn(db, claim_id, None) is False
        with pytest.raises(HTTPException) as exc:
            await _act(db, node_id)
        assert exc.value.status_code == 409


# ═══════════════════════════════════════════════════════════════════════════
# Deliveries (R7)
# ═══════════════════════════════════════════════════════════════════════════

async def _deliver_quest(db, recipient=None, done=False, status="active"):
    db.add(models.Quest(id=1, npc_id=NPC, title="Посылка", quest_type="standard", min_level=1))
    db.add(models.QuestObjective(id=11, quest_id=1, description="Отнести шкуры", objective_type="deliver",
                                 target_id=PELT, target_count=3, target_npc_id=recipient))
    db.add(models.CharacterQuest(id=5, character_id=CHAR, quest_id=1, status=status))
    db.add(models.CharacterQuestProgress(id=50, character_quest_id=5, objective_id=11,
                                         current_count=3 if done else 0, is_completed=done))
    await db.execute(text("INSERT INTO character_inventory (character_id, item_id, quantity) VALUES (:c, 31, 2)"),
                     {"c": CHAR})
    await db.commit()


async def _deliver(db, ds, npc=NPC, progress_id=50, user=USER):
    with patch.object(main.httpx, "AsyncClient", ds.factory()), \
            patch.object(main, "check_not_activity_locked", AsyncMock(return_value=None)), \
            patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)), \
            patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)):
        return await main.deliver_to_npc(npc, schemas.DeliverRequest(character_id=CHAR, progress_id=progress_id),
                                         session=db, current_user=_user(user))


class TestDeliverInBattle:

    async def test_deliver_in_battle_is_409_and_takes_nothing(self, db):
        await _deliver_quest(db)
        await db.execute(text("INSERT INTO battles VALUES (1, 'in_progress')"))
        await db.execute(text("INSERT INTO battle_participants (battle_id, character_id) VALUES (1, :c)"),
                         {"c": CHAR})
        await db.commit()
        ds = _Downstream()
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, ds)
        assert exc.value.status_code == 409
        assert ds.urls("/items/take") == []


class TestDeliveries:

    async def test_offers_for_the_quest_giver_by_default(self, db):
        await _deliver_quest(db)
        offers = await crud.get_npc_deliveries(db, CHAR, NPC)
        assert offers == [{"progress_id": 50, "objective_id": 11, "quest_id": 1, "quest_title": "Посылка",
                           "description": "Отнести шкуры", "item_id": PELT, "item_name": "Шкура волка",
                           "item_image": "pelt.png", "held": 2, "required": 3,
                           "resume": False, "npc_id": NPC, "stage_id": None}]
        assert await crud.get_npc_deliveries(db, CHAR, OTHER_NPC) == []

    async def test_explicit_recipient(self, db):
        await _deliver_quest(db, recipient=OTHER_NPC)
        assert await crud.get_npc_deliveries(db, CHAR, NPC) == []
        assert len(await crud.get_npc_deliveries(db, CHAR, OTHER_NPC)) == 1

    async def test_get_dialogue_lists_deliveries_for_the_owner(self, db):
        await _deliver_quest(db)
        await _tree(db, None, None)
        with patch.object(main.visibility, "require_private_access", AsyncMock(return_value=None)), \
                patch.object(main.crud, "check_action_gate", AsyncMock(return_value=True)), \
                patch.object(main.reputation_read, "require_npc_tier", AsyncMock(return_value=None)), \
                patch.object(main, "_auto_progress_quest", AsyncMock(return_value=None)):
            mine = await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=_user())
            admin = await main.get_npc_dialogue(NPC, character_id=CHAR, session=db, current_user=_user(USER + 1))
        assert [d["progress_id"] for d in mine["deliveries"]] == [50]
        assert "deliveries" not in admin or admin["deliveries"] == []

    async def test_deliver_takes_with_a_key_and_completes(self, db):
        await _deliver_quest(db)
        ds = _Downstream()
        result = await _deliver(db, ds)
        assert result["is_completed"] is True and result["current_count"] == 3
        (take,) = ds.urls("/items/take")
        # FEAT-218 review: character + progress id + the quest's acceptance time (ids alone can restart)
        assert re.fullmatch(rf"quest_deliver:{CHAR}:50:\d{{14}}", take["operation_key"])
        assert take["items"] == [{"item_id": PELT, "quantity": 3}]
        row = (await db.execute(text("SELECT current_count, is_completed FROM character_quest_progress"))).first()
        assert (row[0], bool(row[1])) == (3, True)
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, ds)
        assert exc.value.status_code == 409

    async def test_short_is_400_with_the_item_name(self, db):
        await _deliver_quest(db)
        ds = _Downstream(take=409, shortages=[{"item_id": PELT, "required": 3, "held": 2}])
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, ds)
        assert exc.value.status_code == 400 and "Шкура волка (2 из 3)" in exc.value.detail
        row = (await db.execute(text("SELECT is_completed FROM character_quest_progress"))).scalar()
        assert not row

    @pytest.mark.parametrize("npc, status", [(OTHER_NPC, "active"), (NPC, "abandoned")])
    async def test_wrong_npc_or_inactive_quest_is_404(self, db, npc, status):
        await _deliver_quest(db, status=status)
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, _Downstream(), npc=npc)
        assert exc.value.status_code == 404

    async def test_foreign_character_is_403(self, db):
        await _deliver_quest(db)
        with pytest.raises(HTTPException) as exc:
            await _deliver(db, _Downstream(), user=USER + 1)
        assert exc.value.status_code == 403
