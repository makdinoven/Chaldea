"""FEAT-224 — personal quests from a GM («Летописец»): assignments, offers, audit.

A moderator with ``quests:assign`` gives a quest (any source; a ``personal`` quest hangs nowhere else) to one or
more characters — as an OFFER (the player accepts / declines it in the journal) or DIRECTLY into the journal.
Every attempt is a ``quest_assignments`` row (offer + audit: who / whom / what / when / outcome).

Rules (feature file §3.1):
* D3 — «игнорировать требования» = ``crud._take_block(..., bypass_requirements=True)``: only «уже активно» blocks;
  the party-leader rule / the participant minimum are never bypassed. Only this module passes True, and only
  when the assignment row says ``ignore_requirements``.
* D5 — per character, independently; a party quest goes to the character's party leader (two picked members of
  one party collapse to one assignment). Direct mode ignores the character's busy state (a GM act) and every
  board / note / place check (``via='gm'``).
* D6 — offers: open ones of the character (a deleted character's offers vanish via the JOIN); one 404 text for a
  foreign / unknown / closed offer (no oracle). Accept beats a concurrent revoke.
* D10 — player payloads carry only the constant signature «Летописец», never the moderator's identity.

The accept itself goes through ``main._accept_and_notify`` passed in as ``accept_fn`` (no import cycle — the
``quest_sources.retry_item_refunds`` convention).
"""

import logging
from typing import Awaitable, Callable, Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import crud
import models
import party_read
import quest_courier
import quest_notify
import quest_world
import schemas

logger = logging.getLogger(__name__)

MODE_OFFER = schemas.QUEST_ASSIGN_MODE_OFFER
MODE_DIRECT = schemas.QUEST_ASSIGN_MODE_DIRECT
STATUS_OFFERED = "offered"
STATUS_ACCEPTED = "accepted"
STATUS_DECLINED = "declined"
STATUS_REVOKED = "revoked"
STATUS_FAILED = "failed_to_assign"
# per-character results of an assign call
RESULT_OFFERED = "offered"
RESULT_ASSIGNED = "assigned"
RESULT_FAILED = "failed"

ASSIGN_MAX_CHARACTERS = schemas.QUEST_ASSIGN_MAX_CHARACTERS
SEARCH_LIMIT = 20
FAIL_REASON_MAX = 255

MSG_QUEST_NOT_FOUND = "Квест не найден"
MSG_QUEST_INACTIVE = "Задание выключено — включите его перед выдачей"
MSG_CHARACTER_NOT_FOUND = "Персонаж не найден"
MSG_NOT_IN_PARTY = "Персонаж не в отряде — групповое задание выдаётся лидеру отряда"
MSG_LEADER_ALREADY = "Уже выдано лидеру этого отряда"
MSG_ALREADY_OFFERED = "Уже предложено"
MSG_ASSIGN_FAILED = "Не удалось выдать задание"
MSG_PARTY_SKIPPED = "Пропущены: {members}"
MSG_OFFER_NOT_FOUND = "Предложение не найдено"
MSG_OFFER_UNAVAILABLE = "Задание больше недоступно"
MSG_OFFER_TAKEN = "Задание уже взято"
MSG_DECLINED = "Вы отказались от задания"
MSG_ASSIGNMENT_NOT_FOUND = "Выдача не найдена"
MSG_REVOKE_ONLY_OFFERED = "Отозвать можно только непринятое предложение"
PARTY_SKIPPED_JOINER = "; "

AcceptFn = Callable[..., Awaitable[dict]]


def _clip(reason: Optional[str]) -> Optional[str]:
    return reason[:FAIL_REASON_MAX] if reason else reason


async def _players(session: AsyncSession, character_ids) -> Dict[int, dict]:
    """{id: {name, user_id}} of existing PLAYER characters (`is_npc = 0`)."""
    ids = sorted({int(c) for c in character_ids})
    if not ids:
        return {}
    placeholders, params = crud._in_params("pc", ids)
    rows = (await session.execute(
        text(f"SELECT id, name, user_id FROM characters WHERE id IN ({placeholders}) AND is_npc = 0"),
        params)).fetchall()
    return {int(r[0]): {"name": r[1], "user_id": int(r[2]) if r[2] is not None else None} for r in rows}


