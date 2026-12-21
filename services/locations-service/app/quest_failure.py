"""FEAT-221 §3.0 / §3.1 / §3.2 — quest failure: the fail claim, expiry of timed quests.

Failure is a terminal status of a ``character_quests`` row: ``status = 'failed'`` + ``failed_at``,
``fail_reason``, ``fail_text``. One claim (``UPDATE ... WHERE id = :id AND status = 'active'``) — the rowcount
decides who reports (and later notifies) the failure, so the lazy read paths, the sweep, the dialogue effect
and the admin can race safely. History, prerequisites and dailies keep reading ``status = 'completed'`` only:
a failure never counts as a completion and never pays.

Pieces:
* ``fail_rows`` — the claim; ``expire_due`` — timed rows past their deadline (``timeout``);
* ``check_fail_conditions`` — quest / current-stage fail conditions (any-of, ``condition``);
* ``refresh_character`` — the lazy pass every player read / write path runs (expiry + conditions + party
  membership sync) — the only function here that commits;
* ``last_failures`` / ``retake_block`` — retake cooldown and final failure (accept, NPC board, history);
* ``sweep_once`` / ``sweep_loop`` — the background pass (startup task of locations-service, kill switch
  ``QUEST_SWEEP_ENABLED``, period ``QUEST_SWEEP_SECONDS``; never under pytest) so offline players get their
  failure (and its notification) on time. Correctness never depends on the loop.

Self-contained raw SQL (no ``crud`` import: crud imports this module; ``quest_notify`` / ``database`` are
imported lazily by the sweep). Apart from ``refresh_character`` and the sweep nothing here commits — callers run
it inside their own transaction and notify (``quest_notify.notify_failures``) after their commit.
"""

import asyncio
import json
import logging
import sys
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import quest_anchor
import quest_courier
import quest_party
import quest_requirements as qr

logger = logging.getLogger(__name__)

STATUS_FAILED = "failed"

# fail_reason values (VARCHAR(20))
REASON_TIMEOUT = "timeout"
REASON_CONDITION = "condition"
REASON_DIALOGUE = "dialogue"
REASON_ADMIN = "admin"
REASON_ABANDONED = "abandoned"
REASON_PARTY_LEFT = "party_left"
REASON_PARTY_DISBANDED = "party_disbanded"
# FEAT-227: a world quest closed by someone else / its unique target killed by others — never penalising
REASON_WORLD_CLOSED = "world_closed"
REASON_TARGET_GONE = "target_gone"
# FEAT-253: the escorted NPC died / vanished — the only hard failure of an escort; never penalising (an escorted
# NPC cannot be attacked, so only an admin / a fate can kill him — not the player's fault)
REASON_ESCORT = "escort"
FAIL_REASONS = (REASON_TIMEOUT, REASON_CONDITION, REASON_DIALOGUE, REASON_ADMIN, REASON_ABANDONED,
                REASON_PARTY_LEFT, REASON_PARTY_DISBANDED, REASON_WORLD_CLOSED, REASON_TARGET_GONE,
                REASON_ESCORT)
# §3.1.2 / decision 9: leaving / losing the party never starts a cooldown or closes the quest for good
PENALISING_REASONS = (REASON_TIMEOUT, REASON_CONDITION, REASON_DIALOGUE, REASON_ADMIN, REASON_ABANDONED)

FAIL_TEXT_MAX = 255
TEXT_TIMEOUT = "Время вышло"
TEXT_PARTY_LEFT = "Вы покинули отряд"
TEXT_PARTY_DISBANDED = "Отряд распался"
TEXT_ADMIN = "Провалено администрацией"
TEXT_ABANDONED = "Вы отказались от задания"
TEXT_CONDITION_PREFIX = "Провал: "
TEXT_WORLD_CLOSED = "Вас опередили: дело уже сделано"  # FEAT-227
TEXT_TARGET_GONE = "Цель уничтожена другими"          # FEAT-227
# FEAT-227: reasons whose text is the whole 409 answer (no «Задание провалено: » prefix)
PLAIN_DETAIL_REASONS = (REASON_WORLD_CLOSED, REASON_TARGET_GONE)

