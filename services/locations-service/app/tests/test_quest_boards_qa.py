"""FEAT-222 task #5 (QA) — quest boards: what `test_quest_boards_foundation.py` (task #1) and
`test_quest_boards_player.py` (task #2) do not cover yet.

* the board admin routes over HTTP: RBAC (`locations:read` / `locations:update`, 401 / 403), validation (422),
  delete detaching quests, unknown / negative / huge ids;
* the quest admin routes over HTTP: `notice_style` / `seal_color` / `source_type` / `customer_*` validation,
  `get_admin_user` roles, the `board_id` / `source` list filters;
* the targetless «Изучить доску» intent in the edit-path budget (`merge_gate_lists`), mixed with targeted ones;
* player board routes over HTTP: owner / staff / stranger / guest / unknown character;
* accept / turn-in gating not covered yet (switched-off quest, faction rank text, party leader elsewhere,
  foreign character, negative / huge `board_id`, NPC quest turn-in with a stray `board_id`, deleted board);
* the region anchor of a board quest (§3.6): `min_reputation_tier`, a board access `reputation_tier` record and a
  reputation fail condition are judged in the BOARD's region; gold is paid from the board location's treasury;
  the reputation reward goes to the board's region; an orphaned board quest falls back to the character;
* null-giver safety (§3.6) of `/quests/active|completed|failed` (HTTP, response models), the failure /
  ready / unlock notifications, admin views;
* NPC regression: the NPC quest list is byte-for-byte the pre-FEAT-222 output (golden captured from git HEAD
  before the `_quest_cards` extraction), dialogue `give_quest` keeps refusing board quests;
* security: SQL-injection / XSS strings stored and returned verbatim, closed enums for the note look.

Runs on the FEAT-219 real-aiosqlite fixture (`quest219_sqlite`). HTTP tests go through the real FastAPI app via
`httpx.ASGITransport` on the same event loop, with `get_db` overridden to the SQLite session.
"""

import contextlib
import json
import os
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import faction_read  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_failure  # noqa: E402
import quest_notify  # noqa: E402
import schemas  # noqa: E402
from auth_http import UserRead, get_current_user_via_http  # noqa: E402
from database import get_db  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, HERB, LOC_A, LOC_B, MOB, NPC, NPC_B, OTHER_CHAR, OTHER_USER, REGION_A, REGION_B, RING, USER, Network,
    completed, db, event_loop, option, prereq, quest, route_patches, scalar, user,
)
from reputation_sqlite import create_async as create_reputation_tables  # noqa: E402

BOARD, BOARD_OFF, BOARD_2, BOARD_FAR = 70, 71, 72, 73
WOLF = MOB
HUGE_ID = 10 ** 12
SQLI = "'; DROP TABLE quests; --"
SQLI_2 = "\" OR 1=1 --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"


# ═══════════════════════════════════════════════════════════════════════════════ fixtures / helpers

async def _world(db):
    """Boards: BOARD / BOARD_2 switched on in LOC_A (where CHAR stands), BOARD_FAR in LOC_B, BOARD_OFF switched
    off in LOC_A; `action_gates`; `mob_templates` with the poster columns."""
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    await conn.run_sync(models.ActionGate.__table__.create)
    await db.execute(text("DROP TABLE mob_templates"))
    await db.execute(text("CREATE TABLE mob_templates (id INTEGER PRIMARY KEY, name TEXT, avatar TEXT, tier TEXT)"))
    await db.execute(text("INSERT INTO mob_templates VALUES (:m, 'Матёрый волк', 'wolf.png', 'elite')"), {"m": WOLF})
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True, sort_order=0))
    db.add(models.QuestBoard(id=BOARD_2, location_id=LOC_A, name="Доска стражи", is_active=True, sort_order=1))
    db.add(models.QuestBoard(id=BOARD_FAR, location_id=LOC_B, name="Дальняя доска", is_active=True))
    db.add(models.QuestBoard(id=BOARD_OFF, location_id=LOC_A, name="Старая доска", is_active=False))
    await db.commit()


async def _gate(db, char=CHAR, location=LOC_A):
    db.add(models.ActionGate(character_id=char, location_id=location, action_type="board", target_ref=None,
                             status="open"))
    await db.commit()


async def _board_quest(db, qid, board_id=BOARD, objectives=((1, "kill_mob", WOLF, 1, True),), active=False,
                       **cols):
    cols.setdefault("turn_in_mode", "board")
    await quest(db, qid, [(qid * 10 + o[0], *o[1:]) for o in objectives], npc_id=None, active=active,
                source_type="board", board_id=board_id, **cols)


async def _refused(coro):
    with pytest.raises(HTTPException) as exc:
        await coro
    return exc.value.status_code, exc.value.detail


async def _accept(db, qid, board_id=None, char=CHAR, uid=USER):
    return await main.accept_quest(
        quest_id=qid, body=schemas.QuestAcceptRequest(character_id=char, board_id=board_id), session=db,
        current_user=user(uid))


async def _complete(db, qid, *, board_id=None, npc_id=None, gate=True, net=None):
    patches = route_patches(net or Network(), gate)
    for p in patches:
        p.start()
    try:
        return await main.complete_quest(
            quest_id=qid, body=schemas.QuestCompleteRequest(character_id=CHAR, board_id=board_id, npc_id=npc_id),
            request=MagicMock(), session=db, current_user=user())
    finally:
        for p in reversed(patches):
            p.stop()


def _who(uid=USER, role="user", permissions=()):
    return UserRead(id=uid, username=f"u{uid}", role=role, permissions=list(permissions))


ADMIN = _who(1, "admin", ["locations:read", "locations:update", "characters:read"])
MODERATOR_READ = _who(2, "moderator", ["locations:read"])
EDITOR = _who(3, "editor", ["locations:read"])
PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")


@contextlib.asynccontextmanager
async def _api(db, who=None):
    """The real app on the test loop; `get_db` = the SQLite session; `who` = the authenticated user (None = no
    token at all: the protected routes answer 401, the optional-auth routes see a guest)."""
    async def _session():
        yield db

    overrides = {get_db: _session}
    if who is not None:
        overrides[get_current_user_via_http] = lambda: who
        overrides[main.get_optional_user] = lambda: who
    main.app.dependency_overrides.update(overrides)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as c:
            yield c
    finally:
        for key in overrides:
            main.app.dependency_overrides.pop(key, None)


def _normalised(value):
    return json.loads(json.dumps(value, default=str, ensure_ascii=False))


# ═══════════════════════════════════════════════════════════════════════════════ board admin over HTTP (RBAC)