async def _insert(session: AsyncSession, *, quest_id: int, title: str, character_id: int,
                  requested_character_id: Optional[int], mode: str, ignore: bool, message: Optional[str],
                  status: str, admin_user_id: int, fail_reason: Optional[str] = None) -> Optional[int]:
    """One assignment row, committed. None = the open-offer unique key refused it (a concurrent offer)."""
    row = models.QuestAssignment(
        quest_id=int(quest_id), quest_title=title, character_id=int(character_id),
        requested_character_id=int(requested_character_id) if requested_character_id is not None else None,
        mode=mode, ignore_requirements=bool(ignore), message=message, status=status,
        fail_reason=_clip(fail_reason), assigned_by_user_id=int(admin_user_id), created_at=crud._utcnow())
    session.add(row)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        return None
    return int(row.id)


async def _open_offer_exists(session: AsyncSession, character_id: int, quest_id: int) -> bool:
    return (await session.execute(
        text("SELECT id FROM quest_assignments WHERE character_id = :c AND quest_id = :q AND status = :s LIMIT 1"),
        {"c": int(character_id), "q": int(quest_id), "s": STATUS_OFFERED})).first() is not None


def _party_skip_reason(party: Optional[dict]) -> Optional[str]:
    skipped = (party or {}).get("skipped") or []
    if not skipped:
        return None
    return MSG_PARTY_SKIPPED.format(members=PARTY_SKIPPED_JOINER.join(
        f"{s.get('name') or s.get('character_id')} — {s.get('reason')}" for s in skipped))