# FEAT-242: the deadline every daily / weekly quest gets at accept (a shorter own `time_limit_minutes` wins).
# Missing it removes the quest quietly — status 'expired', no failure, no penalty, no retake block.
STATUS_EXPIRED = "expired"
REASON_EXPIRED = "expired"  # stored in fail_reason of an expired row (never in FAIL_REASONS / PENALISING_REASONS)
TEXT_EXPIRED = "Срок задания истёк"
REPEAT_LIMIT_MINUTES = {"daily": 24 * 60, "weekly": 7 * 24 * 60}

# §3.1.1: a turn-in reserved before the deadline finishes; the expiry skips such a row for this long
TURN_IN_RESERVATION_MINUTES = 10
EXPIRE_BATCH_LIMIT = 500
FAIL_CHECK_BATCH_LIMIT = 200  # sweep: rows with fail conditions evaluated per pass (oldest stamp first)

# player-facing texts (409 / 400 / abandon / notifications)
MSG_TIME_IS_UP = "Время на задание вышло"
MSG_FAILED = "Задание провалено: {reason}"
MSG_RETAKE_FINAL = "Задание провалено — взять его снова нельзя"
MSG_RETAKE_COOLDOWN = "Задание можно взять снова после {when}"
MSG_ABANDON_FAILED = "Задание провалено (вы отказались)"
MSK_OFFSET = timedelta(hours=3)
MSK_FORMAT = "%d.%m %H:%M"
MSK_SUFFIX = " (МСК)"

# board / history statuses of a quest closed by a failure
PLAYER_STATUS_FAILED_FINAL = "failed_final"
PLAYER_STATUS_COOLDOWN = "cooldown"

# sweep loop (§3.3)
SWEEP_DEFAULT_SECONDS = 60
SWEEP_MIN_SECONDS = 15
SWEEP_FIRST_DELAY_SECONDS = 30


