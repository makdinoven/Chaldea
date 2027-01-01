"""FEAT-229 — courier quests: items issued at accept, the failure penalty, stolen parcels.

* **Issue at accept.** ``quests.issue_items`` = ``[{item_id, quantity, stolen_item_id|null}]``. The accept writes one
  ``quest_reward_grants`` row per line (``kind = 'issue'``, deterministic ``grant_key = "issue:{cq}:{item}"``) in the
  SAME transaction as the ``character_quests`` row; after the commit they are delivered through inventory-service with
  ``operation_key = "quest_reward:grant:{grant_key}"`` (exactly once). A failed delivery stays in the journal's
  «Награды не выданы» banner (the existing retry, same key). Issued items are NEVER taken back.
* **Failure penalty** (``fail_reputation_penalty`` / ``fail_shadow_penalty``) and the **stolen map** are claimed
  together with the failure: ``claim_penalties`` runs inside ``quest_failure.fail_rows`` for the rows that call
  failed with a PENALISING reason and writes ``character_quests.fail_penalty_state = 'pending'`` + a ``fail_penalty``
  snapshot — the fail claim has a single winner, so this happens exactly once per failed row.
* **Settle** (after the commit; from ``quest_notify.notify_failures``, the abandon route and the sweep step):
  reputation ``−N`` in the region of the quest (``reputation_read.quest_reward_region``, key ``questfail:cq:{id}``),
  «тень» ``+M`` (``infamy:questfail:cq:{id}``), and every mapped issued item still in the bag is converted into its
  stolen version (take key ``quest_stolen_take:{cq}:{item}``, then a ``kind = 'stolen'`` grant). Every call is
  idempotent; the row turns ``done`` once all steps finished (a 4xx answer is final, network / 5xx are retried).

No module-level import of ``crud`` (crud imports this module) — ``crud`` / ``models`` / ``reputation_read`` /
``database`` are imported lazily.
"""

import json
import logging
from typing import Dict, Iterable, List, Optional

import httpx
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

KIND_REWARD = "reward"
KIND_ISSUE = "issue"
KIND_STOLEN = "stolen"

PENALTY_PENDING = "pending"
PENALTY_DONE = "done"

# grant statuses of a stolen conversion before / instead of its delivery (never listed in the journal banner)
GRANT_TAKING = "taking"
GRANT_NOT_TAKEN = "not_taken"

ISSUE_KEY = "issue:{cq}:{item}"
STOLEN_KEY = "stolen:{cq}:{item}"
STOLEN_TAKE_KEY = "quest_stolen_take:{cq}:{item}"
REPUTATION_KEY = "questfail:cq:{cq}"
INFAMY_KEY = "infamy:questfail:cq:{cq}"

# anti-farm (owner decision 4): a repeatable kind of quest issuing items needs a day of cooldown after a failure
COURIER_MIN_COOLDOWN_MINUTES = 1440
REPEATABLE_KINDS = ("daily", "weekly", "repeatable")
STANDARD_KIND = "standard"

REPUTATION_ACTION = "quest_complete"   # the action quest reputation uses (negative delta = the penalty)
REPUTATION_REASON = "Провал задания «{title}»"
REPUTATION_REASON_MAX = 500
HTTP_TIMEOUT = 5.0
HTTP_ATTEMPTS = 2                      # one retry (network / 5xx), the same policy as the quest rewards
SETTLE_BATCH_LIMIT = 200
LAST_ERROR_MAX = 255

MSG_ISSUE_PARTY = "Групповое задание не может выдавать предметы при взятии"
MSG_ISSUE_WORLD = "Мировое задание не может выдавать предметы при взятии"
MSG_ISSUE_STANDARD_FINAL = ("Разовое задание с выдачей предметов должно проваливаться навсегда "
                            "(включите «Провал окончательный»)")
MSG_ISSUE_REPEAT_COOLDOWN = ("Повторяемое задание с выдачей предметов: откат после провала не меньше "
                             f"{COURIER_MIN_COOLDOWN_MINUTES} минут (сутки) или «Провал окончательный»")