async def assign(session: AsyncSession, quest_id: int, body: schemas.QuestAssignRequest, admin_user_id: int,
                 accept_fn: AcceptFn, notify_fn: Callable[..., Awaitable[None]]) -> dict:
    """D5: give the quest to every picked character. 404 unknown quest, 400 switched off. Returns
    {quest_id, results: [{character_id, character_name, status, reason, assignment_id, delivered_to}]}.
    `notify_fn(user_id, character_id, quest_id, assignment_id, kind, title, message)` runs after each commit."""
    quest = await crud.get_quest_by_id(session, quest_id)
    if quest is None:
        raise HTTPException(status_code=404, detail=MSG_QUEST_NOT_FOUND)
    if not quest.is_active:
        raise HTTPException(status_code=400, detail=MSG_QUEST_INACTIVE)
    # FEAT-227: a world quest closed for the world (or a quest whose unique target is dead) cannot be given —
    # not even with «игнорировать требования»
    gone = await quest_world.gone_block(session, quest)
    if gone is not None:
        raise HTTPException(status_code=409, detail=quest_world.MSG_ASSIGN_CLOSED
                            if quest.world_closed_at is not None else gone.detail)
    # plain values first: the session commits between characters
    title, is_party = quest.title, bool(quest.is_party)
    mode, ignore, message = body.mode, bool(body.ignore_requirements), body.message
    picked = list(dict.fromkeys(int(c) for c in body.character_ids))
    players = await _players(session, picked)
    results: List[dict] = []
    handled_targets = set()

    async def _fail(cid: int, name: Optional[str], reason: str, target: int, delivered: Optional[dict],
                    write_row: bool = True) -> None:
        assignment_id = None
        if write_row:
            assignment_id = await _insert(
                session, quest_id=quest_id, title=title, character_id=target,
                requested_character_id=cid if target != cid else None, mode=mode, ignore=ignore, message=message,
                status=STATUS_FAILED, admin_user_id=admin_user_id, fail_reason=reason)
        results.append({"character_id": cid, "character_name": name, "status": RESULT_FAILED, "reason": reason,
                        "assignment_id": assignment_id, "delivered_to": delivered})

    for cid in picked:
        player = players.get(cid)
        if player is None:
            results.append({"character_id": cid, "character_name": None, "status": RESULT_FAILED,
                            "reason": MSG_CHARACTER_NOT_FOUND, "assignment_id": None, "delivered_to": None})
            continue
        name = player["name"]
        target, target_user, delivered = cid, player["user_id"], None
        if is_party:
            party = await party_read.party_of(session, cid)
            if party is None:
                await _fail(cid, name, MSG_NOT_IN_PARTY, cid, None)
                continue
            target = int(party.leader_character_id)
            if target != cid:
                leader = players.get(target) or (await _players(session, [target])).get(target)
                if leader is None:
                    await _fail(cid, name, MSG_CHARACTER_NOT_FOUND, cid, None, write_row=False)
                    continue
                players.setdefault(target, leader)
                target_user = leader["user_id"]
                delivered = {"character_id": target, "name": leader["name"]}
        if target in handled_targets:
            await _fail(cid, name, MSG_LEADER_ALREADY, target, delivered, write_row=False)
            continue
        handled_targets.add(target)
        requested = cid if target != cid else None

        if mode == MODE_OFFER:
            if await _open_offer_exists(session, target, quest_id):
                await _fail(cid, name, MSG_ALREADY_OFFERED, target, delivered)
                continue
            try:
                await crud.accept_preflight(session, quest_id, target, bypass_requirements=ignore)
            except HTTPException as exc:
                await session.rollback()
                await _fail(cid, name, str(exc.detail), target, delivered)
                continue
            assignment_id = await _insert(
                session, quest_id=quest_id, title=title, character_id=target, requested_character_id=requested,
                mode=mode, ignore=ignore, message=message, status=STATUS_OFFERED, admin_user_id=admin_user_id)
            if assignment_id is None:
                await _fail(cid, name, MSG_ALREADY_OFFERED, target, delivered)
                continue
            results.append({"character_id": cid, "character_name": name, "status": RESULT_OFFERED, "reason": None,
                            "assignment_id": assignment_id, "delivered_to": delivered})
            await notify_fn(target_user, target, quest_id, assignment_id, quest_notify.KIND_OFFERED, title, message)
            continue

        # direct: the row first (its id goes on the taken rows), then the take as the GM's act
        assignment_id = await _insert(
            session, quest_id=quest_id, title=title, character_id=target, requested_character_id=requested,
            mode=mode, ignore=ignore, message=message, status=STATUS_ACCEPTED, admin_user_id=admin_user_id)
        if assignment_id is None:  # defensive: an accepted row never hits the open-offer key
            results.append({"character_id": cid, "character_name": name, "status": RESULT_FAILED,
                            "reason": MSG_ASSIGN_FAILED, "assignment_id": None, "delivered_to": delivered})
            continue
        try:
            outcome = await accept_fn(session, quest_id, target, bypass_requirements=ignore,
                                      assignment_id=assignment_id)
        except HTTPException as exc:
            await _close_failed(session, assignment_id, str(exc.detail))
            results.append({"character_id": cid, "character_name": name, "status": RESULT_FAILED,
                            "reason": str(exc.detail), "assignment_id": assignment_id, "delivered_to": delivered})
            continue
        except Exception:
            logger.exception("Direct quest assignment %s failed", assignment_id)
            await _close_failed(session, assignment_id, MSG_ASSIGN_FAILED)
            results.append({"character_id": cid, "character_name": name, "status": RESULT_FAILED,
                            "reason": MSG_ASSIGN_FAILED, "assignment_id": assignment_id, "delivered_to": delivered})
            continue
        now = crud._utcnow()
        await session.execute(
            text("UPDATE quest_assignments SET character_quest_id = :cq, responded_at = :now WHERE id = :id"),
            {"cq": int(outcome["character_quest_id"]), "now": now, "id": assignment_id})
        # an open offer of the same quest is superseded by the direct assignment
        await session.execute(
            text("UPDATE quest_assignments SET status = :revoked, revoked_at = :now, revoked_by_user_id = :admin "
                 "WHERE character_id = :c AND quest_id = :q AND status = :offered AND id <> :id"),
            {"revoked": STATUS_REVOKED, "now": now, "admin": int(admin_user_id), "c": target, "q": int(quest_id),
             "offered": STATUS_OFFERED, "id": assignment_id})
        await session.commit()
        results.append({"character_id": cid, "character_name": name, "status": RESULT_ASSIGNED,
                        "reason": _party_skip_reason(outcome.get("party")), "assignment_id": assignment_id,
                        "delivered_to": delivered})
        # FEAT-229: what the quest put into the bag («Получено: …») rides on the «выдал вам задание» push
        issued = quest_courier.issued_message(outcome)
        await notify_fn(target_user, target, quest_id, assignment_id, quest_notify.KIND_ASSIGNED, title, message,
                        **({"issued": issued} if issued else {}))

    tally: Dict[str, int] = {}
    for r in results:
        tally[r["status"]] = tally.get(r["status"], 0) + 1
    logger.info("Quest %s assigned (%s, ignore=%s) to %d character(s) by user %s: %s",
                quest_id, mode, ignore, len(picked), admin_user_id, tally)
    return {"quest_id": int(quest_id), "results": results}


