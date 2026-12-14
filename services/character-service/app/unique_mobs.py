"""FEAT-227 — unique mobs (features/FEAT-227 §3.5).

A template with ``is_unique = 1`` is one creature:

* outside dungeons (``spawn_type != 'dungeon'``) only ONE living copy may exist at a time (owner decision 1);
* its death is recorded in ``unique_mob_deaths`` (at most one open — not reset — row per template) and it never
  comes back (no standalone respawn, no pack respawn, no chance spawn, no manual / dialogue spawn) until an admin
  resets the death;
* ``'dungeon'`` spawns (dungeons, caravan / sea raids, sea monsters) ignore the flag entirely.

Race safety: every check that decides «may this unique template be spawned / is this a new death» first takes a
row lock on the ``mob_templates`` row and then uses LOCKING reads (InnoDB REPEATABLE READ would otherwise answer a
plain SELECT from a snapshot taken before the lock was granted). The UNIQUE(mob_template_id, open_slot) key is the
last backstop for deaths.

Plain module (no crud import): crud / main import it.
"""

import logging
from datetime import datetime
from typing import Dict, Iterable, List, Optional

from sqlalchemy import or_, text as sa_text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import models

logger = logging.getLogger("character-service.unique_mobs")

DUNGEON_SPAWN_TYPE = "dungeon"
LIVING_STATUSES = ("alive", "in_battle")
KILLER_IDS_MAX = 200

REASON_DEAD = "dead"
REASON_ALIVE = "alive"

STATUS_ALIVE = "alive"
STATUS_DEAD = "dead"
STATUS_ABSENT = "absent"
LIST_FILTERS = ("alive", "dead", "all")

# Admin-facing refusals (admin spawn, pack placement)
MSG_ADMIN_DEAD = "Уникальный моб «{name}» убит — сбросьте его в разделе «Мир», чтобы вернуть"
MSG_ADMIN_ALIVE = "Уникальный моб «{name}» уже есть в мире"
# Player-facing refusals (NPC dialogue «вызвать на бой» — locations-service shows the detail to the player)
MSG_PLAYER_DEAD = "Противник «{name}» уже повержен"
MSG_PLAYER_ALIVE = "Противник «{name}» сейчас в другом месте"

MSG_TEMPLATE_NOT_FOUND = "Шаблон моба не найден"
MSG_NOT_UNIQUE = "Моб не уникальный"
MSG_MOB_ALIVE = "Моб жив"


class UniqueMobBlocked(Exception):
    """A unique template may not be spawned now: ``reason`` is REASON_DEAD or REASON_ALIVE."""

    def __init__(self, template_name: str, reason: str):
        self.template_name = template_name or "Моб"
        self.reason = reason
        super().__init__(self.admin_message)

    @property
    def admin_message(self) -> str:
        msg = MSG_ADMIN_DEAD if self.reason == REASON_DEAD else MSG_ADMIN_ALIVE
        return msg.format(name=self.template_name)

    @property
    def player_message(self) -> str:
        msg = MSG_PLAYER_DEAD if self.reason == REASON_DEAD else MSG_PLAYER_ALIVE
        return msg.format(name=self.template_name)