class TestBoardAdminHttp:

    async def test_full_cycle_with_permissions(self, db):
        await _world(db)
        await _board_quest(db, 1, board_id=BOARD_2)
        await _board_quest(db, 2, board_id=BOARD_2, is_active=False)
        async with _api(db, ADMIN) as c:
            listed = (await c.get(f"/locations/admin/locations/{LOC_A}/boards")).json()
            assert [b["id"] for b in listed] == [BOARD, BOARD_OFF, BOARD_2]  # (sort_order, id), inactive included
            by_id = {b["id"]: b for b in listed}
            assert (by_id[BOARD_2]["quests_count"], by_id[BOARD_2]["active_quests_count"]) == (2, 1)
            assert by_id[BOARD_OFF]["is_active"] is False

            created = await c.post(f"/locations/admin/locations/{LOC_B}/boards", json={
                "name": "  Доска гильдии  ", "description": "  ", "sort_order": 5,
                "access_conditions": [{"kind": "min_level", "level": 3}]})
            assert created.status_code == 200, created.text
            board = created.json()
            assert (board["name"], board["description"], board["location_id"], board["sort_order"]) == \
                ("Доска гильдии", None, LOC_B, 5)
            assert board["access_conditions"] == [{"kind": "min_level", "level": 3, "not": False}]

            updated = await c.put(f"/locations/admin/boards/{board['id']}", json={"is_active": False})
            assert updated.status_code == 200
            assert (updated.json()["is_active"], updated.json()["name"]) == (False, "Доска гильдии")  # partial
            cleared = await c.put(f"/locations/admin/boards/{board['id']}", json={"access_conditions": None})
            assert cleared.json()["access_conditions"] is None

            deleted = await c.delete(f"/locations/admin/boards/{BOARD_2}")
            assert deleted.status_code == 200
            assert deleted.json() == {"detail": "Доска удалена", "detached_quests": 2}
        rows = (await db.execute(text("SELECT id, board_id, source_type FROM quests ORDER BY id"))).fetchall()
        assert [tuple(r) for r in rows] == [(1, None, "board"), (2, None, "board")]  # quests kept, detached

    @pytest.mark.parametrize("method, path, body", [
        ("get", f"/locations/admin/locations/{LOC_A}/boards", None),
        ("post", f"/locations/admin/locations/{LOC_A}/boards", {"name": "Д"}),
        ("put", f"/locations/admin/boards/{BOARD}", {"name": "Д"}),
        ("delete", f"/locations/admin/boards/{BOARD}", None),
    ])
    async def test_no_token_is_401(self, db, method, path, body):
        await _world(db)
        async with _api(db) as c:
            resp = await c.request(method.upper(), path, json=body)
        assert resp.status_code == 401
        assert await scalar(db, "SELECT COUNT(*) FROM quest_boards") == 4

    @pytest.mark.parametrize("who", [PLAYER, EDITOR, MODERATOR_READ, _who(9, "admin", ["quests:progress"])])
    async def test_write_needs_locations_update(self, db, who):
        await _world(db)
        async with _api(db, who) as c:
            assert (await c.post(f"/locations/admin/locations/{LOC_A}/boards", json={"name": "Д"})).status_code == 403
            assert (await c.put(f"/locations/admin/boards/{BOARD}", json={"name": "Д"})).status_code == 403
            assert (await c.delete(f"/locations/admin/boards/{BOARD}")).status_code == 403
        assert await scalar(db, "SELECT name FROM quest_boards WHERE id = :b", b=BOARD) == "Доска старосты"
        assert await scalar(db, "SELECT COUNT(*) FROM quest_boards") == 4

    async def test_list_needs_locations_read(self, db):
        await _world(db)
        async with _api(db, PLAYER) as c:
            assert (await c.get(f"/locations/admin/locations/{LOC_A}/boards")).status_code == 403
        async with _api(db, _who(4, "moderator", ["locations:update"])) as c:  # update alone does not read
            assert (await c.get(f"/locations/admin/locations/{LOC_A}/boards")).status_code == 403
        for who in (MODERATOR_READ, EDITOR):
            async with _api(db, who) as c:
                resp = await c.get(f"/locations/admin/locations/{LOC_A}/boards")
            assert resp.status_code == 200 and len(resp.json()) == 3

    @pytest.mark.parametrize("body", [
        {"name": ""},
        {"name": "    "},
        {"name": "Д" * 101},
        {"name": "Д", "description": "о" * 501},
        {"name": "Д", "sort_order": -1},
        {"name": "Д", "sort_order": 1001},
        {"name": "Д", "faction_id": 0},
        {"name": "Д", "faction_id": -3},
        {"name": "Д", "min_faction_rank_id": 2},  # a rank without a faction
        {"name": "Д", "access_conditions": [{"kind": "min_level", "level": k} for k in range(1, 12)]},
        {"name": "Д", "access_conditions": [{"kind": "no_such_kind"}]},
        {"name": "Д", "access_conditions": [{"kind": "quest_completed", "quest_id": 999}]},
        {"description": "без названия"},
    ])
    async def test_create_validation_422(self, db, body):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post(f"/locations/admin/locations/{LOC_A}/boards", json=body)
        assert resp.status_code == 422, resp.text
        assert await scalar(db, "SELECT COUNT(*) FROM quest_boards") == 4

    async def test_update_validation_and_merge(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            assert (await c.put(f"/locations/admin/boards/{BOARD}", json={"name": "   "})).status_code == 422
            assert (await c.put(f"/locations/admin/boards/{BOARD}", json={"sort_order": 5000})).status_code == 422
            # a rank on a board without a faction (merged with the stored NULL faction) -> 422
            assert (await c.put(f"/locations/admin/boards/{BOARD}",
                                json={"min_faction_rank_id": 3})).status_code == 422
            # an explicit null name is «unchanged», never a NULL in a NOT NULL column
            resp = await c.put(f"/locations/admin/boards/{BOARD}", json={"name": None, "description": "Новое"})
            assert resp.status_code == 200
            assert (resp.json()["name"], resp.json()["description"]) == ("Доска старосты", "Новое")

    @pytest.mark.parametrize("board_id", [999, -1, 0, HUGE_ID])
    async def test_unknown_negative_huge_board_ids(self, db, board_id):
        await _world(db)
        async with _api(db, ADMIN) as c:
            assert (await c.put(f"/locations/admin/boards/{board_id}", json={"name": "Д"})).status_code == 404
            assert (await c.delete(f"/locations/admin/boards/{board_id}")).status_code == 404
            assert (await c.post(f"/locations/admin/locations/{board_id}/boards",
                                 json={"name": "Д"})).status_code == 404
            assert (await c.get(f"/locations/admin/locations/{board_id}/boards")).json() == []
            assert (await c.put("/locations/admin/boards/abc", json={"name": "Д"})).status_code == 422

    async def test_injection_and_xss_stored_verbatim(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            created = (await c.post(f"/locations/admin/locations/{LOC_A}/boards",
                                    json={"name": SQLI, "description": XSS})).json()
            assert (created["name"], created["description"]) == (SQLI, XSS)
            renamed = (await c.put(f"/locations/admin/boards/{created['id']}", json={"name": SQLI_2})).json()
            assert renamed["name"] == SQLI_2
        # the tables are intact and the strings are data
        assert await scalar(db, "SELECT COUNT(*) FROM quest_boards") == 5
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0
        assert await scalar(db, "SELECT description FROM quest_boards WHERE id = :b", b=created["id"]) == XSS
        assert {"id": created["id"], "name": SQLI_2, "description": XSS} in \
            await crud.client_location_boards(db, LOC_A)

    async def test_location_delete_cascade_detaches(self, db):
        """D12: removing every board of a location (FK CASCADE on MySQL) — quests keep `source_type='board'`;
        the admin `source=none` list shows them and players never see them."""
        await _world(db)
        await _board_quest(db, 1, board_id=BOARD_FAR)
        assert await crud.delete_board(db, BOARD_FAR) == 1
        orphan = await crud.get_quests_admin(db, source="none")
        assert [q.id for q in orphan] == [1]
        assert [q.id for q in await crud.get_quests_admin(db, source="board")] == [1]  # source_type stays
        assert (await _refused(_accept(db, 1, BOARD_FAR)))[0] == 404


# ═══════════════════════════════════════════════════════════════════════════════ quest admin over HTTP

def _quest_body(**kw):
    body = {"title": "Волки у овчарни", "objectives": [], "turn_in_mode": "journal",
            "source_type": "board", "board_id": BOARD}
    body.update(kw)
    return body


class TestQuestAdminHttp:

    @pytest.mark.parametrize("patch_", [
        {"seal_color": "pink"},
        {"seal_color": "red; background:url(javascript:alert(1))"},
        {"seal_color": "#ff0000"},
        {"notice_style": "poster"},
        {"notice_style": "<b>wanted</b>"},
        {"source_type": "quest"},  # FEAT-223: 'item' / 'place' became valid sources
        {"source_type": ""},
        {"customer_text": "З" * 121},
        {"customer_npc_id": -1},
        {"customer_npc_id": 0},
        {"board_id": 0},
        {"board_id": -5},
        {"turn_in_mode": "anywhere"},
    ])
    async def test_closed_sets_and_bounds_422(self, db, patch_):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(**patch_))
        assert resp.status_code == 422, resp.text
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 0

    @pytest.mark.parametrize("style, color, effective, stored_color", [
        ("", None, "plain", None),
        ("seal", None, "seal", None),
        ("seal", "purple", "seal", "purple"),
        ("plain", "gold", "plain", "gold"),
        ("wanted", None, "wanted", None),
    ])
    async def test_notice_palette_roundtrip(self, db, style, color, effective, stored_color):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(notice_style=style, seal_color=color))
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert (body["notice_style"] or None, body["seal_color"], body["effective_notice_style"]) == \
            (style or None, stored_color, effective)

    async def test_customer_text_injection_and_xss_verbatim(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(
                title=XSS, customer_text=f"  {SQLI}  ", description=SQLI_2))
            assert resp.status_code == 200, resp.text
            qid = resp.json()["id"]
            read = (await c.get(f"/locations/admin/quests/{qid}")).json()
        assert (read["title"], read["customer_text"], read["description"]) == (XSS, SQLI, SQLI_2)
        assert await scalar(db, "SELECT COUNT(*) FROM quests") == 1
        await _gate(db)
        card = (await crud.get_board_quests(db, BOARD, CHAR))["quests"][0]
        assert (card["title"], card["customer"]["text"]) == (XSS, SQLI)

    async def test_whitespace_customer_text_becomes_null(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(customer_text="    "))
        assert resp.json()["customer_text"] is None
        await _gate(db)
        card = (await crud.get_board_quests(db, BOARD, CHAR))["quests"][0]
        assert card["customer"] == {"text": "Доска старосты", "npc_id": None, "npc_name": None}  # board name

    async def test_cross_validation_over_http_is_400(self, db):
        await _world(db)
        async with _api(db, ADMIN) as c:
            resp = await c.post("/locations/admin/quests", json=_quest_body(board_id=999))
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_SOURCE_BOARD_NOT_FOUND)
            resp = await c.post("/locations/admin/quests", json=_quest_body(source_type="npc", npc_id=NPC))
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_SOURCE_NPC_NO_BOARD)
            # merged PUT: the stored board source + a new `turn_in_mode='npc'` without an NPC -> 400
            qid = (await c.post("/locations/admin/quests", json=_quest_body())).json()["id"]
            resp = await c.put(f"/locations/admin/quests/{qid}", json={"turn_in_mode": "npc"})
            assert (resp.status_code, resp.json()["detail"]) == (400, crud.MSG_TURN_IN_BOARD_NEEDS_NPC)
            resp = await c.put(f"/locations/admin/quests/{qid}", json={"turn_in_mode": "npc", "turn_in_npc_id": NPC})
            assert resp.status_code == 200 and resp.json()["turn_in_npc_id"] == NPC
            # a stage objective of a board quest delivering without a recipient -> 400 (D13, stages too)
            resp = await c.put(f"/locations/admin/quests/{qid}", json={
                "stages": [{"title": "Этап", "is_ending": True}],
                "objectives": [{"description": "Письмо", "objective_type": "deliver", "target_id": HERB,
                                "stage_index": 0}]})
            assert (resp.status_code, resp.json().get("detail")) == (400, crud.MSG_DELIVER_NEEDS_TARGET), resp.text

    @pytest.mark.parametrize("who, status", [
        (PLAYER, 403), (EDITOR, 403), (_who(2, "moderator"), 200), (_who(1, "admin"), 200),
    ])
    async def test_quest_admin_roles(self, db, who, status):
        await _world(db)
        async with _api(db, who) as c:
            assert (await c.post("/locations/admin/quests", json=_quest_body())).status_code == status
            assert (await c.get("/locations/admin/quests", params={"board_id": BOARD})).status_code == status

    async def test_list_filters(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _board_quest(db, 2, board_id=BOARD_2)
        await _board_quest(db, 3, board_id=None)
        await quest(db, 4, active=False)
        async with _api(db, ADMIN) as c:
            ids = lambda r: [q["id"] for q in r.json()]  # noqa: E731
            assert ids(await c.get("/locations/admin/quests", params={"board_id": BOARD})) == [1]
            assert ids(await c.get("/locations/admin/quests", params={"source": "board"})) == [1, 2, 3]
            assert ids(await c.get("/locations/admin/quests", params={"source": "none"})) == [3]
            assert ids(await c.get("/locations/admin/quests", params={"source": "npc"})) == [4]
            assert (await c.get("/locations/admin/quests", params={"source": "x' OR 1=1"})).status_code == 422
            listed = {q["id"]: q for q in (await c.get("/locations/admin/quests")).json()}
        assert (listed[1]["npc_id"], listed[1]["source_type"], listed[1]["board_name"]) == \
            (None, "board", "Доска старосты")
        assert listed[3]["warnings"] == [crud.WARN_BOARD_DELETED]
        assert (listed[4]["source_type"], listed[4]["board_id"], listed[4]["board_name"]) == ("npc", None, None)


# ═══════════════════════════════════════════════════════════════════════════════ admin warnings

class TestAdminWarnings:

    async def test_switched_off_board_journal_turn_in_and_clean_quest(self, db):
        await _world(db)
        await _board_quest(db, 1, board_id=BOARD_OFF, turn_in_mode="journal")
        await _board_quest(db, 2)  # healthy board quest
        await _board_quest(db, 3, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        quests = await crud.get_quests_admin(db)
        warnings = {q["id"]: q["warnings"] for q in await crud.quest_admin_list_view(db, quests)}
        assert warnings[1] == [crud.WARN_BOARD_INACTIVE]
        assert warnings[2] == [] and warnings[3] == []
        view = schemas.QuestRead(**await crud.quest_admin_view(db, await crud.get_quest_by_id(db, 1)))
        assert view.warnings == [crud.WARN_BOARD_INACTIVE] and view.npc_id is None

    async def test_npc_quests_get_no_board_warnings(self, db):
        await _world(db)
        await quest(db, 1, active=False, turn_in_mode="npc")
        assert await crud.quest_source_warnings(db, await crud.get_quests_admin(db)) == {}


# ═══════════════════════════════════════════════════════════════════════════════ intent budget

class TestBoardIntentBudget:

    def test_edit_path_merge_does_not_double_charge(self):
        stored = [{"action_type": "board", "targets": [None]}]  # an existing targetless gate (target_ref NULL)
        requested = [{"action_type": "board", "targets": []}]
        merged = crud.merge_gate_lists(stored, requested)
        assert crud.required_symbols_for_gates(merged) == 500

    def test_board_plus_targeted_intents(self):
        gates = crud.normalize_gates("regular", [], [
            {"action_type": "board", "targets": [1, 2, 3]},
            {"action_type": "npc_dialogue", "targets": [NPC, NPC_B]},
            {"action_type": "combat", "targets": [WOLF]},
        ])
        assert gates[0] == {"action_type": "board", "targets": []}
        crud.validate_gate_shape(gates)
        assert crud.required_symbols_for_gates(gates) == 500 + 2 * 500 + 200
        with pytest.raises(HTTPException):
            main._validate_intent_post(1699, gates)
        main._validate_intent_post(1700, gates)

    def test_unknown_intent_still_refused(self):
        assert crud.normalize_gates("regular", [], [{"action_type": "boards", "targets": []}]) == []
        with pytest.raises(HTTPException) as exc:
            crud.validate_gate_shape([{"action_type": "boards", "targets": []}])
        assert exc.value.detail == "Неизвестный тип гейта"

    def test_labels_and_cost_registered(self):
        assert crud.GATE_SYMBOL_COST["board"] == 500
        assert crud.GATE_LABELS["board"] == "изучения доски"
        assert "board" in schemas.QUEST_RP_POST_INTENTS

    async def test_gate_of_another_character_does_not_open(self, db):
        await _world(db)
        await _gate(db, char=OTHER_CHAR)
        assert await crud.board_gate_open(db, CHAR, LOC_A) is False
        assert (await crud.get_board_quests(db, BOARD, CHAR))["gate_open"] is False


# ═══════════════════════════════════════════════════════════════════════════════ player board routes over HTTP

class TestPlayerBoardRoutesHttp:

    @pytest.mark.parametrize("path", [
        f"/locations/{LOC_A}/boards", f"/locations/boards/{BOARD}/quests", f"/locations/boards/{BOARD}/turn-ins",
    ])
    async def test_owner_staff_stranger_guest(self, db, path):
        await _world(db)
        await _board_quest(db, 1)
        await _gate(db)
        async with _api(db, PLAYER) as c:
            assert (await c.get(path, params={"character_id": CHAR})).status_code == 200
            assert (await c.get(path, params={"character_id": 99999})).status_code == 404
        async with _api(db, ADMIN) as c:  # staff with characters:read
            assert (await c.get(path, params={"character_id": CHAR})).status_code == 200
        async with _api(db, STRANGER) as c:  # another player's character
            resp = await c.get(path, params={"character_id": CHAR})
            assert resp.status_code == 403 and "Доска" not in resp.text and "Квест 1" not in resp.text
        async with _api(db, _who(2, "moderator")) as c:  # staff without characters:read
            assert (await c.get(path, params={"character_id": CHAR})).status_code == 403
        async with _api(db) as c:  # guest
            assert (await c.get(path, params={"character_id": CHAR})).status_code == 403
            assert (await c.get(path)).status_code == 422  # character_id required

    async def test_board_quests_payload_over_http(self, db):
        await _world(db)
        await _board_quest(db, 1, customer_text=XSS)
        await _gate(db)
        async with _api(db, PLAYER) as c:
            data = (await c.get(f"/locations/boards/{BOARD}/quests", params={"character_id": CHAR})).json()
            listing = (await c.get(f"/locations/{LOC_A}/boards", params={"character_id": CHAR})).json()
        assert data["gate_open"] is True and data["quests"][0]["customer"]["text"] == XSS
        assert data["quests"][0]["notice"]["style"] == "wanted"
        assert [b["id"] for b in listing["boards"]] == [BOARD, BOARD_2]

    @pytest.mark.parametrize("board_id", [BOARD_OFF, 999, -1, HUGE_ID])
    async def test_unknown_negative_huge_board_404(self, db, board_id):
        await _world(db)
        async with _api(db, PLAYER) as c:
            for suffix in ("quests", "turn-ins"):
                resp = await c.get(f"/locations/boards/{board_id}/{suffix}", params={"character_id": CHAR})
                assert (resp.status_code, resp.json()["detail"]) == (404, "Доска не найдена")
            resp = await c.get(f"/locations/{board_id}/boards", params={"character_id": CHAR})
            if board_id != BOARD_OFF:  # 71 is not a location id either
                assert resp.status_code == 404

    async def test_route_does_not_collide_with_location_routes(self, db):
        """`/locations/boards/{id}/quests` must not be captured by a `/{location_id}/...` route."""
        await _world(db)
        async with _api(db, PLAYER) as c:
            resp = await c.get(f"/locations/boards/{BOARD}/quests", params={"character_id": CHAR})
        assert resp.status_code == 200 and resp.json()["board"]["id"] == BOARD


# ═══════════════════════════════════════════════════════════════════════════════ accept gating (extra)

class TestAcceptGatingExtra:

    async def test_switched_off_quest_on_a_live_board(self, db):
        await _world(db)
        await _board_quest(db, 1, is_active=False)
        await _gate(db)
        assert await _refused(_accept(db, 1, BOARD)) == (404, main.MSG_QUEST_NOT_FOUND_OR_INACTIVE)

    async def test_unknown_quest_with_board_id(self, db):
        await _world(db)
        await _gate(db)
        assert (await _refused(_accept(db, 999, BOARD)))[0] == 404

    @pytest.mark.parametrize("board_id", [-1, 0, HUGE_ID])
    async def test_negative_or_huge_board_id(self, db, board_id):
        await _world(db)
        await _board_quest(db, 1)
        await quest(db, 2, [(21, "kill_mob", WOLF, 1)], active=False)  # an NPC quest
        await _gate(db)
        assert (await _refused(_accept(db, 1, board_id)))[0] == 409
        assert await _refused(_accept(db, 2, board_id)) == (409, main.MSG_TAKEN_FROM_NPC)
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_foreign_character(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _gate(db, char=OTHER_CHAR)
        # USER tries to take it for OTHER_CHAR (who stands there with the post)
        assert (await _refused(_accept(db, 1, BOARD, char=OTHER_CHAR, uid=USER)))[0] == 403
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0

    async def test_accept_over_http_foreign_and_no_token(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await _gate(db)
        async with _api(db) as c:
            assert (await c.post("/locations/quests/1/accept",
                                 json={"character_id": CHAR, "board_id": BOARD})).status_code == 401
        async with _api(db, STRANGER) as c:
            assert (await c.post("/locations/quests/1/accept",
                                 json={"character_id": CHAR, "board_id": BOARD})).status_code == 403
        async with _api(db, PLAYER) as c:
            assert (await c.post("/locations/quests/1/accept",
                                 json={"character_id": CHAR, "board_id": "abc"})).status_code == 422
            resp = await c.post("/locations/quests/1/accept", json={"character_id": CHAR, "board_id": BOARD})
        assert resp.status_code == 200 and resp.json()["detail"] == "Квест принят"

    async def test_faction_rank_text_on_a_faction_board(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET faction_id = 3, min_faction_rank_id = 7 WHERE id = :b"),
                         {"b": BOARD})
        await db.commit()
        await _board_quest(db, 1)
        await _gate(db)
        rank_gate = SimpleNamespace(gate=lambda f, r: SimpleNamespace(hidden=False, reason="Нужно звание «Страж»")
                                    if f else faction_read.OPEN_GATE)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=rank_gate)):
            assert await _refused(_accept(db, 1, BOARD)) == (403, "Нужно звание «Страж»")
            view = await crud.get_board_quests(db, BOARD, CHAR)
        assert view["board"]["locked_reason"] == "Нужно звание «Страж»" and view["quests"] == []

    async def test_secret_faction_board_accept_and_view(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET faction_id = 3 WHERE id = :b"), {"b": BOARD})
        await db.commit()
        await _board_quest(db, 1, title="Тайное поручение")
        await _gate(db)
        hidden = SimpleNamespace(gate=lambda f, r: faction_read.HIDDEN_GATE if f else faction_read.OPEN_GATE)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=hidden)):
            assert await _refused(_accept(db, 1, BOARD)) == (403, faction_read.LABEL_CLOSED)
            view = await crud.get_board_quests(db, BOARD, CHAR)
        assert view["board"]["locked_reason"] == "Закрыто" and view["quests"] == []
        assert "Тайное" not in json.dumps(_normalised(view), ensure_ascii=False)

    async def test_conditions_and_faction_both_unmet_faction_wins(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET faction_id = 3, access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "min_level", "level": 50}]', "b": BOARD})
        await db.commit()
        hidden = SimpleNamespace(gate=lambda f, r: faction_read.HIDDEN_GATE if f else faction_read.OPEN_GATE)
        with patch.object(crud.faction_read, "quest_faction_gates", AsyncMock(return_value=hidden)):
            board = (await crud.get_location_boards(db, LOC_A, CHAR))["boards"][0]
        assert board["locked_reason"] == "Закрыто"  # the level text would not leak the faction, but «Закрыто» first

    async def test_negated_condition_and_met_condition(self, db):
        await _world(db)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "min_level", "level": 5}, {"kind": "quest_completed", "quest_id": 9,'
                               ' "not": true}]', "b": BOARD})
        await db.commit()
        await quest(db, 9, active=False)
        await _board_quest(db, 1)
        await _gate(db)
        assert (await _accept(db, 1, BOARD))["detail"] == "Квест принят"  # level 10 ≥ 5, quest 9 not done

    async def test_access_not_rechecked_on_turn_in(self, db):
        """D8: a taken quest never gets stuck — the board became locked after the accept."""
        await _world(db)
        await _board_quest(db, 1, active=True)
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": '[{"kind": "min_level", "level": 50}]', "b": BOARD})
        await db.commit()
        await _complete(db, 1, board_id=BOARD)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_party_leader_elsewhere(self, db):
        await _world(db)
        await db.execute(text("INSERT INTO parties (id, name, leader_character_id) VALUES (1, 'Отряд', :l)"),
                         {"l": CHAR})
        await db.execute(text(
            "INSERT INTO party_members (party_id, character_id, user_id, is_leader, status) VALUES "
            "(1, :l, 0, 1, 'accepted'), (1, :m, 0, 0, 'accepted')"), {"l": CHAR, "m": OTHER_CHAR})
        await db.execute(text("UPDATE characters SET current_location_id = :b WHERE id = :c"), {"b": LOC_B, "c": CHAR})
        await db.commit()
        await _board_quest(db, 1, is_party=True)
        await _gate(db, char=OTHER_CHAR)  # the member is at the board with the post — does not help the leader
        assert await _refused(_accept(db, 1, BOARD)) == (403, main.MSG_BOARD_NOT_HERE)
        assert await scalar(db, "SELECT COUNT(*) FROM character_quests") == 0