async def _close_failed(session: AsyncSession, assignment_id: int, reason: str) -> None:
    try:
        await session.rollback()
    except Exception:
        pass
    await session.execute(
        text("UPDATE quest_assignments SET status = :failed, fail_reason = :reason WHERE id = :id"),
        {"failed": STATUS_FAILED, "reason": _clip(reason), "id": int(assignment_id)})
    await session.commit()


# --- player side ---------------------------------------------------------------------------------------------
async def list_offers(session: AsyncSession, character_id: int) -> dict:
    """D6: the character's open offers, newest first: {offers: [{assignment_id, offered_at, message, signature,
    ignore_requirements, available, unavailable_reason, quest_id, quest_title, quest}]}."""
    rows = (await session.execute(
        text("SELECT qa.id, qa.created_at, qa.message, qa.ignore_requirements, qa.quest_id, qa.quest_title "
             "FROM quest_assignments qa JOIN characters c ON c.id = qa.character_id "
             "LEFT JOIN quests wq ON wq.id = qa.quest_id "
             "WHERE qa.character_id = :c AND qa.status = :s AND wq.world_closed_at IS NULL "  # FEAT-227: hidden
             "ORDER BY qa.created_at DESC, qa.id DESC"),
        {"c": int(character_id), "s": STATUS_OFFERED})).fetchall()
    if rows:
        # FEAT-227 §3.4: a quest whose first ask is to kill a unique mob that is dead now is gone too — hidden
        dead = await quest_world.dead_target_quest_ids(session, [int(r[4]) for r in rows if r[4] is not None])
        rows = [r for r in rows if r[4] is None or int(r[4]) not in dead]
    if not rows:
        return {"offers": []}
    quest_ids = sorted({int(r[4]) for r in rows if r[4] is not None})
    quests = {}
    if quest_ids:
        quests = {int(q.id): q for q in (await session.execute(
            select(models.Quest).options(selectinload(models.Quest.objectives))
            .where(models.Quest.id.in_(quest_ids)))).scalars().all()}
    now = crud._utcnow()
    cards: Dict[tuple, dict] = {}
    for bypass in (False, True):
        live = sorted({int(r[4]) for r in rows if r[4] is not None and bool(r[3]) == bypass
                       and quests.get(int(r[4])) is not None and quests[int(r[4])].is_active})
        if live:
            for card in await crud._quest_cards(session, [quests[q] for q in live], character_id, now,
                                                board_fields=True, gm_offer=True, bypass_requirements=bypass):
                card["source_type"] = quests[int(card["id"])].source_type or schemas.QUEST_SOURCE_NPC
                cards[(int(card["id"]), bypass)] = card
    offers = []
    for assignment_id, created_at, message, ignore, quest_id, snapshot in rows:
        quest = quests.get(int(quest_id)) if quest_id is not None else None
        card = cards.get((int(quest_id), bool(ignore))) if quest_id is not None else None
        available, reason = True, None
        if quest is None or not quest.is_active or card is None:
            available, reason, card = False, MSG_OFFER_UNAVAILABLE, None
        elif card.get("player_status") == "active":
            available, reason = False, MSG_OFFER_TAKEN
        elif ignore and card.get("player_status") != "available":
            # the GM ignored the requirements: completed / cooldown / closed do not stop this offer
            card = {**card, "player_status": "available", "available_again_at": None}
        offers.append({
            "assignment_id": int(assignment_id), "offered_at": crud._as_datetime(created_at), "message": message,
            "signature": schemas.GM_SIGNATURE, "ignore_requirements": bool(ignore),
            "available": available, "unavailable_reason": reason,
            "quest_id": int(quest_id) if quest_id is not None else None,
            "quest_title": quest.title if quest is not None else snapshot, "quest": card,
        })
    return {"offers": offers}


