"""FEAT-259 — handing the items of a `deliver` objective to an NPC by a post («Передать: <предмет> — <имя>»).

* ``options_here`` — the composer's chips: open `deliver` objectives whose recipient stands at this location.
* ``check_for_post`` — every check of the selected chips before the post spends anything.
* ``owed_to`` — what the character still has to hand to an NPC (the AI answer).
* ``HandOver`` — one result, for the create response and for the AI answer.

The hand-over itself is ``main._hand_over_to_npc``, the same code as the button of the dialogue window. NPC, item and
quantity always come from the database, never from the client.
"""

import logging
from dataclasses import asdict, dataclass
from typing import Dict, Iterable, List, Optional

from fastapi import HTTPException
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

import crud
import quest_choices
import reputation_read

logger = logging.getLogger(__name__)

TAKE_TIMEOUT_S = 5.0          # the author waits for the answer of the publish request

RECEIVED, ALREADY, FAILED = "received", "already", "failed"

MSG_CHANGED = "Передать предмет сейчас нельзя: задание изменилось или жителя здесь нет"
MSG_SHORT = "Не хватает {n}: в сумке {held} из {required}"
MSG_SAME_QUEST_DECISION = ("В этом посте вы принимаете решение по заданию «{title}» — передать предмет по нему не "
                           "получится. Снимите одну из фишек")
MSG_UNCONFIRMED = ("Не удалось подтвердить передачу. Предмет можно отдать в разговоре с жителем или новым постом — "
                   "дважды его не заберут")
MSG_FAILED = "Передача не удалась. Предмет можно отдать в разговоре с жителем или новым постом"

SQL_OWN_ROWS = text(
    "SELECT cqp.id, cqp.is_completed FROM character_quest_progress cqp "
    "JOIN character_quests cq ON cq.id = cqp.character_quest_id "
    "JOIN quest_objectives qo ON qo.id = cqp.objective_id "
    "WHERE cq.character_id = :cid AND qo.objective_type = 'deliver' AND cqp.id IN :ids"
).bindparams(bindparam("ids", expanding=True))


@dataclass(frozen=True)
class HandOver:
    progress_id: int
    npc_id: int
    npc_name: str
    quest_id: int
    quest_title: str
    item_name: str
    quantity: int
    status: str
    message: str

    def as_dict(self) -> dict:
        return asdict(self)


def item_label(row: dict) -> str:
    return row.get("item_name") or f"предмет #{row['item_id']}"


def result(row: dict, status: str, message: str) -> HandOver:
    return HandOver(progress_id=row["progress_id"], npc_id=row["npc_id"], npc_name=row.get("npc_name") or "",
                    quest_id=row["quest_id"], quest_title=row.get("quest_title") or "", item_name=item_label(row),
                    quantity=row["required"], status=status, message=message)


async def options_here(session: AsyncSession, character_id: int, location_id: int) -> List[dict]:
    """The chips of a post at this location (`PostDeliveryOption`). Read only."""
    rows = await crud.get_deliveries_at(session, character_id, location_id)
    refusals: Dict[int, Optional[str]] = {}
    for row in rows:
        npc_id = row["npc_id"]
        if npc_id not in refusals:
            refusals[npc_id] = await reputation_read.npc_gate_failure(session, character_id, npc_id)
        reason = refusals[npc_id]
        if not reason and row["held"] < row["required"]:
            reason = MSG_SHORT.format(n=row["required"] - row["held"], held=row["held"], required=row["required"])
        row["disabled_reason"] = reason or None
    return rows


async def check_for_post(session: AsyncSession, character_id: int, location_id: int, progress_ids: Iterable[int],
                         addressed_npc_ids: Iterable[int], decided_quest_id: Optional[int] = None) -> tuple:
    """(rows to hand over in request order, shortages). HTTPException of the first refusal; shortages are returned
    ({item_id, held, required}), the caller has the wording of the item take. ``decided_quest_id`` = the quest this
    very post makes a decision in."""
    ids = list(dict.fromkeys(int(i) for i in progress_ids))
    if not ids:
        return [], []
    done = {int(r[0]): bool(r[1]) for r in (await session.execute(
        SQL_OWN_ROWS, {"cid": int(character_id), "ids": ids})).fetchall()}
    if any(done.get(i) for i in ids):
        raise HTTPException(status_code=409, detail=crud.MSG_DELIVERY_DONE)
    here = {r["progress_id"]: r for r in await crud.get_deliveries_at(session, character_id, location_id)}
    if any(i not in here for i in ids):
        raise HTTPException(status_code=409, detail=MSG_CHANGED)
    rows = [here[i] for i in ids]
    addressed = {int(n) for n in addressed_npc_ids}
    if any(r["npc_id"] not in addressed for r in rows):
        raise HTTPException(status_code=403, detail=quest_choices.MSG_ADDRESS_NPC)
    for npc_id in dict.fromkeys(r["npc_id"] for r in rows):
        await reputation_read.require_npc_tier(session, character_id, npc_id)
    for r in rows:
        if decided_quest_id is not None and r["quest_id"] == int(decided_quest_id):
            raise HTTPException(status_code=409, detail=MSG_SAME_QUEST_DECISION.format(title=r["quest_title"] or ""))
    needed: Dict[int, dict] = {}
    for r in rows:
        if r["resume"]:
            continue  # the items may have left the bag already: the same key replays the take
        entry = needed.setdefault(r["item_id"], {"item_id": r["item_id"], "held": r["held"], "required": 0})
        entry["required"] += r["required"]
    return rows, [e for e in needed.values() if e["held"] < e["required"]]


async def owed_to(session: AsyncSession, character_id: int, npc_id: int) -> List[dict]:
    """The open `deliver` objectives this NPC waits for. Never raises (a failure → [])."""
    try:
        return await crud.get_npc_deliveries(session, character_id, npc_id)
    except Exception as exc:
        logger.warning("owed deliveries of character %s to npc %s not read: %s", character_id, npc_id,
                       type(exc).__name__)
        return []
