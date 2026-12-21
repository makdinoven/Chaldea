"""FEAT-249 task #7 — quest leads («Зацепки»): the eligibility predicate, the sources (1 seen / 5 find /
6 unlock + discovered), the markers «!» / «?» and the derived journal (taken / missed / archive / hidden,
grouping, gendered text, never the quest title).

Runs on the FEAT-219 real-aiosqlite fixture (`quest219_sqlite`, which carries `quest_leads` and
`characters.sex`). Only the faction / world / region reads are patched where a test needs a specific answer.
"""

import json
import os
import sys
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import faction_read  # noqa: E402
import quest_leads  # noqa: E402
import quest_leads_text as lt  # noqa: E402
import quest_notify  # noqa: E402
import quest_sources  # noqa: E402
import quest_world  # noqa: E402
import reputation_read  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, MOB, NPC, NPC_B, NPC_DEAD, NPC_UNPLACED, OTHER_CHAR, REGION_A, REGION_B, completed, db,
    event_loop, prereq, quest, scalar,
)

SECRET_TITLE = "СЕКРЕТНОЕ НАЗВАНИЕ ЗАДАНИЯ"
SECRET_FACTION = 7


# ═══════════════════════════════════════════════════════════════════════════════ helpers

@pytest.fixture(autouse=True)
async def _npc_role_column(db):
    """FEAT-249: the journal reads `characters.npc_role` (role-flavoured lead texts). The shared sqlite fixture
    leaves the column out on purpose (test_region_quests adds it itself), so this module adds it."""
    await db.execute(text("ALTER TABLE characters ADD COLUMN npc_role TEXT"))
    await db.commit()
    yield


async def _q(db, qid, npc=NPC, *, objectives=(), **cols):
    """An NPC quest nobody holds (title = a secret marker unless given)."""
    cols.setdefault("title", f"{SECRET_TITLE} {qid}")
    await quest(db, qid, list(objectives), npc_id=npc, active=False, **cols)


async def _place(db, qid, location=LOC_A, **cols):
    cols.setdefault("title", f"{SECRET_TITLE} {qid}")
    await quest(db, qid, [], npc_id=None, active=False, source_type="place", place_location_id=location,
                discovery_text="Свежие следы", discovery_hidden_until_met=False, **cols)


async def _leads(db, char=CHAR):
    rows = (await db.execute(text(
        "SELECT quest_id, npc_id, location_id, source, knowledge FROM quest_leads WHERE character_id = :c "
        "ORDER BY quest_id"), {"c": char})).fetchall()
    return [tuple(r) for r in rows]


async def _put_lead(db, qid, *, char=CHAR, npc=NPC, location=LOC_A, source="seen", knowledge="knows",
                    pinned=False, hidden_at=None, age_days=0):
    stamp = crud._utcnow() - timedelta(days=age_days)
    await db.execute(text(
        "INSERT INTO quest_leads (character_id, quest_id, npc_id, location_id, source, knowledge, pinned, "
        "hidden_at, created_at, updated_at) VALUES (:c, :q, :n, :l, :s, :k, :p, :h, :t, :t)"),
        {"c": char, "q": qid, "n": npc, "l": location, "s": source, "k": knowledge, "p": int(pinned),
         "h": hidden_at, "t": stamp})
    await db.commit()


async def _ended(db, qid, status, *, days_ago=0, reason=None, cq_id=None, accepted_days_ago=30):
    """A completed / failed row with its own end moment."""
    cq_id = cq_id or qid * 100 + 50
    await _row(db, qid, status, cq_id=cq_id, accepted_days_ago=accepted_days_ago)
    column = "completed_at" if status == "completed" else "failed_at"
    await db.execute(text(f"UPDATE character_quests SET {column} = :t, fail_reason = :r WHERE id = :id"),
                     {"t": crud._utcnow() - timedelta(days=days_ago), "r": reason, "id": cq_id})
    await db.commit()


