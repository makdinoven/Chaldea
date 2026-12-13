"""FEAT-225 — riddle objectives («Ответить на загадку»): the player side.

* A ``riddle`` objective (``quest_objectives.objective_type = 'riddle'``) keeps its question, answers and limits in
  ``quest_objectives.params`` (validated by ``schemas._riddle_params``). The answers never leave the server for a
  player: the journal strips riddle params (``schemas.public_objective_params``) and shows ``riddle_state`` instead.
* Attempts live on the progress row (``attempts_used`` / ``last_attempt_at``, migration 071). A party run counts on
  ONE row — the run's lowest character-quest id (``quest_party.progress_mirror_rows`` order) — so two members can
  never both spend «the last» attempt; the counters are copied to the other rows for display.
* ``answer_riddle`` claims an attempt with one conditional UPDATE (attempt cap, author cooldown and the fixed
  ``RIDDLE_MIN_INTERVAL_SECONDS`` gap in its WHERE), compares the normalised answer
  (``schemas.normalize_riddle_answer``), completes the objective for every row of the run (+ stage advance) or —
  wrong, last attempt, ``fail_on_exhaust`` — fails the run with the reason ``condition``.
* Answers and guesses are NEVER logged (only ids and the verdict).

No commit outside ``answer_riddle``; notifications are sent by the caller after the commit.
"""

import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import quest_failure
import quest_party
import quest_stages
import schemas

logger = logging.getLogger(__name__)

MSG_RIDDLE_NOT_FOUND = "Загадка не найдена"
MSG_RIDDLE_SOLVED = "Загадка уже разгадана"
MSG_RIDDLE_EXHAUSTED = "Попытки закончились"
MSG_RIDDLE_TOO_SOON = "Следующая попытка — после {when}"
MSG_RIDDLE_CORRECT = "Верно!"
MSG_RIDDLE_WRONG = "Неверно"
MSG_RIDDLE_WRONG_EXHAUSTED = "Неверно. Попытки закончились"
RIDDLE_FAIL_TEXT = "Загадка не разгадана"
TIME_FORMAT = "%H:%M"


def _params(raw) -> dict:
    parsed = crud._parse_json(raw)
    return parsed if isinstance(parsed, dict) else {}


def _int_or_none(value) -> Optional[int]:
    try:
        return int(value) if value is not None and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def min_gap(params: dict) -> timedelta:
    """The wait after an attempt: the author cooldown, never less than ``RIDDLE_MIN_INTERVAL_SECONDS``."""
    cooldown = _int_or_none(params.get("cooldown_minutes")) or 0
    return timedelta(seconds=max(cooldown * 60, schemas.RIDDLE_MIN_INTERVAL_SECONDS))


def riddle_state(params, attempts_used, last_attempt_at, is_completed, now: datetime) -> dict:
    """D12: the RiddleStateRead dict of one objective row (params raw or parsed; times naive UTC)."""
    params = _params(params)
    used = int(attempts_used or 0)
    max_attempts = _int_or_none(params.get("max_attempts"))
    done = bool(is_completed)
    exhausted = not done and max_attempts is not None and used >= max_attempts
    retry_at = None
    last = crud._as_datetime(last_attempt_at)
    if not done and not exhausted and last is not None:
        moment = last + min_gap(params)
        if moment > now:
            retry_at = quest_failure.as_utc(moment)
    question = params.get("question")
    return {
        "question": question if isinstance(question, str) and question else None,
        "max_attempts": max_attempts,
        "attempts_used": used,
        "attempts_left": max(max_attempts - used, 0) if max_attempts is not None else None,
        "cooldown_minutes": _int_or_none(params.get("cooldown_minutes")),
        "retry_at": retry_at,
        "fail_on_exhaust": bool(params.get("fail_on_exhaust")),
        "exhausted": exhausted,
    }


def _when(moment: datetime, now: datetime) -> str:
    """«18:40 (МСК)» today (МСК), «14.12 18:40 (МСК)» on another day."""
    if (moment + quest_failure.MSK_OFFSET).date() == (now + quest_failure.MSK_OFFSET).date():
        return (moment + quest_failure.MSK_OFFSET).strftime(TIME_FORMAT) + quest_failure.MSK_SUFFIX
    return quest_failure.format_msk(moment)