# ═══════════════════════════════════════════════════════════════════════════════ turn-in gating (extra)

class TestTurnInExtra:

    async def test_deleted_board_turns_in_from_the_journal(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        await crud.delete_board(db, BOARD)
        await _complete(db, 1, gate=False)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_journal_mode_board_quest_needs_nothing(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, turn_in_mode="journal")
        await _complete(db, 1, gate=False)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_npc_mode_board_quest_at_the_npc(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, turn_in_mode="npc", turn_in_npc_id=NPC)
        assert (await _refused(_complete(db, 1, board_id=BOARD)))[0] == 409  # not at the board: at the NPC
        await _complete(db, 1, npc_id=NPC)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_npc_quest_journal_ignores_a_stray_board_id(self, db):
        await _world(db)
        await quest(db, 1, [(11, "kill_mob", WOLF, 1)], active=True)
        await _complete(db, 1, board_id=BOARD, gate=False)
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "completed"

    async def test_board_turn_in_offers_over_http_respect_owner(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        async with _api(db, PLAYER) as c:
            offers = (await c.get(f"/locations/boards/{BOARD}/turn-ins", params={"character_id": CHAR})).json()
        assert [(o["quest_id"], o["ready"], o["board_id"], o["board_name"]) for o in offers] ==             [(1, True, BOARD, "Доска старосты")]


# ═══════════════════════════════════════════════════════════════════════════════ region anchor (§3.6)

async def _reputation(db, values):
    """Real reputation reads: tables + {region_id: value} of CHAR (defaults: tiers / settings)."""
    await create_reputation_tables(db)
    for region_id, value in values.items():
        await db.execute(text("INSERT INTO character_reputation (character_id, region_id, value) VALUES (:c, :r, :v)"),
                         {"c": CHAR, "r": region_id, "v": value})
    await db.commit()


@pytest.mark.real_reputation
class TestRegionAnchor:
    """CHAR stands in LOC_A (REGION_A, value 0 = «Скиталец»); BOARD_FAR is in LOC_B (REGION_B)."""

    async def test_min_reputation_tier_judged_in_the_board_region(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 950, REGION_B: 0})  # a legend at home, a stranger at the far board
        await _board_quest(db, 1, board_id=BOARD_FAR, min_reputation_tier="trusted")
        await _board_quest(db, 2, board_id=BOARD, min_reputation_tier="trusted")
        results = await crud.quest_requirement_results(db, CHAR, [await crud.get_quest_by_id(db, 1),
                                                                   await crud.get_quest_by_id(db, 2)])
        assert [r.met for r in results[1] if r.kind == "reputation_tier"] == [False]
        assert [r.met for r in results[2] if r.kind == "reputation_tier"] == [True]

    async def test_min_reputation_tier_blocks_the_accept_at_the_board(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 0, REGION_B: 950})  # liked only in the far region
        await _board_quest(db, 1, min_reputation_tier="trusted")
        await _gate(db)
        status, detail = await _refused(_accept(db, 1, BOARD))
        assert status == 403 and "Свой человек" in detail

    async def test_orphaned_board_quest_has_no_reputation_gate(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: -700})
        await _board_quest(db, 1, board_id=None, min_reputation_tier="trusted")
        results = await crud.quest_requirement_results(db, CHAR, [await crud.get_quest_by_id(db, 1)])
        assert [r for r in results[1] if r.kind == "reputation_tier"] == []  # no anchor -> no gate, no crash

    async def test_board_access_reputation_record_without_region(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 0, REGION_B: 950})
        record = '[{"kind": "reputation_tier", "tier": "trusted"}]'
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id IN (:a, :b)"),
                         {"c": record, "a": BOARD, "b": BOARD_FAR})
        await db.commit()
        access = await crud.board_access(db, CHAR, [await crud.get_board(db, BOARD),
                                                    await crud.get_board(db, BOARD_FAR)])
        assert access[BOARD].locked is True and "Свой человек" in access[BOARD].locked_reason
        assert access[BOARD_FAR].locked is False

    async def test_board_access_reputation_record_with_explicit_region(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 0, REGION_B: 950})
        await db.execute(text("UPDATE quest_boards SET access_conditions = :c WHERE id = :b"),
                         {"c": json.dumps([{"kind": "reputation_tier", "tier": "trusted", "region_id": REGION_B}]),
                          "b": BOARD})
        await db.commit()
        access = await crud.board_access(db, CHAR, [await crud.get_board(db, BOARD)])
        assert access[BOARD].locked is False  # an explicit region wins over the board's

    async def test_reputation_fail_condition_judged_in_the_board_region(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 0, REGION_B: -700})  # «Изгой» only in the board's region
        cond = [{"kind": "reputation_tier", "tier": "watched", "not": True}]  # fails when below «На заметке»
        await _board_quest(db, 1, board_id=BOARD_FAR, active=True, fail_conditions=cond)
        await _board_quest(db, 2, board_id=BOARD, active=True, fail_conditions=cond)
        failures = await quest_failure.check_fail_conditions(db, character_id=CHAR)
        await db.commit()
        assert [f["quest_id"] for f in failures] == [1]
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 1") == "failed"
        assert await scalar(db, "SELECT status FROM character_quests WHERE id = 2") == "active"
        page = schemas.FailedQuestPage(**await crud.get_failed_quests(db, CHAR))
        assert [(i.quest_id, i.fail_reason) for i in page.items] == [(1, "condition")]

    async def test_fail_condition_texts_on_the_board_card(self, db):
        await _world(db)
        await _reputation(db, {REGION_A: 950})
        await _board_quest(db, 1, fail_conditions=[{"kind": "reputation_tier", "tier": "watched", "not": True}])
        await _gate(db)
        card = (await crud.get_board_quests(db, BOARD, CHAR))["quests"][0]
        assert len(card["fail_conditions"]) == 1 and card["fail_conditions"][0]["kind"] == "reputation_tier"

    async def test_gold_from_the_board_location_and_reputation_to_its_region(self, db):
        await _world(db)
        await _reputation(db, {})
        await _board_quest(db, 1, board_id=BOARD_FAR, active=True, turn_in_mode="journal", reward_currency=40,
                           reputation_reward=15)
        pay = AsyncMock(return_value=40)
        rep = AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(db, 1, gate=False)
        assert pay.await_args.kwargs["location_id"] == LOC_B  # the board's location, not CHAR's LOC_A
        assert rep.await_args.args[:2] == (CHAR, REGION_B)

    async def test_orphaned_board_quest_pays_from_the_character_location(self, db):
        await _world(db)
        await _reputation(db, {})
        await _board_quest(db, 1, board_id=None, active=True, turn_in_mode="journal", reward_currency=40,
                           reputation_reward=15)
        pay = AsyncMock(return_value=40)
        rep = AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(db, 1, gate=False)
        assert pay.await_args.kwargs["location_id"] == LOC_A
        assert rep.await_args.args[:2] == (CHAR, REGION_A)

    async def test_npc_quest_gold_still_from_the_giver_location(self, db):
        await _world(db)
        await _reputation(db, {})
        await quest(db, 1, [(11, "kill_mob", WOLF, 1)], npc_id=NPC_B, reward_currency=40, reputation_reward=15)
        pay = AsyncMock(return_value=40)
        rep = AsyncMock(return_value=True)
        with patch.object(crud, "pay_character", pay), patch.object(main, "_apply_quest_reputation", rep):
            await _complete(db, 1, gate=False)
        assert pay.await_args.kwargs["location_id"] == LOC_B  # NPC_B stands in LOC_B
        assert rep.await_args.args[:2] == (CHAR, REGION_B)


