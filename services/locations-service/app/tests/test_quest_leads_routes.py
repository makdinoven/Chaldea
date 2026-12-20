"""FEAT-249 task #7 — the quest-lead routes over HTTP (the real app, `get_db` = the aiosqlite session):
`GET /locations/{id}/npc-markers`, `GET /locations/quest-leads`, `PATCH /locations/quest-leads/{quest_id}`,
`GET /locations/admin/quest-leads/{character_id}`; auth (401 / 403 / 404 / 422), the prisoner rule, the route
order (`/quest-leads` never taken for a location id), no title leak, security strings; and migration 086.
"""

import importlib.util
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import activity_lock  # noqa: E402
import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, MOB, NPC, OTHER_CHAR, OTHER_USER, USER, db, event_loop, quest,
)
from test_quest_boards_qa import _api, _who  # noqa: E402

SECRET_TITLE = "СЕКРЕТНОЕ НАЗВАНИЕ ЗАДАНИЯ"
SQLI = "'; DROP TABLE quest_leads; --"
XSS = "<script>alert('x')</script><img src=x onerror=alert(1)>"
PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")
MODERATOR = _who(2, "moderator", ["quests:progress"])
EDITOR = _who(3, "editor", ["quests:read"])
VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


@pytest.fixture(autouse=True)
async def _npc_role_column(db):
    """FEAT-249: the journal reads `characters.npc_role` (role-flavoured lead texts). The shared sqlite fixture
    leaves the column out on purpose (test_region_quests adds it itself), so this module adds it."""
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
    await db.commit()
    yield


async def _known_quest(db, qid=1, char=CHAR):
    await quest(db, qid, [], npc_id=NPC, active=False, title=SECRET_TITLE)
    now = crud._utcnow()
    await db.execute(text(
        "INSERT INTO quest_leads (character_id, quest_id, npc_id, location_id, source, knowledge, pinned, "
        "created_at, updated_at) VALUES (:c, :q, :n, :l, 'seen', 'knows', 0, :t, :t)"),
        {"c": char, "q": qid, "n": NPC, "l": LOC_A, "t": now})
    await db.commit()


# ═══════════════════════════════════════════════════════════════════════════════ markers

class TestMarkersRoute:

    async def test_owner_gets_the_markers(self, db):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": CHAR})
        assert r.status_code == 200
        assert r.json() == {"location_id": LOC_A, "markers": [{"npc_id": NPC, "offer": True, "turn_in": None}]}

    async def test_no_token_401(self, db):
        async with _api(db) as c:
            r = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": CHAR})
        assert r.status_code == 401

    async def test_foreign_character_403(self, db):
        await _known_quest(db)
        async with _api(db, STRANGER) as c:
            r = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": CHAR})
        assert r.status_code == 403

    async def test_unknown_location_404(self, db):
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/999999/npc-markers", params={"character_id": CHAR})
        assert r.status_code == 404 and r.json()["detail"] == "Локация не найдена"

    async def test_unknown_character_404(self, db):
        async with _api(db, PLAYER) as c:
            r = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": 424242})
        assert r.status_code == 404

    @pytest.mark.parametrize("bad", [SQLI, "1 OR 1=1", "", "1.5", XSS])
    async def test_garbage_character_id_422(self, db, bad):
        async with _api(db, PLAYER) as c:
            r = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": bad})
        assert r.status_code == 422
        assert await db.execute(text("SELECT COUNT(*) FROM quest_leads")) is not None  # the table is still there

    async def test_jailed_outside_the_prison_gets_nothing(self, db):
        await _known_quest(db)
        jail = AsyncMock(return_value={"reason": activity_lock.REASON_JAIL})
        with patch.object(activity_lock, "get_activity_lock", jail), \
                patch.object(main, "_prison_locations", AsyncMock(return_value={LOC_B})):
            async with _api(db, PLAYER) as c:
                outside = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": CHAR})
        with patch.object(activity_lock, "get_activity_lock", jail), \
                patch.object(main, "_prison_locations", AsyncMock(return_value={LOC_A})):
            async with _api(db, PLAYER) as c:
                inside = await c.get(f"/locations/{LOC_A}/npc-markers", params={"character_id": CHAR})
        assert outside.json()["markers"] == []
        assert inside.json()["markers"] == [{"npc_id": NPC, "offer": True, "turn_in": None}]


