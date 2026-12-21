"""FEAT-249 — quest leads («Зацепки») and the NPC markers «!» / «?».

Knowledge model per (character, quest): unknown (no row) -> **heard** (a journal entry) -> **knows** (a journal
entry + «!» on the giver while the quest is takeable now) -> taken -> done / failed (derived from
``character_quests``, see ``_held_states``).
Only the knowledge level, the memory (where / from whom) and the player's flags are stored in ``quest_leads``;
taken / done / failed / missed / early / archived are derived at read time from live data (§3.1), so an NPC that comes back
revives its lead and no accept / world-close / NPC-death code needs a hook.

* ``eligible_quests`` — the single lead predicate (§3.2). It CALLS the existing gates (``crud._quest_cards``,
  ``quest_sources.requirements_met``, ``reputation_read.npc_gate_failure``) and adds only the lead SQL prefilter:
  non-repeatable (``standard``) NPC / board / place quests, active, not closed for the world, no «Скрыть, где
  берут».
* Sources (stage 1): ``record_seen`` (a player post, own session, the caller caps the time), ``record_find``
  («Пройти мимо», the caller's transaction), ``record_notified`` (the «Доступно новое задание» / «вы что-то
  заметили» pushes), ``record_hints_viewed`` (source 7: a locked card's «Нужно: задание «X»» line, own session —
  the lead is written for the REQUIRED quest X, `heard`).
* Source 2 (stage 2): ``rumour_candidates`` (the ``<слухи>`` block of an AI NPC: ready quests of other NPCs within
  the speaker's radius — here + neighbours; guards / innkeepers the whole region) and ``record_rumour`` (the
  validated ``[зацепка N]`` tag -> `heard` / `rumour`, the teller in ``source_npc_id``).
* «Рано» wording: ``gate_details`` adds the lock kind (``lock_kind``: level / reputation / fame / faction / other).
  FEAT-251: a card locked by the character's sex / class / race is ``never`` (not ready, not early): no lead, no
  «!», no rumour; a missing title is an ordinary «рано» (lock `other`). An open lead of a quest that LATER got an
  identity condition reads as a normal open lead until it is archived (Q3: kept, no extra check).
* Unread state: every write that is worth telling stamps ``changed_at`` + ``change_kind`` (new / knows / where /
  ready / missed); ``quest_lead_reads.seen_at`` is when the notebook was last read. The account notification is
  batched per character by ``quest_lead_notify`` (it reads the stamps, so a rolled-back write tells nothing).
* Reads: ``npc_markers`` (§3.3), ``journal`` (§3.7, text from ``quest_leads_text``), ``update_lead`` (pin / hide).

No function here commits except ``record_seen`` (own session) and ``update_lead``.
"""

import logging
import re
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Dict, Iterable, List, NamedTuple, Optional, Set

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

import crud
import faction_read
import models
import quest_failure
import quest_lead_notify
import quest_leads_text as lt
import quest_requirements
import quest_secrets  # FEAT-260
import quest_sources
import quest_world
import reputation_read
import schemas
from database import async_session

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------------------------------------ constants
SOURCE_SEEN = lt.SOURCE_SEEN
SOURCE_FIND = lt.SOURCE_FIND
SOURCE_UNLOCK = lt.SOURCE_UNLOCK
SOURCE_RUMOUR = lt.SOURCE_RUMOUR            # stage 2
SOURCE_LETTER = lt.SOURCE_LETTER            # stage 3
SOURCE_AFTER_QUEST = lt.SOURCE_AFTER_QUEST  # stage 3
SOURCE_HINT = lt.SOURCE_HINT                # source 7
LEAD_SOURCES = (SOURCE_SEEN, SOURCE_FIND, SOURCE_UNLOCK, SOURCE_RUMOUR, SOURCE_LETTER, SOURCE_AFTER_QUEST,
                SOURCE_HINT)

# unread state: what changed last (`quest_leads.change_kind`)
CHANGE_NEW = "new"        # a new record
CHANGE_KNOWS = "knows"    # heard -> knows (first-hand now)
CHANGE_WHERE = "where"    # a source-7 record learned where the quest is given (heard «hint» -> knows)
CHANGE_READY = "ready"    # «рано» -> takeable now (the «Доступно новое задание» push)
CHANGE_MISSED = "missed"  # the world closed the quest before the character took it
CHANGE_KINDS = (CHANGE_NEW, CHANGE_KNOWS, CHANGE_WHERE, CHANGE_READY, CHANGE_MISSED)

# source 7: the required quest's own source. Place quests are skipped (a «находка» must not be pointed at — its
# spot is the whole point); item / personal quests are given nowhere in particular.
HINT_SOURCE_TYPES = (schemas.QUEST_SOURCE_NPC, schemas.QUEST_SOURCE_BOARD)
HINT_WHERE = "where"      # variant A: the FEAT-245 «Где взять» is visible -> filed at the real giver
HINT_UNKNOWN = "unknown"  # variant B: no visible «Где взять» -> the title, filed where the locked card was seen

KNOWLEDGE_HEARD = "heard"
KNOWLEDGE_KNOWS = "knows"

ARCHIVE_OPEN_DAYS = 14    # an untaken lead not refreshed for this long goes to the archive
ARCHIVE_CLOSED_DAYS = 7   # a done / failed / missed lead goes to the archive this long after that moment
LEADS_MAX_ROWS = 300      # gate evaluation cap per journal view (newest rows)
LEAD_HOOK_TIMEOUT_S = 1.5  # the inline post hook never holds a post longer than this

QUEST_TYPE_STANDARD = "standard"
LEAD_SOURCE_TYPES = (schemas.QUEST_SOURCE_NPC, schemas.QUEST_SOURCE_BOARD, schemas.QUEST_SOURCE_PLACE)

STATUS_READY = lt.STATUS_READY
STATUS_EARLY = lt.STATUS_EARLY
# FEAT-251: the card is locked by the character's sex / class / race — it can never become takeable for them,
# so it is never eligible for a lead («рано» / «!» / rumour). Like `chain`, not ready and not early.
STATUS_NEVER = "never"
STATUS_TAKEN = lt.STATUS_TAKEN
STATUS_DONE = lt.STATUS_DONE
STATUS_FAILED = lt.STATUS_FAILED
STATUS_MISSED = lt.STATUS_MISSED

VIEW_ACTIVE = "active"
VIEW_ARCHIVE = "archive"
VIEW_HIDDEN = "hidden"
VIEWS = (VIEW_ACTIVE, VIEW_ARCHIVE, VIEW_HIDDEN)

PLAYER_STATUS_AVAILABLE = "available"
NPC_STATUS_ALIVE = "alive"
# Q1: a lock made ONLY of these (previous links of a chain) gives no «рано» lead — it would expose the chain length
CHAIN_REQUIREMENT_KINDS = (quest_requirements.REQ_QUEST_COMPLETED, quest_requirements.REQ_QUEST_ACTIVE,
                           quest_requirements.REQ_QUEST_STAGE, quest_requirements.REQ_QUEST_ENDING)

OTHER_REGION_NAME = "Прочие места"
SEALED_REGION_NAME = "Письма"                 # stage 3: the group of sealed letters
SEALED_LOCATION_NAME = "Запечатанные"
SEALED_GROUP_KEY = "sealed"
MSG_LEAD_NOT_FOUND = "Зацепка не найдена"
MSG_NOTHING_TO_CHANGE = "Нечего менять"

# §3.2 step 1: the lead SQL prefilter (alias `q`; literals only — no user input). The «Скрыть, где берут» part
# is separate: a quest with an existing lead row (source 7 named it) may be upgraded / marked even when hidden.
PREFILTER_BASE_SQL = (
    "q.is_active = 1 AND q.quest_type = 'standard' AND q.world_closed_at IS NULL "
    "AND q.source_type IN ('npc', 'board', 'place')"
)
PREFILTER_SQL = PREFILTER_BASE_SQL + " AND q.hide_source_hint = 0"


class LeadVerdict(NamedTuple):
    ready: bool
    early: bool


# ------------------------------------------------------------------------------------------------ storage
def _insert_ignore(session: AsyncSession) -> str:
    return "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"


