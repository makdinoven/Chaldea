"""FEAT-221 §3.4 — party quests: runs, rows of a run (mirror writes), run closing.

A party quest is taken by a party leader for the party: one ``quest_party_runs`` row + a normal
``character_quests`` row per participant linked by ``party_run_id`` (participants fixed at accept). Every write
of progress / stage to one row of a run is mirrored to all active rows of the run in the same transaction, so
the rows always hold equal progress and stage; the run row is the single claim for the turn-in.

Pieces:
* ``run_rows`` / ``active_run_rows`` / ``run_info`` — rows of a run (ascending ids = one lock order);
* ``mirror_targets`` / ``group_receipt_key`` — the mirror write of one objective to every active row of a run
  (engine, internal single, deliveries, custom ticks) and the once-per-run receipt of a group deed
  (``meta.group_ref``: battle / dungeon / caravan — shared deeds count once, individual deeds sum);
* ``sync_run`` / ``sync_character_runs`` / ``sync_active_runs`` — membership drift against party-service's
  tables (no events there): a participant who left -> ``party_left``, the party gone -> ``party_disbanded``;
* ``turn_in_holder`` / ``party_blocks`` — who may turn the run in (current leader if still a participant,
  else any participant — decision 14) and the journal / admin view of a run.

Self-contained raw SQL (no ``crud`` import: crud imports this module; ``quest_failure`` is imported lazily —
it imports this module). Nothing here commits.
"""

import hashlib
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Tuple

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import party_read

PARTY_QUEST_MIN_PARTICIPANTS = 2  # leader + at least one eligible member (decision 11)
SYNC_BATCH_LIMIT = 200  # sweep step 3: runs checked per pass (oldest `checked_at` first)
RECEIPT_KEY_MAX = 128   # quest_event_receipts.source_key
RECEIPT_PREFIX = "qpr"
GROUP_REF_MAX = 100     # longer refs are hashed (sha1, 32 hex chars) into the receipt key

RUN_ACTIVE = "active"
RUN_COMPLETED = "completed"
RUN_FAILED = "failed"


