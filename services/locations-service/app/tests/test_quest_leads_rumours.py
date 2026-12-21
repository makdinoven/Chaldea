"""FEAT-249 stage 2 — rumours from AI NPCs («слухи», lead source 2), the innkeeper role, and the «рано» wording
by lock kind.

* `quest_leads.rumour_candidates` on the FEAT-219 real-aiosqlite fixture: radius by role (own + neighbours;
  guards / innkeepers — the whole region), the shared lead gates (repeatables, «Скрыть, где берут», secret
  factions, held / finished, «рано», chain), the speaker's own quests, known / heard leads, one per giver, the cap
  and the order, prisoners.
* `quest_leads.record_rumour`: `heard` / `rumour` with the teller; never downgrades `knows`.
* the AI pipeline (`npc_ai.handle_post`, the FEAT-246 fake-LLM harness): the `<слухи>` block, `[зацепка N]`
  validated against the list of THIS reply, stripped from the post, the lead write + the batched notification.
* `npc_ai_prompts`: the rumour rule lives in the non-editable RULES (prod overrides the style), tag parsing,
  `validate` passes a tagged reply.
* `quest_leads_text`: rumour records (≥ 8 wordings, gendered, never the title) and «рано» per lock kind.
"""

import os
import re
import string
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import crud  # noqa: E402
import faction_read  # noqa: E402
import npc_ai  # noqa: E402
import npc_ai_context  # noqa: E402
import npc_ai_prompts as prompts  # noqa: E402
import quest_leads  # noqa: E402
import quest_leads_text as lt  # noqa: E402
import quest_letters  # noqa: E402
import quest_notify  # noqa: E402
import reputation_read  # noqa: E402
from quest219_sqlite import (  # noqa: E402,F401  (db / event_loop are fixtures)
    CHAR, LOC_A, LOC_B, NPC, NPC_B, NPC_DEAD, OTHER_CHAR, REGION_A, REGION_B, completed, db, event_loop,
    prereq, quest,
)

TITLE = "СЕКРЕТНОЕ НАЗВАНИЕ"
SECRET_FACTION = 7
LOC_C, LOC_D = 3, 4                       # LOC_C: region A, not a neighbour of LOC_A; LOC_D: region B
SPEAKER, INNKEEPER, GUARD = 20, 21, 22    # AI NPCs at LOC_A
GIVER_C, GIVER_D = 23, 24                 # givers at LOC_C / LOC_D
REGIONS = {LOC_A: REGION_A, LOC_B: REGION_B, LOC_C: REGION_A, LOC_D: REGION_B}


# ═══════════════════════════════════════════════════════════════════════════════ world

@pytest.fixture(autouse=True)
async def _world(db):
    """Roles, neighbours (A ↔ B), two more locations (C in region A, D in region B), speakers and givers."""
    for sql in (
        "ALTER TABLE characters ADD COLUMN npc_role TEXT",
        "CREATE TABLE IF NOT EXISTS LocationNeighbors (id INTEGER PRIMARY KEY AUTOINCREMENT, location_id INTEGER, "
        "neighbor_id INTEGER, energy_cost INTEGER NOT NULL DEFAULT 0, is_auto_arrow INTEGER NOT NULL DEFAULT 0)",
        f"INSERT INTO LocationNeighbors (location_id, neighbor_id) VALUES ({LOC_A}, {LOC_B}), ({LOC_B}, {LOC_A})",
        f"INSERT INTO Locations (id, name, region_id) VALUES ({LOC_C}, 'Мельница', {REGION_A}), "
        f"({LOC_D}, 'Каменоломня', {REGION_B})",
        f"INSERT INTO characters (id, name, is_npc, current_location_id, npc_status, npc_role, sex) VALUES "
        f"({SPEAKER}, 'Гретхен', 1, {LOC_A}, 'alive', 'merchant', 'female'), "
        f"({INNKEEPER}, 'Ганс', 1, {LOC_A}, 'alive', 'innkeeper', 'male'), "
        f"({GUARD}, 'Ульрих', 1, {LOC_A}, 'alive', 'guard', 'male'), "
        f"({GIVER_C}, 'Мельник', 1, {LOC_C}, 'alive', 'hunter', 'male'), "
        f"({GIVER_D}, 'Каменщик', 1, {LOC_D}, 'alive', 'blacksmith', 'male')",
    ):
        await db.execute(text(sql))
    await db.commit()
    yield


@pytest.fixture()
def regions(monkeypatch):
    async def _region(session, location_id):
        return REGIONS.get(location_id)
    monkeypatch.setattr(reputation_read, "location_region", _region)


async def _q(db, qid, npc=NPC, **cols):
    cols.setdefault("title", f"{TITLE} {qid}")
    await quest(db, qid, [], npc_id=npc, active=False, **cols)
    await db.execute(text("UPDATE quests SET description = :d WHERE id = :q"),
                     {"d": f"Нужно разогнать волков у мельницы. {TITLE} {qid} — дело срочное.", "q": qid})
    await db.commit()


async def _speaker(db, npc_id=SPEAKER):
    row = (await db.execute(text("SELECT id, npc_role, current_location_id FROM characters WHERE id = :i"),
                            {"i": npc_id})).mappings().first()
    return dict(row)


async def _rumours(db, npc_id=SPEAKER, **kw):
    return await quest_leads.rumour_candidates(db, CHAR, await _speaker(db, npc_id), **kw)


async def _ids(db, npc_id=SPEAKER, **kw):
    return [r.quest_id for r in await _rumours(db, npc_id, **kw)]


async def _put_lead(db, qid, knowledge, source="seen", npc=NPC):
    now = crud._utcnow()
    await db.execute(text(
        "INSERT INTO quest_leads (character_id, quest_id, npc_id, location_id, source, knowledge, pinned, "
        "created_at, updated_at) VALUES (:c, :q, :n, :l, :s, :k, 0, :t, :t)"),
        {"c": CHAR, "q": qid, "n": npc, "l": LOC_A, "s": source, "k": knowledge, "t": now})
    await db.commit()