def _utcnow() -> datetime:
    """Naive UTC now (same convention as ``crud._utcnow``). A seam for tests."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(prefix: str, ids: List[int]):
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


def _clip(fail_text: Optional[str]) -> Optional[str]:
    fail_text = (fail_text or "").strip()
    return fail_text[:FAIL_TEXT_MAX] or None


def format_msk(moment: datetime) -> str:
    """Naive UTC -> «14.12 18:30 (МСК)»."""
    return (moment + MSK_OFFSET).strftime(MSK_FORMAT) + MSK_SUFFIX


def as_utc(moment: Optional[datetime]) -> Optional[datetime]:
    """Naive UTC -> timezone-aware UTC (serialised with +00:00 for the frontend)."""
    return moment.replace(tzinfo=timezone.utc) if moment is not None else None


def reason_text(fail_text: Optional[str]) -> str:
    """What failed the quest, without the «Провал: » prefix of a condition text."""
    fail_text = (fail_text or "").strip()
    if fail_text.startswith(TEXT_CONDITION_PREFIX):
        fail_text = fail_text[len(TEXT_CONDITION_PREFIX):]
    return fail_text


def accept_deadline(quest_type: Optional[str], own_limit_minutes: Optional[int], issue_items,
                    now: datetime) -> Tuple[Optional[datetime], bool]:
    """FEAT-221 + FEAT-242: (deadline_at, quiet) of a row taken at `now`.

    A daily / weekly quest without issued items (courier quests keep their own failure rules) gets the repeat
    limit (24 h / 7 d); its own `time_limit_minutes` wins when it is shorter or equal (that deadline is a real
    FEAT-221 timeout -> failure). quiet = the repeat limit decided the deadline (expiry removes the row quietly).
    Any other quest: its own limit (a timeout) or no deadline."""
    own = int(own_limit_minutes) if own_limit_minutes else None
    repeat = REPEAT_LIMIT_MINUTES.get(quest_type or "")
    if repeat is not None and quest_courier.parse_issue_items(issue_items):
        repeat = None
    if repeat is not None and (own is None or repeat < own):
        return now + timedelta(minutes=repeat), True
    return (now + timedelta(minutes=own), False) if own else (None, False)


def failure_detail(failure: Dict) -> str:
    """The 409 / response text for a failure dict (``fail_rows`` shape): «Время на задание вышло» for a
    timeout, FEAT-242 «Срок задания истёк» for a quiet expiry, else «Задание провалено: …»."""
    if failure.get("reason") == REASON_EXPIRED:
        return TEXT_EXPIRED
    if failure.get("reason") == REASON_TIMEOUT:
        return MSG_TIME_IS_UP
    if failure.get("reason") in PLAIN_DETAIL_REASONS and failure.get("fail_text"):
        return str(failure["fail_text"])  # FEAT-227: «Вас опередили: дело уже сделано»
    return MSG_FAILED.format(reason=reason_text(failure.get("fail_text")) or TEXT_ADMIN)


async def fail_rows(
    session: AsyncSession, cq_ids: Iterable[int], reason: str, fail_text: Optional[str] = None,
    now: Optional[datetime] = None, failed_at: Optional[datetime] = None,
) -> List[Dict]:
    """The fail claim: every ACTIVE row among `cq_ids` -> ``failed`` (ascending ids = one lock order).

    `failed_at` defaults to `now` (the expiry passes the real moment, the deadline). The open stage-path row
    (FEAT-220) is closed at `failed_at`; ``ending_stage_id`` stays NULL. Party runs left without an active row
    become ``failed`` with the same reason. Returns one dict per row THIS call failed —
    ``{character_quest_id, character_id, quest_id, party_run_id, reason, fail_text, failed_at}`` — for the
    after-commit notification. No commit."""
    if reason not in FAIL_REASONS:
        raise ValueError(f"unknown fail reason {reason!r}")
    ids = sorted({int(i) for i in cq_ids})
    if not ids:
        return []
    now = now or _utcnow()
    failed_at = failed_at or now
    fail_text = _clip(fail_text)
    placeholders, params = _in("fr", ids)
    rows = (await session.execute(
        text(f"SELECT id, character_id, quest_id, party_run_id FROM character_quests "
             f"WHERE status = 'active' AND id IN ({placeholders}) ORDER BY id"), params)).fetchall()
    failures: List[Dict] = []
    for row in rows:
        result = await session.execute(
            text("UPDATE character_quests SET status = :failed, failed_at = :at, fail_reason = :reason, "
                 "fail_text = :text WHERE id = :cq AND status = 'active'"),
            {"failed": STATUS_FAILED, "at": failed_at, "reason": reason, "text": fail_text, "cq": int(row[0])})
        if not result.rowcount:
            continue  # someone else (turn-in, another failure) got there first
        await session.execute(
            text("UPDATE character_quest_stages SET completed_at = :at "
                 "WHERE character_quest_id = :cq AND completed_at IS NULL"),
            {"at": failed_at, "cq": int(row[0])})
        failures.append({
            "character_quest_id": int(row[0]), "character_id": int(row[1]), "quest_id": int(row[2]),
            "party_run_id": int(row[3]) if row[3] is not None else None,
            "reason": reason, "fail_text": fail_text, "failed_at": failed_at,
        })
    # FEAT-229: the penalty / stolen parcels of a penalising failure are claimed with it (this call won the rows)
    if reason in PENALISING_REASONS and failures:
        await quest_courier.claim_penalties(session, failures)
    run_ids = {f["party_run_id"] for f in failures if f["party_run_id"] is not None}
    if run_ids:
        await quest_party.close_empty_runs(session, run_ids, reason, now)
    return failures


async def expire_due(
    session: AsyncSession, character_id: Optional[int] = None, limit: int = EXPIRE_BATCH_LIMIT,
    now: Optional[datetime] = None,
) -> List[Dict]:
    """§3.1: fail active rows whose deadline has passed (``fail_reason = 'timeout'``, ``failed_at`` = the
    deadline). A row with a turn-in reserved less than ``TURN_IN_RESERVATION_MINUTES`` ago is skipped (that
    turn-in finishes). A party row takes its whole run along (all active rows share the deadline) — unless any
    row of the run holds a fresh reservation. `character_id` limits the scan to one character's rows (lazy read
    paths); without it the oldest deadlines go first (sweep). No commit.
    FEAT-242: a row (run) with ``quiet_expiry`` is not failed but removed quietly (`expire_quietly`)."""
    now = now or _utcnow()
    reserved_after = now - timedelta(minutes=TURN_IN_RESERVATION_MINUTES)
    sql = ("SELECT id, party_run_id, deadline_at, quiet_expiry FROM character_quests "
           "WHERE status = 'active' AND deadline_at IS NOT NULL AND deadline_at <= :now "
           "AND (turn_in_started_at IS NULL OR turn_in_started_at < :reserved_after)")
    params: Dict = {"now": now, "reserved_after": reserved_after, "limit": int(limit)}
    if character_id is not None:
        sql += " AND character_id = :cid"
        params["cid"] = int(character_id)
    rows = (await session.execute(text(sql + " ORDER BY deadline_at, id LIMIT :limit"), params)).fetchall()
    if not rows:
        return []
    groups: Dict[object, List[int]] = {}
    deadlines: Dict[object, datetime] = {}
    quiet: Dict[object, bool] = {}
    run_ids = sorted({int(r[1]) for r in rows if r[1] is not None})
    blocked_runs = set()
    if run_ids:
        placeholders, run_params = _in("er", run_ids)
        run_params["reserved_after"] = reserved_after
        blocked_runs = {int(r[0]) for r in (await session.execute(
            text(f"SELECT DISTINCT party_run_id FROM character_quests WHERE status = 'active' "
                 f"AND party_run_id IN ({placeholders}) AND turn_in_started_at IS NOT NULL "
                 f"AND turn_in_started_at >= :reserved_after"), run_params)).fetchall()}
    for r in rows:
        key = ("run", int(r[1])) if r[1] is not None else ("cq", int(r[0]))
        if key[0] == "run" and key[1] in blocked_runs:
            continue
        groups.setdefault(key, []).append(int(r[0]))
        deadlines.setdefault(key, r[2])
        quiet.setdefault(key, bool(r[3]))
    failures: List[Dict] = []
    for key in sorted(groups, key=lambda k: (k[0], k[1])):
        ids = groups[key]
        if key[0] == "run":
            ids = await quest_party.active_run_rows(session, [key[1]])
        at = _as_datetime(deadlines[key]) or now
        if quiet[key]:
            failures += await expire_quietly(session, ids, now=now, expired_at=at)
        else:
            failures += await fail_rows(session, ids, REASON_TIMEOUT, TEXT_TIMEOUT, now=now, failed_at=at)
    return failures


async def expire_quietly(session: AsyncSession, cq_ids: Iterable[int], now: Optional[datetime] = None,
                         expired_at: Optional[datetime] = None) -> List[Dict]:
    """FEAT-242: every ACTIVE row among `cq_ids` -> ``status = 'expired'`` (``failed_at`` = `expired_at`, the
    deadline; ``fail_reason = 'expired'``; no fail text). Not a failure: no penalty claim, never listed in
    «Проваленные», never a retake block (``last_failures`` reads ``status = 'failed'``), never a completion. The
    open stage-path row is closed; a party run left without an active row is closed with reason 'expired'.
    Returns ``fail_rows``-shaped dicts (reason 'expired') for the neutral notice. No commit."""
    ids = sorted({int(i) for i in cq_ids})
    if not ids:
        return []
    now = now or _utcnow()
    expired_at = expired_at or now
    placeholders, params = _in("eq", ids)
    rows = (await session.execute(
        text(f"SELECT id, character_id, quest_id, party_run_id FROM character_quests "
             f"WHERE status = 'active' AND id IN ({placeholders}) ORDER BY id"), params)).fetchall()
    out: List[Dict] = []
    for row in rows:
        result = await session.execute(
            text("UPDATE character_quests SET status = :expired, failed_at = :at, fail_reason = :reason, "
                 "fail_text = NULL WHERE id = :cq AND status = 'active'"),
            {"expired": STATUS_EXPIRED, "at": expired_at, "reason": REASON_EXPIRED, "cq": int(row[0])})
        if not result.rowcount:
            continue
        await session.execute(
            text("UPDATE character_quest_stages SET completed_at = :at "
                 "WHERE character_quest_id = :cq AND completed_at IS NULL"),
            {"at": expired_at, "cq": int(row[0])})
        out.append({
            "character_quest_id": int(row[0]), "character_id": int(row[1]), "quest_id": int(row[2]),
            "party_run_id": int(row[3]) if row[3] is not None else None,
            "reason": REASON_EXPIRED, "fail_text": TEXT_EXPIRED, "failed_at": expired_at,
        })
    run_ids = {e["party_run_id"] for e in out if e["party_run_id"] is not None}
    if run_ids:
        await quest_party.close_empty_runs(session, run_ids, REASON_EXPIRED, now)
    return out


def _as_datetime(value) -> Optional[datetime]:
    """A DATETIME column value (aiomysql: datetime; SQLite: ISO string) as a naive datetime."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else \
            (value - value.utcoffset()).replace(tzinfo=None)
    if isinstance(value, str):
        try:
            return _as_datetime(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


# ------------------------------------------------------------------------------------------- fail conditions

def parse_conditions(raw) -> List[dict]:
    """A stored fail-condition list (MySQL JSON via text() / SQLite: a string) -> [dict]."""
    if isinstance(raw, (str, bytes)):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError):
            return []
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def fail_requirements(conditions: Iterable[dict], npc_id: Optional[int],
                      board_id: Optional[int] = None, anchor=None) -> List["qr.Requirement"]:
    """Stored records -> requirements (kinds outside ``FAIL_CONDITION_KINDS`` dropped); a reputation record
    without its own region judges the region of the quest anchor — the giver `npc_id`, else (FEAT-222) the
    board `board_id`; FEAT-223: `anchor` (``quest_anchor.AnchorRef``) of an item / place quest."""
    extra = {k: v for k, v in quest_anchor.ref_params(anchor).items() if k not in ("npc_id", "board_id")}
    out = []
    for raw in conditions:
        requirement = qr.requirement_from_dict(raw, qr.FAIL_CONDITION_KINDS)
        if requirement is None:
            continue
        if requirement.kind == qr.REQ_REPUTATION_TIER and not requirement.params.get("region_id"):
            requirement = qr.Requirement(requirement.kind,
                                         {**requirement.params, "npc_id": npc_id, "board_id": board_id, **extra})
        out.append(requirement)
    return out