def _utcnow() -> datetime:
    """Naive UTC now (same convention as ``crud._utcnow``). A seam for tests."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in(prefix: str, ids: List[int]):
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


async def run_id_of(session: AsyncSession, cq_id: int) -> Optional[int]:
    """`party_run_id` of a character quest (None = solo row / no such row)."""
    row = (await session.execute(
        text("SELECT party_run_id FROM character_quests WHERE id = :cq"), {"cq": int(cq_id)})).first()
    return int(row[0]) if row is not None and row[0] is not None else None


async def run_rows(session: AsyncSession, cq_id: int) -> List[int]:
    """§3.4.3: ids of the ACTIVE rows of the same run, ascending (one lock order for every mirror write).
    A solo row -> ``[cq_id]`` (whatever its status: the caller's own predicate decides)."""
    run_id = await run_id_of(session, cq_id)
    if run_id is None:
        return [int(cq_id)]
    rows = (await session.execute(
        text("SELECT id FROM character_quests WHERE party_run_id = :run AND status = 'active' ORDER BY id"),
        {"run": run_id})).fetchall()
    return [int(r[0]) for r in rows]


async def active_run_rows(session: AsyncSession, run_ids: Iterable[int]) -> List[int]:
    """Ids of the active rows of the given runs, ascending."""
    ids = sorted({int(r) for r in run_ids})
    if not ids:
        return []
    placeholders, params = _in("rr", ids)
    rows = (await session.execute(
        text(f"SELECT id FROM character_quests WHERE status = 'active' AND party_run_id IN ({placeholders}) "
             f"ORDER BY id"), params)).fetchall()
    return [int(r[0]) for r in rows]


async def close_empty_runs(session: AsyncSession, run_ids: Iterable[int], reason: str,
                           now: Optional[datetime] = None) -> List[int]:
    """Runs among `run_ids` that are still active but have no active row left -> ``failed`` (claim per run).
    Returns the ids of the runs this call closed."""
    now = now or _utcnow()
    closed: List[int] = []
    for run_id in sorted({int(r) for r in run_ids}):
        result = await session.execute(
            text("UPDATE quest_party_runs SET status = :failed, fail_reason = :reason, closed_at = :now "
                 "WHERE id = :run AND status = :active AND NOT EXISTS ("
                 "  SELECT 1 FROM character_quests WHERE party_run_id = :run AND status = 'active')"),
            {"failed": RUN_FAILED, "reason": reason, "now": now, "run": run_id, "active": RUN_ACTIVE})
        if result.rowcount:
            closed.append(run_id)
    return closed


def _now_param(now: Optional[datetime]) -> datetime:
    return now or _utcnow()


async def run_info(session: AsyncSession, run_id: int) -> Optional[Dict]:
    """{id, quest_id, party_id, leader_character_id, status} of a run, None when it does not exist."""
    row = (await session.execute(
        text("SELECT id, quest_id, party_id, leader_character_id, status FROM quest_party_runs WHERE id = :run"),
        {"run": int(run_id)})).first()
    if row is None:
        return None
    return {"id": int(row[0]), "quest_id": int(row[1]), "party_id": int(row[2]),
            "leader_character_id": int(row[3]), "status": row[4]}


# --------------------------------------------------------------------------------------------- mirror writes

def group_receipt_key(run_id: int, group_ref) -> Optional[str]:
    """§3.4.3 / §3.9: receipt key of one group deed for one run — ``qpr:{run}:{group_ref}``; a ref longer than
    ``GROUP_REF_MAX`` (or a key over the column) uses ``sha1(group_ref)[:32]``. None = no / empty ref."""
    if group_ref is None or isinstance(group_ref, (dict, list, bool)):
        return None
    ref = str(group_ref).strip()
    if not ref:
        return None
    key = f"{RECEIPT_PREFIX}:{int(run_id)}:{ref}"
    if len(ref) > GROUP_REF_MAX or len(key) > RECEIPT_KEY_MAX:
        key = f"{RECEIPT_PREFIX}:{int(run_id)}:{hashlib.sha1(ref.encode('utf-8')).hexdigest()[:32]}"
    return key


async def mirror_targets(session: AsyncSession, run_id: int, objective_id: int,
                         now: Optional[datetime] = None, stage_scoped: bool = True) -> List[Tuple[int, int, int, int, bool]]:
    """The progress rows of `objective_id` in every ACTIVE, not overdue row of the run whose current stage
    holds the objective (`stage_scoped`; a moderator's tick is stored on any stage), ascending character-quest
    id (one lock order for every mirror write): [(cq_id, character_id, progress_id, current_count, is_completed)]."""
    scope = "AND (qo.stage_id IS NULL OR qo.stage_id = cq.current_stage_id) " if stage_scoped else ""
    rows = (await session.execute(
        text("SELECT cq.id, cq.character_id, cqp.id, cqp.current_count, cqp.is_completed "
             "FROM character_quests cq "
             "JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id AND cqp.objective_id = :oid "
             "JOIN quest_objectives qo ON qo.id = cqp.objective_id "
             "WHERE cq.party_run_id = :run AND cq.status = 'active' "
             "AND (cq.deadline_at IS NULL OR cq.deadline_at > :now) "
             + scope +
             "ORDER BY cq.id"),
        {"oid": int(objective_id), "run": int(run_id), "now": _now_param(now)})).fetchall()
    return [(int(r[0]), int(r[1]), int(r[2]), int(r[3] or 0), bool(r[4])) for r in rows]


async def progress_mirror_rows(session: AsyncSession, progress_id: int, now: Optional[datetime] = None,
                               stage_scoped: bool = True) -> List[Tuple[int, int, int, int, bool]]:
    """`mirror_targets` of the run that holds this progress row (the row itself included); a solo row ->
    just itself (whatever its state — the caller's own predicate decides)."""
    row = (await session.execute(
        text("SELECT cq.party_run_id, cqp.objective_id, cq.id, cq.character_id, cqp.current_count, "
             "cqp.is_completed FROM character_quest_progress cqp "
             "JOIN character_quests cq ON cq.id = cqp.character_quest_id WHERE cqp.id = :pid"),
        {"pid": int(progress_id)})).first()
    if row is None:
        return []
    if row[0] is None:
        return [(int(row[2]), int(row[3]), int(progress_id), int(row[4] or 0), bool(row[5]))]
    return await mirror_targets(session, int(row[0]), int(row[1]), now, stage_scoped)


async def stage_mirror_rows(session: AsyncSession, cq_id: int, from_stage_id: Optional[int]) -> List[Tuple[int, int]]:
    """Rows of the run that a stage move of `cq_id` from `from_stage_id` carries along: the active rows of the
    run sitting on the same stage (all of them by the invariant), ascending, `cq_id` included —
    [(cq_id, character_id)]. Solo -> just `cq_id`."""
    run_id = await run_id_of(session, cq_id)
    params: Dict = {"cq": int(cq_id)}
    if run_id is None:
        where = "id = :cq"
    else:
        params["run"] = run_id
        if from_stage_id is None:
            stage = "current_stage_id IS NULL"
        else:
            stage = "current_stage_id = :frm"
            params["frm"] = int(from_stage_id)
        where = f"(id = :cq OR (party_run_id = :run AND status = 'active' AND {stage}))"
    rows = (await session.execute(
        text(f"SELECT id, character_id FROM character_quests WHERE {where} ORDER BY id"), params)).fetchall()
    return [(int(r[0]), int(r[1])) for r in rows]


# ------------------------------------------------------------------------------------------ membership sync

async def sync_run(session: AsyncSession, run_id: int, now: Optional[datetime] = None,
                   stamp: bool = False) -> List[Dict]:
    """§3.4.4: compare the run's active participants with the party's accepted members — a participant who
    left -> ``party_left`` («Вы покинули отряд»), the party gone -> every row ``party_disbanded`` («Отряд
    распался»); the run fails when no active row is left. `stamp` sets ``checked_at`` (sweep round robin).
    Returns the failures (``fail_rows`` dicts) for the after-commit notification. No commit."""
    import quest_failure  # lazy: quest_failure imports this module
    now = _now_param(now)
    run = await run_info(session, run_id)
    if run is None or run["status"] != RUN_ACTIVE:
        return []
    if stamp:
        await session.execute(text("UPDATE quest_party_runs SET checked_at = :now WHERE id = :run"),
                              {"now": now, "run": int(run_id)})
    rows = (await session.execute(
        text("SELECT id, character_id FROM character_quests WHERE party_run_id = :run AND status = 'active' "
             "ORDER BY id"), {"run": int(run_id)})).fetchall()
    if not rows:
        await close_empty_runs(session, [run_id], quest_failure.REASON_PARTY_LEFT, now)
        return []
    members = await party_read.party_members(session, run["party_id"])
    if members is None:
        return await quest_failure.fail_rows(session, [int(r[0]) for r in rows], quest_failure.REASON_PARTY_DISBANDED,
                                             quest_failure.TEXT_PARTY_DISBANDED, now=now)
    leavers = [int(r[0]) for r in rows if int(r[1]) not in members]
    if not leavers:
        return []
    return await quest_failure.fail_rows(session, leavers, quest_failure.REASON_PARTY_LEFT,
                                         quest_failure.TEXT_PARTY_LEFT, now=now)


async def character_run_ids(session: AsyncSession, character_id: int) -> List[int]:
    """Active runs in which the character holds an active row."""
    rows = (await session.execute(
        text("SELECT DISTINCT cq.party_run_id FROM character_quests cq "
             "WHERE cq.character_id = :cid AND cq.status = 'active' AND cq.party_run_id IS NOT NULL"),
        {"cid": int(character_id)})).fetchall()
    return sorted(int(r[0]) for r in rows)


async def sync_character_runs(session: AsyncSession, character_id: int, now: Optional[datetime] = None) -> List[Dict]:
    """`sync_run` for every active run of the character (lazy read / write paths). No commit."""
    failures: List[Dict] = []
    for run_id in await character_run_ids(session, character_id):
        failures += await sync_run(session, run_id, now)
    return failures


async def sync_active_runs(session: AsyncSession, now: Optional[datetime] = None,
                           limit: int = SYNC_BATCH_LIMIT) -> List[Dict]:
    """Sweep step 3: up to `limit` active runs, the least recently checked first, each stamped. No commit."""
    rows = (await session.execute(
        text("SELECT id FROM quest_party_runs WHERE status = :active "
             "ORDER BY checked_at IS NOT NULL, checked_at, id LIMIT :limit"),
        {"active": RUN_ACTIVE, "limit": int(limit)})).fetchall()
    failures: List[Dict] = []
    for r in rows:
        failures += await sync_run(session, int(r[0]), now, stamp=True)
    return failures


# --------------------------------------------------------------------------------------- turn-in / journal

async def turn_in_holder(session: AsyncSession, run: Dict, active_character_ids: Iterable[int]) -> Optional[int]:
    """Decision 14: who may turn the run in — the party's CURRENT leader when he is still an active participant;
    otherwise None (= any active participant). `run` = ``run_info``."""
    active = {int(c) for c in active_character_ids}
    row = (await session.execute(
        text("SELECT leader_character_id FROM parties WHERE id = :pid"), {"pid": run["party_id"]})).first()
    leader = int(row[0]) if row is not None and row[0] is not None else None
    return leader if leader is not None and leader in active else None


def may_turn_in(holder: Optional[int], character_id: int, active_character_ids: Iterable[int]) -> bool:
    active = {int(c) for c in active_character_ids}
    if int(character_id) not in active:
        return False
    return holder is None or int(holder) == int(character_id)


async def party_blocks(session: AsyncSession, run_ids: Iterable[int], viewer_id: Optional[int] = None,
                       now: Optional[datetime] = None) -> Dict[int, Dict]:
    """{run_id: block} — the journal party block (§3.7): run_id, party_id, leader_character_id (the party's
    CURRENT leader, else the one who took it), is_leader, can_turn_in (for `viewer_id`), participants
    [{character_id, name, avatar, active, status}] in the order they joined the run. Only the run's own
    participants are exposed (§3.9)."""
    ids = sorted({int(r) for r in run_ids if r is not None})
    if not ids:
        return {}
    now = _now_param(now)
    placeholders, params = _in("pb", ids)
    runs = (await session.execute(
        text(f"SELECT r.id, r.party_id, r.leader_character_id, r.status, p.leader_character_id "
             f"FROM quest_party_runs r LEFT JOIN parties p ON p.id = r.party_id WHERE r.id IN ({placeholders})"),
        params)).fetchall()
    rows = (await session.execute(
        text(f"SELECT cq.party_run_id, cq.character_id, c.name, c.avatar, cq.status, cq.deadline_at "
             f"FROM character_quests cq LEFT JOIN characters c ON c.id = cq.character_id "
             f"WHERE cq.party_run_id IN ({placeholders}) ORDER BY cq.id"), params)).fetchall()
    by_run: Dict[int, List[Dict]] = {}
    for run_id, cid, name, avatar, status, deadline in rows:
        overdue = deadline is not None and _naive(deadline) is not None and _naive(deadline) <= now
        by_run.setdefault(int(run_id), []).append({
            "character_id": int(cid), "name": name, "avatar": avatar,
            "active": status == "active" and not overdue, "status": status})
    out: Dict[int, Dict] = {}
    for run_id, party_id, taker, run_status, current_leader in runs:
        participants = by_run.get(int(run_id), [])
        active_ids = [p["character_id"] for p in participants if p["active"]]
        holder = int(current_leader) if current_leader is not None and int(current_leader) in active_ids else None
        leader = int(current_leader) if current_leader is not None else int(taker)
        out[int(run_id)] = {
            "run_id": int(run_id), "party_id": int(party_id), "leader_character_id": leader,
            "is_leader": viewer_id is not None and int(viewer_id) == leader,
            "can_turn_in": viewer_id is not None and run_status == RUN_ACTIVE
            and may_turn_in(holder, viewer_id, active_ids),
            "participants": participants,
        }
    return out


def _naive(value) -> Optional[datetime]:
    """A DATETIME value (aiomysql: datetime; SQLite: ISO string) as naive UTC."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is None else \
            (value - value.utcoffset()).replace(tzinfo=None)
    if isinstance(value, str):
        try:
            return _naive(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None