# ═══════════════════════════════════════════════════════════════════════════════ journal

class TestJournalRoute:

    async def test_owner_gets_the_journal_without_titles(self, db):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": CHAR})
        assert r.status_code == 200
        body = r.json()
        assert body["view"] == "active" and body["counts"] == {"active": 1, "archive": 0, "hidden": 0, "unread": 0}
        entry = body["regions"][0]["locations"][0]["entries"][0]
        assert entry["quest_id"] == 1 and entry["status"] == "ready" and entry["source"] == "seen"
        assert "quest_title" not in entry and "title" not in entry
        assert SECRET_TITLE not in r.text

    @pytest.mark.parametrize("view", ["archive", "hidden"])
    async def test_other_views(self, db, view):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": CHAR, "view": view})
        assert r.status_code == 200 and r.json()["view"] == view and r.json()["regions"] == []

    @pytest.mark.parametrize("view", ["all", SQLI, XSS, "ACTIVE", ""])
    async def test_bad_view_422(self, db, view):
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": CHAR, "view": view})
        assert r.status_code == 422

    @pytest.mark.parametrize("bad", [SQLI, "1; DELETE FROM quest_leads"])
    async def test_sqli_character_id_422_and_no_effect(self, db, bad):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": bad})
        assert r.status_code == 422
        assert (await db.execute(text("SELECT COUNT(*) FROM quest_leads"))).scalar() == 1

    async def test_foreign_character_403_and_401(self, db):
        await _known_quest(db)
        async with _api(db, STRANGER) as c:
            assert (await c.get("/locations/quest-leads", params={"character_id": CHAR})).status_code == 403
        async with _api(db) as c:
            assert (await c.get("/locations/quest-leads", params={"character_id": CHAR})).status_code == 401

    async def test_route_is_not_taken_for_a_location(self, db):
        """`/quest-leads` is declared before the `/{location_id}/…` routes."""
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": CHAR})
        assert r.status_code == 200 and "location_id" not in json.dumps(r.json().get("detail", ""))

    async def test_xss_names_are_returned_as_json_text(self, db):
        await _known_quest(db)
        await db.execute(text("UPDATE characters SET name = :n WHERE id = :id"), {"n": XSS, "id": NPC})
        await db.execute(text("UPDATE Locations SET name = :n WHERE id = :id"), {"n": XSS, "id": LOC_A})
        await db.commit()
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads", params={"character_id": CHAR})
        assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")
        entry = r.json()["regions"][0]["locations"][0]["entries"][0]
        assert entry["npc_name"] == XSS and XSS in entry["text"]  # verbatim data; React renders it as text


# ═══════════════════════════════════════════════════════════════════════════════ PATCH