async def active_riddles_for(session: AsyncSession, character_id: int, quest_id: int) -> List[dict]:
    """D4: the open (not solved) riddles of the character's ACTIVE, not overdue row of `quest_id` in its current
    stage — ActiveRiddleRead dicts. Empty when the character does not hold the quest."""
    now = crud._utcnow()
    rows = await crud._objective_rows(
        session,
        f"cq.character_id = :cid AND cq.quest_id = :qid AND cq.status = 'active' "
        f"AND qo.objective_type = :riddle AND {quest_stages.STAGE_SCOPE_SQL} AND {quest_stages.NOT_OVERDUE_SQL}",
        {"cid": int(character_id), "qid": int(quest_id), "riddle": schemas.QUEST_OBJECTIVE_RIDDLE,
         quest_stages.DEADLINE_NOW_PARAM: now})
    out = []
    for r in rows:
        if bool(r[4]):
            continue
        out.append({**riddle_state(r[10], r[11], r[12], r[4], now),
                    "character_quest_id": int(r[0]), "objective_id": int(r[1]), "description": r[5]})
    return out


async def _claim_row(session: AsyncSession, progress_id: int):
    return (await session.execute(
        text("SELECT attempts_used, last_attempt_at, is_completed FROM character_quest_progress WHERE id = :p"),
        {"p": int(progress_id)})).first()