async def condition_texts(ctx: "qr.RequirementContext", conditions: Iterable[dict],
                          npc_id: Optional[int], board_id: Optional[int] = None, anchor=None) -> List[dict]:
    """§3.10 / decision 21: what the player sees — «Провал, если: …» — as [{kind, text}] (the state that fails
    the quest; dialogue texts, faction quests named «секретное задание»). Conditions that can never fire (a
    deleted NPC / quest / item) and open ones (no region) are left out."""
    results = await qr.evaluate(ctx, fail_requirements(conditions, npc_id, board_id, anchor), dialogue=True)
    out: List[dict] = []
    for r in results:
        if r.text == qr.TEXT_UNAVAILABLE:
            continue
        entry = {"kind": r.kind, "text": r.text}
        if entry not in out:
            out.append(entry)
    return out


async def met_condition(ctx: "qr.RequirementContext", conditions: Iterable[dict],
                        npc_id: Optional[int], board_id: Optional[int] = None, anchor=None) -> Optional[str]:
    """Any-of: the text of the first MET fail condition, None when none is met. Unresolvable / broken records
    are never met (a failure must not come from missing data)."""
    for r in await qr.evaluate(ctx, fail_requirements(conditions, npc_id, board_id, anchor), dialogue=True):
        if r.met:
            return r.text
    return None