# ═══════════════════════════════════════════════════════════════════════════════ null-giver: journal / history

class TestNullGiverReadsHttp:

    async def test_active_completed_failed_routes(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, customer_text="Жители")
        await _board_quest(db, 2, board_id=None, active=True, turn_in_mode="journal")  # orphaned
        await _board_quest(db, 3, board_id=BOARD_OFF, active=True)  # board mode, switched-off board
        await _board_quest(db, 4)
        await completed(db, 40, 4)
        await _board_quest(db, 5)
        await db.execute(text(
            "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, failed_at, fail_reason, "
            "fail_text) VALUES (50, :c, 5, 'failed', '2026-12-01 10:00:00', '2026-12-01 11:00:00', 'admin', 'x')"),
            {"c": CHAR})
        await db.commit()
        async with _api(db, PLAYER) as c:
            active = await c.get("/locations/quests/active", params={"character_id": CHAR})
            done = await c.get("/locations/quests/completed", params={"character_id": CHAR})
            failed = await c.get("/locations/quests/failed", params={"character_id": CHAR})
        assert (active.status_code, done.status_code, failed.status_code) == (200, 200, 200)
        rows = {r["quest_id"]: r for r in active.json()}
        assert (rows[1]["npc_id"], rows[1]["board_name"], rows[1]["board_location_name"], rows[1]["customer_text"]) \
            == (None, "Доска старосты", "Застава", "Жители")
        assert (rows[1]["turn_in_mode"], rows[1]["turn_in_board_id"]) == ("board", BOARD)
        assert (rows[2]["board_id"], rows[2]["board_name"], rows[2]["turn_in_mode"]) == (None, None, "journal")
        assert rows[2]["can_turn_in_from_journal"] is True
        assert (rows[3]["turn_in_mode"], rows[3]["can_turn_in_from_journal"]) == ("journal", True)
        item = done.json()["items"][0]
        assert (item["npc_name"], item["board_name"], item["source_type"]) == (None, "Доска старосты", "board")
        assert [i["quest_id"] for i in failed.json()["items"]] == [5]


