"""FEAT-249 additions — source 7 «подсказка из условия» (a locked card's «Нужно: задание «X»» -> a lead for X),
the notebook's unread state (change kinds, counters, mark-read) and the batched account notification
(`quest_lead_notify`). Real aiosqlite (quest219_sqlite); the hooks' own sessions are pointed at the test session."""

import asyncio
import contextlib
import json
import os
import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import main  # noqa: E402
import models  # noqa: E402
import quest_lead_notify  # noqa: E402
import quest_leads  # noqa: E402
import quest_leads_text as lt  # noqa: E402
import quest_world  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, OTHER_CHAR, OTHER_USER, USER, db, event_loop, prereq, quest, scalar,
)
from test_quest_boards_qa import _api, _who  # noqa: E402

PLAYER = _who(USER, "user")
STRANGER = _who(OTHER_USER, "user")
STAFF = _who(1, "admin", ["quests:progress"])
LOCKED, REQUIRED = 1, 2
REQ_TITLE = "Старая присяга"
LOCKED_TITLE = "Секрет запертого дела"


@pytest.fixture(autouse=True)
async def _schema(db):
    """npc_role (role-flavoured texts) and quest_boards (the FEAT-245 «Где взять» read joins it)."""
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
    conn = await db.connection()
    await conn.run_sync(models.QuestBoard.__table__.create, checkfirst=True)
    await db.commit()
    yield


@contextlib.asynccontextmanager
async def _same_session(db):
    yield db


def _own_session(db):
    """Point the hooks' own sessions (`async with async_session()`) at the test session."""
    return patch.object(quest_leads, "async_session", lambda: _same_session(db))


async def _chain(db, *, required_cols=None, required_npc=NPC_B, locked_npc=NPC):
    """LOCKED (NPC, in LOC_A) needs REQUIRED (by default given by NPC_B in LOC_B)."""
    await quest(db, REQUIRED, [], npc_id=required_npc, active=False, title=REQ_TITLE, **(required_cols or {}))
    await quest(db, LOCKED, [], npc_id=locked_npc, active=False, title=LOCKED_TITLE)
    await prereq(db, LOCKED, REQUIRED)


async def _lead(db, qid=REQUIRED, char=CHAR):
    row = (await db.execute(text(
        "SELECT source, knowledge, npc_id, location_id, source_npc_id, source_quest_id, change_kind, changed_at "
        "FROM quest_leads WHERE character_id = :c AND quest_id = :q"), {"c": char, "q": qid})).first()
    return None if row is None else dict(zip(
        ("source", "knowledge", "npc_id", "location_id", "source_npc_id", "source_quest_id", "change_kind",
         "changed_at"), row))


def _entries(journal):
    return [e for r in journal["regions"] for loc in r["locations"] for e in loc["entries"]]


def _by_quest(journal):
    return {e["quest_id"]: e for e in _entries(journal)}


def _filed(journal):
    """{quest_id: location_id it is filed under}."""
    return {e["quest_id"]: loc["location_id"] for r in journal["regions"] for loc in r["locations"]
            for e in loc["entries"]}


async def _hints(db, required=None, *, location=LOC_A, seen_npc=NPC):
    out = await quest_leads.record_hints(db, CHAR, location, seen_npc, required or {REQUIRED: LOCKED})
    await db.commit()
    return out


# ═══════════════════════════════════════════════════════════════════════════════ source 7: writing

