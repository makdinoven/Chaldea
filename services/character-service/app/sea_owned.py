"""FEAT-217 own player ships — shipyard, owner settings, passengers and crew (sync SQLAlchemy; features/FEAT-217
§3.0 T1/T2/T6/T7, §3.1, §3.5–§3.8; player HTTP in ``sea_owned_api``, pure rules in ``sea_owned_core``).

* the «Владелец порта» NPC context (role ``port_owner``, alive, in a port, the player next to him);
* P1 shipyard view, P2 purchase (deck = an orphan deck of the player-deck region or a new LS location, created over
  HTTP BEFORE the transaction — T1), P3 repair, P4 restore after sinking;
* P5 «my ships» (``OwnedShipOut``), P7 voyage settings (destination / ticket price / hired NPC sailors), P8 dismissal;
* P15 the passenger card of an own ship in port, P16 ticket (fare held in ``sea_escrow``), P17 / P18 crew join / leave
  (an open ``sailor`` pass, ``last_trip = OPEN_TRIP``);
* ledger helpers of own-ship tickets: :func:`payout_owner_ticket` (used by the sea pass at the end of a voyage) and the
  ``sea_escrow`` sub-invariant :func:`escrow_expected`. Refunds go through ``sea_crud.refund_pass`` (owner branch).

Lock order (§3.6): ``sea_ships → sea_passes → characters (asc, one sorted call) → econ_accounts``. The purchase locks
only the buyer (the ship row is a fresh INSERT). Nothing here commits; notices are returned for the caller to publish
after the commit; deck landings return a ``sea_pass.ShipOutcome`` for ``sea_pass.after_commit``.
"""

import calendar
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from sqlalchemy import inspect as sa_inspect, text
from sqlalchemy.orm import Session

import account_links  # FEAT-239
import activity_lock
import econ_core as core
import econ_ledger
import law_notify
import models
import sea_core
import sea_crud
import sea_owned_core as oc
from sea_crud import SeaError, _i, now_utc

logger = logging.getLogger("character-service.sea_owned")

OWNED_TABLES = ("sea_ship_classes", "sea_boardings")

MSG_PORT_OWNER_NOT_FOUND = "Владелец порта не найден"
MSG_NOT_AT_PORT_OWNER = "Нужно находиться рядом с Владельцем порта"
MSG_PORT_OWNER_NOT_IN_PORT = "Владелец порта должен стоять в порту"
MSG_GATE_CLOSED = "Нужен пост-намерение «Диалог с НПС» с Владельцем порта"
MSG_GATE_UNAVAILABLE = "Не удалось проверить обращение к Владельцу порта, попробуйте позже"
MSG_CLASS_NOT_FOUND = "Класс корабля не найден"
MSG_CLASS_INACTIVE = "Корабли этого класса сейчас не продаются"
MSG_BAD_NAME = "Название корабля — от 2 до 40 символов, без HTML"
MSG_SALES_CLOSED = "Продажа кораблей сейчас закрыта"
MSG_LIMIT = "Больше кораблей вам не продадут: предел — {n}"
MSG_NO_CLASSES = "Владельцу порта сейчас нечего продать"
MSG_SHIPYARD_CLOSED = "Верфь временно закрыта"
MSG_OWNED_NOT_FOUND = "Корабль не найден"
MSG_NOT_SHIP_OWNER = "Это не ваш корабль"
MSG_HULL_FULL = "Корабль цел — чинить нечего"
MSG_NOT_HERE = "Корабль стоит не в этом порту"
MSG_NOT_SUNK = "Корабль не затонул"
MSG_NOT_HOME_PORT = "Восстановить корабль можно только в порту приписки"
MSG_RESTORING = "Корабль уже восстанавливается"
MSG_NOT_DOCKED = "Корабль не в порту"
MSG_DEPARTING = "Корабль уже отчаливает — менять рейс поздно"
MSG_VOYAGE_NOT_PORT = "Порт назначения не найден или не выходит к морю"
MSG_VOYAGE_SAME = "Корабль уже стоит в этом порту"
MSG_VOYAGE_UNREACHABLE = "До этого порта не доплыть по морю"
MSG_NPC_SAILORS_MAX = "Нанять можно не больше {n} матросов-НПС"
MSG_NOT_CREW = "Этот персонаж не в вашей команде"
MSG_NO_VOYAGE = "Капитан ещё не объявил рейс"
MSG_OWNER_SELF = "Это ваш корабль"
MSG_IN_CREW = "Вы в команде этого корабля"
MSG_NOT_IN_CREW = "Вы не в команде этого корабля"
MSG_NOT_AT_SHIP = "Нужно находиться в порту, где стоит корабль"
MSG_SHIP_NOT_HERE = "Корабль стоит не здесь"
MSG_NO_CREW_PLACES = "На этом корабле нет мест для команды"


# =====================================================================================================================
# availability, classes, small reads
# =====================================================================================================================

_available_cache = {"ok": False}


def owned_available(db: Session) -> bool:
    """The FEAT-217 tables exist (056 applied). A positive answer is cached for the process."""
    if _available_cache["ok"]:
        return True
    if not sea_crud.sea_available(db):
        return False
    try:
        names = set(sa_inspect(db.get_bind()).get_table_names())
    except Exception:  # noqa: BLE001 — an inspector failure means «not available», never a 500
        logger.exception("own-ship tables check failed")
        return False
    ok = all(t in names for t in OWNED_TABLES)
    if ok:
        _available_cache["ok"] = True
    return ok


def require_owned_available(db: Session) -> None:
    if not owned_available(db):
        raise SeaError(503, sea_crud.MSG_UNAVAILABLE)


def class_rows(db: Session, *, active_only: bool = True) -> List["models.SeaShipClass"]:
    q = db.query(models.SeaShipClass)
    if active_only:
        q = q.filter(models.SeaShipClass.is_active.is_(True))
    return q.order_by(models.SeaShipClass.sort_order, models.SeaShipClass.id).all()


def class_of(db: Session, ship: "models.SeaShip") -> Optional["models.SeaShipClass"]:
    return db.get(models.SeaShipClass, int(ship.class_id)) if ship.class_id else None


def min_crew_of(cls: Optional["models.SeaShipClass"]) -> int:
    """Live minimum crew of the class (a missing class → 1, §3.3)."""
    return max(1, _i(cls.min_crew)) if cls is not None else 1


def _names(db: Session, ids) -> Dict[int, Tuple[Optional[str], Optional[int], Optional[int]]]:
    """``{character_id: (name, user_id, current_location_id)}`` (plain read)."""
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    rows = (db.query(models.Character.id, models.Character.name, models.Character.user_id,
                     models.Character.current_location_id).filter(models.Character.id.in_(ids)).all())
    return {int(r[0]): (r[1], r[2], r[3]) for r in rows}


def _ref(locs: Dict[int, "sea_crud.LocInfo"], location_id) -> Optional[dict]:
    if not location_id:
        return None
    info = locs.get(int(location_id))
    return {"id": int(location_id), "name": info.name if info is not None else None}