async def _leads(db):
    rows = (await db.execute(text(
        "SELECT quest_id, npc_id, location_id, source, knowledge, source_npc_id FROM quest_leads "
        "WHERE character_id = :c ORDER BY quest_id"), {"c": CHAR})).fetchall()
    return [tuple(r) for r in rows]


def _gates(hidden_factions=(), reason_factions=()):
    def gate(faction_id, _rank):
        if faction_id in hidden_factions:
            return faction_read.HIDDEN_GATE
        if faction_id in reason_factions:
            return faction_read.QuestGate(reason="Нужно звание «Рыцарь» во фракции «Орден»")
        return faction_read.OPEN_GATE
    return patch.object(faction_read, "quest_faction_gates", AsyncMock(return_value=SimpleNamespace(gate=gate)))


# ═══════════════════════════════════════════════════════════════════════════════ eligibility

class TestRumourEligibility:

    async def test_quest_of_another_npc_here_is_a_rumour(self, db):
        await _q(db, 1)
        [r] = await _rumours(db)
        assert (r.quest_id, r.npc_id, r.npc_name, r.location_id, r.location_name, r.distance) == \
            (1, NPC, "Наставник", LOC_A, "Застава", quest_leads.DIST_HERE)

    async def test_own_quests_are_never_rumours(self, db):
        await _q(db, 1, npc=SPEAKER)
        assert await _ids(db) == []
        assert await _ids(db, INNKEEPER) == [1]  # another NPC may tell it

    @pytest.mark.parametrize("quest_type", ["daily", "weekly", "repeatable"])
    async def test_repeatables_never(self, db, quest_type):
        await _q(db, 1, quest_type=quest_type)
        assert await _ids(db) == []

    async def test_hide_source_hint_never(self, db):
        await _q(db, 1, hide_source_hint=True)
        assert await _ids(db) == []

    async def test_hide_source_hint_never_even_with_a_lead_row(self, db):
        await _q(db, 1, hide_source_hint=True)
        await _put_lead(db, 1, "heard", source="hint")
        assert await _ids(db) == []

    async def test_secret_faction_only_for_members(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        with _gates(hidden_factions={SECRET_FACTION}):
            assert await _ids(db) == []
        with _gates():  # a member: the gate is open
            assert await _ids(db) == [1]

    async def test_faction_rank_lock_is_not_a_rumour(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        with _gates(reason_factions={SECRET_FACTION}):
            assert await _ids(db) == []

    async def test_only_takeable_now(self, db):
        await _q(db, 1, min_level=50)   # «рано»
        await _q(db, 2)
        await _q(db, 3)
        await prereq(db, 3, 2)          # chain-locked
        assert await _ids(db) == [2]

    async def test_reputation_gate_of_the_giver_excludes(self, db):
        await _q(db, 1)
        with patch.object(reputation_read, "npc_gate_failure", AsyncMock(return_value="Нужна репутация")):
            assert await _ids(db) == []

    @pytest.mark.parametrize("status", ["active", "completed"])
    async def test_held_or_finished_never(self, db, status):
        await _q(db, 1)
        await db.execute(text("INSERT INTO character_quests (id, character_id, quest_id, status) "
                              "VALUES (77, :c, 1, :s)"), {"c": CHAR, "s": status})
        await db.commit()
        assert await _ids(db) == []

    async def test_known_lead_never_heard_lead_last(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_B)
        await _q(db, 3, npc=INNKEEPER)
        await _put_lead(db, 1, "knows")
        await _put_lead(db, 2, "heard", source="rumour", npc=NPC_B)
        # 1 known -> out; 2 already heard -> after the fresh 3 (although 2's giver is a neighbour, 3 is here)
        assert await _ids(db) == [3, 2]
        await _q(db, 4, npc=GUARD)
        assert await _ids(db) == [3, 4, 2]

    async def test_dead_giver_never(self, db):
        await _q(db, 1, npc=NPC_DEAD)
        assert await _ids(db) == []

    async def test_board_and_place_quests_never(self, db):
        await quest(db, 1, [], npc_id=None, active=False, source_type="place", place_location_id=LOC_A,
                    title=TITLE, discovery_text="следы", discovery_hidden_until_met=False)
        assert await _ids(db) == []

    async def test_inactive_and_world_closed_never(self, db):
        await _q(db, 1, is_active=False)
        await _q(db, 2, is_world=True, world_closed_at=crud._utcnow())
        assert await _ids(db) == []

    async def test_prisoner_hears_nothing(self, db):
        await _q(db, 1)
        await db.execute(text("UPDATE characters SET jailed_until = :t WHERE id = :c"),
                         {"t": crud._utcnow().replace(year=2099), "c": CHAR})
        await db.commit()
        assert await _ids(db) == []

    async def test_npc_listener_or_unknown_character(self, db):
        await _q(db, 1)
        assert await quest_leads.rumour_candidates(db, NPC_B, await _speaker(db)) == []
        assert await quest_leads.rumour_candidates(db, 99999, await _speaker(db)) == []

    async def test_speaker_without_location(self, db):
        await _q(db, 1)
        speaker = await _speaker(db)
        speaker["current_location_id"] = None
        assert await quest_leads.rumour_candidates(db, CHAR, speaker) == []


class TestRumourRadius:

    async def _seed(self, db):
        await _q(db, 1)                  # here (LOC_A)
        await _q(db, 2, npc=NPC_B)       # neighbour (LOC_B, region B)
        await _q(db, 3, npc=GIVER_C)     # region A, not a neighbour
        await _q(db, 4, npc=GIVER_D)     # region B, not a neighbour

    async def test_ordinary_npc_hears_here_and_neighbours(self, db, regions):
        await self._seed(db)
        rumours = await _rumours(db)
        assert [(r.quest_id, r.distance) for r in rumours] == [(1, quest_leads.DIST_HERE),
                                                              (2, quest_leads.DIST_NEIGHBOUR)]

    @pytest.mark.parametrize("npc_id", [INNKEEPER, GUARD])
    async def test_innkeeper_and_guard_hear_the_whole_region(self, db, regions, npc_id):
        await self._seed(db)
        rumours = await _rumours(db, npc_id)
        # here, the neighbour (even in another region), the rest of region A — never region B's far corner
        assert [(r.quest_id, r.distance) for r in rumours] == [(1, quest_leads.DIST_HERE),
                                                              (2, quest_leads.DIST_NEIGHBOUR),
                                                              (3, quest_leads.DIST_REGION)]
        assert rumours[2].location_name == "Мельница"

    async def test_region_roles(self):
        assert quest_leads.RUMOUR_REGION_ROLES == {"guard", "innkeeper"}

    async def test_region_walk_through_districts_and_parents(self, db):
        await db.execute(text("INSERT INTO Districts (id, name, region_id) VALUES (9, 'Квартал', :r)"),
                         {"r": REGION_A})
        await db.execute(text("INSERT INTO Locations (id, name, district_id) VALUES (5, 'Рынок', 9)"))
        await db.execute(text("INSERT INTO Locations (id, name, parent_id) VALUES (6, 'Лавка', 5)"))
        await db.commit()
        assert await quest_leads.region_location_ids(db, REGION_A) == {LOC_A, LOC_C, 5, 6}
        assert await quest_leads.region_location_ids(db, REGION_B) == {LOC_B, LOC_D}


class TestRumourCapAndOrder:

    async def test_cap_nearest_first_then_id(self, db, regions):
        givers = []
        for i in range(7):  # seven more givers: 3 here, 2 neighbours, 2 in region A
            npc_id = 40 + i
            loc = (LOC_A, LOC_A, LOC_A, LOC_B, LOC_B, LOC_C, LOC_C)[i]
            await db.execute(text("INSERT INTO characters (id, name, is_npc, current_location_id, npc_status) "
                                  "VALUES (:i, :n, 1, :l, 'alive')"), {"i": npc_id, "n": f"Житель {i}", "l": loc})
            givers.append(npc_id)
        await db.commit()
        for i, npc_id in enumerate(givers):
            await _q(db, 100 - i, npc=npc_id)  # descending ids: the order must come from the distance first
        rumours = await _rumours(db, INNKEEPER)
        assert len(rumours) == quest_leads.RUMOUR_MAX == 5
        assert [r.distance for r in rumours] == [0, 0, 0, 1, 1]
        assert [r.quest_id for r in rumours] == [98, 99, 100, 96, 97]
        assert await _ids(db, INNKEEPER) == [r.quest_id for r in rumours]  # deterministic

    async def test_one_rumour_per_giver(self, db):
        await _q(db, 1, min_level=50)  # the giver's first quest is «рано» -> its next takeable one is used
        await _q(db, 2)
        await _q(db, 3)
        assert await _ids(db) == [2]

    async def test_limit_argument(self, db):
        await _q(db, 1)
        await _q(db, 2, npc=NPC_B)
        assert await _ids(db, limit=1) == [1]


# ═══════════════════════════════════════════════════════════════════════════════ gist (never the title)

class TestRumourGist:

    def test_first_sentence_without_the_title(self):
        gist = quest_leads.rumour_gist("Волчья тропа", "<p>Прогнать волков с «Волчьей тропы»: волчья тропа "
                                       "заросла. Потом второе предложение.</p>")
        assert "Потом" not in gist and "<p>" not in gist
        assert "волчья тропа" not in gist.lower()

    def test_title_removed_case_insensitive_and_empty_quotes_dropped(self):
        gist = quest_leads.rumour_gist("Тайна маяка", "Смотритель просит разгадать «ТАЙНА МАЯКА» до шторма.")
        assert gist == "Смотритель просит разгадать до шторма."

    def test_hint_field_wins(self):
        assert quest_leads.rumour_gist("Т", "Описание длинное достаточно.", "Ищет охотника на волков") == \
            "Ищет охотника на волков"

    def test_too_little_left_or_empty(self):
        assert quest_leads.rumour_gist("Волки", "Волки!") == ""
        assert quest_leads.rumour_gist("Т", "") == ""
        assert quest_leads.rumour_gist("Т", None) == ""

    def test_long_text_is_clipped_on_a_word(self):
        gist = quest_leads.rumour_gist("Т", "слово " * 80)
        assert len(gist) <= quest_leads.RUMOUR_GIST_MAX and gist.endswith("…")

    async def test_candidates_never_carry_the_title(self, db):
        await _q(db, 1)
        [r] = await _rumours(db)
        assert TITLE not in r.gist and r.gist == "Нужно разогнать волков у мельницы."


# ═══════════════════════════════════════════════════════════════════════════════ record_rumour

def _rumour(qid=1, npc=NPC, loc=LOC_A):
    return quest_leads.Rumour(qid, npc, "Наставник", loc, "Застава", 0, "гист")


class TestRecordRumour:

    async def test_new_heard_lead_with_the_teller(self, db):
        await _q(db, 1)
        assert await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER) == 1
        await db.commit()
        assert await _leads(db) == [(1, NPC, LOC_A, "rumour", "heard", INNKEEPER)]
        change = (await db.execute(text("SELECT change_kind FROM quest_leads"))).scalar()
        assert change == "new"  # -> unread + the batched notification

    async def test_never_downgrades_knows(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, "knows")
        assert await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER) == 0
        await db.commit()
        assert await _leads(db) == [(1, NPC, LOC_A, "seen", "knows", None)]

    async def test_repeated_rumour_changes_nothing(self, db):
        await _q(db, 1)
        await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER)
        assert await quest_leads.record_rumour(db, CHAR, _rumour(), GUARD) == 0
        await db.commit()
        assert (await _leads(db))[0][5] == INNKEEPER

    async def test_rumour_never_gives_the_marker(self, db):
        await _q(db, 1)
        await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER)
        await db.commit()
        assert await quest_leads.npc_markers(db, CHAR, LOC_A) == []  # heard -> no «!»

    async def test_later_post_upgrades_to_knows(self, db):
        await _q(db, 1)
        await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER)
        await db.commit()
        await quest_leads.record_seen_in(db, CHAR, LOC_A)
        assert (await _leads(db))[0][3:5] == ("seen", "knows")

    async def test_closed_meanwhile_writes_nothing(self, db):
        await _q(db, 1, is_active=False)
        assert await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER) == 0
        assert await _leads(db) == []


