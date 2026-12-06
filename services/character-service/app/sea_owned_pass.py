"""FEAT-217 own player ships in the sea pass — sailing (sync SQLAlchemy; features/FEAT-217 §3.0 T6/T7, §3.1, §3.6,
§3.7 «Owned ships in the sea pass», D6, D7, D9).

The owner's orders (P9 «Отплыть», P10 «Курс», P11 «Встать в порт», P12 / P13 cargo) only validate and WRITE orders on
the locked ship row (T6); the sea pass (``sea_pass.process_ship`` → :func:`owned_tick`, ≤ 25 s) executes them through
the same code path as line ships:

* **departure** (:func:`depart_owned`, ``departs_at ≤ now``): owner on the deck, crew ≥ the class minimum, the wage of
  the hired NPC sailors (``sea_crew_wage`` → departure port treasury); the deck sweep is ``sea_pass.sweep_deck`` (owner
  and crew sail, tickets of trip ``k`` sail, stowaway roll, escorts of the hold sail, everyone else ashore, a missed
  ticket is burnt and paid to the owner — D7). A storm does not postpone an own ship (D6). The ship then idles in the
  port's sea zone;
* **captain check** (:func:`captain_check`): owner gone / off the deck / unconscious / jailed, or no order for
  ``owner_idle_minutes`` while idle (D9) → **autopilot** to the nearest port that accepts the ship, zone time ×
  ``autopilot_slow_mult``; a new owner order cancels it;
* **stepping**: ``sea_pass.step`` with the own-ship branches — a plain course ends in its zone (idle,
  :func:`course_done`), a path with a port ends at :func:`end_of_path` → :func:`dock_owned`;
* **docking** (:func:`dock_owned`): refused when the owner is wanted in any region of the port's country and the port
  is not a pirate haven (on autopilot only while another accepting port is reachable); otherwise the voyage ends —
  tickets to this port are paid out to the owner (``sea_owner_payout``), the others refunded (``sea_owner_refund``),
  ticket holders put ashore, the hold unloaded (freight → owner) / stranded.

Hull, sinking, restore (task #6, every ship kind — §3.A-2, §3.7 «Hull and sinking», T5): :func:`hull_tick` at the
start of ``sea_pass.process_ship`` — the **pending hull** of final attacks (monster / NPC pirate ``sea_raids`` per
``attack_key`` × lost / decided groups, boardings where the ship is the victim with ``hull_damage``), claimed by a
conditional UPDATE of ``hull_applied_at`` in the ship transaction (the hull is never written elsewhere; a docked line
ship / a sunk ship claims without damage), then :func:`sink_if_wrecked`; for a sunk ship the upkeep (cargo kept aboard
by a caravan raid, players a battle kept on the wreck) and :func:`restore_if_ready`. The storm hull is applied by
``sea_pass._zone_effects``; ``sea_pass.process_ship`` checks the wreck again after the movement.

Lock order (§3.6): ``sea_ships → sea_passes → econ_caravans → econ_caravan_escorts → sea_raids → sea_boardings →
characters (one sorted call) → econ_accounts``. Nothing here commits. Boarding is task #7, NPC pirates #8.
"""

import logging
import math
from datetime import datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

import activity_lock
import econ_core as core
import econ_ledger
import models
import sea_cargo
import sea_core
import sea_crud
import sea_owned
import sea_owned_core as oc
import sea_pass
import sea_weather
from sea_crud import SeaError, _i, now_utc

logger = logging.getLogger("character-service.sea_owned_pass")

EV_DEPART_REFUSED = "depart_refused"
EV_AUTOPILOT = "autopilot"
EV_DOCK_REFUSED = "dock_refused"
EV_COURSE_DONE = "course_done"
EV_WAGE_UNPAID = "wage_unpaid"        # FE §3.Z: error tone
EV_VOYAGE_PAID = "voyage_paid"        # FE §3.Z: success tone (the owner's ticket revenue at the end of a voyage)

MSG_CAPTAIN_OFF_DECK = "Капитан должен быть на палубе"
MSG_NO_CREW = "Не хватает команды: {n} из {m}"
MSG_WAGE = "Не хватает марок на жалованье матросам"
MSG_NO_SEA = "Из этого порта не выйти в море"
MSG_NOT_SAILING = "Корабль не в море"
MSG_SUNK = "Корабль затонул"
MSG_HELD = "На корабле идёт бой"
MSG_BOARDING = "Корабль в абордажном бою"
MSG_NOT_ADJACENT = "Туда отсюда не проплыть"
MSG_PORT_NOT_HERE = "Этого порта нет в текущей зоне"
MSG_PORT_REFUSES = "Порт не принимает: капитан в розыске"

MSG_AP_LEFT = "Капитан покинул палубу — команда ведёт корабль «{ship}» в «{port}»"
MSG_AP_IDLE = "Капитан молчит — команда ведёт корабль «{ship}» в «{port}»"
MSG_AP_REROUTE = "Порт «{port}» не принимает корабль «{ship}» — команда ведёт его в «{alt}»"
MSG_DOCK_REFUSED = "Порт «{port}» не принимает ваш корабль «{ship}»: капитан в розыске"

OWNER_MISSING = "owner_missing"       # sea_ships.blocked_reason of an own ship whose owner character is gone

# FEAT-217 task #6: hull, sinking, restore (FE §3.Z: ``sunk`` error tone with ``location_id``, ``ship_restored``)
EV_SUNK = "sunk"
EV_SHIP_RESTORED = "ship_restored"
EV_HULL = "hull"                      # pass stats only (no notice)
EV_WRECKED = "wrecked"                # pass stats: the hull reached 0 during the stepping (the sink follows)
EV_WRECK_LANDED = "wreck_landed"      # pass stats: players / cargo a fight kept on a wreck landed later

MSG_SUNK_ASHORE = "Корабль «{ship}» затонул — вас выбросило на берег в «{port}»"
MSG_SUNK_KO = ". Вы без сознания ({minutes} мин)"
MSG_SUNK_OWNER = ("Ваш корабль «{ship}» затонул. Восстановить его можно у Владельца порта в порту приписки "
                  "«{home}»")
MSG_SUNK_REFUND = "Корабль «{ship}» затонул — деньги за билет возвращены"
MSG_RESTORED = "Корабль «{ship}» восстановлен в «{port}»"

# the owner is «not on the deck» while one of these locks holds him (the brief: scroll / unconscious / jail)
OFF_DECK_REASONS = (activity_lock.REASON_UNCONSCIOUS, activity_lock.REASON_JAIL)


# =====================================================================================================================
# small reads
# =====================================================================================================================