async def answer_riddle(session: AsyncSession, character_id: int, cq_id: int, objective_id: int,
                        answer: str, failures_out: Optional[List[dict]] = None
                        ) -> Tuple[dict, List[dict], List[dict]]:
    """D9 / D10 / D11: one answer of the character to a riddle objective of his journal entry `cq_id`.

    Returns (RiddleAnswerResponse dict, transitions, failures) — committed; the caller notifies afterwards.
    404 ``MSG_RIDDLE_NOT_FOUND`` for every «not yours / not active / overdue / other stage / not a riddle»;
    409 solved / exhausted; 429 while the cooldown or the 5 s gap runs (no attempt spent).
    `failures_out` (optional) receives the committed failures as they happen — also when an error is raised
    after the party sync committed some."""
    failures: List[dict] = failures_out if failures_out is not None else []
    now = crud._utcnow().replace(microsecond=0)  # MySQL DATETIME(0) would round the fraction
    # §3.4.4: a participant who left the party drops out first (as update_quest_progress does)
    synced = await quest_party.sync_character_runs(session, character_id, now)
    if synced:
        await session.commit()
        failures.extend(synced)

    row = (await session.execute(
        text(f"""
            SELECT cqp.id, cqp.is_completed, qo.params, qo.description
            FROM character_quests cq
            JOIN quest_objectives qo ON qo.quest_id = cq.quest_id
            JOIN character_quest_progress cqp ON cqp.character_quest_id = cq.id AND cqp.objective_id = qo.id
            WHERE cq.id = :cq AND cq.character_id = :cid AND cq.status = 'active'
              AND qo.id = :oid AND qo.objective_type = :riddle
              AND {quest_stages.STAGE_SCOPE_SQL} AND {quest_stages.NOT_OVERDUE_SQL}
        """),
        {"cq": int(cq_id), "cid": int(character_id), "oid": int(objective_id),
         "riddle": schemas.QUEST_OBJECTIVE_RIDDLE, quest_stages.DEADLINE_NOW_PARAM: now})).first()
    if row is None:
        raise HTTPException(status_code=404, detail=MSG_RIDDLE_NOT_FOUND)
    progress_id, own_done, params = int(row[0]), bool(row[1]), _params(row[2])
    if own_done:
        raise HTTPException(status_code=409, detail=MSG_RIDDLE_SOLVED)

    # D9: the run's rows of this objective (solo -> itself); every member claims on the lowest one
    targets = await quest_party.progress_mirror_rows(session, progress_id, now)
    if progress_id not in {t[2] for t in targets}:
        raise HTTPException(status_code=404, detail=MSG_RIDDLE_NOT_FOUND)
    claim_id = int(targets[0][2])
    max_attempts = _int_or_none(params.get("max_attempts"))
    gap = min_gap(params)

    claim = await _claim_row(session, claim_id)
    if claim is None or bool(claim[2]):
        raise HTTPException(status_code=409, detail=MSG_RIDDLE_SOLVED)
    if max_attempts is not None and int(claim[0] or 0) >= max_attempts:
        raise HTTPException(status_code=409, detail=MSG_RIDDLE_EXHAUSTED)

    cap_sql = "AND attempts_used < :max " if max_attempts is not None else ""
    claim_params = {"now": now, "cutoff": now - gap, "pid": claim_id}
    if max_attempts is not None:
        claim_params["max"] = max_attempts
    claimed = await session.execute(
        text("UPDATE character_quest_progress SET attempts_used = attempts_used + 1, last_attempt_at = :now "
             "WHERE id = :pid AND is_completed = 0 " + cap_sql +
             "AND (last_attempt_at IS NULL OR last_attempt_at <= :cutoff)"),
        claim_params)
    if not claimed.rowcount:
        claim = await _claim_row(session, claim_id)
        await session.rollback()
        if claim is None or bool(claim[2]):
            raise HTTPException(status_code=409, detail=MSG_RIDDLE_SOLVED)
        if max_attempts is not None and int(claim[0] or 0) >= max_attempts:
            raise HTTPException(status_code=409, detail=MSG_RIDDLE_EXHAUSTED)
        last = crud._as_datetime(claim[1]) or now
        raise HTTPException(status_code=429, detail=MSG_RIDDLE_TOO_SOON.format(when=_when(last + gap, now)))

    used = int((await _claim_row(session, claim_id))[0] or 0)
    others = [int(t[2]) for t in targets if int(t[2]) != claim_id]
    if others:  # display consistency: every member sees the shared counter
        placeholders, in_params = crud._in_params("rp", others)
        await session.execute(
            text(f"UPDATE character_quest_progress SET attempts_used = :u, last_attempt_at = :now "
                 f"WHERE id IN ({placeholders})"), {"u": used, "now": now, **in_params})

    answers = params.get("answers") if isinstance(params.get("answers"), list) else []
    expected = {schemas.normalize_riddle_answer(a) for a in answers if isinstance(a, str)}
    expected.discard("")
    guess = schemas.normalize_riddle_answer(answer)
    correct = bool(guess) and guess in expected
    attempts_left = max(max_attempts - used, 0) if max_attempts is not None else None
    transitions: List[dict] = []
    quest_failed = False

    if correct:
        opened = []
        for t_cq, t_char, t_pid, _t_count, t_done in targets:
            if t_done:
                continue
            result = await session.execute(crud.SQL_ADVANCE_PROGRESS, {"inc": 1, "target": 1, "pid": t_pid})
            if result.rowcount:
                opened.append({"character_quest_id": t_cq, "just_completed": True})
                transitions.append(await crud._progress_transition(session, t_pid, t_cq, t_char))
        if opened:  # FEAT-220 §3.2.1: the stage advance in the same transaction
            transitions.extend(await crud._advance_stages_of(session, opened))
        detail, retry_at = MSG_RIDDLE_CORRECT, None
    else:
        exhausted = max_attempts is not None and used >= max_attempts
        retry_at = None if exhausted else quest_failure.as_utc(now + gap)
        if exhausted and params.get("fail_on_exhaust"):
            run = await quest_party.run_rows(session, cq_id)
            fail_text = quest_failure.TEXT_CONDITION_PREFIX + RIDDLE_FAIL_TEXT
            failed = await quest_failure.fail_rows(
                session, set(run) | {int(cq_id)}, quest_failure.REASON_CONDITION, fail_text, now)
            failures.extend(failed)
            quest_failed = any(int(f["character_quest_id"]) == int(cq_id) for f in failed)
            detail = quest_failure.MSG_FAILED.format(reason=RIDDLE_FAIL_TEXT) if quest_failed \
                else MSG_RIDDLE_WRONG_EXHAUSTED
        elif exhausted:
            detail = MSG_RIDDLE_WRONG_EXHAUSTED
        else:
            detail = MSG_RIDDLE_WRONG
    await session.commit()
    # never the answer / the guess — ids and the verdict only
    logger.info("Riddle answer: character %s, cq %s, objective %s, correct=%s, attempts=%s, failed=%s",
                character_id, cq_id, objective_id, correct, used, quest_failed)
    return ({"correct": correct, "detail": detail, "attempts_used": used, "attempts_left": attempts_left,
             "retry_at": retry_at, "quest_failed": quest_failed}, transitions, failures)