# ═══════════════════════════════════════════════════════════════════════════════ journal

class TestRumourJournal:

    async def test_rumour_entry_names_teller_and_giver_never_the_title(self, db, regions):
        await _q(db, 1, npc=NPC_B)
        await quest_leads.record_rumour(db, CHAR, _rumour(npc=NPC_B, loc=LOC_B), INNKEEPER)
        await db.commit()
        journal = await quest_leads.journal(db, CHAR, "active")
        [region] = journal["regions"]
        assert region["region_name"] == "Предгорья"  # filed under the giver's place
        [entry] = region["locations"][0]["entries"]
        assert (entry["source"], entry["knowledge"], entry["status"]) == ("rumour", "heard", "ready")
        assert "Ганс" in entry["text"] and "Застава" in entry["text"]           # who told it, where
        assert "Хранитель тропы" in entry["text"] and "Перекрёсток" in entry["text"]  # who / where to go
        assert TITLE not in str(journal)
        assert entry["unread"] is True

    async def test_rumour_texts_spread_and_follow_the_gender(self, db):
        await _q(db, 1)
        await quest_leads.record_rumour(db, CHAR, _rumour(), INNKEEPER)
        await db.commit()
        for sex, verb in (("male", "услышал"), ("female", "услышала")):
            await db.execute(text("UPDATE characters SET sex = :s WHERE id = :c"), {"s": sex, "c": CHAR})
            await db.commit()
            entry = (await quest_leads.journal(db, CHAR, "active"))["regions"][0]["locations"][0]["entries"][0]
            idx = lt.variant_index(CHAR, 1, lt.SOURCE_RUMOUR, len(lt.ALL_POOLS["rumour"]))
            assert entry["text"] == lt.ALL_POOLS["rumour"][idx][sex].format(
                who="Ганс", where="Застава", npc="Наставник", loc="Застава", pron="этого жителя")


