"""FEAT-252 — «судьба жителя»: what a quest ending does to an NPC.

Rules (``schemas.NpcFateRule``) live on ``quests.npc_fates`` (fires on ANY completion) and on ending
``quest_stages.npc_fates`` (fires on that ending; a stage rule for the same NPC wins over the quest rule).

Lifecycle of one fired fate (``npc_fate_events``, one row per ``fate_key`` = ``q{quest_id}:n{npc_id}`` — once per
world, the first completion wins; a personal quest turned in again by another player changes nothing):

* ``record`` — in the payout transaction of the turn-in, inside a SAVEPOINT (a fate write never breaks a turn-in):
  ``INSERT IGNORE``; mode ``confirm`` -> ``pending`` (waits for the admin), ``auto`` -> ``queued``.
* ``after_turn_in`` — after the commit (own sessions, never raises): ``queued`` rows are applied, the staff is
  alerted about ``pending`` ones.
* ``apply_one`` — claim (``queued`` or a stale ``applying``) -> HTTP character-service
  ``POST /characters/internal/npc-fate/apply`` -> on 200: the NPC's repeatable quests / dialogue trees switched off
  (``deactivate_content``), leads of his quests stamped «опоздала» (die / hide), ``applied`` with ``before_state``.
  409 (in battle) / 5xx / network -> back to ``queued`` (retried by the sweep), after ``MAX_ATTEMPTS`` -> ``failed``;
  404 / 422 -> ``failed`` at once. A ``failed`` row is alerted once more and stays in the admin queue.
* ``sweep_step`` — the quest sweep: queued / stale rows, pending alerts.

An admin reset of a world quest does NOT roll a fate back (owner decision): ``before_state`` stays in the audit.

``pin_memory`` is the one PER-PLAYER effect: a line pinned in the NPC's AI memory about the character(s) who turned
the quest in (``npc_ai_pinned_facts``) — written in the same turn-in transaction, on every completion, without
confirmation and without an event row. A rule with only ``pin_memory`` never creates an ``npc_fate_events`` row.
"""

import hashlib
import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import sessionmaker

import schemas
from config import settings

logger = logging.getLogger(__name__)

STATUS_PENDING = "pending"
STATUS_QUEUED = "queued"
STATUS_APPLYING = "applying"
STATUS_APPLIED = "applied"
STATUS_REJECTED = "rejected"
STATUS_FAILED = "failed"
DONE_STATUSES = (STATUS_APPLIED, STATUS_REJECTED)
FILTERS = ("pending", "failed", "done", "all")

MAX_ATTEMPTS = 5
CLAIM_TTL = timedelta(minutes=5)
SWEEP_LIMIT = 20
ALERT_LIMIT = 50
HTTP_TIMEOUT_SECONDS = 10.0
ERROR_MAX = 255
REPEATABLE_TYPES = ("daily", "weekly", "repeatable")
WS_TYPE = "npc_fate_pending"
CATEGORY = "system"
NO_REGION = "Без края"
MESSAGE_MAX = 500

MSG_PENDING = "{region}: судьба «{npc}» ждёт подтверждения — «{quest}»{ending}"
MSG_FAILED = "{region}: судьба «{npc}» не применилась — {error}"
MSG_NOT_FOUND = "Судьба не найдена"
MSG_ALREADY_APPLIED = "Судьба уже применена"
MSG_ALREADY_REJECTED = "Судьба отклонена"
MSG_IN_PROGRESS = "Судьба сейчас применяется"
MSG_NPC_GONE = "Не удалось: житель удалён"
MSG_NETWORK = "Сервис персонажей недоступен"
MSG_NPC_NOT_FOUND = "Житель #{npc} не найден или не является НПС"
MSG_NPC_IS_MOB = "Житель #{npc} — моб: судьба задаётся только жителям"
MSG_LOCATION_NOT_FOUND = "Локация #{loc} для переселения не найдена"

WARN_NOT_WORLD = ("Задание не мировое: судьба срабатывает один раз в мире — при первой сдаче, повторные сдачи "
                  "ничего не меняют")
WARN_NPC_DEAD = "«{npc}» уже мёртв"
WARN_GUARD_DIES = "«{npc}» — стражник: стражники по правилам не умирают, но по судьбе житель будет отмечен мёртвым"
WARN_AUTO_DEATH = "Смерть «{npc}» применится сразу, без подтверждения — её не отменить"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _json(raw):
    if isinstance(raw, (str, bytes)):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw


def _as_datetime(value) -> Optional[datetime]:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def _iso(value) -> Optional[str]:
    value = _as_datetime(value)
    return value.replace(tzinfo=timezone.utc).isoformat() if value is not None else None


def _in(prefix: str, ids: Iterable) -> tuple:
    ids = list(ids)
    return ", ".join(f":{prefix}{i}" for i in range(len(ids))), {f"{prefix}{i}": v for i, v in enumerate(ids)}


WORLD_EFFECT_KEYS = ("die", "move_location_id", "hide", "bio_append", "deactivate_content")
PIN_SOURCE_QUEST = "quest"
PIN_SOURCE_ADMIN = "admin"
PIN_SOURCE_CHOICE = "choice"  # FEAT-257: a decision made at a fork


def has_world_effect(rule: dict) -> bool:
    """A once-per-world effect (everything except the per-player ``pin_memory``)."""
    return any(rule.get(k) for k in WORLD_EFFECT_KEYS) or rule.get("set_role") is not None


def fact_hash(fact: str) -> str:
    return hashlib.sha1(fact.strip().encode("utf-8")).hexdigest()