async def check_fail_conditions(
    session: AsyncSession, character_id: Optional[int] = None, now: Optional[datetime] = None,
    limit: Optional[int] = None, stamp: bool = False,
) -> List[Dict]:
    """§3.2.1: fail ACTIVE rows (not overdue, no fresh turn-in reservation) whose quest-level fail conditions
    or the fail conditions of their CURRENT stage have a met record (``fail_reason = 'condition'``,
    ``fail_text`` = «Провал: » + the condition text). `character_id` = one character (lazy read paths);
    without it (sweep) the `limit` rows with the oldest ``fail_checked_at`` go first and get stamped
    (`stamp`). One requirement context per character. No commit."""
    now = now or _utcnow()
    sql = ("SELECT cq.id, cq.character_id, q.npc_id, q.fail_conditions, qs.fail_conditions, q.board_id, "
           "q.source_type, q.place_location_id, q.turn_in_mode, q.turn_in_npc_id, q.turn_in_board_id, "
           "cq.anchor_location_id "
           "FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
           "LEFT JOIN quest_stages qs ON qs.id = cq.current_stage_id AND qs.quest_id = cq.quest_id "
           "WHERE cq.status = 'active' AND (q.fail_conditions IS NOT NULL OR qs.fail_conditions IS NOT NULL) "
           "AND (cq.deadline_at IS NULL OR cq.deadline_at > :now) "
           "AND (cq.turn_in_started_at IS NULL OR cq.turn_in_started_at < :reserved_after)")
    params: Dict = {"now": now, "reserved_after": now - timedelta(minutes=TURN_IN_RESERVATION_MINUTES)}
    if character_id is not None:
        sql += " AND cq.character_id = :cid ORDER BY cq.id"
        params["cid"] = int(character_id)
    else:
        sql += " ORDER BY cq.fail_checked_at IS NOT NULL, cq.fail_checked_at, cq.id"
    if limit is not None:
        sql += " LIMIT :limit"
        params["limit"] = int(limit)
    rows = (await session.execute(text(sql), params)).fetchall()
    if not rows:
        return []
    contexts: Dict[int, qr.RequirementContext] = {}
    to_fail: List[Tuple[int, str]] = []
    for row in rows:
        cq_id, cid, npc_id, quest_raw, stage_raw = row[:5]
        board_id = row[5] if len(row) > 5 else None  # FEAT-222: region anchor of a board quest
        anchor = None  # FEAT-223 D15: item / place quests (FEAT-224 D11: + personal)
        if len(row) > 11 and row[6] in quest_anchor.SOURCELESS_ANCHOR_SOURCES:
            anchor = quest_anchor.AnchorRef(row[6], None, None, row[7], row[8], row[9], row[10], row[11])
        conditions = parse_conditions(quest_raw) + parse_conditions(stage_raw)
        if not conditions:
            continue
        ctx = contexts.setdefault(int(cid), qr.RequirementContext(session, int(cid), now))
        try:
            met = await met_condition(ctx, conditions, int(npc_id) if npc_id is not None else None,
                                      int(board_id) if board_id is not None else None, anchor)
        except Exception:  # a broken read must never break the player's request or the sweep
            logger.exception("Fail conditions of character quest %s could not be evaluated", cq_id)
            continue
        if met:
            to_fail.append((int(cq_id), TEXT_CONDITION_PREFIX + met))
    if stamp:
        placeholders, stamp_params = _in("fs", [int(r[0]) for r in rows])
        stamp_params["now"] = now
        await session.execute(
            text(f"UPDATE character_quests SET fail_checked_at = :now WHERE id IN ({placeholders})"), stamp_params)
    failures: List[Dict] = []
    for cq_id, fail_text in to_fail:
        failures += await fail_rows(session, [cq_id], REASON_CONDITION, fail_text, now=now)
    return failures