# ═══════════════════════════════════════════════════════════════════════════════ null-giver: notifications

class TestNullGiverNotifications:

    @pytest.mark.parametrize("board_id, mode", [(BOARD_OFF, "board"), (None, "board"), (BOARD, "journal")])
    async def test_ready_without_a_place(self, db, board_id, mode):
        await _world(db)
        await _board_quest(db, 1, active=True, board_id=board_id, turn_in_mode=mode)
        with patch.object(crud, "check_quest_completable", AsyncMock(return_value={"all_completed": True})):
            messages = await quest_notify.build_transition_messages(
                db, [{"character_quest_id": 1, "description": "Волк"}])
        assert [m["message"] for m in messages] == ["Задание «Квест 1» можно сдать"]

    async def test_ready_npc_mode_board_quest_names_the_npc(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, turn_in_mode="npc", turn_in_npc_id=NPC_B)
        with patch.object(crud, "check_quest_completable", AsyncMock(return_value={"all_completed": True})):
            messages = await quest_notify.build_transition_messages(
                db, [{"character_quest_id": 1, "description": "Волк"}])
        assert messages[0]["message"] == "Задание «Квест 1» можно сдать у НПС «Хранитель тропы» (Перекрёсток)"

    async def test_unlock_skips_orphans_and_respects_board_requirements(self, db):
        await _world(db)
        await quest(db, 1, active=False)
        await completed(db, 50, 1)
        await _board_quest(db, 2, board_id=None)  # orphaned — nothing to announce
        await _board_quest(db, 3, board_id=BOARD_FAR, min_level=50)  # level not met — not announced
        await _board_quest(db, 4, board_id=BOARD_FAR)
        for qid in (2, 3, 4):
            await prereq(db, qid, 1)
        with patch.object(quest_notify.faction_read, "quest_faction_gates",
                          AsyncMock(return_value=SimpleNamespace(gate=lambda *_: faction_read.OPEN_GATE))):
            messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["message"] for m in messages] == \
            ["Доступно новое задание «Квест 4» — на доске «Дальняя доска» (Перекрёсток)"]

    async def test_failure_notification_of_a_board_quest(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True)
        failures = await quest_failure.fail_rows(db, [1], quest_failure.REASON_ADMIN, "Провалено", now=crud._utcnow())
        await db.commit()
        assert [f["quest_id"] for f in failures] == [1]
        messages = await quest_notify.build_failure_messages(db, failures)
        assert [(m["quest_id"], m["kind"]) for m in messages] == [(1, quest_notify.KIND_FAILED)]
        assert messages[0]["message"].startswith("Задание «Квест 1» провалено")