async def _status(db, qid, view="active"):
    entry = _by_quest(await quest_leads.journal(db, CHAR, view)).get(qid)
    return entry and entry["status"]


async def _row(db, qid, status="active", *, char=CHAR, cq_id=None, accepted_days_ago=0):
    accepted = crud._utcnow() - timedelta(days=accepted_days_ago)
    await db.execute(text(
        "INSERT INTO character_quests (id, character_id, quest_id, status, accepted_at) VALUES (:id, :c, :q, :s, :a)"),
        {"id": cq_id or qid * 100 + char % 100, "c": char, "q": qid, "s": status, "a": accepted})
    await db.commit()


async def _sex(db, sex, char=CHAR):
    await db.execute(text("UPDATE characters SET sex = :s WHERE id = :c"), {"s": sex, "c": char})
    await db.commit()


def _gates(hidden_factions=(), reason_factions=()):
    def gate(faction_id, _rank):
        if faction_id in hidden_factions:
            return faction_read.HIDDEN_GATE
        if faction_id in reason_factions:
            return faction_read.QuestGate(reason="Нужно звание «Рыцарь» во фракции «Орден»")
        return faction_read.OPEN_GATE
    return patch.object(faction_read, "quest_faction_gates", AsyncMock(return_value=SimpleNamespace(gate=gate)))


def _entries(journal):
    return [e for r in journal["regions"] for l in r["locations"] for e in l["entries"]]


def _by_quest(journal):
    return {e["quest_id"]: e for e in _entries(journal)}


# ═══════════════════════════════════════════════════════════════════════════════ eligibility via source 1