async def refresh_character(session: AsyncSession, character_id: int, now: Optional[datetime] = None) -> List[Dict]:
    """§3.2.1 evaluation point of every player read / write path: expiry + fail conditions of the
    character's active rows + party membership sync of the character's runs (§3.4.4: left the party ->
    ``party_left``, party gone -> ``party_disbanded``). COMMITS when something failed; returns the failures for
    ``quest_notify.notify_failures`` (after this commit). A failing party read is logged and skipped — it must
    never be mistaken for "the party is gone" nor break the player's request."""
    now = now or _utcnow()
    failures = await expire_due(session, character_id=int(character_id), now=now)
    failures += await check_fail_conditions(session, character_id=int(character_id), now=now)
    try:
        failures += await quest_party.sync_character_runs(session, int(character_id), now)
    except Exception:
        logger.exception("Party quest sync of character %s failed", character_id)
    # FEAT-227: world quests closed meanwhile (safety net) + stages asking to kill a unique mob that is dead
    changed = False
    try:
        import quest_world  # lazy: quest_world imports this module
        failures += await quest_world.fail_closed_holders(session, character_id=int(character_id), now=now)
        found, changed = await quest_world.apply_dead_targets(session, character_id=int(character_id), now=now)
        failures += found
    except Exception:
        logger.exception("World quest checks of character %s failed", character_id)
    if failures or changed:
        await session.commit()
    return failures