def _loc_name(db: Session, location_id) -> str:
    if not location_id:
        return "—"
    info = sea_crud.location_infos(db, [location_id]).get(int(location_id))
    return (info.name if info is not None else None) or "—"


def owned_ships_of(db: Session, character_id: int) -> List["models.SeaShip"]:
    return (db.query(models.SeaShip).filter(models.SeaShip.kind == oc.KIND_OWNED,
                                            models.SeaShip.owner_character_id == int(character_id))
            .order_by(models.SeaShip.id).all())


def is_crew_pass(p: "models.SeaPass") -> bool:
    """The open sailor pass of an own ship's crew member (T2)."""
    return p.kind == sea_core.KIND_SAILOR and p.status == sea_core.PASS_ACTIVE and _i(p.last_trip) >= oc.OPEN_TRIP


def crew_passes(passes: Sequence["models.SeaPass"]) -> List["models.SeaPass"]:
    return [p for p in passes if is_crew_pass(p)]


def tickets_for(passes: Sequence["models.SeaPass"], trip: int) -> List["models.SeaPass"]:
    return [p for p in passes if p.kind == sea_core.KIND_TICKET and p.status == sea_core.PASS_ACTIVE
            and sea_core.covers(p.first_trip, p.last_trip, trip)]


def _epoch_minute(now: datetime) -> int:
    return calendar.timegm(now.utctimetuple()) // 60


# =====================================================================================================================
# the «Владелец порта» context
# =====================================================================================================================

@dataclass(frozen=True)
class PortOwnerContext:
    character_id: int
    user_id: int
    npc_id: int
    location_id: int          # the port where the NPC stands


def resolve_port_owner(db: Session, npc_id: int, character_id: int, user_id: int) -> PortOwnerContext:
    """Owner + player, the NPC exists / role ``port_owner`` / alive / conscious, the character stands next to him,
    the NPC stands in a port (409 otherwise). Raises SeaError."""
    require_owned_available(db)
    character = sea_crud.require_owner(db, character_id, user_id)
    npc = db.query(models.Character).filter(models.Character.id == int(npc_id)).first()
    if npc is None or not npc.is_npc or npc.npc_role != oc.PORT_OWNER_ROLE or npc.npc_status == sea_crud.NPC_DEAD \
            or npc.current_location_id is None \
            or activity_lock.lock_for_character(npc)["reason"] == activity_lock.REASON_UNCONSCIOUS:
        raise SeaError(404, MSG_PORT_OWNER_NOT_FOUND)
    if character.current_location_id is None or int(character.current_location_id) != int(npc.current_location_id):
        raise SeaError(400, MSG_NOT_AT_PORT_OWNER)
    info = sea_crud.location_infos(db, [npc.current_location_id]).get(int(npc.current_location_id))
    if info is None or not info.is_port:
        raise SeaError(409, MSG_PORT_OWNER_NOT_IN_PORT)
    return PortOwnerContext(int(character.id), int(user_id), int(npc.id), int(npc.current_location_id))


def require_npc_tier(db: Session, ctx: PortOwnerContext) -> None:
    import reputation_crud
    reputation_crud.require_npc_tier(db, ctx.character_id, ctx.npc_id)


def _recheck_presence(db: Session, ctx: PortOwnerContext, character: "models.Character") -> None:
    """The NPC / the player may have moved since the context was resolved (write transactions)."""
    npc = db.get(models.Character, ctx.npc_id)
    if npc is None or npc.current_location_id is None or int(npc.current_location_id) != ctx.location_id \
            or character.current_location_id is None or int(character.current_location_id) != ctx.location_id:
        raise SeaError(400, MSG_NOT_AT_PORT_OWNER)


# =====================================================================================================================
# P1 shipyard view
# =====================================================================================================================

def _buy_refusal(db: Session, character: "models.Character", params: "sea_crud.SeaParams",
                 owned_count: int) -> Optional[str]:
    lock_text = sea_crud._lock_text(character)
    if lock_text:
        return lock_text
    if _i(params.owner_max_ships) <= 0:
        return MSG_SALES_CLOSED
    if owned_count >= _i(params.owner_max_ships):
        return MSG_LIMIT.format(n=_i(params.owner_max_ships))
    return None


def _repair_cost_here(ship: "models.SeaShip", cls, port_id: int) -> Optional[int]:
    if ship.status != sea_core.STATUS_DOCKED or _i(ship.docked_port_id) != int(port_id) \
            or _i(ship.hull) >= _i(ship.hull_max):
        return None
    return oc.repair_cost(ship.hull, ship.hull_max, _i(cls.repair_price_per_point) if cls is not None else 0)


def _restore_cost_here(ship: "models.SeaShip", cls, port_id: int, params) -> Optional[int]:
    if ship.status != oc.STATUS_SUNK or _i(ship.home_port_id) != int(port_id) or ship.restore_ready_at is not None:
        return None
    return oc.restore_cost(_i(cls.price) if cls is not None else 0, params.restore_pct)


def shipyard_view(db: Session, ctx: PortOwnerContext, now: Optional[datetime] = None) -> dict:
    params = sea_crud.load_params(db)
    character = db.get(models.Character, ctx.character_id)
    classes = class_rows(db)
    mine = owned_ships_of(db, ctx.character_id)
    reason = _buy_refusal(db, character, params, len(mine)) or (MSG_NO_CLASSES if not classes else None)
    my_ships = []
    for ship in mine:
        cls = class_of(db, ship)
        repair = _repair_cost_here(ship, cls, ctx.location_id)
        restore = _restore_cost_here(ship, cls, ctx.location_id, params)
        here = (ship.status == sea_core.STATUS_DOCKED and _i(ship.docked_port_id) == ctx.location_id) \
            or (ship.status == oc.STATUS_SUNK and _i(ship.home_port_id) == ctx.location_id)
        my_ships.append({
            "id": int(ship.id), "name": ship.name, "class_name": cls.name if cls is not None else None,
            "status": ship.status, "hull": _i(ship.hull), "hull_max": _i(ship.hull_max), "here": bool(here),
            "repair_cost": repair, "restore_cost": restore, "restore_ready_at": ship.restore_ready_at,
        })
    return {
        "npc_id": ctx.npc_id,
        "port": {"id": ctx.location_id, "name": _loc_name(db, ctx.location_id)},
        "classes": [{"id": int(c.id), "code": c.code, "name": c.name, "price": _i(c.price), "hull_max": _i(c.hull_max),
                     "capacity": _i(c.capacity), "crew_slots": _i(c.crew_slots), "min_crew": _i(c.min_crew),
                     "cargo_capacity": _i(c.cargo_capacity), "zone_minutes": _i(c.zone_minutes)} for c in classes],
        "my_ships": my_ships,
        "can_buy": reason is None,
        "reason": reason,
        "balance": _i(character.currency_balance),
    }


# =====================================================================================================================
# P2 purchase (T1)
# =====================================================================================================================

