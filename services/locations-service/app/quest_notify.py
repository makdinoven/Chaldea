"""FEAT-219 §3.5 — quest notifications, sent AFTER the progress / turn-in commit.

Three kinds, all to the character's own user via RabbitMQ ``general_notifications`` (category «Прогресс»,
``ws_type = quest_update`` so the frontend refreshes the journal):

* ``ready``          — «Задание «X» можно сдать» (+ « у НПС «N» (Локация)» for NPC turn-in). Exactly once per
                       readiness: claimed by the conditional ``character_quests.ready_notified_at`` UPDATE
                       (an admin objective edit resets it, see ``crud._sync_quest_objectives``).
* ``objective_done`` — «Цель выполнена: … — «X»» for objectives completed by one batch when the quest is not
                       ready yet (several objectives of one quest -> one message). «ready» supersedes it.
* ``unlocked``       — «Доступно новое задание «Y» — НПС (Локация)» after the FIRST completion of a quest, for
                       every active quest that lists it as a prerequisite and whose requirements are now all met.
* ``stage``          — FEAT-220 «Задание «X»: новый этап — «S»» for stage transitions (``quest_stages`` dicts,
                       kind 'stage'; several in one batch -> the last one; none for via 'start').
                       Priority per character quest: ready > stage > objective_done.
* ``failed``         — FEAT-221 «Задание «X» провалено: <причина>» (+ « Взять снова можно после …» /
                       « Задание закрыто навсегда.»), one message per failed row (``quest_failure`` dicts, only
                       for rows this request / sweep pass actually failed — the claim's rowcount).
* ``discovered``     — FEAT-223 «В локации «L» вы что-то заметили» — a place quest («находка») became takeable for
                       a character standing in its location (arrival, or a prerequisite completed there). At most
                       once per (character, quest) ever (``character_quest_discoveries.notified_at`` claim); one
                       message per arrival; ``ws_data.location_id`` lets the client open the location. Item quests
                       are never announced (found by reading); a place quest never gets «Доступно новое задание».
* ``letter``         — FEAT-249 stage 3 «Вам письмо от <печать>» — a sealed letter («письмо-зазывалка») arrived
                       (``quest_letters``: arrival, completion, notebook open; exactly once per character + quest).
* ``offered`` / ``assigned`` — FEAT-224 «Летописец предлагает вам задание «X»» / «Летописец выдал вам задание
                       «X»» (+ «: «message»» of the GM) to the target character's user; ``ws_data.assignment_id``.
                       Personal quests are never announced by ``unlocked``.
* ``party_accepted`` / ``party_completed`` — FEAT-221 party quests: «Лидер отряда «L» взял групповое задание
                       «X»» to the members of a new run; «Отряд сдал задание «X»: +G марок, +E опыта» to the
                       rewarded participants who did not turn it in themselves.

Entry points take plain dicts (the collector rows of ``crud._advance_matching_objectives``) and open their OWN
session; every failure is logged and swallowed — notifications never break gameplay.
Limitation: a quest whose last missing piece is a `collect` item that simply arrives in the bag gets no
«можно сдать» push (collect is counted live, inventory emits nothing) — the journal shows it ready.
"""

import logging
from types import SimpleNamespace
from typing import Dict, Iterable, List, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import faction_read
import quest_courier
import quest_failure
import quest_leads  # FEAT-249
import quest_letters  # FEAT-249 stage 3
import quest_requirements
import quest_sources
import quest_stages
import quest_world
import quest_pools  # FEAT-230
import rabbitmq_publisher
import schemas
from database import async_session

logger = logging.getLogger(__name__)