async def open_offer(session: AsyncSession, assignment_id: int, character_id: int) -> dict:
    """D6: the character's own OPEN offer {id, quest_id, ignore_requirements}; 404 «Предложение не найдено» for
    a foreign / unknown / closed one (one text); 409 «Задание больше недоступно» (quest deleted / switched off)."""
    row = (await session.execute(
        text("SELECT qa.id, qa.quest_id, qa.ignore_requirements, q.is_active FROM quest_assignments qa "
             "LEFT JOIN quests q ON q.id = qa.quest_id "
             "WHERE qa.id = :id AND qa.character_id = :c AND qa.status = :s"),
        {"id": int(assignment_id), "c": int(character_id), "s": STATUS_OFFERED})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_OFFER_NOT_FOUND)
    if row[1] is None or not row[3]:
        raise HTTPException(status_code=409, detail=MSG_OFFER_UNAVAILABLE)
    return {"id": int(row[0]), "quest_id": int(row[1]), "ignore_requirements": bool(row[2])}


async def mark_accepted(session: AsyncSession, assignment_id: int, character_quest_id: int) -> None:
    """D6: after a successful accept — accept beats a concurrent revoke (`offered` or `revoked` -> accepted)."""
    await session.execute(
        text("UPDATE quest_assignments SET status = :accepted, character_quest_id = :cq, responded_at = :now "
             "WHERE id = :id AND status IN (:offered, :revoked)"),
        {"accepted": STATUS_ACCEPTED, "cq": int(character_quest_id), "now": crud._utcnow(),
         "id": int(assignment_id), "offered": STATUS_OFFERED, "revoked": STATUS_REVOKED})
    await session.commit()


async def decline_offer(session: AsyncSession, assignment_id: int, character_id: int) -> dict:
    """D6: «Отказаться» (also clears an unavailable offer). 404 one text for foreign / unknown / closed."""
    result = await session.execute(
        text("UPDATE quest_assignments SET status = :declined, responded_at = :now "
             "WHERE id = :id AND character_id = :c AND status = :offered"),
        {"declined": STATUS_DECLINED, "now": crud._utcnow(), "id": int(assignment_id), "c": int(character_id),
         "offered": STATUS_OFFERED})
    if not result.rowcount:
        await session.rollback()
        raise HTTPException(status_code=404, detail=MSG_OFFER_NOT_FOUND)
    await session.commit()
    return {"detail": MSG_DECLINED}


# --- admin side ----------------------------------------------------------------------------------------------
_ADMIN_SELECT = (
    "SELECT qa.id, qa.quest_id, qa.quest_title, qa.character_id, c.name, qa.requested_character_id, rc.name, "
    "qa.mode, qa.ignore_requirements, qa.message, qa.status, qa.fail_reason, qa.assigned_by_user_id, "
    "qa.revoked_by_user_id, qa.created_at, qa.responded_at, qa.revoked_at, qa.character_quest_id "
    "FROM quest_assignments qa "
    "LEFT JOIN characters c ON c.id = qa.character_id "
    "LEFT JOIN characters rc ON rc.id = qa.requested_character_id "
)


async def _usernames(session: AsyncSession, user_ids) -> Dict[int, Optional[str]]:
    ids = sorted({int(u) for u in user_ids if u is not None})
    if not ids:
        return {}
    placeholders, params = crud._in_params("us", ids)
    return {int(r[0]): r[1] for r in (await session.execute(
        text(f"SELECT id, username FROM users WHERE id IN ({placeholders})"), params)).fetchall()}


def _admin_row(r, users: Dict[int, Optional[str]]) -> dict:
    return {
        "id": int(r[0]), "quest_id": int(r[1]) if r[1] is not None else None, "quest_title": r[2],
        "character_id": int(r[3]), "character_name": r[4],
        "requested_character_id": int(r[5]) if r[5] is not None else None, "requested_character_name": r[6],
        "mode": r[7], "ignore_requirements": bool(r[8]), "message": r[9], "status": r[10], "fail_reason": r[11],
        "assigned_by": {"user_id": int(r[12]), "username": users.get(int(r[12]))},
        "revoked_by": {"user_id": int(r[13]), "username": users.get(int(r[13]))} if r[13] is not None else None,
        "created_at": crud._as_datetime(r[14]), "responded_at": crud._as_datetime(r[15]),
        "revoked_at": crud._as_datetime(r[16]),
        "character_quest_id": int(r[17]) if r[17] is not None else None,
    }