async def upsert_leads(session: AsyncSession, character_id: int, rows: Iterable[dict]) -> int:
    """§3.1 upsert, no commit. `rows` = [{quest_id, npc_id, location_id, source, knowledge[, source_npc_id,
    source_quest_id]}]. A new row is inserted (change `new`); an existing `heard` row is upgraded to `knows` (the
    memory is replaced by the first-hand one; change `where` for a source-7 row, else `knows`). Knowledge never
    goes down; a repeated `heard` write changes nothing. Returns the number of rows written."""
    now = crud._utcnow()
    insert = _insert_ignore(session)
    written = 0
    for row in rows:
        if row["source"] not in LEAD_SOURCES or row["knowledge"] not in (KNOWLEDGE_HEARD, KNOWLEDGE_KNOWS):
            raise ValueError("unknown lead source / knowledge")
        params = {
            "c": int(character_id), "q": int(row["quest_id"]),
            "npc": int(row["npc_id"]) if row.get("npc_id") is not None else None,
            "loc": int(row["location_id"]) if row.get("location_id") is not None else None,
            "src": row["source"], "k": row["knowledge"],
            "snpc": row.get("source_npc_id"), "sq": row.get("source_quest_id"), "now": now,
        }
        result = await session.execute(text(
            f"{insert} INTO quest_leads (character_id, quest_id, npc_id, location_id, source, knowledge, "
            f"source_npc_id, source_quest_id, pinned, created_at, updated_at, changed_at, change_kind) "
            f"VALUES (:c, :q, :npc, :loc, :src, :k, :snpc, :sq, 0, :now, :now, :now, '{CHANGE_NEW}')"), params)
        if result.rowcount == 1:
            written += 1
            continue
        if row["knowledge"] == KNOWLEDGE_KNOWS:
            # `change_kind` first: MySQL evaluates SET left to right, so the CASE must still see the old source
            result = await session.execute(text(
                f"UPDATE quest_leads SET change_kind = CASE WHEN source = '{SOURCE_HINT}' THEN '{CHANGE_WHERE}' "
                f"ELSE '{CHANGE_KNOWS}' END, changed_at = :now, "
                "knowledge = :k, source = :src, npc_id = :npc, location_id = :loc, "
                "source_npc_id = :snpc, source_quest_id = :sq, updated_at = :now "
                "WHERE character_id = :c AND quest_id = :q AND knowledge = 'heard'"), params)
            written += int(result.rowcount == 1)
    return written


# ------------------------------------------------------------------------------------------------ predicate
async def _is_player(session: AsyncSession, character_id: int) -> bool:
    row = (await session.execute(
        text("SELECT user_id, is_npc FROM characters WHERE id = :c"), {"c": int(character_id)})).first()
    return row is not None and row[0] is not None and not row[1]


async def load_lead_quests(session: AsyncSession, quest_ids: Iterable[int], *,
                           allow_hidden: bool = False) -> List["models.Quest"]:
    """The quests of the ids that pass the §3.2 SQL prefilter (objectives loaded, ordered by id).
    `allow_hidden`: keep «Скрыть, где берут» quests (callers that only touch quests a lead row already names)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return []
    conditions = [models.Quest.id.in_(ids), models.Quest.is_active == True,  # noqa: E712
                  models.Quest.quest_type == QUEST_TYPE_STANDARD,
                  models.Quest.source_type.in_(LEAD_SOURCE_TYPES),
                  quest_world.gone_filter()]
    if not allow_hidden:
        conditions.append(models.Quest.hide_source_hint == False)  # noqa: E712
    return list((await session.execute(
        select(models.Quest).options(selectinload(models.Quest.objectives))
        .where(*conditions).order_by(models.Quest.id.asc()))).scalars().all())


async def _held_or_finished(session: AsyncSession, character_id: int, quest_ids: Iterable[int]) -> Set[int]:
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return set()
    placeholders, params = crud._in_params("lh", ids)
    return {int(r[0]) for r in (await session.execute(
        text(f"SELECT DISTINCT quest_id FROM character_quests WHERE character_id = :c "
             f"AND status IN ('active', 'completed') AND quest_id IN ({placeholders})"),
        {**params, "c": int(character_id)})).fetchall()}


def _lock_is_identity(card: dict) -> bool:
    """FEAT-251 §3.4: an unmet requirement (party leader ignored) is a sex / class / race condition — with or
    without `not`, the character's identity never changes, so the quest will never open for them."""
    return any(not r.get("met") and r.get("kind") in quest_requirements.IDENTITY_KINDS
               for r in card.get("requirements") or [])


def _lock_is_chain_only(card: dict) -> bool:
    """Q1: the card is locked only by unmet previous links of a chain (no level / reputation / fame / condition /
    faction lock). The party-leader requirement is ignored, as in `requirements_met`."""
    unmet = [r for r in card.get("requirements") or []
             if not r.get("met") and r.get("kind") != quest_requirements.REQ_PARTY_LEADER]
    if not unmet or any(r.get("kind") not in CHAIN_REQUIREMENT_KINDS for r in unmet):
        return False
    every_unmet = [SimpleNamespace(text=r.get("text"), met=False)
                   for r in card.get("requirements") or [] if not r.get("met")]
    # the lock text is exactly the requirements' («Нужно: …»), i.e. no faction gate in front of it
    return card.get("locked_reason") == quest_requirements.locked_reason(every_unmet)


# stage 2: the «рано» wording follows the kind of the lock (most specific first when several fail at once)
_LOCK_BY_REQUIREMENT = (
    (quest_requirements.REQ_REPUTATION_TIER, lt.LOCK_REPUTATION),
    (quest_requirements.REQ_FAME_TIER, lt.LOCK_FAME),
    (quest_requirements.REQ_MIN_LEVEL, lt.LOCK_LEVEL),
)


def lock_kind(card: dict, npc_gate: Optional[str] = None) -> str:
    """Why an `available` card is not takeable: `faction` (the faction gate wrote the lock text — rank / members
    only), `reputation` (the NPC's regional gate or a reputation requirement), `fame`, `level`, else `other`
    (item / world / take conditions). Pure; reads only the card the gates already built."""
    requirements = card.get("requirements") or []
    every_unmet = [SimpleNamespace(text=r.get("text"), met=False) for r in requirements if not r.get("met")]
    locked = card.get("locked_reason")
    if locked and locked != quest_requirements.locked_reason(every_unmet):
        return lt.LOCK_FACTION  # the faction gate comes first in `locked_reason`
    if npc_gate:
        return lt.LOCK_REPUTATION
    # FEAT-251: `has_title` (and identity kinds, filtered out earlier by `gate_details`) fall to `other`
    unmet = {r.get("kind") for r in requirements
             if not r.get("met") and r.get("kind") not in CHAIN_REQUIREMENT_KINDS
             and r.get("kind") != quest_requirements.REQ_PARTY_LEADER}
    for kind, lock in _LOCK_BY_REQUIREMENT:
        if kind in unmet:
            return lock
    return lt.LOCK_OTHER


class GateDetail(NamedTuple):
    status: str                 # 'ready' | 'early' | 'chain' | 'never' (FEAT-251)
    lock: Optional[str] = None  # early only: `lock_kind`


async def gate_details(session: AsyncSession, character_id: int, quests) -> Dict[int, GateDetail]:
    """{quest_id: GateDetail} of the quests whose card is `available` — the NPC list's own gates
    (`crud._quest_cards`, `requirements_met`, the NPC reputation gate). A quest missing from the result is
    faction-hidden, gone, or not available (held, completed, cooldown, final failure)."""
    quests = list(quests)
    if not quests:
        return {}
    cards = await crud._quest_cards(session, quests, character_id, crud._utcnow(), apply_pools=False)
    by_id = {int(q.id): q for q in quests}
    available = [c for c in cards if c.get("player_status") == PLAYER_STATUS_AVAILABLE]
    npc_ids = sorted({int(by_id[int(c["id"])].npc_id) for c in available
                      if by_id[int(c["id"])].source_type == schemas.QUEST_SOURCE_NPC and by_id[int(c["id"])].npc_id})
    npc_gates = {npc: await reputation_read.npc_gate_failure(session, int(character_id), npc) for npc in npc_ids}
    out: Dict[int, GateDetail] = {}
    for card in available:
        quest = by_id[int(card["id"])]
        npc_gate = npc_gates.get(int(quest.npc_id)) if quest.source_type == schemas.QUEST_SOURCE_NPC \
            and quest.npc_id else None
        if npc_gate is None and quest_sources.requirements_met(card):
            out[int(quest.id)] = GateDetail(STATUS_READY)
        elif _lock_is_identity(card):
            out[int(quest.id)] = GateDetail(STATUS_NEVER)  # FEAT-251
        elif npc_gate is None and _lock_is_chain_only(card):
            out[int(quest.id)] = GateDetail("chain")
        else:
            out[int(quest.id)] = GateDetail(STATUS_EARLY, lock_kind(card, npc_gate))
    return out


async def gate_statuses(session: AsyncSession, character_id: int, quests) -> Dict[int, str]:
    """{quest_id: 'ready' | 'early' | 'chain' | 'never'} — `gate_details` without the lock kind."""
    return {qid: d.status for qid, d in (await gate_details(session, character_id, quests)).items()}


async def eligible_quests(session: AsyncSession, character_id: int, quests, *,
                          include_early: bool, allow_hidden: bool = False) -> Dict[int, LeadVerdict]:
    """§3.2: {quest_id: LeadVerdict(ready, early)} of the quests a lead may be written for. `quests` = ORM quests
    with objectives (use `load_lead_quests`, which applies the SQL prefilter). Player characters only; never a
    quest the character holds or finished; a chain-only lock is never eligible (Q1); early ones only with
    `include_early`. `allow_hidden`: «Скрыть, где берут» quests pass (see `load_lead_quests`)."""
    quests = [q for q in quests if q.quest_type == QUEST_TYPE_STANDARD and q.source_type in LEAD_SOURCE_TYPES
              and (allow_hidden or not q.hide_source_hint) and q.is_active]
    if not quests or not await _is_player(session, character_id):
        return {}
    held = await _held_or_finished(session, character_id, [q.id for q in quests])
    quests = [q for q in quests if int(q.id) not in held]
    statuses = await gate_statuses(session, character_id, quests)
    out: Dict[int, LeadVerdict] = {}
    for qid, status in statuses.items():
        if status == STATUS_READY:
            out[qid] = LeadVerdict(True, False)
        elif status == STATUS_EARLY and include_early:
            out[qid] = LeadVerdict(False, True)
    return out