MSG_ISSUE_ITEM_NOT_FOUND = "Предмет «Выдаётся при взятии» не найден"
MSG_STOLEN_NOT_FOUND = "Краденая версия не найдена"
MSG_STOLEN_NOT_STOLEN = "Краденой версией может быть только краденый товар (предмет с пометкой «краденое»)"
WARN_ISSUE_NO_STOLEN = "Предмет «{item}» выдаётся без краденой версии — после провала он останется обычным предметом"
WARN_ISSUE_ITEM_GONE = "Выдаваемый при взятии предмет #{item} больше не существует"

PENALTY_REPUTATION_TEXT = "−{n} репутации"
PENALTY_SHADOW_TEXT = "тень +{n}"
MSG_STOLEN_SENTENCE = "Выданное стало краденым."


# ------------------------------------------------------------------------------------------------- pure helpers

def _int(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _parse_json(raw):
    if isinstance(raw, (str, bytes)):
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None
    return raw


def parse_issue_items(raw) -> List[dict]:
    """``quests.issue_items`` (JSON list / string / None) -> [{item_id, quantity, stolen_item_id}] (bad lines
    dropped, an item listed twice kept once)."""
    out: List[dict] = []
    seen = set()
    for entry in _parse_json(raw) or []:
        if not isinstance(entry, dict):
            continue
        item_id = _int(entry.get("item_id"))
        quantity = _int(entry.get("quantity") or 1)
        if item_id < 1 or quantity < 1 or item_id in seen:
            continue
        stolen = _int(entry.get("stolen_item_id")) or None
        seen.add(item_id)
        out.append({"item_id": item_id, "quantity": quantity,
                    "stolen_item_id": stolen if stolen and stolen != item_id else None})
    return out


def normalize_issue_items(lines) -> Optional[List[dict]]:
    """Admin payload (dicts) -> the stored list, None when empty."""
    parsed = parse_issue_items(lines or [])
    return parsed or None


def penalty_snapshot(issue_raw, reputation, shadow) -> Optional[dict]:
    """What a penalising failure of the quest costs now: {reputation, shadow, stolen: [{item_id, stolen_item_id}]}
    (None when nothing at all)."""
    reputation, shadow = max(0, _int(reputation)), max(0, _int(shadow))
    stolen = [{"item_id": line["item_id"], "stolen_item_id": line["stolen_item_id"]}
              for line in parse_issue_items(issue_raw) if line["stolen_item_id"]]
    if not reputation and not shadow and not stolen:
        return None
    return {"reputation": reputation, "shadow": shadow, "stolen": stolen}


def parse_snapshot(raw) -> dict:
    snap = _parse_json(raw)
    return snap if isinstance(snap, dict) else {}


def penalty_text(reputation, shadow) -> Optional[str]:
    """«−50 репутации, тень +30» (None when there is no penalty)."""
    parts = []
    if _int(reputation) > 0:
        parts.append(PENALTY_REPUTATION_TEXT.format(n=_int(reputation)))
    if _int(shadow) > 0:
        parts.append(PENALTY_SHADOW_TEXT.format(n=_int(shadow)))
    return ", ".join(parts) or None


def failure_sentence(snapshot) -> Optional[str]:
    """The notification / abandon sentence of a failure snapshot: «Штраф: −50 репутации, тень +30. Выданное стало
    краденым.» (None when the snapshot is empty)."""
    snap = parse_snapshot(snapshot)
    parts = []
    text_ = penalty_text(snap.get("reputation"), snap.get("shadow"))
    if text_:
        parts.append(f"Штраф: {text_}.")
    if snap.get("stolen"):
        parts.append(MSG_STOLEN_SENTENCE)
    return " ".join(parts) or None


def issue_grant_key(cq_id: int, item_id: int) -> str:
    return ISSUE_KEY.format(cq=int(cq_id), item=int(item_id))


def stolen_grant_key(cq_id: int, item_id: int) -> str:
    return STOLEN_KEY.format(cq=int(cq_id), item=int(item_id))


def stolen_take_key(cq_id: int, item_id: int) -> str:
    return STOLEN_TAKE_KEY.format(cq=int(cq_id), item=int(item_id))


def _in(prefix: str, values) -> tuple:
    values = list(values)
    return (", ".join(f":{prefix}{i}" for i in range(len(values))),
            {f"{prefix}{i}": v for i, v in enumerate(values)})


# ------------------------------------------------------------------------------------------------- admin rules

def courier_rule_error(has_issue: bool, quest_type: Optional[str], fail_is_final: bool,
                       retry_cooldown_minutes: Optional[int], is_party: bool, is_world: bool) -> Optional[str]:
    """Owner decision 4 + D2 (pure): the Russian 422 text when a quest issuing items breaks a rule, else None."""
    if not has_issue:
        return None
    if is_party:
        return MSG_ISSUE_PARTY
    if is_world:
        return MSG_ISSUE_WORLD
    if fail_is_final:
        return None
    kind = quest_type or STANDARD_KIND
    if kind in REPEATABLE_KINDS:
        return None if _int(retry_cooldown_minutes) >= COURIER_MIN_COOLDOWN_MINUTES else MSG_ISSUE_REPEAT_COOLDOWN
    return MSG_ISSUE_STANDARD_FINAL


async def validate_courier(session: AsyncSession, issue_items, *, quest_type: Optional[str], fail_is_final: bool,
                           retry_cooldown_minutes: Optional[int], is_party: bool, is_world: bool) -> None:
    """Create / update (as the quest will end up): the anti-farm rules and the item references. 422."""
    lines = parse_issue_items(issue_items)
    error = courier_rule_error(bool(lines), quest_type, bool(fail_is_final), retry_cooldown_minutes,
                               bool(is_party), bool(is_world))
    if error:
        raise HTTPException(status_code=422, detail=error)
    if not lines:
        return
    ids = sorted({line["item_id"] for line in lines} | {line["stolen_item_id"] for line in lines
                                                          if line["stolen_item_id"]})
    placeholders, params = _in("ci", ids)
    found = {int(r[0]): bool(r[1]) for r in (await session.execute(
        text(f"SELECT id, is_stolen FROM items WHERE id IN ({placeholders})"), params)).fetchall()}
    for line in lines:
        if line["item_id"] not in found:
            raise HTTPException(status_code=422, detail=f"{MSG_ISSUE_ITEM_NOT_FOUND}: id {line['item_id']}")
        stolen = line["stolen_item_id"]
        if stolen is None:
            continue
        if stolen not in found:
            raise HTTPException(status_code=422, detail=f"{MSG_STOLEN_NOT_FOUND}: id {stolen}")
        if not found[stolen]:
            raise HTTPException(status_code=422, detail=MSG_STOLEN_NOT_STOLEN)


async def admin_issue_view(session: AsyncSession, issue_raw) -> List[dict]:
    """QuestRead.issue_items: the stored lines + `item_name`, `stolen_item_name` (None = the item is gone)."""
    import crud  # lazy: crud imports this module
    lines = parse_issue_items(issue_raw)
    infos = await crud.get_item_infos(session, [line["item_id"] for line in lines]
                                      + [line["stolen_item_id"] for line in lines if line["stolen_item_id"]])
    return [{**line, "item_name": (infos.get(line["item_id"]) or (None, None))[0],
             "stolen_item_name": (infos.get(line["stolen_item_id"]) or (None, None))[0]
             if line["stolen_item_id"] else None} for line in lines]


async def issue_warnings(session: AsyncSession, quests) -> Dict[int, List[str]]:
    """Admin hints: an issued item without a stolen version, an issued item that no longer exists."""
    import crud
    per_quest = {int(q.id): parse_issue_items(getattr(q, "issue_items", None)) for q in quests}
    ids = {line["item_id"] for lines in per_quest.values() for line in lines}
    if not ids:
        return {}
    infos = await crud.get_item_infos(session, ids)
    out: Dict[int, List[str]] = {}
    for qid, lines in per_quest.items():
        for line in lines:
            if line["item_id"] not in infos:
                out.setdefault(qid, []).append(WARN_ISSUE_ITEM_GONE.format(item=line["item_id"]))
            elif not line["stolen_item_id"]:
                name = infos[line["item_id"]][0] or f"#{line['item_id']}"
                out.setdefault(qid, []).append(WARN_ISSUE_NO_STOLEN.format(item=name))
    return out


def card_fields(quest, item_infos: Dict[int, tuple]) -> dict:
    """The player card / journal fields of a quest (item infos from `crud.get_item_infos`)."""
    lines = parse_issue_items(getattr(quest, "issue_items", None))
    return {
        "issued_items": [{"item_id": line["item_id"], "quantity": line["quantity"],
                          "item_name": (item_infos.get(line["item_id"]) or (None, None))[0],
                          "item_image": (item_infos.get(line["item_id"]) or (None, None))[1]} for line in lines],
        "issued_become_stolen": any(line["stolen_item_id"] for line in lines),
        "fail_reputation_penalty": max(0, _int(getattr(quest, "fail_reputation_penalty", None))),
        "fail_shadow_penalty": max(0, _int(getattr(quest, "fail_shadow_penalty", None))),
    }


def issued_item_ids(quests) -> List[int]:
    return [line["item_id"] for q in quests for line in parse_issue_items(getattr(q, "issue_items", None))]


# --------------------------------------------------------------------------------------------- issue at accept

async def create_issue_grants(session: AsyncSession, character_quest_id: int, character_id: int, quest_id: int,
                              issue_raw) -> int:
    """`pending` issue rows for a fresh accept — the caller commits them together with the character quest row.
    Returns the number of rows."""
    import models
    lines = parse_issue_items(issue_raw)
    for line in lines:
        session.add(models.QuestRewardGrant(
            character_quest_id=int(character_quest_id), character_id=int(character_id), quest_id=int(quest_id),
            item_id=line["item_id"], quantity=line["quantity"], status="pending", attempts=0, kind=KIND_ISSUE,
            grant_key=issue_grant_key(character_quest_id, line["item_id"])))
    return len(lines)


def msg_issue_copies_gone(item_name: Optional[str]) -> str:
    name = f"предмет «{item_name}»" if item_name else "предмет"
    return f"Для этого задания нужен {name}, но он уже разошёлся по миру — взять задание нельзя"


async def reserve_issue_copies(issue_raw) -> None:
    """FEAT-277 follow-up: before the accept writes anything, reserve the NEW copies the accept will issue
    (inventory `claim-copies`: unlimited items write nothing; a limited one keeps a short hold counted until the
    issued copy is in the bag). A limited item at its limit -> 409 with a Russian message, nothing is accepted —
    safer than accepting a courier quest whose parcel can never arrive. The issue delivery itself stays ungated
    (the copy is already reserved here). inventory unreachable / any other answer -> fail open (same policy as the
    dungeon loot claim): an outage never blocks quests."""
    import copies_limit
    import crud
    from config import settings
    lines = parse_issue_items(issue_raw)
    if not lines:
        return
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for line in lines:
            try:
                resp = await client.post(
                    f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/items/{line['item_id']}/claim-copies",
                    json={"quantity": int(line["quantity"])}, headers=crud._internal_token_headers())
            except httpx.HTTPError as exc:
                logger.warning("Issue copies claim for item %s failed open: %s", line["item_id"],
                               type(exc).__name__)
                continue
            exhausted = copies_limit.exhausted_info(resp)
            if exhausted is not None:
                raise HTTPException(status_code=409, detail=msg_issue_copies_gone(exhausted.get("item_name")))
            if resp.status_code != 200:
                logger.warning("Issue copies claim for item %s answered %s — failed open", line["item_id"],
                               resp.status_code)


async def _grant_rows(session: AsyncSession, character_quest_id: int, kinds: Iterable[str],
                      statuses: Optional[Iterable[str]] = None) -> List[dict]:
    kinds_ph, params = _in("gk", list(kinds))
    sql = (f"SELECT id, item_id, quantity, status, grant_key, kind, source_item_id FROM quest_reward_grants "
           f"WHERE character_quest_id = :cq AND kind IN ({kinds_ph})")
    params["cq"] = int(character_quest_id)
    if statuses is not None:
        st_ph, st_params = _in("gs", list(statuses))
        sql += f" AND status IN ({st_ph})"
        params.update(st_params)
    rows = (await session.execute(text(sql + " ORDER BY id"), params)).fetchall()
    return [{"grant_id": int(r[0]), "item_id": int(r[1]), "quantity": int(r[2]), "status": r[3],
             "grant_key": str(r[4]).strip(), "kind": r[5], "source_item_id": r[6]} for r in rows]


async def deliver_grants(session: AsyncSession, character_id: int, grants: List[dict]) -> List[int]:
    """Hand each grant row to inventory-service (`operation_key = "quest_reward:grant:{grant_key}"`, exactly once)
    and record the outcome (granted / failed / failed_permanent). Commits. Returns the ids granted now. Never raises
    for a downstream failure (same contract as `main._deliver_reward_grants`)."""
    import copies_limit  # FEAT-277
    import crud
    from config import settings
    granted: List[int] = []
    if not grants:
        return granted
    notices: List[str] = []
    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
        for grant in grants:
            status, error = crud.REWARD_GRANT_FAILED, None
            # FEAT-277: a reward is a NEW copy (gated here); issued props were reserved at accept
            # (reserve_issue_copies); stolen parcels replace a taken copy — neither is gated here
            is_reward = (grant.get("kind") or KIND_REWARD) == KIND_REWARD
            try:
                resp = await client.post(
                    f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{int(character_id)}/items",
                    json={"item_id": int(grant["item_id"]), "quantity": int(grant["quantity"]),
                          "operation_key": crud.reward_grant_op_key(grant["grant_key"]),
                          "check_copies": is_reward},
                    headers=crud._internal_token_headers())
                exhausted = copies_limit.exhausted_info(resp) if is_reward else None
                if resp.status_code == 200:
                    status = crud.REWARD_GRANT_GRANTED
                elif exhausted is not None:
                    try:
                        async with copies_limit.savepoint(session):
                            notices.append(await copies_limit.compensate(
                                session, int(character_id), exhausted, int(grant["quantity"]),
                                op_type="quest_reward",
                                location_id=await crud.get_character_location(session, int(character_id)),
                                idempotency_key=crud.reward_grant_op_key(grant["grant_key"]),
                                metadata={"grant_id": int(grant["grant_id"])}))
                        status = copies_limit.REWARD_GRANT_COMPENSATED
                    except Exception as exc:  # noqa: BLE001 — stays retryable (same keys: never paid twice)
                        error = f"compensation: {type(exc).__name__}"
                elif resp.status_code == 404:
                    status, error = crud.REWARD_GRANT_FAILED_PERMANENT, "Предмет больше не существует"
                else:
                    error = f"HTTP {resp.status_code}"
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            if status in (crud.REWARD_GRANT_GRANTED, copies_limit.REWARD_GRANT_COMPENSATED):
                granted.append(int(grant["grant_id"]))
            else:
                logger.warning("Quest grant %s for character %s failed: %s", grant["grant_id"], character_id, error)
            await crud.mark_reward_grant(session, int(grant["grant_id"]), status, error)
    await session.commit()
    for notice in notices:
        await copies_limit.notify(session, int(character_id), notice)
    return granted


async def deliver_issue(session: AsyncSession, character_id: int, character_quest_id: int) -> dict:
    """After the accept commit: deliver the row's open issue grants. -> {issued_items: [{item_id, item_name,
    quantity}] (granted, now or before), issued_pending: bool}. Never raises."""
    import crud
    try:
        rows = await _grant_rows(session, character_quest_id, [KIND_ISSUE])
        if not rows:
            return {"issued_items": [], "issued_pending": False}
        open_rows = [r for r in rows if r["status"] in crud.REWARD_GRANT_RETRYABLE_STATUSES]
        granted_now = set(await deliver_grants(session, character_id, open_rows))
        infos = await crud.get_item_infos(session, [r["item_id"] for r in rows])
        given = [r for r in rows if r["status"] == crud.REWARD_GRANT_GRANTED or r["grant_id"] in granted_now]
        return {
            "issued_items": [{"item_id": r["item_id"], "quantity": r["quantity"],
                              "item_name": (infos.get(r["item_id"]) or (None, None))[0]} for r in given],
            "issued_pending": len(given) < len(rows),
        }
    except Exception:
        logger.exception("Issued items of character quest %s could not be delivered now", character_quest_id)
        try:
            await session.rollback()
        except Exception:
            pass
        return {"issued_items": [], "issued_pending": True}


def issued_message(issue: Optional[dict]) -> Optional[str]:
    """«Получено: Посылка ×1, Письмо ×2» (+ the journal hint when something is still pending)."""
    if not issue:
        return None
    parts = [f"{i.get('item_name') or 'предмет #' + str(i['item_id'])} ×{i['quantity']}"
             for i in issue.get("issued_items") or []]
    out = "Получено: " + ", ".join(parts) if parts else None
    if issue.get("issued_pending"):
        hint = "Часть выданного не дошла — повторите выдачу в журнале заданий"
        out = f"{out}. {hint}" if out else hint
    return out


# ----------------------------------------------------------------------------------------------- failure claim

async def claim_penalties(session: AsyncSession, failures: List[dict]) -> None:
    """Inside the fail claim (`quest_failure.fail_rows`, no commit): for each failure dict (all of them PENALISING —
    the caller filters) whose quest has a penalty or a stolen map, mark the row `pending` with the snapshot
    (`WHERE fail_penalty_state IS NULL` — once per row) and add `penalty` to the dict."""
    if not failures:
        return
    quest_ids = sorted({int(f["quest_id"]) for f in failures})
    placeholders, params = _in("pq", quest_ids)
    rows = (await session.execute(
        text(f"SELECT id, issue_items, fail_reputation_penalty, fail_shadow_penalty FROM quests "
             f"WHERE id IN ({placeholders})"), params)).fetchall()
    snapshots = {int(r[0]): penalty_snapshot(r[1], r[2], r[3]) for r in rows}
    for failure in failures:
        snap = snapshots.get(int(failure["quest_id"]))
        if not snap:
            continue
        result = await session.execute(
            text("UPDATE character_quests SET fail_penalty_state = :st, fail_penalty = :snap "
                 "WHERE id = :cq AND fail_penalty_state IS NULL"),
            {"st": PENALTY_PENDING, "snap": json.dumps(snap, ensure_ascii=False),
             "cq": int(failure["character_quest_id"])})
        if result.rowcount:
            failure["penalty"] = snap


# ------------------------------------------------------------------------------------------------------ settle

async def _post(url: str, payload: dict, label: str, cq_id: int) -> bool:
    """One internal POST with one retry on network errors / 5xx. True = finished (200, or a final 4xx refusal —
    logged), False = try again later."""
    import crud
    for attempt in range(1, HTTP_ATTEMPTS + 1):
        try:
            async with httpx.AsyncClient(timeout=HTTP_TIMEOUT) as client:
                resp = await client.post(url, json=payload, headers=crud._internal_token_headers())
        except httpx.HTTPError as exc:
            logger.warning("Quest failure %s attempt %s for cq %s: %s", label, attempt, cq_id, type(exc).__name__)
            continue
        if resp.status_code == 200:
            return True
        if resp.status_code < 500:
            logger.error("Quest failure %s refused for cq %s: status %s", label, cq_id, resp.status_code)
            return True
        logger.warning("Quest failure %s attempt %s for cq %s: status %s", label, attempt, cq_id, resp.status_code)
    return False


async def apply_reputation_penalty(character_id: int, region_id: int, cq_id: int, points: int, title: str) -> bool:
    from config import settings
    return await _post(
        f"{settings.CHARACTER_SERVICE_URL}/characters/internal/reputation/apply",
        {"character_id": int(character_id), "region_id": int(region_id), "action": REPUTATION_ACTION,
         "idempotency_key": REPUTATION_KEY.format(cq=int(cq_id)), "delta": -abs(int(points)),
         "reason": REPUTATION_REASON.format(title=title or "")[:REPUTATION_REASON_MAX]},
        "reputation", cq_id)


async def apply_shadow_penalty(character_id: int, cq_id: int, points: int) -> bool:
    from config import settings
    return await _post(
        f"{settings.CHARACTER_SERVICE_URL}/characters/internal/infamy/apply",
        {"character_id": int(character_id), "points": int(points),
         "idempotency_key": INFAMY_KEY.format(cq=int(cq_id)), "ref_id": int(cq_id)},
        "shadow", cq_id)


async def _take_from_bag(character_id: int, operation_key: str, item_id: int, quantity: int) -> str:
    """inventory take (all-or-nothing, exactly once per key) -> 'taken' | 'shortage' | 'retry'."""
    import crud
    from config import settings
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT * 2) as client:
            resp = await client.post(
                f"{settings.INVENTORY_SERVICE_URL}/inventory/internal/characters/{int(character_id)}/items/take",
                json={"operation_key": operation_key, "items": [{"item_id": int(item_id), "quantity": int(quantity)}]},
                headers=crud._internal_token_headers())
    except httpx.HTTPError as exc:
        logger.warning("Stolen parcel take failed (%s): %s", operation_key, type(exc).__name__)
        return "retry"
    if resp.status_code == 200:
        return "taken"
    if resp.status_code == 409:
        try:
            if resp.json().get("shortages"):
                return "shortage"
        except Exception:
            pass
    logger.warning("Stolen parcel take refused (%s): status %s", operation_key, resp.status_code)
    return "retry"


