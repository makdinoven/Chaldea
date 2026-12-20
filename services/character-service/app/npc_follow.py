"""FEAT-253: «Сопроводить жителя» — an NPC follows a player (locations-service ``quest_escorts`` owns the escort).

* ``characters.npc_follow_character_id`` on the NPC row = the player it follows. This module is the only writer.
* Follow-on-move: a ``before_commit`` listener reads the arrivals :mod:`location_events` recorded for the session
  (ORM moves and raw-SQL ``note_arrivals`` — walks, teleports, ships, caravans) and moves the followers of every
  player whose location really changed, in the same transaction, by a raw ``UPDATE`` on NPC rows: no ORM listener,
  so no movement-feed row and no quest event for the NPC. A jail move (tag ``jail``) or a jailed player is never
  followed — the escort sweep in locations-service ends that escort and sends the NPC home.
  The hook never breaks a move: every error is logged and swallowed.
* ``start`` / ``stop`` — the internal endpoints locations-service calls (``/characters/internal/npc-escort/*``).
* ``clear_pointer`` — an admin move / status change, a fate (FEAT-252) or a battle death ends the follow; the
  locations-service sweep then closes the escort without moving the NPC back.
"""
import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from sqlalchemy import event, text
from sqlalchemy.orm import Session

import activity_lock
import law_core
import location_events
import models
import npc_fate

logger = logging.getLogger("character-service.npc_follow")

MOB_ROLE = "mob"