async def pin_fact(session: AsyncSession, *, character_id: int, npc_id: int, fact: str, source: str,
                   quest_id: Optional[int] = None, stage_id: Optional[int] = None,
                   user_id: Optional[int] = None) -> bool:
    """Pin a durable line of the NPC's AI memory about a character (the same line twice = one row). No commit.
    Returns True when a new row was written."""
    fact = (fact or "").strip()[:schemas.NPC_PINNED_FACT_MAX]
    if not fact:
        return False
    insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
    result = await session.execute(text(
        f"{insert} INTO npc_ai_pinned_facts (character_id, npc_id, fact, fact_hash, source, quest_id, stage_id, "
        f"created_by_user_id, created_at) VALUES (:c, :n, :f, :h, :src, :q, :s, :u, :now)"), {
        "c": int(character_id), "n": int(npc_id), "f": fact, "h": fact_hash(fact), "src": source,
        "q": quest_id, "s": stage_id, "u": user_id, "now": _utcnow()})
    return bool(result.rowcount)


async def pinned_facts_for(session: AsyncSession, character_id: int, npc_id: int, secrets=None) -> List[str]:
    """The pinned lines of one (character, NPC) pair, oldest first (<= NPC_PINNED_FACTS_PER_PAIR_MAX). FEAT-257:
    the newest NPC_PINNED_FACTS_ADMIN_RESERVED admin lines always, the rest of the places go to the newest of all
    the other lines — so a fresh decision reaches the AI however old the acquaintance is. FEAT-260 `secrets` (`quest_secrets.NpcSecrets`):
    a decision of a quest he does not know, or one that led to a stage hidden from him, is left out; the lines an admin
    wrote for him (by hand or in «судьба жителя») stay."""
    pair = {"c": int(character_id), "n": int(npc_id)}
    admin = await _optional_rows(session, (
        "SELECT id, fact FROM npc_ai_pinned_facts WHERE character_id = :c AND npc_id = :n AND source = :src "
        "ORDER BY id DESC LIMIT :lim"),
        {**pair, "src": PIN_SOURCE_ADMIN, "lim": schemas.NPC_PINNED_FACTS_ADMIN_RESERVED})
    newest = await _optional_rows(session, (
        "SELECT id, fact, source, quest_id, stage_id FROM npc_ai_pinned_facts WHERE character_id = :c "
        "AND npc_id = :n ORDER BY id DESC"), pair)
    if secrets is not None:
        newest = [r for r in newest or [] if r[2] != PIN_SOURCE_CHOICE
                  or (secrets.knows(r[3]) and not secrets.stage_hidden(r[3], r[4]))]
    picked = {int(r[0]): r[1] for r in admin or []}
    for row in newest or []:
        if len(picked) >= schemas.NPC_PINNED_FACTS_PER_PAIR_MAX:
            break
        picked.setdefault(int(row[0]), row[1])
    return [picked[i] for i in sorted(picked)]


def fate_key(quest_id: int, npc_id: int) -> str:
    return f"q{int(quest_id)}:n{int(npc_id)}"


# ------------------------------------------------------------------------------------------------- rules

def normalize_rules(raw) -> List[dict]:
    """Stored rules -> validated plain dicts (a malformed record is dropped, never raises)."""
    value = _json(raw)
    out: List[dict] = []
    if not isinstance(value, list):
        return out
    for record in value:
        if not isinstance(record, dict):
            continue
        try:
            out.append(schemas.NpcFateRule(**record).dict())
        except Exception:  # a hand-edited / outdated record — skipped, never a 500
            logger.warning("FEAT-252: malformed fate rule skipped: %s", record)
    return out


def rules_for_storage(rules) -> Optional[List[dict]]:
    """Payload rules (models or dicts) -> the stored JSON list (None when empty)."""
    out = [r.dict() if hasattr(r, "dict") else dict(r) for r in rules or []]
    return out or None


def merged_rules(quest_rules, stage_rules) -> List[dict]:
    """Quest-level rules + the reached ending's rules; a stage rule for the same NPC wins."""
    by_npc: Dict[int, dict] = {}
    for rule in normalize_rules(quest_rules):
        by_npc[int(rule["npc_id"])] = rule
    for rule in normalize_rules(stage_rules):
        by_npc[int(rule["npc_id"])] = rule
    return list(by_npc.values())


async def _optional_rows(session: AsyncSession, sql: str, params: dict):
    """A read of another service's table (characters / Locations may be absent in a test DB): None = unreadable."""
    try:
        async with session.begin_nested():
            return (await session.execute(text(sql), params)).fetchall()
    except Exception as exc:
        logger.debug("FEAT-252: optional read skipped (%s)", exc)
        return None


async def npc_rows(session: AsyncSession, npc_ids: Iterable[int]) -> Optional[Dict[int, dict]]:
    ids = sorted({int(i) for i in npc_ids if i})
    if not ids:
        return {}
    ph, params = _in("nf", ids)
    rows = await _optional_rows(
        session, f"SELECT id, name, avatar, npc_status, current_location_id, npc_role, is_npc "
                 f"FROM characters WHERE id IN ({ph})", params)
    if rows is None:
        return None
    return {int(r[0]): {"id": int(r[0]), "name": r[1], "avatar": r[2], "npc_status": r[3],
                        "location_id": int(r[4]) if r[4] is not None else None, "npc_role": r[5],
                        "is_npc": bool(r[6])} for r in rows}