def zone_minutes(ship: "models.SeaShip", params: "sea_crud.SeaParams") -> int:
    """Time per zone of an own ship: the class speed copied at purchase; × ``autopilot_slow_mult`` on autopilot."""
    base = max(1, _i(ship.zone_minutes))
    if not ship.autopilot:
        return base
    lo, hi = sea_core.AUTOPILOT_SLOW_MULT_RANGE
    mult = min(Decimal(hi), max(Decimal(lo), Decimal(str(params.autopilot_slow_mult or lo))))
    return max(1, int(math.ceil(Decimal(base) * mult)))


def haven_ids(db: Session, location_ids: Iterable[Optional[int]]) -> Set[int]:
    """Pirate havens among the ids (LS ``Locations.is_pirate_haven``; a missing column → no havens, T8)."""
    ids = sorted({int(i) for i in location_ids if i})
    if not ids:
        return set()
    ph, params = core.in_params("l", ids)
    rows = sea_crud._rows(db, f"SELECT id FROM Locations WHERE is_pirate_haven = 1 AND id IN ({ph})", params)
    return {int(r[0]) for r in rows or []}


def port_zones(db: Session, graph: "sea_crud.ZoneGraph") -> Dict[int, int]:
    """``{port_id: port sea zone}`` of every port whose zone is a live sea zone (plain read)."""
    rows = sea_crud._rows(db, "SELECT id, port_sea_zone_id FROM Locations WHERE is_port = 1 "
                              "AND port_sea_zone_id IS NOT NULL") or []
    return {int(r[0]): int(r[1]) for r in rows if r[1] is not None and int(r[1]) in graph.zone_ids}


def refused_ports(db: Session, owner_id: Optional[int], port_ids: Iterable[int],
                  now: Optional[datetime] = None) -> Set[int]:
    """Ports that refuse the owner's ship: not a haven and the owner is wanted in any region of the port's country
    (``law_crud.wanted_in_country``; cached per country). No owner → none."""
    ids = sorted({int(p) for p in port_ids if p})
    if not owner_id or not ids:
        return set()
    import law_crud  # local: law_crud imports most of the service
    havens = haven_ids(db, ids)
    settings = law_crud.load_settings(db)
    wanted: Dict[int, bool] = {}
    out: Set[int] = set()
    for pid in ids:
        if pid in havens:
            continue
        _region, country = econ_ledger.resolve_location(db, pid)
        if not country:
            continue
        if country not in wanted:
            wanted[country] = law_crud.wanted_in_country(db, int(owner_id), country, settings=settings, now=now)
        if oc.docking_refused(wanted[country], False):
            out.add(pid)
    return out


def port_refused(db: Session, owner_id: Optional[int], port_id: int, now: Optional[datetime] = None) -> bool:
    return int(port_id) in refused_ports(db, owner_id, [port_id], now)


def _owner(db: Session, ship: "models.SeaShip") -> Optional["models.Character"]:
    owner_id = _i(ship.owner_character_id)
    return db.get(models.Character, owner_id) if owner_id else None


def _user_id(db: Session, character_id) -> Optional[int]:
    row = sea_owned._names(db, [character_id]).get(_i(character_id))
    return row[1] if row is not None else None


def _owner_notice(db: Session, ship: "models.SeaShip", message: str, event: str, out, **data) -> None:
    owner_id = _i(ship.owner_character_id)
    if owner_id:
        out.notices.append(sea_crud.notice(_user_id(db, owner_id), message, owner_id, ship.id, event, **data))


def _clear_storm(ship: "models.SeaShip") -> None:
    ship.storm_extra_minutes = 0
    ship.storm_post_floor_id = None


def _idle(ship: "models.SeaShip", now: datetime) -> None:
    """The ship lies in its current zone and waits for an order."""
    ship.next_zone_at = None
    ship.next_port_id = None
    _clear_storm(ship)
    ship.updated_at = now


def in_boarding(db: Session, ship: "models.SeaShip") -> bool:
    return sea_crud.boarding_state(db, ship) is not None


def owner_off_deck(ship: "models.SeaShip", owner: Optional["models.Character"]) -> bool:
    if owner is None:
        return True
    if _i(owner.current_location_id) != int(ship.deck_location_id):
        return True
    return activity_lock.lock_for_character(owner)["reason"] in OFF_DECK_REASONS


# =====================================================================================================================
# the pass
# =====================================================================================================================

def owned_tick(db: Session, ship: "models.SeaShip", now: datetime, out, *, deck_ok: bool, cargo_moved: int) -> None:
    """One own ship in ``sea_pass.process_ship`` (ship locked; the hold release and the docked hold are done)."""
    if ship.status == sea_core.STATUS_DOCKED:
        if ship.is_active and _owner_exists(db, ship) is None:
            ship.is_active = False                       # §3.7: the owner is gone — the ship stays here, switched off
            ship.departs_at = None
            ship.blocked_reason = ship.blocked_reason or OWNER_MISSING
            ship.updated_at = now
            logger.warning("own ship %s: owner %s is gone — switched off", ship.id, ship.owner_character_id)
            return
        if ship.is_active and deck_ok and ship.departs_at is not None and ship.departs_at <= now and not cargo_moved:
            depart_owned(db, ship, now, out)
        return
    if ship.status != sea_core.STATUS_SAILING:
        return                                           # sunk: task #6
    if ship.hold_until is not None and ship.hold_until > now:
        return                                           # a fight on the deck holds the ship (FEAT-214 / boarding)
    params = sea_crud.load_params(db)
    captain_check(db, ship, now, params, out)
    if ship.next_zone_at is not None and ship.next_zone_at <= now:
        sea_pass.step(db, ship, now, out)


def _refuse_departure(db: Session, ship: "models.SeaShip", message: str, now: datetime, out,
                      event: str = EV_DEPART_REFUSED) -> bool:
    ship.departs_at = None
    ship.updated_at = now
    _owner_notice(db, ship, f"Корабль «{ship.name}» не отплыл: {message}", event, out)
    out.events.append(EV_DEPART_REFUSED)
    logger.info("own ship %s: departure refused — %s", ship.id, message)
    return False