class TestEarlyLockKindInJournal:

    async def _early_text(self, db):
        entry = (await quest_leads.journal(db, CHAR, "active"))["regions"][0]["locations"][0]["entries"][0]
        assert entry["status"] == "early"
        return entry["text"]

    async def test_level_lock_keeps_the_experience_wording(self, db):
        await _q(db, 1, min_level=50)
        await _put_lead(db, 1, "knows")
        assert await self._early_text(db) in {
            v["neutral"].format(loc="Застава", npc="Наставник", pron="этого жителя") for v in lt.ALL_POOLS[
                "seen_npc_early"]}

    async def test_faction_lock_speaks_of_the_faction(self, db):
        await _q(db, 1, faction_id=SECRET_FACTION)
        await _put_lead(db, 1, "knows")
        with _gates(reason_factions={SECRET_FACTION}):
            text_ = await self._early_text(db)
        assert any(v["neutral"] in text_ for v in lt.EARLY_WHY[lt.LOCK_FACTION])
        assert "опыта" not in text_ and "окрепну" not in text_

    async def test_npc_reputation_gate_speaks_of_reputation(self, db):
        await _q(db, 1)
        await _put_lead(db, 1, "knows")
        with patch.object(reputation_read, "npc_gate_failure", AsyncMock(return_value="Нужна репутация")):
            text_ = await self._early_text(db)
        assert any(v["neutral"] in text_ for v in lt.EARLY_WHY[lt.LOCK_REPUTATION])


# ═══════════════════════════════════════════════════════════════════════════════ lock kind (pure)

def _card(*reqs, locked=None):
    requirements = [{"kind": k, "met": met, "text": t} for k, met, t in reqs]
    return {"player_status": "available", "requirements": requirements, "locked_reason": locked}


def _locked(*texts):
    return "Нужно: " + "; ".join(texts)


class TestLockKind:

    def test_level(self):
        card = _card(("min_level", False, "уровень 50"), locked=_locked("уровень 50"))
        assert quest_leads.lock_kind(card) == lt.LOCK_LEVEL

    def test_reputation_and_fame(self):
        rep = _card(("reputation_tier", False, "репутация"), locked=_locked("репутация"))
        fame = _card(("fame_tier", False, "слава"), locked=_locked("слава"))
        assert quest_leads.lock_kind(rep) == lt.LOCK_REPUTATION
        assert quest_leads.lock_kind(fame) == lt.LOCK_FAME

    def test_reputation_beats_level_when_both_fail(self):
        card = _card(("min_level", False, "уровень"), ("reputation_tier", False, "репутация"),
                     locked=_locked("уровень", "репутация"))
        assert quest_leads.lock_kind(card) == lt.LOCK_REPUTATION

    def test_faction_gate_text_in_front(self):
        card = _card(("min_level", True, "уровень"), locked="Нужно звание «Рыцарь» во фракции «Орден»")
        assert quest_leads.lock_kind(card) == lt.LOCK_FACTION

    def test_npc_gate_is_reputation(self):
        assert quest_leads.lock_kind(_card(), npc_gate="Нужна репутация") == lt.LOCK_REPUTATION

    def test_other_conditions(self):
        card = _card(("has_item", False, "предмет"), locked=_locked("предмет"))
        assert quest_leads.lock_kind(card) == lt.LOCK_OTHER

    def test_chain_plus_level_is_level(self):
        card = _card(("quest_completed", False, "задание «X»"), ("min_level", False, "уровень"),
                     locked=_locked("задание «X»", "уровень"))
        assert quest_leads.lock_kind(card) == lt.LOCK_LEVEL

    def test_locked_reason_normalisation_matches_quest_requirements(self):
        from quest_requirements import locked_reason
        assert locked_reason([SimpleNamespace(text="a", met=False), SimpleNamespace(text="b", met=False)]) == \
            _locked("a", "b")


