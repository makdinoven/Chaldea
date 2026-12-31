"""FEAT-249 stage 3 — the letter routes and the admin content over HTTP (the real app, `get_db` = the aiosqlite
session): `GET /locations/quest-letters`, `GET /locations/quest-leads/{quest_id}/letter` (sealed = no text, owner
only), the lazy letter check of `GET /locations/quest-leads`, `PUT /locations/admin/quests/lead-content` and the
quest editor fields (`POST` / `PUT /locations/admin/quests`, staff only, Russian validation), and migration 090.
"""

import importlib.util
import os
import sys
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import quest_letters  # noqa: E402
import quest_notify  # noqa: E402
import reputation_read  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, OTHER_CHAR, OTHER_USER, REGION_A, REGION_B, USER, db, event_loop, quest, scalar,
)
from test_quest_boards_qa import _api, _who  # noqa: E402

LETTER = "Приходи. — Н."
TITLE = "СЕКРЕТНОЕ НАЗВАНИЕ"
SQLI = "'; DROP TABLE quest_letters_sent; --"
XSS = "<script>alert('x')</script>"
PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")
ADMIN = _who(1, "admin", [])
MODERATOR = _who(2, "moderator", [])
EDITOR = _who(3, "editor", ["quests:read"])
REACH_5 = {"kind": "reach_level", "level": 5}
VERSIONS = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions")


@pytest.fixture(autouse=True)
async def _world(db, monkeypatch):
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
    await db.commit()

    async def _region(_session, location_id):
        return {LOC_A: REGION_A, LOC_B: REGION_B}.get(location_id)
    monkeypatch.setattr(reputation_read, "location_region", _region)
    yield


async def _letter_quest(db, qid=1, **cols):
    await quest(db, qid, [], npc_id=NPC, active=False, title=TITLE, lead_letter=LETTER, lead_letter_trigger=REACH_5,
                **cols)


# ═══════════════════════════════════════════════════════════════════════════════ player routes

class TestLetterRoutes:

    async def test_opening_the_notebook_sends_the_letter_and_publishes_it(self, db):
        await _letter_quest(db)
        published = AsyncMock()
        with patch.object(quest_notify, "publish_messages", published):
            async with _api(db, PLAYER) as c:
                r = await c.get("/locations/quest-leads", params={"character_id": CHAR})
        assert r.status_code == 200
        entries = [e for g in r.json()["regions"] for l in g["locations"] for e in l["entries"]]
        assert [(e["quest_id"], e["text"], e["letter"]) for e in entries] == [
            (1, "Запечатанное письмо от Наставник", {"sealed": True, "seal_name": "Наставник"})]
        assert published.await_args.args[0][0]["message"] == "Вам письмо от Наставник"
        assert LETTER not in r.text and TITLE not in r.text

    async def test_letters_list_and_sealed_letter(self, db):
        await _letter_quest(db)
        await quest_letters.on_journal_open(db, CHAR)
        async with _api(db, PLAYER) as c:
            listed = await c.get("/locations/quest-letters", params={"character_id": CHAR})
            one = await c.get("/locations/quest-leads/1/letter", params={"character_id": CHAR})
        assert listed.status_code == 200
        assert [(l["quest_id"], l["sealed"], l["seal_name"]) for l in listed.json()["letters"]] == [(1, True, "Наставник")]
        assert one.status_code == 200 and one.json()["sealed"] is True and one.json()["text"] is None
        assert LETTER not in listed.text + one.text

    async def test_opened_letter_has_its_text(self, db):
        await _letter_quest(db)
        await quest_letters.on_journal_open(db, CHAR)
        await db.execute(text("UPDATE quest_letters_sent SET opened_at = :t, opened_post_id = 5"),
                         {"t": "2026-12-20 10:00:00"})
        await db.commit()
        async with _api(db, PLAYER) as c:
            one = await c.get("/locations/quest-leads/1/letter", params={"character_id": CHAR})
        assert one.json()["sealed"] is False and one.json()["text"] == LETTER

    async def test_foreign_character_403_and_unknown_letter_404(self, db):
        await _letter_quest(db)
        await quest_letters.on_journal_open(db, CHAR)
        async with _api(db, STRANGER) as c:
            assert (await c.get("/locations/quest-letters", params={"character_id": CHAR})).status_code == 403
            assert (await c.get("/locations/quest-leads/1/letter", params={"character_id": CHAR})).status_code == 403
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads/77/letter", params={"character_id": CHAR})
        assert r.status_code == 404 and r.json()["detail"] == "Письмо не найдено"

    async def test_no_token_401(self, db):
        async with _api(db) as c:
            assert (await c.get("/locations/quest-letters", params={"character_id": CHAR})).status_code == 401
            assert (await c.get("/locations/quest-leads/1/letter", params={"character_id": CHAR})).status_code == 401

    @pytest.mark.parametrize("bad", [SQLI, "1 OR 1=1", XSS])
    async def test_garbage_ids_422(self, db, bad):
        async with _api(db, PLAYER) as c:
            assert (await c.get("/locations/quest-letters", params={"character_id": bad})).status_code == 422
            assert (await c.get(f"/locations/quest-leads/{bad}/letter",
                                params={"character_id": CHAR})).status_code in (404, 422)
        assert await scalar(db, "SELECT COUNT(*) FROM quest_letters_sent") == 0