def depart_owned(db: Session, ship: "models.SeaShip", now: datetime, out) -> bool:
    """Departure of trip ``k = trip_no + 1`` of a locked, docked, active own ship (no commit). A refusal clears
    ``departs_at`` and tells the owner (the order must be repeated)."""
    params = sea_crud.load_params(db)
    port_id = _i(ship.docked_port_id)
    owner_id = _i(ship.owner_character_id)
    graph = sea_crud.zone_graph(db)
    info = sea_crud.location_infos(db, [port_id]).get(port_id) if port_id else None
    if info is None or not info.port_zone_id or int(info.port_zone_id) not in graph.zone_ids:
        return _refuse_departure(db, ship, MSG_NO_SEA, now, out)
    if in_boarding(db, ship):
        return False                                     # wait until the boarding is over (departs_at kept)
    k = sea_crud.next_trip(ship)
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    cargo = sea_cargo.board(db, ship, now, out)          # hold → escorts → ONE characters lock (deck ∪ escorts)
    players = {int(ch.id): ch for ch in cargo.players}
    owner = players.get(owner_id) if owner_id else None
    if owner is None or activity_lock.lock_for_character(owner)["reason"] in OFF_DECK_REASONS:
        return _refuse_departure(db, ship, MSG_CAPTAIN_OFF_DECK, now, out)
    min_crew = sea_owned.min_crew_of(sea_owned.class_of(db, ship))
    crew_ids = {int(p.character_id) for p in sea_owned.crew_passes(passes)} - {owner_id}
    crew_aboard = sum(1 for cid in crew_ids if cid in players)
    npc = _i(ship.npc_sailors)
    if not oc.crew_ok(True, crew_aboard, npc, min_crew):
        return _refuse_departure(db, ship, MSG_NO_CREW.format(n=oc.crew_count(True, crew_aboard, npc), m=min_crew),
                                 now, out)
    wage = oc.wage_total(npc, params.npc_sailor_wage)
    if wage > 0:
        balance = econ_ledger.lock_characters(db, [owner_id]).get(owner_id, 0)   # re-lock of a held row
        if balance < wage:
            return _refuse_departure(db, ship, MSG_WAGE, now, out, EV_WAGE_UNPAID)
        try:
            econ_ledger.post_operation(
                db, op_type=core.OP_SEA_CREW_WAGE,
                legs=[econ_ledger.Leg(econ_ledger.AccountRef.character(owner_id),
                                      econ_ledger.treasury_for_location(db, port_id), wage)],
                source_service=sea_crud.SOURCE_SERVICE, location_id=port_id,
                idempotency_key=f"ship:s{int(ship.id)}:wage:t{k}",
                metadata={"ship_id": int(ship.id), "trip": k, "npc_sailors": npc,
                          "wage": _i(params.npc_sailor_wage)})
        except econ_ledger.DuplicateOperation:
            pass

    sailing = sea_pass.sweep_deck(db, ship, k, port_id, port_id, False, passes, cargo, params, now, out)

    zone = int(info.port_zone_id)
    ship.status = sea_core.STATUS_SAILING
    ship.trip_no = k
    ship.next_stop_index = None
    ship.next_port_id = None
    ship.leg_path = [zone]
    ship.leg_pos = 0
    ship.current_zone_id = zone
    ship.next_zone_at = None
    ship.last_port_id = port_id
    ship.docked_port_id = None
    ship.departs_at = None
    ship.blocked_reason = None
    ship.storm_hold_since = None
    ship.hold_until = None
    _clear_storm(ship)
    ship.npc_sailors = 0
    ship.autopilot = False
    ship.last_order_at = now
    ship.updated_at = now
    db.flush()

    locs = sea_crud.location_infos(db, [port_id, ship.voyage_port_id])
    port_name = sea_pass._name(locs, port_id)
    voyage = f" — рейс до «{sea_pass._name(locs, ship.voyage_port_id)}»" if ship.voyage_port_id else ""
    for ch in sailing:
        text_ = f"Корабль «{ship.name}» вышел из «{port_name}»{voyage}"
        if int(ch.id) == owner_id:
            text_ += ". Задайте курс на мостике"
        out.notices.append(sea_crud.notice(ch.user_id, text_, ch.id, ship.id, sea_pass.EV_DEPARTED))
    out.events.append(sea_pass.EV_DEPARTED)
    logger.info("own ship %s departed (trip %s) from %s, voyage %s, %d aboard, wage %s, %d put ashore", ship.id, k,
                port_id, ship.voyage_port_id, len(sailing), wage, len(out.ashore))
    return True


# =====================================================================================================================
# captain check, autopilot
# =====================================================================================================================

def captain_check(db: Session, ship: "models.SeaShip", now: datetime, params: "sea_crud.SeaParams", out) -> bool:
    """A sailing own ship without a captain at the helm goes on autopilot (§3.7, D9). True = engaged now."""
    if ship.autopilot:
        return False
    owner = _owner(db, ship)
    if owner_off_deck(ship, owner):
        message = MSG_AP_LEFT
    else:
        idle_minutes = sea_core.clamp(params.owner_idle_minutes, sea_core.OWNER_IDLE_MINUTES_RANGE)
        if ship.next_zone_at is not None or (ship.last_order_at is not None
                                             and now - ship.last_order_at < timedelta(minutes=idle_minutes)):
            return False
        message = MSG_AP_IDLE
    return engage_autopilot(db, ship, now, params, out, message, owner_id=int(owner.id) if owner else None)


def _accepting_route(db: Session, ship: "models.SeaShip", owner_id: Optional[int],
                     now: datetime) -> Tuple[Optional[int], List[int], bool]:
    """``(port, path, accepted)`` — the nearest port by sea that accepts the ship (fallback: the nearest port of any
    kind, ``accepted`` False)."""
    graph = sea_crud.zone_graph(db)
    ports = port_zones(db, graph)
    accept = set(ports) - refused_ports(db, owner_id, ports.keys(), now)
    port, path = oc.nearest_port(graph.adj, ship.current_zone_id, ports, accept)
    return port, path, port is not None and port in accept


def _owner_exists(db: Session, ship: "models.SeaShip") -> Optional[int]:
    owner = _owner(db, ship)
    return int(owner.id) if owner is not None else None


def engage_autopilot(db: Session, ship: "models.SeaShip", now: datetime, params: "sea_crud.SeaParams", out,
                     message: str, *, owner_id: Optional[int] = None) -> bool:
    port, path, _accepted = _accepting_route(db, ship, owner_id, now)
    if port is None or not path:
        logger.warning("own ship %s: autopilot has no reachable port from zone %s", ship.id, ship.current_zone_id)
        return False
    ship.autopilot = True
    ship.next_port_id = int(port)
    ship.leg_path = [int(z) for z in path]
    ship.leg_pos = 0
    ship.next_zone_at = now + timedelta(minutes=zone_minutes(ship, params))
    _clear_storm(ship)
    ship.updated_at = now
    db.flush()
    port_name = sea_pass._name(sea_crud.location_infos(db, [port]), port)
    text_ = message.format(ship=ship.name, port=port_name)
    deck_ids = {int(ch.id) for ch in sea_crud.deck_players(db, ship, lock=False)}
    sea_pass._deck_notice(db, ship, text_, EV_AUTOPILOT, out)
    if owner_id and owner_id not in deck_ids:            # the owner left the deck: he is told too
        _owner_notice(db, ship, text_, EV_AUTOPILOT, out)
    out.events.append(EV_AUTOPILOT)
    logger.info("own ship %s: autopilot to port %s via %s", ship.id, port, path)
    return True