async def _bag_quantity(session: AsyncSession, character_id: int, item_id: int) -> int:
    value = (await session.execute(
        text("SELECT SUM(quantity) FROM character_inventory WHERE character_id = :c AND item_id = :i"),
        {"c": int(character_id), "i": int(item_id)})).scalar()
    return _int(value)


async def _set_grant_status(session: AsyncSession, grant_id: int, status: str, error: Optional[str] = None) -> None:
    await session.execute(
        text("UPDATE quest_reward_grants SET status = :st, last_error = :e WHERE id = :id"),
        {"st": status, "e": (error or None) and str(error)[:LAST_ERROR_MAX], "id": int(grant_id)})
    await session.commit()


async def convert_to_stolen(session: AsyncSession, character_id: int, quest_id: int, cq_id: int,
                            item_id: int, stolen_item_id: int) -> bool:
    """D9: the issued `item_id` still in the bag -> `stolen_item_id`. True = finished (converted, nothing to convert,
    or the take found a shortage), False = retry later. Commits."""
    import crud
    import models
    # an issue row never delivered: it becomes the stolen version before it ever reaches the bag
    await session.execute(
        text("UPDATE quest_reward_grants SET item_id = :stolen, kind = :stolen_kind, source_item_id = :item "
             "WHERE character_quest_id = :cq AND kind = :issue AND item_id = :item AND status IN (:p, :f)"),
        {"stolen": int(stolen_item_id), "stolen_kind": KIND_STOLEN, "item": int(item_id), "cq": int(cq_id),
         "issue": KIND_ISSUE, "p": crud.REWARD_GRANT_PENDING, "f": crud.REWARD_GRANT_FAILED})
    await session.commit()
    key = stolen_grant_key(cq_id, item_id)
    row = (await session.execute(
        text("SELECT id, status, quantity FROM quest_reward_grants WHERE grant_key = :k"), {"k": key})).first()
    if row is None:
        issued = _int((await session.execute(
            text("SELECT SUM(quantity) FROM quest_reward_grants WHERE character_quest_id = :cq AND kind = :issue "
                 "AND item_id = :item AND status = :granted"),
            {"cq": int(cq_id), "issue": KIND_ISSUE, "item": int(item_id),
             "granted": crud.REWARD_GRANT_GRANTED})).scalar())
        quantity = min(issued, await _bag_quantity(session, character_id, item_id))
        if quantity <= 0:
            return True  # sold, dropped, used — nothing left to turn stolen
        session.add(models.QuestRewardGrant(
            character_quest_id=int(cq_id), character_id=int(character_id), quest_id=int(quest_id),
            item_id=int(stolen_item_id), quantity=quantity, status=GRANT_TAKING, attempts=0, kind=KIND_STOLEN,
            source_item_id=int(item_id), grant_key=key))
        try:
            await session.commit()
        except IntegrityError:  # a concurrent settle inserted it first
            await session.rollback()
        row = (await session.execute(
            text("SELECT id, status, quantity FROM quest_reward_grants WHERE grant_key = :k"), {"k": key})).first()
        if row is None:
            return False
    grant_id, status, quantity = int(row[0]), row[1], int(row[2])
    if status == GRANT_TAKING:
        outcome = await _take_from_bag(character_id, stolen_take_key(cq_id, item_id), item_id, quantity)
        if outcome == "retry":
            return False
        if outcome == "shortage":
            await _set_grant_status(session, grant_id, GRANT_NOT_TAKEN, "shortage")
            return True
        await _set_grant_status(session, grant_id, crud.REWARD_GRANT_PENDING)
        status = crud.REWARD_GRANT_PENDING
    if status in crud.REWARD_GRANT_RETRYABLE_STATUSES:
        # a failed delivery stays in the journal banner (retry with the same key) — the conversion itself is done
        await deliver_grants(session, character_id, [{"grant_id": grant_id, "item_id": int(stolen_item_id),
                                                      "quantity": quantity, "grant_key": key, "kind": KIND_STOLEN}])
    return True