async def location_rows(session: AsyncSession, location_ids: Iterable[int]) -> Dict[int, str]:
    ids = sorted({int(i) for i in location_ids if i})
    if not ids:
        return {}
    ph, params = _in("lf", ids)
    rows = (await session.execute(text(f"SELECT id, name FROM Locations WHERE id IN ({ph})"), params)).fetchall()
    return {int(r[0]): r[1] for r in rows}


def _all_rules(quest_rules, stages_payload) -> List[dict]:
    out = list(quest_rules or [])
    for stage in stages_payload or []:
        if stage.get("is_ending"):
            out.extend(stage.get("npc_fates") or [])
    return [r.dict() if hasattr(r, "dict") else dict(r) for r in out]


async def validate_rules(session: AsyncSession, quest_rules, stages_payload) -> None:
    """Save-time references (422): every NPC exists, is an NPC and not a mob; every move location exists."""
    rules = _all_rules(quest_rules, stages_payload)
    if not rules:
        return
    npcs = await npc_rows(session, [r["npc_id"] for r in rules])
    if npcs is not None:
        for rule in rules:
            npc = npcs.get(int(rule["npc_id"]))
            if npc is None or not npc["is_npc"]:
                raise HTTPException(status_code=422, detail=MSG_NPC_NOT_FOUND.format(npc=rule["npc_id"]))
            if (npc["npc_role"] or "") == "mob":
                raise HTTPException(status_code=422, detail=MSG_NPC_IS_MOB.format(npc=rule["npc_id"]))
    wanted = {int(r["move_location_id"]) for r in rules if r.get("move_location_id")}
    if wanted:
        known = await location_rows(session, wanted)
        for loc in sorted(wanted):
            if loc not in known:
                raise HTTPException(status_code=422, detail=MSG_LOCATION_NOT_FOUND.format(loc=loc))


async def rule_warnings(session: AsyncSession, quest, stages: List[dict]) -> List[str]:
    """Editor hints (never errors) for the quest's rules and its endings' rules."""
    quest_rules = normalize_rules(getattr(quest, "npc_fates", None))
    stage_rules = [r for s in stages or [] if s.get("is_ending") for r in normalize_rules(s.get("npc_fates"))]
    rules = quest_rules + stage_rules
    if not rules:
        return []
    out: List[str] = []
    if not getattr(quest, "is_world", False):
        out.append(WARN_NOT_WORLD)
    npcs = await npc_rows(session, [r["npc_id"] for r in rules]) or {}
    seen = set()
    for rule in rules:
        npc = npcs.get(int(rule["npc_id"]))
        name = (npc or {}).get("name") or f"#{rule['npc_id']}"
        if npc is not None and rule["die"]:
            if npc["npc_status"] == "dead":
                out.append(WARN_NPC_DEAD.format(npc=name))
            if (npc["npc_role"] or "") == "guard":
                out.append(WARN_GUARD_DIES.format(npc=name))
        if rule["die"] and rule["mode"] == schemas.NPC_FATE_MODE_AUTO:
            out.append(WARN_AUTO_DEATH.format(npc=name))
    return [w for w in out if not (w in seen or seen.add(w))]


# ------------------------------------------------------------------------------------------------ record

async def _stage_rules(session: AsyncSession, stage_id: Optional[int]):
    if stage_id is None:
        return None
    row = (await session.execute(text("SELECT npc_fates FROM quest_stages WHERE id = :s"),
                                 {"s": int(stage_id)})).first()
    return row[0] if row else None


async def record(session: AsyncSession, quest, ending_stage: Optional[dict], cq_id: int,
                 character_id: int, participant_ids: Optional[List[int]] = None) -> List[str]:
    """In the payout transaction (no commit): one ``npc_fate_events`` row per rule with a world effect, first
    completion wins; ``pin_memory`` lines for every completing character (``participant_ids``, default the
    caller) on every completion. Inside SAVEPOINTs — a failure is logged and never breaks the turn-in. Returns the
    fate keys written now."""
    await _pin_memories(session, quest, ending_stage, participant_ids or [character_id])
    try:
        stage_id = int(ending_stage["id"]) if ending_stage and ending_stage.get("is_ending") else None
        quest_rules = getattr(quest, "npc_fates", None)
        stage_rules = await _stage_rules(session, stage_id)
        rules = merged_rules(quest_rules, stage_rules)
        if not rules:
            return []
        written: List[str] = []
        async with session.begin_nested():
            npcs = await npc_rows(session, [r["npc_id"] for r in rules]) or {}
            names = await npc_rows(session, [character_id]) or {}
            now = _utcnow()
            insert = "INSERT IGNORE" if session.bind.dialect.name == "mysql" else "INSERT OR IGNORE"
            ending_title = None
            if stage_id is not None:
                import quest_stages  # lazy: keeps this module's imports light
                ending_title = quest_stages.ending_label(ending_stage) or None
            for rule in rules:
                if not has_world_effect(rule):
                    continue  # pin_memory only — per player, written above
                key = fate_key(quest.id, rule["npc_id"])
                mode = rule.get("mode") or schemas.NPC_FATE_MODE_CONFIRM
                status = STATUS_QUEUED if mode == schemas.NPC_FATE_MODE_AUTO else STATUS_PENDING
                result = await session.execute(text(
                    f"{insert} INTO npc_fate_events (fate_key, quest_id, quest_title, stage_id, ending_title, "
                    f"character_quest_id, character_id, character_name, npc_id, npc_name, rule, mode, status, "
                    f"attempts, created_at) VALUES (:key, :q, :qt, :s, :et, :cq, :c, :cn, :n, :nn, :rule, :mode, "
                    f":status, 0, :now)"), {
                    "key": key, "q": int(quest.id), "qt": (getattr(quest, "title", None) or "?")[:255],
                    "s": stage_id, "et": (ending_title or None) and ending_title[:100], "cq": int(cq_id),
                    "c": int(character_id), "cn": (names.get(int(character_id)) or {}).get("name"),
                    "n": int(rule["npc_id"]), "nn": (npcs.get(int(rule["npc_id"])) or {}).get("name"),
                    "rule": json.dumps(rule, ensure_ascii=False), "mode": mode, "status": status, "now": now})
                if result.rowcount:
                    written.append(key)
        return written
    except Exception:
        logger.exception("FEAT-252: fates of quest %s (cq %s) could not be recorded", getattr(quest, "id", None),
                         cq_id)
        return []


