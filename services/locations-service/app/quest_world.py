"""FEAT-227 — world quests (a quest that exists once in the world), unique mobs as world events, the world
chronicle.

World quest (``quests.is_world = 1``, ``quest_type = 'standard'`` only) = a RACE: many may take it, the first
successful turn-in wins. Its state lives in ``world_quest_states``: ``open -> reserved -> closed``.

* ``reserve`` (turn-in, committed BEFORE the timed reservation and the collect-item take): one turn-in at a time
  holds the quest for ``RESERVATION_TTL_SECONDS`` so a loser never loses his collected items; a crash is covered
  by the TTL; every refusal after it releases it (``release``).
* ``close_turn_in`` (inside the completion transaction, together with the payout): the conditional
  ``UPDATE ... WHERE status <> 'closed'`` is THE atomic guarantee — exactly one turn-in commits the close; it also
  stamps ``quests.world_closed_at`` and writes the chronicle entry.
* ``after_close`` (after the winner's commit): every remaining active row fails with ``world_closed`` («Вас
  опередили: дело уже сделано», non-penalising) and the open GM offers are revoked.
* Safety nets (``quest_failure.refresh_character`` / ``sweep_once``): ``fail_closed_holders`` — an accept that
  slipped in after the close, a crash between the commit and ``after_close``.

Gone quests (hidden everywhere, take refused with 409): ``world_closed_at IS NOT NULL``, or the stageless /
first-stage objectives hold a ``kill_mob`` of a DEAD unique template (world and ordinary quests alike).

Unique mobs (character-service ``mob_templates.is_unique`` + ``unique_mob_deaths``, read from the shared DB):
``sync_unique_death`` (internal route + sweep reconciliation) writes the chronicle entry (idempotent by
``source_key``), fails the non-killers standing on a stage that asks to kill it (``target_gone``) and closes the
open world quests whose first stage asks for it when nobody holds them any more. ``apply_dead_targets`` is the
same rule for a row that ENTERS such a stage later (killers get the objective done, the others fail).

Self-contained raw SQL like ``quest_failure`` (no ``crud`` import: crud / main import this module). Nothing here
commits unless the docstring says so.
"""

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

import models
import quest_failure
import quest_party
import quest_stages

logger = logging.getLogger(__name__)

STATUS_OPEN = "open"
STATUS_RESERVED = "reserved"
STATUS_CLOSED = "closed"
WORLD_STATUSES = (STATUS_OPEN, STATUS_RESERVED, STATUS_CLOSED)
CLOSED_BY_TURN_IN = "turn_in"
CLOSED_BY_TARGET_GONE = "target_gone"
CLOSED_BY_ADMIN = "admin"
RESERVATION_TTL_SECONDS = 120

EVENT_QUEST_CLOSED = "world_quest_closed"
EVENT_QUEST_RESET = "world_quest_reset"
EVENT_MOB_KILLED = "unique_mob_killed"
EVENT_MOB_RESET = "unique_mob_reset"
EVENT_TYPES = (EVENT_QUEST_CLOSED, EVENT_QUEST_RESET, EVENT_MOB_KILLED, EVENT_MOB_RESET)

KILL_MOB = "kill_mob"
QUEST_TYPE_STANDARD = "standard"

# player-facing texts
MSG_BEATEN = "Вас опередили: дело уже сделано"
MSG_BUSY = "Это дело сейчас сдаёт другой игрок — попробуйте через минуту"
MSG_GONE = "Это дело уже сделано"
MSG_TARGET_DEAD = "Цель уже уничтожена"
MSG_ASSIGN_CLOSED = "Мировое задание уже закрыто"
OFFER_REVOKED_REASON = "Дело уже сделано"
# admin texts
MSG_NOT_WORLD = "Это не мировое задание"
MSG_ALREADY_OPEN = "Мировое задание уже открыто"
MSG_WORLD_ONLY_STANDARD = ("Мировым может быть только обычное задание (не ежедневное, не еженедельное, "
                           "не повторяемое)")

ADMIN_PAGE_SIZE_DEFAULT = 20
ADMIN_PAGE_SIZE_MAX = 100

# FEAT-262: the public chronicle on the home page — only what players may see.
PUBLIC_EVENT_TYPES = (EVENT_QUEST_CLOSED, EVENT_MOB_KILLED)
PUBLIC_CHRONICLE_DEFAULT = 8
PUBLIC_CHRONICLE_MAX = 30
SAFETY_NET_BATCH_LIMIT = 500
DEAD_TARGET_BATCH_LIMIT = 500
RECONCILE_BATCH_LIMIT = 100
TITLE_MAX = 255
MOB_NAME_MAX = 100
ENDING_TITLE_MAX = 100
CHARACTER_NAME_MAX = 255


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(prefix: str, ids: Sequence) -> Tuple[str, dict]:
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


def _json(raw):
    if isinstance(raw, (str, bytes)):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw


def _int_list(raw) -> List[int]:
    value = _json(raw)
    out: List[int] = []
    for v in value if isinstance(value, list) else []:
        try:
            if v is not None and not isinstance(v, bool) and int(v) not in out:
                out.append(int(v))
        except (TypeError, ValueError):
            continue
    return out