def deck_region_id(db: Session, params: Optional["sea_crud.SeaParams"] = None) -> Optional[int]:
    """Where decks of bought ships live: ``sea_settings.player_deck_region_id``; unset → the region of the deck of the
    lowest-id ship; no ship → None (the shipyard is closed)."""
    params = params or sea_crud.load_params(db)
    if params.player_deck_region_id:
        return int(params.player_deck_region_id)
    row = db.query(models.SeaShip.deck_location_id).order_by(models.SeaShip.id).first()
    if row is None:
        return None
    region_id, _country = econ_ledger.resolve_location(db, int(row[0]))
    return int(region_id) if region_id else None


SQL_ORPHAN_DECK = """
SELECT l.id FROM Locations l LEFT JOIN Districts d ON d.id = l.district_id
WHERE (l.region_id = :r OR (l.region_id IS NULL AND d.region_id = :r))
  AND COALESCE(l.is_port, 0) = 0 AND COALESCE(l.is_sea_zone, 0) = 0
  AND NOT EXISTS (SELECT 1 FROM sea_ships s WHERE s.deck_location_id = l.id)
  AND NOT EXISTS (SELECT 1 FROM LocationNeighbors n WHERE n.location_id = l.id OR n.neighbor_id = l.id)
  AND NOT EXISTS (SELECT 1 FROM arrow_neighbors a WHERE a.location_id = l.id)
  AND NOT EXISTS (SELECT 1 FROM characters c WHERE c.current_location_id = l.id)
  AND NOT EXISTS (SELECT 1 FROM Locations ch WHERE ch.parent_id = l.id)
ORDER BY l.id LIMIT 1
"""


def find_orphan_deck(db: Session, region_id: int) -> Optional[int]:
    """An orphan deck of the player-deck region: a plain location bound to no ship, without transitions / arrows /
    children, nobody standing there (T1). Tolerant: a read failure → None (a new deck is created)."""
    rows = sea_crud._rows(db, SQL_ORPHAN_DECK, {"r": int(region_id)})
    return int(rows[0][0]) if rows else None


@dataclass
class PurchasePlan:
    class_id: int
    name: str
    price: int
    region_id: int
    orphan_id: Optional[int]
    image_url: Optional[str]


def prepare_purchase(db: Session, ctx: PortOwnerContext, class_id: int, raw_name: str) -> PurchasePlan:
    """Read-only pre-checks of P2 (class → name → limit → lock → balance → deck region / orphan). Raises SeaError."""
    params = sea_crud.load_params(db)
    cls = db.get(models.SeaShipClass, int(class_id))
    if cls is None:
        raise SeaError(404, MSG_CLASS_NOT_FOUND)
    if not cls.is_active:
        raise SeaError(409, MSG_CLASS_INACTIVE)
    name = oc.clean_ship_name(raw_name)
    if name is None:
        raise SeaError(400, MSG_BAD_NAME)
    character = db.get(models.Character, ctx.character_id)
    reason = _buy_refusal(db, character, params, len(owned_ships_of(db, ctx.character_id)))
    if reason:
        raise SeaError(409, reason)
    price, balance = _i(cls.price), _i(character.currency_balance)
    if balance < price:
        raise sea_crud._insufficient(db, price, balance)
    region_id = deck_region_id(db, params)
    if not region_id:
        logger.warning("shipyard: no player-deck region (set sea_settings.player_deck_region_id)")
        raise SeaError(503, MSG_SHIPYARD_CLOSED)
    return PurchasePlan(int(cls.id), name, price, int(region_id), find_orphan_deck(db, region_id),
                        cls.deck_image_url or None)


@dataclass
class OwnedResult:
    ship: "models.SeaShip"
    notices: List[law_notify.Notice] = field(default_factory=list)


def buy_ship(db: Session, ctx: PortOwnerContext, plan: PurchasePlan, deck_location_id: int,
             now: Optional[datetime] = None) -> OwnedResult:
    """P2 transaction (no commit): buyer locked → re-checks → ship INSERT → ``ship_purchase`` (buyer → port treasury,
    taxed). A failure rolls back; the deck stays an orphan for the next purchase (T1)."""
    now = now or now_utc()
    require_owned_available(db)
    params = sea_crud.load_params(db)
    character = sea_crud._lock_character(db, ctx.character_id)
    _recheck_presence(db, ctx, character)
    cls = db.get(models.SeaShipClass, plan.class_id)
    if cls is None:
        raise SeaError(404, MSG_CLASS_NOT_FOUND)
    if not cls.is_active:
        raise SeaError(409, MSG_CLASS_INACTIVE)
    reason = _buy_refusal(db, character, params, len(owned_ships_of(db, ctx.character_id)))
    if reason:
        raise SeaError(409, reason)
    if sea_crud.ship_by_deck(db, deck_location_id) is not None:
        raise SeaError(409, sea_crud.MSG_RETRY)
    price, balance = _i(cls.price), _i(character.currency_balance)
    if balance < price:
        raise sea_crud._insufficient(db, price, balance)
    port = ctx.location_id
    ship = models.SeaShip(
        name=plan.name, captain_npc_id=None, deck_location_id=int(deck_location_id),
        capacity=_i(cls.capacity), crew_slots=_i(cls.crew_slots), zone_minutes=max(1, _i(cls.zone_minutes)),
        fare_base=0, fare_per_zone=0, is_loop=False, is_active=True, status=sea_core.STATUS_DOCKED, stop_index=0,
        direction=sea_core.DIRECTION_FORWARD, trip_no=0, docked_port_id=port, departs_at=None,
        created_at=now, updated_at=now, cargo_capacity=_i(cls.cargo_capacity),
        kind=oc.KIND_OWNED, owner_character_id=int(character.id), class_id=int(cls.id), home_port_id=port,
        hull_max=_i(cls.hull_max), hull=_i(cls.hull_max), guard_count=0, npc_sailors=0, voyage_port_id=None,
        ticket_price=0, autopilot=False, sink_count=0)
    db.add(ship)
    db.flush()
    if price > 0:
        try:
            econ_ledger.post_operation(
                db, op_type=core.OP_SHIP_PURCHASE,
                legs=[econ_ledger.Leg(econ_ledger.AccountRef.character(character.id),
                                      econ_ledger.treasury_for_location(db, port), price)],
                source_service=sea_crud.SOURCE_SERVICE, location_id=port, idempotency_key=f"ship:s{int(ship.id)}:buy",
                metadata={"ship_id": int(ship.id), "class_id": int(cls.id), "class_code": cls.code})
        except econ_ledger.InsufficientFunds:
            raise sea_crud._insufficient(db, price, balance)
    port_name = _loc_name(db, port)
    message = f"Вы купили корабль «{ship.name}» ({cls.name}) — порт приписки «{port_name}»"
    sea_crud._log(db, character.id, f"Купил корабль «{ship.name}»", ship_id=int(ship.id), class_id=int(cls.id),
                  price=price, port_id=port)
    db.flush()
    return OwnedResult(ship, [sea_crud.notice(character.user_id, message, character.id, ship.id, "ship_bought")])