# ------------------------------------------------------------------------------------------------ sources
SQL_SEEN_CANDIDATES = f"""
    SELECT q.id FROM characters c
    JOIN characters n ON n.is_npc = 1 AND n.npc_status = 'alive' AND n.current_location_id = c.current_location_id
    JOIN quests q ON q.npc_id = n.id
    LEFT JOIN quest_leads l ON l.character_id = c.id AND l.quest_id = q.id AND l.knowledge = 'knows'
    WHERE c.id = :cid AND c.current_location_id = :loc AND c.is_npc = 0 AND c.user_id IS NOT NULL
      AND l.quest_id IS NULL AND q.source_type = 'npc' AND {PREFILTER_BASE_SQL}
      AND (q.hide_source_hint = 0
           OR EXISTS (SELECT 1 FROM quest_leads h WHERE h.character_id = c.id AND h.quest_id = q.id))
      AND NOT EXISTS (SELECT 1 FROM character_quests cq WHERE cq.character_id = c.id AND cq.quest_id = q.id
                      AND cq.status IN ('active', 'completed'))
    ORDER BY q.id
"""


async def record_seen_in(session: AsyncSession, character_id: int, location_id: int) -> List[int]:
    """Source 1 (§3.6): the character stands in L and posted — every eligible (ready or early) NPC quest of the
    NPCs here that the character does not know yet becomes `knows` / `seen`. Commits only when something was
    written. Returns the quest ids written. The cheap pre-check returns nothing in the steady state."""
    candidate_ids = [int(r[0]) for r in (await session.execute(
        text(SQL_SEEN_CANDIDATES), {"cid": int(character_id), "loc": int(location_id)})).fetchall()]
    if not candidate_ids:
        return []
    # a hidden-source quest is a candidate only when a lead row already names it (source 7 -> upgrade here)
    quests = await load_lead_quests(session, candidate_ids, allow_hidden=True)
    verdicts = await eligible_quests(session, character_id, quests, include_early=True, allow_hidden=True)
    rows = [{"quest_id": int(q.id), "npc_id": q.npc_id, "location_id": int(location_id),
             "source": SOURCE_SEEN, "knowledge": KNOWLEDGE_KNOWS} for q in quests if int(q.id) in verdicts]
    if not rows:
        return []
    written = await upsert_leads(session, character_id, rows)
    await session.commit()
    if written:
        quest_lead_notify.schedule([character_id])
    return [r["quest_id"] for r in rows]


async def record_seen(character_id: int, location_id: int) -> List[int]:
    """Source 1 entry: own session (it can never roll back the post). The caller caps the time and swallows
    errors (`main._record_seen_lead`)."""
    async with async_session() as session:
        return await record_seen_in(session, character_id, location_id)


async def record_find(session: AsyncSession, character_id: int, location_id: int, quest_id: int) -> int:
    """Source 5 («Пройти мимо»): a `find` / `knows` lead of the place quest in L. No commit (the caller's
    transaction). The quest already passed the D9 predicate; only the lead prefilter is applied here."""
    if not await load_lead_quests(session, [quest_id]):
        return 0
    return await upsert_leads(session, character_id, [{
        "quest_id": int(quest_id), "npc_id": None, "location_id": int(location_id),
        "source": SOURCE_FIND, "knowledge": KNOWLEDGE_KNOWS}])


