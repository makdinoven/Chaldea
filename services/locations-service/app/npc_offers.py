"""FEAT-257 §3.8 — a resident who answers by AI offers ONE quest at a time.

``offer_state`` is the only source of the rule: the quest window, the buttons, ``POST /quests/{id}/accept`` and the
dialogue action ``give_quest`` all read it. Mode ``open`` = the whole list, as before (no AI, switched off, the last
answer failed or could not be matched to a quest); ``single`` = only the quest named by the newest answer that offered
one. Nothing is stored here: the state is computed from ``npc_ai_replies`` and the dialogue gates, so every failure
opens the list by itself and a restart cannot leave a character without quests.
"""

from datetime import timedelta
from typing import Dict, List, Optional

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import npc_ai_state
from schemas import TalkOffer

MODE_OPEN = "open"
MODE_SINGLE = "single"
REASON_OFFER_UNTAGGED = "offer_untagged"        # published, but which quest it offers is not known
# a badly addressed or deleted post says nothing about the NPC's offer
IGNORED_REASONS = ("npc_elsewhere", "npc_unavailable", "post_gone")
ANSWER_WAIT = timedelta(minutes=5)              # an answer takes up to ~2 minutes; later = it was lost

HINT_ASK = "Спросите о работе в посте: цель обращения — «Запрос на задания»"
HINT_NOTHING = "Сейчас у жителя нет для вас дел"
MSG_OTHER_OFFER = "{npc} предлагает вам другое дело. Спросите о нужной работе в новом посте"
MSG_ASK_FIRST = "Сначала спросите жителя о работе в посте"

SQL_NPC = text(
    "SELECT name, npc_ai_enabled, current_location_id FROM characters WHERE id = :npc AND is_npc = 1")
SQL_NEWEST_ANY = text(
    "SELECT source_post_id FROM npc_ai_replies WHERE character_id = :cid AND npc_id = :npc ORDER BY id DESC LIMIT 1")
SQL_NEWEST = text(
    "SELECT status, reason, created_at < :stale FROM npc_ai_replies WHERE character_id = :cid AND npc_id = :npc "
    "AND (reason IS NULL OR reason NOT IN :ignored) ORDER BY id DESC LIMIT 1"
).bindparams(bindparam("ignored", expanding=True))
SQL_UNANSWERED_GATE = text(
    "SELECT 1 FROM action_gates WHERE character_id = :cid AND action_type = 'npc_dialogue' AND target_ref = :npc "
    "AND post_id > :post AND created_at < :stale LIMIT 1")
SQL_OFFERS = text(
    "SELECT offered_quest_id, MAX(id) FROM npc_ai_replies WHERE character_id = :cid AND npc_id = :npc "
    "AND status = 'done' AND offered_quest_id IS NOT NULL GROUP BY offered_quest_id")


async def offer_history(session: AsyncSession, npc_id: int, character_id: int) -> Dict[int, int]:
    """{quest_id: id of the newest answer that offered it} — what this NPC has ever offered this character."""
    rows = (await session.execute(SQL_OFFERS, {"cid": int(character_id), "npc": int(npc_id)})).fetchall()
    return {int(r[0]): int(r[1]) for r in rows}


def current_offer(history: Dict[int, int]) -> Optional[int]:
    return max(history, key=history.get) if history else None


def _takeable(card: dict) -> bool:
    return card.get("player_status") == "available" and not card.get("locked_reason")


async def _is_open(session: AsyncSession, npc_id: int, character_id: int) -> Optional[bool]:
    """True = the whole list; None = single, an answer is being written; False = single."""
    stale = crud._utcnow() - ANSWER_WAIT
    pair = {"cid": int(character_id), "npc": int(npc_id)}
    last_post = (await session.execute(SQL_NEWEST_ANY, pair)).scalar()
    # a post to this NPC never got even a row (a restart, the feature was off): do not keep the player waiting
    if (await session.execute(
            SQL_UNANSWERED_GATE, {**pair, "post": int(last_post or 0), "stale": stale})).first() is not None:
        return True
    row = (await session.execute(SQL_NEWEST, {**pair, "ignored": list(IGNORED_REASONS), "stale": stale})).first()
    if row is None:
        return False
    status, reason, is_stale = row
    if status == "pending":
        return True if is_stale else None
    return status != "done" or reason == REASON_OFFER_UNTAGGED


async def offer_state(session: AsyncSession, npc_id: int, character_id: int,
                      cards: Optional[List[dict]] = None) -> TalkOffer:
    """Which quests of the NPC the character may take now. ``cards`` = ``crud.get_available_quests_for_npc`` when the
    caller has them already. Read only."""
    if not await npc_ai_state.feature_available(session):
        return TalkOffer()
    npc = (await session.execute(SQL_NPC, {"npc": int(npc_id)})).first()
    if npc is None or not npc[1] or npc[2] is None:
        return TalkOffer()
    opened = await _is_open(session, npc_id, character_id)
    if opened:
        return TalkOffer()
    if cards is None:
        cards = await crud.get_available_quests_for_npc(session, npc_id, character_id)
    takeable = {int(c["id"]): c.get("title") for c in cards if _takeable(c)}
    quest_id = current_offer(await offer_history(session, npc_id, character_id))
    pending = opened is None
    if quest_id in takeable:
        return TalkOffer(mode=MODE_SINGLE, quest_id=quest_id, quest_title=takeable[quest_id], pending=pending)
    return TalkOffer(mode=MODE_SINGLE, pending=pending, hint=HINT_ASK if takeable else HINT_NOTHING)


def filter_cards(cards: List[dict], offer: TalkOffer) -> List[dict]:
    """The quest window: everything in mode ``open``, else the taken quests and the offered one."""
    if offer.mode != MODE_SINGLE:
        return cards
    return [c for c in cards if c.get("player_status") == "active" or int(c["id"]) == offer.quest_id]


async def require_offered(session: AsyncSession, npc_id: int, character_id: int, quest_id: int) -> None:
    """409 when the NPC has not offered this very quest. A quest already taken passes: the accept has its own
    answer for it. For a party quest the caller is the leader — his offer counts."""
    if not await npc_ai_state.feature_available(session):
        return
    cards = await crud.get_available_quests_for_npc(session, npc_id, character_id)
    offer = await offer_state(session, npc_id, character_id, cards)
    if offer.mode != MODE_SINGLE or offer.quest_id == int(quest_id):
        return
    if any(int(c["id"]) == int(quest_id) and c.get("player_status") == "active" for c in cards):
        return
    if offer.quest_id is None:
        raise HTTPException(status_code=409, detail=MSG_ASK_FIRST)
    name = (await session.execute(SQL_NPC, {"npc": int(npc_id)})).first()[0]
    raise HTTPException(status_code=409, detail=MSG_OTHER_OFFER.format(npc=name or crud.DIALOGUE_NPC_FALLBACK_NAME))