async def _pin_memories(session: AsyncSession, quest, ending_stage: Optional[dict], character_ids: List[int]) -> None:
    try:
        stage_id = int(ending_stage["id"]) if ending_stage and ending_stage.get("is_ending") else None
        rules = [r for r in merged_rules(getattr(quest, "npc_fates", None), await _stage_rules(session, stage_id))
                 if r.get("pin_memory")]
        if not rules:
            return
        async with session.begin_nested():
            for rule in rules:
                for cid in dict.fromkeys(int(c) for c in character_ids if c):
                    await pin_fact(session, character_id=cid, npc_id=int(rule["npc_id"]), fact=rule["pin_memory"],
                                   source=PIN_SOURCE_QUEST, quest_id=int(quest.id), stage_id=stage_id)
    except Exception:
        logger.exception("FEAT-252: memory lines of quest %s could not be pinned", getattr(quest, "id", None))


# ------------------------------------------------------------------------------------------------- apply

def factory_of(session: AsyncSession):
    bind = session.bind
    if bind is None:
        raise RuntimeError("session has no bind")
    return sessionmaker(bind, class_=AsyncSession, expire_on_commit=False)


async def _event(session: AsyncSession, event_id: int) -> Optional[dict]:
    row = (await session.execute(text(f"SELECT {EVENT_COLUMNS} FROM npc_fate_events WHERE id = :id"),
                                 {"id": int(event_id)})).first()
    return _event_dict(row) if row else None


EVENT_COLUMNS = ("id, fate_key, quest_id, quest_title, stage_id, ending_title, character_id, character_name, npc_id, "
                 "npc_name, rule, mode, status, attempts, last_error, before_state, decided_by_user_id, "
                 "decision_note, created_at, decided_at, applied_at, claimed_at, staff_notified_at")


def _event_dict(r) -> dict:
    return {
        "id": int(r[0]), "fate_key": r[1], "quest_id": int(r[2]) if r[2] is not None else None,
        "quest_title": r[3], "stage_id": int(r[4]) if r[4] is not None else None, "ending_title": r[5],
        "character_id": int(r[6]) if r[6] is not None else None, "character_name": r[7], "npc_id": int(r[8]),
        "npc_name": r[9], "rule": _json(r[10]) or {}, "mode": r[11], "status": r[12], "attempts": int(r[13] or 0),
        "last_error": r[14], "before_state": _json(r[15]), "decided_by_user_id": r[16], "decision_note": r[17],
        "created_at": _as_datetime(r[18]), "decided_at": _as_datetime(r[19]), "applied_at": _as_datetime(r[20]),
        "claimed_at": _as_datetime(r[21]), "staff_notified_at": _as_datetime(r[22]),
    }


async def _claim(session: AsyncSession, event_id: int, now: datetime) -> bool:
    result = await session.execute(text(
        "UPDATE npc_fate_events SET status = :applying, claimed_at = :now, attempts = attempts + 1 "
        "WHERE id = :id AND (status = :queued OR (status = :applying AND claimed_at < :stale))"),
        {"applying": STATUS_APPLYING, "queued": STATUS_QUEUED, "now": now, "stale": now - CLAIM_TTL,
         "id": int(event_id)})
    await session.commit()
    return result.rowcount == 1


async def call_character_service(event: dict) -> tuple:
    """(status_code, json-or-None, error text). Network failures -> (0, None, MSG_NETWORK). A seam for tests."""
    import crud  # lazy: crud imports this module
    rule = event["rule"]
    body = {"npc_id": event["npc_id"], "op_key": event["fate_key"], "die": bool(rule.get("die")),
            "move_location_id": rule.get("move_location_id"), "hide": bool(rule.get("hide")),
            "set_role": rule.get("set_role"), "bio_append": rule.get("bio_append")}
    if not (body["die"] or body["move_location_id"] or body["hide"] or body["set_role"] is not None
            or body["bio_append"]):
        return 200, {"ok": True, "changed": [], "before": None}, None  # deactivate-only fate: nothing in CS
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
            resp = await client.post(f"{settings.CHARACTER_SERVICE_URL}/characters/internal/npc-fate/apply",
                                     json=body, headers=crud._internal_token_headers())
    except httpx.HTTPError as exc:
        logger.warning("FEAT-252: fate %s — character-service unreachable: %s", event["fate_key"], exc)
        return 0, None, MSG_NETWORK
    try:
        data = resp.json()
    except ValueError:
        data = None
    error = None
    if resp.status_code != 200:
        detail = data.get("detail") if isinstance(data, dict) else None
        error = detail if isinstance(detail, str) else f"Ошибка сервиса персонажей ({resp.status_code})"
    return resp.status_code, data, error