# =====================================================================================================================
# stepping hooks (called from sea_pass.step)
# =====================================================================================================================

def course_done(ship: "models.SeaShip") -> bool:
    """A plain course (no port to dock at) ends when the ship enters the last zone of its path: it idles there,
    ready for the next order. True = stop the stepping loop."""
    path = ship.leg_path if isinstance(ship.leg_path, list) else []
    if ship.next_port_id or not path or _i(ship.leg_pos) < len(path) - 1:
        return False
    ship.next_zone_at = None
    _clear_storm(ship)
    return True


def end_of_path(db: Session, ship: "models.SeaShip", now: datetime, out) -> None:
    """The end of the path of a sailing own ship: in the zone of the target port → :func:`dock_owned`; a target
    elsewhere (drift) → the path is re-laid; no target → idle."""
    port = _i(ship.next_port_id)
    if not port:
        _idle(ship, now)
        out.events.append(EV_COURSE_DONE)
        return
    info = sea_crud.location_infos(db, [port]).get(port)
    graph = sea_crud.zone_graph(db)
    if info is None or not info.is_port or not info.port_zone_id or int(info.port_zone_id) not in graph.zone_ids:
        logger.warning("own ship %s: target port %s is gone", ship.id, port)
        _idle(ship, now)
        ship.autopilot = False                           # re-engaged by the captain check if nobody steers
        return
    if int(info.port_zone_id) != _i(ship.current_zone_id):
        found, path = oc.nearest_port(graph.adj, ship.current_zone_id, {port: int(info.port_zone_id)})
        if found != port or not path:
            _idle(ship, now)
            ship.autopilot = False
            return
        ship.leg_path = [int(z) for z in path]
        ship.leg_pos = 0
        ship.next_zone_at = now + timedelta(minutes=zone_minutes(ship, sea_crud.load_params(db)))
        ship.updated_at = now
        return
    dock_owned(db, ship, port, now, out)


def dock_owned(db: Session, ship: "models.SeaShip", port: int, now: datetime, out) -> bool:
    """Dock a locked sailing own ship at ``port`` (its zone is the current one). True = docked."""
    owner_id = _owner_exists(db, ship)
    locs = sea_crud.location_infos(db, [port])
    port_name = sea_pass._name(locs, port)
    if owner_id and port_refused(db, owner_id, port, now):
        if ship.autopilot:
            alt, path, accepted = _accepting_route(db, ship, owner_id, now)
            if accepted and alt is not None and int(alt) != int(port) and path:
                ship.next_port_id = int(alt)
                ship.leg_path = [int(z) for z in path]
                ship.leg_pos = 0
                ship.next_zone_at = now + timedelta(minutes=zone_minutes(ship, sea_crud.load_params(db)))
                ship.updated_at = now
                alt_name = sea_pass._name(sea_crud.location_infos(db, [alt]), alt)
                sea_pass._deck_notice(db, ship, MSG_AP_REROUTE.format(port=port_name, ship=ship.name, alt=alt_name),
                                      EV_DOCK_REFUSED, out)
                out.events.append(EV_DOCK_REFUSED)
                return False
            logger.info("own ship %s: no accepting port reachable — the crew docks at %s anyway", ship.id, port)
        else:
            ship.leg_path = [int(ship.current_zone_id)] if ship.current_zone_id else None
            ship.leg_pos = 0
            _idle(ship, now)
            _owner_notice(db, ship, MSG_DOCK_REFUSED.format(port=port_name, ship=ship.name), EV_DOCK_REFUSED, out)
            out.events.append(EV_DOCK_REFUSED)
            return False
    _dock_and_settle(db, ship, port, owner_id, now, out)
    return True


def _dock_and_settle(db: Session, ship: "models.SeaShip", port: int, owner_id: Optional[int], now: datetime,
                     out) -> None:
    """The docked state + the end of the voyage: hold (unload / strand), tickets (payout / refund), passengers
    ashore. Lock order: passes → caravans → escorts → characters (owner ∪ ticket holders ∪ deck, one sorted call) →
    accounts."""
    trip = _i(ship.trip_no)
    deck = int(ship.deck_location_id)
    info = sea_crud.location_infos(db, [port]).get(int(port))
    ship.status = sea_core.STATUS_DOCKED
    ship.docked_port_id = int(port)
    ship.next_port_id = None
    ship.next_stop_index = None
    ship.current_zone_id = int(info.port_zone_id) if info is not None and info.port_zone_id else ship.current_zone_id
    ship.leg_path = None
    ship.leg_pos = 0
    ship.next_zone_at = None
    ship.last_port_id = int(port)
    ship.departs_at = None
    if ship.is_active:
        ship.blocked_reason = None
    ship.hold_until = None
    ship.storm_hold_since = None
    _clear_storm(ship)
    ship.autopilot = False
    ship.last_order_at = now
    ship.updated_at = now
    db.flush()

    passes = sea_crud.active_passes(db, ship.id, lock=True)
    tickets = [p for p in passes if p.kind == sea_core.KIND_TICKET and _i(p.first_trip) <= trip]
    ended = [p for p in passes if p.kind == sea_core.KIND_STOWAWAY and _i(p.last_trip) <= trip]
    lock_ids = [int(p.character_id) for p in tickets] + ([owner_id] if owner_id else [])
    sea_cargo.dock_cargo(db, ship, now, out, voyage_end=True, extra_ids=lock_ids)
    chars = {int(ch.id): ch for ch in sea_cargo.lock_characters(db, lock_ids, deck)}
    owner_ok = bool(owner_id) and owner_id in chars

    payout_ids, _refund_ids = oc.ticket_settlement(tickets, port)
    payout_set = set(payout_ids) if owner_ok else set()
    paid = 0
    port_name = sea_pass._name(sea_crud.location_infos(db, [port]), port)
    landed: Set[int] = set()
    for p in tickets:
        cid = int(p.character_id)
        ch = chars.get(cid)
        if int(p.id) in payout_set:
            if sea_owned.payout_owner_ticket(db, p, owner_id, now):
                paid += _i(p.fare)
            p.status, p.ended_at = sea_core.PASS_COMPLETED, now
            msg = f"Корабль «{ship.name}» прибыл в «{port_name}» — вы сошли на берег"
        else:
            moved = sea_crud.refund_pass(db, p, now)
            msg = (f"Корабль «{ship.name}» встал в «{port_name}», а не в порт вашего билета — "
                   + ("деньги за билет возвращены, " if moved else "") + "вы сошли на берег")
        if ch is not None and _i(ch.current_location_id) == deck and cid not in landed \
                and not sea_pass.in_battle(db, cid):
            sea_pass._ashore(db, out, ch, int(port), True, deck, msg, now)
            landed.add(cid)
        user_id = ch.user_id if ch is not None else _user_id(db, cid)
        out.notices.append(sea_crud.notice(user_id, msg, cid, ship.id, sea_pass.EV_ARRIVED, pass_id=int(p.id),
                                           location_id=int(port) if cid in landed else None))
    for p in ended:
        p.status, p.ended_at = sea_core.PASS_COMPLETED, now
    ship.voyage_port_id = None
    if not owner_id:
        ship.is_active = False                           # the owner is gone: the ship stays here, switched off
        ship.blocked_reason = ship.blocked_reason or OWNER_MISSING
    db.flush()

    for ch in sea_crud.deck_players(db, ship, lock=False):
        if int(ch.id) in landed:
            continue
        msg = f"Корабль «{ship.name}» встал в порт «{port_name}»"
        event = sea_pass.EV_ARRIVED
        if owner_id and int(ch.id) == owner_id and paid > 0:
            msg += f". Выручка за билеты: {paid}"
            event = EV_VOYAGE_PAID
        out.notices.append(sea_crud.notice(ch.user_id, msg, ch.id, ship.id, event, paid=paid))
    if owner_id and paid > 0 and _i(chars[owner_id].current_location_id) != deck:
        _owner_notice(db, ship, f"Корабль «{ship.name}» встал в порт «{port_name}». Выручка за билеты: {paid}",
                      EV_VOYAGE_PAID, out, paid=paid)
    out.events.append(sea_pass.EV_ARRIVED)
    logger.info("own ship %s docked at %s (trip %s): %d tickets, paid %s, %d landed", ship.id, port, trip,
                len(tickets), paid, len(landed))