# ═══════════════════════════════════════════════════════════════════════════════ NPC regression

async def _npc_scenario(db):
    """A rich NPC: available (options, items, fail condition, limit, cooldown, NPC turn-in elsewhere), locked
    (level + previous quest + party), active, completed, failed for good, switched off; another NPC's quest and a
    board quest in the same location (both must stay out of the list)."""
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create)
    db.add(models.QuestBoard(id=BOARD, location_id=LOC_A, name="Доска старосты", is_active=True))
    await db.commit()
    await quest(db, 1, [(11, "kill_mob", MOB, 3), (12, "collect", HERB, 2)], active=False,
                title="Волки задрали овец", reward_currency=50, reward_exp=20,
                reward_items=[{"item_id": HERB, "quantity": 2}], time_limit_minutes=60, retry_cooldown_minutes=30,
                fail_conditions=[{"kind": "npc_dead", "npc_id": NPC_B}], turn_in_mode="npc", turn_in_npc_id=NPC_B)
    await option(db, 1, 1, title="Золото", currency=30)
    await option(db, 2, 1, title="Кольцо", items=[{"item_id": RING, "quantity": 1}], sort=1)
    await quest(db, 2, [(21, "visit_location", LOC_B, 1)], active=False, min_level=20, is_party=True)
    await prereq(db, 2, 5)
    await quest(db, 3, [(31, "kill_mob", MOB, 2, False)])
    await quest(db, 4, [(41, "kill_mob", MOB, 1)], active=False)
    await completed(db, 40, 4)
    await quest(db, 5, [(51, "kill_mob", MOB, 1)], active=False, fail_is_final=True)
    await db.execute(text(
        "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at, failed_at, fail_reason, "
        "fail_text) VALUES (50, :c, 5, 'failed', '2026-11-30 10:00:00', '2026-12-01 10:00:00', 'condition', 'П')"),
        {"c": CHAR})
    await db.commit()
    await quest(db, 6, active=False, is_active=False)
    await quest(db, 7, [(71, "kill_mob", MOB, 1)], npc_id=NPC_B, active=False)
    await quest(db, 8, [(81, "kill_mob", MOB, 1)], npc_id=None, active=False, source_type="board", board_id=BOARD)