class UniqueMobError(Exception):
    """Admin reset refusal: ``status_code`` 404 / 409 with a Russian ``message``."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def normalize_killer_ids(ids: Optional[Iterable]) -> Optional[List[int]]:
    """Dedupe, keep ints, cap at KILLER_IDS_MAX. None / empty -> None."""
    if not ids:
        return None
    out = []
    for raw in ids:
        try:
            cid = int(raw)
        except (TypeError, ValueError):
            continue
        if cid not in out:
            out.append(cid)
        if len(out) >= KILLER_IDS_MAX:
            break
    return out or None


# ---------------------------------------------------------------------------
# Reads
# ---------------------------------------------------------------------------

def _lock_template(db: Session, template_id: int):
    return db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).with_for_update().first()


def _open_death(db: Session, template_id: int, lock: bool = False):
    q = db.query(models.UniqueMobDeath).filter(
        models.UniqueMobDeath.mob_template_id == template_id,
        models.UniqueMobDeath.reset_at.is_(None),
    )
    if lock:
        q = q.with_for_update()
    return q.order_by(models.UniqueMobDeath.id.desc()).first()


def _living_copy(db: Session, template_id: int, lock: bool = False, exclude_active_mob_id: Optional[int] = None):
    q = db.query(models.ActiveMob).filter(
        models.ActiveMob.mob_template_id == template_id,
        models.ActiveMob.spawn_type != DUNGEON_SPAWN_TYPE,
        models.ActiveMob.status.in_(LIVING_STATUSES),
    )
    if exclude_active_mob_id is not None:
        q = q.filter(models.ActiveMob.id != exclude_active_mob_id)
    if lock:
        q = q.with_for_update()
    return q.order_by(models.ActiveMob.id.asc()).first()


def unique_template_ids(db: Session, template_ids: Iterable[int]) -> set:
    ids = {int(t) for t in template_ids if t is not None}
    if not ids:
        return set()
    rows = db.query(models.MobTemplate.id).filter(
        models.MobTemplate.id.in_(ids), models.MobTemplate.is_unique.is_(True),
    ).all()
    return {int(r[0]) for r in rows}


def blocked_templates(db: Session, template_ids: Iterable[int]) -> Dict[int, str]:
    """{template_id: REASON_DEAD | REASON_ALIVE} for the UNIQUE templates among ``template_ids`` that may not be
    spawned right now (non-locking pre-filter; the spawn itself re-checks under the lock)."""
    uniq = unique_template_ids(db, template_ids)
    if not uniq:
        return {}
    out: Dict[int, str] = {}
    dead_rows = db.query(models.UniqueMobDeath.mob_template_id).filter(
        models.UniqueMobDeath.mob_template_id.in_(uniq), models.UniqueMobDeath.reset_at.is_(None),
    ).all()
    for (tid,) in dead_rows:
        out[int(tid)] = REASON_DEAD
    rest = uniq - set(out)
    if rest:
        alive_rows = db.query(models.ActiveMob.mob_template_id).filter(
            models.ActiveMob.mob_template_id.in_(rest),
            models.ActiveMob.spawn_type != DUNGEON_SPAWN_TYPE,
            models.ActiveMob.status.in_(LIVING_STATUSES),
        ).all()
        for (tid,) in alive_rows:
            out[int(tid)] = REASON_ALIVE
    return out


def check_can_spawn(db: Session, template_id: int, spawn_type: str) -> None:
    """Raise UniqueMobBlocked when a non-dungeon spawn of a unique template is refused. Takes the template row lock
    (held until the caller's commit — ``crud.spawn_mob_from_template`` commits right after creating the mob), so two
    concurrent spawns of the same unique template serialise and the second one sees the first copy."""
    if spawn_type == DUNGEON_SPAWN_TYPE:
        return
    template = _lock_template(db, template_id)
    if template is None or not template.is_unique:
        return
    if _open_death(db, template.id, lock=True) is not None:
        raise UniqueMobBlocked(template.name, REASON_DEAD)
    if _living_copy(db, template.id, lock=True) is not None:
        raise UniqueMobBlocked(template.name, REASON_ALIVE)


def never_respawns(template, spawn_type: str) -> bool:
    """A unique template's non-dungeon mob never gets a respawn timer."""
    return bool(template is not None and template.is_unique and spawn_type != DUNGEON_SPAWN_TYPE)


# ---------------------------------------------------------------------------
# Death
# ---------------------------------------------------------------------------

def record_death(db: Session, active_mob, battle_id: Optional[int] = None,
                 killer_character_ids: Optional[Iterable] = None) -> Optional[int]:
    """Record the death of ``active_mob`` when it is a non-dungeon copy of a unique template. Does NOT commit (the
    caller owns the transaction: the status change and the death land in one commit).

    Returns the id of the open death row that belongs to THIS mob (a fresh one, or the one a previous report of the
    same death created — a repeated report is idempotent), else None."""
    if active_mob is None or active_mob.spawn_type == DUNGEON_SPAWN_TYPE:
        return None
    template = _lock_template(db, active_mob.mob_template_id)
    if template is None or not template.is_unique:
        return None
    existing = _open_death(db, template.id, lock=True)
    if existing is not None:
        return int(existing.id) if existing.active_mob_id == active_mob.id else None
    death = models.UniqueMobDeath(
        mob_template_id=template.id,
        active_mob_id=active_mob.id,
        mob_character_id=active_mob.character_id,
        location_id=active_mob.location_id,
        battle_id=battle_id,
        killer_character_ids=normalize_killer_ids(killer_character_ids),
        killed_at=datetime.utcnow(),
    )
    try:
        with db.begin_nested():
            db.add(death)
            db.flush()
    except IntegrityError:
        # uq_umd_open: someone recorded this template's death in between — already dead, still commit the status
        existing = _open_death(db, template.id)
        return int(existing.id) if existing is not None and existing.active_mob_id == active_mob.id else None
    logger.info(f"Уникальный моб «{template.name}» (шаблон {template.id}) убит, запись смерти {death.id}")
    return int(death.id)


def reset_death(db: Session, template_id: int, user_id: Optional[int]) -> int:
    """Admin «воскресить»: close the open death row (reset_at / reset_by_user_id). Does not place the mob — the
    admin spawns / places it again. Commits. Returns the death id (for the locations-service nudge).

    A template whose «Уникальный» flag was switched off after its death can still be reset (its open death row
    keeps hiding the quests that target it)."""
    template = _lock_template(db, template_id)
    if template is None:
        raise UniqueMobError(404, MSG_TEMPLATE_NOT_FOUND)
    death = _open_death(db, template.id, lock=True)
    if death is None:
        db.rollback()
        if not template.is_unique:
            raise UniqueMobError(404, MSG_NOT_UNIQUE)
        raise UniqueMobError(409, MSG_MOB_ALIVE)
    death.reset_at = datetime.utcnow()
    death.reset_by_user_id = user_id
    db.commit()
    logger.info(f"Уникальный моб «{template.name}» (шаблон {template.id}) сброшен, запись смерти {death.id}")
    return int(death.id)


# ---------------------------------------------------------------------------
# Admin views
# ---------------------------------------------------------------------------

def _names(db: Session, table_sql: str, ids: Iterable[int]) -> Dict[int, str]:
    ids = sorted({int(i) for i in ids if i is not None})
    if not ids:
        return {}
    placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
    params = {f"id{i}": v for i, v in enumerate(ids)}
    try:
        rows = db.execute(sa_text(f"{table_sql} ({placeholders})"), params).fetchall()
    except Exception as e:  # the Locations table belongs to locations-service (may be absent in tests)
        logger.warning(f"Не удалось прочитать имена: {e}")
        return {}
    return {int(r[0]): r[1] for r in rows}


def character_names(db: Session, ids: Iterable[int]) -> Dict[int, str]:
    return _names(db, "SELECT id, name FROM characters WHERE id IN", ids)


def location_names(db: Session, ids: Iterable[int]) -> Dict[int, str]:
    return _names(db, "SELECT id, name FROM Locations WHERE id IN", ids)


def unique_states(db: Session, template_ids: Iterable[int]) -> Dict[int, dict]:
    """{template_id: {dead, killed_at, killer_names}} for every given template (one batched read)."""
    ids = {int(t) for t in template_ids if t is not None}
    if not ids:
        return {}
    deaths = db.query(models.UniqueMobDeath).filter(
        models.UniqueMobDeath.mob_template_id.in_(ids), models.UniqueMobDeath.reset_at.is_(None),
    ).all()
    killer_ids = {k for d in deaths for k in (d.killer_character_ids or [])}
    names = character_names(db, killer_ids)
    out = {tid: {"dead": False, "killed_at": None, "killer_names": []} for tid in ids}
    for d in deaths:
        out[int(d.mob_template_id)] = {
            "dead": True,
            "killed_at": d.killed_at,
            "killer_names": [names[k] for k in (d.killer_character_ids or []) if k in names],
        }
    return out


def list_unique_mobs(db: Session, status: str = "all") -> List[dict]:
    """Admin «Мир» → «Уникальные мобы»: every unique template (+ any template still holding an open death row).

    status per row: 'dead' (open death row), 'alive' (a living non-dungeon copy somewhere), 'absent' (neither —
    not placed / reset and not placed again). Filter: 'dead' = dead only, 'alive' = not dead (alive + absent),
    'all' = everything."""
    open_death_tids = db.query(models.UniqueMobDeath.mob_template_id).filter(
        models.UniqueMobDeath.reset_at.is_(None))
    templates = db.query(models.MobTemplate).filter(
        or_(models.MobTemplate.is_unique.is_(True), models.MobTemplate.id.in_(open_death_tids)),
    ).order_by(models.MobTemplate.name.asc(), models.MobTemplate.id.asc()).all()
    if not templates:
        return []
    tids = [t.id for t in templates]
    deaths = {int(d.mob_template_id): d for d in db.query(models.UniqueMobDeath).filter(
        models.UniqueMobDeath.mob_template_id.in_(tids), models.UniqueMobDeath.reset_at.is_(None)).all()}
    living: Dict[int, object] = {}
    for am in db.query(models.ActiveMob).filter(
            models.ActiveMob.mob_template_id.in_(tids),
            models.ActiveMob.spawn_type != DUNGEON_SPAWN_TYPE,
            models.ActiveMob.status.in_(LIVING_STATUSES)).order_by(models.ActiveMob.id.asc()).all():
        living.setdefault(int(am.mob_template_id), am)
    killer_ids = {k for d in deaths.values() for k in (d.killer_character_ids or [])}
    char_names = character_names(db, killer_ids)
    loc_ids = {am.location_id for am in living.values()} | {d.location_id for d in deaths.values()}
    loc_names = location_names(db, loc_ids)

    def _loc(lid):
        if lid is None:
            return None
        return {"id": int(lid), "name": loc_names.get(int(lid))}

    out = []
    for t in templates:
        death = deaths.get(t.id)
        alive = living.get(t.id)
        row_status = STATUS_DEAD if death is not None else (STATUS_ALIVE if alive is not None else STATUS_ABSENT)
        if status == "dead" and row_status != STATUS_DEAD:
            continue
        if status == "alive" and row_status == STATUS_DEAD:
            continue
        killers = [{"id": k, "name": char_names.get(k)} for k in ((death.killer_character_ids or []) if death else [])]
        out.append({
            "template_id": t.id,
            "name": t.name,
            "tier": t.tier,
            "avatar": t.avatar,
            "is_unique": bool(t.is_unique),
            "status": row_status,
            "alive_at_location": _loc(alive.location_id) if alive is not None and death is None else None,
            "killed_at": death.killed_at if death else None,
            "killers": killers,
            "battle_id": death.battle_id if death else None,
            "death_location": _loc(death.location_id) if death else None,
        })
    return out