# =====================================================================================================================
# P3 repair / P4 restore
# =====================================================================================================================

def _own_ship(db: Session, ship_id: int, character_id: int, *, lock: bool) -> "models.SeaShip":
    ship = sea_crud.get_ship(db, ship_id, lock=lock)
    if ship is None or not sea_crud.is_owned(ship):
        raise SeaError(404, MSG_OWNED_NOT_FOUND)
    if ship.owner_character_id is None or int(ship.owner_character_id) != int(character_id):
        raise SeaError(403, MSG_NOT_SHIP_OWNER)
    return ship


def _charge(db: Session, character: "models.Character", op_type: str, amount: int, port_id: int, key: str,
            metadata: dict) -> None:
    balance = _i(character.currency_balance)
    if amount <= 0:
        return
    if balance < amount:
        raise sea_crud._insufficient(db, amount, balance)
    try:
        econ_ledger.post_operation(
            db, op_type=op_type,
            legs=[econ_ledger.Leg(econ_ledger.AccountRef.character(character.id),
                                  econ_ledger.treasury_for_location(db, port_id), int(amount))],
            source_service=sea_crud.SOURCE_SERVICE, location_id=int(port_id), idempotency_key=key, metadata=metadata)
    except econ_ledger.InsufficientFunds:
        raise sea_crud._insufficient(db, amount, balance)


def repair_ship(db: Session, ctx: PortOwnerContext, ship_id: int, now: Optional[datetime] = None) -> OwnedResult:
    """P3 (no commit): ship locked → owner → docked here → damaged → owner locked → ``ship_repair`` (taxed, port
    treasury) → full hull. A second request sees a full hull (409)."""
    now = now or now_utc()
    require_owned_available(db)
    ship = _own_ship(db, ship_id, ctx.character_id, lock=True)
    if ship.status != sea_core.STATUS_DOCKED or _i(ship.docked_port_id) != ctx.location_id:
        raise SeaError(409, MSG_NOT_HERE)
    if _i(ship.hull) >= _i(ship.hull_max):
        raise SeaError(409, MSG_HULL_FULL)
    cls = class_of(db, ship)
    hull_before = _i(ship.hull)
    cost = oc.repair_cost(hull_before, ship.hull_max, _i(cls.repair_price_per_point) if cls is not None else 0)
    character = sea_crud._lock_character(db, ctx.character_id)
    _recheck_presence(db, ctx, character)
    _charge(db, character, core.OP_SHIP_REPAIR, cost, ctx.location_id,
            f"ship:s{int(ship.id)}:repair:{hull_before}:{_i(ship.sink_count)}:{_epoch_minute(now)}",
            {"ship_id": int(ship.id), "hull_before": hull_before, "hull_max": _i(ship.hull_max)})
    ship.hull = _i(ship.hull_max)
    ship.updated_at = now
    message = f"Корабль «{ship.name}» отремонтирован" + (f" за {cost}" if cost > 0 else "")
    sea_crud._log(db, character.id, message, ship_id=int(ship.id), cost=cost, hull_before=hull_before)
    db.flush()
    return OwnedResult(ship, [sea_crud.notice(character.user_id, message, character.id, ship.id, "ship_repaired")])


def restore_ship(db: Session, ctx: PortOwnerContext, ship_id: int, now: Optional[datetime] = None) -> OwnedResult:
    """P4 (no commit): a sunk ship at its home port, restore not paid yet → ``ship_restore`` (taxed, home-port
    treasury) → ``restore_ready_at = now + restore_hours`` (the sea pass brings it back)."""
    now = now or now_utc()
    require_owned_available(db)
    params = sea_crud.load_params(db)
    ship = _own_ship(db, ship_id, ctx.character_id, lock=True)
    if ship.status != oc.STATUS_SUNK:
        raise SeaError(409, MSG_NOT_SUNK)
    if _i(ship.home_port_id) != ctx.location_id:
        raise SeaError(409, MSG_NOT_HOME_PORT)
    if ship.restore_ready_at is not None:
        raise SeaError(409, MSG_RESTORING)
    cls = class_of(db, ship)
    cost = oc.restore_cost(_i(cls.price) if cls is not None else 0, params.restore_pct)
    character = sea_crud._lock_character(db, ctx.character_id)
    _recheck_presence(db, ctx, character)
    _charge(db, character, core.OP_SHIP_RESTORE, cost, ctx.location_id,
            f"ship:s{int(ship.id)}:restore:{_i(ship.sink_count)}",
            {"ship_id": int(ship.id), "sink_count": _i(ship.sink_count)})
    ship.restore_ready_at = now + timedelta(hours=_i(params.restore_hours))
    ship.updated_at = now
    message = (f"Корабль «{ship.name}» восстанавливают" + (f" за {cost}" if cost > 0 else "")
               + f" — будет готов {ship.restore_ready_at.strftime('%d.%m %H:%M')} (UTC)")
    sea_crud._log(db, character.id, message, ship_id=int(ship.id), cost=cost)
    db.flush()
    return OwnedResult(ship, [sea_crud.notice(character.user_id, message, character.id, ship.id, "ship_restoring")])


# =====================================================================================================================
# P5 «my ships» / OwnedShipOut
# =====================================================================================================================

def owned_ship_out(db: Session, ship: "models.SeaShip", now: Optional[datetime] = None) -> dict:
    """``OwnedShipOut`` of an own ship (plain reads)."""
    import sea_cargo  # local: sea_cargo imports sea_crud / caravan modules
    now = now or now_utc()
    cls = class_of(db, ship)
    docked = ship.status == sea_core.STATUS_DOCKED
    locs = sea_crud.location_infos(db, [ship.home_port_id, ship.docked_port_id, ship.current_zone_id,
                                        ship.voyage_port_id])
    passes = sea_crud.active_passes(db, ship.id)
    crew = crew_passes(passes)
    people = _names(db, [p.character_id for p in crew])
    deck = int(ship.deck_location_id)
    trip = sea_crud.next_trip(ship) if docked else _i(ship.trip_no)
    min_crew = min_crew_of(cls)
    return {
        "id": int(ship.id), "name": ship.name, "class_id": _i(ship.class_id) or None,
        "class_name": cls.name if cls is not None else None,
        "status": ship.status, "is_active": bool(ship.is_active),
        "hull": _i(ship.hull), "hull_max": _i(ship.hull_max),
        "home_port": _ref(locs, ship.home_port_id),
        "docked_port": _ref(locs, ship.docked_port_id) if docked else None,
        "zone": _ref(locs, ship.current_zone_id) if ship.status == sea_core.STATUS_SAILING else None,
        "deck_location_id": deck,
        "voyage_port": _ref(locs, ship.voyage_port_id),
        "ticket_price": _i(ship.ticket_price), "npc_sailors": _i(ship.npc_sailors),
        "npc_sailors_max": oc.npc_sailors_max(min_crew), "min_crew": min_crew, "crew_slots": _i(ship.crew_slots),
        "crew": [{"character_id": int(p.character_id), "name": people.get(int(p.character_id), (None,))[0],
                  "aboard": _i(people.get(int(p.character_id), (None, None, None))[2]) == deck} for p in crew],
        "tickets_sold": len(tickets_for(passes, trip)), "seats": _i(ship.capacity),
        "cargo_aboard": sea_cargo.cargo_aboard(db, ship.id), "cargo_capacity": _i(ship.cargo_capacity),
        "autopilot": bool(ship.autopilot), "sunk_at": ship.sunk_at, "restore_ready_at": ship.restore_ready_at,
        "departs_requested": bool(docked and ship.departs_at is not None),
        "blocked_reason": ship.blocked_reason, "server_now": now,
    }


