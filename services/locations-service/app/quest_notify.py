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
import quest_failure
import quest_requirements
import quest_stages
import rabbitmq_publisher
from database import async_session

logger = logging.getLogger(__name__)

QUEST_NOTIFY_CATEGORY = "progress"   # notification-service «Прогресс» (players may mute it)
QUEST_WS_TYPE = "quest_update"
KIND_OBJECTIVE_DONE = "objective_done"
KIND_READY = "ready"
KIND_UNLOCKED = "unlocked"
KIND_STAGE = "stage"  # FEAT-220
KIND_FAILED = "failed"  # FEAT-221
KIND_PARTY_ACCEPTED = "party_accepted"    # FEAT-221 §3.4.2
KIND_PARTY_COMPLETED = "party_completed"  # FEAT-221 §3.4.5

MSG_READY = "Задание «{title}» можно сдать"
MSG_READY_AT_NPC = " у НПС «{npc}»"
MSG_PLACE = " ({location})"
MSG_OBJECTIVE_DONE = "Цель выполнена: {objectives} — «{title}»"
MSG_OBJECTIVES_DONE = "Цели выполнены: {objectives} — «{title}»"
MSG_UNLOCKED = "Доступно новое задание «{title}»"
MSG_UNLOCKED_NPC = " — {npc}"
MSG_STAGE = "Задание «{title}»: новый этап — «{stage}»"
MSG_FAILED = "Задание «{title}» провалено: {reason}"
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


async def _publish(user_id: int, message: str, character_id: int, quest_id: int, kind: str) -> None:
    await rabbitmq_publisher.publish_notification(
        user_id, message, category=QUEST_NOTIFY_CATEGORY, ws_type=QUEST_WS_TYPE,
        ws_data={"character_id": int(character_id), "quest_id": int(quest_id), "kind": kind})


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
                   c.user_id, c.is_npc
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            JOIN characters c ON c.id = cq.character_id
            WHERE cq.id IN ({placeholders}) AND cq.status = 'active'
        """),
        params,
    )).fetchall()
    rows = [r for r in rows if r[7] is not None and not r[8]]  # NPCs / user-less characters get nothing
    npc_mode = [int(r[5] or r[6]) for r in rows if r[4] == "npc"]
    places = await _npc_place(session, npc_mode) if npc_mode else {}

    messages: List[dict] = []
    for cq_id, character_id, quest_id, title, mode, turn_in_npc_id, giver_id, user_id, _is_npc in rows:
        state = await crud.check_quest_completable(session, int(character_id), int(quest_id))
        if state and state["all_completed"]:
            if not await _claim_ready(session, int(cq_id)):
                continue  # already announced; «ready» supersedes «objective done»
            npc = places.get(int(turn_in_npc_id or giver_id)) if mode == "npc" else None
            message = _with_place(MSG_READY.format(title=title),
                                  npc if npc and npc["available"] else None, MSG_READY_AT_NPC)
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
                   q.faction_id, q.min_faction_rank_id
            FROM quest_prerequisites qp JOIN quests q ON q.id = qp.quest_id
            WHERE qp.required_quest_id = :qid AND q.is_active = 1
            ORDER BY q.id
        """),
        {"qid": int(quest_id)},
    )).fetchall()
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

    candidates = [d for d in dependents if int(d[0]) not in taken]
    if not candidates:
        return []
    faction_gates = await faction_read.quest_faction_gates(
        session, int(character_id), [(d[6], d[7]) for d in candidates])
    ctx = quest_requirements.RequirementContext(session, int(character_id))
    places = await _npc_place(session, [d[2] for d in candidates])
    messages: List[dict] = []
    for d in candidates:
        gate = faction_gates.gate(d[6], d[7])
        if gate.hidden or gate.reason:
            continue
        quest = SimpleNamespace(min_level=d[3], npc_id=d[2], min_reputation_tier=d[4], min_fame_tier=d[5])
        results = await quest_requirements.evaluate(
            ctx, quest_requirements.quest_requirements(quest, prereqs.get(int(d[0]), [])))
        if quest_requirements.locked_reason(results) is not None:
            continue
        message = _with_place(MSG_UNLOCKED.format(title=d[1]), places.get(int(d[2])), MSG_UNLOCKED_NPC)
        messages.append({"user_id": int(owner[0]), "message": message, "character_id": int(character_id),
                         "quest_id": int(d[0]), "kind": KIND_UNLOCKED})
    return messages


async def notify_unlocks(character_id: int, quest_id: int) -> None:
    """After a successful turn-in (after its commit). Own session; errors logged."""
    try:
        async with async_session() as session:
            messages = await build_unlock_messages(session, character_id, quest_id)
        for m in messages:
            await _publish(m["user_id"], m["message"], m["character_id"], m["quest_id"], m["kind"])
    except Exception as exc:
        logger.warning("Quest unlock notifications failed: %s", exc)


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
                   c.user_id, c.is_npc
            FROM character_quests cq
            JOIN quests q ON q.id = cq.quest_id
            JOIN characters c ON c.id = cq.character_id
            WHERE cq.id IN ({placeholders})
        """),
        params,
    )).fetchall()
    messages: List[dict] = []
    for cq_id, character_id, quest_id, title, final, cooldown, user_id, is_npc in rows:
        if user_id is None or is_npc:
            continue
        failure = by_cq[int(cq_id)]
        message = MSG_FAILED.format(title=title, reason=quest_failure.reason_text(failure.get("fail_text"))
                                    or quest_failure.TEXT_ADMIN)
        if failure.get("reason") in quest_failure.PENALISING_REASONS:
            failed_at = quest_failure._as_datetime(failure.get("failed_at")) or crud._utcnow()
            block = quest_failure.retake_block(final, cooldown, failed_at, crud._utcnow())
            if block is not None and block[0] == quest_failure.PLAYER_STATUS_FAILED_FINAL:
                message = _append_sentence(message, MSG_FAILED_FINAL)
            elif block is not None:
                message = _append_sentence(message, MSG_FAILED_RETRY.format(when=quest_failure.format_msk(block[1])))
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
