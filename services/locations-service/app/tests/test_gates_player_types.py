"""FEAT-237 stage 3 (QA task #14): player / NPC interaction gates in locations-service.

Covers:
  * constants — new gate types (trade / duel / party_invite / npc_attack) are gated post types,
    owner-set costs (trade 400, duel 500, pvp 1000, party_invite 400, npc_attack 1000), labels,
    moderation target kind, fits the VARCHAR(20) column, quest rp_post intents (Q7);
  * ``crud.validate_character_gate_targets`` on a real SQLite ``characters`` stand-in: player types
    need another PLAYER on the post's location (self / NPC / elsewhere / unknown -> 400),
    ``npc_attack`` needs a non-mob NPC there (mob / player / elsewhere -> 400); one query; no query
    without such gates;
  * both post routes call it (create: post location + author; move_and_post: destination + author),
    a refusal stops the post, the symbol budget uses the new costs;
  * the retro-gate edit request validates new interaction targets too;
  * the internal gate check endpoint answers checked gates without consuming them.
"""

import os
import sys
from datetime import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from models import (  # noqa: E402
    ActionGate, Location, Post, PostDeletionRequest, PostGateRequest, PostReport, PostVersion,
)
from models import PostQuestObjective, PostSkillUse  # noqa: E402 - FEAT-243
from test_post_gate_requests import _sqlite_translate  # noqa: E402

HERE, ELSEWHERE = 70, 71
AUTHOR_UID, AUTHOR, POST_ID = 30, 800, 900
FRIEND, FAR_PLAYER = 801, 802
MERCHANT, ROLELESS_NPC, MOB, FAR_NPC = 850, 851, 852, 853
UNKNOWN = 9999

NEW_TYPES = ("trade", "duel", "party_invite", "npc_attack")


def _g(action_type, *targets):
    return [{"action_type": action_type, "targets": list(targets)}]