# =====================================================================================================================
# hull, sinking, restore (task #6; every ship kind — line ships too, §3.A-2)
# =====================================================================================================================

def hull_tick(db: Session, ship: "models.SeaShip", now: datetime, out) -> None:
    """Start of ``sea_pass.process_ship`` (ship locked, deck present): pending hull → sink; a sunk ship: upkeep of the
    wreck and the restore when it is due."""
    params = sea_crud.load_params(db)
    apply_pending_hull(db, ship, now, params, out)
    if ship.status == oc.STATUS_SUNK:
        wreck_upkeep(db, ship, now, params, out)
        restore_if_ready(db, ship, now, out)
        return
    sink_if_wrecked(db, ship, now, out, params)


# ---------------------------------------------------------------------------------------------------- pending hull

def _pending_attacks(db: Session, ship_id: int) -> Dict[str, List[Tuple[str, str]]]:
    """``{attack_key: [(kind, status)]}`` of the ship's monster / NPC pirate attacks whose hull is not applied yet
    and whose every group row is final (plain read; a missing 056 column → none)."""
    try:
        with db.begin_nested():
            rows = (db.query(models.SeaRaid.attack_key, models.SeaRaid.kind, models.SeaRaid.status)
                    .filter(models.SeaRaid.ship_id == int(ship_id), models.SeaRaid.hull_applied_at.is_(None))
                    .order_by(models.SeaRaid.id).all())
    except DBAPIError:
        return {}
    by_key: Dict[str, List[Tuple[str, str]]] = {}
    for key, kind, status in rows:
        by_key.setdefault(str(key), []).append((kind or oc.RAID_KIND_MONSTER, status))
    return {k: v for k, v in by_key.items() if all(s in sea_core.RAID_FINAL_STATUSES for _k, s in v)}


def _pending_boardings(db: Session, ship_id: int) -> List[Tuple[int, int]]:
    """``[(boarding_id, hull_damage)]`` — final boardings of the ship as the victim with an unapplied damage
    (plain read; no 056 table → none). Task #7 fills ``hull_damage`` when the pirates win."""
    try:
        with db.begin_nested():
            rows = (db.query(models.SeaBoarding.id, models.SeaBoarding.hull_damage)
                    .filter(models.SeaBoarding.victim_ship_id == int(ship_id),
                            models.SeaBoarding.status.in_(oc.BOARDING_FINAL_STATUSES),
                            models.SeaBoarding.hull_damage > 0,
                            models.SeaBoarding.hull_applied_at.is_(None))
                    .order_by(models.SeaBoarding.id).all())
    except DBAPIError:
        return []
    return [(int(r[0]), _i(r[1])) for r in rows]


def attack_hull_damage(ship: "models.SeaShip", rows: Sequence[Tuple[str, str]],
                       params: "sea_crud.SeaParams") -> int:
    """Damage of one final attack: ``hull_monster_pct`` (kind ``monster``) / ``hull_pirate_pct`` (kind ``pirate``) of
    ``hull_max`` × lost / decided groups (aborted / expired ignored; nothing decided → 0). A pirate plunder without a
    fight (task #8: a single ``lost`` row) = the full share."""
    lost = sum(1 for _k, s in rows if s == sea_core.RAID_LOST)
    decided = lost + sum(1 for _k, s in rows if s == sea_core.RAID_WON)
    if lost <= 0 or decided <= 0:
        return 0
    kind = rows[0][0] if rows else oc.RAID_KIND_MONSTER
    pct = params.hull_pirate_pct if kind == oc.RAID_KIND_PIRATE else params.hull_monster_pct
    return oc.hull_damage(_i(ship.hull_max), pct, Fraction(lost, decided))


def apply_pending_hull(db: Session, ship: "models.SeaShip", now: datetime, params: "sea_crud.SeaParams",
                       out=None) -> int:
    """T5: claim (conditional UPDATE of ``hull_applied_at``) and apply the damage of every final attack / boarding of
    the locked ship. Lock order: passes → hold caravans → sea_raids → sea_boardings. A sunk ship, or a docked line ship
    (repaired for free in port), claims without damage. Returns the damage applied."""
    attacks = _pending_attacks(db, ship.id)
    boardings = _pending_boardings(db, ship.id)
    if not attacks and not boardings:
        return 0
    sea_crud.active_passes(db, ship.id, lock=True)
    sea_cargo._lock_caravans(db, ship)
    total = 0
    for key, rows in attacks.items():
        claimed = db.execute(text(
            "UPDATE sea_raids SET hull_applied_at = :now WHERE ship_id = :s AND attack_key = :k "
            "AND hull_applied_at IS NULL"), {"now": now, "s": int(ship.id), "k": key})
        if (claimed.rowcount or 0) > 0:
            total += attack_hull_damage(ship, rows, params)
    for boarding_id, damage in boardings:
        claimed = db.execute(text(
            "UPDATE sea_boardings SET hull_applied_at = :now WHERE id = :b AND hull_applied_at IS NULL"),
            {"now": now, "b": int(boarding_id)})
        if (claimed.rowcount or 0) > 0:
            total += max(0, int(damage))
    ignored = ship.status == oc.STATUS_SUNK or (not sea_crud.is_owned(ship) and ship.status == sea_core.STATUS_DOCKED)
    if total <= 0 or ignored:
        if total > 0:
            logger.info("sea ship %s: pending hull damage %s ignored (%s)", ship.id, total, ship.status)
        return 0
    before = _i(ship.hull)
    ship.hull = max(0, before - total)
    ship.updated_at = now
    db.flush()
    if out is not None:
        out.events.append(EV_HULL)
    logger.info("sea ship %s: hull %s -> %s (%d attacks, %d boardings)", ship.id, before, ship.hull, len(attacks),
                len(boardings))
    return before - _i(ship.hull)