class TestHintWrite:

    async def test_variant_a_heard_lead_for_the_required_quest(self, db):
        await _chain(db)
        assert await _hints(db) == [REQUIRED]
        lead = await _lead(db)
        assert lead["source"] == "hint" and lead["knowledge"] == "heard"
        assert lead["npc_id"] == NPC_B and lead["location_id"] == LOC_A  # where the locked card was seen
        assert lead["source_npc_id"] == NPC and lead["source_quest_id"] == LOCKED
        assert lead["change_kind"] == "new"
        assert await _lead(db, LOCKED) is None  # never for the locked quest itself

    async def test_from_the_npc_list_end_to_end(self, db):
        await _chain(db)
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        assert quest_leads.locked_card_ids(cards) == [LOCKED]
        with _own_session(db):
            assert await quest_leads.record_hints_viewed(USER, CHAR, npc_id=NPC, cards=cards) == [REQUIRED]
        lead = await _lead(db)
        assert lead["location_id"] == LOC_A and lead["source_npc_id"] == NPC  # the NPC's own location

    async def test_board_access_condition_and_board_card(self, db):
        await _chain(db)
        db.add(models.QuestBoard(id=70, location_id=LOC_B, name="Доска старосты", is_active=True,
                                 access_conditions=[{"kind": "quest_completed", "quest_id": REQUIRED}]))
        await db.commit()
        summary = {"id": 70, "locked": True, "requirements": [
            {"kind": "quest_completed", "text": f"задание «{REQ_TITLE}»", "met": False}]}
        assert quest_leads.locked_board_ids([summary]) == [70]
        with _own_session(db):
            assert await quest_leads.record_hints_viewed(USER, CHAR, location_id=LOC_B, boards=[summary]) == [REQUIRED]
        lead = await _lead(db)
        assert lead["location_id"] == LOC_B and lead["source_npc_id"] is None and lead["source_quest_id"] is None

    async def test_take_condition_names_the_quest_too(self, db):
        await quest(db, REQUIRED, [], npc_id=NPC_B, active=False, title=REQ_TITLE)
        await quest(db, LOCKED, [], npc_id=NPC, active=False, title=LOCKED_TITLE,
                    take_conditions=[{"kind": "quest_completed", "quest_id": REQUIRED}])
        required = await quest_leads._required_by(db, [LOCKED], [])
        assert required == {REQUIRED: LOCKED}

    async def test_repeated_views_write_once_and_never_downgrade(self, db):
        await _chain(db)
        await _hints(db)
        first = await _lead(db)
        assert await _hints(db) == []  # the row exists: nothing written
        assert await _lead(db) == first
        # a `knows` lead (seen) stays `knows`
        await db.execute(text("UPDATE quest_leads SET knowledge = 'knows', source = 'seen'"))
        await db.commit()
        assert await _hints(db) == []
        assert (await _lead(db))["knowledge"] == "knows"
        assert await scalar(db, "SELECT COUNT(*) FROM quest_leads") == 1

    @pytest.mark.parametrize("cols", [
        {"faction_id": 7},                          # a faction quest: title masked, no «Где взять»
        {"quest_type": "repeatable"},
        {"quest_type": "daily"},
        {"is_active": False},
        {"source_type": "place", "place_location_id": LOC_B},  # a «находка» is never pointed at
        {"source_type": "item"},
        {"source_type": "personal"},
    ])
    async def test_excluded_required_quests(self, db, cols):
        await _chain(db, required_cols=cols)
        assert await _hints(db) == []
        assert await _lead(db) is None

    async def test_closed_for_the_world_is_excluded(self, db):
        await _chain(db, required_cols={"is_world": True, "world_closed_at": crud._utcnow()})
        assert await _hints(db) == []

    async def test_held_or_finished_required_quest_is_excluded(self, db):
        await _chain(db)
        db.add(models.CharacterQuest(id=500, character_id=CHAR, quest_id=REQUIRED, status="active"))
        await db.commit()
        assert await _hints(db) == []

    async def test_hidden_source_is_allowed(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        assert await _hints(db) == [REQUIRED]

    async def test_early_required_quest_is_written(self, db):
        await _chain(db, required_cols={"min_level": 50})
        assert await _hints(db) == [REQUIRED]

    async def test_npc_character_gets_nothing(self, db):
        await _chain(db)
        assert await quest_leads.record_hints(db, NPC, LOC_A, None, {REQUIRED: LOCKED}) == []

    async def test_nothing_locked_opens_no_session(self, db):
        def boom():
            raise AssertionError("no session for an unlocked list")
        with patch.object(quest_leads, "async_session", boom):
            assert await quest_leads.record_hints_viewed(USER, CHAR, npc_id=NPC, cards=[
                {"id": 5, "player_status": "available", "requirements": [{"kind": "min_level", "met": False}]},
                {"id": 6, "player_status": "active", "requirements": [{"kind": "quest_completed", "met": False}]},
            ]) == []


@pytest.mark.real_quest_leads  # the route hook itself (the conftest turns it off by default)
class TestHintOwnership:

    async def test_only_the_owner_of_the_character(self, db):
        await _chain(db)
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        with _own_session(db):
            assert await quest_leads.record_hints_viewed(OTHER_USER, CHAR, npc_id=NPC, cards=cards) == []
            assert await quest_leads.record_hints_viewed(1, CHAR, npc_id=NPC, cards=cards) == []  # staff
        assert await _lead(db) is None
        assert await _lead(db, char=OTHER_CHAR) is None

    async def test_route_hook_writes_for_the_owner_only(self, db):
        await _chain(db)
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        with _own_session(db):
            await main._record_hint_leads(None, CHAR, npc_id=NPC, cards=cards)       # a guest
            await main._record_hint_leads(STAFF, CHAR, npc_id=NPC, cards=cards)      # staff on another's char
            assert await _lead(db) is None
            await main._record_hint_leads(PLAYER, CHAR, npc_id=NPC, cards=cards)
        assert (await _lead(db))["source"] == "hint"

    async def test_route_hook_never_fails_the_view(self, db):
        async def boom(*_a, **_k):
            raise RuntimeError("db down")
        with patch.object(quest_leads, "record_hints_viewed", boom):
            await main._record_hint_leads(PLAYER, CHAR, npc_id=NPC, cards=[])  # swallowed

    async def test_route_hook_is_capped(self, db):
        async def slow(*_a, **_k):
            await asyncio.sleep(5)
        with patch.object(quest_leads, "record_hints_viewed", slow), \
                patch.object(quest_leads, "LEAD_HOOK_TIMEOUT_S", 0.1):
            await asyncio.wait_for(main._record_hint_leads(PLAYER, CHAR, npc_id=NPC, cards=[]), 2)

    @pytest.mark.real_quest_leads
    async def test_npc_quests_route_runs_the_hook(self, db):
        await _chain(db)
        with _own_session(db), patch.object(main, "_refresh_quests", AsyncMock()):
            async with _api(db, PLAYER) as c:
                r = await c.get(f"/locations/npcs/{NPC}/quests", params={"character_id": CHAR})
        assert r.status_code == 200
        assert any(card["id"] == LOCKED for card in r.json())
        assert (await _lead(db))["source"] == "hint"

    @pytest.mark.real_quest_leads
    async def test_npc_quests_route_stranger_writes_nothing(self, db):
        await _chain(db)
        with _own_session(db), patch.object(main, "_refresh_quests", AsyncMock()):
            async with _api(db, STRANGER) as c:
                r = await c.get(f"/locations/npcs/{NPC}/quests", params={"character_id": CHAR})
        assert r.status_code == 403
        assert await _lead(db) is None


# ═══════════════════════════════════════════════════════════════════════════════ source 7: reading

class TestHintJournal:

    async def test_variant_a_filed_at_the_real_giver_without_the_title(self, db):
        await _chain(db)
        await _hints(db)
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = _by_quest(journal)[REQUIRED]
        assert entry["hint"] == "where" and entry["source"] == "hint" and entry["knowledge"] == "heard"
        assert _filed(journal)[REQUIRED] == LOC_B  # NPC_B stands in LOC_B
        assert "Хранитель тропы (Перекрёсток)" in entry["text"]
        assert entry["npc_id"] == NPC_B
        dump = json.dumps(journal, default=str, ensure_ascii=False)
        assert REQ_TITLE not in dump and LOCKED_TITLE not in dump

    async def test_variant_b_names_the_title_filed_where_seen(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        await _hints(db)
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = _by_quest(journal)[REQUIRED]
        assert entry["hint"] == "unknown"
        assert f"«{REQ_TITLE}»" in entry["text"]
        assert _filed(journal)[REQUIRED] == LOC_A  # where the locked card was seen
        assert entry["npc_id"] is None and entry["npc_name"] is None  # the giver is not revealed
        assert "Хранитель тропы" not in json.dumps(journal, default=str, ensure_ascii=False)
        assert "Наставник" in entry["text"]  # who showed the locked card
        assert LOCKED_TITLE not in json.dumps(journal, default=str, ensure_ascii=False)

    async def test_dead_giver_reads_as_b_and_missed(self, db):
        await _chain(db, required_npc=NPC_DEAD)
        await quest_leads.upsert_leads(db, CHAR, [{
            "quest_id": REQUIRED, "npc_id": NPC_DEAD, "location_id": LOC_A, "source": "hint",
            "knowledge": "heard", "source_npc_id": NPC, "source_quest_id": LOCKED}])
        await db.commit()
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[REQUIRED]
        assert entry["hint"] == "unknown" and entry["status"] == "missed"

    async def test_early_required_quest(self, db):
        await _chain(db, required_cols={"min_level": 50})
        await _hints(db)
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[REQUIRED]
        assert entry["status"] == "early"

    async def test_other_sources_never_name_a_title(self, db):
        await _chain(db)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": LOCKED, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await _hints(db)
        journal = await quest_leads.journal(db, CHAR, "active")
        assert LOCKED_TITLE not in _by_quest(journal)[LOCKED]["text"]

    async def test_no_marker_for_a_heard_hint(self, db):
        await _chain(db)
        await _hints(db)
        assert await quest_leads.npc_markers(db, CHAR, LOC_B) == []  # «!» needs a post there


class TestHintUpgrade:

    async def test_b_upgrades_to_the_real_source_on_a_post(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        await _hints(db)
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_B, "c": CHAR})
        await db.commit()
        assert await quest_leads.record_seen_in(db, CHAR, LOC_B) == [REQUIRED]
        lead = await _lead(db)
        assert lead["source"] == "seen" and lead["knowledge"] == "knows" and lead["location_id"] == LOC_B
        assert lead["change_kind"] == "where"
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = _by_quest(journal)[REQUIRED]
        assert entry["hint"] is None and entry["npc_id"] == NPC_B and _filed(journal)[REQUIRED] == LOC_B
        assert REQ_TITLE not in entry["text"]
        assert await quest_leads.npc_markers(db, CHAR, LOC_B) == [{"npc_id": NPC_B, "offer": True, "turn_in": None}]

    async def test_hidden_quest_without_a_lead_is_still_not_seen(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_B, "c": CHAR})
        await db.commit()
        assert await quest_leads.record_seen_in(db, CHAR, LOC_B) == []

    async def test_unlock_push_upgrades_a_hint(self, db):
        await _chain(db)
        await _hints(db)
        assert await quest_leads.record_notified(db, CHAR, [REQUIRED]) >= 1
        await db.commit()
        lead = await _lead(db)
        assert lead["source"] == "unlock" and lead["knowledge"] == "knows" and lead["change_kind"] == "where"