# ═══════════════════════════════════════════════════════════════════════════════ text pools

_GENDERS = (lt.SEX_MALE, lt.SEX_FEMALE, lt.NEUTRAL)
_PLACEHOLDERS = {"loc", "npc", "pron", "board", "where", "who", "target", "title"}
_NEW_VARIANTS = list(lt.ALL_POOLS["rumour"]) + list(lt.ALL_POOLS["rumour_early"]) + \
    [v for pool in lt.EARLY_HEADS.values() for v in pool] + [v for pool in lt.EARLY_WHY.values() for v in pool] + \
    list(lt._SEEN_NPC_ROLE["innkeeper"])
_GENDERED = {"услышал": "услышала", "Запомнил": "Запомнила", "Узнал": "Узнала", "Отложил": "Отложила",
             "Получил": "Получила",
             # FEAT-249 stage 3: the letter / after-quest «рано» heads share EARLY_HEADS
             "Распечатал": "Распечатала", "Закончил": "Закончила", "Сдал": "Сдала", "получил": "получила",
             "узнал": "узнала"}


def _r(**kw):
    data = dict(source=lt.SOURCE_RUMOUR, status=lt.STATUS_READY, kind=lt.KIND_NPC, character_sex="female",
                npc_sex="male", npc_name="Ричард ан Аталлэ", location_name="Эйдорбург", teller_name="Ганс",
                teller_location="Порт Эйдора")
    data.update(kw)
    return lt.lead_text(**data)


class TestRumourText:

    @pytest.mark.parametrize("key", ["rumour", "rumour_early"])
    def test_at_least_eight_wordings(self, key):
        pool = lt.ALL_POOLS[key]
        assert len(pool) >= lt.MIN_VARIANTS
        for g in _GENDERS:
            assert len({v[g] for v in pool}) == len(pool)

    def test_spread_over_the_pool_and_names_everyone(self):
        texts = {_r(character_id=c, quest_id=c * 3) for c in range(400)}
        assert len(texts) == len(lt.ALL_POOLS["rumour"])
        for t in texts:
            assert "Ганс" in t and "Порт Эйдора" in t and "Ричард ан Аталлэ" in t and "Эйдорбург" in t

    def test_gender_forms(self):
        idx = lt.variant_index(5, 6, lt.SOURCE_RUMOUR, 8)
        for sex, g in (("male", "male"), ("female", "female"), (None, "neutral"), ("genderless", "neutral")):
            assert _r(character_sex=sex, character_id=5, quest_id=6) == lt.ALL_POOLS["rumour"][idx][g].format(
                who="Ганс", where="Порт Эйдора", npc="Ричард ан Аталлэ", loc="Эйдорбург", pron="него")

    def test_fallbacks_without_teller(self):
        text_ = _r(teller_name=None, teller_location=None)
        assert lt.FALLBACK_NPC in text_ or lt.FALLBACK_LOCATION in text_

    def test_every_new_variant_well_formed(self):
        bad_case = re.compile(r"(?<![А-Яа-яЁё])(у|к|от|для|с|о|об|в|на|при|по|за|из) \{(npc|loc|board|where|who|target)\}")
        for v in _NEW_VARIANTS:
            assert set(v) == set(_GENDERS)
            for g in _GENDERS:
                fields = {f for _, f, _, _ in string.Formatter().parse(v[g]) if f is not None}
                assert fields <= _PLACEHOLDERS, v[g]
                assert not bad_case.search(v[g]), v[g]
                assert not re.search(r"\{(npc|who)\},? [а-яё]+(л|ла)\b", v[g]), v[g]  # no past tense of NPCs
                low = v[g].lower()
                assert not any(w in low for w in ("монет", "медяк", "золот", "халде", "chaldea", "герой", "путник"))

    def test_gender_mirror_of_new_variants(self):
        for v in _NEW_VARIANTS:
            mirrored = v[lt.SEX_MALE]
            for male, female in _GENDERED.items():
                mirrored = re.sub(rf"(?<![А-Яа-яЁё]){male}(?![А-Яа-яЁё])", female, mirrored)
            assert mirrored == v[lt.SEX_FEMALE], v
            words = set(re.findall(r"[А-Яа-яЁё]+", v[lt.NEUTRAL]))
            assert not (words & (set(_GENDERED) | set(_GENDERED.values()))), v

    def test_title_placeholder_only_in_hint_b_heads(self):
        for key, pool in lt.EARLY_HEADS.items():
            for v in pool:
                for g in _GENDERS:
                    assert ("{title}" in v[g]) == (key == "hint_b"), (key, v[g])

    def test_innkeeper_role_flavour(self):
        assert lt.role_group("innkeeper") == "innkeeper"
        seen = {lt.lead_text(source=lt.SOURCE_SEEN, status=lt.STATUS_READY, kind=lt.KIND_NPC, npc_name="Ганс",
                             location_name="Застава", npc_role="innkeeper", character_id=c, quest_id=c)
                for c in range(600)}
        assert len(seen) == len(lt.ALL_POOLS["seen_npc"]) + len(lt._SEEN_NPC_ROLE["innkeeper"])