async def admin_list(session: AsyncSession, *, quest_id: Optional[int], character_id: Optional[int],
                     status: Optional[str], page: int, page_size: int) -> dict:
    """D7: assignments newest first with filters and paging (audit; usernames of the moderators — staff only)."""
    where, params = [], {}
    if quest_id is not None:
        where.append("qa.quest_id = :q")
        params["q"] = int(quest_id)
    if character_id is not None:
        where.append("(qa.character_id = :c OR qa.requested_character_id = :c)")
        params["c"] = int(character_id)
    if status is not None:
        where.append("qa.status = :s")
        params["s"] = status
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    total = int((await session.execute(
        text(f"SELECT COUNT(*) FROM quest_assignments qa{clause}"), params)).scalar() or 0)
    rows = (await session.execute(
        text(f"{_ADMIN_SELECT}{clause} ORDER BY qa.created_at DESC, qa.id DESC LIMIT :lim OFFSET :off"),
        {**params, "lim": int(page_size), "off": (int(page) - 1) * int(page_size)})).fetchall()
    users = await _usernames(session, [r[12] for r in rows] + [r[13] for r in rows])
    return {"items": [_admin_row(r, users) for r in rows], "total": total, "page": int(page),
            "page_size": int(page_size)}


async def admin_row(session: AsyncSession, assignment_id: int) -> Optional[dict]:
    r = (await session.execute(text(f"{_ADMIN_SELECT} WHERE qa.id = :id"), {"id": int(assignment_id)})).first()
    if r is None:
        return None
    return _admin_row(r, await _usernames(session, [r[12], r[13]]))


async def revoke(session: AsyncSession, assignment_id: int, admin_user_id: int) -> dict:
    """D7: only an open offer -> revoked (404 unknown, 409 otherwise). No player push."""
    status = (await session.execute(
        text("SELECT status FROM quest_assignments WHERE id = :id"), {"id": int(assignment_id)})).scalar()
    if status is None:
        raise HTTPException(status_code=404, detail=MSG_ASSIGNMENT_NOT_FOUND)
    result = await session.execute(
        text("UPDATE quest_assignments SET status = :revoked, revoked_at = :now, revoked_by_user_id = :admin "
             "WHERE id = :id AND status = :offered"),
        {"revoked": STATUS_REVOKED, "now": crud._utcnow(), "admin": int(admin_user_id), "id": int(assignment_id),
         "offered": STATUS_OFFERED})
    if not result.rowcount:
        await session.rollback()
        raise HTTPException(status_code=409, detail=MSG_REVOKE_ONLY_OFFERED)
    await session.commit()
    logger.info("Quest assignment %s revoked by user %s", assignment_id, admin_user_id)
    return await admin_row(session, assignment_id)


def _like_pattern(q: str) -> str:
    return "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


async def search_characters(session: AsyncSession, q: Optional[str], ids: Optional[List[int]]) -> List[dict]:
    """D8: player characters for the picker — `ids` (name lookup of picked ids) or `q` (digits = id, else name
    LIKE with escaped wildcards), at most 20 for a search. [{id, name, level, avatar, location_name, user_id}]."""
    base = ("SELECT c.id, c.name, c.level, c.avatar, l.name, c.user_id FROM characters c "
            "LEFT JOIN Locations l ON l.id = c.current_location_id WHERE c.is_npc = 0")
    if ids:
        placeholders, params = crud._in_params("sc", sorted({int(i) for i in ids}))
        rows = (await session.execute(text(f"{base} AND c.id IN ({placeholders}) ORDER BY c.id"), params)).fetchall()
    else:
        term = (q or "").strip()
        if not term:
            return []
        if term.isdigit():
            rows = (await session.execute(
                text(f"{base} AND (c.id = :id OR c.name LIKE :q ESCAPE '!') ORDER BY c.id = :id DESC, c.name "
                     f"LIMIT :lim"), {"id": int(term), "q": _like_pattern(term), "lim": SEARCH_LIMIT})).fetchall()
        else:
            rows = (await session.execute(
                text(f"{base} AND c.name LIKE :q ESCAPE '!' ORDER BY c.name, c.id LIMIT :lim"),
                {"q": _like_pattern(term), "lim": SEARCH_LIMIT})).fetchall()
    return [{"id": int(r[0]), "name": r[1], "level": r[2], "avatar": r[3], "location_name": r[4],
             "user_id": int(r[5]) if r[5] is not None else None} for r in rows]