def my_ships(db: Session, character_id: int, user_id: int, now: Optional[datetime] = None) -> dict:
    require_owned_available(db)
    sea_crud.require_owner(db, character_id, user_id)
    return {"ships": [owned_ship_out(db, s, now) for s in owned_ships_of(db, character_id)]}


# =====================================================================================================================
# P7 voyage settings / P8 dismissal
# =====================================================================================================================

def voyage_check(db: Session, from_port: int, to_port: int) -> Optional[Tuple[int, str]]:
    """``(status, message)`` refusal of a declared destination, or None: a port with an existing sea zone, not the
    docked port, reachable by sea zones from the docked port's zone."""
    if int(to_port) == int(from_port):
        return 400, MSG_VOYAGE_SAME
    graph = sea_crud.zone_graph(db)
    locs = sea_crud.location_infos(db, [from_port, to_port])
    dst, src = locs.get(int(to_port)), locs.get(int(from_port))
    if dst is None or not dst.is_port or not dst.port_zone_id or int(dst.port_zone_id) not in graph.zone_ids:
        return 400, MSG_VOYAGE_NOT_PORT
    if src is None or not src.port_zone_id or int(src.port_zone_id) not in graph.zone_ids:
        return 409, MSG_VOYAGE_UNREACHABLE
    port, _path = oc.nearest_port(graph.adj, int(src.port_zone_id), {int(to_port): int(dst.port_zone_id)})
    if port != int(to_port):
        return 409, MSG_VOYAGE_UNREACHABLE
    return None


def voyage_zones(db: Session, from_port: int, to_port: int) -> int:
    """Zones of the shortest sea path between two ports' zones (0 when unknown) — informative only (passes)."""
    graph = sea_crud.zone_graph(db)
    locs = sea_crud.location_infos(db, [from_port, to_port])
    src, dst = locs.get(int(from_port)), locs.get(int(to_port))
    if src is None or dst is None or not src.port_zone_id or not dst.port_zone_id:
        return 0
    port, path = oc.nearest_port(graph.adj, int(src.port_zone_id), {int(to_port): int(dst.port_zone_id)})
    return len(path) if port == int(to_port) else 0


def _refund_tickets(db: Session, ship: "models.SeaShip", rows: Sequence["models.SeaPass"], text_: str,
                    now: datetime) -> List[law_notify.Notice]:
    """Refund (locked) ticket passes; the passengers are locked in ONE sorted call first (lock order)."""
    if not rows:
        return []
    econ_ledger.lock_characters(db, [r.character_id for r in rows])
    users = _names(db, [r.character_id for r in rows])
    notices = []
    for row in rows:
        sea_crud.refund_pass(db, row, now)
        notices.append(sea_crud.notice(users.get(int(row.character_id), (None, None))[1], text_, row.character_id,
                                       ship.id, "refund", pass_id=int(row.id)))
    return notices


def update_settings(db: Session, character_id: int, user_id: int, ship_id: int, voyage_port_id: Optional[int],
                    ticket_price: int, npc_sailors: int, now: Optional[datetime] = None) -> OwnedResult:
    """P7 (no commit): docked own ship, not departing. A changed / cleared destination refunds every active ticket of
    the next trip (``sea_owner_refund``)."""
    now = now or now_utc()
    require_owned_available(db)
    sea_crud.require_owner(db, character_id, user_id)
    ship = _own_ship(db, ship_id, character_id, lock=True)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, MSG_NOT_DOCKED)
    if ship.departs_at is not None:
        raise SeaError(409, MSG_DEPARTING)
    limit = oc.npc_sailors_max(min_crew_of(class_of(db, ship)))
    if int(npc_sailors) > limit:
        raise SeaError(400, MSG_NPC_SAILORS_MAX.format(n=limit))
    lo, hi = oc.TICKET_PRICE_RANGE
    if not lo <= int(ticket_price) <= hi:
        raise SeaError(400, f"Цена билета — от {lo} до {hi}")
    voyage = int(voyage_port_id) if voyage_port_id else None
    if voyage is not None:
        refusal = voyage_check(db, int(ship.docked_port_id), voyage)
        if refusal:
            raise SeaError(*refusal)
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    notices: List[law_notify.Notice] = []
    if voyage != (_i(ship.voyage_port_id) or None):
        k = sea_crud.next_trip(ship)
        notices = _refund_tickets(db, ship, tickets_for(passes, k),
                                  f"Капитан корабля «{ship.name}» сменил рейс — деньги за билет возвращены", now)
    ship.voyage_port_id = voyage
    ship.ticket_price = int(ticket_price)
    ship.npc_sailors = int(npc_sailors)
    ship.updated_at = now
    db.flush()
    return OwnedResult(ship, notices)


@dataclass
class CrewResult:
    ship: "models.SeaShip"
    outcome: object           # sea_pass.ShipOutcome (deck landings + notices for sea_pass.after_commit)


def _outcome(ship: "models.SeaShip", now: datetime):
    import sea_pass  # local: sea_pass imports most of the sea modules
    return sea_pass.ShipOutcome(int(ship.id), deck_location_id=int(ship.deck_location_id), now=now)


def _end_crew_pass(db: Session, ship: "models.SeaShip", row: "models.SeaPass", member: "models.Character",
                   reason: str, out, now: datetime) -> None:
    """Crew pass → ``completed``; a member standing on the deck (not in a battle) goes ashore to the docked port."""
    import sea_pass
    row.status = sea_core.PASS_COMPLETED
    row.ended_at = now
    if _i(member.current_location_id) == int(ship.deck_location_id) and not sea_pass.in_battle(db, member.id):
        if sea_pass.gathering(db, member.id):
            out.gathering_ids.add(int(member.id))
        out.ashore.append(sea_crud.put_ashore(db, member, int(ship.docked_port_id), int(ship.deck_location_id),
                                              reason, now=now))