@pytest_asyncio.fixture()
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", future=True)

    @event.listens_for(engine.sync_engine, "connect")
    def _setup(dbapi_conn, _record):  # pragma: no cover - connection hook
        dbapi_conn.create_function("NOW", 0, lambda: datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"))

    @event.listens_for(engine.sync_engine, "before_cursor_execute", retval=True)
    def _translate(conn, cursor, statement, parameters, context, executemany):  # pragma: no cover - hook
        return _sqlite_translate(statement), parameters

    async with engine.begin() as conn:
        for ddl in (
            'CREATE TABLE "Regions" (id INTEGER PRIMARY KEY)',
            'CREATE TABLE "Districts" (id INTEGER PRIMARY KEY)',
            "CREATE TABLE characters (id INTEGER PRIMARY KEY, user_id INTEGER, name VARCHAR(64), "
            "is_npc INTEGER NOT NULL DEFAULT 0, npc_role VARCHAR(50) NULL, current_location_id INTEGER NULL)",
        ):
            await conn.execute(text(ddl))
        for table in (Location.__table__, Post.__table__, ActionGate.__table__, PostDeletionRequest.__table__,
                      PostReport.__table__, PostGateRequest.__table__, PostVersion.__table__,
                      # FEAT-243: `edit_post` reads the post's quest chips and skill uses for the budget
                      PostQuestObjective.__table__, PostSkillUse.__table__):
            await conn.run_sync(table.create)

    Session = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as s:
        for loc_id, name in ((HERE, "Площадь"), (ELSEWHERE, "Гавань")):
            s.add(Location(id=loc_id, name=name, type="location", recommended_level=1,
                           quick_travel_marker=False, description="d", marker_type="dangerous",
                           sort_order=0, is_starting=False))
        rows = [
            (AUTHOR, AUTHOR_UID, "Автор", 0, None, HERE),
            (FRIEND, 31, "Друг", 0, None, HERE),
            (FAR_PLAYER, 32, "Дальний", 0, None, ELSEWHERE),
            (MERCHANT, None, "Торговец", 1, "merchant", HERE),
            (ROLELESS_NPC, None, "Странник", 1, None, HERE),
            (MOB, None, "Волк", 1, "mob", HERE),
            (FAR_NPC, None, "Стражник", 1, "guard", ELSEWHERE),
        ]
        for r in rows:
            await s.execute(text(
                "INSERT INTO characters (id, user_id, name, is_npc, npc_role, current_location_id) "
                "VALUES (:i, :u, :n, :npc, :role, :l)"),
                dict(zip(("i", "u", "n", "npc", "role", "l"), r)))
        await s.commit()
        yield s
    await engine.dispose()


# ═══════════════════════════════════════════════════════════════════════════
# constants
# ═══════════════════════════════════════════════════════════════════════════

class TestConstants:
    @pytest.mark.parametrize("at", NEW_TYPES)
    def test_new_types_are_gated_and_fit_the_column(self, at):
        assert at in crud.GATED_POST_TYPES
        assert len(at) <= 20
        assert crud._GATE_TARGET_KIND[at] == "character"
        assert at in schemas.QUEST_RP_POST_INTENTS

    def test_owner_costs(self):
        cost = crud.GATE_SYMBOL_COST
        assert (cost["trade"], cost["duel"], cost["pvp"], cost["party_invite"], cost["npc_attack"]) == (
            400, 500, 1000, 400, 1000)
        assert cost["combat"] == 200  # unchanged

    def test_labels(self):
        assert crud.GATE_LABELS["trade"] == "обмена"
        assert crud.GATE_LABELS["duel"] == "вызова на бой"
        assert crud.GATE_LABELS["pvp"] == "нападения на игрока"
        assert crud.GATE_LABELS["party_invite"] == "приглашения в отряд"
        assert crud.GATE_LABELS["npc_attack"] == "нападения на НПС"
        assert crud.GATE_LABELS_NOMINATIVE["pvp"] == "Нападение на игрока"

    @pytest.mark.parametrize("gates,required", [
        (_g("trade", FRIEND), 400),
        (_g("party_invite", FRIEND), 400),
        (_g("duel", FRIEND), 500),
        (_g("pvp", FRIEND), 1000),
        (_g("npc_attack", MERCHANT), 1000),
        (_g("trade", FRIEND) + _g("duel", FRIEND), 900),
        (_g("npc_attack", MERCHANT, ROLELESS_NPC), 2000),
    ])
    def test_required_symbols(self, gates, required):
        assert crud.required_symbols_for_gates(gates) == required

    @pytest.mark.parametrize("at", NEW_TYPES)
    def test_targetless_payload_needs_a_target(self, at):
        with pytest.raises(HTTPException) as exc:
            crud.validate_gate_shape([{"action_type": at, "targets": []}])
        assert exc.value.status_code == 400
        assert exc.value.detail == f"Для {crud.GATE_LABELS[at]} выберите цель в посте"

    def test_normalize_keeps_new_types(self):
        out = crud.normalize_gates(None, None, [{"action_type": at, "targets": [1]} for at in NEW_TYPES])
        assert [g["action_type"] for g in out] == list(NEW_TYPES)

    def test_quest_rp_post_accepts_new_intents(self):
        for at in NEW_TYPES:
            out = schemas.validate_objective_params("rp_post", {"intent": at, "intent_target_id": 5})
            assert out["intent"] == at


# ═══════════════════════════════════════════════════════════════════════════
# validate_character_gate_targets
# ═══════════════════════════════════════════════════════════════════════════

class TestValidateTargets:
    @pytest.mark.parametrize("at", ["trade", "duel", "pvp", "party_invite"])
    async def test_player_here_passes(self, db, at):
        await crud.validate_character_gate_targets(db, _g(at, FRIEND), HERE, AUTHOR)

    @pytest.mark.parametrize("at", ["trade", "duel", "pvp", "party_invite"])
    @pytest.mark.parametrize("target,detail", [
        (FAR_PLAYER, crud.PLAYER_NOT_HERE_MESSAGE),
        (MERCHANT, crud.PLAYER_NOT_HERE_MESSAGE),      # an NPC is not a player target
        (UNKNOWN, crud.PLAYER_NOT_HERE_MESSAGE),
        (AUTHOR, crud.GATE_SELF_TARGET_MESSAGE),
    ], ids=["elsewhere", "npc", "unknown", "self"])
    async def test_player_refusals(self, db, at, target, detail):
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(db, _g(at, target), HERE, AUTHOR)
        assert (exc.value.status_code, exc.value.detail) == (400, detail)

    async def test_one_bad_target_refuses_the_whole_gate(self, db):
        with pytest.raises(HTTPException):
            await crud.validate_character_gate_targets(db, _g("trade", FRIEND, FAR_PLAYER), HERE, AUTHOR)

    @pytest.mark.parametrize("npc", [MERCHANT, ROLELESS_NPC])
    async def test_npc_here_passes(self, db, npc):
        await crud.validate_character_gate_targets(db, _g("npc_attack", npc), HERE, AUTHOR)

    @pytest.mark.parametrize("target", [MOB, FAR_NPC, FRIEND, UNKNOWN], ids=["mob", "elsewhere", "player", "unknown"])
    async def test_npc_refusals(self, db, target):
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(db, _g("npc_attack", target), HERE, AUTHOR)
        assert (exc.value.status_code, exc.value.detail) == (400, crud.NPC_NOT_HERE_MESSAGE)

    async def test_no_location_refused(self, db):
        with pytest.raises(HTTPException) as exc:
            await crud.validate_character_gate_targets(db, _g("trade", FRIEND), None, AUTHOR)
        assert exc.value.status_code == 400

    async def test_other_gate_types_make_no_query(self):
        session = AsyncMock()
        await crud.validate_character_gate_targets(
            session, _g("combat", MOB) + _g("npc_dialogue", MERCHANT) + [{"action_type": "board", "targets": []}],
            HERE, AUTHOR)
        session.execute.assert_not_called()

    async def test_mixed_gates_single_query(self, db):
        spy = AsyncMock(wraps=db.execute)
        with patch.object(db, "execute", spy):
            await crud.validate_character_gate_targets(
                db, _g("trade", FRIEND) + _g("npc_attack", MERCHANT) + _g("combat", MOB), HERE, AUTHOR)
        # one characters query + one FEAT-253 escort lookup (npc_attack targets only)
        assert spy.await_count == 2


# ═══════════════════════════════════════════════════════════════════════════
# routes: POST /locations/posts/ and move_and_post
# ═══════════════════════════════════════════════════════════════════════════

ADMIN = UserRead(id=1, username="a", role="admin", permissions=[])


def _route_patches(validator):
    return [
        patch("main.verify_character_ownership", new_callable=AsyncMock),
        patch("main.check_not_in_battle", new_callable=AsyncMock),
        patch("main.check_not_gathering", new_callable=AsyncMock),
        patch("crud.validate_caravan_targets", new_callable=AsyncMock),
        patch("crud.validate_character_gate_targets", validator),
        patch("crud.create_post", new_callable=AsyncMock,
              side_effect=HTTPException(status_code=418, detail="past the gates")),
    ]


class _Patched:
    def __init__(self, patches):
        self.patches = patches

    def __enter__(self):
        return [p.start() for p in self.patches]

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()


@pytest.fixture()
def admin_client(client):
    main.app.dependency_overrides[get_current_user_via_http] = lambda: ADMIN
    yield client
    main.app.dependency_overrides.pop(get_current_user_via_http, None)


class TestCreatePostRoute:
    def _post(self, client, content, gates):
        return client.post("/locations/posts/", json={
            "character_id": AUTHOR, "location_id": HERE, "content": content, "gates": gates})

    def test_validator_gets_post_location_and_author(self, admin_client):
        validator = AsyncMock(return_value=None)
        with _Patched(_route_patches(validator)) as mocks:
            r = self._post(admin_client, "ж" * 400, _g("trade", FRIEND))
        assert r.status_code == 418, r.text
        _s, gates, loc, author = validator.await_args.args
        assert gates == _g("trade", FRIEND) and loc == HERE and author == AUTHOR
        mocks[-1].assert_awaited_once()

    def test_refusal_stops_the_post(self, admin_client):
        validator = AsyncMock(side_effect=HTTPException(status_code=400, detail=crud.PLAYER_NOT_HERE_MESSAGE))
        with _Patched(_route_patches(validator)) as mocks:
            r = self._post(admin_client, "ж" * 600, _g("duel", FAR_PLAYER))
        assert (r.status_code, r.json()["detail"]) == (400, crud.PLAYER_NOT_HERE_MESSAGE)
        mocks[-1].assert_not_awaited()

    @pytest.mark.parametrize("at,cost", [("trade", 400), ("duel", 500), ("pvp", 1000),
                                         ("party_invite", 400), ("npc_attack", 1000)])
    def test_budget_uses_owner_costs(self, admin_client, at, cost):
        validator = AsyncMock(return_value=None)
        with _Patched(_route_patches(validator)):
            short = self._post(admin_client, "ж" * (cost - 1), _g(at, FRIEND))
            enough = self._post(admin_client, "ж" * cost, _g(at, FRIEND))
        assert short.status_code == 400 and f"минимум {cost}" in short.json()["detail"]
        assert enough.status_code == 418

    def test_without_a_token_is_401(self, client):
        r = self._post(client, "ж" * 600, _g("trade", FRIEND))
        assert r.status_code == 401


def _move_http(current_location):
    async def get(url, *a, **kw):
        resp = MagicMock(status_code=200)
        if "/profile" in url:
            resp.json.return_value = {"current_location_id": current_location, "travel_cooldown_until": None}
        else:
            resp.json.return_value = {"current_stamina": 100}
        return resp

    http = AsyncMock()
    http.__aenter__.return_value = http
    http.__aexit__.return_value = False
    http.get = AsyncMock(side_effect=get)
    return http


class TestMoveAndPostRoute:
    def test_validator_gets_destination_and_author(self, admin_client):
        validator = AsyncMock(return_value=None)
        with _Patched(_route_patches(validator) + [patch("httpx.AsyncClient", return_value=_move_http(HERE))]):
            r = admin_client.post(f"/locations/{HERE}/move_and_post", json={
                "character_id": AUTHOR, "content": "ж" * 1000, "gates": _g("npc_attack", MERCHANT)})
        assert r.status_code == 418, r.text
        _s, gates, loc, author = validator.await_args.args
        assert gates == _g("npc_attack", MERCHANT) and loc == HERE and author == AUTHOR

    def test_refusal_stops_the_move(self, admin_client):
        validator = AsyncMock(side_effect=HTTPException(status_code=400, detail=crud.NPC_NOT_HERE_MESSAGE))
        with _Patched(_route_patches(validator) + [patch("httpx.AsyncClient", return_value=_move_http(HERE))]) as m:
            r = admin_client.post(f"/locations/{HERE}/move_and_post", json={
                "character_id": AUTHOR, "content": "ж" * 1000, "gates": _g("npc_attack", MOB)})
        assert (r.status_code, r.json()["detail"]) == (400, crud.NPC_NOT_HERE_MESSAGE)
        m[5].assert_not_awaited()


# ═══════════════════════════════════════════════════════════════════════════
# retro-gate edit request
# ═══════════════════════════════════════════════════════════════════════════

async def _add_post(s, content):
    s.add(Post(id=POST_ID, character_id=AUTHOR, location_id=HERE, content=content, post_type="regular",
               created_at=datetime.utcnow()))
    await s.commit()


async def _count(s, sql):
    return (await s.execute(text(sql))).scalar()


class TestEditRequest:
    async def test_request_for_a_player_here_is_created(self, db):
        await _add_post(db, "а" * 600)
        out = await crud.edit_post(db, post_id=POST_ID, content="а" * 600, user_id=AUTHOR_UID,
                                   is_admin=False, gates=_g("trade", FRIEND))
        assert out["gate_request_status"] == "pending"
        assert await _count(db, "SELECT COUNT(*) FROM action_gates") == 0

    @pytest.mark.parametrize("gates,detail", [
        (_g("trade", FAR_PLAYER), crud.PLAYER_NOT_HERE_MESSAGE),
        (_g("duel", AUTHOR), crud.GATE_SELF_TARGET_MESSAGE),
        (_g("npc_attack", MOB), crud.NPC_NOT_HERE_MESSAGE),
    ], ids=["player-elsewhere", "self", "mob"])
    async def test_bad_targets_are_400_and_leave_nothing(self, db, gates, detail):
        await _add_post(db, "а" * 1200)
        with pytest.raises(HTTPException) as exc:
            await crud.edit_post(db, post_id=POST_ID, content="а" * 1200, user_id=AUTHOR_UID,
                                 is_admin=False, gates=gates)
        assert (exc.value.status_code, exc.value.detail) == (400, detail)
        assert await _count(db, "SELECT COUNT(*) FROM post_gate_requests") == 0


# ═══════════════════════════════════════════════════════════════════════════
# internal check endpoint: checked, not consumed
# ═══════════════════════════════════════════════════════════════════════════

class TestInternalCheck:
    async def test_check_does_not_consume(self, db):
        await crud.create_action_gates(db, AUTHOR, HERE, POST_ID, _g("trade", FRIEND))
        for _ in range(3):
            assert await crud.check_action_gate(db, AUTHOR, HERE, "trade", FRIEND) is True
        assert await _count(db, "SELECT COUNT(*) FROM action_gates WHERE status = 'open'") == 1
        assert await crud.check_action_gate(db, AUTHOR, HERE, "trade", FAR_PLAYER) is False
        assert await crud.check_action_gate(db, AUTHOR, ELSEWHERE, "trade", FRIEND) is False
        assert await crud.check_action_gate(db, AUTHOR, HERE, "party_invite", FRIEND) is False

    async def test_consume_spends_once(self, db):
        await crud.create_action_gates(db, AUTHOR, HERE, POST_ID, _g("npc_attack", MERCHANT))
        assert await crud.consume_action_gate(db, AUTHOR, HERE, "npc_attack", MERCHANT) is True
        assert await crud.consume_action_gate(db, AUTHOR, HERE, "npc_attack", MERCHANT) is False

    def test_endpoint_requires_internal_token(self, client, monkeypatch):
        # A configured token (CI has none in env: an unset token answers 503, not 401).
        import main as main_module
        monkeypatch.setattr(main_module, "INTERNAL_SERVICE_TOKEN", "test-internal-token")
        r = client.get("/locations/internal/action-gate", params={
            "character_id": AUTHOR, "location_id": HERE, "action_type": "trade", "target_ref": FRIEND})
        assert r.status_code == 401