# ---------------------------------------------------------------------------------------------------------- sinking

def wreck_target(db: Session, ship: "models.SeaShip") -> Tuple[Optional[int], bool]:
    """``(port, is_fallback)`` where the wreck's survivors wash ashore: the docked port; else the nearest port by sea
    zones from the current zone (any port — refusals do not matter); else ``sea_crud.landing_target``."""
    if ship.status == sea_core.STATUS_DOCKED and ship.docked_port_id \
            and _i(ship.docked_port_id) in sea_crud.location_infos(db, [ship.docked_port_id]):
        return _i(ship.docked_port_id), False
    if ship.current_zone_id:
        graph = sea_crud.zone_graph(db)
        port, _path = oc.nearest_port(graph.adj, ship.current_zone_id, port_zones(db, graph))
        if port is not None:
            return int(port), False
    return sea_crud.landing_target(db, ship)


def _ko_minutes(params: "sea_crud.SeaParams") -> int:
    return sea_core.clamp(params.sink_ko_minutes, sea_core.SINK_KO_MINUTES_RANGE)


def wash_ashore(db: Session, ship: "models.SeaShip", players: Sequence["models.Character"], target: Optional[int],
                fallback: bool, now: datetime, params: "sea_crud.SeaParams", out) -> List[int]:
    """Every (locked) deck player not in a battle → ``put_ashore(target)`` + unconscious ``sink_ko_minutes`` (only
    extended, never shortened; ``house_room_id`` cleared by ``put_ashore``). Returns the ids kept aboard by a
    battle (the next passes land them)."""
    deck = int(ship.deck_location_id)
    minutes = _ko_minutes(params)
    until = now + timedelta(minutes=minutes)
    port_name = sea_pass._name(sea_crud.location_infos(db, [target]), target) if target else "—"
    kept: List[int] = []
    for ch in players:
        if ch.is_npc or _i(ch.current_location_id) != deck:
            continue
        if sea_pass.in_battle(db, ch.id):
            kept.append(int(ch.id))
            continue
        if target is None:
            logger.error("sea ship %s sank: nowhere to put character %s ashore", ship.id, ch.id)
            kept.append(int(ch.id))
            continue
        message = MSG_SUNK_ASHORE.format(ship=ship.name, port=port_name)
        if minutes > 0:
            message += MSG_SUNK_KO.format(minutes=minutes)
        sea_pass._ashore(db, out, ch, int(target), not fallback, deck, message, now)
        if minutes > 0 and (ch.unconscious_until is None or ch.unconscious_until < until):
            ch.unconscious_until = until
        out.notices.append(sea_crud.notice(ch.user_id, message, ch.id, ship.id, EV_SUNK, location_id=int(target)))
    db.flush()
    return kept


def sink_if_wrecked(db: Session, ship: "models.SeaShip", now: datetime, out,
                    params: Optional["sea_crud.SeaParams"] = None) -> bool:
    """``hull ≤ 0`` → :func:`sink` (a sunk ship / a docked line ship never). True = sunk now."""
    if ship.status not in (sea_core.STATUS_DOCKED, sea_core.STATUS_SAILING) or _i(ship.hull) > 0:
        return False
    if ship.status == sea_core.STATUS_DOCKED and not sea_crud.is_owned(ship):
        return False                                     # a line ship in port is repaired at the next docking
    sink(db, ship, now, out, params or sea_crud.load_params(db))
    return True


def sink(db: Session, ship: "models.SeaShip", now: datetime, out, params: "sea_crud.SeaParams") -> None:
    """§3.7 sinking of the locked ship (no commit). Everyone on the deck not in a battle washes ashore at
    :func:`wreck_target`, unconscious; the hold goes down (``sea_cargo.sink_hold``); every active ticket is refunded
    (own ship: ``sea_owner_refund`` out of ``sea_escrow``; line ship: ``sea_refund``), other passes complete; the ship
    becomes ``sunk`` (own: restored when the owner pays; line: free after ``restore_hours``). Lock order: passes →
    caravans → escorts → characters (deck ∪ escorts ∪ ticket holders ∪ owner, one sorted call) → accounts."""
    deck = int(ship.deck_location_id)
    owned = sea_crud.is_owned(ship)
    target, fallback = wreck_target(db, ship)
    sink_no = _i(ship.sink_count) + 1
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    caravans, escorts = sea_cargo.lock_hold_to_sink(db, ship)
    tickets = [p for p in passes if p.kind == sea_core.KIND_TICKET]
    owner_id = _owner_exists(db, ship) if owned else None
    lock_ids = [cid for ids in escorts.values() for cid in ids] + [int(p.character_id) for p in tickets]
    if owner_id:
        lock_ids.append(owner_id)
    chars = {int(ch.id): ch for ch in sea_cargo.lock_characters(db, lock_ids, deck)}
    on_deck = [ch for ch in chars.values() if not ch.is_npc and _i(ch.current_location_id) == deck]
    on_deck.sort(key=lambda ch: int(ch.id))
    aboard = {int(ch.id) for ch in on_deck}
    kept = wash_ashore(db, ship, on_deck, target, fallback, now, params, out)
    sea_cargo.sink_hold(db, ship, caravans, escorts, chars, target, sink_no, now, out, keep_ids=kept)

    # passes: tickets refunded (accounts last), crew / sailor / stowaway passes end
    for p in passes:
        if p.status != sea_core.PASS_ACTIVE:
            continue
        if p.kind != sea_core.KIND_TICKET:
            p.status, p.ended_at = sea_core.PASS_COMPLETED, now
            continue
        moved = sea_crud.refund_pass(db, p, now)
        cid = int(p.character_id)
        if moved:
            ch = chars.get(cid)
            out.notices.append(sea_crud.notice(ch.user_id if ch is not None else _user_id(db, cid),
                                               MSG_SUNK_REFUND.format(ship=ship.name), cid, ship.id, "refund",
                                               pass_id=int(p.id)))

    # the wreck
    ship.status = oc.STATUS_SUNK
    ship.sunk_at = now
    ship.sink_count = sink_no
    ship.hull = 0
    ship.last_port_id = int(target) if target else ship.last_port_id     # landing_target of the wreck's upkeep
    ship.docked_port_id = None
    ship.current_zone_id = None
    ship.next_port_id = None
    ship.next_stop_index = None
    ship.leg_path = None
    ship.leg_pos = 0
    ship.next_zone_at = None
    ship.departs_at = None
    ship.hold_until = None
    ship.storm_hold_since = None
    _clear_storm(ship)
    ship.autopilot = False
    if owned:
        ship.voyage_port_id = None
        ship.npc_sailors = 0
        ship.restore_ready_at = None                     # the owner pays the restore at the home port (P4)
    else:
        hours = sea_core.clamp(params.restore_hours, sea_core.RESTORE_HOURS_RANGE)
        ship.restore_ready_at = now + timedelta(hours=hours)
    ship.updated_at = now
    db.flush()
    if owned and owner_id and owner_id not in aboard:
        home = _i(ship.home_port_id)
        home_name = sea_pass._name(sea_crud.location_infos(db, [home]), home) if home else "—"
        _owner_notice(db, ship, MSG_SUNK_OWNER.format(ship=ship.name, home=home_name), EV_SUNK, out)
    out.events.append(EV_SUNK)
    logger.warning("sea ship %s (%s) sank (#%s): %d washed ashore at %s, %d kept by a battle, %d caravans lost, "
                   "%d tickets refunded", ship.id, ship.kind, sink_no, len(aboard) - len(kept), target, len(kept),
                   len(caravans), len(tickets))