# Captured from the pre-FEAT-222 `crud.get_available_quests_for_npc` (git HEAD 7fe82a9, before the `_quest_cards`
# extraction) on `_npc_scenario`, JSON-normalised.
NPC_LIST_GOLDEN = [{'id': 1,
      'title': 'Волки задрали овец',
      'description': '',
      'quest_type': 'standard',
      'min_level': 1,
      'reward_currency': 50,
      'reward_exp': 20,
      'reward_items': [{'item_id': 31, 'quantity': 2, 'item_name': 'Трава', 'item_image': 'herb.png'}],
      'objectives': [{'id': 11,
                      'description': 'Цель 11',
                      'objective_type': 'kill_mob',
                      'target_count': 3,
                      'sort_order': 0},
                     {'id': 12,
                      'description': 'Цель 12',
                      'objective_type': 'collect',
                      'target_count': 2,
                      'sort_order': 1}],
      'has_stages': False,
      'stage_path': None,
      'player_status': 'available',
      'available_again_at': None,
      'min_reputation_tier': None,
      'min_fame_tier': None,
      'locked_reason': None,
      'requirements': [],
      'turn_in_mode': 'npc',
      'turn_in_npc_id': 10,
      'turn_in_npc_name': 'Хранитель тропы',
      'reward_options': [{'id': 1,
                          'title': 'Золото',
                          'sort_order': 0,
                          'reward_currency': 30,
                          'reward_exp': 0,
                          'reward_items': []},
                         {'id': 2,
                          'title': 'Кольцо',
                          'sort_order': 1,
                          'reward_currency': 0,
                          'reward_exp': 0,
                          'reward_items': [{'item_id': 33,
                                            'quantity': 1,
                                            'item_name': 'Кольцо',
                                            'item_image': 'ring.png'}]}],
      'time_limit_minutes': 60,
      'retry_cooldown_minutes': 30,
      'fail_is_final': False,
      'is_party': False,
      'is_world': False,  # FEAT-227 (additive)
      'rotates': None,  # FEAT-230 (additive)
      'reward_shadow': 0,  # FEAT-228 (additive)
      'reward_titles': [],  # FEAT-233 (additive)
      'issued_items': [], 'issued_become_stolen': False,  # FEAT-229 (additive)
      'fail_reputation_penalty': 0, 'fail_shadow_penalty': 0,
      'fail_conditions': [{'kind': 'npc_dead', 'text': 'погиб «Хранитель тропы»'}]},
     {'id': 2,
      'title': 'Квест 2',
      'description': '',
      'quest_type': 'standard',
      'min_level': 20,
      'reward_currency': 0,
      'reward_exp': 0,
      'reward_items': [],
      'objectives': [{'id': 21,
                      'description': 'Цель 21',
                      'objective_type': 'visit_location',
                      'target_count': 1,
                      'sort_order': 0}],
      'has_stages': False,
      'stage_path': None,
      'player_status': 'available',
      'available_again_at': None,
      'min_reputation_tier': None,
      'min_fame_tier': None,
      'locked_reason': 'Нужно: уровень 20; задание «Квест 5»; лидер отряда (от 2 участников)',
      'requirements': [{'kind': 'min_level', 'text': 'уровень 20', 'met': False},
                       {'kind': 'quest_completed', 'text': 'задание «Квест 5»', 'met': False,
                        'source_hint': 'Где взять: Застава — Наставник'},  # FEAT-245 (additive)
                       {'kind': 'party_leader', 'text': 'лидер отряда (от 2 участников)', 'met': False}],
      'turn_in_mode': 'journal',
      'turn_in_npc_id': None,
      'turn_in_npc_name': None,
      'reward_options': [],
      'time_limit_minutes': None,
      'retry_cooldown_minutes': None,
      'fail_is_final': False,
      'is_party': True,
      'is_world': False,  # FEAT-227 (additive)
      'rotates': None,  # FEAT-230 (additive)
      'reward_shadow': 0,  # FEAT-228 (additive)
      'reward_titles': [],  # FEAT-233 (additive)
      'issued_items': [], 'issued_become_stolen': False,  # FEAT-229 (additive)
      'fail_reputation_penalty': 0, 'fail_shadow_penalty': 0,
      'fail_conditions': []},
     {'id': 3,
      'title': 'Квест 3',
      'description': '',
      'quest_type': 'standard',
      'min_level': 1,
      'reward_currency': 0,
      'reward_exp': 0,
      'reward_items': [],
      'objectives': [{'id': 31,
                      'description': 'Цель 31',
                      'objective_type': 'kill_mob',
                      'target_count': 2,
                      'sort_order': 0}],
      'has_stages': False,
      'stage_path': None,
      'player_status': 'active',
      'available_again_at': None,
      'min_reputation_tier': None,
      'min_fame_tier': None,
      'locked_reason': None,
      'requirements': [],
      'turn_in_mode': 'journal',
      'turn_in_npc_id': None,
      'turn_in_npc_name': None,
      'reward_options': [],
      'time_limit_minutes': None,
      'retry_cooldown_minutes': None,
      'fail_is_final': False,
      'is_party': False,
      'is_world': False,  # FEAT-227 (additive)
      'rotates': None,  # FEAT-230 (additive)
      'reward_shadow': 0,  # FEAT-228 (additive)
      'reward_titles': [],  # FEAT-233 (additive)
      'issued_items': [], 'issued_become_stolen': False,  # FEAT-229 (additive)
      'fail_reputation_penalty': 0, 'fail_shadow_penalty': 0,
      'fail_conditions': []},
     {'id': 4,
      'title': 'Квест 4',
      'description': '',
      'quest_type': 'standard',
      'min_level': 1,
      'reward_currency': 0,
      'reward_exp': 0,
      'reward_items': [],
      'objectives': [{'id': 41,
                      'description': 'Цель 41',
                      'objective_type': 'kill_mob',
                      'target_count': 1,
                      'sort_order': 0}],
      'has_stages': False,
      'stage_path': None,
      'player_status': 'completed',
      'available_again_at': None,
      'min_reputation_tier': None,
      'min_fame_tier': None,
      'locked_reason': None,
      'requirements': [],
      'turn_in_mode': 'journal',
      'turn_in_npc_id': None,
      'turn_in_npc_name': None,
      'reward_options': [],
      'time_limit_minutes': None,
      'retry_cooldown_minutes': None,
      'fail_is_final': False,
      'is_party': False,
      'is_world': False,  # FEAT-227 (additive)
      'rotates': None,  # FEAT-230 (additive)
      'reward_shadow': 0,  # FEAT-228 (additive)
      'reward_titles': [],  # FEAT-233 (additive)
      'issued_items': [], 'issued_become_stolen': False,  # FEAT-229 (additive)
      'fail_reputation_penalty': 0, 'fail_shadow_penalty': 0,
      'fail_conditions': []},
     {'id': 5,
      'title': 'Квест 5',
      'description': '',
      'quest_type': 'standard',
      'min_level': 1,
      'reward_currency': 0,
      'reward_exp': 0,
      'reward_items': [],
      'objectives': [{'id': 51,
                      'description': 'Цель 51',
                      'objective_type': 'kill_mob',
                      'target_count': 1,
                      'sort_order': 0}],
      'has_stages': False,
      'stage_path': None,
      'player_status': 'failed_final',
      'available_again_at': None,
      'min_reputation_tier': None,
      'min_fame_tier': None,
      'locked_reason': None,
      'requirements': [],
      'turn_in_mode': 'journal',
      'turn_in_npc_id': None,
      'turn_in_npc_name': None,
      'reward_options': [],
      'time_limit_minutes': None,
      'retry_cooldown_minutes': None,
      'fail_is_final': True,
      'is_party': False,
      'is_world': False,  # FEAT-227 (additive)
      'rotates': None,  # FEAT-230 (additive)
      'reward_shadow': 0,  # FEAT-228 (additive)
      'reward_titles': [],  # FEAT-233 (additive)
      'issued_items': [], 'issued_become_stolen': False,  # FEAT-229 (additive)
      'fail_reputation_penalty': 0, 'fail_shadow_penalty': 0,
      'fail_conditions': []}]