QUEST_NOTIFY_CATEGORY = "progress"   # notification-service «Прогресс» (players may mute it)
QUEST_WS_TYPE = "quest_update"
KIND_OBJECTIVE_DONE = "objective_done"
KIND_READY = "ready"
KIND_UNLOCKED = "unlocked"
KIND_STAGE = "stage"  # FEAT-220
KIND_FAILED = "failed"  # FEAT-221
KIND_EXPIRED = "expired"  # FEAT-242: a daily / weekly quest missed its deadline — removed, no penalty
KIND_PARTY_ACCEPTED = "party_accepted"    # FEAT-221 §3.4.2
KIND_PARTY_COMPLETED = "party_completed"  # FEAT-221 §3.4.5
KIND_DISCOVERED = "discovered"  # FEAT-223 D11
MSG_DISCOVERED = "В локации «{location}» вы что-то заметили"
# FEAT-224 D9: a GM offered / gave a quest (signed «Летописец», never the moderator's name)
KIND_OFFERED = "offered"
KIND_ASSIGNED = "assigned"
MSG_OFFERED = "{signature} предлагает вам задание «{title}»"
MSG_ASSIGNED = "{signature} выдал вам задание «{title}»"
MSG_GM_MESSAGE = ": «{message}»"
# sources never announced by «Доступно новое задание» (item: found by reading; personal: only from a GM)
NEVER_ANNOUNCED = ("item", "personal")

MSG_READY = "Задание «{title}» можно сдать"
MSG_READY_AT_NPC = " у НПС «{npc}»"
MSG_READY_AT_BOARD = " на доске «{npc}»"  # FEAT-222 (the `_with_place` template key is `npc`)
MSG_PLACE = " ({location})"
MSG_OBJECTIVE_DONE = "Цель выполнена: {objectives} — «{title}»"
MSG_OBJECTIVES_DONE = "Цели выполнены: {objectives} — «{title}»"
MSG_UNLOCKED = "Доступно новое задание «{title}»"
MSG_UNLOCKED_NPC = " — {npc}"
MSG_UNLOCKED_BOARD = " — на доске «{npc}»"  # FEAT-222
MSG_STAGE = "Задание «{title}»: новый этап — «{stage}»"
MSG_FAILED = "Задание «{title}» провалено: {reason}"
MSG_EXPIRED = "Срок задания «{title}» истёк — оно снято без штрафа"  # FEAT-242
MSG_FAILED_RETRY = "Взять снова можно после {when}."
MSG_FAILED_FINAL = "Задание закрыто навсегда."
SENTENCE_ENDINGS = (".", "!", "?", "…")


def _append_sentence(message: str, sentence: str) -> str:
    """Append ``sentence`` after ``message`` as a separate sentence: close the reason with a period
    unless it already ends with terminal punctuation (admin / dialogue texts may)."""
    message = message.rstrip()
    if not message.endswith(SENTENCE_ENDINGS):
        message += "."
    return f"{message} {sentence}"
OBJECTIVES_JOINER = "; "
MSG_PARTY_ACCEPTED = "Лидер отряда «{leader}» взял групповое задание «{title}»"
MSG_PARTY_COMPLETED = "Отряд сдал задание «{title}»"
MSG_PARTY_REWARD_GOLD = "+{amount} марок"
MSG_PARTY_REWARD_EXP = "+{amount} опыта"


async def _publish(user_id: int, message: str, character_id: int, quest_id: int, kind: str,
                   extra: Optional[dict] = None) -> None:
    ws_data = {"character_id": int(character_id), "quest_id": int(quest_id), "kind": kind}
    if extra:
        ws_data.update(extra)  # FEAT-223: `location_id` of a discovery
    await rabbitmq_publisher.publish_notification(
        user_id, message, category=QUEST_NOTIFY_CATEGORY, ws_type=QUEST_WS_TYPE, ws_data=ws_data)


async def _npc_place(session: AsyncSession, npc_ids: Iterable) -> Dict[int, dict]:
    """{npc_id: {name, location_name, available}} — `available` = can take turn-ins (alive, placed)."""
    ids = sorted({int(i) for i in npc_ids if i})
    if not ids:
        return {}
    states = await crud.npc_turn_in_states(session, ids)
    placeholders, params = crud._in_params("np", ids)
    rows = (await session.execute(
        text(f"SELECT c.id, c.name, l.name FROM characters c "
             f"LEFT JOIN Locations l ON l.id = c.current_location_id WHERE c.id IN ({placeholders})"),
        params,
    )).fetchall()
    return {int(r[0]): {"name": r[1], "location_name": r[2],
                        "available": crud.turn_in_npc_warning(states.get(int(r[0]))) is None}
            for r in rows}