async def deactivate_npc_content(session: AsyncSession, npc_id: int) -> dict:
    """The NPC's daily / weekly / repeatable quests and his dialogue trees -> switched off (standard quests are
    kept: holders still turn them in from the journal). No commit. Returns {quests, trees}."""
    ph, params = _in("rt", REPEATABLE_TYPES)
    quests = await session.execute(text(
        f"UPDATE quests SET is_active = 0 WHERE npc_id = :n AND source_type = 'npc' AND quest_type IN ({ph}) "
        f"AND is_active = 1"), {**params, "n": int(npc_id)})
    trees = await session.execute(text(
        "UPDATE dialogue_trees SET is_active = 0 WHERE npc_id = :n AND is_active = 1"), {"n": int(npc_id)})
    return {"quests": int(quests.rowcount or 0), "trees": int(trees.rowcount or 0)}


async def content_counts(session: AsyncSession, npc_ids: Iterable[int]) -> Dict[int, dict]:
    """{npc_id: {quests, trees}} — what ``deactivate_npc_content`` would switch off now (queue preview)."""
    ids = sorted({int(i) for i in npc_ids if i})
    if not ids:
        return {}
    ph, params = _in("cc", ids)
    tph, tparams = _in("ct", REPEATABLE_TYPES)
    out = {i: {"quests": 0, "trees": 0} for i in ids}
    for r in (await session.execute(text(
            f"SELECT npc_id, COUNT(*) FROM quests WHERE npc_id IN ({ph}) AND source_type = 'npc' "
            f"AND quest_type IN ({tph}) AND is_active = 1 GROUP BY npc_id"), {**params, **tparams})).fetchall():
        out[int(r[0])]["quests"] = int(r[1])
    for r in (await session.execute(text(
            f"SELECT npc_id, COUNT(*) FROM dialogue_trees WHERE npc_id IN ({ph}) AND is_active = 1 GROUP BY npc_id"),
            params)).fetchall():
        out[int(r[0])]["trees"] = int(r[1])
    return out


async def _stamp_missed_leads(session: AsyncSession, npc_id: int) -> None:
    import quest_leads  # lazy: quest_leads -> crud -> this module
    rows = (await session.execute(text("SELECT id FROM quests WHERE npc_id = :n AND source_type = 'npc'"),
                                  {"n": int(npc_id)})).fetchall()
    for r in rows:
        await quest_leads.mark_missed_best_effort(session, int(r[0]))


async def apply_one(session_factory, event_id: int, now: Optional[datetime] = None) -> Optional[str]:
    """Apply one queued fate. Returns the new status (None = not claimed). Never raises on a remote failure."""
    now = now or _utcnow()
    async with session_factory() as session:
        if not await _claim(session, event_id, now):
            return None
        event = await _event(session, event_id)
    code, data, error = await call_character_service(event)
    async with session_factory() as session:
        if code == 200:
            rule = event["rule"]
            if rule.get("deactivate_content"):
                await deactivate_npc_content(session, event["npc_id"])
            if rule.get("die") or rule.get("hide"):
                await _stamp_missed_leads(session, event["npc_id"])
            before = (data or {}).get("before") if isinstance(data, dict) else None
            await session.execute(text(
                "UPDATE npc_fate_events SET status = :applied, applied_at = :now, last_error = NULL, "
                "before_state = :before WHERE id = :id"),
                {"applied": STATUS_APPLIED, "now": _utcnow(), "id": int(event_id),
                 "before": json.dumps(before, ensure_ascii=False) if before is not None else None})
            await session.commit()
            logger.info("FEAT-252: fate %s applied", event["fate_key"])
            return STATUS_APPLIED
        permanent = code in (404, 422)
        if code == 404:
            error = MSG_NPC_GONE
        final = permanent or event["attempts"] >= MAX_ATTEMPTS
        status = STATUS_FAILED if final else STATUS_QUEUED
        # a final failure is alerted (once more) — reset the alert claim
        await session.execute(text(
            "UPDATE npc_fate_events SET status = :status, last_error = :err, claimed_at = NULL"
            + (", staff_notified_at = NULL" if final else "") + " WHERE id = :id"),
            {"status": status, "err": (error or "Неизвестная ошибка")[:ERROR_MAX], "id": int(event_id)})
        await session.commit()
        logger.warning("FEAT-252: fate %s not applied (%s): %s -> %s", event["fate_key"], code, error, status)
        return status


# ------------------------------------------------------------------------------------------------ alerts

async def _region_of(session: AsyncSession, quest_id: Optional[int]):
    import region_quests as rq  # lazy: region_quests -> quest_world -> quest_failure
    try:
        snap = await rq.load_snapshot(session, [quest_id] if quest_id is not None else [])
        region_id = None
        if quest_id is not None and int(quest_id) in snap.quests:
            region_id = rq.anchor_region(snap, snap.quests[int(quest_id)])[0]
        return region_id, snap.region_name(region_id) or NO_REGION
    except Exception:
        logger.exception("FEAT-252: region of quest %s unknown", quest_id)
        return None, NO_REGION


def alert_message(event: dict, region_name: str) -> str:
    npc = event.get("npc_name") or f"#{event['npc_id']}"
    if event["status"] == STATUS_FAILED:
        message = MSG_FAILED.format(region=region_name, npc=npc, error=event.get("last_error") or "ошибка")
    else:
        ending = f", концовка «{event['ending_title']}»" if event.get("ending_title") else ""
        message = MSG_PENDING.format(region=region_name, npc=npc, quest=event.get("quest_title") or "?",
                                     ending=ending)
    return message[:MESSAGE_MAX]