class TestUpdateRoute:

    async def test_pin_and_hide(self, db):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.patch("/locations/quest-leads/1", json={"character_id": CHAR, "pinned": True})
            assert r.status_code == 200 and r.json() == {"quest_id": 1, "pinned": True, "hidden": False}
            r = await c.patch("/locations/quest-leads/1", json={"character_id": CHAR, "hidden": True})
            assert r.json() == {"quest_id": 1, "pinned": True, "hidden": True}
            hidden = await c.get("/locations/quest-leads", params={"character_id": CHAR, "view": "hidden"})
        assert hidden.json()["counts"] == {"active": 0, "archive": 0, "hidden": 1, "unread": 0}

    async def test_empty_body_422(self, db):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.patch("/locations/quest-leads/1", json={"character_id": CHAR})
        assert r.status_code == 422 and r.json()["detail"] == "Нечего менять"

    async def test_lead_of_another_character_404(self, db):
        await _known_quest(db, char=OTHER_CHAR)
        async with _api(db, PLAYER) as c:
            r = await c.patch("/locations/quest-leads/1", json={"character_id": CHAR, "pinned": True})
        assert r.status_code == 404 and r.json()["detail"] == "Зацепка не найдена"
        assert (await db.execute(text("SELECT pinned FROM quest_leads"))).scalar() == 0

    async def test_foreign_character_403(self, db):
        await _known_quest(db, char=OTHER_CHAR)
        async with _api(db, PLAYER) as c:
            r = await c.patch("/locations/quest-leads/1", json={"character_id": OTHER_CHAR, "pinned": True})
        assert r.status_code == 403

    @pytest.mark.parametrize("path", [f"/locations/quest-leads/{SQLI}", "/locations/quest-leads/1%20OR%201=1"])
    async def test_sqli_path_422(self, db, path):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.patch(path, json={"character_id": CHAR, "pinned": True})
        assert r.status_code == 422

    async def test_bad_flag_type_422(self, db):
        await _known_quest(db)
        async with _api(db, PLAYER) as c:
            r = await c.patch("/locations/quest-leads/1", json={"character_id": CHAR, "pinned": "maybe"})
        assert r.status_code == 422


# ═══════════════════════════════════════════════════════════════════════════════ admin

class TestAdminRoute:

    async def test_with_permission(self, db):
        await _known_quest(db)
        async with _api(db, MODERATOR) as c:
            r = await c.get(f"/locations/admin/quest-leads/{CHAR}")
        assert r.status_code == 200
        body = r.json()
        assert body["counts"]["active"] == 1
        assert body["views"]["active"][0]["locations"][0]["entries"][0]["quest_title"] == SECRET_TITLE

    @pytest.mark.parametrize("who", [PLAYER, EDITOR])
    async def test_without_permission_403(self, db, who):
        async with _api(db, who) as c:
            r = await c.get(f"/locations/admin/quest-leads/{CHAR}")
        assert r.status_code == 403

    async def test_no_token_401(self, db):
        async with _api(db) as c:
            assert (await c.get(f"/locations/admin/quest-leads/{CHAR}")).status_code == 401


# ═══════════════════════════════════════════════════════════════════════════════ migration 086