async def _board_place(session: AsyncSession, board_ids: Iterable) -> Dict[int, dict]:
    """FEAT-222: {board_id: {name, location_name, available}} — `available` = the board is switched on."""
    ids = sorted({int(i) for i in board_ids if i})
    if not ids:
        return {}
    placeholders, params = crud._in_params("bp", ids)
    rows = (await session.execute(
        text(f"SELECT b.id, b.name, l.name, b.is_active FROM quest_boards b "
             f"LEFT JOIN Locations l ON l.id = b.location_id WHERE b.id IN ({placeholders})"),
        params,
    )).fetchall()
    return {int(r[0]): {"name": r[1], "location_name": r[2], "available": bool(r[3])} for r in rows}


def _with_place(text_: str, npc: Optional[dict], npc_template: str) -> str:
    if not npc or not npc.get("name"):
        return text_
    text_ += npc_template.format(npc=npc["name"])
    if npc.get("location_name"):
        text_ += MSG_PLACE.format(location=npc["location_name"])
    return text_


async def _claim_ready(session: AsyncSession, character_quest_id: int) -> bool:
    result = await session.execute(
        text("UPDATE character_quests SET ready_notified_at = :now "
             "WHERE id = :cq AND ready_notified_at IS NULL AND status = 'active'"),
        {"now": crud._utcnow(), "cq": int(character_quest_id)},
    )
    await session.commit()
    return result.rowcount == 1


async def _resolve(session: AsyncSession, transition: dict) -> dict:
    """A transition given as {character_id, quest_id, objective_id} (e.g. a `deliver` hand-over) -> + its
    active `character_quest_id` and the objective `description`."""
    if transition.get("character_quest_id") is not None or transition.get("objective_id") is None:
        return transition
    row = (await session.execute(
        text("SELECT cq.id, qo.description FROM character_quests cq "
             "JOIN quest_objectives qo ON qo.quest_id = cq.quest_id "
             "WHERE cq.character_id = :cid AND cq.quest_id = :qid AND cq.status = 'active' AND qo.id = :oid"),
        {"cid": int(transition.get("character_id") or 0), "qid": int(transition.get("quest_id") or 0),
         "oid": int(transition["objective_id"])},
    )).first()
    if row is None:
        return transition
    return {**transition, "character_quest_id": int(row[0]), "description": row[1]}


def _turn_in_board(row) -> Optional[int]:
    """FEAT-223 D13: the effective turn-in board of a ready-push row (board_id 9, turn_in_board_id 10, source 11)."""
    ref = SimpleNamespace(board_id=row[9] if len(row) > 9 else None,
                          turn_in_board_id=row[10] if len(row) > 10 else None,
                          source_type=row[11] if len(row) > 11 else None)
    return crud.effective_turn_in_board_id(ref)