class TestEarlyByLockKindText:

    @pytest.mark.parametrize("lock", [lt.LOCK_REPUTATION, lt.LOCK_FAME, lt.LOCK_FACTION, lt.LOCK_OTHER])
    @pytest.mark.parametrize("source,kind,head", [
        (lt.SOURCE_SEEN, lt.KIND_NPC, "seen_npc"), (lt.SOURCE_SEEN, lt.KIND_BOARD, "board"),
        (lt.SOURCE_FIND, lt.KIND_PLACE, "find"), (lt.SOURCE_UNLOCK, lt.KIND_NPC, "unlock_npc"),
        (lt.SOURCE_UNLOCK, lt.KIND_BOARD, "unlock_board"), (lt.SOURCE_RUMOUR, lt.KIND_NPC, "rumour")])
    def test_head_plus_reason_of_the_lock(self, lock, source, kind, head):
        whys = {v["female"] for v in lt.EARLY_WHY[lock]}
        heads = {v["female"].format(loc="Застава", npc="Барон", pron="него", board="доска «Объявления»",
                                    who="Ганс", where="Порт") for v in lt.EARLY_HEADS[head]}
        texts = {lt.lead_text(source=source, status=lt.STATUS_EARLY, kind=kind, character_sex="female",
                              npc_sex="male", npc_name="Барон", location_name="Застава", board_name="Объявления",
                              teller_name="Ганс", teller_location="Порт", lock_kind=lock,
                              character_id=c, quest_id=c * 7) for c in range(300)}
        assert texts == {f"{h} {w}" for h in heads for w in whys}
        assert all("опыта" not in t and "окрепну" not in t and "подрасти" not in t for t in texts)

    @pytest.mark.parametrize("lock", [None, lt.LOCK_LEVEL, "garbage"])
    def test_level_or_unknown_keeps_the_experience_pools(self, lock):
        texts = {lt.lead_text(source=lt.SOURCE_SEEN, status=lt.STATUS_EARLY, kind=lt.KIND_NPC, npc_name="Барон",
                              location_name="Застава", lock_kind=lock, character_id=c, quest_id=c)
                 for c in range(300)}
        assert texts == {v["neutral"].format(loc="Застава", npc="Барон", pron="этого жителя")
                         for v in lt.ALL_POOLS["seen_npc_early"]}

    def test_lock_kind_ignored_unless_early(self):
        for status in (lt.STATUS_READY, lt.STATUS_TAKEN, lt.STATUS_MISSED):
            assert lt.lead_text(source=lt.SOURCE_SEEN, status=status, kind=lt.KIND_NPC, npc_name="Барон",
                                location_name="Застава", lock_kind=lt.LOCK_FACTION, character_id=1, quest_id=2) == \
                lt.lead_text(source=lt.SOURCE_SEEN, status=status, kind=lt.KIND_NPC, npc_name="Барон",
                             location_name="Застава", character_id=1, quest_id=2)

    @pytest.mark.parametrize("where_known,same,key", [(True, False, "hint_a"), (True, True, "hint_a_same"),
                                                      (False, False, "hint_b")])
    def test_hint_early_by_lock(self, where_known, same, key):
        texts = {lt.hint_text(where_known=where_known, status=lt.STATUS_EARLY, seen_location="Холм", seen_npc="Петя",
                              target="Марта (Порт)", title="Т", same_giver=same, lock_kind=lt.LOCK_FAME,
                              character_id=c, quest_id=c) for c in range(300)}
        whys = {v["neutral"] for v in lt.EARLY_WHY[lt.LOCK_FAME]}
        assert all(any(t.endswith(w) for w in whys) for t in texts)
        assert len(texts) == len(lt.EARLY_HEADS[key]) * len(whys)
        if key != "hint_b":
            assert all("«Т»" not in t for t in texts)

    def test_deterministic(self):
        kw = dict(source=lt.SOURCE_SEEN, status=lt.STATUS_EARLY, kind=lt.KIND_NPC, npc_name="Барон",
                  location_name="Застава", lock_kind=lt.LOCK_FACTION, character_id=761, quest_id=9116)
        assert len({lt.lead_text(**kw) for _ in range(20)}) == 1

    def test_every_lock_kind_but_level_has_eight_reasons(self):
        assert set(lt.EARLY_WHY) == {lt.LOCK_REPUTATION, lt.LOCK_FAME, lt.LOCK_FACTION, lt.LOCK_OTHER}
        assert all(len(p) >= lt.MIN_VARIANTS for p in lt.EARLY_WHY.values())
        assert set(lt.LOCK_KINDS) == set(lt.EARLY_WHY) | {lt.LOCK_LEVEL}


# ═══════════════════════════════════════════════════════════════════════════════ prompts

GOOD = ("— Слыхала я, что Наставник на Заставе ищет помощника, — Гретхен вытерла прилавок. — Сходи к нему, "
        "скиталец, он людей не обижает.")


class TestPromptRules:

    def test_rumour_rule_is_in_the_non_editable_rules(self):
        for needle in ("<слухи>", "[зацепка N]", "ТОЛЬКО по этому блоку", "не выдумывай", "Не больше одного слуха",
                       "не выдавай её за название задания"):
            assert needle in prompts.RULES, needle
        assert "зацепк" not in prompts.DEFAULT_STYLE_TEXT  # the admin style overrides this on prod

    def test_rules_survive_a_custom_style(self):
        system = npc_ai.build_system("<контекст>…</контекст>", "Свой стиль администратора")
        assert system[0]["text"] == prompts.RULES and "[зацепка N]" in system[0]["text"]
        assert system[1]["text"] == "Свой стиль администратора"

    def test_quests_purpose_hint_allows_only_a_listed_rumour(self):
        assert "<слухи>" in prompts.purpose_hint("quests")
        assert "никакой другой работы не придумывай" in prompts.purpose_hint("quests")

    def test_innkeeper_label(self):
        assert prompts.ROLE_LABELS["innkeeper"] == "трактирщик"