class TestEligibility:

    async def test_story_quest_of_an_npc_here_becomes_known(self, db):
        await _q(db, 1)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        assert await _leads(db) == [(1, NPC, LOC_A, "seen", "knows")]

    @pytest.mark.parametrize("quest_type", ["daily", "weekly", "repeatable"])
    async def test_repeatables_never(self, db, quest_type):
        await _q(db, 1, quest_type=quest_type)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []
        assert await _leads(db) == []

    async def test_hide_source_hint_never(self, db):
        await _q(db, 1, hide_source_hint=True)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_inactive_never(self, db):
        await _q(db, 1, is_active=False)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_secret_faction_only_for_members(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        with _gates(hidden_factions={SECRET_FACTION}):
            assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []
        with _gates():  # a member: the gate is open
            assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]

    async def test_faction_rank_lock_gives_an_early_lead(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        with _gates(reason_factions={SECRET_FACTION}):
            quests = await quest_leads.load_lead_quests(db, [1])
            verdicts = await quest_leads.eligible_quests(db, CHAR, quests, include_early=True)
        assert verdicts == {1: quest_leads.LeadVerdict(False, True)}

    async def test_world_closed_never(self, db):
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow())
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_dead_unique_target_never(self, db):
        await _q(db, 1)
        with patch.object(quest_world, "dead_target_quest_ids", AsyncMock(return_value={1})):
            assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    @pytest.mark.parametrize("status", ["active", "completed"])
    async def test_held_or_finished_never(self, db, status):
        await _q(db, 1)
        await _row(db, 1, status)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_level_lock_gives_an_early_lead(self, db):
        await _q(db, 1, min_level=50)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        journal = await quest_leads.journal(db, CHAR, "active")
        assert _by_quest(journal)[1]["status"] == "early"

    async def test_prereq_only_lock_gives_no_lead(self, db):
        await _q(db, 1)
        await _q(db, 2)
        await prereq(db, 2, 1)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        assert [r[0] for r in await _leads(db)] == [1]

    async def test_prereq_plus_level_lock_is_early(self, db):
        await _q(db, 1)
        await _q(db, 2, min_level=50)
        await prereq(db, 2, 1)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1, 2]

    async def test_prereq_met_after_completion(self, db):
        await _q(db, 1)
        await _q(db, 2)
        await prereq(db, 2, 1)
        await completed(db, 900, 1)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [2]

    @pytest.mark.parametrize("source_type", ["item", "personal"])
    async def test_item_and_personal_never(self, db, source_type):
        await _q(db, 1, source_type=source_type)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []
        quests = await quest_leads.load_lead_quests(db, [1])
        assert quests == []
        raw = [await db.get(quest_leads.models.Quest, 1)]
        assert await quest_leads.eligible_quests(db, CHAR, raw, include_early=True) == {}

    async def test_dead_npc_and_npc_elsewhere_never(self, db):
        await _q(db, 1, npc=NPC_DEAD)
        await _q(db, 2, npc=NPC_B)
        await _q(db, 3, npc=NPC_UNPLACED)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_second_post_is_a_no_op(self, db):
        await _q(db, 1)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        with patch.object(crud, "_quest_cards", AsyncMock(side_effect=AssertionError("no gate run"))):
            assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == []

    async def test_character_elsewhere_creates_nothing(self, db):
        """Staff may post anywhere — only where the character stands counts."""
        await _q(db, 1, npc=NPC_B)
        assert await quest_leads.record_seen_in(db, CHAR, LOC_B) == []
        assert await _leads(db) == []

    async def test_npc_character_creates_nothing(self, db):
        await _q(db, 1)
        assert await quest_leads.record_seen_in(db, NPC, LOC_A) == []

    async def test_heard_upgrades_to_knows(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, npc=NPC_B, location=LOC_B, source="rumour", knowledge="heard")
        assert await quest_leads.record_seen_in(db, CHAR, LOC_A) == [1]
        assert await _leads(db) == [(1, NPC, LOC_A, "seen", "knows")]

    async def test_knowledge_never_goes_down(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        await quest_leads.upsert_leads(db, CHAR, [{"quest_id": 1, "npc_id": NPC_B, "location_id": LOC_B,
                                                   "source": "rumour", "knowledge": "heard"}])
        await db.commit()
        assert await _leads(db) == [(1, NPC, LOC_A, "seen", "knows")]

    async def test_unknown_source_refused(self, db):
        await _q(db, 1)
        with pytest.raises(ValueError):
            await quest_leads.upsert_leads(db, CHAR, [{"quest_id": 1, "npc_id": None, "location_id": None,
                                                       "source": "'; DROP TABLE quests; --", "knowledge": "knows"}])

    async def test_leads_are_personal(self, db):
        await _q(db, 1)
        await quest_leads.record_seen_in(db, CHAR, LOC_A)
        assert await _leads(db, OTHER_CHAR) == []


# ═══════════════════════════════════════════════════════════════════════════════ source 5 — «Пройти мимо»

class TestFindSource:

    async def test_dismiss_writes_a_find_lead(self, db):
        await _place(db, 5)
        assert await quest_sources.dismiss_discovery(db, CHAR, LOC_A, 5) == {"detail": "Вы прошли мимо"}
        assert await _leads(db) == [(5, None, LOC_A, "find", "knows")]

    async def test_dismiss_survives_a_failed_lead_write(self, db):
        await _place(db, 5)
        with patch.object(quest_leads, "record_find", AsyncMock(side_effect=RuntimeError("boom"))):
            assert await quest_sources.dismiss_discovery(db, CHAR, LOC_A, 5) == {"detail": "Вы прошли мимо"}
        assert await scalar(db, "SELECT dismissed_at IS NOT NULL FROM character_quest_discoveries "
                                "WHERE character_id = :c AND quest_id = 5", c=CHAR) == 1
        assert await _leads(db) == []

    async def test_dismiss_of_a_daily_place_quest_writes_no_lead(self, db):
        await _place(db, 5, quest_type="daily")
        await quest_sources.dismiss_discovery(db, CHAR, LOC_A, 5)
        assert await _leads(db) == []


# ═══════════════════════════════════════════════════════════════════════════════ source 6 — notifications

class TestNotificationSource:

    async def test_unlock_writes_an_unlock_lead_at_the_givers_place(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_B)
        await prereq(db, 2, 1)
        await completed(db, 900, 1)
        messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["kind"] for m in messages] == ["unlocked"]
        assert await _leads(db) == [(2, NPC_B, LOC_B, "unlock", "knows")]

    async def test_discovered_writes_a_find_lead(self, db):
        await _q(db, 1)
        await _place(db, 5)
        await prereq(db, 5, 1)
        await completed(db, 900, 1)
        messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["kind"] for m in messages] == ["discovered"]
        assert await _leads(db) == [(5, None, LOC_A, "find", "knows")]

    async def test_arrival_discovery_writes_a_find_lead(self, db):
        await _place(db, 5)
        messages = await quest_notify.build_discovery_messages(db, [(CHAR, LOC_A)])
        assert [m["kind"] for m in messages] == ["discovered"]
        assert await _leads(db) == [(5, None, LOC_A, "find", "knows")]

    async def test_notifications_survive_a_failed_lead_write(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_B)
        await prereq(db, 2, 1)
        await completed(db, 900, 1)
        with patch.object(quest_leads, "record_notified", AsyncMock(side_effect=RuntimeError("boom"))):
            messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["quest_id"] for m in messages] == [2]
        assert await _leads(db) == []

    async def test_unlocked_daily_gets_a_push_but_no_lead(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_B, quest_type="daily")
        await prereq(db, 2, 1)
        await completed(db, 900, 1)
        messages = await quest_notify.build_unlock_messages(db, CHAR, 1)
        assert [m["quest_id"] for m in messages] == [2]
        assert await _leads(db) == []