def dismiss_member(db: Session, character_id: int, user_id: int, ship_id: int, member_id: int,
                   now: Optional[datetime] = None) -> CrewResult:
    """P8 (no commit): the owner removes a crew member while docked."""
    now = now or now_utc()
    require_owned_available(db)
    sea_crud.require_owner(db, character_id, user_id)
    ship = _own_ship(db, ship_id, character_id, lock=True)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, MSG_NOT_DOCKED)
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    rows = [p for p in crew_passes(passes) if int(p.character_id) == int(member_id)]
    if not rows:
        raise SeaError(404, MSG_NOT_CREW)
    member = sea_crud._lock_character(db, member_id)
    out = _outcome(ship, now)
    message = f"Вас списали с корабля «{ship.name}»"
    for row in rows:
        _end_crew_pass(db, ship, row, member, message, out, now)
    sea_crud._log(db, member.id, message, ship_id=int(ship.id))
    out.notices.append(sea_crud.notice(member.user_id, message, member.id, ship.id, "crew_dismissed"))
    ship.updated_at = now
    db.flush()
    return CrewResult(ship, out)


# =====================================================================================================================
# P15 passenger card / P16 ticket / P17 join / P18 leave
# =====================================================================================================================

@dataclass
class _PortState:
    ship: "models.SeaShip"
    character: "models.Character"
    passes: List["models.SeaPass"]
    k: int
    seats_left: int
    crew_left: int
    my_pass: Optional["models.SeaPass"]
    in_crew: bool
    is_owner: bool
    in_port: bool             # the character stands in the docked port (not on the deck)


def _port_state(db: Session, ship: "models.SeaShip", character: "models.Character",
                passes: List["models.SeaPass"]) -> _PortState:
    k = sea_crud.next_trip(ship)
    cid = int(character.id)
    crew = crew_passes(passes)
    mine = [p for p in passes if int(p.character_id) == cid and p.status == sea_core.PASS_ACTIVE
            and (is_crew_pass(p) or _i(p.last_trip) >= k)]
    return _PortState(
        ship=ship, character=character, passes=passes, k=k,
        seats_left=max(0, _i(ship.capacity) - len(tickets_for(passes, k))),
        crew_left=max(0, _i(ship.crew_slots) - len(crew)),
        my_pass=mine[0] if mine else None,
        in_crew=any(int(p.character_id) == cid for p in crew),
        is_owner=ship.owner_character_id is not None and int(ship.owner_character_id) == cid,
        in_port=ship.docked_port_id is not None and _i(character.current_location_id) == int(ship.docked_port_id),
    )


def _common_refusal(st: _PortState) -> Optional[Tuple[int, str]]:
    lock_text = sea_crud._lock_text(st.character)
    if lock_text:
        return 409, lock_text
    if st.ship.status != sea_core.STATUS_DOCKED or not st.ship.docked_port_id:
        return 409, MSG_NOT_DOCKED
    if not st.ship.is_active:
        return 409, sea_crud.MSG_SHIP_OFF
    if st.is_owner:
        return 409, MSG_OWNER_SELF
    if not st.in_port:
        return 400, MSG_NOT_AT_SHIP
    return None


def _ticket_refusal(st: _PortState) -> Optional[Tuple[int, str]]:
    common = _common_refusal(st)
    if common:
        return common
    if st.in_crew:
        return 409, MSG_IN_CREW
    if st.my_pass is not None:
        return 409, sea_crud.MSG_ALREADY_PASS
    if not st.ship.voyage_port_id:
        return 409, MSG_NO_VOYAGE
    if st.seats_left <= 0:
        return 409, sea_crud.MSG_NO_SEATS
    return None


def _join_refusal(st: _PortState) -> Optional[Tuple[int, str]]:
    common = _common_refusal(st)
    if common:
        return common
    if st.in_crew:
        return 409, MSG_IN_CREW
    if any(int(p.character_id) == int(st.character.id) and p.status == sea_core.PASS_ACTIVE for p in st.passes):
        return 409, sea_crud.MSG_ALREADY_PASS
    if _i(st.ship.crew_slots) <= 0:
        return 409, MSG_NO_CREW_PLACES
    if st.crew_left <= 0:
        return 409, sea_crud.MSG_NO_CREW_SLOTS
    return None


def _owned_or_404(db: Session, ship_id: int, *, lock: bool) -> "models.SeaShip":
    ship = sea_crud.get_ship(db, ship_id, lock=lock)
    if ship is None or not sea_crud.is_owned(ship):
        raise SeaError(404, MSG_OWNED_NOT_FOUND)
    return ship


def owned_card(db: Session, ship_id: int, character_id: int, user_id: int) -> dict:
    """P15: the own ship docked where the character stands (port or its deck), else 404. No passenger list."""
    require_owned_available(db)
    character = sea_crud.require_owner(db, character_id, user_id)
    ship = _owned_or_404(db, ship_id, lock=False)
    loc = _i(character.current_location_id)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id \
            or loc not in (int(ship.docked_port_id), int(ship.deck_location_id)):
        raise SeaError(404, MSG_SHIP_NOT_HERE)
    st = _port_state(db, ship, character, sea_crud.active_passes(db, ship.id))
    ticket = _ticket_refusal(st)
    join = _join_refusal(st)
    cls = class_of(db, ship)
    locs = sea_crud.location_infos(db, [ship.docked_port_id, ship.voyage_port_id])
    return {
        "id": int(ship.id), "name": ship.name, "class_name": cls.name if cls is not None else None,
        "owner_name": sea_crud._owner_name(db, ship), "hull": _i(ship.hull), "hull_max": _i(ship.hull_max),
        "docked_port": _ref(locs, ship.docked_port_id), "voyage_port": _ref(locs, ship.voyage_port_id),
        "ticket_price": _i(ship.ticket_price), "seats_left": st.seats_left, "crew_slots_left": st.crew_left,
        "my_pass": {"kind": st.my_pass.kind, "status": st.my_pass.status} if st.my_pass is not None else None,
        "is_owner": st.is_owner,
        "can_buy": ticket is None, "can_join": join is None,
        "reason": ticket[1] if ticket else None, "join_reason": join[1] if join else None,
        "balance": _i(character.currency_balance),
    }


def _locked_port_state(db: Session, ship_id: int, character_id: int, user_id: int) -> _PortState:
    """Lock order ship → passes → character."""
    require_owned_available(db)
    sea_crud.require_owner(db, character_id, user_id)
    ship = _owned_or_404(db, ship_id, lock=True)
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    character = sea_crud._lock_character(db, character_id)
    return _port_state(db, ship, character, passes)