def wreck_upkeep(db: Session, ship: "models.SeaShip", now: datetime, params: "sea_crud.SeaParams", out) -> None:
    """A sunk ship, every pass: caravans a caravan raid kept aboard go down now, players a battle kept on the wreck
    wash ashore (unconscious) once free (FEAT-214 §3.9 inactive-ship sweep, extended to ``sunk``)."""
    deck = int(ship.deck_location_id)
    has_cargo = sea_cargo.cargo_aboard(db, ship.id) > 0
    if not has_cargo and not sea_pass._free_players(db, deck):
        return
    target, fallback = sea_crud.landing_target(db, ship)
    caravans: List["models.EconCaravan"] = []
    escorts: Dict[int, List[int]] = {}
    if has_cargo:
        sea_crud.active_passes(db, ship.id, lock=True)
        caravans, escorts = sea_cargo.lock_hold_to_sink(db, ship)
    chars = {int(ch.id): ch for ch in sea_cargo.lock_characters(
        db, [cid for ids in escorts.values() for cid in ids], deck)}
    on_deck = sorted((ch for ch in chars.values() if not ch.is_npc and _i(ch.current_location_id) == deck),
                     key=lambda ch: int(ch.id))
    kept = wash_ashore(db, ship, on_deck, target, fallback, now, params, out)
    if caravans:
        sea_cargo.sink_hold(db, ship, caravans, escorts, chars, target, max(1, _i(ship.sink_count)), now, out,
                            keep_ids=kept)
    if len(on_deck) > len(kept) or caravans:
        out.events.append(EV_WRECK_LANDED)
        logger.info("sea ship %s (sunk): %d landed from the wreck, %d caravans went down", ship.id,
                    len(on_deck) - len(kept), len(caravans))


# ---------------------------------------------------------------------------------------------------------- restore

def restore_if_ready(db: Session, ship: "models.SeaShip", now: datetime, out) -> bool:
    """A sunk ship whose ``restore_ready_at`` has come: docked again with a full hull — an own ship at its home port
    (paid by the owner, P4), a line ship at its first stop (free). The port gone → stays sunk (logged, retried)."""
    if ship.status != oc.STATUS_SUNK or ship.restore_ready_at is None or ship.restore_ready_at > now:
        return False
    owned = sea_crud.is_owned(ship)
    if owned:
        port = _i(ship.home_port_id)
    else:
        stops = sea_crud.load_stops(db, ship.id)
        port = int(stops[0].port_location_id) if stops else 0
    info = sea_crud.location_infos(db, [port]).get(port) if port else None
    if info is None or not info.port_zone_id:
        logger.warning("sea ship %s: restore due, but the port %s is gone — stays sunk", ship.id, port or None)
        return False
    ship.status = sea_core.STATUS_DOCKED
    ship.docked_port_id = port
    ship.last_port_id = port
    ship.current_zone_id = int(info.port_zone_id)
    ship.next_port_id = None
    ship.next_stop_index = None
    ship.leg_path = None
    ship.leg_pos = 0
    ship.next_zone_at = None
    ship.hold_until = None
    ship.storm_hold_since = None
    _clear_storm(ship)
    ship.autopilot = False
    ship.hull = _i(ship.hull_max)
    ship.sunk_at = None
    ship.restore_ready_at = None
    if owned:
        ship.departs_at = None
        ship.last_order_at = now
    else:                                                # the admin «first stop» state (sea_admin.update_ship)
        ship.stop_index = 0
        ship.direction = sea_core.DIRECTION_FORWARD
        ship.departs_at = now + timedelta(minutes=max(1, _i(ship.boarding_minutes))) if ship.is_active else None
        if ship.is_active:
            ship.blocked_reason = None
    ship.updated_at = now
    db.flush()
    port_name = sea_pass._name(sea_crud.location_infos(db, [port]), port)
    if owned:
        _owner_notice(db, ship, MSG_RESTORED.format(ship=ship.name, port=port_name), EV_SHIP_RESTORED, out)
    out.events.append(EV_SHIP_RESTORED)
    logger.info("sea ship %s (%s) restored at %s", ship.id, ship.kind, port)
    return True


# =====================================================================================================================
# owner orders (P9–P13): validate + write on the locked ship row, the pass executes (T6)
# =====================================================================================================================

def _order_context(db: Session, character_id: int, user_id: int, ship_id: int):
    sea_owned.require_owned_available(db)
    character = sea_crud.require_owner(db, character_id, user_id)
    ship = sea_owned._own_ship(db, ship_id, character_id, lock=True)
    return ship, character


def _require_at_helm(ship: "models.SeaShip", character: "models.Character") -> None:
    if owner_off_deck(ship, character):
        raise SeaError(409, MSG_CAPTAIN_OFF_DECK)


def _require_sailing(db: Session, ship: "models.SeaShip", now: datetime) -> None:
    if ship.status == oc.STATUS_SUNK:
        raise SeaError(409, MSG_SUNK)
    if ship.status != sea_core.STATUS_SAILING or not ship.current_zone_id:
        raise SeaError(409, MSG_NOT_SAILING)
    if ship.hold_until is not None and ship.hold_until > now:
        raise SeaError(409, MSG_HELD)
    if in_boarding(db, ship):
        raise SeaError(409, MSG_BOARDING)


