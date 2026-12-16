"""FEAT-217 §3.7 boarding: a player pirate ship boards another ship in the same sea zone (sync SQLAlchemy; the sea
monster raid lifecycle of ``sea_raid_crud`` as the template).

* **start** (P14, :func:`begin_boarding`, one transaction, commits): both ships locked ascending id, the refusals of
  :func:`boarding_refusal` (attacker = own sailing ship of the actor with the captain at the helm, victim sailing in
  the same zone, no storm over the zone, no monster / NPC pirate raid and no boarding on either ship), the boarding
  party (owner + crew-pass holders on the pirate deck, ``sea_raid_crud.eligible_players``), the defenders (every
  eligible player on the victim deck) and the merchant guards of a line ship (``guard_count``, template from the
  caravan guard pool by the zone's recommended level). ``oc.boarding_groups`` splits them into battles (§3.A-1, D10:
  players first). Nobody to defend → the boarding is ``won`` at once (free plunder, no battle). Otherwise one
  ``sea_boardings`` row (UNIQUE ``active_attacker_id`` / ``active_victim_id`` = one boarding per ship) + one
  ``starting`` group row per battle; both ships are held (``hold_until``) like a monster raid;
* **groups** (after the commit, :func:`start_boarding` → :func:`start_group`, never raises): claim the row
  (``guard_mob_ids`` NULL → ``[]``), spawn the guards on the victim deck, ask battle-service
  (``POST /battles/internal/sea-boarding``), then ``fighting``; BS 409 «Палубу некому защищать» → ``free_win``; any
  other refusal / failure → ``aborted`` (guards despawned);
* **settle** — :func:`battle_result` (the BS callback I1 ``/characters/internal/sea/boarding-result``) and the poll:
  :func:`settle_group` (boarding row → group row, conditional) and, once every group is final,
  :func:`_finalize` (D2 ``oc.boarding_outcome``; a pirate win records ``hull_damage`` = ``hull_boarding_pct`` of the
  victim's ``hull_max`` — applied by the next sea pass of the victim, T5; ``active_*`` cleared);
* **loot** (:func:`loot_boarding`, own transaction, postponed while an economy run is running): a won boarding
  plunders every caravan of the hold snapshot still aboard the victim (one ``econ_caravan_raids`` row of kind
  ``boarding`` per caravan, UNIQUE caravan = one fight per caravan, then the caravan raid ``_pay_out``: bales +
  escrow marks); D1 marks both ways (``boarding_marks_pct`` of each losing player → the winning players, op
  ``sea_boarding_loot``, remainder stays with the loser). Bales are delivered after the commit (retried by the caravan
  pass like every won raid);
* **law** (:func:`law_boarding`): crime ``piracy`` for every placed attacker of a decided boarding, in the region of
  the victim's departure port (``reported``, ``piracy_wanted_points``);
* **pass fallbacks** — :func:`boarding_followups` (end of ``sea_pass.run_pass``).

Lock order (§3.6): ``sea_ships (asc) → … → econ_caravans (asc) → econ_caravan_raids → econ_caravan_raid_shares →
sea_boardings → sea_boarding_groups → characters (asc, one sorted call) → econ_accounts``. Settle / followups never
lock a ship. Attackers = team 0, defenders + guards = team 1. Notices name ships only (no cargo, escorts, contraband).
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

import account_links  # FEAT-239
import activity_lock
import econ_core as core
import econ_ledger
import economy_caravan_crud as caravan_crud
import law_notify
import models
import sea_core
import sea_crud
import sea_owned_core as oc
import sea_raid_crud
from sea_crud import SeaError

logger = logging.getLogger("character-service.sea_boarding")

SessionFactory = Callable[[], Session]

ATTACKER_TEAM = 0
SPAWN_TYPE = "dungeon"                    # hidden from the location lists; despawned by crud.despawn_dungeon_mobs
STALE_STARTING_AFTER = timedelta(minutes=10)
POLL_AFTER = timedelta(minutes=2)
FINISHED_BATTLE_STATUSES = ("finished", "forfeit")
BATCH_SIZE = 200
LOG_EVENT_TYPE = "sea_boarding"

RESULT_ALREADY = "already"
RESULT_UNKNOWN = "unknown"

# WS ``sea`` events (FE §3.Z): boarding / boarding_won = error tone, boarding_repelled / boarding_free = success tone.
# Victims hear «boarding_won» when the pirates win and «boarding_repelled» when they hold; the pirate side hears
# «boarding_free» on a win (with or without a fight) and «boarding» (error tone) when it is beaten off.
EV_BOARDING = "boarding"
EV_BOARDING_WON = "boarding_won"
EV_BOARDING_REPELLED = "boarding_repelled"
EV_BOARDING_FREE = "boarding_free"

# BS B1 refusal that means «nobody could defend this battle» (→ free_win)
BS_NO_DEFENDERS = "Палубу некому защищать"

MSG_ATTACKER_NOT_OWNED = "На абордаж можно идти только на своём корабле"
MSG_NOT_SAILING = "Корабль не в море"
MSG_SUNK = "Корабль затонул"
MSG_CAPTAIN_OFF_DECK = "Капитан должен быть на палубе"
MSG_CAPTAIN_IN_BATTLE = "Капитан уже в бою"
MSG_CAPTAIN_UNFIT = "Капитан не может идти в бой"
MSG_TARGET_NOT_FOUND = "Корабль-цель не найден"
MSG_TARGET_SELF = "Нельзя взять на абордаж собственный корабль"
MSG_TARGET_NOT_SAILING = "Корабль-цель не в море"
MSG_TARGET_OTHER_ZONE = "Корабль не в этой зоне"
MSG_STORM = "Над зоной шторм"
MSG_FIGHT_ABOARD = "На корабле идёт бой"
MSG_TARGET_FIGHT = "На корабле-цели идёт бой"
MSG_IN_BOARDING = "Ваш корабль уже в абордажном бою"
MSG_TARGET_BOARDED = "Цель уже атакуют"
MSG_NO_ATTACKERS = "Абордажной команде некому идти в бой"
MSG_BS_DOWN = "Абордаж временно недоступен"
MSG_FAILED = "Абордаж сорвался — попробуйте ещё раз"

MSG_START_ATTACKER = "На абордаж! Ваша команда идёт на корабль «{victim}»"
MSG_START_VICTIM = "Пираты с корабля «{attacker}» берут «{victim}» на абордаж — к оружию!"
MSG_WON_ATTACKER = "Абордаж удался: корабль «{victim}» взят, трюм ваш"
MSG_WON_VICTIM = "Пираты с корабля «{attacker}» взяли «{victim}» на абордаж"
MSG_FREE_ATTACKER = "Палубу «{victim}» некому защищать — корабль взят без боя"
MSG_REPELLED_ATTACKER = "Абордаж отбит: команда корабля «{victim}» отстояла палубу"
MSG_REPELLED_VICTIM = "Абордаж отбит! Пираты с корабля «{attacker}» отступили"
MSG_ABORTED_ATTACKER = "Абордаж корабля «{victim}» сорвался"
MSG_ABORTED_VICTIM = "Пираты с корабля «{attacker}» так и не пошли на абордаж"
MSG_MARKS_LOST = "Вы проиграли абордажный бой и потеряли {marks} марок"
MSG_MARKS_WON = "Добыча абордажного боя: {marks} марок"


def now_utc() -> datetime:
    return datetime.utcnow().replace(microsecond=0)


def _i(value) -> int:
    return int(value or 0)


_ids = sea_raid_crud._ids
_json = sea_raid_crud._json


def _select_ids(db: Session, sql: str, params: dict) -> List[int]:
    try:
        return [int(r[0]) for r in db.execute(text(sql), {**params, "n": BATCH_SIZE}).fetchall()]
    finally:
        db.rollback()


def _lock_boarding(db: Session, boarding_id: int) -> Optional["models.SeaBoarding"]:
    return sea_crud._locked(db.query(models.SeaBoarding).filter(models.SeaBoarding.id == int(boarding_id)),
                            db).first()


def _lock_group(db: Session, group_id: int) -> Optional["models.SeaBoardingGroup"]:
    return sea_crud._locked(db.query(models.SeaBoardingGroup).filter(models.SeaBoardingGroup.id == int(group_id)),
                            db).first()


def _groups(db: Session, boarding_id: int) -> List["models.SeaBoardingGroup"]:
    return (db.query(models.SeaBoardingGroup).filter(models.SeaBoardingGroup.boarding_id == int(boarding_id))
            .order_by(models.SeaBoardingGroup.group_no).all())


def _ship_names(db: Session, *ship_ids) -> Dict[int, str]:
    ids = sorted({int(s) for s in ship_ids if s})
    if not ids:
        return {}
    ph, params = core.in_params("s", ids)
    return {int(r[0]): (r[1] or "корабль") for r in db.execute(text(
        f"SELECT id, name FROM sea_ships WHERE id IN ({ph})"), params).fetchall()}


def _decks(db: Session, *ship_ids) -> Dict[int, int]:
    ids = sorted({int(s) for s in ship_ids if s})
    if not ids:
        return {}
    ph, params = core.in_params("s", ids)
    return {int(r[0]): int(r[1]) for r in db.execute(text(
        f"SELECT id, deck_location_id FROM sea_ships WHERE id IN ({ph})"), params).fetchall()}


# =====================================================================================================================
# eligibility (plain reads; also the bridge targets)
# =====================================================================================================================

def has_active_boarding(db: Session, ship_id: int) -> bool:
    """The ship is the attacker or the victim of a boarding that is not final (no 056 table → False)."""
    sid = int(ship_id)
    try:
        with db.begin_nested():
            return db.query(models.SeaBoarding.id).filter(
                (models.SeaBoarding.active_attacker_id == sid) | (models.SeaBoarding.active_victim_id == sid)
            ).first() is not None
    except DBAPIError:
        return False


def _storm_over(db: Session, zone_id: Optional[int], now: datetime) -> bool:
    import sea_weather
    try:
        return bool(zone_id) and sea_weather.weather_available(db) and \
            sea_weather.storm_at(db, int(zone_id), now) is not None
    except DBAPIError:
        return False


def attacker_refusal(db: Session, ship: "models.SeaShip", owner: Optional["models.Character"],
                     now: datetime) -> Optional[str]:
    """Why the own ship cannot board anyone now (None = it can)."""
    import sea_owned_pass
    import sea_pass
    if not sea_crud.is_owned(ship):
        return MSG_ATTACKER_NOT_OWNED
    if ship.status == oc.STATUS_SUNK:
        return MSG_SUNK
    if ship.status != sea_core.STATUS_SAILING or not ship.current_zone_id:
        return MSG_NOT_SAILING
    if owner is None or sea_owned_pass.owner_off_deck(ship, owner):
        return MSG_CAPTAIN_OFF_DECK
    message = activity_lock.lock_message(activity_lock.lock_for_character(owner))
    if message:
        return message
    if sea_pass.in_battle(db, int(owner.id)):
        return MSG_CAPTAIN_IN_BATTLE
    if sea_raid_crud.has_active_raid(db, ship.id):
        return MSG_FIGHT_ABOARD
    if has_active_boarding(db, ship.id):
        return MSG_IN_BOARDING
    if _storm_over(db, ship.current_zone_id, now):
        return MSG_STORM
    return None


def target_refusal(db: Session, ship: "models.SeaShip", target: Optional["models.SeaShip"]) -> Optional[str]:
    """Why ``target`` cannot be boarded by ``ship`` (the attacker's own refusals are separate)."""
    if target is None:
        return MSG_TARGET_NOT_FOUND
    if int(target.id) == int(ship.id):
        return MSG_TARGET_SELF
    if target.status != sea_core.STATUS_SAILING or not target.current_zone_id:
        return MSG_TARGET_NOT_SAILING
    if _i(target.current_zone_id) != _i(ship.current_zone_id):
        return MSG_TARGET_OTHER_ZONE
    if sea_raid_crud.has_active_raid(db, target.id):
        return MSG_TARGET_FIGHT
    if has_active_boarding(db, target.id):
        return MSG_TARGET_BOARDED
    # FEAT-239: never board a ship owned by another character of the attacker's account.
    if (target.owner_character_id and ship.owner_character_id and account_links.characters_share_account(
            db, int(ship.owner_character_id), int(target.owner_character_id))):
        return account_links.FIGHT_MESSAGE
    return None


def bridge_targets(db: Session, ship: "models.SeaShip", owner: Optional["models.Character"],
                   rows: Sequence[Tuple[int, str, Optional[str]]], now: Optional[datetime] = None) -> List[dict]:
    """P6 ``targets``: the other sailing ships of the zone with ``can_board`` / ``reason`` (plain reads)."""
    now = now or now_utc()
    if not rows:
        return []
    own = attacker_refusal(db, ship, owner, now)
    out = []
    for ship_id, name, kind in rows:
        reason = own
        if reason is None:
            reason = target_refusal(db, ship, sea_crud.get_ship(db, int(ship_id)))
        out.append({"ship_id": int(ship_id), "name": name, "kind": kind or oc.KIND_LINE,
                    "can_board": reason is None, "reason": reason})
    return out


def boarding_party(db: Session, ship: "models.SeaShip") -> List[int]:
    """The owner and the crew-pass holders standing on the pirate deck, eligible to fight (asc ids)."""
    import sea_owned
    passes = sea_crud.active_passes(db, ship.id, lock=False)
    allowed = {int(p.character_id) for p in sea_owned.crew_passes(passes)}
    if ship.owner_character_id:
        allowed.add(int(ship.owner_character_id))
    deck = [ch for ch in sea_crud.deck_players(db, ship, lock=False) if int(ch.id) in allowed]
    return sea_raid_crud.eligible_players(db, deck)


def deck_defenders(db: Session, ship: "models.SeaShip") -> List[int]:
    """Every eligible player on the victim deck (crew, passengers, escorts; asc ids)."""
    return sea_raid_crud.eligible_players(db, sea_crud.deck_players(db, ship, lock=False))


def guard_setup(db: Session, victim: "models.SeaShip") -> Tuple[int, Optional[int]]:
    """``(guard_count, template_id)`` of the victim: a line ship's ``guard_count`` (0..5) with the caravan guard
    template closest to the zone's recommended level; own ships / an empty guard pool → ``(0, None)``."""
    import caravan_raid_crud
    count = max(0, min(oc.TEAM_MAX, _i(getattr(victim, "guard_count", 0))))
    if count <= 0 or sea_crud.is_owned(victim):
        return 0, None
    pool = caravan_raid_crud.guard_pool_ids(db)
    level = db.execute(text("SELECT recommended_level FROM Locations WHERE id = :l"),
                       {"l": _i(victim.current_zone_id)}).scalar()
    template = caravan_raid_crud.pick_guard_template(pool, level)
    if template is None:
        return 0, None
    return count, int(template)


# =====================================================================================================================
# start (P14)
# =====================================================================================================================

@dataclass
class BoardingStart:
    boarding_id: int
    attacker_ship_id: int
    victim_ship_id: int
    group_ids: List[int] = field(default_factory=list)
    free_win: bool = False
    notices: List[law_notify.Notice] = field(default_factory=list)


def _hold(ship: "models.SeaShip", params: "sea_crud.SeaParams", now: datetime) -> None:
    """Hold the ship for the fight like a monster raid (the next sea pass gives the unused hold back)."""
    hold = sea_core.clamp(params.raid_hold_max_minutes, sea_core.RAID_HOLD_MAX_MINUTES_RANGE)
    if hold <= 0:
        return
    until = now + timedelta(minutes=hold)
    if ship.hold_until is not None and ship.hold_until >= until:
        return
    extra = until - max(ship.hold_until, now) if ship.hold_until is not None else timedelta(minutes=hold)
    ship.hold_until = until
    if ship.next_zone_at is not None:
        ship.next_zone_at = ship.next_zone_at + extra
    ship.updated_at = now


def begin_boarding(db: Session, character_id: int, user_id: int, ship_id: int, target_ship_id: int,
                   now: Optional[datetime] = None) -> BoardingStart:
    """P14 transaction (no commit — the API commits): checks, the boarding + group rows, holds. Raises SeaError."""
    import caravan_raid_crud
    import sea_cargo
    import sea_owned
    now = now or now_utc()
    sea_owned.require_owned_available(db)
    character = sea_crud.require_owner(db, character_id, user_id)
    first, second = min(int(ship_id), int(target_ship_id)), max(int(ship_id), int(target_ship_id))
    ships = {first: sea_crud.get_ship(db, first, lock=True)}
    if second != first:
        ships[second] = sea_crud.get_ship(db, second, lock=True)
    ship, target = ships.get(int(ship_id)), ships.get(int(target_ship_id))
    if ship is None or not sea_crud.is_owned(ship):
        raise SeaError(404, sea_owned.MSG_OWNED_NOT_FOUND)
    if ship.owner_character_id is None or int(ship.owner_character_id) != int(character.id):
        raise SeaError(403, sea_owned.MSG_NOT_SHIP_OWNER)
    reason = attacker_refusal(db, ship, character, now) or target_refusal(db, ship, target)
    if reason is not None:
        raise SeaError(404 if reason == MSG_TARGET_NOT_FOUND else 409, reason)
    attackers = boarding_party(db, ship)
    if int(character.id) not in attackers:
        raise SeaError(409, MSG_CAPTAIN_UNFIT)
    defenders = deck_defenders(db, target)
    guards, template = guard_setup(db, target)
    groups = oc.boarding_groups(attackers, defenders, guards)
    port = caravan_raid_crud.departure_port(db, target.id)
    region_id = econ_ledger.resolve_location(db, port)[0] if port else None
    cargo = sea_cargo.aboard_ids(db, target.id)
    free = not groups
    row = models.SeaBoarding(
        attacker_ship_id=int(ship.id), victim_ship_id=int(target.id),
        active_attacker_id=None if free else int(ship.id), active_victim_id=None if free else int(target.id),
        zone_id=_i(target.current_zone_id), initiator_character_id=int(character.id),
        departure_port_id=int(port) if port else None, region_id=int(region_id) if region_id else None,
        attacker_ids=list(attackers), defender_ids=list(defenders), guard_count=int(guards),
        status=oc.BOARDING_WON if free else oc.BOARDING_STARTING,
        hull_damage=_victim_damage(db, target) if free else 0,
        created_at=now, started_at=now if free else None, ended_at=now if free else None)
    if cargo:                                      # JSON columns: an explicit None would be stored as JSON 'null'
        row.caravan_ids = list(cargo)
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
            for g in groups:
                db.add(models.SeaBoardingGroup(
                    boarding_id=int(row.id), group_no=int(g.no), attacker_ids=list(g.attackers),
                    defender_ids=list(g.defenders),
                    guard_template_id=template if g.guards > 0 else None, status=oc.GROUP_STARTING,
                    mobs_despawned=False, created_at=now))
            db.flush()
    except IntegrityError:
        raise SeaError(409, MSG_TARGET_BOARDED)
    result = BoardingStart(int(row.id), int(ship.id), int(target.id), free_win=free)
    if free:
        names = {int(ship.id): ship.name, int(target.id): target.name}
        result.notices = _outcome_notices(db, row, oc.BOARDING_WON, names, free=True)
    else:
        params = sea_crud.load_params(db)
        _hold(ship, params, now)
        _hold(target, params, now)
        result.group_ids = [int(g.id) for g in _groups(db, row.id)]
    logger.info("boarding %s: ship %s -> ship %s in zone %s, attackers %s, defenders %s, guards %s, groups %d%s",
                row.id, ship.id, target.id, target.current_zone_id, attackers, defenders, guards, len(groups),
                " (free win)" if free else "")
    return result


def _victim_damage(db: Session, victim: "models.SeaShip") -> int:
    params = sea_crud.load_params(db)
    return oc.hull_damage(_i(victim.hull_max), params.hull_boarding_pct)


# =====================================================================================================================
# groups: spawn + battle-service (after the commit; own commits; HTTP)
# =====================================================================================================================

@dataclass
class GroupStart:
    group_id: int
    status: str                                    # fighting | free_win | aborted | skipped
    battle_id: Optional[int] = None
    error_status: Optional[int] = None             # BS answer of a refusal (None = unavailable)
    error_detail: Optional[str] = None


def _claim_group(db: Session, group_id: int) -> bool:
    result = db.execute(text("UPDATE sea_boarding_groups SET guard_mob_ids = :e WHERE id = :id AND status = :s "
                             "AND guard_mob_ids IS NULL"),
                        {"e": "[]", "id": int(group_id), "s": oc.GROUP_STARTING})
    db.commit()
    return (result.rowcount or 0) == 1


def _planned_guards(boarding: "models.SeaBoarding", group_no: int) -> int:
    """Guards of one group: ``boarding_groups`` is deterministic over the planned sides of the boarding row."""
    for g in oc.boarding_groups(_ids(boarding.attacker_ids), _ids(boarding.defender_ids), _i(boarding.guard_count)):
        if g.no == int(group_no):
            return g.guards
    return 0


def _spawn_guards(db: Session, group: "models.SeaBoardingGroup", count: int, deck: int) -> List[int]:
    import crud                                         # late: crud imports half of the service
    group_id, template = int(group.id), group.guard_template_id
    db.rollback()
    spawned: List[int] = []
    if not template:
        return spawned
    for _ in range(max(0, int(count))):
        _mob, character = crud.spawn_mob_from_template(db, int(template), deck, SPAWN_TYPE)
        spawned.append(int(character.id))
        db.execute(text("UPDATE sea_boarding_groups SET guard_mob_ids = :m WHERE id = :id"),
                   {"m": _json(spawned), "id": group_id})
        db.commit()
    return spawned


def despawn_group_mobs(db: Session, group_id: int) -> bool:
    """Remove the guards of a final group (idempotent; commits)."""
    import crud
    group = db.get(models.SeaBoardingGroup, int(group_id))
    if group is None or group.status not in oc.GROUP_FINAL_STATUSES or group.mobs_despawned:
        db.rollback()
        return False
    mob_ids = _ids(group.guard_mob_ids)
    db.rollback()
    if mob_ids:
        crud.despawn_dungeon_mobs(db, mob_ids)
    db.execute(text("UPDATE sea_boarding_groups SET mobs_despawned = 1 WHERE id = :id"), {"id": int(group_id)})
    db.commit()
    return True


def _close_group(db: Session, group_id: int, status: str, now: datetime) -> bool:
    """``starting`` → a final status without a battle (aborted / expired / free_win; commits)."""
    db.rollback()
    result = db.execute(text("UPDATE sea_boarding_groups SET status = :st, ended_at = :now WHERE id = :id "
                             "AND status = :s"),
                        {"st": status, "now": now, "id": int(group_id), "s": oc.GROUP_STARTING})
    db.commit()
    try:
        despawn_group_mobs(db, group_id)
    except Exception:
        db.rollback()
        logger.exception("boarding group %s: guards not despawned (the sea pass retries)", group_id)
    return (result.rowcount or 0) == 1


def _mark_fighting(db: Session, group: "models.SeaBoardingGroup", battle_id: int, attackers: Sequence[int],
                   defenders: Sequence[int], now: datetime) -> None:
    group_id, boarding_id = int(group.id), int(group.boarding_id)
    # lock order (§3.6): sea_boardings → sea_boarding_groups
    db.execute(text("UPDATE sea_boardings SET status = :f, started_at = COALESCE(started_at, :now) "
                    "WHERE id = :id AND status = :s"),
               {"f": oc.BOARDING_FIGHTING, "now": now, "id": boarding_id, "s": oc.BOARDING_STARTING})
    result = db.execute(text(
        "UPDATE sea_boarding_groups SET status = :f, battle_id = :b, placed_attacker_ids = :pa, "
        "placed_defender_ids = :pd, started_at = :now WHERE id = :id AND status = :s"),
        {"f": oc.GROUP_FIGHTING, "b": int(battle_id), "pa": _json(attackers), "pd": _json(defenders), "now": now,
         "id": group_id, "s": oc.GROUP_STARTING})
    if (result.rowcount or 0) != 1:                   # a very fast callback settled it already
        db.execute(text("UPDATE sea_boarding_groups SET placed_attacker_ids = :pa, placed_defender_ids = :pd, "
                        "battle_id = COALESCE(battle_id, :b) WHERE id = :id AND placed_attacker_ids IS NULL"),
                   {"pa": _json(attackers), "pd": _json(defenders), "b": int(battle_id), "id": group_id})
    db.commit()


def start_group(db: Session, group_id: int, now: Optional[datetime] = None) -> GroupStart:
    """Spawn the guards → battle-service → ``fighting`` / ``free_win`` / ``aborted`` for one ``starting`` group.
    Never raises."""
    import battle_client
    now = now or now_utc()
    out = GroupStart(int(group_id), "skipped")
    try:
        if not _claim_group(db, group_id):
            return out
        group = db.get(models.SeaBoardingGroup, int(group_id))
        boarding = db.get(models.SeaBoarding, int(group.boarding_id)) if group is not None else None
        if group is None or boarding is None:
            db.rollback()
            return out
        decks = _decks(db, boarding.attacker_ship_id, boarding.victim_ship_id)
        victim_deck, attacker_deck = decks.get(int(boarding.victim_ship_id)), decks.get(int(boarding.attacker_ship_id))
        attackers, defenders = _ids(group.attacker_ids), _ids(group.defender_ids)
        guards = _planned_guards(boarding, group.group_no)
        if victim_deck is None or attacker_deck is None:
            raise RuntimeError("ship deck is gone")
        guard_ids = _spawn_guards(db, group, guards, victim_deck)
    except Exception:
        db.rollback()
        logger.exception("boarding group %s: guard spawn failed", group_id)
        _close_group(db, group_id, oc.GROUP_ABORTED, now)
        out.status = oc.GROUP_ABORTED
        return out
    try:
        created = asyncio.run(battle_client.create_sea_boarding_battle(
            int(group_id), victim_deck, attacker_deck, attackers, defenders, guard_ids))
    except battle_client.BattleServiceError as exc:
        detail = exc.detail if isinstance(exc.detail, str) else None
        out.error_status, out.error_detail = exc.status_code, detail
        if exc.status_code == 409 and detail == BS_NO_DEFENDERS:
            _close_group(db, group_id, oc.GROUP_FREE_WIN, now)
            out.status = oc.GROUP_FREE_WIN
            logger.info("boarding group %s: nobody to defend — free win", group_id)
            return out
        logger.warning("boarding group %s: battle refused (%s %s)", group_id, exc.status_code, exc.detail)
        _close_group(db, group_id, oc.GROUP_ABORTED, now)
        out.status = oc.GROUP_ABORTED
        return out
    except Exception:
        logger.exception("boarding group %s: battle create crashed", group_id)
        _close_group(db, group_id, oc.GROUP_ABORTED, now)
        out.status = oc.GROUP_ABORTED
        return out
    battle_id = int(created["battle_id"])
    placed_a = [a for a in created.get("attacker_character_ids") or [] if a in set(attackers)] or list(attackers)
    placed_d = [d for d in created.get("defender_character_ids") or [] if d in set(defenders)]
    for attempt in range(2):
        try:
            _mark_fighting(db, group, battle_id, placed_a, placed_d, now)
            break
        except DBAPIError:
            db.rollback()
            # the battle exists: the pass re-attaches a lost update through battles.sea_boarding_id
            logger.exception("boarding group %s: mark fighting failed (attempt %s)", group_id, attempt + 1)
    out.status, out.battle_id = oc.GROUP_FIGHTING, battle_id
    logger.info("boarding group %s: battle %s, attackers %s, defenders %s, guards %s", group_id, battle_id,
                placed_a, placed_d, guard_ids)
    return out


def _start_notices(db: Session, boarding: "models.SeaBoarding",
                   groups: Sequence["models.SeaBoardingGroup"]) -> List[law_notify.Notice]:
    """«boarding» with the battle link of each fighter's own group (pirates: the pirate deck in the URL, §3.Z)."""
    names = _ship_names(db, boarding.attacker_ship_id, boarding.victim_ship_id)
    decks = _decks(db, boarding.attacker_ship_id, boarding.victim_ship_id)
    attacker, victim = names.get(int(boarding.attacker_ship_id), "корабль"), names.get(int(boarding.victim_ship_id),
                                                                                    "корабль")
    a_deck, v_deck = decks.get(int(boarding.attacker_ship_id)), decks.get(int(boarding.victim_ship_id))
    notices: List[law_notify.Notice] = []
    for g in groups:
        if g.status != oc.GROUP_FIGHTING or not g.battle_id:
            continue
        a_ids = _ids(g.placed_attacker_ids) or _ids(g.attacker_ids)
        d_ids = _ids(g.placed_defender_ids)
        notices += sea_raid_crud._notices(db, a_ids, MSG_START_ATTACKER.format(victim=victim),
                                          int(boarding.attacker_ship_id), EV_BOARDING, battle_id=int(g.battle_id),
                                          location_id=a_deck, sea_boarding_id=int(boarding.id))
        notices += sea_raid_crud._notices(db, d_ids, MSG_START_VICTIM.format(attacker=attacker, victim=victim),
                                          int(boarding.victim_ship_id), EV_BOARDING, battle_id=int(g.battle_id),
                                          location_id=v_deck, sea_boarding_id=int(boarding.id))
    return notices


@dataclass
class StartReport:
    boarding_id: int
    status: str                                    # the boarding status after the start
    battles: List[int] = field(default_factory=list)
    free_win: bool = False
    groups: List[GroupStart] = field(default_factory=list)


def start_boarding(factory_db: Session, boarding_id: int, now: Optional[datetime] = None) -> StartReport:
    """Start every unstarted group of the boarding, finalise when nothing fights, publish the battle notices, run the
    follow-ups of a final boarding. Never raises."""
    db = factory_db
    now = now or now_utc()
    report = StartReport(int(boarding_id), oc.BOARDING_STARTING)
    try:
        ids = _select_ids(db, "SELECT id FROM sea_boarding_groups WHERE boarding_id = :b AND status = :s "
                              "AND guard_mob_ids IS NULL ORDER BY group_no LIMIT :n",
                          {"b": int(boarding_id), "s": oc.GROUP_STARTING})
    except DBAPIError:
        logger.warning("boarding %s: groups unreadable", boarding_id, exc_info=True)
        return report
    report.groups = [start_group(db, gid, now) for gid in ids]
    try:
        boarding = db.get(models.SeaBoarding, int(boarding_id))
        groups = _groups(db, boarding_id) if boarding is not None else []
        notices = _start_notices(db, boarding, groups) if boarding is not None else []
        report.battles = [int(g.battle_id) for g in groups if g.status == oc.GROUP_FIGHTING and g.battle_id]
        db.rollback()
        law_notify.publish(notices)
    except Exception:
        db.rollback()
        logger.exception("boarding %s: start notices failed", boarding_id)
    status = finalize_and_follow(db, boarding_id, now)
    report.status = status or report.status
    report.free_win = report.status == oc.BOARDING_WON and not report.battles
    return report


# =====================================================================================================================
# settlement (callback / poll)
# =====================================================================================================================

def _group_status(winner_team: Optional[int], aborted: bool, expire: bool) -> str:
    if expire:
        return oc.GROUP_EXPIRED
    if aborted:
        return oc.GROUP_ABORTED
    if winner_team is not None and int(winner_team) == ATTACKER_TEAM:
        return oc.GROUP_WON
    return oc.GROUP_LOST


def settle_group(db: Session, group_id: int, *, battle_id: Optional[int], winner_team: Optional[int],
                 aborted: bool, now: Optional[datetime] = None, expire: bool = False) -> str:
    """Close an active group (commits; boarding row → group row). Final → ``already``; unknown / battle mismatch →
    ``unknown``. The boarding is finalised in the same transaction when this was its last active group."""
    now = now or now_utc()
    probe = db.execute(text("SELECT boarding_id FROM sea_boarding_groups WHERE id = :id"),
                       {"id": int(group_id)}).first()
    if probe is None:
        db.rollback()
        return RESULT_UNKNOWN
    boarding = _lock_boarding(db, int(probe[0]))
    group = _lock_group(db, group_id)
    if boarding is None or group is None:
        db.rollback()
        return RESULT_UNKNOWN
    if group.status in oc.GROUP_FINAL_STATUSES:
        db.rollback()
        return RESULT_ALREADY
    if battle_id and group.battle_id and int(group.battle_id) != int(battle_id):
        db.rollback()
        logger.warning("boarding group %s: result of battle %s, but the group fights battle %s", group_id, battle_id,
                       group.battle_id)
        return RESULT_UNKNOWN
    status = _group_status(winner_team, aborted, expire)
    group.status = status
    group.ended_at = now
    if battle_id and not group.battle_id:
        group.battle_id = int(battle_id)
    db.flush()
    notices = _finalize_locked(db, boarding, now)
    db.commit()
    law_notify.publish(notices)
    logger.info("boarding group %s settled: %s (battle %s, winner %s)", group_id, status, battle_id, winner_team)
    return status


def _victim_hull_max(db: Session, ship_id: int) -> int:
    return _i(db.execute(text("SELECT hull_max FROM sea_ships WHERE id = :s"), {"s": int(ship_id)}).scalar())


def _finalize_locked(db: Session, boarding: "models.SeaBoarding", now: datetime) -> List[law_notify.Notice]:
    """The locked boarding → final when every group is final (D2). Returns the outcome notices (empty otherwise)."""
    if boarding.status in oc.BOARDING_FINAL_STATUSES:
        return []
    groups = _groups(db, boarding.id)
    if any(g.status not in oc.GROUP_FINAL_STATUSES for g in groups):
        return []
    status = oc.boarding_outcome([g.status for g in groups]) if groups else oc.BOARDING_ABORTED
    boarding.status = status
    boarding.active_attacker_id = None
    boarding.active_victim_id = None
    boarding.ended_at = now
    if status == oc.BOARDING_WON:
        params = sea_crud.load_params(db)
        boarding.hull_damage = oc.hull_damage(_victim_hull_max(db, boarding.victim_ship_id),
                                              params.hull_boarding_pct)
    db.flush()
    names = _ship_names(db, boarding.attacker_ship_id, boarding.victim_ship_id)
    free = status == oc.BOARDING_WON and all(g.status == oc.GROUP_FREE_WIN for g in groups)
    logger.info("boarding %s final: %s (groups %s, hull damage %s)", boarding.id, status,
                [g.status for g in groups], boarding.hull_damage)
    return _outcome_notices(db, boarding, status, names, free=free, groups=groups)


def _outcome_notices(db: Session, boarding: "models.SeaBoarding", status: str, names: Dict[int, str], *,
                     free: bool = False, groups: Sequence["models.SeaBoardingGroup"] = ()) -> List[law_notify.Notice]:
    attacker = names.get(int(boarding.attacker_ship_id), "корабль")
    victim = names.get(int(boarding.victim_ship_id), "корабль")
    a_ids = _ids(boarding.attacker_ids)
    d_ids = _ids(boarding.defender_ids)
    a_ship, v_ship = int(boarding.attacker_ship_id), int(boarding.victim_ship_id)
    data = {"sea_boarding_id": int(boarding.id)}
    if status == oc.BOARDING_WON:
        a_msg = (MSG_FREE_ATTACKER if free else MSG_WON_ATTACKER).format(victim=victim)
        return (sea_raid_crud._notices(db, a_ids, a_msg, a_ship, EV_BOARDING_FREE, **data)
                + sea_raid_crud._notices(db, d_ids, MSG_WON_VICTIM.format(attacker=attacker, victim=victim), v_ship,
                                         EV_BOARDING_WON, **data))
    if status == oc.BOARDING_REPELLED:
        return (sea_raid_crud._notices(db, a_ids, MSG_REPELLED_ATTACKER.format(victim=victim), a_ship, EV_BOARDING,
                                       **data)
                + sea_raid_crud._notices(db, d_ids, MSG_REPELLED_VICTIM.format(attacker=attacker), v_ship,
                                         EV_BOARDING_REPELLED, **data))
    fought = {c for g in groups for c in _ids(g.placed_defender_ids)}
    return (sea_raid_crud._notices(db, a_ids, MSG_ABORTED_ATTACKER.format(victim=victim), a_ship, EV_BOARDING,
                                   **data)
            + sea_raid_crud._notices(db, sorted(fought), MSG_ABORTED_VICTIM.format(attacker=attacker), v_ship,
                                     EV_BOARDING_REPELLED, **data))


def finalize(db: Session, boarding_id: int, now: Optional[datetime] = None) -> Optional[str]:
    """Finalise the boarding when all its groups are final (commits; publishes). Returns its status (None = gone)."""
    now = now or now_utc()
    boarding = _lock_boarding(db, boarding_id)
    if boarding is None:
        db.rollback()
        return None
    notices = _finalize_locked(db, boarding, now)
    status = boarding.status
    db.commit()
    law_notify.publish(notices)
    return status


def finalize_and_follow(db: Session, boarding_id: int, now: Optional[datetime] = None) -> Optional[str]:
    """:func:`finalize`, then (final) guards despawned, loot, law — each best effort. Never raises."""
    now = now or now_utc()
    try:
        status = finalize(db, boarding_id, now)
    except Exception:
        db.rollback()
        logger.exception("boarding %s: finalisation failed (the sea pass retries)", boarding_id)
        return None
    if status in oc.BOARDING_FINAL_STATUSES:
        _after_final(db, boarding_id, now)
    return status


def _after_final(db: Session, boarding_id: int, now: datetime) -> None:
    try:
        for gid in _select_ids(db, "SELECT id FROM sea_boarding_groups WHERE boarding_id = :b AND mobs_despawned = 0 "
                                   "LIMIT :n", {"b": int(boarding_id)}):
            despawn_group_mobs(db, gid)
    except Exception:
        db.rollback()
        logger.exception("boarding %s: guards not despawned (the sea pass retries)", boarding_id)
    try:
        loot_boarding(db, boarding_id, now)
    except Exception:
        db.rollback()
        logger.exception("boarding %s: loot failed (the sea pass retries)", boarding_id)
    try:
        law_boarding(db, boarding_id, now)
    except Exception:
        db.rollback()
        logger.exception("boarding %s: law step failed (the sea pass retries)", boarding_id)


def battle_result(db: Session, *, battle_id: int, group_id: int, winner_team: Optional[int], aborted: bool,
                  now: Optional[datetime] = None) -> str:
    """I1 (the battle-service callback): settle the group, then the follow-ups of a final boarding."""
    now = now or now_utc()
    status = settle_group(db, group_id, battle_id=battle_id, winner_team=winner_team, aborted=aborted, now=now)
    if status in oc.GROUP_FINAL_STATUSES or status == RESULT_ALREADY:
        try:
            despawn_group_mobs(db, group_id)
        except Exception:
            db.rollback()
            logger.exception("boarding group %s: guards not despawned (the sea pass retries)", group_id)
        boarding_id = db.execute(text("SELECT boarding_id FROM sea_boarding_groups WHERE id = :id"),
                                 {"id": int(group_id)}).scalar()
        db.rollback()
        if boarding_id is not None:
            finalize_and_follow(db, int(boarding_id), now)
    return status


# =====================================================================================================================
# sides of a decided boarding
# =====================================================================================================================

def placed_sides(boarding: "models.SeaBoarding",
                 groups: Sequence["models.SeaBoardingGroup"]) -> Tuple[List[int], List[int]]:
    """``(attackers, defender players)`` who really fought a decided battle: placed ids of won / lost groups,
    planned attackers of a ``free_win`` group; a boarding without groups (free plunder) → its planned attackers."""
    if not groups:
        return sorted(_ids(boarding.attacker_ids)), []
    atk: set = set()
    dfn: set = set()
    for g in groups:
        if g.status in (oc.GROUP_WON, oc.GROUP_LOST):
            atk.update(_ids(g.placed_attacker_ids) or _ids(g.attacker_ids))
            dfn.update(_ids(g.placed_defender_ids))
        elif g.status == oc.GROUP_FREE_WIN:
            atk.update(_ids(g.attacker_ids))
    return sorted(atk), sorted(dfn - atk)


def _players(db: Session, ids: Sequence[int]) -> List[int]:
    """Existing player characters among ``ids`` (asc)."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return []
    ph, params = core.in_params("c", ids)
    return [int(r[0]) for r in db.execute(text(
        f"SELECT id FROM characters WHERE id IN ({ph}) AND is_npc = 0 ORDER BY id"), params).fetchall()]


# =====================================================================================================================
# loot (own transaction)
# =====================================================================================================================

@dataclass
class LootResult:
    status: str                                    # done | skipped | busy
    raid_ids: List[int] = field(default_factory=list)
    marks: Dict[int, int] = field(default_factory=dict)       # loser -> marks taken
    notices: List[law_notify.Notice] = field(default_factory=list)


def _economy_running(db: Session) -> bool:
    try:
        with db.begin_nested():
            return db.execute(text("SELECT 1 FROM econ_tick_runs WHERE status = 'running' LIMIT 1")).first() \
                is not None
    except DBAPIError:
        return False


def _has_raid_row(db: Session, caravan_id: int) -> bool:
    return db.execute(text("SELECT 1 FROM econ_caravan_raids WHERE caravan_id = :c LIMIT 1"),
                      {"c": int(caravan_id)}).first() is not None


def loot_boarding(db: Session, boarding_id: int, now: Optional[datetime] = None) -> LootResult:
    """A decided boarding (``won`` / ``repelled``, ``loot_done = 0``; commits, publishes, delivers bales).

    * won: each caravan of the hold snapshot still aboard the victim and in transit, without any raid row → an
      ``econ_caravan_raids`` row (kind ``boarding``, status ``won``, winners = the placed attackers) and the caravan
      raid ``_pay_out`` (bales + escrow marks);
    * D1: ``boarding_marks_pct`` of each losing player's locked balance → the winning players (``split_even``; the
      remainder stays with the loser), one ``sea_boarding_loot`` op per loser (key ``boarding:b<id>:c<loser>``).
    Postponed (``busy``) while an economy run is running."""
    import caravan_raid_crud
    now = now or now_utc()
    boarding = db.get(models.SeaBoarding, int(boarding_id))
    if boarding is None or boarding.loot_done or boarding.status not in (oc.BOARDING_WON, oc.BOARDING_REPELLED):
        db.rollback()
        return LootResult("skipped")
    if _economy_running(db):
        db.rollback()
        return LootResult("busy")
    won = boarding.status == oc.BOARDING_WON
    groups = _groups(db, boarding_id)
    attackers, defenders = placed_sides(boarding, groups)
    attackers, defenders = _players(db, attackers), _players(db, defenders)
    winners, losers = (attackers, defenders) if won else (defenders, attackers)
    victim_id = int(boarding.victim_ship_id)
    deck = _decks(db, victim_id).get(victim_id)
    cargo = sorted(set(_ids(boarding.caravan_ids))) if won and winners else []
    db.rollback()
    result = LootResult("done")
    raid_params = caravan_raid_crud._params(db) if cargo else None
    try:
        C = models.EconCaravan
        caravans = []
        if cargo:
            caravans = sea_crud._locked(db.query(C).filter(C.id.in_(cargo)).order_by(C.id), db).all()
            caravans = [c for c in caravans if c.status == caravan_crud.STATUS_IN_TRANSIT
                        and c.sea_stage == caravan_crud.SEA_ABOARD and _i(c.sea_ship_id) == victim_id
                        and c.arrived_at is None and not _has_raid_row(db, c.id)]
        raids: List[Tuple["models.EconCaravanRaid", "models.EconCaravan"]] = []
        for caravan in caravans:
            raid = models.EconCaravanRaid(
                caravan_id=int(caravan.id), leader_character_id=int(boarding.initiator_character_id),
                is_group=len(winners) > 1, location_id=int(deck or boarding.zone_id),
                region_id=int(boarding.region_id) if boarding.region_id else None, status=caravan_raid_crud.STATUS_WON,
                attacker_ids=list(winners), kind=oc.CARAVAN_RAID_KIND_BOARDING, law_done=True,
                guards_despawned=True, faction_done=True, created_at=now, started_at=now, finished_at=now)
            try:
                with db.begin_nested():
                    db.add(raid)
                    db.flush()
            except IntegrityError:                     # another fight took this caravan meanwhile
                continue
            raids.append((raid, caravan))
        claimed = db.execute(text("UPDATE sea_boardings SET loot_done = 1 WHERE id = :id AND loot_done = 0 "
                                  "AND status IN (:w, :r)"),
                             {"id": int(boarding_id), "w": oc.BOARDING_WON, "r": oc.BOARDING_REPELLED})
        if (claimed.rowcount or 0) != 1:
            db.rollback()
            return LootResult("skipped")
        caravan_raid_crud._lock_characters(db, list(winners) + list(losers))       # ONE sorted characters lock
        for raid, caravan in raids:
            group_name = caravan_raid_crud._group_name(db, caravan.group_code)
            result.notices += caravan_raid_crud._pay_out(db, raid, caravan, winners, winners, group_name,
                                                         raid_params, now)
            result.raid_ids.append(int(raid.id))
        if winners and losers:
            result.marks, notices = _take_marks(db, boarding, winners, losers, won, now)
            result.notices += notices
        db.flush()
        db.commit()
    except Exception:
        db.rollback()
        raise
    law_notify.publish(result.notices)
    for raid_id in result.raid_ids:
        try:
            caravan_raid_crud.deliver_bales(db, raid_id, now)
        except Exception:
            db.rollback()
            logger.exception("boarding %s: bales of raid %s not delivered (the caravan pass retries)", boarding_id,
                             raid_id)
    logger.info("boarding %s loot: raids %s, marks %s (winners %s)", boarding_id, result.raid_ids, result.marks,
                winners)
    return result


def _take_marks(db: Session, boarding: "models.SeaBoarding", winners: Sequence[int], losers: Sequence[int],
                won: bool, now: datetime) -> Tuple[Dict[int, int], List[law_notify.Notice]]:
    """D1 inside the loot transaction (characters locked): one ``sea_boarding_loot`` op per loser."""
    params = sea_crud.load_params(db)
    pct = params.boarding_marks_pct
    taken: Dict[int, int] = {}
    gained: Dict[int, int] = {}
    for loser in sorted({int(c) for c in losers}):
        balance = _i(db.execute(text("SELECT currency_balance FROM characters WHERE id = :c"),
                                {"c": loser}).scalar())
        amount = oc.marks_take(balance, pct)
        shares = oc.split_even(amount, len(winners))
        if not shares or shares[0] <= 0:
            continue
        legs = [econ_ledger.Leg(econ_ledger.AccountRef.character(loser), econ_ledger.AccountRef.character(int(w)),
                                int(s)) for w, s in zip(winners, shares)]
        key = f"boarding:b{int(boarding.id)}:c{loser}"
        try:
            econ_ledger.post_operation(
                db, op_type=core.OP_SEA_BOARDING_LOOT, legs=legs, source_service=sea_crud.SOURCE_SERVICE,
                region_id=int(boarding.region_id) if boarding.region_id else None, idempotency_key=key,
                apply_tax=False, metadata={"sea_boarding_id": int(boarding.id), "loser_id": loser,
                                           "pirates_won": bool(won), "pct": str(pct)})
        except econ_ledger.DuplicateOperation:
            continue
        total = sum(shares)
        taken[loser] = total
        for w, s in zip(winners, shares):
            gained[int(w)] = gained.get(int(w), 0) + int(s)
        db.add(models.CharacterLog(character_id=loser, event_type=LOG_EVENT_TYPE,
                                   description=MSG_MARKS_LOST.format(marks=total),
                                   metadata_={"sea_boarding_id": int(boarding.id), "marks": -total}))
    for w, m in gained.items():
        db.add(models.CharacterLog(character_id=w, event_type=LOG_EVENT_TYPE, description=MSG_MARKS_WON.format(marks=m),
                                   metadata_={"sea_boarding_id": int(boarding.id), "marks": m}))
    a_ship, v_ship = int(boarding.attacker_ship_id), int(boarding.victim_ship_id)
    lose_ship, win_ship = (v_ship, a_ship) if won else (a_ship, v_ship)
    lose_ev, win_ev = (EV_BOARDING_WON, EV_BOARDING_FREE) if won else (EV_BOARDING, EV_BOARDING_REPELLED)
    notices: List[law_notify.Notice] = []
    users = sea_raid_crud._user_ids(db, list(taken) + list(gained))
    for cid, m in sorted(taken.items()):
        notices.append(sea_crud.notice(users.get(cid), MSG_MARKS_LOST.format(marks=m), cid, lose_ship, lose_ev,
                                       sea_boarding_id=int(boarding.id)))
    for cid, m in sorted(gained.items()):
        notices.append(sea_crud.notice(users.get(cid), MSG_MARKS_WON.format(marks=m), cid, win_ship, win_ev,
                                       sea_boarding_id=int(boarding.id)))
    return taken, notices


# =====================================================================================================================
# law (own transaction)
# =====================================================================================================================

def law_key(boarding_id: int, character_id: int) -> str:
    return f"law:piracy:b{int(boarding_id)}:{int(character_id)}"


def law_boarding(db: Session, boarding_id: int, now: Optional[datetime] = None) -> int:
    """Crime ``piracy`` (reported, ``piracy_wanted_points``) for every placed attacker of a decided boarding in the
    region of the victim's departure port (claims ``law_done``; commits; publishes the wanted notices). No region →
    no crime. Returns the crimes recorded."""
    import law_core
    import law_crud
    import shadow_crud
    now = now or now_utc()
    claimed = db.execute(text("UPDATE sea_boardings SET law_done = 1 WHERE id = :id AND law_done = 0 "
                              "AND status IN (:w, :r)"),
                         {"id": int(boarding_id), "w": oc.BOARDING_WON, "r": oc.BOARDING_REPELLED})
    if (claimed.rowcount or 0) != 1:
        db.rollback()
        return 0
    try:
        boarding = db.get(models.SeaBoarding, int(boarding_id))
        region_id = _i(boarding.region_id)
        exists = shadow_crud._region_exists(db, region_id)
        attackers = _players(db, placed_sides(boarding, _groups(db, boarding_id))[0])
        points = max(0, _i(sea_crud.load_params(db).piracy_wanted_points))
        changes = []
        count = 0
        if exists and points > 0 and attackers:
            law_settings = law_crud.load_settings(db)
            levels = law_crud.load_levels(db)
            for cid in attackers:
                crime = law_crud.register_crime(
                    db, crime_type=law_core.CRIME_PIRACY, character_id=cid, region_id=region_id, points=points,
                    event_key=law_key(boarding_id, cid), location_id=_i(boarding.departure_port_id) or None, now=now,
                    settings=law_settings, levels=levels, status=law_core.CRIME_REPORTED)
                if crime.crime is not None:
                    count += 1
                if crime.change is not None:
                    changes.append(crime.change)
        elif not exists:
            logger.warning("boarding %s: no region of the victim's departure port — no piracy crime", boarding_id)
        db.commit()
    except Exception:
        db.rollback()
        raise
    law_notify.publish_wanted_changes(changes)
    logger.info("boarding %s: piracy crimes %d in region %s for %s", boarding_id, count, region_id, attackers)
    return count


# =====================================================================================================================
# sea pass fallbacks
# =====================================================================================================================

def _tagged_battle(db: Session, group_id: int) -> Optional[int]:
    try:
        with db.begin_nested():
            value = db.execute(text("SELECT id FROM battles WHERE sea_boarding_id = :g ORDER BY id LIMIT 1"),
                               {"g": int(group_id)}).scalar()
    except DBAPIError:
        return None
    return int(value) if value is not None else None


def _expire_group(db: Session, group_id: int, now: datetime) -> bool:
    group = _lock_group(db, group_id)
    if group is None or group.status != oc.GROUP_STARTING:
        db.rollback()
        return False
    battle_id = _tagged_battle(db, group_id)
    if battle_id is not None:                     # the fight exists, only the update was lost: keep the group
        group.status, group.battle_id = oc.GROUP_FIGHTING, battle_id
        group.started_at = group.started_at or group.created_at
        if group.placed_attacker_ids is None:
            group.placed_attacker_ids = _ids(group.attacker_ids)
            group.placed_defender_ids = _ids(group.defender_ids)
        db.commit()
        logger.warning("boarding group %s: start update was lost — attached to battle %s", group_id, battle_id)
        return True
    db.rollback()
    _close_group(db, group_id, oc.GROUP_EXPIRED, now)
    logger.warning("boarding group %s: stuck in starting — expired", group_id)
    return True


def _poll_group(db: Session, group_id: int, now: datetime) -> bool:
    import battle_client
    group = db.get(models.SeaBoardingGroup, int(group_id))
    if group is None or group.status != oc.GROUP_FIGHTING:
        db.rollback()
        return False
    battle_id = group.battle_id
    db.rollback()
    if not battle_id:
        kwargs = dict(battle_id=None, winner_team=None, aborted=True)
    else:
        try:
            result = battle_client.get_battle_result(int(battle_id))
        except battle_client.BattleServiceError as exc:
            logger.warning("sea pass: battle %s of boarding group %s not polled: %s", battle_id, group_id, exc)
            return False
        if result == battle_client.BATTLE_NOT_FOUND:
            kwargs = dict(battle_id=int(battle_id), winner_team=None, aborted=True)
        elif isinstance(result, dict) and result.get("status") in FINISHED_BATTLE_STATUSES:
            kwargs = dict(battle_id=int(battle_id), winner_team=result.get("winner_team"),
                          aborted=bool(result.get("aborted")))
        else:
            return False
    return settle_group(db, group_id, now=now, **kwargs) in oc.GROUP_FINAL_STATUSES


def _each(factory: SessionFactory, sql: str, params: dict, action, what: str) -> int:
    db = factory()
    try:
        ids = _select_ids(db, sql, params)
    except DBAPIError:
        logger.warning("sea pass: boarding %s rows unreadable", what, exc_info=True)
        return 0
    finally:
        db.close()
    done = 0
    for row_id in ids:
        db = factory()
        try:
            if action(db, row_id):
                done += 1
        except Exception:
            db.rollback()
            logger.exception("sea pass: boarding %s of %s failed", what, row_id)
        finally:
            db.close()
    return done


def _in(prefix: str, values: Sequence[str]) -> Tuple[str, dict]:
    return (", ".join(f":{prefix}{i}" for i in range(len(values))),
            {f"{prefix}{i}": v for i, v in enumerate(values)})


def boarding_followups(factory: SessionFactory, now: Optional[datetime] = None) -> Dict[str, int]:
    """End of the sea pass (each step best effort): unstarted groups, stale ``starting`` groups (attach / expire),
    lost callbacks of ``fighting`` groups (poll), final groups with guards still spawned, boardings whose groups are
    all final, undone loot (skipped while an economy run is running) and law of decided boardings."""
    now = now or now_utc()
    stats = {"boarding_started": 0, "boarding_expired": 0, "boarding_polled": 0, "boarding_despawned": 0,
             "boarding_finalised": 0, "boarding_looted": 0, "boarding_law": 0}
    active_ph, active_params = _in("a", oc.BOARDING_ACTIVE_STATUSES)
    final_ph, final_params = _in("f", oc.GROUP_FINAL_STATUSES)
    stats["boarding_started"] = _each(
        factory, "SELECT DISTINCT boarding_id FROM sea_boarding_groups WHERE status = :s AND guard_mob_ids IS NULL "
                 "ORDER BY boarding_id LIMIT :n", {"s": oc.GROUP_STARTING},
        lambda db, bid: bool(start_boarding(db, bid, now).battles), "start")
    stats["boarding_expired"] = _each(
        factory, "SELECT id FROM sea_boarding_groups WHERE status = :s AND created_at <= :cut ORDER BY id LIMIT :n",
        {"s": oc.GROUP_STARTING, "cut": now - STALE_STARTING_AFTER},
        lambda db, gid: _expire_group(db, gid, now), "stale start")
    stats["boarding_polled"] = _each(
        factory, "SELECT id FROM sea_boarding_groups WHERE status = :s AND started_at <= :cut ORDER BY id LIMIT :n",
        {"s": oc.GROUP_FIGHTING, "cut": now - POLL_AFTER},
        lambda db, gid: _poll_group(db, gid, now), "poll")
    stats["boarding_despawned"] = _each(
        factory, f"SELECT id FROM sea_boarding_groups WHERE mobs_despawned = 0 AND status IN ({final_ph}) "
                 f"ORDER BY id LIMIT :n", final_params, despawn_group_mobs, "despawn")
    stats["boarding_finalised"] = _each(
        factory, f"SELECT id FROM sea_boardings WHERE status IN ({active_ph}) ORDER BY id LIMIT :n", active_params,
        lambda db, bid: finalize(db, bid, now) in oc.BOARDING_FINAL_STATUSES, "finalise")
    stats["boarding_looted"] = _each(
        factory, "SELECT id FROM sea_boardings WHERE loot_done = 0 AND status IN (:w, :r) ORDER BY id LIMIT :n",
        {"w": oc.BOARDING_WON, "r": oc.BOARDING_REPELLED},
        lambda db, bid: loot_boarding(db, bid, now).status == "done", "loot")
    stats["boarding_law"] = _each(
        factory, "SELECT id FROM sea_boardings WHERE law_done = 0 AND status IN (:w, :r) ORDER BY id LIMIT :n",
        {"w": oc.BOARDING_WON, "r": oc.BOARDING_REPELLED},
        lambda db, bid: law_boarding(db, bid, now) > 0, "law")
    return stats


# =====================================================================================================================
# P14 orchestration (called from the API in the threadpool)
# =====================================================================================================================

def board(db: Session, character_id: int, user_id: int, ship_id: int, target_ship_id: int,
          now: Optional[datetime] = None) -> dict:
    """P14: the start transaction (commits), the groups (HTTP), the response ``{boarding_id, battles, free_win}``.
    Every group refused because battle-service is down → 503; refused for another reason → 409 (boarding aborted,
    no crime, holds given back by the next pass)."""
    now = now or now_utc()
    try:
        start = begin_boarding(db, character_id, user_id, ship_id, target_ship_id, now)
        db.commit()
    except Exception:
        db.rollback()
        raise
    if start.free_win:
        law_notify.publish(start.notices)
        _after_final(db, start.boarding_id, now)
        return {"boarding_id": start.boarding_id, "battles": [], "free_win": True}
    report = start_boarding(db, start.boarding_id, now)
    if report.status == oc.BOARDING_ABORTED:
        down = any(g.error_status is None or g.error_status >= 500 or g.error_status == 404
                   for g in report.groups if g.status == oc.GROUP_ABORTED)
        detail = next((g.error_detail for g in report.groups if g.error_detail), None)
        raise SeaError(503, MSG_BS_DOWN) if down else SeaError(409, detail or MSG_FAILED)
    return {"boarding_id": start.boarding_id, "battles": [{"battle_id": b} for b in report.battles],
            "free_win": report.free_win}