class EscortError(Exception):
    """A refused start / stop: ``status_code`` 404 / 409 / 422 and a Russian ``detail``."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


# =====================================================================================================================
# follow-on-move
# =====================================================================================================================

def _in_params(prefix: str, ids: Iterable[int]):
    ids = [int(i) for i in ids]
    names = [f"{prefix}{n}" for n in range(len(ids))]
    return ", ".join(f":{n}" for n in names), dict(zip(names, ids))


def _as_dt(value) -> Optional[datetime]:
    return activity_lock._as_naive_utc(value)


def follow_moves(session: Session) -> int:
    """Move the followers of the players that moved in this session. Returns the number of NPC rows moved."""
    pending: Dict[int, tuple] = session.info.get(location_events.SESSION_KEY) or {}
    if not pending:
        return 0
    tags = session.info.get(location_events.MOVES_TAG_KEY) or {}
    movers: Dict[int, int] = {}
    for cid, (old, new) in pending.items():
        if new is None or new == old:
            continue
        if ((tags.get(cid) or {}).get("kind") or "") == location_events.KIND_JAIL:
            continue
        movers[int(cid)] = int(new)
    if not movers:
        return 0
    ph, params = _in_params("p", movers)
    followers = session.execute(text(
        f"SELECT id, npc_follow_character_id FROM characters WHERE npc_follow_character_id IN ({ph}) "
        f"AND is_npc = 1"), params).fetchall()
    if not followers:
        return 0
    leaders = sorted({int(r[1]) for r in followers})
    ph, params = _in_params("l", leaders)
    now = datetime.utcnow()
    jailed = set()
    for row in session.execute(text(f"SELECT id, jailed_until FROM characters WHERE id IN ({ph})"), params):
        until = _as_dt(row[1])
        if until is not None and until > now:
            jailed.add(int(row[0]))
    moved = 0
    for leader in leaders:
        if leader in jailed:
            continue
        moved += session.execute(text(
            "UPDATE characters SET current_location_id = :loc, house_room_id = NULL "
            "WHERE is_npc = 1 AND npc_status = 'alive' AND npc_follow_character_id = :p"),
            {"loc": movers[leader], "p": leader}).rowcount or 0
    if moved:
        logger.info("FEAT-253: %s escorted NPC(s) followed their leaders", moved)
    return moved


@event.listens_for(Session, "before_commit")
def _before_commit(session):
    try:
        if session.in_nested_transaction():
            return
        if not session.info.get(location_events.SESSION_KEY):
            return
        follow_moves(session)
    except Exception:  # a move never fails because of a follower
        logger.exception("npc_follow: failed to move followers")


# =====================================================================================================================
# start / stop / clear
# =====================================================================================================================

def _lock(db: Session, model_id: int, *, npc: bool) -> Optional[models.Character]:
    q = db.query(models.Character).filter(models.Character.id == model_id,
                                          models.Character.is_npc == (True if npc else False))  # noqa: E712
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        q = q.with_for_update()
    return q.first()


def start(db: Session, npc_id: int, character_id: int) -> dict:
    """Bind the NPC to the player (caller commits). Idempotent for the same player. Raises ``EscortError``."""
    npc = _lock(db, npc_id, npc=True)
    if npc is None or (npc.npc_role or "") == MOB_ROLE:
        raise EscortError(404, "Житель не найден")
    if npc.npc_status == "dead":
        raise EscortError(409, "Житель погиб")
    if (npc.npc_role or "") == law_core.GUARD_ROLE:
        raise EscortError(409, "Стражника сопровождать нельзя")
    current = npc.npc_follow_character_id
    if current is not None and int(current) != int(character_id):
        raise EscortError(409, "Житель уже в пути с другим")
    player = db.query(models.Character).filter(models.Character.id == character_id).first()
    if player is None or player.is_npc:
        raise EscortError(404, "Персонаж не найден")
    if current is not None:
        return {"npc_id": npc.id, "npc_name": npc.name, "home_location_id": npc.current_location_id,
                "already": True}
    message = activity_lock.lock_message(activity_lock.lock_for_character(player))
    if message:
        raise EscortError(409, message)
    if npc.current_location_id is None or player.current_location_id is None \
            or int(npc.current_location_id) != int(player.current_location_id):
        raise EscortError(409, "Житель в другой локации")
    if npc_fate.in_active_battle(db, npc.id):
        raise EscortError(409, "Житель сейчас в бою")
    npc.npc_follow_character_id = int(character_id)
    return {"npc_id": npc.id, "npc_name": npc.name, "home_location_id": npc.current_location_id,
            "already": False}


def stop(db: Session, npc_id: int, character_id: int, return_location_id: Optional[int]) -> dict:
    """Unbind the NPC from the player and optionally send it home (caller commits). Idempotent: a pointer that
    is not this player's is left alone (``stopped`` false, no move). 409 while the NPC fights (the caller retries)."""
    npc = _lock(db, npc_id, npc=True)
    if npc is None:
        return {"stopped": False, "returned": False, "reason": "not_found"}
    if npc.npc_follow_character_id is None or int(npc.npc_follow_character_id) != int(character_id):
        return {"stopped": False, "returned": False, "reason": "not_following"}
    returned = False
    if return_location_id and npc.npc_status == "alive" \
            and (npc.current_location_id or 0) != int(return_location_id):
        if npc_fate.in_active_battle(db, npc.id):
            raise EscortError(409, "Житель сейчас в бою")
        if npc_fate._location_exists(db, int(return_location_id)):
            npc.current_location_id = int(return_location_id)  # NPC: the FEAT-250 hook skips it
            npc.house_room_id = None
            returned = True
        else:
            logger.warning("FEAT-253: home location %s of NPC %s is gone; the NPC stays", return_location_id, npc.id)
    npc.npc_follow_character_id = None
    return {"stopped": True, "returned": returned, "reason": None}


def clear_pointer(npc: models.Character) -> bool:
    """Drop the follow pointer on an NPC row held in the session (admin move / status, fate, battle death)."""
    if getattr(npc, "npc_follow_character_id", None) is None:
        return False
    npc.npc_follow_character_id = None
    return True


def escorted_by(db: Session, npc_ids: List[int]) -> Dict[int, dict]:
    """``{npc_id: {"id": player_id, "name": player_name}}`` for the listed NPCs that follow someone."""
    if not npc_ids:
        return {}
    ph, params = _in_params("n", npc_ids)
    rows = db.execute(text(
        f"SELECT n.id, p.id, p.name FROM characters n JOIN characters p ON p.id = n.npc_follow_character_id "
        f"WHERE n.id IN ({ph}) AND n.npc_follow_character_id IS NOT NULL"), params).fetchall()
    return {int(r[0]): {"id": int(r[1]), "name": r[2]} for r in rows}