async def build_transition_messages(session: AsyncSession, transitions: List[dict]) -> List[dict]:
    """Messages for freshly completed objectives: [{user_id, message, character_id, quest_id, kind}].
    Claims `ready_notified_at` (commits) — call once per batch, after the progress commit."""
    transitions = [await _resolve(session, t) for t in transitions]
    by_cq: Dict[int, List[str]] = {}
    last_stage: Dict[int, dict] = {}  # FEAT-220: the latest stage entered per character quest
    for t in transitions:
        cq_id = t.get("character_quest_id")
        if cq_id is None:
            continue
        descriptions = by_cq.setdefault(int(cq_id), [])
        if t.get("kind") == quest_stages.TRANSITION_KIND_STAGE:
            if t.get("via") != quest_stages.VIA_START:
                last_stage[int(cq_id)] = t
            continue
        if t.get("description") and t["description"] not in descriptions:
            descriptions.append(t["description"])
    if not by_cq:
        return []
    placeholders, params = crud._in_params("cq", sorted(by_cq))
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, cq.character_id, cq.quest_id, q.title, q.turn_in_mode, q.turn_in_npc_id, q.npc_id,
                   c.user_id, c.is_npc, q.board_id, q.turn_in_board_id, q.source_type
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            JOIN characters c ON c.id = cq.character_id
            WHERE cq.id IN ({placeholders}) AND cq.status = 'active'
        """),
        params,
    )).fetchall()
    rows = [r for r in rows if r[7] is not None and not r[8]]  # NPCs / user-less characters get nothing
    # FEAT-222: a board quest has no giver (npc_id NULL) — never int(None); board mode names the board
    npc_mode = [r[5] or r[6] for r in rows if r[4] == "npc" and (r[5] or r[6])]
    places = await _npc_place(session, npc_mode) if npc_mode else {}
    board_mode = [_turn_in_board(r) for r in rows if r[4] == "board" and _turn_in_board(r)]
    boards = await _board_place(session, board_mode) if board_mode else {}

    messages: List[dict] = []
    for r in rows:
        cq_id, character_id, quest_id, title, mode, turn_in_npc_id, giver_id, user_id, _is_npc = r[:9]
        board_id = _turn_in_board(r)  # FEAT-223 D13: the EFFECTIVE turn-in board
        state = await crud.check_quest_completable(session, int(character_id), int(quest_id))
        if state and state["all_completed"]:
            if not await _claim_ready(session, int(cq_id)):
                continue  # already announced; «ready» supersedes «objective done»
            place, template = None, MSG_READY_AT_NPC
            if mode == "npc" and (turn_in_npc_id or giver_id):
                place = places.get(int(turn_in_npc_id or giver_id))
            elif mode == "board" and board_id:
                place, template = boards.get(int(board_id)), MSG_READY_AT_BOARD
            message = _with_place(MSG_READY.format(title=title),
                                  place if place and place["available"] else None, template)
            kind = KIND_READY
        elif int(cq_id) in last_stage:
            message = MSG_STAGE.format(title=title, stage=last_stage[int(cq_id)].get("stage_title") or "")
            kind = KIND_STAGE
        else:
            done = by_cq[int(cq_id)]
            if not done:
                continue
            template = MSG_OBJECTIVE_DONE if len(done) == 1 else MSG_OBJECTIVES_DONE
            message = template.format(objectives=OBJECTIVES_JOINER.join(done), title=title)
            kind = KIND_OBJECTIVE_DONE
        messages.append({"user_id": int(user_id), "message": message, "character_id": int(character_id),
                         "quest_id": int(quest_id), "kind": kind})
    return messages


async def notify_transitions(transitions: Optional[List[dict]]) -> None:
    """After-commit entry: rows of completed objectives (need `character_quest_id`, `description`).
    FEAT-221: failures collected by the same path (kind 'failed' — e.g. a party sync inside the event engine)
    go to `notify_failures`. Own session; errors logged."""
    failures = [t for t in (transitions or []) if t.get("kind") == KIND_FAILED]
    if failures:
        await notify_failures(failures)
    done = [t for t in (transitions or []) if t.get("just_completed", True) and t.get("kind") != KIND_FAILED]
    if not done:
        return
    try:
        async with async_session() as session:
            messages = await build_transition_messages(session, done)
        for m in messages:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"])
    except Exception as exc:
        logger.warning("Quest notifications failed: %s", exc)


async def build_unlock_messages(session: AsyncSession, character_id: int, quest_id: int) -> List[dict]:
    """«Доступно новое задание» for quests that list `quest_id` as a prerequisite — only on the FIRST
    completion of `quest_id`, only quests now fully unlocked that the character neither holds nor finished,
    never a quest hidden / closed by a faction gate."""
    owner = (await session.execute(
        text("SELECT user_id, is_npc FROM characters WHERE id = :cid"), {"cid": int(character_id)})).first()
    if owner is None or owner[0] is None or owner[1]:
        return []
    completions = (await session.execute(
        text("SELECT COUNT(*) FROM character_quests "
             "WHERE character_id = :cid AND quest_id = :qid AND status = 'completed'"),
        {"cid": int(character_id), "qid": int(quest_id)},
    )).scalar() or 0
    if int(completions) != 1:
        return []
    dependents = (await session.execute(
        text("""
            SELECT q.id, q.title, q.npc_id, q.min_level, q.min_reputation_tier, q.min_fame_tier,
                   q.faction_id, q.min_faction_rank_id, q.source_type, q.board_id, q.place_location_id,
                   q.take_conditions, q.quest_type, q.pool_pinned
            FROM quest_prerequisites qp JOIN quests q ON q.id = qp.quest_id
            WHERE qp.required_quest_id = :qid AND q.is_active = 1 AND q.world_closed_at IS NULL
            ORDER BY q.id
        """),
        {"qid": int(quest_id)},
    )).fetchall()
    if not dependents:
        return []
    # FEAT-227: a quest whose first ask is to kill a unique mob that is dead now is gone — never announced
    dead = await quest_world.dead_target_quest_ids(session, [int(d[0]) for d in dependents])
    dependents = [d for d in dependents if int(d[0]) not in dead]
    if not dependents:
        return []
    dep_ids = [int(d[0]) for d in dependents]
    placeholders, params = crud._in_params("dq", dep_ids)
    params["cid"] = int(character_id)
    taken = {int(r[0]) for r in (await session.execute(
        text(f"SELECT DISTINCT quest_id FROM character_quests WHERE character_id = :cid "
             f"AND status IN ('active', 'completed') AND quest_id IN ({placeholders})"),
        params,
    )).fetchall()}
    prereq_rows = (await session.execute(
        text(f"SELECT quest_id, required_quest_id FROM quest_prerequisites WHERE quest_id IN ({placeholders})"),
        {k: v for k, v in params.items() if k != "cid"},
    )).fetchall()
    prereqs: Dict[int, List[int]] = {}
    for r in prereq_rows:
        prereqs.setdefault(int(r[0]), []).append(int(r[1]))

    # FEAT-223 D12: item quests are found by reading (never announced); place quests never get «Доступно новое
    # задание» — only the discovery push, and only while the character stands in their location
    # FEAT-224 D2: personal quests come only from a GM — never announced either
    candidates = [d for d in dependents if int(d[0]) not in taken and (len(d) <= 8 or d[8] not in NEVER_ANNOUNCED)]
    messages: List[dict] = []
    found_leads: Dict[int, int] = {}
    places_now = [d for d in candidates if len(d) > 8 and d[8] == "place"]
    candidates = [d for d in candidates if not (len(d) > 8 and d[8] == "place")]
    if places_now:
        here = await quest_sources.character_location(session, int(character_id))
        found = [int(d[0]) for d in places_now if here is not None and len(d) > 10 and d[10] == here]
        if found:
            claimed = await quest_sources.takeable_discovery_claims(session, int(character_id), here, found)
            await session.commit()
            found_leads = {int(q): int(here) for q in claimed}  # FEAT-249 (Q6): a pushed find is a lead
            if claimed:
                name = (await session.execute(
                    text("SELECT name FROM Locations WHERE id = :id"), {"id": here})).scalar()
                messages.append({"user_id": int(owner[0]), "message": MSG_DISCOVERED.format(location=name or ""),
                                 "character_id": int(character_id), "quest_id": claimed[0],
                                 "kind": KIND_DISCOVERED, "extra": {"location_id": here}})
    # FEAT-230: a quest rotated out of its board / NPC pool today is not announced (it cannot be taken today)
    rotated = await _rotated_out(session, candidates)
    candidates = [d for d in candidates if int(d[0]) not in rotated]
    if not candidates:
        await _record_leads(session, character_id, [], found_leads)
        return messages
    faction_gates = await faction_read.quest_faction_gates(
        session, int(character_id), [(d[6], d[7]) for d in candidates])
    ctx = quest_requirements.RequirementContext(session, int(character_id))
    places = await _npc_place(session, [d[2] for d in candidates])
    # FEAT-222: board quests — the place is the board (+ its location); no giver NPC
    boards = await _board_place(session, [d[9] for d in candidates if len(d) > 9 and d[9]])
    for d in candidates:
        gate = faction_gates.gate(d[6], d[7])
        if gate.hidden or gate.reason:
            continue
        board_id = d[9] if len(d) > 9 else None
        is_board = len(d) > 8 and d[8] == "board"
        board = boards.get(int(board_id)) if board_id else None
        if is_board and not (board and board["available"]):
            continue  # a board quest without an active board cannot be taken — nothing to announce
        quest = SimpleNamespace(min_level=d[3], npc_id=d[2], min_reputation_tier=d[4], min_fame_tier=d[5],
                                board_id=board_id, take_conditions=d[11] if len(d) > 11 else None)
        results = await quest_requirements.evaluate(  # FEAT-245: only the verdict matters, no «Где взять» read
            ctx, quest_requirements.quest_requirements(quest, prereqs.get(int(d[0]), [])), source_hints=False)
        take = quest_requirements.take_requirements(quest)  # FEAT-227: the take conditions gate it too
        if take:
            results = list(results) + await quest_requirements.evaluate(ctx, take, dialogue=True,
                                                                        source_hints=False)
        if quest_requirements.locked_reason(results) is not None:
            continue
        if is_board:
            message = _with_place(MSG_UNLOCKED.format(title=d[1]), board, MSG_UNLOCKED_BOARD)
        else:
            message = _with_place(MSG_UNLOCKED.format(title=d[1]),
                                  places.get(int(d[2])) if d[2] else None, MSG_UNLOCKED_NPC)
        messages.append({"user_id": int(owner[0]), "message": message, "character_id": int(character_id),
                         "quest_id": int(d[0]), "kind": KIND_UNLOCKED})
    await _record_leads(session, character_id, [m["quest_id"] for m in messages if m["kind"] == KIND_UNLOCKED],
                        found_leads)
    return messages


async def _record_leads(session: AsyncSession, character_id: int, unlocked_ids: List[int],
                        found: Dict[int, int]) -> None:
    """FEAT-249 source 6: the announced quests become leads (unlock / find) — one commit; a failure is logged and
    the notifications still go out."""
    if not unlocked_ids and not found:
        return
    try:
        if await quest_leads.record_notified(session, int(character_id), unlocked_ids, found):
            await session.commit()
            quest_leads.quest_lead_notify.schedule([int(character_id)])  # the batched «В записной книжке…»
    except Exception as exc:
        logger.warning("Quest leads of character %s (notifications) failed: %s", character_id, exc)
        try:
            await session.rollback()
        except Exception:
            pass


async def _rotated_out(session: AsyncSession, rows) -> set:
    """FEAT-230: ids of the dependent-quest rows (columns of `build_unlock_messages`) rotated out today."""
    quests = [SimpleNamespace(id=int(d[0]), npc_id=d[2], source_type=d[8], board_id=d[9], quest_type=d[12],
                              pool_pinned=d[13]) for d in rows if len(d) > 13]
    if not quests:
        return set()
    return (await quest_pools.pool_state(session, quests, crud._utcnow())).hidden


async def notify_unlocks(character_id: int, quest_id: int) -> None:
    """After a successful turn-in (after its commit). Own session; errors logged."""
    try:
        async with async_session() as session:
            messages = await build_unlock_messages(session, character_id, quest_id)
            # FEAT-249 stage 3: after-quest hints + letters (a `complete_quest` trigger), and — when all of it gave
            # nothing new — one job nearby from the giver; errors swallowed inside
            messages += await quest_letters.after_completion(session, character_id, quest_id,
                                                             unlocked=bool(messages))
        for m in messages:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"], m.get("extra"))
    except Exception as exc:
        logger.warning("Quest unlock notifications failed: %s", exc)


async def build_discovery_messages(session: AsyncSession, arrivals: Iterable) -> List[dict]:
    """FEAT-223 D11 (a): after an arrival batch — per (character, location) the takeable discoveries there are
    claimed (once ever per quest) and ONE «вы что-то заметили» message goes out. Player characters only.
    Commits the claims."""
    messages: List[dict] = []
    for character_id, location_id in arrivals or []:
        if not await quest_sources.place_quests(session, int(location_id)):
            continue  # the common case: no «находка» in this location
        owner = (await session.execute(
            text("SELECT user_id, is_npc FROM characters WHERE id = :cid"), {"cid": int(character_id)})).first()
        if owner is None or owner[0] is None or owner[1]:
            continue
        claimed = await quest_sources.takeable_discovery_claims(session, int(character_id), int(location_id))
        await session.commit()
        if not claimed:
            continue
        await _record_leads(session, character_id, [], {int(q): int(location_id) for q in claimed})  # FEAT-249
        name = (await session.execute(
            text("SELECT name FROM Locations WHERE id = :id"), {"id": int(location_id)})).scalar()
        messages.append({"user_id": int(owner[0]), "message": MSG_DISCOVERED.format(location=name or ""),
                         "character_id": int(character_id), "quest_id": claimed[0], "kind": KIND_DISCOVERED,
                         "extra": {"location_id": int(location_id)}})
    return messages


async def notify_discoveries(arrivals: Optional[List]) -> None:
    """After-commit entry of the arrival hook (`visit_location` batch). Own session; errors logged."""
    if not arrivals:
        return
    try:
        async with async_session() as session:
            messages = await build_discovery_messages(session, arrivals)
            messages += await quest_letters.on_arrivals(session, arrivals)  # FEAT-249 stage 3: letters
        for m in messages:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"], m.get("extra"))
    except Exception as exc:
        logger.warning("Quest discovery notifications failed: %s", exc)


async def publish_messages(messages: Optional[List[dict]]) -> None:
    """Publish prepared quest notifications (e.g. the letters of a notebook open); errors logged."""
    for m in messages or []:
        try:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"], m.get("extra"))
        except Exception as exc:
            logger.warning("Quest notification failed: %s", exc)


async def build_failure_messages(session: AsyncSession, failures: List[dict]) -> List[dict]:
    """FEAT-221 §3.2.4: «Задание «X» провалено: …» per failed row (`quest_failure.fail_rows` dicts) + the
    retake rule of a penalising failure. NPCs / user-less characters get nothing."""
    by_cq = {int(f["character_quest_id"]): f for f in failures if f.get("character_quest_id") is not None}
    if not by_cq:
        return []
    placeholders, params = crud._in_params("fc", sorted(by_cq))
    rows = (await session.execute(
        text(f"""
            SELECT cq.id, cq.character_id, cq.quest_id, q.title, q.fail_is_final, q.retry_cooldown_minutes,
                   c.user_id, c.is_npc, cq.fail_penalty
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            JOIN characters c ON c.id = cq.character_id
            WHERE cq.id IN ({placeholders})
        """),
        params,
    )).fetchall()
    messages: List[dict] = []
    for cq_id, character_id, quest_id, title, final, cooldown, user_id, is_npc, penalty in rows:
        if user_id is None or is_npc:
            continue
        failure = by_cq[int(cq_id)]
        if failure.get("reason") == quest_failure.REASON_EXPIRED:  # FEAT-242: neutral, not a failure
            messages.append({"user_id": int(user_id), "message": MSG_EXPIRED.format(title=title),
                             "character_id": int(character_id), "quest_id": int(quest_id), "kind": KIND_EXPIRED})
            continue
        message = MSG_FAILED.format(title=title, reason=quest_failure.reason_text(failure.get("fail_text"))
                                    or quest_failure.TEXT_ADMIN)
        if failure.get("reason") in quest_failure.PENALISING_REASONS:
            failed_at = quest_failure._as_datetime(failure.get("failed_at")) or crud._utcnow()
            block = quest_failure.retake_block(final, cooldown, failed_at, crud._utcnow())
            if block is not None and block[0] == quest_failure.PLAYER_STATUS_FAILED_FINAL:
                message = _append_sentence(message, MSG_FAILED_FINAL)
            elif block is not None:
                message = _append_sentence(message, MSG_FAILED_RETRY.format(when=quest_failure.format_msk(block[1])))
            # FEAT-229: «Штраф: −50 репутации, тень +30. Выданное стало краденым.»
            penalty_sentence = quest_courier.failure_sentence(penalty)
            if penalty_sentence:
                message = _append_sentence(message, penalty_sentence)
        messages.append({"user_id": int(user_id), "message": message, "character_id": int(character_id),
                         "quest_id": int(quest_id), "kind": KIND_FAILED})
    return messages


async def notify_failures(failures: Optional[List[dict]]) -> None:
    """After-commit entry for failures (lazy read paths, sweep, dialogue, admin). Own session; errors
    logged. Nothing to send -> no session is opened."""
    if not failures:
        return
    try:
        async with async_session() as session:
            messages = await build_failure_messages(session, failures)
        for m in messages:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"])
    except Exception as exc:
        logger.warning("Quest failure notifications failed: %s", exc)
    # FEAT-229: the claimed penalty / stolen parcels (own session, never raises; the sweep retries what is left)
    await quest_courier.settle_failures(failures, async_session)


async def _user_ids(session: AsyncSession, character_ids: Iterable[int]) -> Dict[int, int]:
    """{character_id: user_id} of player characters (NPCs / user-less characters left out)."""
    ids = sorted({int(c) for c in character_ids})
    if not ids:
        return {}
    placeholders, params = crud._in_params("pu", ids)
    rows = (await session.execute(
        text(f"SELECT id, user_id, is_npc FROM characters WHERE id IN ({placeholders})"), params)).fetchall()
    return {int(r[0]): int(r[1]) for r in rows if r[1] is not None and not r[2]}


async def notify_party_accepted(leader_name: str, quest_id: int, quest_title: str,
                                member_ids: Iterable[int]) -> None:
    """FEAT-221 §3.4.2: «Лидер отряда «L» взял групповое задание «X»» to every participant but the leader.
    After the accept commit; own session; errors logged."""
    member_ids = list(member_ids)
    if not member_ids:
        return
    try:
        async with async_session() as session:
            users = await _user_ids(session, member_ids)
        message = MSG_PARTY_ACCEPTED.format(leader=leader_name or "", title=quest_title or "")
        for cid in member_ids:
            if int(cid) in users:
                await _publish(users[int(cid)], message, int(cid), quest_id, KIND_PARTY_ACCEPTED)
    except Exception as exc:
        logger.warning("Party quest accept notifications failed: %s", exc)


def party_completed_message(quest_title: str, currency: int, exp: int) -> str:
    """«Отряд сдал задание «X»: +G марок, +E опыта» (parts without a reward left out)."""
    parts = []
    if currency:
        parts.append(MSG_PARTY_REWARD_GOLD.format(amount=int(currency)))
    if exp:
        parts.append(MSG_PARTY_REWARD_EXP.format(amount=int(exp)))
    message = MSG_PARTY_COMPLETED.format(title=quest_title or "")
    return message + (": " + ", ".join(parts) if parts else "")


async def notify_party_completed(quest_id: int, quest_title: str, rewards: List[dict]) -> None:
    """FEAT-221 §3.4.5: to every rewarded participant except the one who turned it in — `rewards` =
    [{character_id, reward_currency, reward_exp}]. After the turn-in commit; own session; errors logged."""
    if not rewards:
        return
    try:
        async with async_session() as session:
            users = await _user_ids(session, [r["character_id"] for r in rewards])
        for r in rewards:
            cid = int(r["character_id"])
            if cid in users:
                await _publish(users[cid], party_completed_message(quest_title, r.get("reward_currency") or 0,
                                                                   r.get("reward_exp") or 0),
                               cid, quest_id, KIND_PARTY_COMPLETED)
    except Exception as exc:
        logger.warning("Party quest completion notifications failed: %s", exc)


def assignment_message(kind: str, title: str, message: Optional[str]) -> str:
    """FEAT-224 D9: the text of an ``offered`` / ``assigned`` push (the signature is the constant «Летописец»)."""
    template = MSG_OFFERED if kind == KIND_OFFERED else MSG_ASSIGNED
    text_ = template.format(signature=schemas.GM_SIGNATURE, title=title or "")
    if message:
        text_ += MSG_GM_MESSAGE.format(message=message)
    return text_


async def notify_assignment(user_id: Optional[int], character_id: int, quest_id: int, assignment_id: int,
                            kind: str, title: str, message: Optional[str], issued: Optional[str] = None) -> None:
    """FEAT-224 D9: after the commit; errors logged and swallowed (a missing user = nothing to send).
    FEAT-229: ``issued`` = «Получено: …» of a courier quest, appended as its own sentence."""
    if not user_id:
        return
    text_ = assignment_message(kind, title, message)
    if issued:
        text_ = f"{text_}. {issued}"
    try:
        await _publish(int(user_id), text_, int(character_id), int(quest_id),
                       kind, {"assignment_id": int(assignment_id)})
    except Exception as exc:
        logger.warning("Quest assignment notification failed: %s", exc)