# ------------------------------------------------------------------------------------- retake after failure

async def last_failures(session: AsyncSession, character_id: int,
                        quest_ids: Optional[Iterable[int]] = None) -> Dict[int, datetime]:
    """{quest_id: latest failed_at} of the character's failures with a PENALISING reason (leaving / losing
    the party never counts, decision 9)."""
    reasons, params = _in("pr", list(PENALISING_REASONS))
    params["cid"] = int(character_id)
    sql = (f"SELECT quest_id, MAX(failed_at) FROM character_quests WHERE character_id = :cid "
           f"AND status = :failed AND fail_reason IN ({reasons})")
    params["failed"] = STATUS_FAILED
    if quest_ids is not None:
        ids = sorted({int(q) for q in quest_ids})
        if not ids:
            return {}
        q_placeholders, q_params = _in("pq", ids)
        sql += f" AND quest_id IN ({q_placeholders})"
        params.update(q_params)
    rows = (await session.execute(text(sql + " GROUP BY quest_id"), params)).fetchall()
    return {int(r[0]): _as_datetime(r[1]) for r in rows if r[1] is not None}


def retake_block(fail_is_final, retry_cooldown_minutes, last_failed_at: Optional[datetime],
                 now: datetime) -> Optional[Tuple[str, Optional[datetime]]]:
    """§3.1.2: does a past (penalising) failure keep the quest closed? -> ('failed_final', None) /
    ('cooldown', available_again_at naive UTC) / None (may be taken)."""
    if last_failed_at is None:
        return None
    if fail_is_final:
        return PLAYER_STATUS_FAILED_FINAL, None
    if retry_cooldown_minutes:
        again = last_failed_at + timedelta(minutes=int(retry_cooldown_minutes))
        if again > now:
            return PLAYER_STATUS_COOLDOWN, again
    return None


def retake_message(block: Tuple[str, Optional[datetime]]) -> str:
    """400 text of `retake_block`'s answer."""
    status, again = block
    if status == PLAYER_STATUS_FAILED_FINAL:
        return MSG_RETAKE_FINAL
    return MSG_RETAKE_COOLDOWN.format(when=format_msk(again))


# -------------------------------------------------------------------------------------------------- sweep

def sweep_enabled() -> bool:
    """Kill switch ``QUEST_SWEEP_ENABLED`` (default on); never under pytest (tests call ``sweep_once``)."""
    if "pytest" in sys.modules:
        return False
    from config import settings
    return bool(getattr(settings, "QUEST_SWEEP_ENABLED", True))


def sweep_period() -> int:
    from config import settings
    return max(SWEEP_MIN_SECONDS, int(getattr(settings, "QUEST_SWEEP_SECONDS", SWEEP_DEFAULT_SECONDS)
                                      or SWEEP_DEFAULT_SECONDS))


async def _sweep_quest_choices(session: AsyncSession) -> List[Dict]:
    import quest_choices  # lazy: quest_choices -> crud -> this module
    return await quest_choices.sweep_step(session)