# ═══════════════════════════════════════════════════════════════════════════════ markers

class TestMarkers:

    async def test_offer_only_for_a_known_ready_quest(self, db):
        await _q(db, 1)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []  # unknown: no «!» (no spoiler)
        await _put_lead(db, 1)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": True, "turn_in": None}]

    async def test_heard_gives_no_offer(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, knowledge="heard", source="rumour")
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []

    async def test_early_gives_no_offer(self, db):
        await _q(db, 1, min_level=50)
        await _put_lead(db, 1)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []

    async def test_taken_gives_no_offer(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        await _row(db, 1, "active")
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []

    async def test_several_quests_one_badge(self, db):
        await _q(db, 1)
        await _q(db, 2)
        await _put_lead(db, 1)
        await _put_lead(db, 2)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": True, "turn_in": None}]

    @pytest.mark.parametrize("quest_type", ["standard", "daily", "weekly", "repeatable"])
    async def test_turn_in_ready_and_pending_for_every_quest_type(self, db, quest_type):
        await quest(db, 1, [(11, "kill_mob", MOB, 1, True)], npc_id=NPC, turn_in_mode="npc", quest_type=quest_type)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": False, "turn_in": "ready"}]
        await db.execute(text("UPDATE character_quest_progress SET is_completed = 0, current_count = 0"))
        await db.commit()
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [
            {"npc_id": NPC, "offer": False, "turn_in": "pending"}]

    async def test_turn_in_at_another_npc_marks_that_npc(self, db):
        await quest(db, 1, [(11, "kill_mob", MOB, 1, True)], npc_id=NPC_B, turn_in_mode="npc", turn_in_npc_id=NPC)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [{"npc_id": NPC, "offer": False, "turn_in": "ready"}]
        assert await quest_leads.npc_markers(db, CHAR, LOC_B) == []

    async def test_offer_and_turn_in_on_one_npc(self, db):
        await _q(db, 2)
        await _put_lead(db, 2)
        await quest(db, 1, [(11, "kill_mob", MOB, 1, False)], npc_id=NPC, turn_in_mode="npc")
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == [
            {"npc_id": NPC, "offer": True, "turn_in": "pending"}]

    async def test_prisoner_only_inside_the_prison(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A, prison={LOC_B}) == []
        assert (await quest_leads.npc_markers(db, CHAR, LOC_A, prison={LOC_A}))[0]["offer"] is True

    async def test_dead_giver_has_no_marker(self, db):
        await _q(db, 1, npc=NPC_DEAD)
        await _put_lead(db, 1, npc=NPC_DEAD)
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []

    async def test_faction_hidden_known_quest_has_no_marker(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        await _put_lead(db, 1)
        with _gates(hidden_factions={SECRET_FACTION}):
            assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []


# ═══════════════════════════════════════════════════════════════════════════════ journal

class TestJournal:

    async def test_ready_entry_shape_and_no_title(self, db):
        await _sex(db, "female")
        await _q(db, 1)
        await _put_lead(db, 1)
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = _by_quest(journal)[1]
        assert entry["status"] == "ready" and entry["kind"] == "npc" and entry["npc_name"] == "Наставник"
        # the wording is the stable variant of (CHAR, 1, seen); the NPC has no role -> the general pool
        assert entry["text"] == lt.lead_text(source="seen", status="ready", kind="npc", character_sex="female",
                                             npc_sex=None, npc_name="Наставник", location_name="Застава",
                                             character_id=CHAR, quest_id=1)
        assert entry["text"].startswith("Застава") and "Наставник" in entry["text"]
        assert entry["status_note"] is None
        assert SECRET_TITLE not in json.dumps(journal, default=str, ensure_ascii=False)
        assert journal["counts"] == {"active": 1, "archive": 0, "hidden": 0, "unread": 0}

    @pytest.mark.parametrize("sex", ["female", "male", "genderless"])
    async def test_taken_is_derived(self, db, sex):
        note = lt.status_note("taken", sex, character_id=CHAR, quest_id=1)  # the stable variant of this lead
        await _sex(db, sex)
        await _q(db, 1)
        await _put_lead(db, 1)
        await _row(db, 1, "active")
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]
        assert entry["status"] == "taken" and entry["status_note"] == note

    @pytest.mark.parametrize("sex", ["female", "male", "genderless"])
    async def test_completed_is_done(self, db, sex):
        await _sex(db, sex)
        await _q(db, 1)
        await _put_lead(db, 1)
        await _ended(db, 1, "completed")
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]
        assert entry["status"] == "done"
        assert entry["status_note"] == lt.status_note("done", sex, character_id=CHAR, quest_id=1)
        assert entry["unread"] is False and entry["change_kind"] is None  # finishing is not «новое»

    async def test_finishing_does_not_change_the_unread_counter(self, db):
        await _q(db, 1)
        await quest_leads.upsert_leads(db, CHAR, [
            {"quest_id": 1, "npc_id": NPC, "location_id": LOC_A, "source": "seen", "knowledge": "knows"}])
        await quest_leads.mark_read(db, CHAR)
        await _ended(db, 1, "completed")
        assert (await quest_leads.unread_count(db, CHAR))["unread"] == 0
        assert (await quest_leads.journal(db, CHAR, "active"))["counts"]["unread"] == 0

    async def test_world_quest_closed_by_the_character_is_done(self, db):
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow())
        await _put_lead(db, 1)
        await _ended(db, 1, "completed")
        assert await _status(db, 1) == "done"

    async def test_world_quest_closed_by_somebody_else_is_missed(self, db):
        """FEAT-260: the character held it and was late — «опоздал(а)», not «провалил(а)»."""
        await _sex(db, "female")
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow())
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", reason="world_closed")
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]
        assert entry["status"] == "missed"
        assert entry["status_note"] in {v["female"] for v in lt.ALL_POOLS["note_missed"]}

    async def test_own_failure_of_a_world_quest_closed_later_stays_failed(self, db):
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow())
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", reason="timeout")
        assert await _status(db, 1) == "failed"

    async def test_final_failure_is_failed(self, db):
        await _q(db, 1, fail_is_final=True)
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", reason="timeout")
        assert await _status(db, 1) == "failed"

    async def test_final_flag_ignores_a_lost_party(self, db):
        await _q(db, 1, fail_is_final=True)
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", reason="party_left")
        assert await _status(db, 1) == "ready"

    async def test_retakeable_failure_returns_to_open(self, db):
        await _q(db, 1)
        await _q(db, 2, min_level=50)
        await _put_lead(db, 1, age_days=40)  # the attempt refreshed the old lead: not archived at once
        await _put_lead(db, 2)
        await _ended(db, 1, "failed", reason="timeout")
        await _ended(db, 2, "failed", reason="timeout")
        assert await _status(db, 1) == "ready" and await _status(db, 2) == "early"

    async def test_cooldown_reads_as_early_and_stays_listed(self, db):
        await _q(db, 1, retry_cooldown_minutes=60)
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", reason="timeout")
        journal = await quest_leads.journal(db, CHAR, "active")
        assert _by_quest(journal)[1]["status"] == "early" and journal["counts"]["active"] == 1
        assert _by_quest(journal)[1]["text"] == lt.lead_text(
            source="seen", status="early", kind="npc", npc_name="Наставник", location_name="Застава",
            character_id=CHAR, quest_id=1, lock_kind=lt.LOCK_OTHER,
            character_sex=await scalar(db, "SELECT sex FROM characters WHERE id = :c", c=CHAR))
        await db.execute(text("UPDATE character_quests SET failed_at = :t"),
                         {"t": crud._utcnow() - timedelta(hours=2)})
        await db.commit()
        assert await _status(db, 1) == "ready"

    async def test_abandoned_returns_to_open(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        await _row(db, 1, "abandoned")
        assert await _status(db, 1) == "ready"

    async def test_several_rows_active_then_completed_then_failure(self, db):
        await _q(db, 1, fail_is_final=True)
        await _put_lead(db, 1)
        await _ended(db, 1, "failed", days_ago=9, reason="timeout", cq_id=1)
        await _ended(db, 1, "failed", days_ago=2, reason="timeout", cq_id=2)
        assert await _status(db, 1) == "failed"  # the latest failure: not archived by the 9-day-old one
        await _ended(db, 1, "completed", cq_id=3)
        assert await _status(db, 1) == "done"
        await _row(db, 1, "active", cq_id=4)
        assert await _status(db, 1) == "taken"

    @pytest.mark.parametrize("npc", [NPC_DEAD, NPC_UNPLACED])
    async def test_missed_when_the_giver_is_dead_or_unplaced(self, db, npc):
        await _sex(db, "female")
        await _q(db, 1, npc=npc)
        await _put_lead(db, 1, npc=npc)
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]
        assert entry["status"] == "missed"
        assert entry["status_note"] == lt.status_note("missed", "female", character_id=CHAR, quest_id=1)
        assert entry["status_note"] in {v["female"] for v in lt.ALL_POOLS["note_missed"]}

    async def test_missed_when_the_world_closed_it_or_it_is_inactive(self, db):
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow())
        await _q(db, 2, is_active=False)
        await _put_lead(db, 1)
        await _put_lead(db, 2)
        entries = _by_quest(await quest_leads.journal(db, CHAR, "active"))
        assert entries[1]["status"] == "missed" and entries[2]["status"] == "missed"

    async def test_npc_coming_back_revives_the_lead(self, db):
        await _q(db, 1, npc=NPC_UNPLACED)
        await _put_lead(db, 1, npc=NPC_UNPLACED)
        assert _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]["status"] == "missed"
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :n"),
                         {"l": LOC_A, "n": NPC_UNPLACED})
        await db.commit()
        assert _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]["status"] == "ready"

    async def test_faction_hidden_is_not_listed(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        await _put_lead(db, 1)
        with _gates(hidden_factions={SECRET_FACTION}):
            journal = await quest_leads.journal(db, CHAR, "active")
        assert _entries(journal) == []
        assert journal["counts"] == {"active": 0, "archive": 0, "hidden": 0, "unread": 0}

    async def test_early_entry(self, db):
        await _q(db, 1, min_level=50)
        await _put_lead(db, 1)
        entry = _by_quest(await quest_leads.journal(db, CHAR, "active"))[1]
        assert entry["status"] == "early" and "рано" in entry["text"]

    async def test_archive_after_14_days_open(self, db):
        await _q(db, 1)
        await _q(db, 2)
        await _put_lead(db, 1, age_days=15)
        await _put_lead(db, 2, age_days=13)
        active = await quest_leads.journal(db, CHAR, "active")
        archive = await quest_leads.journal(db, CHAR, "archive")
        assert set(_by_quest(active)) == {2} and set(_by_quest(archive)) == {1}
        assert active["counts"] == {"active": 1, "archive": 1, "hidden": 0, "unread": 0}

    async def test_an_active_quest_is_never_archived(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, age_days=100)
        await _row(db, 1, "active", accepted_days_ago=90)
        assert await _status(db, 1) == "taken"

    @pytest.mark.parametrize("status", ["completed", "failed"])
    async def test_archive_7_days_after_the_end(self, db, status):  # not after the take (30 days ago)
        for qid, days in ((1, 8), (2, 6)):
            await _q(db, qid, fail_is_final=True)
            await _put_lead(db, qid, age_days=40)
            await _ended(db, qid, status, days_ago=days, reason="timeout")
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "archive"))) == {1}
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "active"))) == {2}

    async def test_archive_7_days_after_missed(self, db):
        await _q(db, 1, is_world=True, world_closed_at=crud._utcnow() - timedelta(days=8))
        await _q(db, 2, is_world=True, world_closed_at=crud._utcnow() - timedelta(days=2))
        await _put_lead(db, 1, age_days=20)
        await _put_lead(db, 2, age_days=20)
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "archive"))) == {1}
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "active"))) == {2}

    async def test_pinned_never_archived(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_DEAD)
        await _put_lead(db, 1, age_days=100, pinned=True)
        await _put_lead(db, 2, npc=NPC_DEAD, age_days=100, pinned=True)
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "active"))) == {1, 2}

    async def test_hidden_view(self, db):
        await _q(db, 1)
        await _q(db, 2)
        await _put_lead(db, 1, hidden_at=crud._utcnow())
        await _put_lead(db, 2)
        hidden = await quest_leads.journal(db, CHAR, "hidden")
        assert set(_by_quest(hidden)) == {1} and _by_quest(hidden)[1]["hidden"] is True
        assert set(_by_quest(await quest_leads.journal(db, CHAR, "active"))) == {2}
        assert hidden["counts"] == {"active": 1, "archive": 0, "hidden": 1, "unread": 0}

    async def test_hiding_keeps_the_marker(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, hidden_at=crud._utcnow())
        assert (await quest_leads.npc_markers(db, CHAR, LOC_A))[0]["offer"] is True

    async def test_grouping_and_order(self, db, monkeypatch):
        regions = {LOC_A: REGION_A, LOC_B: REGION_B}

        async def _region(session, location_id):
            return regions.get(location_id)
        monkeypatch.setattr(reputation_read, "location_region", _region)
        await _q(db, 1)
        await _q(db, 2)
        await _q(db, 3, npc=NPC_B)
        await _put_lead(db, 1, age_days=3, pinned=True)
        await _put_lead(db, 2, age_days=1)
        await _put_lead(db, 3, npc=NPC_B, location=LOC_B, age_days=2)
        journal = await quest_leads.journal(db, CHAR, "active")
        assert [r["region_name"] for r in journal["regions"]] == ["Долина", "Предгорья"]
        valley = journal["regions"][0]
        assert valley["region_id"] == REGION_A
        assert [l["location_name"] for l in valley["locations"]] == ["Застава"]
        assert [e["quest_id"] for e in valley["locations"][0]["entries"]] == [1, 2]  # pinned first

    async def test_no_region_goes_to_other_places(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        journal = await quest_leads.journal(db, CHAR, "active")  # the conftest default: no region
        assert journal["regions"][0]["region_id"] is None
        assert journal["regions"][0]["region_name"] == "Прочие места"

    async def test_place_and_board_leads(self, db):
        conn = await db.connection()
        await conn.run_sync(quest_leads.models.QuestBoard.__table__.create, checkfirst=True)
        db.add(quest_leads.models.QuestBoard(id=70, location_id=LOC_A, name="Доска старосты", is_active=True))
        await db.commit()
        await _place(db, 5)
        await quest(db, 6, [], npc_id=None, active=False, source_type="board", board_id=70, title=SECRET_TITLE)
        await _put_lead(db, 5, npc=None, source="find")
        await _put_lead(db, 6, npc=None, source="unlock")
        entries = _by_quest(await quest_leads.journal(db, CHAR, "active"))
        assert entries[5]["kind"] == "place" and entries[5]["text"] in {
            v[g].format(loc="Застава") for v in lt.ALL_POOLS["find"] for g in ("male", "female", "neutral")}
        assert entries[6]["kind"] == "board" and "доска «Доска старосты»" in entries[6]["text"]
        assert entries[5]["npc_id"] is None and entries[6]["npc_id"] is None
        await db.execute(text("UPDATE quest_boards SET is_active = 0"))
        await db.commit()
        assert _by_quest(await quest_leads.journal(db, CHAR, "active"))[6]["status"] == "missed"

    async def test_admin_journal_has_titles(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        data = await quest_leads.admin_journal(db, CHAR)
        entry = data["views"]["active"][0]["locations"][0]["entries"][0]
        assert entry["quest_title"] == f"{SECRET_TITLE} 1"

    def test_deleted_quest_cascades(self):
        fks = list(quest_leads.models.QuestLead.__table__.c.quest_id.foreign_keys)
        assert len(fks) == 1 and fks[0].ondelete == "CASCADE" and fks[0].target_fullname == "quests.id"


# ═══════════════════════════════════════════════════════════════════════════════ pin / hide

class TestUpdateLead:

    async def test_pin_hide_restore(self, db):
        await _q(db, 1)
        await _put_lead(db, 1)
        assert await quest_leads.update_lead(db, CHAR, 1, hidden=True) == {"quest_id": 1, "pinned": False,
                                                                          "hidden": True}
        assert await quest_leads.update_lead(db, CHAR, 1, hidden=False) == {"quest_id": 1, "pinned": False,
                                                                           "hidden": False}
        await quest_leads.update_lead(db, CHAR, 1, hidden=True)
        assert await quest_leads.update_lead(db, CHAR, 1, pinned=True) == {"quest_id": 1, "pinned": True,
                                                                          "hidden": False}
        assert (await quest_leads.update_lead(db, CHAR, 1, pinned=False))["pinned"] is False

    async def test_foreign_or_missing_lead_is_404(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, char=OTHER_CHAR)
        for qid in (1, 999):
            with pytest.raises(HTTPException) as exc:
                await quest_leads.update_lead(db, CHAR, qid, pinned=True)
            assert exc.value.status_code == 404 and exc.value.detail == "Зацепка не найдена"

    async def test_empty_change_is_422(self, db):
        with pytest.raises(HTTPException) as exc:
            await quest_leads.update_lead(db, CHAR, 1)
        assert exc.value.status_code == 422 and exc.value.detail == "Нечего менять"