class TestNpcRegression:

    async def test_npc_list_identical_to_pre_feature_output(self, db):
        await _npc_scenario(db)
        assert _normalised(await crud.get_available_quests_for_npc(db, NPC, CHAR)) == NPC_LIST_GOLDEN

    async def test_dialogue_give_quest_refuses_a_board_quest(self, db):
        await _world(db)
        await _board_quest(db, 1)
        await quest(db, 2, [(21, "kill_mob", WOLF, 1)], active=False)
        assert await _refused(main._action_give_quest(db, CHAR, NPC, {"quest_id": 1})) == \
            (400, main.MSG_ACTION_MISCONFIGURED)
        assert (await main._action_give_quest(db, CHAR, NPC, {"quest_id": 2}))["quest_id"] == 2
        assert await scalar(db, "SELECT quest_id FROM character_quests") == 2

    async def test_dialogue_editor_refuses_a_board_quest_target(self, db):
        await _world(db)
        await _board_quest(db, 1)
        with pytest.raises(HTTPException) as exc:
            await crud.validate_dialogue_action_targets(
                db, NPC, [{"action_type": "give_quest", "action_data": {"quest_id": 1}}])
        assert exc.value.status_code == 422

    async def test_npc_turn_ins_include_board_quests_turned_in_at_the_npc(self, db):
        await _world(db)
        await _board_quest(db, 1, active=True, turn_in_mode="npc", turn_in_npc_id=NPC)
        await quest(db, 2, [(21, "kill_mob", WOLF, 1)], turn_in_mode="npc")
        offers = await crud.get_npc_turn_in_offers(db, CHAR, NPC)
        assert sorted(o["quest_id"] for o in offers) == [1, 2]  # a board quest turned in at the NPC is offered

    async def test_npc_accept_http_unchanged(self, db):
        await _world(db)
        await quest(db, 1, [(11, "kill_mob", WOLF, 1)], active=False)
        async with _api(db, PLAYER) as c:
            resp = await c.post("/locations/quests/1/accept", json={"character_id": CHAR})
            assert (resp.status_code, resp.json()) == (200, {"detail": "Квест принят", "character_quest_id": 1,
                                                             "party": None, "issued_items": [], "issued_pending": False})
            again = await c.post("/locations/quests/1/accept", json={"character_id": CHAR})
        assert (again.status_code, again.json()["detail"]) == (400, crud.MSG_QUEST_ALREADY_ACCEPTED)