# ═══════════════════════════════════════════════════════════════════════════════ admin content

class TestAdminContent:

    async def test_bulk_needs_staff(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        body = {"items": [{"quest_id": 1, "lead_hint": "Намёк"}]}
        async with _api(db, PLAYER) as c:
            assert (await c.put("/locations/admin/quests/lead-content", json=body)).status_code == 403
        async with _api(db, EDITOR) as c:
            assert (await c.put("/locations/admin/quests/lead-content", json=body)).status_code == 403
        async with _api(db) as c:
            assert (await c.put("/locations/admin/quests/lead-content", json=body)).status_code == 401
        assert await scalar(db, "SELECT lead_hint FROM quests WHERE id = 1") is None

    async def test_bulk_by_a_moderator(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        await quest(db, 2, [], npc_id=NPC, active=False)
        body = {"items": [{"quest_id": 1, "lead_hint": XSS, "lead_letter": SQLI, "lead_letter_trigger": REACH_5,
                           "after_lead_quest_ids": [2]}]}
        async with _api(db, MODERATOR) as c:
            r = await c.put("/locations/admin/quests/lead-content", json=body)
        assert r.status_code == 200 and r.json() == {"updated": 1, "quest_ids": [1]}
        assert await scalar(db, "SELECT lead_letter FROM quests WHERE id = 1") == SQLI
        assert await scalar(db, "SELECT COUNT(*) FROM quest_after_leads") == 1

    async def test_bulk_validation_in_russian(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False, quest_type="daily")
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/lead-content", json={"items": [
                {"quest_id": 1, "lead_letter": LETTER, "lead_letter_trigger": REACH_5}]})
            bad_trigger = await c.put("/locations/admin/quests/lead-content", json={"items": [
                {"quest_id": 1, "lead_letter_trigger": {"kind": "reach_level"}}]})
        assert r.status_code == 422 and r.json()["detail"].startswith("Задание #1: Письмо-зазывалка")
        assert bad_trigger.status_code == 422
        assert "Укажите уровень" in bad_trigger.text

    async def test_bulk_region_with_level(self, db):
        """FEAT-255: `enter_region` + optional `level` over the bulk route, stored and read back intact."""
        await quest(db, 1, [], npc_id=NPC, active=False)
        await quest(db, 2, [], npc_id=NPC, active=False)
        with_level = {"kind": "enter_region", "region_id": REGION_B, "level": 15}
        old_style = {"kind": "enter_region", "region_id": REGION_A}
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/lead-content", json={"items": [
                {"quest_id": 1, "lead_letter": LETTER, "lead_letter_trigger": with_level},
                {"quest_id": 2, "lead_letter": LETTER, "lead_letter_trigger": old_style}]})
            one = await c.get("/locations/admin/quests/1")
            two = await c.get("/locations/admin/quests/2")
        assert r.status_code == 200, r.text
        assert one.json()["lead_letter_trigger"] == with_level
        assert two.json()["lead_letter_trigger"] == old_style

    @pytest.mark.parametrize("level", [0, 1001, "abc", 2.5])
    async def test_bulk_region_level_validation_in_russian(self, db, level):
        await quest(db, 1, [], npc_id=NPC, active=False)
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/lead-content", json={"items": [
                {"quest_id": 1, "lead_letter": LETTER,
                 "lead_letter_trigger": {"kind": "enter_region", "region_id": REGION_B, "level": level}}]})
        assert r.status_code == 422
        assert "Уровень письма — целое число от 1 до 1000" in r.text
        assert await scalar(db, "SELECT lead_letter FROM quests WHERE id = 1") is None

    async def test_quest_editor_fields_round_trip(self, db):
        await quest(db, 2, [], npc_id=NPC, active=False)
        await quest(db, 1, [], npc_id=NPC, active=False)
        body = {"lead_hint": "  Наставник ищет помощника  ", "lead_letter": LETTER,
                "lead_letter_trigger": {"kind": "enter_region", "region_id": REGION_B},
                "after_lead_quest_ids": [2]}
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/1", json=body)
            got = await c.get("/locations/admin/quests/1")
        assert r.status_code == 200, r.text
        data = got.json()
        assert data["lead_hint"] == "Наставник ищет помощника" and data["lead_letter"] == LETTER
        assert data["lead_letter_trigger"] == {"kind": "enter_region", "region_id": REGION_B}
        assert data["after_lead_quest_ids"] == [2]
        # absent = unchanged
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/1", json={"title": "Новое"})
        assert r.json()["lead_letter"] == LETTER and r.json()["after_lead_quest_ids"] == [2]
        # a type change that breaks the letter is refused
        async with _api(db, ADMIN) as c:
            r = await c.put("/locations/admin/quests/1", json={"quest_type": "daily"})
        assert r.status_code == 422 and "Письмо-зазывалка" in r.json()["detail"]

    async def test_quest_editor_needs_staff(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        async with _api(db, PLAYER) as c:
            r = await c.put("/locations/admin/quests/1", json={"lead_hint": "x"})
        assert r.status_code == 403
        assert await scalar(db, "SELECT lead_hint FROM quests WHERE id = 1") is None

    async def test_quest_editor_errors(self, db):
        await quest(db, 1, [], npc_id=NPC, active=False)
        async with _api(db, ADMIN) as c:
            no_text = await c.put("/locations/admin/quests/1", json={"lead_letter_trigger": REACH_5})
            self_ref = await c.put("/locations/admin/quests/1", json={"after_lead_quest_ids": [1]})
            too_long = await c.put("/locations/admin/quests/1", json={"lead_hint": "x" * 301})
        assert no_text.status_code == 422 and no_text.json()["detail"] == quest_letters.MSG_LETTER_NEEDS_TEXT
        assert self_ref.status_code == 422 and "само на себя" in self_ref.json()["detail"]
        assert too_long.status_code == 422


# ═══════════════════════════════════════════════════════════════════════════════ migration 090

def _migration():
    spec = importlib.util.spec_from_file_location("mig090", os.path.join(VERSIONS, "090_quest_lead_letters.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run_migration(engine, fn_name):
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    mod = _migration()
    with engine.begin() as conn:
        mod.op = Operations(MigrationContext.configure(conn))
        getattr(mod, fn_name)()


class TestMigration090:

    def test_revision_chain(self):
        mod = _migration()
        assert mod.revision == "090_quest_lead_letters" and len(mod.revision) <= 32
        assert mod.down_revision == "089_quest_escorts"

    def test_single_head(self):
        revs, downs = set(), set()
        for name in os.listdir(VERSIONS):
            if not name.endswith(".py"):
                continue
            spec = importlib.util.spec_from_file_location(f"m90_{name[:-3]}", os.path.join(VERSIONS, name))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            revs.add(mod.revision)
            down = mod.down_revision
            downs.update(d for d in (down if isinstance(down, (tuple, list)) else (down,)) if d)
        assert revs - downs == {"097_gather_node_skill_rank"}  # FEAT-276 moved the head

    def test_up_down_up_on_sqlite(self, tmp_path):
        engine = create_engine(f"sqlite:///{tmp_path / 'm090.db'}")
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE quests (id INTEGER PRIMARY KEY, title TEXT)"))
        _run_migration(engine, "upgrade")
        insp = inspect(engine)
        assert {"lead_hint", "lead_letter", "lead_letter_trigger"} <= {c["name"] for c in insp.get_columns("quests")}
        assert {"quest_after_leads", "quest_letters_sent"} <= set(insp.get_table_names())
        assert {"ix_qal_lead"} <= {i["name"] for i in insp.get_indexes("quest_after_leads")}
        assert {"ix_qls_quest", "ix_qls_post"} <= {i["name"] for i in insp.get_indexes("quest_letters_sent")}
        fks = {fk["name"]: (fk["constrained_columns"], fk["options"].get("ondelete"))
               for fk in insp.get_foreign_keys("quest_after_leads")}
        assert fks == {"fk_qal_quest": (["quest_id"], "CASCADE"), "fk_qal_lead": (["lead_quest_id"], "CASCADE")}
        assert {c["name"] for c in insp.get_columns("quest_letters_sent")} == {
            "character_id", "quest_id", "seal_name", "sent_at", "opened_at", "opened_post_id"}
        _run_migration(engine, "upgrade")                     # a re-run changes nothing
        _run_migration(engine, "downgrade")
        insp = inspect(engine)
        assert "quest_letters_sent" not in insp.get_table_names()
        assert "lead_letter" not in {c["name"] for c in insp.get_columns("quests")}
        _run_migration(engine, "upgrade")
        assert "quest_letters_sent" in inspect(engine).get_table_names()
        engine.dispose()