async def sweep_once(session_factory=None, now: Optional[datetime] = None) -> List[Dict]:
    """One pass (§3.3): (1) expiry of up to 500 overdue rows, (2) fail conditions of up to 200 rows (oldest
    ``fail_checked_at`` first, stamped), (3) party membership sync of up to 200 active runs (oldest
    ``checked_at`` first, stamped), (4) FEAT-227 world: holders of closed world quests -> ``world_closed``, the
    dead-unique-target rule (killers progress, the rest ``target_gone``), then the reconciliation of deaths /
    resets without their chronicle entry, (5) FEAT-231 staff alerts still pending. Each step its own
    commit, notifications after it; a failing step is logged and the next one still runs. Returns the
    failures of the pass."""
    import quest_notify  # lazy: quest_notify -> crud -> this module
    if session_factory is None:
        from database import async_session as session_factory
    now = now or _utcnow()
    all_failures: List[Dict] = []
    import quest_world  # lazy: quest_world imports this module
    steps = (
        ("expiry", lambda s: expire_due(s, limit=EXPIRE_BATCH_LIMIT, now=now)),
        ("fail conditions", lambda s: check_fail_conditions(s, now=now, limit=FAIL_CHECK_BATCH_LIMIT, stamp=True)),
        ("party sync", lambda s: quest_party.sync_active_runs(s, now=now, limit=quest_party.SYNC_BATCH_LIMIT)),
        # FEAT-227: closed world quests' holders + rows standing before a dead unique mob
        ("world", lambda s: quest_world.sweep_world(s, now=now)),
        # FEAT-229: failure consequences still pending (offline players, lost calls) — own commits per row
        ("fail consequences", quest_courier.sweep_step),
        # FEAT-257: gifts of decisions made by a post that are still owed — own sessions / commits per row
        ("quest choices", _sweep_quest_choices),
    )
    for name, step in steps:
        try:
            async with session_factory() as session:
                failures = await step(session)
                await session.commit()
        except Exception:
            logger.exception("Quest sweep step '%s' failed", name)
            continue
        if failures:
            all_failures += failures
            await quest_notify.notify_failures(failures)
    # FEAT-227: unique-mob deaths whose world event is missing (a lost nudge) — own sessions / commits
    try:
        failures = await quest_world.reconcile_deaths(session_factory, now=now)
    except Exception:
        logger.exception("Quest sweep step 'world deaths' failed")
        failures = []
    if failures:
        all_failures += failures
        await quest_notify.notify_failures(failures)
    # FEAT-231: staff alerts about world events a lost call left pending (own sessions; never raises)
    try:
        import world_alerts  # lazy: world_alerts -> region_quests -> quest_world -> this module
        await world_alerts.sweep_step(session_factory, now=now)
    except Exception:
        logger.exception("Quest sweep step 'world alerts' failed")
    # FEAT-252: «судьба жителя» — queued / stale fates applied, pending ones alerted (own sessions; never raises)
    try:
        import npc_fates  # lazy: npc_fates -> crud (at call time) -> this module
        await npc_fates.sweep_step(session_factory, now=now)
    except Exception:
        logger.exception("Quest sweep step 'npc fates' failed")
    # FEAT-253: escorts — end rules (time, jail, death, leader), lost arrivals, owed stops, orphan pointers
    try:
        import quest_escort  # lazy: quest_escort -> crud (at call time) -> this module
        await quest_escort.sweep_step(session_factory, now=now)
    except Exception:
        logger.exception("Quest sweep step 'escorts' failed")
    return all_failures


async def sweep_loop() -> None:
    """Startup task: first pass after ``SWEEP_FIRST_DELAY_SECONDS``, then every ``sweep_period()`` seconds.
    Never dies on an error (logged); stops on cancellation (shutdown)."""
    period = sweep_period()
    logger.info("Quest sweep started (every %s s)", period)
    await asyncio.sleep(SWEEP_FIRST_DELAY_SECONDS)
    while True:
        try:
            failures = await sweep_once()
            if failures:
                logger.info("Quest sweep failed %s character quest(s)", len(failures))
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Quest sweep pass failed")
        await asyncio.sleep(period)