class TestTagParsing:

    def test_rumour_line_stripped(self):
        assert prompts.split_tags(GOOD + "\n[зацепка 1047]") == (GOOD, None, 1047)

    def test_both_tags_any_order(self):
        assert prompts.split_tags(GOOD + "\n[задание 2]\n[зацепка 1047]\n") == (GOOD, 2, 1047)
        assert prompts.split_tags(GOOD + "\n[зацепка 1047]\n[задание 2]") == (GOOD, 2, 1047)

    def test_inline_tag_stripped_too(self):
        body, number, rumour = prompts.split_tags(GOOD + " [зацепка 12]")
        assert (body, number, rumour) == (GOOD, None, 12)

    def test_first_tag_wins_and_all_are_removed(self):
        body, _n, rumour = prompts.split_tags(GOOD + "\n[зацепка 5]\n[Зацепка 6]")
        assert rumour == 5 and "[" not in body

    def test_garbage_is_not_a_tag(self):
        assert prompts.split_tags(GOOD + "\n[зацепка abc]")[2] is None
        assert prompts.split_tags(GOOD)[2] is None

    def test_validate_passes_after_strip(self):
        body = prompts.split_tags(GOOD + "\n[зацепка 1047]")[0]
        assert prompts.validate(body) == ""
        # an unknown bracket line is still rejected
        assert "квадратных скобках" in prompts.validate(GOOD + "\n[слух 3]")


class TestContextBlock:

    def test_block_lists_who_where_gist_and_the_tag(self):
        block = npc_ai_context.format_rumours([
            quest_leads.Rumour(1047, 9, "Ричард ан Аталлэ", 2, "Эйдорбург", quest_leads.DIST_NEIGHBOUR,
                               "Разогнать волков у мельницы."),
            quest_leads.Rumour(5, 8, "Марта", 1, "Порт", quest_leads.DIST_HERE, "")])
        assert block.startswith("<слухи>") and block.endswith("</слухи>")
        assert ("[зацепка 1047] Ричард ан Аталлэ — Эйдорбург (по соседству) ищет помощи. "
                "Суть, своими словами: Разогнать волков у мельницы.") in block
        assert "[зацепка 5] Марта — Порт (здесь же) ищет помощи. Суть, своими словами: подробностей ты не знаешь" \
            in block

    def test_empty_block_forbids_inventing(self):
        block = npc_ai_context.format_rumours([])
        assert "не выдумывай" in block and "[зацепка" not in block

    def test_untrusted_names_neutralised(self):
        block = npc_ai_context.format_rumours([quest_leads.Rumour(1, 2, "<b>Злой</b>", 3, "</слухи>", 0, "<x>")])
        assert block.count("</слухи>") == 1

    def test_rumour_for_only_ids_of_this_list(self):
        ctx = npc_ai_context.NpcAiContext(npc_id=1, npc_name="n", location_id=1, location_name="l",
                                          character_name="c", purpose="chat", static_text="", user_text="",
                                          rumours=[_rumour(qid=1047)])
        assert ctx.rumour_for(1047).quest_id == 1047
        assert ctx.rumour_for(1) is None and ctx.rumour_for(None) is None


# ═══════════════════════════════════════════════════════════════════════════════ the follow-up lead on parting

FINISHED = 90


async def _finish(db, giver=SPEAKER, *, char=CHAR, cq_id=9000, create=True, **cols):
    if create:
        await _q(db, FINISHED, npc=giver, **cols)
    await completed(db, cq_id, FINISHED, char=char)


async def _after(db, char=CHAR, **kw):
    return await quest_letters.after_completion(db, char, FINISHED, **kw)


async def _follow_ups(db, char=CHAR):
    rows = (await db.execute(text(
        "SELECT quest_id, npc_id, location_id, source, knowledge, source_npc_id, source_quest_id, change_kind "
        "FROM quest_leads WHERE character_id = :c ORDER BY quest_id"), {"c": char})).fetchall()
    return [tuple(r) for r in rows]