# ═══════════════════════════════════════════════════════════════════════════════ unread state

async def _read(db):
    return await quest_leads.mark_read(db, CHAR)


async def _age(db, seconds=5):
    """Move every stamp into the past (the read mark must be later than the change)."""
    await db.execute(text("UPDATE quest_leads SET changed_at = :t"),
                     {"t": crud._utcnow() - timedelta(seconds=seconds)})
    await db.commit()


class TestUnread:

    async def test_new_record_is_unread_until_read(self, db):
        await _chain(db)
        await _hints(db)
        assert (await quest_leads.unread_count(db, CHAR))["unread"] == 1
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = _by_quest(journal)[REQUIRED]
        assert entry["unread"] is True and entry["change_kind"] == "new" and entry["change_note"] is None
        assert journal["counts"]["unread"] == 1 and journal["regions"][0]["unread"] == 1
        assert journal["regions"][0]["locations"][0]["unread"] == 1
        await _age(db)
        await _read(db)
        assert (await quest_leads.unread_count(db, CHAR))["unread"] == 0
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[REQUIRED]
        assert entry["unread"] is False and entry["change_kind"] is None

    async def test_upgrade_is_unread_again_with_its_kind(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        await _hints(db)
        await _age(db)
        await _read(db)
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_B, "c": CHAR})
        await db.commit()
        await quest_leads.record_seen_in(db, CHAR, LOC_B)
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[REQUIRED]
        assert entry["unread"] is True and entry["change_kind"] == "where"
        assert entry["change_note"] in {v["female"] for v in lt.CHANGE_NOTES["where"]} | \
            {v["neutral"] for v in lt.CHANGE_NOTES["where"]}

    async def test_heard_to_knows_kind(self, db):
        await quest(db, 3, [], npc_id=NPC, active=False)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 3, "npc_id": NPC, "location_id": LOC_A, "source": "rumour", "knowledge": "heard"}])
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 3, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await db.commit()
        assert (await _lead(db, 3))["change_kind"] == "knows"

    async def test_unlock_of_a_known_quest_marks_ready(self, db):
        await quest(db, 3, [], npc_id=NPC, active=False)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 3, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await db.commit()
        await _age(db)
        assert await quest_leads.record_notified(db, CHAR, [3]) == 1
        await db.commit()
        assert (await _lead(db, 3))["change_kind"] == "ready"

    async def test_hidden_records_do_not_count(self, db):
        await _chain(db)
        await _hints(db)
        await db.execute(text("UPDATE quest_leads SET hidden_at = :t"), {"t": crud._utcnow()})
        await db.commit()
        assert (await quest_leads.unread_count(db, CHAR))["unread"] == 0
        journal = await quest_leads.journal(db, CHAR, "hidden")
        assert journal["counts"]["unread"] == 0 and _entries(journal)[0]["unread"] is False

    async def test_read_mark_is_per_character(self, db):
        await _chain(db)
        await _hints(db)
        await quest_leads.mark_read(db, OTHER_CHAR)
        assert (await quest_leads.unread_count(db, CHAR))["unread"] == 1
        await _age(db)
        await _read(db)
        await _read(db)  # the second read updates the same row
        assert await scalar(db, "SELECT COUNT(*) FROM quest_lead_reads WHERE character_id = :c", c=CHAR) == 1


