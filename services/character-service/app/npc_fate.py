"""FEAT-252: «судьба жителя» — what a quest ending does to an NPC, applied by locations-service.

* ``apply_role_change`` — the role side effects shared by the admin NPC form and the fate (teleport-link purge,
  a guard leaving the guard role goes back to a fixed post).
* ``in_active_battle`` — the NPC is a participant of a pending / in-progress battle (a fate waits for it).
* ``apply_fate`` — one transaction, the NPC row locked: death «за кадром» (no killers: no reputation, no crime,
  no witness roll — a guard dies too), move / hide (ORM assignment: the FEAT-250 movement hook skips NPCs), role,
  biography line. Idempotent by value: a retry after a lost response changes nothing more.
"""
import logging
from typing import Optional

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import crud
import law_core
import models
import patrol_crud

logger = logging.getLogger(__name__)

BIO_SEPARATOR = "\n\n"


class FateError(Exception):
    """A refused fate: ``status_code`` 404 / 409 / 422 and a Russian ``detail``."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def apply_role_change(db: Session, npc: models.Character, old_role: Optional[str]) -> None:
    """Side effects of an NPC role change (``npc.npc_role`` already holds the new value). Caller's transaction."""
    new_role = npc.npc_role
    if old_role == "teleport_master" and new_role != "teleport_master":
        crud.purge_teleport_links_for_npc(db, npc.id)  # FEAT-123
    if old_role == law_core.GUARD_ROLE and new_role != law_core.GUARD_ROLE:
        patrol_crud.disable_patrol(db, npc.id)  # FEAT-204: back to a fixed post, the points are kept


def _probe(db: Session, sql: str, params: dict) -> bool:
    """A read of a table that may be absent (another service's / a SQLite fixture): absent -> False."""
    try:
        with db.begin_nested():
            return db.execute(text(sql), params).first() is not None
    except DBAPIError:
        return False


def in_active_battle(db: Session, character_id: int) -> bool:
    return _probe(db, "SELECT 1 FROM battles b JOIN battle_participants bp ON b.id = bp.battle_id "
                      "WHERE bp.character_id = :c AND b.status IN ('pending', 'in_progress') "
                      "AND bp.dropped_out_at IS NULL LIMIT 1", {"c": int(character_id)})


def _location_exists(db: Session, location_id: int) -> bool:
    try:
        with db.begin_nested():
            return db.execute(text("SELECT 1 FROM Locations WHERE id = :l"),
                              {"l": int(location_id)}).first() is not None
    except DBAPIError:
        return True  # a fixture without the locations table: nothing to check against


def _lock_npc(db: Session, npc_id: int) -> Optional[models.Character]:
    q = db.query(models.Character).filter(models.Character.id == npc_id, models.Character.is_npc == True)  # noqa: E712
    if db.bind is not None and db.bind.dialect.name != "sqlite":
        q = q.with_for_update()
    npc = q.first()
    if npc is None or (npc.npc_role or "") == "mob":
        return None
    return npc


def _state(npc: models.Character) -> dict:
    return {
        "npc_status": npc.npc_status,
        "location_id": int(npc.current_location_id) if npc.current_location_id else None,
        "npc_role": npc.npc_role,
    }


def apply_fate(db: Session, req) -> dict:
    """Apply one fate (``schemas.NpcFateApplyRequest``) in the caller's session; commits. Raises ``FateError``."""
    npc = _lock_npc(db, req.npc_id)
    if npc is None:
        raise FateError(404, "НПС не найден")
    if (req.die or req.move_location_id or req.hide) and in_active_battle(db, npc.id):
        raise FateError(409, "Житель сейчас в бою")
    if req.move_location_id and not _location_exists(db, req.move_location_id):
        raise FateError(422, "Локация не найдена")

    before = _state(npc)
    before["bio_len"] = len(npc.biography or "")
    changed = []

    if req.die and npc.npc_status != "dead":
        # «за кадром»: a plain alive -> dead transition, no killers (no reputation / crime / witness roll);
        # a guard dies too (lore, not a fight) and stops patrolling
        npc.npc_status = "dead"
        changed.append("status")
        if (npc.npc_role or "") == law_core.GUARD_ROLE:
            patrol_crud.disable_patrol(db, npc.id)

    if req.move_location_id and (npc.current_location_id or 0) != req.move_location_id:
        npc.current_location_id = req.move_location_id
        npc.house_room_id = None
        changed.append("location")
    elif req.hide and npc.current_location_id is not None:
        npc.current_location_id = None
        npc.house_room_id = None
        changed.append("location")

    # FEAT-253: a fate that kills, moves or hides the NPC ends a quest escort (the escort sweep closes it,
    # the NPC is not sent back home)
    if (req.die or req.move_location_id or req.hide) and getattr(npc, "npc_follow_character_id", None):
        npc.npc_follow_character_id = None
        changed.append("escort")

    if req.set_role is not None:
        new_role = req.set_role or None
        if npc.npc_role != new_role:
            old_role = npc.npc_role
            npc.npc_role = new_role
            apply_role_change(db, npc, old_role)
            changed.append("role")

    if req.bio_append:
        bio = (npc.biography or "").rstrip()
        if not bio.endswith(req.bio_append):
            npc.biography = (bio + BIO_SEPARATOR + req.bio_append) if bio else req.bio_append
            changed.append("biography")

    db.commit()
    db.refresh(npc)
    logger.info("FEAT-252: fate %s applied to NPC %s, changed=%s", req.op_key, npc.id, changed)
    return {"ok": True, "npc_id": npc.id, "changed": changed, "before": before, "after": _state(npc)}