def _clip(value: Optional[str], limit: int) -> Optional[str]:
    return value[:limit] if isinstance(value, str) else value


def is_world(quest) -> bool:
    """The world flag of an ORM quest / row namespace (a MagicMock attribute is never a world flag)."""
    value = getattr(quest, "is_world", False)
    return isinstance(value, (bool, int)) and bool(value)


def gone_filter():
    """ORM clause of every player listing: the quest is not closed for the world."""
    return models.Quest.world_closed_at.is_(None)


async def _names(session: AsyncSession, character_ids: Iterable[int]) -> Dict[int, Optional[str]]:
    ids = sorted({int(c) for c in character_ids if c is not None})
    if not ids:
        return {}
    placeholders, params = _in("wn", ids)
    rows = (await session.execute(
        text(f"SELECT id, name FROM characters WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): r[1] for r in rows}


# ------------------------------------------------------------------------------------------ world state rows

async def ensure_state(session: AsyncSession, quest_id: int) -> None:
    """The state row of a world quest (``open``) when missing. No commit."""
    exists = (await session.execute(
        text("SELECT quest_id FROM world_quest_states WHERE quest_id = :q"), {"q": int(quest_id)})).first()
    if exists is None:
        await session.execute(
            text("INSERT INTO world_quest_states (quest_id, status) VALUES (:q, :open)"),
            {"q": int(quest_id), "open": STATUS_OPEN})


async def state_of(session: AsyncSession, quest_id: int) -> Optional[dict]:
    row = (await session.execute(
        text("SELECT status, reserved_cq_id, reserved_at, closed_at, closed_by, winner_character_id, "
             "winner_party_run_id, ending_stage_id, ending_title FROM world_quest_states WHERE quest_id = :q"),
        {"q": int(quest_id)})).first()
    if row is None:
        return None
    return {"status": row[0], "reserved_cq_id": row[1], "reserved_at": quest_failure._as_datetime(row[2]),
            "closed_at": quest_failure._as_datetime(row[3]), "closed_by": row[4], "winner_character_id": row[5],
            "winner_party_run_id": row[6], "ending_stage_id": row[7], "ending_title": row[8]}


async def world_states(session: AsyncSession, quest_ids: Iterable[int]) -> Dict[int, dict]:
    """{quest_id: {status, closed_at, closed_by, winner_name, ending_title}} (admin QuestRead / list chip).
    A world quest without a state row reads as open."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in("ws", ids)
    rows = (await session.execute(
        text(f"SELECT quest_id, status, closed_at, closed_by, winner_character_id, ending_title "
             f"FROM world_quest_states WHERE quest_id IN ({placeholders})"), params)).fetchall()
    names = await _names(session, [r[4] for r in rows])
    out = {q: {"status": STATUS_OPEN, "closed_at": None, "closed_by": None, "winner_name": None,
               "ending_title": None} for q in ids}
    for r in rows:
        out[int(r[0])] = {"status": r[1], "closed_at": quest_failure.as_utc(quest_failure._as_datetime(r[2])),
                          "closed_by": r[3], "winner_name": names.get(int(r[4])) if r[4] is not None else None,
                          "ending_title": r[5]}
    return out


# --------------------------------------------------------------------------------------------- turn-in race

async def reserve(session: AsyncSession, quest_id: int, cq_id: int, now: Optional[datetime] = None) -> bool:
    """Take (or refresh / steal a stale) reservation of the world quest for the character quest `cq_id`.
    COMMITS. True = reserved by this turn-in."""
    now = now or _utcnow()
    await ensure_state(session, quest_id)
    result = await session.execute(
        text("UPDATE world_quest_states SET status = :reserved, reserved_cq_id = :cq, reserved_at = :now "
             "WHERE quest_id = :q AND (status = :open OR (status = :reserved AND "
             "(reserved_cq_id = :cq OR reserved_at IS NULL OR reserved_at < :stale)))"),
        {"reserved": STATUS_RESERVED, "cq": int(cq_id), "now": now, "q": int(quest_id), "open": STATUS_OPEN,
         "stale": now - timedelta(seconds=RESERVATION_TTL_SECONDS)})
    await session.commit()
    return result.rowcount == 1


async def release(session: AsyncSession, quest_id: int, cq_id: int) -> None:
    """Give a reservation back (a refusal after it). Own commit; never raises."""
    try:
        try:
            await session.rollback()
        except Exception:
            pass
        await session.execute(
            text("UPDATE world_quest_states SET status = :open, reserved_cq_id = NULL, reserved_at = NULL "
                 "WHERE quest_id = :q AND status = :reserved AND reserved_cq_id = :cq"),
            {"open": STATUS_OPEN, "q": int(quest_id), "reserved": STATUS_RESERVED, "cq": int(cq_id)})
        await session.commit()
    except Exception:
        logger.exception("World quest %s reservation of cq %s could not be released (TTL covers it)",
                         quest_id, cq_id)


async def _event(session: AsyncSession, event_type: str, source_key: str, now: datetime, **fields) -> None:
    """INSERT one chronicle row (raises IntegrityError on a duplicate `source_key`). No commit."""
    columns = ["event_type", "source_key", "created_at"] + sorted(fields)
    values = {"event_type": event_type, "source_key": source_key[:128], "created_at": now}
    for k in sorted(fields):
        v = fields[k]
        values[k] = json.dumps(v) if k == "participant_ids" and v is not None else v
    await session.execute(
        text(f"INSERT INTO world_events ({', '.join(columns)}) VALUES ({', '.join(':' + c for c in columns)})"),
        values)


async def _leads_missed(session: AsyncSession, quest_id: int, now: datetime) -> None:
    """FEAT-249: the leads of a quest the world just closed become «опоздала» (a SAVEPOINT — never breaks the
    close). Imported here, not at the top: quest_leads imports this module."""
    import quest_leads
    await quest_leads.mark_missed_best_effort(session, quest_id, now)


async def close_turn_in(session: AsyncSession, *, quest_id: int, quest_title: Optional[str], character_id: int,
                        cq_id: int, run_id: Optional[int], ending: Optional[dict],
                        participant_ids: Sequence[int], now: Optional[datetime] = None) -> bool:
    """THE claim of the world: close the quest for this turn-in (no commit — the caller commits it with the
    payout). False = somebody else closed it (the caller rolls back, pays nothing)."""
    now = now or _utcnow()
    await ensure_state(session, quest_id)
    ending = ending or {}
    ending_title = _clip(ending.get("title"), ENDING_TITLE_MAX)
    result = await session.execute(
        text("UPDATE world_quest_states SET status = :closed, closed_at = :now, closed_by = :by, "
             "winner_character_id = :char, winner_character_quest_id = :cq, winner_party_run_id = :run, "
             "ending_stage_id = :stage, ending_title = :title, reserved_cq_id = NULL, reserved_at = NULL "
             "WHERE quest_id = :q AND status <> :closed"),
        {"closed": STATUS_CLOSED, "now": now, "by": CLOSED_BY_TURN_IN, "char": int(character_id),
         "cq": int(cq_id), "run": int(run_id) if run_id is not None else None,
         "stage": ending.get("stage_id"), "title": ending_title, "q": int(quest_id)})
    if result.rowcount != 1:
        return False
    await session.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                          {"now": now, "q": int(quest_id)})
    await _leads_missed(session, int(quest_id), now)  # FEAT-249: «опоздала» in the others' notebooks
    name = (await _names(session, [character_id])).get(int(character_id))
    await _event(session, EVENT_QUEST_CLOSED, f"wq_close:{int(quest_id)}:{int(cq_id)}", now,
                 quest_id=int(quest_id), quest_title=_clip(quest_title, TITLE_MAX), character_id=int(character_id),
                 character_name=_clip(name, CHARACTER_NAME_MAX),
                 participant_ids=sorted({int(p) for p in participant_ids}) or [int(character_id)],
                 party_run_id=int(run_id) if run_id is not None else None,
                 ending_stage_id=ending.get("stage_id"), ending_title=ending_title, closed_by=CLOSED_BY_TURN_IN)
    return True


async def fail_own_rows(session: AsyncSession, cq_id: int, now: Optional[datetime] = None) -> List[dict]:
    """The caller lost the race: his row (party: the whole run) fails with ``world_closed``. No commit."""
    ids = await quest_party.run_rows(session, cq_id)
    return await quest_failure.fail_rows(session, ids, quest_failure.REASON_WORLD_CLOSED,
                                         quest_failure.TEXT_WORLD_CLOSED, now=now or _utcnow())


async def reserve_or_refuse(session: AsyncSession, quest_id: int, cq_id: int, notify) -> None:
    """Turn-in step: reserve, else 409 — closed: the caller's row(s) fail «Вас опередили» (committed,
    notified through `notify(failures)`); reserved by another turn-in: «сейчас сдаёт другой игрок», nothing
    changes."""
    if await reserve(session, quest_id, cq_id):
        return
    current = await state_of(session, quest_id)
    if current is not None and current["status"] == STATUS_CLOSED:
        failures = await fail_own_rows(session, cq_id)
        await session.commit()
        await notify(failures)
        raise HTTPException(status_code=409, detail=MSG_BEATEN)
    raise HTTPException(status_code=409, detail=MSG_BUSY)


async def after_close(session: AsyncSession, quest_id: int, now: Optional[datetime] = None) -> List[dict]:
    """After the winner's commit: every remaining active row fails with ``world_closed`` (party runs close via
    ``fail_rows``) and the open GM offers of the quest are revoked. COMMITS; returns the failures (the caller
    notifies)."""
    now = now or _utcnow()
    rows = (await session.execute(
        text("SELECT id FROM character_quests WHERE quest_id = :q AND status = 'active' ORDER BY id"),
        {"q": int(quest_id)})).fetchall()
    failures = await quest_failure.fail_rows(session, [int(r[0]) for r in rows], quest_failure.REASON_WORLD_CLOSED,
                                             quest_failure.TEXT_WORLD_CLOSED, now=now)
    await revoke_offers(session, quest_id, now)
    await session.commit()
    return failures


async def revoke_offers(session: AsyncSession, quest_id: int, now: Optional[datetime] = None) -> None:
    """Open GM offers of a quest gone for the world -> ``revoked`` («Дело уже сделано», no revoking user).
    No commit."""
    await session.execute(
        text("UPDATE quest_assignments SET status = 'revoked', revoked_at = :now, revoked_by_user_id = NULL, "
             "fail_reason = :reason WHERE quest_id = :q AND status = 'offered'"),
        {"now": now or _utcnow(), "reason": OFFER_REVOKED_REASON, "q": int(quest_id)})


async def fail_closed_holders(session: AsyncSession, character_id: Optional[int] = None,
                              now: Optional[datetime] = None, limit: int = SAFETY_NET_BATCH_LIMIT) -> List[dict]:
    """Safety net: active rows of quests closed for the world -> ``world_closed``. No commit."""
    sql = ("SELECT cq.id FROM character_quests cq JOIN quests q ON q.id = cq.quest_id "
           "WHERE cq.status = 'active' AND q.world_closed_at IS NOT NULL")
    params: Dict = {"limit": int(limit)}
    if character_id is not None:
        sql += " AND cq.character_id = :cid"
        params["cid"] = int(character_id)
    rows = (await session.execute(text(sql + " ORDER BY cq.id LIMIT :limit"), params)).fetchall()
    if not rows:
        return []
    return await quest_failure.fail_rows(session, [int(r[0]) for r in rows], quest_failure.REASON_WORLD_CLOSED,
                                         quest_failure.TEXT_WORLD_CLOSED, now=now or _utcnow())


# ------------------------------------------------------------------------------------- unique mob deaths

async def open_deaths(session: AsyncSession, template_ids: Optional[Iterable[int]] = None) -> Dict[int, dict]:
    """{template_id: {death_id, killers, killed_at, location_id, battle_id}} of the un-reset deaths (character-
    service ``unique_mob_deaths``, shared DB). A missing table (character-service not migrated yet) reads as
    «nobody is dead» — a quest never disappears because of missing data."""
    sql = ("SELECT id, mob_template_id, killer_character_ids, killed_at, location_id, battle_id "
           "FROM unique_mob_deaths WHERE reset_at IS NULL")
    params: Dict = {}
    if template_ids is not None:
        ids = sorted({int(t) for t in template_ids if t is not None})
        if not ids:
            return {}
        placeholders, params = _in("ud", ids)
        sql += f" AND mob_template_id IN ({placeholders})"
    try:
        rows = (await session.execute(text(sql + " ORDER BY id"), params)).fetchall()
    except SQLAlchemyError as exc:
        logger.debug("unique_mob_deaths недоступна: %s", exc)
        return {}
    out: Dict[int, dict] = {}
    for r in rows:
        out.setdefault(int(r[1]), {"death_id": int(r[0]), "killers": set(_int_list(r[2])),
                                   "killed_at": quest_failure._as_datetime(r[3]), "location_id": r[4],
                                   "battle_id": r[5]})
    return out


async def first_stage_kill_targets(session: AsyncSession, quest_ids: Iterable[int]) -> Dict[int, set]:
    """{quest_id: {mob_template_id}} of the targeted ``kill_mob`` objectives a quest asks for FIRST — all of a
    stageless quest, the first stage's of a staged one. Two queries (the second only when needed)."""
    ids = sorted({int(q) for q in quest_ids})
    if not ids:
        return {}
    placeholders, params = _in("fk", ids)
    rows = (await session.execute(
        text(f"SELECT quest_id, stage_id, target_id FROM quest_objectives WHERE quest_id IN ({placeholders}) "
             f"AND objective_type = :kill AND target_id IS NOT NULL"), {**params, "kill": KILL_MOB})).fetchall()
    if not rows:
        return {}
    staged = sorted({int(r[0]) for r in rows if r[1] is not None})
    firsts: Dict[int, int] = {}
    if staged:
        s_placeholders, s_params = _in("fs", staged)
        for r in (await session.execute(
                text(f"SELECT quest_id, id FROM quest_stages WHERE quest_id IN ({s_placeholders}) "
                     f"ORDER BY quest_id, sort_order, id"), s_params)).fetchall():
            firsts.setdefault(int(r[0]), int(r[1]))
    out: Dict[int, set] = {}
    for quest_id, stage_id, target in rows:
        if stage_id is None or firsts.get(int(quest_id)) == int(stage_id):
            out.setdefault(int(quest_id), set()).add(int(target))
    return out


async def dead_target_quest_ids(session: AsyncSession, quest_ids: Iterable[int]) -> set:
    """Quests (of `quest_ids`) whose first ask is to kill a unique mob that is dead now."""
    targets = await first_stage_kill_targets(session, quest_ids)
    if not targets:
        return set()
    deaths = await open_deaths(session, {t for ts in targets.values() for t in ts})
    return {q for q, ts in targets.items() if ts & set(deaths)}


async def gone_quest_ids(session: AsyncSession, quests) -> set:
    """Ids of the given ORM quests that are gone (closed for the world / first target dead)."""
    quests = list(quests)
    gone = {int(q.id) for q in quests if getattr(q, "world_closed_at", None) is not None}
    rest = [int(q.id) for q in quests if int(q.id) not in gone]
    return gone | (await dead_target_quest_ids(session, rest) if rest else set())


async def gone_block(session: AsyncSession, quest) -> Optional[HTTPException]:
    """409 for a take of a gone quest: «Это дело уже сделано» / «Цель уже уничтожена». None = may be taken."""
    if getattr(quest, "world_closed_at", None) is not None:
        return HTTPException(status_code=409, detail=MSG_GONE)
    if await dead_target_quest_ids(session, [int(quest.id)]):
        return HTTPException(status_code=409, detail=MSG_TARGET_DEAD)
    return None


async def _run_members(session: AsyncSession, run_ids: Iterable[int]) -> Dict[int, set]:
    ids = sorted({int(r) for r in run_ids if r is not None})
    if not ids:
        return {}
    placeholders, params = _in("rm", ids)
    out: Dict[int, set] = {}
    for r in (await session.execute(
            text(f"SELECT party_run_id, character_id FROM character_quests WHERE party_run_id IN ({placeholders})"),
            params)).fetchall():
        out.setdefault(int(r[0]), set()).add(int(r[1]))
    return out


async def apply_dead_targets(session: AsyncSession, character_id: Optional[int] = None,
                             template_ids: Optional[Iterable[int]] = None, now: Optional[datetime] = None,
                             limit: int = DEAD_TARGET_BATCH_LIMIT) -> Tuple[List[dict], bool]:
    """Active rows standing on a stage (or stageless) with an UNFINISHED ``kill_mob`` of a dead unique template:
    the killer side (the character, or anyone of his party run, is among the death's killers) gets the objective
    done (mirrored to the run, stages advanced); everybody else fails with ``target_gone`` (the whole run).
    Returns (failures, changed). No commit."""
    now = now or _utcnow()
    deaths = await open_deaths(session, template_ids)
    if not deaths:
        return [], False
    targets = sorted(deaths)
    placeholders, params = _in("dt", targets)
    params.update({"kill": KILL_MOB, "limit": int(limit), quest_stages.DEADLINE_NOW_PARAM: now})
    sql = (f"SELECT cq.id, cq.character_id, cq.party_run_id, p.objective_id, qo.target_id, qo.target_count "
           f"FROM character_quests cq "
           f"JOIN character_quest_progress p ON p.character_quest_id = cq.id "
           f"JOIN quest_objectives qo ON qo.id = p.objective_id "
           f"WHERE cq.status = 'active' AND p.is_completed = 0 AND qo.objective_type = :kill "
           f"AND qo.target_id IN ({placeholders}) AND {quest_stages.STAGE_SCOPE_SQL} "
           f"AND {quest_stages.NOT_OVERDUE_SQL}")
    if character_id is not None:
        sql += " AND cq.character_id = :cid"
        params["cid"] = int(character_id)
    rows = (await session.execute(text(sql + " ORDER BY cq.id LIMIT :limit"), params)).fetchall()
    if not rows:
        return [], False
    members = await _run_members(session, [r[2] for r in rows])
    to_fail: set = set()
    done: Dict[Tuple[int, int], int] = {}  # (cq or run key, objective) -> target count
    advance: set = set()
    for cq_id, cid, run_id, objective_id, target, count in rows:
        killers = deaths[int(target)]["killers"]
        side = members.get(int(run_id), {int(cid)}) if run_id is not None else {int(cid)}
        if side & killers:
            ids = await quest_party.active_run_rows(session, [run_id]) if run_id is not None else [int(cq_id)]
            for row_id in ids:
                done[(row_id, int(objective_id))] = int(count or 1)
                advance.add(row_id)
        else:
            ids = await quest_party.active_run_rows(session, [run_id]) if run_id is not None else [int(cq_id)]
            to_fail.update(ids)
    changed = False
    for (row_id, objective_id), count in sorted(done.items()):
        if row_id in to_fail:
            continue
        result = await session.execute(
            text("UPDATE character_quest_progress SET is_completed = 1, current_count = :t "
                 "WHERE character_quest_id = :cq AND objective_id = :o AND is_completed = 0"),
            {"t": count, "cq": row_id, "o": objective_id})
        changed = changed or bool(result.rowcount)
    if advance - to_fail:
        changed = bool(await quest_stages.advance_stages(session, sorted(advance - to_fail))) or changed
    failures = await quest_failure.fail_rows(session, sorted(to_fail), quest_failure.REASON_TARGET_GONE,
                                             quest_failure.TEXT_TARGET_GONE, now=now) if to_fail else []
    return failures, changed or bool(failures)


async def _death_row(session: AsyncSession, death_id: int):
    try:
        return (await session.execute(
            text("SELECT d.id, d.mob_template_id, d.killer_character_ids, d.killed_at, d.location_id, d.reset_at, "
                 "d.reset_by_user_id, t.name FROM unique_mob_deaths d "
                 "LEFT JOIN mob_templates t ON t.id = d.mob_template_id WHERE d.id = :id"),
            {"id": int(death_id)})).first()
    except SQLAlchemyError as exc:
        logger.warning("unique_mob_deaths недоступна: %s", exc)
        return None


async def sync_unique_death(session: AsyncSession, death_id: int, now: Optional[datetime] = None
                            ) -> Tuple[bool, List[dict]]:
    """A unique mob died (or was reset): the chronicle entry (idempotent by ``unique_mob_death:{id}`` /
    ``unique_mob_reset:{id}``) and, for a fresh death, the consequences — ``apply_dead_targets`` for that
    template, then the open world quests whose first ask is that kill and that nobody holds any more close as
    ``target_gone``. COMMITS. Returns (processed now, failures)."""
    now = now or _utcnow()
    row = await _death_row(session, death_id)
    if row is None:
        return False, []
    _id, template_id, killers_raw, killed_at, location_id, reset_at, reset_by, mob_name = row
    killers = _int_list(killers_raw)
    names = await _names(session, killers)
    first = killers[0] if killers else None
    common = dict(mob_template_id=int(template_id), mob_name=_clip(mob_name, MOB_NAME_MAX),
                  location_id=int(location_id) if location_id is not None else None)
    killed = dict(character_id=first,
                  character_name=_clip(names.get(first), CHARACTER_NAME_MAX) if first is not None else None,
                  participant_ids=killers or None, **common)
    killed_key = f"unique_mob_death:{int(death_id)}"
    killed_at = quest_failure._as_datetime(killed_at) or now
    if reset_at is not None:
        # a reset whose death was never chronicled (lost nudge) gets the death entry first — no consequences
        try:
            await _event(session, EVENT_MOB_KILLED, killed_key, killed_at, **killed)
            await session.commit()
        except IntegrityError:
            await session.rollback()
        try:
            await _event(session, EVENT_MOB_RESET, f"unique_mob_reset:{int(death_id)}",
                         quest_failure._as_datetime(reset_at) or now,
                         actor_user_id=int(reset_by) if reset_by is not None else None, **common)
            await session.commit()
        except IntegrityError:
            await session.rollback()
            return False, []  # already processed
        return True, []
    try:
        await _event(session, EVENT_MOB_KILLED, killed_key, killed_at, **killed)
    except IntegrityError:
        await session.rollback()
        return False, []  # already processed
    failures, _changed = await apply_dead_targets(session, template_ids=[int(template_id)], now=now)
    await _close_target_gone(session, int(template_id), int(death_id), killers, names, now)
    await session.commit()
    return True, failures


async def _close_target_gone(session: AsyncSession, template_id: int, death_id: int, killers: List[int],
                             names: Dict[int, Optional[str]], now: datetime) -> None:
    """Open world quests whose first ask is to kill `template_id`: nobody holds them -> closed «target_gone»
    (no winner reward; the first killer is named for information). No commit."""
    rows = (await session.execute(
        text("SELECT DISTINCT q.id FROM quests q JOIN quest_objectives qo ON qo.quest_id = q.id "
             "WHERE q.is_world = 1 AND q.world_closed_at IS NULL AND qo.objective_type = :kill "
             "AND qo.target_id = :t"), {"kill": KILL_MOB, "t": int(template_id)})).fetchall()
    candidates = [int(r[0]) for r in rows]
    if not candidates:
        return
    targets = await first_stage_kill_targets(session, candidates)
    first = killers[0] if killers else None
    for quest_id in candidates:
        if int(template_id) not in targets.get(quest_id, set()):
            continue  # only a later stage asks for it — the quest stays open (other branches may still work)
        holders = (await session.execute(
            text("SELECT COUNT(*) FROM character_quests WHERE quest_id = :q AND status = 'active'"),
            {"q": quest_id})).scalar() or 0
        if int(holders):
            continue  # a killer still holds it — he turns it in and wins
        await ensure_state(session, quest_id)
        result = await session.execute(
            text("UPDATE world_quest_states SET status = :closed, closed_at = :now, closed_by = :by, "
                 "winner_character_id = :char, winner_character_quest_id = NULL, winner_party_run_id = NULL, "
                 "ending_stage_id = NULL, ending_title = NULL, reserved_cq_id = NULL, reserved_at = NULL "
                 "WHERE quest_id = :q AND status <> :closed"),
            {"closed": STATUS_CLOSED, "now": now, "by": CLOSED_BY_TARGET_GONE, "char": first, "q": quest_id})
        if result.rowcount != 1:
            continue
        await session.execute(text("UPDATE quests SET world_closed_at = :now WHERE id = :q"),
                              {"now": now, "q": quest_id})
        await _leads_missed(session, quest_id, now)  # FEAT-249
        title = (await session.execute(text("SELECT title FROM quests WHERE id = :q"), {"q": quest_id})).scalar()
        await _event(session, EVENT_QUEST_CLOSED, f"wq_close:{quest_id}:umd{int(death_id)}", now,
                     quest_id=quest_id, quest_title=_clip(title, TITLE_MAX), character_id=first,
                     character_name=_clip(names.get(first), CHARACTER_NAME_MAX) if first is not None else None,
                     participant_ids=killers or None, closed_by=CLOSED_BY_TARGET_GONE)
        await revoke_offers(session, quest_id, now)


async def reconcile_deaths(session_factory, now: Optional[datetime] = None,
                           limit: int = RECONCILE_BATCH_LIMIT) -> List[dict]:
    """Sweep: death rows without their chronicle entry (a lost nudge) -> ``sync_unique_death`` each (own
    commit). Returns the failures."""
    async with session_factory() as session:
        try:
            rows = (await session.execute(
                text("SELECT d.id FROM unique_mob_deaths d WHERE NOT EXISTS (SELECT 1 FROM world_events e "
                     "WHERE e.source_key = CONCAT(CASE WHEN d.reset_at IS NULL THEN 'unique_mob_death:' "
                     "ELSE 'unique_mob_reset:' END, d.id)) ORDER BY d.id LIMIT :limit"
                     if session.bind.dialect.name == "mysql" else
                     "SELECT d.id FROM unique_mob_deaths d WHERE NOT EXISTS (SELECT 1 FROM world_events e "
                     "WHERE e.source_key = (CASE WHEN d.reset_at IS NULL THEN 'unique_mob_death:' "
                     "ELSE 'unique_mob_reset:' END) || d.id) ORDER BY d.id LIMIT :limit"),
                {"limit": int(limit)})).fetchall()
        except SQLAlchemyError as exc:
            logger.debug("World death reconciliation skipped: %s", exc)
            return []
    failures: List[dict] = []
    for r in rows:
        async with session_factory() as session:
            _processed, found = await sync_unique_death(session, int(r[0]), now)
            failures += found
    return failures


async def sweep_world(session: AsyncSession, now: Optional[datetime] = None) -> List[dict]:
    """Sweep step (no commit): the closed-world safety net + the dead-target rule for everybody."""
    failures = await fail_closed_holders(session, now=now)
    found, _changed = await apply_dead_targets(session, now=now)
    return failures + found


# ------------------------------------------------------------------------------------------------- admin

def _page(page: int, page_size: int) -> Tuple[int, int]:
    page = max(1, int(page or 1))
    page_size = max(1, min(ADMIN_PAGE_SIZE_MAX, int(page_size or ADMIN_PAGE_SIZE_DEFAULT)))
    return page, page_size


async def admin_world_quests(session: AsyncSession, status: str = "all", page: int = 1,
                             page_size: int = ADMIN_PAGE_SIZE_DEFAULT) -> dict:
    """``GET /admin/world/quests``: world quests with their state — open (incl. reserved) | closed | all."""
    page, page_size = _page(page, page_size)
    where = "q.is_world = 1"
    if status == STATUS_OPEN:
        where += " AND q.world_closed_at IS NULL"
    elif status == STATUS_CLOSED:
        where += " AND q.world_closed_at IS NOT NULL"
    total = int((await session.execute(text(f"SELECT COUNT(*) FROM quests q WHERE {where}"))).scalar() or 0)
    rows = (await session.execute(
        text(f"SELECT q.id, q.title, s.status, s.closed_at, s.closed_by, s.winner_character_id, "
             f"s.winner_party_run_id, s.ending_stage_id, s.ending_title, q.world_closed_at "
             f"FROM quests q LEFT JOIN world_quest_states s ON s.quest_id = q.id WHERE {where} "
             f"ORDER BY q.id LIMIT :lim OFFSET :off"),
        {"lim": page_size, "off": (page - 1) * page_size})).fetchall()
    quest_ids = [int(r[0]) for r in rows]
    holders: Dict[int, int] = {}
    if quest_ids:
        placeholders, params = _in("wh", quest_ids)
        holders = {int(r[0]): int(r[1]) for r in (await session.execute(
            text(f"SELECT quest_id, COUNT(*) FROM character_quests WHERE status = 'active' "
                 f"AND quest_id IN ({placeholders}) GROUP BY quest_id"), params)).fetchall()}
    runs = await _run_members(session, [r[6] for r in rows])
    names = await _names(session, [r[5] for r in rows] + [c for m in runs.values() for c in m])
    items = []
    for r in rows:
        state = r[2] or STATUS_OPEN
        if r[9] is not None:
            state = STATUS_CLOSED
        winner = {"character_id": int(r[5]), "name": names.get(int(r[5]))} if r[5] is not None else None
        members = sorted(runs.get(int(r[6]), set())) if r[6] is not None else []
        items.append({
            "quest_id": int(r[0]), "title": r[1], "status": state,
            "closed_at": quest_failure.as_utc(quest_failure._as_datetime(r[3])) if state == STATUS_CLOSED else None,
            "closed_by": r[4] if state == STATUS_CLOSED else None,
            "winner": winner if state == STATUS_CLOSED else None,
            "party_member_names": [names.get(c) for c in members if names.get(c)] if state == STATUS_CLOSED else [],
            "ending": {"stage_id": int(r[7]) if r[7] is not None else None, "title": r[8]}
            if state == STATUS_CLOSED and (r[7] is not None or r[8]) else None,
            "active_holders": holders.get(int(r[0]), 0),
        })
    return {"items": items, "total": total}


async def admin_reset_quest(session: AsyncSession, quest_id: int, actor_user_id: int) -> dict:
    """``POST /admin/world/quests/{id}/reset``: back to ``open`` (+ chronicle ``world_quest_reset``). 404 not a
    world quest, 409 already open. COMMITS."""
    row = (await session.execute(
        text("SELECT id, title, is_world, world_closed_at FROM quests WHERE id = :q"), {"q": int(quest_id)})).first()
    if row is None or not row[2]:
        raise HTTPException(status_code=404, detail=MSG_NOT_WORLD)
    current = await state_of(session, quest_id)
    closed = row[3] is not None or (current is not None and current["status"] == STATUS_CLOSED)
    if not closed:
        raise HTTPException(status_code=409, detail=MSG_ALREADY_OPEN)
    now = _utcnow()
    await ensure_state(session, quest_id)
    await session.execute(
        text("UPDATE world_quest_states SET status = :open, reserved_cq_id = NULL, reserved_at = NULL, "
             "closed_at = NULL, closed_by = NULL, winner_character_id = NULL, winner_character_quest_id = NULL, "
             "winner_party_run_id = NULL, ending_stage_id = NULL, ending_title = NULL WHERE quest_id = :q"),
        {"open": STATUS_OPEN, "q": int(quest_id)})
    await session.execute(text("UPDATE quests SET world_closed_at = NULL WHERE id = :q"), {"q": int(quest_id)})
    await _event(session, EVENT_QUEST_RESET, f"wq_reset:{int(quest_id)}:{uuid.uuid4().hex}", now,
                 quest_id=int(quest_id), quest_title=_clip(row[1], TITLE_MAX), actor_user_id=int(actor_user_id),
                 closed_by=CLOSED_BY_ADMIN)
    await session.commit()
    return {"ok": True, "quest_id": int(quest_id), "status": STATUS_OPEN}


async def admin_events(session: AsyncSession, event_type: Optional[str] = None, page: int = 1,
                       page_size: int = ADMIN_PAGE_SIZE_DEFAULT) -> dict:
    """``GET /admin/world/events``: the chronicle, newest first."""
    page, page_size = _page(page, page_size)
    where, params = "", {}
    if event_type:
        where, params = " WHERE event_type = :t", {"t": event_type}
    total = int((await session.execute(text(f"SELECT COUNT(*) FROM world_events{where}"), params)).scalar() or 0)
    rows = (await session.execute(
        text(f"SELECT id, event_type, created_at, quest_title, mob_name, character_name, participant_ids, "
             f"ending_title, closed_by, location_id, quest_id, mob_template_id FROM world_events{where} "
             f"ORDER BY created_at DESC, id DESC LIMIT :lim OFFSET :off"),
        {**params, "lim": page_size, "off": (page - 1) * page_size})).fetchall()
    participants, names, locations = await _event_lookups(session, rows)
    items = [{
        "id": int(r[0]), "event_type": r[1], "created_at": quest_failure.as_utc(quest_failure._as_datetime(r[2])),
        "quest_id": int(r[10]) if r[10] is not None else None, "quest_title": r[3],
        "mob_template_id": int(r[11]) if r[11] is not None else None, "mob_name": r[4],
        "character_name": r[5], "participant_names": [names.get(c) for c in participants[int(r[0])] if names.get(c)],
        "ending_title": r[7], "closed_by": r[8],
        "location_name": locations.get(int(r[9])) if r[9] is not None else None,
    } for r in rows]
    return {"items": items, "total": total}


async def _event_lookups(session: AsyncSession, rows) -> Tuple[Dict[int, List[int]], Dict[int, Optional[str]],
                                                              Dict[int, Optional[str]]]:
    """Participants per event, their names and location names for chronicle rows shaped
    ``(id, event_type, created_at, quest_title, mob_name, character_name, participant_ids, ending_title,
    closed_by, location_id, ...)``."""
    participants = {int(r[0]): _int_list(r[6]) for r in rows}
    names = await _names(session, [c for ids in participants.values() for c in ids])
    locations: Dict[int, Optional[str]] = {}
    loc_ids = sorted({int(r[9]) for r in rows if r[9] is not None})
    if loc_ids:
        placeholders, l_params = _in("wl", loc_ids)
        locations = {int(r[0]): r[1] for r in (await session.execute(
            text(f"SELECT id, name FROM Locations WHERE id IN ({placeholders})"), l_params)).fetchall()}
    return participants, names, locations


async def public_chronicle(session: AsyncSession, limit: int = PUBLIC_CHRONICLE_DEFAULT) -> dict:
    """FEAT-262 ``GET /locations/world/chronicle``: the public slice of the chronicle (closed world quests and
    killed unique mobs), newest first. No staff-only fields."""
    limit = max(1, min(PUBLIC_CHRONICLE_MAX, int(limit or PUBLIC_CHRONICLE_DEFAULT)))
    placeholders, params = _in("pt", PUBLIC_EVENT_TYPES)
    rows = (await session.execute(
        text(f"SELECT id, event_type, created_at, quest_title, mob_name, character_name, participant_ids, "
             f"ending_title, closed_by, location_id FROM world_events WHERE event_type IN ({placeholders}) "
             f"ORDER BY created_at DESC, id DESC LIMIT :lim"),
        {**params, "lim": limit})).fetchall()
    participants, names, locations = await _event_lookups(session, rows)
    items = [{
        "id": int(r[0]), "event_type": r[1], "created_at": quest_failure.as_utc(quest_failure._as_datetime(r[2])),
        "quest_title": r[3], "mob_name": r[4], "character_name": r[5],
        "participant_names": [names.get(c) for c in participants[int(r[0])] if names.get(c)],
        "ending_title": r[7],
        "location_id": int(r[9]) if r[9] is not None else None,
        "location_name": locations.get(int(r[9])) if r[9] is not None else None,
    } for r in rows]
    return {"items": items}