def buy_owned_ticket(db: Session, character_id: int, user_id: int, ship_id: int,
                     now: Optional[datetime] = None) -> "sea_crud.PassResult":
    """P16 (no commit): a ticket for the declared voyage (trip ``k``) at the owner's price, paid into ``sea_escrow``
    (``sea_owner_fare``, untaxed) — paid out to the owner on arrival, refunded otherwise."""
    now = now or now_utc()
    st = _locked_port_state(db, ship_id, character_id, user_id)
    refusal = _ticket_refusal(st)
    if refusal:
        raise SeaError(*refusal)
    ship, character = st.ship, st.character
    # FEAT-239: not on a ship owned by another character of the same account (gold at a free price / crew).
    if account_links.characters_share_account(db, _i(ship.owner_character_id), int(character.id)):
        raise SeaError(403, account_links.OWN_SHIP_MESSAGE)
    from_port, to_port = int(ship.docked_port_id), int(ship.voyage_port_id)
    price = _i(ship.ticket_price)
    locs = sea_crud.location_infos(db, [from_port, to_port])
    row = models.SeaPass(
        ship_id=int(ship.id), character_id=int(character.id), kind=sea_core.KIND_TICKET, first_trip=st.k,
        last_trip=st.k, from_port_id=from_port, to_port_id=to_port,
        from_name=locs[from_port].name if from_port in locs else None,
        to_name=locs[to_port].name if to_port in locs else None,
        zones=voyage_zones(db, from_port, to_port), fare=price, status=sea_core.PASS_ACTIVE, created_at=now)
    db.add(row)
    db.flush()
    if price > 0:
        balance = _i(character.currency_balance)
        if balance < price:
            raise sea_crud._insufficient(db, price, balance)
        try:
            result = econ_ledger.post_operation(
                db, op_type=core.OP_SEA_OWNER_FARE,
                legs=[econ_ledger.Leg(econ_ledger.AccountRef.character(character.id),
                                      econ_ledger.AccountRef.sea_escrow(), price)],
                source_service=sea_crud.SOURCE_SERVICE, location_id=from_port, apply_tax=False,
                idempotency_key=f"sea_ofare:p{int(row.id)}",
                metadata={"ship_id": int(ship.id), "pass_id": int(row.id), "owner_id": _i(ship.owner_character_id),
                          "from_port_id": from_port, "to_port_id": to_port, "trip": st.k})
        except econ_ledger.InsufficientFunds:
            raise sea_crud._insufficient(db, price, balance)
        row.fare_op_id = result.operation_id
    message = f"Билет на корабль «{ship.name}» до «{row.to_name or '—'}» куплен"
    sea_crud._log(db, character.id, message, ship_id=int(ship.id), pass_id=int(row.id), kind=row.kind, fare=price)
    db.flush()
    return sea_crud.PassResult(row, ship, [sea_crud.notice(character.user_id, message, character.id, ship.id,
                                                           "ticket", pass_id=int(row.id))])


def join_crew(db: Session, character_id: int, user_id: int, ship_id: int,
              now: Optional[datetime] = None) -> "sea_crud.PassResult":
    """P17 (no commit): an open ``sailor`` pass (``first_trip = k``, ``last_trip = OPEN_TRIP``, no fare)."""
    now = now or now_utc()
    st = _locked_port_state(db, ship_id, character_id, user_id)
    refusal = _join_refusal(st)
    if refusal:
        raise SeaError(*refusal)
    ship, character = st.ship, st.character
    # FEAT-239: not on a ship owned by another character of the same account (gold at a free price / crew).
    if account_links.characters_share_account(db, _i(ship.owner_character_id), int(character.id)):
        raise SeaError(403, account_links.OWN_SHIP_MESSAGE)
    port = int(ship.docked_port_id)
    port_name = _loc_name(db, port)
    row = models.SeaPass(
        ship_id=int(ship.id), character_id=int(character.id), kind=sea_core.KIND_SAILOR, first_trip=st.k,
        last_trip=oc.OPEN_TRIP, from_port_id=port, to_port_id=port, from_name=port_name, to_name=port_name,
        zones=0, fare=0, post_floor_id=None, status=sea_core.PASS_ACTIVE, created_at=now)
    db.add(row)
    db.flush()
    message = f"Вы вступили в команду корабля «{ship.name}»"
    sea_crud._log(db, character.id, message, ship_id=int(ship.id), pass_id=int(row.id), kind=row.kind)
    notices = [sea_crud.notice(character.user_id, message, character.id, ship.id, "crew_joined",
                               pass_id=int(row.id))]
    owner = _names(db, [ship.owner_character_id]).get(_i(ship.owner_character_id))
    if owner is not None:
        notices.append(sea_crud.notice(owner[1], f"«{character.name}» вступает в команду корабля «{ship.name}»",
                                       int(ship.owner_character_id), ship.id, "crew_joined"))
    db.flush()
    return sea_crud.PassResult(row, ship, notices)


def leave_crew(db: Session, character_id: int, user_id: int, ship_id: int,
               now: Optional[datetime] = None) -> CrewResult:
    """P18 (no commit): the member leaves the crew while docked (put ashore when standing on the deck)."""
    now = now or now_utc()
    require_owned_available(db)
    sea_crud.require_owner(db, character_id, user_id)
    ship = _owned_or_404(db, ship_id, lock=True)
    if ship.status != sea_core.STATUS_DOCKED or not ship.docked_port_id:
        raise SeaError(409, MSG_NOT_DOCKED)
    passes = sea_crud.active_passes(db, ship.id, lock=True)
    rows = [p for p in crew_passes(passes) if int(p.character_id) == int(character_id)]
    if not rows:
        raise SeaError(409, MSG_NOT_IN_CREW)
    member = sea_crud._lock_character(db, character_id)
    out = _outcome(ship, now)
    message = f"Вы ушли из команды корабля «{ship.name}»"
    for row in rows:
        _end_crew_pass(db, ship, row, member, message, out, now)
    sea_crud._log(db, member.id, message, ship_id=int(ship.id))
    owner = _names(db, [ship.owner_character_id]).get(_i(ship.owner_character_id))
    if owner is not None:
        out.notices.append(sea_crud.notice(owner[1], f"«{member.name}» ушёл из команды корабля «{ship.name}»",
                                           int(ship.owner_character_id), ship.id, "crew_left"))
    ship.updated_at = now
    db.flush()
    return CrewResult(ship, out)


# =====================================================================================================================
# P6 the bridge (FEAT-217 task #5)
# =====================================================================================================================

def _cargo_refs(db: Session, ids: Sequence[int]) -> List[dict]:
    """``[{caravan_id, group_name, alight_port}]`` of caravans (goods group + landing port only, no contents)."""
    ids = sorted({int(i) for i in ids})
    if not ids:
        return []
    rows = (db.query(models.EconCaravan.id, models.EconCaravan.group_code, models.EconCaravan.sea_alight_port_id)
            .filter(models.EconCaravan.id.in_(ids)).order_by(models.EconCaravan.id).all())
    codes = sorted({r[1] for r in rows if r[1]})
    groups: Dict[str, Optional[str]] = {}
    if codes:
        ph, params = core.in_params("g", codes)
        groups = {r[0]: r[1] for r in db.execute(text(
            f"SELECT code, name FROM econ_goods_groups WHERE code IN ({ph})"), params).fetchall()}
    locs = sea_crud.location_infos(db, [r[2] for r in rows])
    return [{"caravan_id": int(r[0]), "group_name": groups.get(r[1]) or r[1], "alight_port": _ref(locs, r[2])}
            for r in rows]