def request_departure(db: Session, character_id: int, user_id: int, ship_id: int,
                      now: Optional[datetime] = None) -> "sea_owned.OwnedResult":
    """P9 (no commit): «Отплыть» — the next sea pass takes the ship out (re-checked there)."""
    now = now or now_utc()
    ship, character = _order_context(db, character_id, user_id, ship_id)
    if ship.status == oc.STATUS_SUNK:
        raise SeaError(409, MSG_SUNK)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, sea_owned.MSG_NOT_DOCKED)
    if not ship.is_active:
        raise SeaError(409, sea_crud.MSG_SHIP_OFF)
    if ship.departs_at is not None:
        return sea_owned.OwnedResult(ship, [])           # already ordered (idempotent)
    graph = sea_crud.zone_graph(db)
    info = sea_crud.location_infos(db, [ship.docked_port_id]).get(_i(ship.docked_port_id))
    if info is None or not info.port_zone_id or int(info.port_zone_id) not in graph.zone_ids:
        raise SeaError(409, MSG_NO_SEA)
    _require_at_helm(ship, character)
    if in_boarding(db, ship):
        raise SeaError(409, MSG_BOARDING)
    passes = sea_crud.active_passes(db, ship.id)
    deck = int(ship.deck_location_id)
    crew = sea_owned._names(db, [p.character_id for p in sea_owned.crew_passes(passes)])
    crew_aboard = sum(1 for cid, row in crew.items() if cid != int(character.id) and _i(row[2]) == deck)
    min_crew = sea_owned.min_crew_of(sea_owned.class_of(db, ship))
    npc = _i(ship.npc_sailors)
    if not oc.crew_ok(True, crew_aboard, npc, min_crew):
        raise SeaError(409, MSG_NO_CREW.format(n=oc.crew_count(True, crew_aboard, npc), m=min_crew))
    wage = oc.wage_total(npc, sea_crud.load_params(db).npc_sailor_wage)
    balance = _i(character.currency_balance)
    if wage > balance:
        raise sea_crud._insufficient(db, wage, balance)
    ship.departs_at = now
    ship.last_order_at = now
    ship.updated_at = now
    db.flush()
    logger.info("own ship %s: departure ordered by %s", ship.id, character.id)
    return sea_owned.OwnedResult(ship, [])


def set_course(db: Session, character_id: int, user_id: int, ship_id: int, zone_id: int,
               now: Optional[datetime] = None) -> "sea_owned.OwnedResult":
    """P10 (no commit): sail to a neighbouring sea zone. Cancels the autopilot and any port target. A stormy current
    zone makes the move slower (``storm_extra``)."""
    now = now or now_utc()
    ship, character = _order_context(db, character_id, user_id, ship_id)
    _require_sailing(db, ship, now)
    _require_at_helm(ship, character)
    graph = sea_crud.zone_graph(db)
    current = int(ship.current_zone_id)
    if int(zone_id) not in {int(z) for z in graph.adj.get(current, [])} or int(zone_id) not in graph.zone_ids:
        raise SeaError(409, MSG_NOT_ADJACENT)
    params = sea_crud.load_params(db)
    ship.autopilot = False
    minutes = zone_minutes(ship, params)
    extra = 0
    if sea_weather.weather_available(db) and sea_weather.storm_at(db, current, now) is not None:
        extra = sea_core.storm_extra(minutes, params.storm_slow_mult)
    ship.leg_path = [current, int(zone_id)]
    ship.leg_pos = 0
    ship.next_zone_at = now + timedelta(minutes=minutes + extra)
    ship.next_port_id = None
    _clear_storm(ship)
    ship.last_order_at = now
    ship.updated_at = now
    db.flush()
    return sea_owned.OwnedResult(ship, [])


def order_dock(db: Session, character_id: int, user_id: int, ship_id: int, port_id: int,
               now: Optional[datetime] = None) -> "sea_owned.OwnedResult":
    """P11 (no commit): «Встать в порт» — a port of the current zone; the pass docks (refusal pre-checked)."""
    now = now or now_utc()
    ship, character = _order_context(db, character_id, user_id, ship_id)
    _require_sailing(db, ship, now)
    _require_at_helm(ship, character)
    info = sea_crud.location_infos(db, [port_id]).get(int(port_id))
    if info is None or not info.is_port or not info.port_zone_id or int(info.port_zone_id) != int(ship.current_zone_id):
        raise SeaError(409, MSG_PORT_NOT_HERE)
    if port_refused(db, int(character.id), int(port_id), now):
        raise SeaError(409, MSG_PORT_REFUSES)
    ship.autopilot = False
    ship.next_port_id = int(port_id)
    ship.leg_path = [int(ship.current_zone_id)]
    ship.leg_pos = 0
    ship.next_zone_at = now
    _clear_storm(ship)
    ship.last_order_at = now
    ship.updated_at = now
    db.flush()
    return sea_owned.OwnedResult(ship, [])


def _docked_for_cargo(ship: "models.SeaShip") -> None:
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, sea_owned.MSG_NOT_DOCKED)
    if not ship.is_active:
        raise SeaError(409, sea_crud.MSG_SHIP_OFF)


def take_cargo(db: Session, character_id: int, user_id: int, ship_id: int, caravan_id: int,
               now: Optional[datetime] = None) -> "sea_owned.CrewResult":
    """P12 (no commit): take a caravan waiting here for the voyage's port into the hold."""
    now = now or now_utc()
    ship, _character = _order_context(db, character_id, user_id, ship_id)
    _docked_for_cargo(ship)
    if not ship.voyage_port_id:
        raise SeaError(409, sea_owned.MSG_NO_VOYAGE)
    out = sea_owned._outcome(ship, now)
    sea_cargo.take_owned(db, ship, caravan_id, now, out)
    ship.updated_at = now
    db.flush()
    return sea_owned.CrewResult(ship, out)


def release_cargo(db: Session, character_id: int, user_id: int, ship_id: int, caravan_id: int,
                  now: Optional[datetime] = None) -> "sea_owned.CrewResult":
    """P13 (no commit): put a caravan of the hold back on this pier (it has not sailed yet)."""
    now = now or now_utc()
    ship, _character = _order_context(db, character_id, user_id, ship_id)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, sea_owned.MSG_NOT_DOCKED)
    out = sea_owned._outcome(ship, now)
    sea_cargo.release_owned(db, ship, caravan_id, now, out)
    ship.updated_at = now
    db.flush()
    return sea_owned.CrewResult(ship, out)