async def notify_pending(session_factory, limit: int = ALERT_LIMIT) -> int:
    """Alert admins / moderators once per pending row and once per final failure. Never raises."""
    import rabbitmq_publisher
    import world_alerts  # lazy: world_alerts -> region_quests -> quest_world
    sent = 0
    try:
        async with session_factory() as session:
            rows = (await session.execute(text(
                f"SELECT {EVENT_COLUMNS} FROM npc_fate_events WHERE staff_notified_at IS NULL "
                f"AND status IN (:pending, :failed) ORDER BY id LIMIT :lim"),
                {"pending": STATUS_PENDING, "failed": STATUS_FAILED, "lim": int(limit)})).fetchall()
            for row in rows:
                event = _event_dict(row)
                try:
                    region_id, region_name = await _region_of(session, event["quest_id"])
                    recipients = await world_alerts.staff_recipients(session, region_id)
                except Exception:
                    logger.exception("FEAT-252: alert of fate %s postponed", event["id"])
                    await session.rollback()
                    continue
                claim = await session.execute(text(
                    "UPDATE npc_fate_events SET staff_notified_at = :now WHERE id = :id AND staff_notified_at IS NULL"),
                    {"now": _utcnow(), "id": event["id"]})
                await session.commit()
                if claim.rowcount != 1:
                    continue
                message = alert_message(event, region_name)
                data = {"region_id": region_id, "quest_id": event["quest_id"], "fate_id": event["id"]}
                for uid in recipients:
                    try:
                        await rabbitmq_publisher.publish_notification(uid, message, category=CATEGORY,
                                                                      ws_type=WS_TYPE, ws_data=dict(data))
                    except Exception:
                        logger.exception("FEAT-252: fate alert to user %s could not be published", uid)
                sent += 1
    except Exception:
        logger.exception("FEAT-252: fate alerts pass failed")
    return sent


# --------------------------------------------------------------------------------------- turn-in / sweep

async def _apply_queued(session_factory, keys: Optional[List[str]] = None, limit: int = SWEEP_LIMIT,
                        now: Optional[datetime] = None) -> int:
    now = now or _utcnow()
    async with session_factory() as session:
        if keys is not None:
            if not keys:
                return 0
            ph, params = _in("fk", keys)
            rows = (await session.execute(text(
                f"SELECT id FROM npc_fate_events WHERE fate_key IN ({ph}) AND status = :queued ORDER BY id"),
                {**params, "queued": STATUS_QUEUED})).fetchall()
        else:
            rows = (await session.execute(text(
                "SELECT id FROM npc_fate_events WHERE status = :queued OR (status = :applying AND claimed_at < :stale) "
                "ORDER BY id LIMIT :lim"),
                {"queued": STATUS_QUEUED, "applying": STATUS_APPLYING, "stale": now - CLAIM_TTL,
                 "lim": int(limit)})).fetchall()
    applied = 0
    for r in rows:
        try:
            if await apply_one(session_factory, int(r[0]), now=now) == STATUS_APPLIED:
                applied += 1
        except Exception:
            logger.exception("FEAT-252: fate %s apply failed", r[0])
    return applied


async def after_turn_in(session: AsyncSession, keys: List[str]) -> None:
    """After the turn-in commit: apply the ``auto`` fates written now, alert about the ``pending`` ones.
    Own sessions; never raises."""
    if not keys:
        return
    try:
        factory = factory_of(session)
        await _apply_queued(factory, keys=keys)
        await notify_pending(factory)
    except Exception:
        logger.exception("FEAT-252: fates after turn-in failed (the sweep retries)")


async def sweep_step(session_factory=None, now: Optional[datetime] = None) -> int:
    """Quest sweep: queued / stale applying rows (<= 20), then the pending alerts. Never raises."""
    if session_factory is None:
        from database import async_session as session_factory
    applied = 0
    try:
        applied = await _apply_queued(session_factory, now=now)
    except Exception:
        logger.exception("FEAT-252: fate sweep failed")
    await notify_pending(session_factory)
    return applied


# ------------------------------------------------------------------------------------------- admin queue

def preview_lines(rule: dict, locations: Dict[int, str], counts: Optional[dict]) -> List[str]:
    lines: List[str] = []
    if rule.get("die"):
        lines.append("умрёт")
    if rule.get("move_location_id"):
        loc = int(rule["move_location_id"])
        lines.append(f"переедет: {locations.get(loc) or f'локация #{loc} (не найдена)'}")
    if rule.get("hide"):
        lines.append("уберётся из мира")
    if rule.get("set_role") is not None:
        role = rule["set_role"]
        lines.append(f"роль: {schemas.NPC_FATE_ROLES.get(role, role)}" if role else "роль: снять")
    if rule.get("bio_append"):
        lines.append(f"в био: {rule['bio_append']}")
    if rule.get("pin_memory"):
        lines.append(f"в памяти о сдавшем (каждому, сразу): {rule['pin_memory']}")
    if rule.get("deactivate_content"):
        c = counts or {"quests": 0, "trees": 0}
        lines.append(f"снять повторяемые задания ({c['quests']}) и деревья диалогов ({c['trees']})")
    return lines


def _filter_sql(status: str) -> tuple:
    if status == "pending":
        return "status = :s1", {"s1": STATUS_PENDING}
    if status == "failed":
        return "status IN (:s1, :s2, :s3)", {"s1": STATUS_FAILED, "s2": STATUS_QUEUED, "s3": STATUS_APPLYING}
    if status == "done":
        return "status IN (:s1, :s2)", {"s1": STATUS_APPLIED, "s2": STATUS_REJECTED}
    return "1 = 1", {}