def _waiting_cargo_ids(db: Session, port_id: int, alight_port_id: int) -> List[int]:
    """Caravans waiting at ``port_id`` for a ship to ``alight_port_id`` (plain read)."""
    import economy_caravan_crud as caravan_crud
    C = models.EconCaravan
    rows = (db.query(C.id).filter(C.status == caravan_crud.STATUS_IN_TRANSIT, C.is_physical == True,  # noqa: E712
                                  C.sea_stage == caravan_crud.SEA_WAITING, C.sea_board_port_id == int(port_id),
                                  C.sea_alight_port_id == int(alight_port_id))
            .order_by(C.id).all())
    return [int(r[0]) for r in rows]


def bridge_view(db: Session, character_id: int, user_id: int, ship_id: int,
                now: Optional[datetime] = None) -> dict:
    """P6 (owner only, plain reads): ``OwnedShipOut`` + crew / wage, the sailing orders available here (neighbour
    zones, ports of the zone with the refusal / haven marks, reachable voyage ports), cargo, boarding targets."""
    import sea_boarding
    import sea_cargo
    import sea_owned_pass
    import sea_weather
    now = now or now_utc()
    require_owned_available(db)
    character = sea_crud.require_owner(db, character_id, user_id)
    ship = _own_ship(db, ship_id, character_id, lock=False)
    out = owned_ship_out(db, ship, now)
    params = sea_crud.load_params(db)
    docked = ship.status == sea_core.STATUS_DOCKED and bool(ship.docked_port_id)
    sailing = ship.status == sea_core.STATUS_SAILING and bool(ship.current_zone_id)
    owner_aboard = not sea_owned_oc_off_deck(ship, character)
    crew_aboard = sum(1 for m in out["crew"] if m["aboard"] and m["character_id"] != int(character.id))
    npc = _i(ship.npc_sailors)
    graph = sea_crud.zone_graph(db)
    weather = sea_weather.weather_available(db)
    neighbours: List[dict] = []
    ports_here: List[dict] = []
    ports_reachable: List[dict] = []
    targets: List[dict] = []
    if sailing:
        current = int(ship.current_zone_id)
        nb = sorted({int(z) for z in graph.adj.get(current, [])})
        locs = sea_crud.location_infos(db, nb)
        neighbours = [{"zone_id": z, "name": locs[z].name if z in locs else None,
                       "storm": bool(weather and sea_weather.storm_at(db, z, now) is not None)} for z in nb]
        here = sorted(p for p, z in sea_owned_pass.port_zones(db, graph).items() if z == current)
        if here:
            plocs = sea_crud.location_infos(db, here)
            havens = sea_owned_pass.haven_ids(db, here)
            refused = sea_owned_pass.refused_ports(db, int(character.id), here, now)
            ports_here = [{"id": p, "name": plocs[p].name if p in plocs else None, "refused": p in refused,
                           "haven": p in havens} for p in here]
        S = models.SeaShip
        rows = (db.query(S.id, S.name, S.kind).filter(S.status == sea_core.STATUS_SAILING,
                                                      S.current_zone_id == current, S.id != int(ship.id))
                .order_by(S.id).all())
        targets = sea_boarding.bridge_targets(db, ship, character, [(r[0], r[1], r[2]) for r in rows], now)
    if docked:
        src = sea_crud.location_infos(db, [ship.docked_port_id]).get(int(ship.docked_port_id))
        if src is not None and src.port_zone_id and int(src.port_zone_id) in graph.zone_ids:
            reach = set(oc._bfs(graph.adj, int(src.port_zone_id)))
            ids = sorted(p for p, z in sea_owned_pass.port_zones(db, graph).items()
                         if z in reach and p != int(ship.docked_port_id))
            plocs = sea_crud.location_infos(db, ids)
            ports_reachable = [{"id": p, "name": plocs[p].name if p in plocs else None} for p in ids]
    waiting = _waiting_cargo_ids(db, int(ship.docked_port_id), int(ship.voyage_port_id)) \
        if docked and ship.voyage_port_id else []
    min_crew = out["min_crew"]
    out.update({
        "owner_aboard": owner_aboard,
        "crew_count": oc.crew_count(owner_aboard, crew_aboard, npc),
        "crew_ok": owner_aboard and oc.crew_ok(owner_aboard, crew_aboard, npc, min_crew),
        "wage_total": oc.wage_total(npc, params.npc_sailor_wage),
        "neighbours": neighbours,
        "ports_here": ports_here,
        "ports_reachable": ports_reachable,
        "cargo_waiting": _cargo_refs(db, waiting),
        "cargo": _cargo_refs(db, sea_cargo.aboard_ids(db, ship.id)),
        "targets": targets,
        "boarding": sea_crud.boarding_state(db, ship),
        "hold_until": ship.hold_until if ship.hold_until is not None and ship.hold_until > now else None,
    })
    return out


def sea_owned_oc_off_deck(ship: "models.SeaShip", character: "models.Character") -> bool:
    import sea_owned_pass
    return sea_owned_pass.owner_off_deck(ship, character)


# =====================================================================================================================
# ledger helpers of own-ship tickets (§3.5)
# =====================================================================================================================

def payout_owner_ticket(db: Session, row: "models.SeaPass", owner_id: int, now: Optional[datetime] = None) -> bool:
    """Pay a (locked) own-ship ticket out of ``sea_escrow`` to the owner (``sea_owner_payout``, untaxed, idempotent
    per pass; the owner's row should be locked by the caller per the lock order). Sets ``payout_op_id`` only — the
    pass status is the caller's. Returns True when money moved. A pass without a fare op (free ticket) → False."""
    if not row.fare_op_id or row.payout_op_id or row.refund_op_id or _i(row.fare) <= 0:
        return False
    key = f"sea_opay:p{int(row.id)}"
    try:
        result = econ_ledger.post_operation(
            db, op_type=core.OP_SEA_OWNER_PAYOUT,
            legs=[econ_ledger.Leg(econ_ledger.AccountRef.sea_escrow(),
                                  econ_ledger.AccountRef.character(int(owner_id)), _i(row.fare))],
            source_service=sea_crud.SOURCE_SERVICE, location_id=_i(row.to_port_id) or None, idempotency_key=key,
            apply_tax=False, metadata={"ship_id": int(row.ship_id), "pass_id": int(row.id),
                                       "fare_op_id": int(row.fare_op_id)})
        row.payout_op_id = result.operation_id
        return True
    except econ_ledger.DuplicateOperation:
        op = db.execute(text(core.SQL_SELECT_OPERATION_BY_KEY), {"key": key}).first()
        row.payout_op_id = int(op[0]) if op is not None else row.payout_op_id
        return False


def escrow_expected(db: Session) -> int:
    """``sea_escrow`` sub-invariant (§3.5): Σ fare of own-ship tickets paid (``sea_owner_fare``) and neither paid out
    nor refunded. 0 before migration 056 (tolerant read)."""
    rows = sea_crud._rows(db, (
        "SELECT COALESCE(SUM(p.fare), 0) FROM sea_passes p "
        "JOIN econ_operations o ON o.id = p.fare_op_id "
        "WHERE o.op_type = :op AND p.payout_op_id IS NULL AND p.refund_op_id IS NULL"),
        {"op": core.OP_SEA_OWNER_FARE})
    return _i(rows[0][0]) if rows else 0