async def _quest_for(session: AsyncSession, quest_id: int):
    import models
    from sqlalchemy.future import select
    return (await session.execute(select(models.Quest).where(models.Quest.id == int(quest_id)))).scalars().first()


async def settle_row(session: AsyncSession, cq_id: int) -> bool:
    """Apply the claimed consequences of one failed row (state `pending`). True when the row is `done` now."""
    import crud
    import quest_anchor
    import reputation_read
    row = (await session.execute(
        text("SELECT character_id, quest_id, fail_penalty FROM character_quests "
             "WHERE id = :cq AND fail_penalty_state = :st"),
        {"cq": int(cq_id), "st": PENALTY_PENDING})).first()
    if row is None:
        return False
    character_id, quest_id, snap = int(row[0]), int(row[1]), parse_snapshot(row[2])
    quest = await _quest_for(session, quest_id)
    title = quest.title if quest is not None else ""
    done = True
    reputation, shadow = _int(snap.get("reputation")), _int(snap.get("shadow"))
    if reputation > 0:
        region_id = None
        if quest is not None:
            anchor = quest_anchor.anchor_ref(
                quest, row_anchor_location_id=await crud.row_anchor_location(session, cq_id, quest))
            region_id = await reputation_read.quest_reward_region(
                session, quest.npc_id, character_id, board_id=getattr(quest, "board_id", None), anchor=anchor)
        if region_id:
            done = await apply_reputation_penalty(character_id, region_id, cq_id, reputation, title) and done
        else:
            logger.warning("Quest failure cq %s: no region for the reputation penalty — skipped", cq_id)
    if shadow > 0:
        done = await apply_shadow_penalty(character_id, cq_id, shadow) and done
    for line in snap.get("stolen") or []:
        item_id, stolen_item_id = _int(line.get("item_id")), _int(line.get("stolen_item_id"))
        if item_id and stolen_item_id:
            done = await convert_to_stolen(session, character_id, quest_id, cq_id, item_id, stolen_item_id) and done
    if not done:
        await session.rollback()
        return False
    await session.execute(
        text("UPDATE character_quests SET fail_penalty_state = :done WHERE id = :cq AND fail_penalty_state = :st"),
        {"done": PENALTY_DONE, "cq": int(cq_id), "st": PENALTY_PENDING})
    await session.commit()
    return True