async def _row_views(session: AsyncSession, events: List[dict]) -> List[dict]:
    npcs = await npc_rows(session, [e["npc_id"] for e in events]) or {}
    loc_ids = {e["rule"].get("move_location_id") for e in events} | {n["location_id"] for n in npcs.values()}
    before_locs = {(e.get("before_state") or {}).get("location_id") for e in events
                   if isinstance(e.get("before_state"), dict)}
    locations = await location_rows(session, [i for i in loc_ids | before_locs if i])
    counts = await content_counts(session, [e["npc_id"] for e in events if e["rule"].get("deactivate_content")])
    users = {}
    deciders = sorted({int(e["decided_by_user_id"]) for e in events if e.get("decided_by_user_id")})
    if deciders:
        ph, params = _in("du", deciders)
        rows = await _optional_rows(session, f"SELECT id, username FROM users WHERE id IN ({ph})", params)
        users = {int(r[0]): r[1] for r in rows or []}
    out = []
    for e in events:
        npc = npcs.get(e["npc_id"])
        before = e.get("before_state") if isinstance(e.get("before_state"), dict) else None
        out.append({
            "id": e["id"], "quest_id": e["quest_id"], "quest_title": e["quest_title"], "stage_id": e["stage_id"],
            "ending_title": e["ending_title"], "character_id": e["character_id"],
            "character_name": e["character_name"], "npc_id": e["npc_id"],
            "npc_name": (npc or {}).get("name") or e["npc_name"], "npc_avatar": (npc or {}).get("avatar"),
            "npc_status": (npc or {}).get("npc_status"), "npc_exists": npc is not None,
            "npc_location_id": (npc or {}).get("location_id"),
            "npc_location_name": locations.get((npc or {}).get("location_id") or 0),
            "rule": e["rule"], "mode": e["mode"], "status": e["status"], "attempts": e["attempts"],
            "last_error": e["last_error"],
            "preview": preview_lines(e["rule"], locations, counts.get(e["npc_id"])),
            "before_state": before,
            "before_location_name": locations.get((before or {}).get("location_id") or 0) if before else None,
            "decided_by": users.get(int(e["decided_by_user_id"])) if e.get("decided_by_user_id") else None,
            "decision_note": e["decision_note"], "created_at": _iso(e["created_at"]),
            "decided_at": _iso(e["decided_at"]), "applied_at": _iso(e["applied_at"]),
        })
    return out


async def list_events(session: AsyncSession, status: str, page: int, page_size: int) -> dict:
    where, params = _filter_sql(status)
    total = int((await session.execute(text(f"SELECT COUNT(*) FROM npc_fate_events WHERE {where}"),
                                       params)).scalar() or 0)
    rows = (await session.execute(text(
        f"SELECT {EVENT_COLUMNS} FROM npc_fate_events WHERE {where} ORDER BY id DESC LIMIT :lim OFFSET :off"),
        {**params, "lim": int(page_size), "off": int((page - 1) * page_size)})).fetchall()
    return {"items": await _row_views(session, [_event_dict(r) for r in rows]), "total": total, "page": page,
            "page_size": page_size}


async def counts(session: AsyncSession) -> dict:
    rows = (await session.execute(text(
        "SELECT status, COUNT(*) FROM npc_fate_events WHERE status IN (:p, :f) GROUP BY status"),
        {"p": STATUS_PENDING, "f": STATUS_FAILED})).fetchall()
    by = {r[0]: int(r[1]) for r in rows}
    return {"pending": by.get(STATUS_PENDING, 0), "failed": by.get(STATUS_FAILED, 0)}


async def _decidable(session: AsyncSession, event_id: int) -> dict:
    event = await _event(session, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail=MSG_NOT_FOUND)
    if event["status"] == STATUS_APPLIED:
        raise HTTPException(status_code=409, detail=MSG_ALREADY_APPLIED)
    if event["status"] == STATUS_REJECTED:
        raise HTTPException(status_code=409, detail=MSG_ALREADY_REJECTED)
    if event["status"] in (STATUS_QUEUED, STATUS_APPLYING):
        raise HTTPException(status_code=409, detail=MSG_IN_PROGRESS)
    return event


async def approve(session: AsyncSession, event_id: int, user_id: int) -> dict:
    """pending / failed -> queued (attempts restart), then applied inline (best effort). Returns the row view."""
    await _decidable(session, event_id)
    result = await session.execute(text(
        "UPDATE npc_fate_events SET status = :queued, attempts = 0, last_error = NULL, decided_by_user_id = :u, "
        "decided_at = :now WHERE id = :id AND status IN (:p, :f)"),
        {"queued": STATUS_QUEUED, "u": int(user_id), "now": _utcnow(), "id": int(event_id), "p": STATUS_PENDING,
         "f": STATUS_FAILED})
    await session.commit()
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail=MSG_IN_PROGRESS)
    try:
        await apply_one(factory_of(session), event_id)
    except Exception:
        logger.exception("FEAT-252: inline apply of fate %s failed (the sweep retries)", event_id)
    return await view_one(session, event_id)


async def reject(session: AsyncSession, event_id: int, user_id: int, note: Optional[str]) -> dict:
    await _decidable(session, event_id)
    result = await session.execute(text(
        "UPDATE npc_fate_events SET status = :rejected, decided_by_user_id = :u, decided_at = :now, "
        "decision_note = :note WHERE id = :id AND status IN (:p, :f)"),
        {"rejected": STATUS_REJECTED, "u": int(user_id), "now": _utcnow(), "id": int(event_id),
         "note": (note or "").strip() or None, "p": STATUS_PENDING, "f": STATUS_FAILED})
    await session.commit()
    if result.rowcount != 1:
        raise HTTPException(status_code=409, detail=MSG_IN_PROGRESS)
    return await view_one(session, event_id)