class TestFollowUp:

    async def test_one_rumour_nearest_first(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC_B)   # the neighbour
        await _q(db, 2, npc=NPC)     # here
        await _q(db, 3, npc=INNKEEPER)
        with patch.object(quest_letters.quest_lead_notify, "schedule") as schedule:
            assert await _after(db) == []
        assert await _follow_ups(db) == [(2, NPC, LOC_A, "rumour", "heard", SPEAKER, FINISHED, "new")]
        schedule.assert_called_once_with([CHAR])

    async def test_repeated_call_writes_nothing_more(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _q(db, 2, npc=NPC_B)
        await _after(db)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [1]

    async def test_text_is_told_on_parting(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _after(db)
        journal = await quest_leads.journal(db, CHAR, "active")
        entry = journal["regions"][0]["locations"][0]["entries"][0]
        assert entry["text"] == lt.lead_text(
            source="rumour", status="ready", kind="npc", npc_name="Наставник", location_name="Застава",
            character_id=CHAR, quest_id=1, teller_name="Гретхен", teller_location="Застава", parting=True)
        assert "Гретхен" in entry["text"] and TITLE not in entry["text"] and entry["unread"] is True

    async def test_far_from_the_giver_nobody_is_named(self, db):
        """FEAT-260: turned in from the journal elsewhere — no farewell, a neutral record; still written once."""
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _q(db, 2, npc=NPC_B)
        await db.execute(text("UPDATE characters SET current_location_id = :l WHERE id = :c"), {"l": LOC_B, "c": CHAR})
        await db.commit()
        await _after(db)
        await _after(db)
        [lead] = await _follow_ups(db)
        assert lead[3] == "rumour" and lead[5] is None and lead[6] == FINISHED
        entry = (await quest_leads.journal(db, CHAR, "active"))["regions"][0]["locations"][0]["entries"][0]
        assert entry["text"] in {v[g].format(npc="Наставник", loc="Застава")
                                 for v in lt.ALL_POOLS["rumour_untold"] for g in ("male", "female", "neutral")}
        assert "Гретхен" not in entry["text"]

    @pytest.mark.parametrize("lock", [None, "level", "reputation"])
    async def test_untold_early_names_no_teller(self, db, lock):
        for qid in range(1, 40):
            line = lt.lead_text(source="rumour", status="early", kind="npc", npc_name="Марта", location_name="Брод",
                                character_id=CHAR, quest_id=qid, lock_kind=lock, untold=True)
            assert "Марта" in line and lt.FALLBACK_NPC not in line and lt.FALLBACK_LOCATION not in line

    async def test_a_quest_kept_secret_from_the_teller_is_never_told(self, db):
        """FEAT-260: the victim retells it neither as a rumour nor on parting."""
        await _finish(db)
        await _q(db, 1, npc=NPC, npc_secrets=[{"npc_id": SPEAKER, "mode": "quest", "learns_at_stage_ids": []}])
        await _q(db, 2, npc=NPC_B)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [2]

    @pytest.mark.parametrize("known", ["heard", "knows"])
    async def test_a_known_lead_does_not_count(self, db, known):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _put_lead(db, 1, known)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [1] and (await _leads(db))[0][3] == "seen"
        await _q(db, 2, npc=NPC_B)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [1, 2]

    async def test_nothing_nearby(self, db):
        await _finish(db)
        await _q(db, 1, npc=GIVER_C)                 # out of a merchant's radius
        await _q(db, 2, npc=NPC, min_level=50)       # not takeable now
        await _q(db, 3, npc=SPEAKER)                 # the speaker's own
        with patch.object(quest_letters.quest_lead_notify, "schedule") as schedule:
            await _after(db)
        assert await _follow_ups(db) == [] and not schedule.called

    async def test_innkeeper_knows_the_region(self, db, regions):
        await _finish(db, INNKEEPER)
        await _q(db, 1, npc=GIVER_C)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [1]

    async def test_a_world_quest_may_be_mentioned(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC, is_world=True)
        await _after(db)
        assert [r[0] for r in await _follow_ups(db)] == [1]

    async def test_not_when_something_was_unlocked(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _after(db, unlocked=True)
        assert await _follow_ups(db) == []

    async def test_not_when_an_after_quest_hint_was_written(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await _q(db, 2, npc=NPC_B)
        await quest_letters.set_after_leads(db, FINISHED, [2])
        await db.commit()
        await _after(db)
        await _after(db)  # a retry writes no hint any more — and still no rumour
        assert [(r[0], r[3]) for r in await _follow_ups(db)] == [(2, "after_quest")]

    async def test_not_when_a_letter_was_sent(self, db):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        letter = {"user_id": 1, "message": "Вам письмо", "character_id": CHAR, "quest_id": 5, "kind": "letter"}
        with patch.object(quest_letters, "send_due_letters", AsyncMock(return_value=[letter])):
            assert await _after(db) == [letter]
        assert await _follow_ups(db) == []

    @pytest.mark.parametrize("cols", [
        {"quest_type": "daily"}, {"quest_type": "weekly"}, {"quest_type": "repeatable"},
        {"source_type": "board"}, {"source_type": "item"}, {"source_type": "place"}, {"source_type": "personal"}])
    async def test_no_speaker_or_repeatable(self, db, cols):
        await _finish(db, **cols)
        await _q(db, 1, npc=NPC)
        await _after(db)
        assert await _follow_ups(db) == []

    @pytest.mark.parametrize("change", ["npc_status = 'dead'", "current_location_id = NULL"])
    async def test_giver_dead_or_unplaced(self, db, change):
        await _finish(db)
        await _q(db, 1, npc=NPC)
        await db.execute(text(f"UPDATE characters SET {change} WHERE id = {SPEAKER}"))
        await db.commit()
        await _after(db)
        assert await _follow_ups(db) == []

    async def test_not_completed_gives_nothing(self, db):
        await _q(db, FINISHED, npc=SPEAKER)
        await _q(db, 1, npc=NPC)
        await _after(db)
        assert await _follow_ups(db) == []

    async def test_party_members_each_by_their_own_eligibility(self, db):
        await _finish(db)
        await _finish(db, char=OTHER_CHAR, cq_id=9001, create=False)
        await _q(db, 1, npc=NPC)
        await _q(db, 2, npc=NPC_B)
        await _put_lead(db, 1, "knows")  # CHAR knows the nearest one already
        await _after(db)
        await _after(db, OTHER_CHAR)
        assert [r[0] for r in await _follow_ups(db) if r[6]] == [2]
        assert [r[0] for r in await _follow_ups(db, OTHER_CHAR)] == [1]

    async def test_errors_are_swallowed(self, db):
        await _finish(db)
        with patch.object(quest_leads, "rumour_candidates", AsyncMock(side_effect=RuntimeError("boom"))):
            assert await _after(db) == []

    @pytest.mark.real_quest_notify
    @pytest.mark.parametrize("announced", [True, False])
    async def test_notify_unlocks_tells_whether_a_quest_was_announced(self, db, announced):
        class _Ctx:
            async def __aenter__(self):
                return db

            async def __aexit__(self, *_a):
                return False
        await _finish(db)
        await _q(db, 1, npc=NPC)
        message = {"user_id": 1, "message": "Доступно новое задание", "character_id": CHAR, "quest_id": 7,
                   "kind": "unlocked"}
        with patch.object(quest_notify, "async_session", _Ctx), \
                patch.object(quest_notify, "_publish", AsyncMock()), \
                patch.object(quest_notify, "build_unlock_messages",
                             AsyncMock(return_value=[message] if announced else [])):
            await quest_notify.notify_unlocks(CHAR, FINISHED)
        assert len(await _follow_ups(db)) == (0 if announced else 1)