async def settle(session: AsyncSession, cq_ids: Optional[Iterable[int]] = None,
                 limit: int = SETTLE_BATCH_LIMIT) -> int:
    """Settle `pending` failed rows — the given ones, or (sweep) the oldest `limit`. Each row its own commits; a
    failing row is logged and the next one still runs. Returns the number of rows done now."""
    if cq_ids is not None:
        ids = sorted({int(i) for i in cq_ids})
    else:
        ids = [int(r[0]) for r in (await session.execute(
            text("SELECT id FROM character_quests WHERE fail_penalty_state = :st ORDER BY failed_at, id LIMIT :lim"),
            {"st": PENALTY_PENDING, "lim": int(limit)})).fetchall()]
    settled = 0
    for cq_id in ids:
        try:
            if await settle_row(session, cq_id):
                settled += 1
        except Exception:
            logger.exception("Failure consequences of character quest %s could not be settled", cq_id)
            try:
                await session.rollback()
            except Exception:
                pass
    return settled


async def settle_failures(failures: Optional[List[dict]], session_factory=None) -> None:
    """After-commit entry: settle the failures that claimed a penalty (`penalty` in the dict). Own session; never
    raises. Nothing claimed -> no session is opened (the sweep step is the safety net)."""
    ids = [int(f["character_quest_id"]) for f in failures or [] if f.get("penalty")]
    if not ids:
        return
    try:
        if session_factory is None:
            from database import async_session as session_factory
        async with session_factory() as session:
            await settle(session, ids)
    except Exception:
        logger.exception("Quest failure consequences could not be settled now (the sweep retries)")


async def sweep_step(session: AsyncSession) -> list:
    """Quest sweep step «fail consequences»: rows still `pending` (lost calls, offline players). Returns [] (no new
    failures)."""
    await settle(session, limit=SETTLE_BATCH_LIMIT)
    return []