class TestMissed:

    async def test_world_close_marks_untaken_leads_missed(self, db):
        await quest(db, 3, [], npc_id=NPC, active=False, is_world=True)
        for char in (CHAR, OTHER_CHAR):
            await quest_leads.upsert_leads(db, char, [
                {"quest_id": 3, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        db.add(models.CharacterQuest(id=600, character_id=OTHER_CHAR, quest_id=3, status="active"))  # took it
        await db.commit()
        await _age(db)
        assert await quest_leads.mark_missed(db, 3) == [CHAR]
        await db.commit()
        assert (await _lead(db, 3))["change_kind"] == "missed"
        assert (await _lead(db, 3, char=OTHER_CHAR))["change_kind"] == "new"  # the taker: no «опоздала»

    async def test_world_close_hook_schedules_and_never_breaks(self, db, request):
        await quest(db, 3, [], npc_id=NPC, active=False, is_world=True)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 3, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await db.commit()
        await quest_world._leads_missed(db, 3, crud._utcnow())
        assert request.node.lead_notify_scheduled == [CHAR]
        with patch.object(quest_leads, "mark_missed", AsyncMock(side_effect=RuntimeError("boom"))):
            await quest_world._leads_missed(db, 3, crud._utcnow())  # swallowed

    async def test_close_points_call_the_hook(self):
        import inspect
        source = inspect.getsource(quest_world.close_turn_in) + inspect.getsource(quest_world._close_target_gone)
        assert source.count("_leads_missed(") == 2


# ═══════════════════════════════════════════════════════════════════════════════ routes

class TestUnreadRoutes:

    async def test_unread_and_read_for_the_owner(self, db):
        await _chain(db)
        await _hints(db)
        await _age(db)
        async with _api(db, PLAYER) as c:
            r = await c.get("/locations/quest-leads/unread", params={"character_id": CHAR})
            assert r.status_code == 200 and r.json() == {"character_id": CHAR, "unread": 1}
            r = await c.post("/locations/quest-leads/read", json={"character_id": CHAR})
            assert r.status_code == 200 and r.json()["unread"] == 0
            r = await c.get("/locations/quest-leads/unread", params={"character_id": CHAR})
            assert r.json()["unread"] == 0

    @pytest.mark.parametrize("who,code", [(None, 401), (STRANGER, 403)])
    async def test_foreign_or_anonymous(self, db, who, code):
        await _chain(db)
        await _hints(db)
        async with _api(db, who) as c:
            assert (await c.get("/locations/quest-leads/unread", params={"character_id": CHAR})).status_code == code
            assert (await c.post("/locations/quest-leads/read", json={"character_id": CHAR})).status_code == code
        assert await scalar(db, "SELECT COUNT(*) FROM quest_lead_reads") == 0

    @pytest.mark.parametrize("bad", ["1 OR 1=1", "'; DROP TABLE quest_leads; --", ""])
    async def test_injection_like_ids_422(self, db, bad):
        async with _api(db, PLAYER) as c:
            assert (await c.get("/locations/quest-leads/unread", params={"character_id": bad})).status_code == 422
            assert (await c.post("/locations/quest-leads/read", json={"character_id": bad})).status_code == 422
        assert await scalar(db, "SELECT COUNT(*) FROM quest_leads") == 0

    async def test_journal_route_carries_the_unread_fields(self, db):
        await _chain(db, required_cols={"hide_source_hint": True})
        await _hints(db)
        async with _api(db, PLAYER) as c:
            body = (await c.get("/locations/quest-leads", params={"character_id": CHAR})).json()
        entry = _entries(body)[0]
        assert entry["unread"] is True and entry["change_kind"] == "new" and entry["hint"] == "unknown"
        assert body["counts"]["unread"] == 1 and body["regions"][0]["unread"] == 1


# ═══════════════════════════════════════════════════════════════════════════════ notification

class TestNotifyText:

    @pytest.mark.parametrize("new,upd,expected", [
        (1, 0, "В записной книжке новая запись"),
        (0, 1, "В записной книжке обновилась запись"),
        (2, 0, "В записной книжке 2 новые записи"),
        (5, 0, "В записной книжке 5 новых записей"),
        (21, 0, "В записной книжке 21 новая запись"),
        (11, 0, "В записной книжке 11 новых записей"),
        (3, 1, "В записной книжке 3 новые записи и 1 обновление"),
        (0, 4, "В записной книжке 4 обновления"),
        (1, 12, "В записной книжке 1 новая запись и 12 обновлений"),
        (0, 0, None),
    ])
    def test_plural_forms(self, new, upd, expected):
        assert quest_lead_notify.message_text(new, upd) == expected


class TestNotifySend:

    async def _send(self, db, since):
        publish = AsyncMock()
        with patch.object(quest_lead_notify, "async_session", lambda: _same_session(db)), \
                patch.object(quest_lead_notify.rabbitmq_publisher, "publish_notification", publish):
            message = await quest_lead_notify.send(CHAR, since)
        return message, publish

    async def test_one_message_counts_the_window(self, db):
        since = crud._utcnow() - timedelta(seconds=1)
        for qid in (3, 4, 5):
            await quest(db, qid, [], npc_id=NPC, active=False)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": q, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}
            for q in (3, 4)])
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 5, "npc_id": NPC, "location_id": LOC_A, "source": "rumour", "knowledge": "heard"}])
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 5, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await db.commit()
        message, publish = await self._send(db, since)
        assert message == "В записной книжке 2 новые записи и 1 обновление"
        args, kwargs = publish.call_args
        assert args == (USER, message)
        assert kwargs["category"] == "leads" and kwargs["ws_type"] == "quest_update"
        assert kwargs["ws_data"] == {"character_id": CHAR, "kind": "leads", "new": 2, "updated": 1}

    async def test_taking_a_quest_sends_nothing(self, db):
        await _chain(db)
        await _hints(db)
        await _age(db, 120)
        since = crud._utcnow() - timedelta(seconds=1)
        db.add(models.CharacterQuest(id=700, character_id=CHAR, quest_id=REQUIRED, status="active"))  # taken
        await db.commit()
        message, publish = await self._send(db, since)
        assert message is None and not publish.called
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[REQUIRED]
        assert entry["status"] == "taken" and entry["change_kind"] == "new"  # the take stamped nothing

    async def test_old_or_hidden_changes_are_not_counted(self, db):
        await _chain(db)
        await _hints(db)
        await _age(db, 120)
        message, publish = await self._send(db, crud._utcnow() - timedelta(seconds=60))
        assert message is None and not publish.called