async def view_one(session: AsyncSession, event_id: int) -> dict:
    event = await _event(session, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail=MSG_NOT_FOUND)
    return (await _row_views(session, [event]))[0]


async def attention_rows(session: AsyncSession) -> List[dict]:
    """Pending / failed rows for «Требует внимания» (unreadable table -> [])."""
    rows = await _optional_rows(session, (
        "SELECT id, quest_id, quest_title, npc_id, npc_name, status, last_error FROM npc_fate_events "
        "WHERE status IN (:p, :f) ORDER BY id"), {"p": STATUS_PENDING, "f": STATUS_FAILED})
    return [{"id": int(r[0]), "quest_id": int(r[1]) if r[1] is not None else None, "quest_title": r[2],
             "npc_id": int(r[3]), "npc_name": r[4], "status": r[5], "last_error": r[6]} for r in rows or []]


# ------------------------------------------------------------------------------------- pinned memory (admin)

MSG_PIN_TARGET = "Житель или персонаж не найден"
MSG_PIN_NOT_FOUND = "Строка памяти не найдена"
MSG_PIN_DUPLICATE = "Такая строка уже закреплена"
MSG_PIN_SELF = "Житель не может знать сам себя"            # FEAT-261
MSG_PIN_MOB = "Моб не может быть знакомым"
MSG_PIN_MUTUAL_PLAYER = "«Взаимно» — только для знакомства двух жителей"
MSG_PIN_MUTUAL_FACT = "Напишите, что второй житель знает об этом"


async def list_pinned(session: AsyncSession, npc_id: int) -> List[dict]:
    """FEAT-261: rows about another resident are acquaintances (``counterpart_is_npc``); ``mutual`` = that resident
    has a line about this one too."""
    rows = (await session.execute(text(
        "SELECT p.id, p.character_id, c.name, p.npc_id, p.fact, p.source, p.quest_id, q.title, p.created_by_user_id, "
        "p.created_at, c.is_npc, l.name, c.npc_status, EXISTS (SELECT 1 FROM npc_ai_pinned_facts r "
        "WHERE r.character_id = p.npc_id AND r.npc_id = p.character_id) "
        "FROM npc_ai_pinned_facts p LEFT JOIN characters c ON c.id = p.character_id "
        "LEFT JOIN Locations l ON l.id = c.current_location_id "
        "LEFT JOIN quests q ON q.id = p.quest_id WHERE p.npc_id = :n ORDER BY p.character_id, p.id"),
        {"n": int(npc_id)})).fetchall()
    out = []
    for r in rows:
        is_npc = bool(r[10])
        out.append({"id": int(r[0]), "character_id": int(r[1]), "character_name": r[2], "npc_id": int(r[3]),
                    "fact": r[4], "source": r[5], "quest_id": int(r[6]) if r[6] is not None else None,
                    "quest_title": r[7], "created_by_user_id": r[8], "created_at": _as_datetime(r[9]),
                    "counterpart_is_npc": is_npc, "mutual": is_npc and bool(r[13]),
                    "counterpart_dead": is_npc and (r[12] or "alive") != "alive",
                    "counterpart_location": r[11]})
    return out


async def admin_pin(session: AsyncSession, npc_id: int, character_id: int, fact: str, user_id: int,
                    mutual: bool = False, mutual_fact: Optional[str] = None) -> dict:
    """A line of the NPC about a player character (as before) or, FEAT-261, about another resident (an
    acquaintance: not himself, not a mob). ``mutual``: the other resident gets ``mutual_fact`` about this one in the
    same transaction (a duplicate there is silently ignored)."""
    npc_ok = (await session.execute(text("SELECT 1 FROM characters WHERE id = :id AND is_npc = 1"),
                                    {"id": int(npc_id)})).first()
    other = (await session.execute(text("SELECT is_npc, npc_role FROM characters WHERE id = :id"),
                                   {"id": int(character_id)})).first()
    if not npc_ok or other is None:
        raise HTTPException(status_code=404, detail=MSG_PIN_TARGET)
    counterpart_npc = bool(other[0])
    if counterpart_npc:
        if int(character_id) == int(npc_id):
            raise HTTPException(status_code=400, detail=MSG_PIN_SELF)
        if (other[1] or "") == "mob":
            raise HTTPException(status_code=400, detail=MSG_PIN_MOB)
    elif mutual:
        raise HTTPException(status_code=400, detail=MSG_PIN_MUTUAL_PLAYER)
    reverse = (mutual_fact or "").strip()
    if mutual and not reverse:
        raise HTTPException(status_code=400, detail=MSG_PIN_MUTUAL_FACT)
    if not await pin_fact(session, character_id=character_id, npc_id=npc_id, fact=fact, source=PIN_SOURCE_ADMIN,
                          user_id=user_id):
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_PIN_DUPLICATE)
    if mutual:
        await pin_fact(session, character_id=npc_id, npc_id=character_id, fact=reverse, source=PIN_SOURCE_ADMIN,
                       user_id=user_id)
    await session.commit()
    for row in await list_pinned(session, npc_id):
        if row["character_id"] == int(character_id) and row["fact"] == fact.strip():
            return row
    raise HTTPException(status_code=404, detail=MSG_PIN_NOT_FOUND)


async def admin_unpin(session: AsyncSession, fact_id: int) -> None:
    result = await session.execute(text("DELETE FROM npc_ai_pinned_facts WHERE id = :id"), {"id": int(fact_id)})
    await session.commit()
    if not result.rowcount:
        raise HTTPException(status_code=404, detail=MSG_PIN_NOT_FOUND)