async def _lead_rows(session: AsyncSession, character_id: int, quest_ids: Iterable[int]) -> Set[int]:
    """The quest ids (of `quest_ids`) the character already has a lead row of."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return set()
    placeholders, params = crud._in_params("lr", ids)
    return {int(r[0]) for r in (await session.execute(
        text(f"SELECT quest_id FROM quest_leads WHERE character_id = :c AND quest_id IN ({placeholders})"),
        {**params, "c": int(character_id)})).fetchall()}


async def _npc_locations(session: AsyncSession, npc_ids: Iterable) -> Dict[int, Optional[int]]:
    ids = sorted({int(n) for n in npc_ids if n})
    if not ids:
        return {}
    placeholders, params = crud._in_params("nl", ids)
    return {int(r[0]): (int(r[1]) if r[1] is not None else None) for r in (await session.execute(
        text(f"SELECT id, current_location_id FROM characters WHERE id IN ({placeholders})"), params)).fetchall()}


async def record_notified(session: AsyncSession, character_id: int, unlocked_ids: Iterable[int] = (),
                          found: Optional[Dict[int, int]] = None) -> int:
    """Source 6: the quests of a «Доступно новое задание» push -> `unlock` / `knows` (npc_id = the giver, location
    = the giver's / board's location); the quests of a «вы что-то заметили» push (`found` = {quest_id:
    location_id}) -> `find` / `knows`. The pushes already checked the gates; only the lead prefilter is applied.
    No commit."""
    found = found or {}
    ids = [int(q) for q in list(unlocked_ids) + list(found)]
    known = await _lead_rows(session, character_id, ids)
    # a hidden-source quest only when a lead row already names it (source 7)
    quests = [q for q in await load_lead_quests(session, ids, allow_hidden=True)
              if not q.hide_source_hint or int(q.id) in known]
    if not quests:
        return 0
    unlocked = {int(q) for q in unlocked_ids}
    npc_locs = await _npc_locations(session, [q.npc_id for q in quests
                                              if q.source_type == schemas.QUEST_SOURCE_NPC])
    boards = await crud.board_rows(session, [q.board_id for q in quests
                                             if q.source_type == schemas.QUEST_SOURCE_BOARD and q.board_id])
    rows = []
    for q in quests:
        qid = int(q.id)
        if qid in found:
            rows.append({"quest_id": qid, "npc_id": None, "location_id": found[qid],
                         "source": SOURCE_FIND, "knowledge": KNOWLEDGE_KNOWS})
        elif qid in unlocked:
            if q.source_type == schemas.QUEST_SOURCE_BOARD:
                location = (boards.get(int(q.board_id)) or {}).get("location_id") if q.board_id else None
                npc = None
            elif q.source_type == schemas.QUEST_SOURCE_PLACE:
                location, npc = q.place_location_id, None
            else:
                location, npc = npc_locs.get(int(q.npc_id)) if q.npc_id else None, q.npc_id
            rows.append({"quest_id": qid, "npc_id": npc, "location_id": location,
                         "source": SOURCE_UNLOCK, "knowledge": KNOWLEDGE_KNOWS})
    if not rows:
        return 0
    now = crud._utcnow()
    written = await upsert_leads(session, character_id, rows)
    # an already-known quest the push says is takeable now: «рано» -> `ready` (rows written above keep their kind)
    ready_ids = sorted(int(q.id) for q in quests if int(q.id) in unlocked and int(q.id) in known)
    if ready_ids:
        placeholders, params = crud._in_params("rr", ready_ids)
        result = await session.execute(text(
            f"UPDATE quest_leads SET change_kind = '{CHANGE_READY}', changed_at = :now "
            f"WHERE character_id = :c AND knowledge = 'knows' AND quest_id IN ({placeholders}) "
            f"AND (changed_at IS NULL OR changed_at < :now)"), {**params, "c": int(character_id), "now": now})
        written += max(int(result.rowcount or 0), 0)
    return written


# ------------------------------------------------------------------------------------------------ source 7
def locked_card_ids(cards: Iterable[dict]) -> List[int]:
    """The ids of the cards (as the NPC list / board shows them) locked by an unmet «задание «X»» line. Pure — the
    cheap pre-check of source 7 (no DB when nothing is locked that way)."""
    out = []
    for card in cards or []:
        if card.get("player_status") != PLAYER_STATUS_AVAILABLE or card.get("id") is None:
            continue
        if any(r.get("kind") == quest_requirements.REQ_QUEST_COMPLETED and not r.get("met")
               for r in card.get("requirements") or []):
            out.append(int(card["id"]))
    return out


def locked_board_ids(boards: Iterable[dict]) -> List[int]:
    """Board summaries locked by an unmet «задание «X»» access condition (pure pre-check)."""
    return [int(b["id"]) for b in boards or [] if b.get("locked") and b.get("id") is not None and any(
        r.get("kind") == quest_requirements.REQ_QUEST_COMPLETED and not r.get("met")
        for r in b.get("requirements") or [])]


async def _required_by(session: AsyncSession, card_ids: List[int], board_ids: List[int]) -> Dict[int, Optional[int]]:
    """{required_quest_id: the locked quest that named it (None for a board's access condition)} — the quests'
    prerequisites + their non-negated «задание выполнено» take conditions, the boards' conditions (the same lists
    the FEAT-245 «Где взять» reads: `hint_quest_ids`)."""
    out: Dict[int, Optional[int]] = {}
    if card_ids:
        quests = (await session.execute(select(models.Quest).where(models.Quest.id.in_(card_ids))
                                        .order_by(models.Quest.id.asc()))).scalars().all()
        prereqs = await crud.quest_prerequisite_map(session, card_ids)
        for q in quests:
            named = list(prereqs.get(int(q.id), [])) + [
                r for r in quest_requirements.hint_quest_ids(quest_requirements.take_requirements(q)) if r]
            for required in named:
                out.setdefault(int(required), int(q.id))
    if board_ids:
        boards = (await session.execute(select(models.QuestBoard).where(models.QuestBoard.id.in_(board_ids)))
                  ).scalars().all()
        for board in boards:
            for required in quest_requirements.hint_quest_ids(crud.board_conditions(board)):
                if required:
                    out.setdefault(int(required), None)
    return out


async def record_hints(session: AsyncSession, character_id: int, location_id: Optional[int],
                       seen_npc_id: Optional[int], required: Dict[int, Optional[int]]) -> List[int]:
    """Source 7, no commit: a `heard` / `hint` lead for each REQUIRED quest the character may be told about —
    an NPC / board quest (no place, item, personal), no faction (its title is masked in the requirement line and it
    has no «Где взять»), passing the lead predicate (held / finished / chain-only / faction-hidden excluded; «рано»
    allowed). A quest the character already has a row of is left alone (no duplicate, no downgrade). The memory:
    `location_id` = where the locked card was seen, `source_npc_id` = who showed it, `source_quest_id` = the
    locked quest. Returns the quest ids written."""
    ids = sorted({int(q) for q in required if q})
    if not ids or not await _is_player(session, character_id):
        return []
    ids = [q for q in ids if q not in await _lead_rows(session, character_id, ids)]
    if not ids:
        return []
    quests = [q for q in await load_lead_quests(session, ids, allow_hidden=True)
              if q.source_type in HINT_SOURCE_TYPES and q.faction_id is None]
    verdicts = await eligible_quests(session, character_id, quests, include_early=True, allow_hidden=True)
    rows = [{"quest_id": int(q.id),
             "npc_id": q.npc_id if q.source_type == schemas.QUEST_SOURCE_NPC else None,
             "location_id": location_id, "source": SOURCE_HINT, "knowledge": KNOWLEDGE_HEARD,
             "source_npc_id": seen_npc_id, "source_quest_id": required.get(int(q.id))}
            for q in quests if int(q.id) in verdicts]
    if not rows:
        return []
    await upsert_leads(session, character_id, rows)
    return [r["quest_id"] for r in rows]


async def record_hints_viewed(owner_user_id: int, character_id: int, *, npc_id: Optional[int] = None,
                              location_id: Optional[int] = None, cards: Iterable[dict] = (),
                              boards: Iterable[dict] = ()) -> List[int]:
    """Source 7 entry, after a real view of quest cards (the NPC list, a board, the location's boards): own
    session, commits. Only for the viewer's OWN character (`owner_user_id` = the requester; staff looking at
    someone else's character writes nothing). The caller caps the time and swallows errors."""
    card_ids = locked_card_ids(cards)
    board_ids = locked_board_ids(boards)
    if not card_ids and not board_ids:
        return []
    async with async_session() as session:
        owner = (await session.execute(
            text("SELECT user_id, is_npc FROM characters WHERE id = :c"), {"c": int(character_id)})).first()
        if owner is None or owner[1] or owner[0] is None or int(owner[0]) != int(owner_user_id):
            return []
        if npc_id is not None and location_id is None:
            location_id = (await _npc_locations(session, [npc_id])).get(int(npc_id))
        required = await _required_by(session, card_ids, board_ids)
        written = await record_hints(session, character_id, location_id, npc_id, required)
        if written:
            await session.commit()
            quest_lead_notify.schedule([character_id])
        return written


# ------------------------------------------------------------------------------------------------ source 2
# Stage 2: an AI NPC gets a short list of REAL rumours (quests of other NPCs the character can take right now) and
# may retell one; the hidden tag `[зацепка N]` of its reply writes a `heard` / `rumour` lead (`record_rumour`).
RUMOUR_MAX = 5                    # rumours per prompt (~5 short lines)
RUMOUR_REGION_ROLES = frozenset({"guard", "innkeeper"})   # these hear the whole region; others: here + neighbours
RUMOUR_EVAL_CHUNK = 20            # candidates per `_quest_cards` batch
RUMOUR_EVAL_MAX = 60              # never evaluate more candidates than this per reply
RUMOUR_GIST_MAX = 160
RUMOUR_GIST_MIN = 12
DIST_HERE, DIST_NEIGHBOUR, DIST_REGION = 0, 1, 2
LOCATION_PARENT_DEPTH = 20        # cycle guard of the region walk (as region_quests)

_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s+")
_EMPTY_QUOTES_RE = re.compile(r"«\s*»|\"\s*\"|„\s*“")


class Rumour(NamedTuple):
    quest_id: int
    npc_id: int
    npc_name: str
    location_id: int
    location_name: str
    distance: int       # DIST_HERE / DIST_NEIGHBOUR / DIST_REGION
    gist: str           # a neutral hint, never the title ('' = nothing usable: «ищет помощи»)


def rumour_gist(title: Optional[str], description: Optional[str], hint: Optional[str] = None) -> str:
    """What the rumour says (pure): the quest's «намёк» when it has one (stage 3 field), else the first sentence
    of its description — HTML stripped, the title cut out wherever it appears, trimmed to `RUMOUR_GIST_MAX`.
    '' when too little is left (the NPC then only says «ищет помощи»)."""
    text_ = re.sub(r"\s+", " ", crud.strip_html_tags(hint or "")).strip()
    if not text_:
        plain = re.sub(r"\s+", " ", crud.strip_html_tags(description or "")).strip()
        text_ = _SENTENCE_END_RE.split(plain, 1)[0] if plain else ""
    name = (title or "").strip()
    if name:
        text_ = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "", text_, flags=re.IGNORECASE)
    text_ = re.sub(r"\s+", " ", _EMPTY_QUOTES_RE.sub("", text_)).strip(" ,;:—–-")
    if len(text_) > RUMOUR_GIST_MAX:
        cut = text_[:RUMOUR_GIST_MAX - 1]
        text_ = (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,;:—–-") + "…"
    if name and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text_, flags=re.IGNORECASE):  # never a title
        return ""
    return text_ if len(text_) >= RUMOUR_GIST_MIN else ""


async def _is_jailed(session: AsyncSession, character_id: int) -> bool:
    row = (await session.execute(text("SELECT jailed_until FROM characters WHERE id = :c"),
                                 {"c": int(character_id)})).first()
    until = crud._as_datetime(row[0]) if row and row[0] is not None else None
    return until is not None and until > crud._utcnow()


async def region_location_ids(session: AsyncSession, region_id: int) -> Set[int]:
    """Every location whose region (the `SQL_RESOLVE_LOCATION` walk: district's region, else the location's own,
    else the nearest parent's) is `region_id`. Two small reads + an in-memory walk (no query per location)."""
    rows = (await session.execute(text("SELECT id, parent_id, district_id, region_id FROM Locations"))).fetchall()
    districts = {int(r[0]): (int(r[1]) if r[1] is not None else None) for r in (await session.execute(
        text("SELECT id, region_id FROM Districts"))).fetchall()}
    locations = {int(r[0]): (r[1], r[2], r[3]) for r in rows}
    cache: Dict[int, Optional[int]] = {}

    def region_of(loc_id: int) -> Optional[int]:
        if loc_id in cache:
            return cache[loc_id]
        cur, depth, found = loc_id, 0, None
        while cur is not None and depth <= LOCATION_PARENT_DEPTH and cur in locations:
            parent, district, own = locations[cur]
            found = districts.get(int(district)) if district is not None else None
            if found is None and own is not None:
                found = int(own)
            if found is not None:
                break
            cur, depth = (int(parent) if parent is not None else None), depth + 1
        cache[loc_id] = found
        return found

    return {loc for loc in locations if region_of(loc) == int(region_id)}


async def _rumour_radius(session: AsyncSession, speaker: dict) -> Dict[int, int]:
    """{location_id: distance} the speaker hears about: its location, its neighbours, and — for guards and
    innkeepers — every location of its region."""
    here = int(speaker["current_location_id"])
    out = {here: DIST_HERE}
    for (neighbour,) in (await session.execute(
            text("SELECT neighbor_id FROM LocationNeighbors WHERE location_id = :l"), {"l": here})).fetchall():
        out.setdefault(int(neighbour), DIST_NEIGHBOUR)
    if (speaker.get("npc_role") or "") in RUMOUR_REGION_ROLES:
        region_id = await reputation_read.location_region(session, here)
        if region_id:
            for loc in await region_location_ids(session, region_id):
                out.setdefault(int(loc), DIST_REGION)
    return out


SQL_RUMOUR_CANDIDATES = """
    SELECT q.id, q.npc_id, n.current_location_id, n.name, CASE WHEN h.quest_id IS NULL THEN 0 ELSE 1 END
    FROM quests q
    JOIN characters n ON n.id = q.npc_id AND n.is_npc = 1 AND n.npc_status = 'alive'
    LEFT JOIN quest_leads h ON h.character_id = :c AND h.quest_id = q.id
    WHERE q.source_type = 'npc' AND {prefilter} AND q.npc_id <> :speaker
      AND n.current_location_id IN ({locations})
      AND (h.quest_id IS NULL OR h.knowledge <> 'knows')
      AND NOT EXISTS (SELECT 1 FROM character_quests cq WHERE cq.character_id = :c AND cq.quest_id = q.id
                      AND cq.status IN ('active', 'completed'))
"""


async def rumour_candidates(session: AsyncSession, character_id: int, speaker: dict,
                            limit: int = RUMOUR_MAX, only_new: bool = False) -> List[Rumour]:
    """The rumours `speaker` (a `characters` row: id, npc_role, current_location_id) may tell this character:
    NPC quests of OTHER living NPCs within the radius that pass the lead predicate as READY (takeable now;
    repeatables, «Скрыть, где берут», faction-secret for non-members, held / finished excluded by the shared
    gates), the character does not `know` yet. Order: not yet heard first, then nearest, then quest id; one per
    giver; at most `limit`. `only_new`: only quests the character has no lead of at all. A prisoner hears none (nothing outside the prison is takeable). Read-only."""
    if speaker.get("current_location_id") is None or not await _is_player(session, character_id):
        return []
    if await _is_jailed(session, character_id):
        return []
    radius = await _rumour_radius(session, speaker)
    placeholders, params = crud._in_params("rl", sorted(radius))
    rows = (await session.execute(
        text(SQL_RUMOUR_CANDIDATES.format(prefilter=PREFILTER_SQL, locations=placeholders)),
        {**params, "c": int(character_id), "speaker": int(speaker["id"])})).fetchall()
    secrets = await quest_secrets.load(session, int(speaker["id"]), character_id)  # FEAT-260: not his to know
    rows = [r for r in rows if secrets.knows(r[0])]
    if only_new:
        rows = [r for r in rows if not int(r[4])]
    ordered = sorted(rows, key=lambda r: (int(r[4]), radius.get(int(r[2]), DIST_REGION), int(r[0])))
    ordered = ordered[:RUMOUR_EVAL_MAX]
    if not ordered:
        return []
    name_placeholders, name_params = crud._in_params("rn", sorted({int(r[2]) for r in ordered}))
    names = {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, name FROM Locations WHERE id IN ({name_placeholders})"), name_params)).fetchall()}
    out: List[Rumour] = []
    givers: Set[int] = set()
    for start in range(0, len(ordered), RUMOUR_EVAL_CHUNK):
        chunk = [r for r in ordered[start:start + RUMOUR_EVAL_CHUNK] if int(r[1]) not in givers]
        quests = {int(q.id): q for q in await load_lead_quests(session, [int(r[0]) for r in chunk])}
        verdicts = await eligible_quests(session, character_id, list(quests.values()), include_early=False)
        for r in chunk:
            qid, giver = int(r[0]), int(r[1])
            if giver in givers or qid not in verdicts or not verdicts[qid].ready:
                continue  # one rumour per giver: the first ready quest in the order above
            givers.add(giver)
            q = quests[qid]
            out.append(Rumour(qid, giver, r[3] or "", int(r[2]), names.get(int(r[2])) or "",
                              radius.get(int(r[2]), DIST_REGION),
                              rumour_gist(q.title, q.description, getattr(q, "lead_hint", None))))
            if len(out) >= limit:
                return out
    return out


async def record_rumour(session: AsyncSession, character_id: int, rumour: Rumour, teller_npc_id: Optional[int],
                        source_quest_id: Optional[int] = None) -> int:
    """The NPC retold `rumour` ([зацепка N] validated against the list given for this reply): a `heard` /
    `rumour` lead — giver, the giver's location, who told it. Never upgrades or downgrades an existing row (a
    `knows` lead stays `knows`; a repeated rumour changes nothing). The quest is re-checked against the lead
    prefilter (it may have been closed while the model was thinking). `source_quest_id`: the finished quest whose giver told it on parting
    (`record_follow_up`). No commit. Returns rows written."""
    if not await load_lead_quests(session, [rumour.quest_id]):
        return 0
    return await upsert_leads(session, character_id, [{
        "quest_id": int(rumour.quest_id), "npc_id": int(rumour.npc_id), "location_id": int(rumour.location_id),
        "source": SOURCE_RUMOUR, "knowledge": KNOWLEDGE_HEARD, "source_npc_id": int(teller_npc_id) if teller_npc_id is not None else None,
        "source_quest_id": int(source_quest_id) if source_quest_id is not None else None}])


async def record_follow_up(session: AsyncSession, character_id: int, quest_id: int) -> int:
    """The character completed `quest_id` and got nothing new from it: its giver mentions ONE job nearby — a
    rumour lead (`heard`) with `source_quest_id` = the finished quest. Only a non-repeatable NPC quest whose giver
    is alive and placed; only a quest the character has no lead of (`rumour_candidates`: takeable now, nearest
    first). A lead already written for this completion -> nothing (a retry). FEAT-260: a character who stands somewhere
    else (turned in from the journal) heard nothing from the giver — the lead then names no teller. No commit. Returns
    rows written."""
    speaker = (await session.execute(text(
        "SELECT n.id, n.npc_role, n.current_location_id, "
        "(SELECT me.current_location_id FROM characters me WHERE me.id = :c) AS here FROM quests q JOIN characters n ON n.id = q.npc_id "
        "WHERE q.id = :q AND q.source_type = 'npc' AND q.quest_type = :standard "
        "AND n.is_npc = 1 AND n.npc_status = :alive AND n.current_location_id IS NOT NULL "
        "AND EXISTS (SELECT 1 FROM character_quests cq WHERE cq.character_id = :c AND cq.quest_id = q.id "
        "AND cq.status = 'completed') "
        "AND NOT EXISTS (SELECT 1 FROM quest_leads l WHERE l.character_id = :c AND l.source_quest_id = q.id "
        "AND l.source IN (:rumour, :after))"),
        {"q": int(quest_id), "c": int(character_id), "standard": QUEST_TYPE_STANDARD, "alive": NPC_STATUS_ALIVE,
         "rumour": SOURCE_RUMOUR, "after": SOURCE_AFTER_QUEST})).mappings().first()
    if speaker is None:
        return 0
    found = await rumour_candidates(session, character_id, dict(speaker), limit=1, only_new=True)
    if not found:
        return 0
    near = speaker["here"] is not None and int(speaker["here"]) == int(speaker["current_location_id"])
    return await record_rumour(session, character_id, found[0], int(speaker["id"]) if near else None,
                               source_quest_id=int(quest_id))


# ------------------------------------------------------------------------------------------------ world close
async def mark_missed(session: AsyncSession, quest_id: int, now: Optional[datetime] = None) -> List[int]:
    """The world closed the quest (a turn-in or a gone target): every lead of it the character never took gets
    change `missed`. No commit (the closing transaction). Returns the character ids (the caller schedules the
    batched notification — it reads the stamps, so a rolled-back close tells nothing)."""
    now = now or crud._utcnow()
    not_taken = ("NOT EXISTS (SELECT 1 FROM character_quests cq WHERE cq.character_id = quest_leads.character_id "
                 "AND cq.quest_id = quest_leads.quest_id)")
    character_ids = [int(r[0]) for r in (await session.execute(
        text(f"SELECT character_id FROM quest_leads WHERE quest_id = :q AND {not_taken}"),
        {"q": int(quest_id)})).fetchall()]
    if character_ids:
        await session.execute(text(
            f"UPDATE quest_leads SET change_kind = '{CHANGE_MISSED}', changed_at = :now "
            f"WHERE quest_id = :q AND {not_taken}"), {"q": int(quest_id), "now": now})
    return character_ids


async def mark_missed_best_effort(session: AsyncSession, quest_id: int, now: Optional[datetime] = None) -> None:
    """`mark_missed` inside a SAVEPOINT: a failure never breaks the world close; schedules the notifications."""
    try:
        async with session.begin_nested():
            character_ids = await mark_missed(session, quest_id, now)
        if character_ids:
            quest_lead_notify.schedule(character_ids)
    except Exception as exc:
        logger.warning("Отметка «опоздала» в зацепках не удалась (quest %s): %s", quest_id, exc)


# ------------------------------------------------------------------------------------------------ unread
SQL_UNREAD = """
    SELECT COUNT(*) FROM quest_leads l
    LEFT JOIN quest_lead_reads r ON r.character_id = l.character_id
    WHERE l.character_id = :c AND l.hidden_at IS NULL AND l.changed_at IS NOT NULL
      AND (r.seen_at IS NULL OR l.changed_at > r.seen_at)
"""


async def _seen_at(session: AsyncSession, character_id: int) -> Optional[datetime]:
    row = (await session.execute(text("SELECT seen_at FROM quest_lead_reads WHERE character_id = :c"),
                                 {"c": int(character_id)})).first()
    return crud._as_datetime(row[0]) if row else None


def _is_unread(changed_at: Optional[datetime], seen_at: Optional[datetime]) -> bool:
    return changed_at is not None and (seen_at is None or changed_at > seen_at)


async def unread_count(session: AsyncSession, character_id: int) -> dict:
    """`GET /locations/quest-leads/unread`: the notebook tab counter (hidden records do not count)."""
    count = (await session.execute(text(SQL_UNREAD), {"c": int(character_id)})).scalar() or 0
    return {"character_id": int(character_id), "unread": int(count)}


async def mark_read(session: AsyncSession, character_id: int) -> dict:
    """`POST /locations/quest-leads/read`: everything changed until now is read. Commits."""
    now = crud._utcnow()
    result = await session.execute(text("UPDATE quest_lead_reads SET seen_at = :now WHERE character_id = :c"),
                                   {"c": int(character_id), "now": now})
    if not result.rowcount:
        await session.execute(text(f"{_insert_ignore(session)} INTO quest_lead_reads (character_id, seen_at) "
                                   f"VALUES (:c, :now)"), {"c": int(character_id), "now": now})
    await session.commit()
    return {"character_id": int(character_id), "seen_at": now, "unread": 0}


# ------------------------------------------------------------------------------------------------ markers
async def npc_markers(session: AsyncSession, character_id: int, location_id: int,
                      prison: Optional[Set[int]] = None) -> List[dict]:
    """§3.3: [{npc_id, offer, turn_in}] of the NPCs standing in L that carry a marker for this character.
    `offer` = «!» (a known quest takeable now); `turn_in` = «?» 'ready' | 'pending' | None (every quest type).
    `prison` (FEAT-248, the character is jailed): outside the prison -> []."""
    if prison is not None and int(location_id) not in prison:
        return []
    npc_ids = [int(r[0]) for r in (await session.execute(
        text("SELECT id FROM characters WHERE is_npc = 1 AND npc_status = 'alive' AND current_location_id = :loc"),
        {"loc": int(location_id)})).fetchall()]
    if not npc_ids:
        return []
    placeholders, params = crud._in_params("mn", npc_ids)
    known = [int(r[0]) for r in (await session.execute(
        text(f"SELECT q.id FROM quest_leads l JOIN quests q ON q.id = l.quest_id "
             f"WHERE l.character_id = :c AND l.knowledge = 'knows' AND q.source_type = 'npc' "
             f"AND q.npc_id IN ({placeholders}) AND {PREFILTER_BASE_SQL}"),
        {**params, "c": int(character_id)})).fetchall()]
    offers: Set[int] = set()
    if known:  # a lead row exists for each: «Скрыть, где берут» does not hide what the character already knows
        quests = await load_lead_quests(session, known, allow_hidden=True)
        verdicts = await eligible_quests(session, character_id, quests, include_early=False, allow_hidden=True)
        offers = {int(q.npc_id) for q in quests if int(q.id) in verdicts and verdicts[int(q.id)].ready}
    turn_ins = await crud.npc_turn_in_marks(session, character_id, npc_ids)
    return [{"npc_id": npc, "offer": npc in offers, "turn_in": turn_ins.get(npc)}
            for npc in npc_ids if npc in offers or npc in turn_ins]


# ------------------------------------------------------------------------------------------------ journal
SQL_LEADS = """
    SELECT l.quest_id, l.npc_id, l.location_id, l.source, l.knowledge, l.pinned, l.hidden_at,
           l.created_at, l.updated_at,
           q.is_active, q.world_closed_at, q.source_type, q.npc_id, q.board_id, q.title,
           q.faction_id, q.min_faction_rank_id, q.place_location_id,
           l.source_npc_id, l.source_quest_id, l.changed_at, l.change_kind, q.lead_hint
    FROM quest_leads l JOIN quests q ON q.id = l.quest_id
    WHERE l.character_id = :c
    ORDER BY l.updated_at DESC, l.quest_id DESC
"""


class _Lead(NamedTuple):
    quest_id: int
    npc_id: Optional[int]
    location_id: Optional[int]
    source: str
    knowledge: str
    pinned: bool
    hidden_at: Optional[datetime]
    created_at: Optional[datetime]
    updated_at: Optional[datetime]
    quest_active: bool
    world_closed_at: Optional[datetime]
    kind: str
    giver_id: Optional[int]
    board_id: Optional[int]
    title: str
    faction_id: Optional[int]
    min_faction_rank_id: Optional[int]
    place_location_id: Optional[int]
    source_npc_id: Optional[int]
    source_quest_id: Optional[int]
    changed_at: Optional[datetime]
    change_kind: Optional[str]
    lead_hint: Optional[str] = None   # stage 3 «намёк»


def _lead(row) -> _Lead:
    return _Lead(
        int(row[0]), int(row[1]) if row[1] is not None else None, int(row[2]) if row[2] is not None else None,
        row[3], row[4], bool(row[5]), crud._as_datetime(row[6]), crud._as_datetime(row[7]),
        crud._as_datetime(row[8]), bool(row[9]), crud._as_datetime(row[10]), row[11] or schemas.QUEST_SOURCE_NPC,
        int(row[12]) if row[12] is not None else None, int(row[13]) if row[13] is not None else None, row[14],
        row[15], row[16], int(row[17]) if row[17] is not None else None,
        int(row[18]) if row[18] is not None else None, int(row[19]) if row[19] is not None else None,
        crud._as_datetime(row[20]), row[21], row[22] if len(row) > 22 else None)


async def _characters(session: AsyncSession, ids: Iterable) -> Dict[int, dict]:
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    placeholders, params = crud._in_params("lc", ids)
    rows = (await session.execute(
        text(f"SELECT id, name, sex, avatar, is_npc, npc_status, current_location_id, npc_role FROM characters "
             f"WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): {"name": r[1], "sex": r[2], "avatar": r[3], "is_npc": bool(r[4]), "npc_status": r[5],
                        "location_id": r[6], "npc_role": r[7]} for r in rows}


class _HeldState(NamedTuple):
    """What the character's own rows of a quest say about its lead."""
    status: Optional[str] = None            # taken / done / failed; None = open (never held, or takeable again)
    accepted_at: Optional[datetime] = None  # the latest take
    completed_at: Optional[datetime] = None
    failed_at: Optional[datetime] = None    # the latest failure
    beaten: bool = False                    # FEAT-260: that failure = somebody else finished the world quest first
    cooldown: bool = False                  # open, but the retake cooldown still runs


_NEVER_HELD = _HeldState()


async def _held_states(session: AsyncSession, character_id: int, quest_ids: List[int],
                       now: datetime) -> Dict[int, _HeldState]:
    """{quest_id: _HeldState} of the quests the character has any row of. Several rows (retakes): active wins,
    then completed, then the failures — final (`quest_failure.retake_block`) -> `failed`, else open again. An
    abandoned / expired row leaves the lead open."""
    if not quest_ids:
        return {}
    placeholders, params = crud._in_params("lt", quest_ids)
    rows = (await session.execute(
        text(f"SELECT cq.quest_id, "
             f"MAX(CASE WHEN cq.status = 'active' THEN 1 ELSE 0 END), "
             f"MAX(CASE WHEN cq.status = 'completed' THEN 1 ELSE 0 END), "
             f"MAX(CASE WHEN cq.status = 'completed' THEN cq.completed_at END), "
             f"MAX(CASE WHEN cq.status = 'failed' THEN COALESCE(cq.failed_at, cq.accepted_at) END), "
             f"MAX(cq.accepted_at), MAX(q.fail_is_final), MAX(q.retry_cooldown_minutes), "
             f"MAX(CASE WHEN cq.status = 'failed' AND cq.fail_reason = :beaten "
             f"THEN COALESCE(cq.failed_at, cq.accepted_at) END) "
             f"FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
             f"WHERE cq.character_id = :c AND cq.quest_id IN ({placeholders}) GROUP BY cq.quest_id"),
        {**params, "c": int(character_id), "beaten": quest_failure.REASON_WORLD_CLOSED})).fetchall()
    failed_ids = [int(r[0]) for r in rows if not r[1] and not r[2] and r[4] is not None]
    penalised = await quest_failure.last_failures(session, character_id, failed_ids) if failed_ids else {}
    out: Dict[int, _HeldState] = {}
    for quest_id, active, done, completed_at, failed_at, accepted_at, is_final, cooldown, beaten_at in rows:
        block = None
        if active:
            status: Optional[str] = STATUS_TAKEN
        elif done:
            status = STATUS_DONE
        else:
            block = quest_failure.retake_block(is_final, cooldown, penalised.get(int(quest_id)), now)
            status = STATUS_FAILED if block and block[0] == quest_failure.PLAYER_STATUS_FAILED_FINAL else None
        out[int(quest_id)] = _HeldState(
            status, crud._as_datetime(accepted_at), crud._as_datetime(completed_at), crud._as_datetime(failed_at),
            beaten_at is not None and beaten_at == failed_at,
            bool(block and block[0] == quest_failure.PLAYER_STATUS_COOLDOWN))
    return out


def _npc_gone(state: Optional[dict]) -> bool:
    return state is None or not state["is_npc"] or state["npc_status"] != NPC_STATUS_ALIVE \
        or state["location_id"] is None


def _older(stamp: Optional[datetime], now: datetime, days: int) -> bool:
    return stamp is not None and stamp < now - timedelta(days=days)


async def _location_info(session: AsyncSession, location_ids: Iterable) -> Dict[int, dict]:
    """{location_id: {name, region_id, region_name}} (region via `reputation_read.location_region`)."""
    ids = sorted({int(i) for i in location_ids if i is not None})
    if not ids:
        return {}
    placeholders, params = crud._in_params("ll", ids)
    names = {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, name FROM Locations WHERE id IN ({placeholders})"), params)).fetchall()}
    regions = {i: await reputation_read.location_region(session, i) for i in ids if i in names}
    region_ids = sorted({r for r in regions.values() if r is not None})
    region_names: Dict[int, str] = {}
    if region_ids:
        r_placeholders, r_params = crud._in_params("lr", region_ids)
        region_names = {int(r[0]): r[1] for r in (await session.execute(
            text(f"SELECT id, name FROM Regions WHERE id IN ({r_placeholders})"), r_params)).fetchall()}
    return {i: {"name": names.get(i), "region_id": regions.get(i),
                "region_name": region_names.get(regions.get(i)) if regions.get(i) is not None else None}
            for i in ids}


async def _journal_views(session: AsyncSession, character_id: int, views: Iterable[str], *,
                         with_titles: bool = False) -> dict:
    """The derived journal (§3.1 / §3.7): {"counts": {...}, view: [entries]} for each requested view."""
    views = set(views)
    now = crud._utcnow()
    leads = [_lead(r) for r in (await session.execute(text(SQL_LEADS), {"c": int(character_id)})).fetchall()]
    if not leads:
        return {"counts": {**{v: 0 for v in VIEWS}, "unread": 0}, **{v: [] for v in views}}
    seen_at = await _seen_at(session, character_id)

    # --- cheap pass: taken / done / failed / missed / faction-hidden / archive / hidden (no gate evaluation) ---
    held = await _held_states(session, character_id, [l.quest_id for l in leads], now)
    open_ids = [l.quest_id for l in leads if (held.get(l.quest_id) or _NEVER_HELD).status is None]
    dead_target = await quest_world.dead_target_quest_ids(session, open_ids) if open_ids else set()
    givers = await _characters(session, [l.giver_id for l in leads if l.kind == schemas.QUEST_SOURCE_NPC])
    boards = await crud.board_rows(session, [l.board_id for l in leads
                                             if l.kind == schemas.QUEST_SOURCE_BOARD and l.board_id])
    faction_gates = await faction_read.quest_faction_gates(
        session, int(character_id), [(l.faction_id, l.min_faction_rank_id) for l in leads])

    classified = []  # (lead, status or None = open, view)
    for l in leads:
        state = held.get(l.quest_id) or _NEVER_HELD
        status: Optional[str] = state.status
        if status is None:
            missed = (not l.quest_active or l.world_closed_at is not None or l.quest_id in dead_target
                      or (l.kind == schemas.QUEST_SOURCE_NPC and _npc_gone(givers.get(l.giver_id)
                                                                           if l.giver_id else None))
                      or (l.kind == schemas.QUEST_SOURCE_BOARD
                          and not (l.board_id and (boards.get(l.board_id) or {}).get("is_active"))))
            if missed:  # gone after the character failed it: it cannot be taken again, but they were not late —
                # unless somebody else finished it while they held it (FEAT-260)
                status = STATUS_FAILED if state.failed_at is not None and not state.beaten else STATUS_MISSED
            if status is None and faction_gates.gate(l.faction_id, l.min_faction_rank_id).hidden:
                continue  # a secret faction's quest the character no longer may see: not listed at all
        if l.hidden_at is not None:
            view = VIEW_HIDDEN
        elif l.pinned:
            view = VIEW_ACTIVE
        elif status == STATUS_TAKEN:
            view = VIEW_ACTIVE  # for as long as the quest is active
        elif status in (STATUS_DONE, STATUS_FAILED):
            ended_at = state.completed_at if status == STATUS_DONE else state.failed_at
            view = VIEW_ARCHIVE if _older(ended_at or l.updated_at, now, ARCHIVE_CLOSED_DAYS) else VIEW_ACTIVE
        elif status == STATUS_MISSED:
            view = VIEW_ARCHIVE if _older(l.world_closed_at or l.updated_at, now, ARCHIVE_CLOSED_DAYS) \
                else VIEW_ACTIVE
        else:
            # a failed / abandoned attempt refreshes the lead: it must not drop into the archive at once
            touched = max((t for t in (l.updated_at, state.accepted_at, state.failed_at) if t is not None),
                          default=None)
            view = VIEW_ARCHIVE if _older(touched, now, ARCHIVE_OPEN_DAYS) else VIEW_ACTIVE
        classified.append((l, status, view))

    counts = {v: sum(1 for _l, _s, view in classified if view == v) for v in VIEWS}
    counts["unread"] = sum(1 for l, _s, view in classified
                           if view != VIEW_HIDDEN and _is_unread(l.changed_at, seen_at))
    wanted = [(l, s, v) for l, s, v in classified if v in views]
    # newest first per view, capped
    per_view: Dict[str, list] = {v: [] for v in views}
    for item in wanted:
        if len(per_view[item[2]]) < LEADS_MAX_ROWS:
            per_view[item[2]].append(item)
    selected = [item for v in views for item in per_view[v]]

    # --- gates for the open entries of the selected views: ONE `_quest_cards` batch ---
    # (a lead row exists for each: «Скрыть, где берут» of a source-7 quest does not hide it here)
    open_quests = await load_lead_quests(session, [l.quest_id for l, s, _v in selected if s is None],
                                         allow_hidden=True)
    details = await gate_details(session, character_id, open_quests) if open_quests else {}
    statuses = {qid: d.status for qid, d in details.items()}
    # an open quest the gates drop (faction-hidden after a rank / membership change) is not listed
    # (a retake cooldown is dropped by the gates too, but the lead stays: «рано» until it ends)
    cooling = {qid for qid, s in held.items() if s.cooldown} - set(statuses)
    hidden_by_gates = {int(q.id) for q in open_quests} - set(statuses) - cooling

    me = (await session.execute(text("SELECT sex FROM characters WHERE id = :c"), {"c": int(character_id)})).first()
    my_sex = me[0] if me else None
    # stage 3: the letters of the selected entries ({quest_id: (seal, sealed)})
    letters = await _letters(session, character_id, [l.quest_id for l, _s, _v in selected])
    # source 7: variant A (the FEAT-245 «Где взять» is visible — the SAME read the requirement line uses) or B
    hint_ids = [l.quest_id for l, _s, _v in selected if l.source == SOURCE_HINT]
    where_known: Set[int] = set()
    if hint_ids:
        ctx = quest_requirements.RequirementContext(session, int(character_id))
        where_known = {q for q, hint in (await ctx.source_hints(hint_ids)).items() if hint}
    npcs = await _characters(session, [l.npc_id or l.giver_id for l, _s, _v in selected
                                       if l.kind == schemas.QUEST_SOURCE_NPC]
                             + [l.source_npc_id for l, _s, _v in selected
                                if l.source in (SOURCE_HINT, SOURCE_RUMOUR)])

    def _filed_at(l: _Lead) -> Optional[int]:
        """The location a record is filed under: source 7 variant A -> the real giver's place (the NPC's current
        location / the board's location), variant B -> where the locked card was seen; else the stored one."""
        if l.source == SOURCE_HINT and l.quest_id in where_known:
            if l.kind == schemas.QUEST_SOURCE_NPC and l.giver_id:
                return (npcs.get(l.giver_id) or {}).get("location_id") or l.location_id
            if l.kind == schemas.QUEST_SOURCE_BOARD and l.board_id:
                return (boards.get(l.board_id) or {}).get("location_id") or l.location_id
        return l.location_id if l.location_id is not None else l.place_location_id

    # a rumour names where its teller stands (the teller's current location)
    teller_places = [(npcs.get(l.source_npc_id) or {}).get("location_id") for l, _s, _v in selected
                     if l.source == SOURCE_RUMOUR and l.source_npc_id]
    places = await _location_info(session, [_filed_at(l) for l, _s, _v in selected]
                                  + [l.location_id for l, _s, _v in selected if l.source == SOURCE_HINT]
                                  + teller_places)
    out: dict = {"counts": counts}
    for v in views:
        out[v] = []
    for l, status, view in selected:
        if status is None:
            if l.quest_id in hidden_by_gates:
                continue
            status = STATUS_READY if statuses.get(l.quest_id) == STATUS_READY else STATUS_EARLY
        lock = (details.get(l.quest_id) or GateDetail(status)).lock if status == STATUS_EARLY else None
        if status == STATUS_EARLY and l.quest_id in cooling:
            lock = lt.LOCK_OTHER
        npc_id = (l.npc_id or l.giver_id) if l.kind == schemas.QUEST_SOURCE_NPC else None
        npc = npcs.get(npc_id) if npc_id else None
        location_id = _filed_at(l)
        place = places.get(location_id) if location_id is not None else None
        board = boards.get(l.board_id) if l.board_id else None
        hint = None
        if l.source == SOURCE_HINT:
            hint = HINT_WHERE if l.quest_id in where_known else HINT_UNKNOWN
            seen_place = places.get(l.location_id) if l.location_id is not None else None
            seen_npc = npcs.get(l.source_npc_id) if l.source_npc_id else None
            text_ = lt.hint_text(
                where_known=hint == HINT_WHERE, status=status, character_sex=my_sex,
                seen_location=seen_place["name"] if seen_place else None,
                seen_npc=seen_npc["name"] if seen_npc else None,
                target=lt.hint_target(npc_name=npc["name"] if npc else None,
                                      board_name=board["name"] if board else None,
                                      location_name=place["name"] if place else None),
                title=l.title if hint == HINT_UNKNOWN else None,
                character_id=character_id, quest_id=l.quest_id,
                # the NPC who showed the locked card gives the required quest too -> «у него же»
                same_giver=bool(l.kind == schemas.QUEST_SOURCE_NPC and l.giver_id
                                and l.source_npc_id == l.giver_id),
                npc_sex=npc["sex"] if npc else None, lock_kind=lock)
            if hint == HINT_UNKNOWN:
                npc_id, npc = None, None  # «где взять — не знаю»: the giver is not revealed
        else:
            teller = npcs.get(l.source_npc_id) if l.source == SOURCE_RUMOUR and l.source_npc_id else None
            teller_place = places.get(teller["location_id"]) if teller and teller.get("location_id") is not None \
                else None
            text_ = lt.lead_text(source=l.source, status=status, kind=l.kind, character_sex=my_sex,
                                 npc_sex=npc["sex"] if npc else None, npc_name=npc["name"] if npc else None,
                                 location_name=place["name"] if place else None,
                                 board_name=board["name"] if board else None,
                                 npc_role=npc["npc_role"] if npc else None,
                                 character_id=character_id, quest_id=l.quest_id, lock_kind=lock,
                                 teller_name=teller["name"] if teller else None,
                                 teller_location=teller_place["name"] if teller_place else None,
                                 parting=l.source == SOURCE_RUMOUR and l.source_quest_id is not None
                                 and l.source_npc_id is not None,
                                 untold=l.source == SOURCE_RUMOUR and l.source_npc_id is None)
        letter = letters.get(l.quest_id)
        # stage 3: a sealed letter tells only its seal — no text, no place, no «рано», no hint (owner 2026-12-20)
        sealed = bool(letter and letter[1] and l.source == SOURCE_LETTER)
        if sealed:
            text_ = lt.sealed_letter_text(letter[0])
            npc_id, npc, location_id, place = None, None, None, None
        unread = _is_unread(l.changed_at, seen_at) and view != VIEW_HIDDEN
        entry = {
            "quest_id": l.quest_id, "kind": l.kind, "npc_id": npc_id,
            "npc_name": npc["name"] if npc else None, "npc_avatar": npc["avatar"] if npc else None,
            "source": l.source, "knowledge": l.knowledge, "status": status, "hint": hint,
            "text": text_,
            "status_note": lt.status_note(status, my_sex, character_id=character_id, quest_id=l.quest_id),
            "pinned": l.pinned, "hidden": l.hidden_at is not None,
            "created_at": l.created_at, "updated_at": l.updated_at,
            "unread": unread, "change_kind": l.change_kind if unread else None,
            # stage 3: an opened letter is «read», not «seen with my own eyes»
            "change_note": lt.change_note(
                lt.CHANGE_NOTE_LETTER if (letter and not letter[1] and l.source == SOURCE_LETTER
                                          and l.change_kind == CHANGE_KNOWS) else l.change_kind,
                my_sex, character_id=character_id, quest_id=l.quest_id)
            if unread else None,
            "gist": (rumour_gist(l.title, None, l.lead_hint) or None) if l.lead_hint and not sealed else None,
            "letter": {"sealed": bool(letter[1]), "seal_name": letter[0]} if letter else None,
            "_location_id": location_id, "_place": place, "_sealed": sealed,
        }
        if sealed:
            entry["status_note"] = None
        if with_titles:
            entry["quest_title"] = l.title
        out[view].append(entry)
    for v in views:
        out[v] = _group(out[v])
    return out


async def _letters(session: AsyncSession, character_id: int, quest_ids: Iterable[int]) -> Dict[int, tuple]:
    """Stage 3: {quest_id: (seal_name, sealed)} of the letters the character got for these quests."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = crud._in_params("lq", ids)
    return {int(r[0]): (r[1] or lt.FALLBACK_SEAL, r[2] is None) for r in (await session.execute(
        text(f"SELECT quest_id, seal_name, opened_at FROM quest_letters_sent WHERE character_id = :c "
             f"AND quest_id IN ({placeholders})"), {**params, "c": int(character_id)})).fetchall()}


def _group(entries: List[dict]) -> List[dict]:
    """Region -> location groups. Region order: the newest lead first; locations likewise; inside a location
    pinned first, then `updated_at` desc. Leads without a region -> «Прочие места» (region_id None)."""
    regions: Dict[Optional[int], dict] = {}
    epoch = datetime.min
    for e in entries:
        place = e.pop("_place") or {}
        location_id = e.pop("_location_id")
        sealed = e.pop("_sealed", False)
        region_id = place.get("region_id")
        if sealed:  # stage 3: sealed letters are kept apart — where they lead is unknown until opened
            region = regions.setdefault(SEALED_GROUP_KEY, {
                "region_id": None, "region_name": SEALED_REGION_NAME, "locations": {}, "_newest": epoch, "unread": 0})
            place = {"name": SEALED_LOCATION_NAME}
        else:
            region = regions.setdefault(region_id, {
                "region_id": region_id, "region_name": place.get("region_name") if region_id is not None
                else OTHER_REGION_NAME, "locations": {}, "_newest": epoch, "unread": 0})
        if region_id is not None and not region["region_name"]:
            region["region_name"] = OTHER_REGION_NAME
        loc = region["locations"].setdefault(location_id, {
            "location_id": location_id, "location_name": place.get("name"), "entries": [], "_newest": epoch,
            "unread": 0})
        loc["entries"].append(e)
        if e.get("unread"):
            loc["unread"] += 1
            region["unread"] += 1
        stamp = e["updated_at"] or epoch
        loc["_newest"] = max(loc["_newest"], stamp)
        region["_newest"] = max(region["_newest"], stamp)
    out = []
    for region in sorted(regions.values(), key=lambda r: r["_newest"], reverse=True):
        locations = []
        for loc in sorted(region["locations"].values(), key=lambda x: x["_newest"], reverse=True):
            loc["entries"].sort(key=lambda e: (e["updated_at"] or epoch), reverse=True)
            loc["entries"].sort(key=lambda e: not e["pinned"])  # stable: pinned first, newest inside each part
            locations.append({k: v for k, v in loc.items() if k != "_newest"})
        out.append({"region_id": region["region_id"], "region_name": region["region_name"],
                    "unread": region["unread"], "locations": locations})
    return out


async def journal(session: AsyncSession, character_id: int, view: str) -> dict:
    """`GET /locations/quest-leads`: {character_id, view, counts, regions}."""
    data = await _journal_views(session, character_id, [view])
    return {"character_id": int(character_id), "view": view, "counts": data["counts"], "regions": data[view]}


async def admin_journal(session: AsyncSession, character_id: int) -> dict:
    """Admin: all three views at once, every entry with `quest_title`."""
    data = await _journal_views(session, character_id, VIEWS, with_titles=True)
    return {"character_id": int(character_id), "counts": data["counts"],
            "views": {v: data[v] for v in VIEWS}}


async def update_lead(session: AsyncSession, character_id: int, quest_id: int, *,
                      pinned: Optional[bool] = None, hidden: Optional[bool] = None) -> dict:
    """PATCH pin / hide. Pinning also restores a hidden lead. 404 «Зацепка не найдена» when the character has no
    such lead (the same answer for any foreign / unknown quest). Commits."""
    if pinned is None and hidden is None:
        raise HTTPException(status_code=422, detail=MSG_NOTHING_TO_CHANGE)
    row = (await session.execute(
        text("SELECT pinned, hidden_at FROM quest_leads WHERE character_id = :c AND quest_id = :q"),
        {"c": int(character_id), "q": int(quest_id)})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_LEAD_NOT_FOUND)
    new_pinned = bool(row[0]) if pinned is None else bool(pinned)
    hidden_at = crud._as_datetime(row[1])
    if hidden is True:
        hidden_at = hidden_at or crud._utcnow()
    elif hidden is False:
        hidden_at = None
    if pinned is True:
        hidden_at = None
    await session.execute(
        text("UPDATE quest_leads SET pinned = :p, hidden_at = :h WHERE character_id = :c AND quest_id = :q"),
        {"p": int(new_pinned), "h": hidden_at, "c": int(character_id), "q": int(quest_id)})
    await session.commit()
    return {"quest_id": int(quest_id), "pinned": new_pinned, "hidden": hidden_at is not None}