class TestNotifyBatching:

    @pytest.fixture(autouse=True)
    def _clean(self):
        quest_lead_notify.reset()
        yield
        quest_lead_notify.reset()

    @pytest.mark.real_lead_notify
    async def test_many_changes_one_send_per_window(self, db):
        send = AsyncMock()
        with patch.object(quest_lead_notify, "NOTIFY_WINDOW_S", 0.05), patch.object(quest_lead_notify, "send", send):
            quest_lead_notify.schedule([CHAR])
            quest_lead_notify.schedule([CHAR, CHAR])
            quest_lead_notify.schedule([OTHER_CHAR])
            await asyncio.sleep(0.3)
        assert sorted(c.args[0] for c in send.call_args_list) == [CHAR, OTHER_CHAR]
        # a later change opens a new window, counted from the end of the previous one
        with patch.object(quest_lead_notify, "NOTIFY_WINDOW_S", 0.05), patch.object(quest_lead_notify, "send", send):
            quest_lead_notify.schedule([CHAR])
            await asyncio.sleep(0.3)
        char_calls = [c.args for c in send.call_args_list if c.args[0] == CHAR]
        assert len(char_calls) == 2 and char_calls[1][1] >= char_calls[0][1]

    @pytest.mark.real_lead_notify
    async def test_send_failure_is_swallowed(self, db):
        with patch.object(quest_lead_notify, "NOTIFY_WINDOW_S", 0.01), \
                patch.object(quest_lead_notify, "send", AsyncMock(side_effect=RuntimeError("mq down"))):
            quest_lead_notify.schedule([CHAR])
            await asyncio.sleep(0.2)
        assert not quest_lead_notify._windows

    @pytest.mark.real_lead_notify
    def test_no_running_loop_is_a_no_op(self):
        quest_lead_notify.schedule([CHAR])
        assert not quest_lead_notify._windows

    async def test_writers_schedule_the_character(self, db, request):
        await _chain(db)
        cards = await crud.get_available_quests_for_npc(db, NPC, CHAR)
        with _own_session(db):
            await quest_leads.record_hints_viewed(USER, CHAR, npc_id=NPC, cards=cards)
        assert request.node.lead_notify_scheduled == [CHAR]
        # a repeated view writes nothing and schedules nothing
        with _own_session(db):
            await quest_leads.record_hints_viewed(USER, CHAR, npc_id=NPC, cards=cards)
        assert request.node.lead_notify_scheduled == [CHAR]