def _migration():
    spec = importlib.util.spec_from_file_location("mig086", os.path.join(VERSIONS, "086_quest_leads.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_UNREAD_COLUMNS = ("changed_at", "change_kind")
_ALL_TABLES = ["quest_leads", "quest_lead_reads"]


class _Inspector:
    def __init__(self, tables, indexes, fks, columns=_UNREAD_COLUMNS):
        self.tables, self.indexes, self.fks, self.columns = tables, indexes, fks, columns

    def get_columns(self, _table):
        return [{"name": n} for n in self.columns]

    def get_table_names(self):
        return list(self.tables)

    def get_indexes(self, _table):
        return [{"name": n} for n in self.indexes]

    def get_foreign_keys(self, _table):
        return [{"name": n} for n in self.fks]


class TestMigration:

    def test_revision_and_parent(self):
        mod = _migration()
        assert mod.revision == "086_quest_leads" and len(mod.revision) <= 32
        assert mod.down_revision == "085_npc_ai_custom_style"

    def test_single_head(self):
        revisions, downs = set(), set()
        for name in os.listdir(VERSIONS):
            if not name.endswith(".py"):
                continue
            spec = importlib.util.spec_from_file_location(f"m86_{name[:-3]}", os.path.join(VERSIONS, name))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            revisions.add(mod.revision)
            down = mod.down_revision
            downs.update(down if isinstance(down, (tuple, list)) else [down])
        assert revisions - downs == {"090_quest_lead_letters"}  # FEAT-249 stage 3 (090 quest lead letters) moved the head

    def test_fresh_upgrade_creates_the_index_before_the_fk(self):
        mod = _migration()
        calls = []
        op = MagicMock()
        op.create_table.side_effect = lambda name, *cols: calls.append(("table", name, cols))
        op.create_index.side_effect = lambda *a, **k: calls.append(("index",) + a)
        op.create_foreign_key.side_effect = lambda *a, **k: calls.append(("fk",) + a + (k.get("ondelete"),))
        made = _Inspector(["quest_leads"], ["ix_quest_leads_quest"], [])
        states = iter([_Inspector([], [], []), made, made, made, made])
        with patch.object(mod, "op", op), patch.object(mod, "inspect", lambda _b: next(states)):
            mod.upgrade()
        assert [c[0] for c in calls] == ["table", "fk", "table"]  # quest_leads, its FK, quest_lead_reads
        assert calls[2][1] == "quest_lead_reads"
        assert not op.add_column.called  # a fresh table already has the unread columns
        fresh_columns = {getattr(c, "name", None) for c in calls[0][2]}
        assert {"changed_at", "change_kind"} <= fresh_columns
        table = calls[0]
        index_names = [getattr(c, "name", None) for c in table[2]]
        assert "ix_quest_leads_quest" in index_names  # the backing index comes with the table, before the FK
        columns = {getattr(c, "name", None): c for c in table[2]}
        assert {"character_id", "quest_id"} == {n for n, c in columns.items() if getattr(c, "primary_key", False)}
        assert str(columns["quest_id"].type) == "BIGINT"
        assert calls[1] == ("fk", "fk_quest_leads_quest", "quest_leads", "quests", ["quest_id"], ["id"], "CASCADE")

    def test_repeat_run_is_a_no_op(self):
        mod = _migration()
        op = MagicMock()
        done = _Inspector(_ALL_TABLES, ["ix_quest_leads_quest"], ["fk_quest_leads_quest"])
        with patch.object(mod, "op", op), patch.object(mod, "inspect", lambda _b: done):
            mod.upgrade()
        assert not op.create_table.called and not op.create_index.called and not op.create_foreign_key.called
        assert not op.add_column.called

    def test_first_cut_database_gets_the_unread_state(self):
        # a database with the first cut of 086 (no unread columns, no reads table) is completed in place
        mod = _migration()
        op = MagicMock()
        first_cut = _Inspector(["quest_leads"], ["ix_quest_leads_quest"], ["fk_quest_leads_quest"], columns=())
        with patch.object(mod, "op", op), patch.object(mod, "inspect", lambda _b: first_cut):
            mod.upgrade()
        added = [c.args[1].name for c in op.add_column.call_args_list]
        assert added == ["changed_at", "change_kind"]
        assert all(c.args[0] == "quest_leads" and c.args[1].nullable for c in op.add_column.call_args_list)
        assert op.create_table.call_args[0][0] == "quest_lead_reads"

    def test_half_applied_run_adds_the_index_then_the_fk(self):
        mod = _migration()
        order = []
        op = MagicMock()
        op.create_index.side_effect = lambda *a, **k: order.append("index")
        op.create_foreign_key.side_effect = lambda *a, **k: order.append("fk")
        half = _Inspector(["quest_leads"], [], [])
        with patch.object(mod, "op", op), patch.object(mod, "inspect", lambda _b: half):
            mod.upgrade()
        assert order == ["index", "fk"]

    def test_downgrade_drops_both_tables(self):
        mod = _migration()
        op = MagicMock()
        with patch.object(mod, "op", op), patch.object(mod, "inspect", lambda _b: _Inspector(_ALL_TABLES, [], [])):
            mod.downgrade()
        assert [c.args[0] for c in op.drop_table.call_args_list] == ["quest_lead_reads", "quest_leads"]

    def test_model_matches(self):
        table = models.QuestLead.__table__
        assert [c.name for c in table.primary_key.columns] == ["character_id", "quest_id"]
        assert table.c.changed_at.nullable and table.c.change_kind.nullable
        reads = models.QuestLeadRead.__table__
        assert reads.name == "quest_lead_reads" and [c.name for c in reads.primary_key.columns] == ["character_id"]
        assert "ix_quest_leads_quest" in {i.name for i in table.indexes}
