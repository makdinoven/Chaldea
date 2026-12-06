"""FEAT-217 own player ships — player HTTP API (features/FEAT-217 §3.8; crud in ``sea_owned``). Included from main.py
before the main ``/characters`` router (static ``/characters/sea/...`` paths).

Shipyard («Владелец порта», NPC role ``port_owner``):
* P1 ``GET  /characters/sea/shipyard/{npc_id}?character_id=`` — classes, my ships with repair / restore costs;
* P2 ``POST /characters/sea/shipyard/{npc_id}/buy`` — buy a ship (201; deck created / reused over LS before the tx);
* P3 ``POST /characters/sea/shipyard/{npc_id}/repair`` / P4 ``.../restore``.
Owner:
* P5 ``GET  /characters/sea/ships/mine?character_id=``;
* P7 ``PUT  /characters/sea/ships/{ship_id}/settings``; P8 ``POST /characters/sea/ships/{ship_id}/crew/{member_id}/
  dismiss``;
* P6 ``GET /characters/sea/ships/{ship_id}/bridge``; P9 ``POST .../depart`` (202), P10 ``POST .../course``, P11 ``POST
  .../dock`` (202) — orders written on the ship row, executed by the sea pass (``sea_owned_pass``); P12 ``POST`` / P13
  ``DELETE .../cargo/{caravan_id}``;
* P14 ``POST /characters/sea/ships/{ship_id}/board`` — board a ship in the same zone (201; ``sea_boarding``).
Port (passengers / crew):
* P15 ``GET /characters/sea/owned/{ship_id}?character_id=``; P16 ``POST .../ticket`` (201); P17 ``POST .../crew/join``
  (201); P18 ``POST .../crew/leave``.

Auth: JWT + the character's owner on every call. Shipyard writes: presence (read tx closed) → the FEAT-145
``npc_dialogue`` gate over HTTP with no open DB transaction (fail-closed 503 / 403) → the NPC reputation tier → the
write transaction. P2 calls locations-service between the pre-check and the write transaction (T1). Endpoints that call
HTTP are ``async`` (sync crud in the threadpool); the rest are plain ``def``.
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

import law_notify
import locations_client
import sea_crud
import sea_owned
import sea_owned_schemas as schemas
import sea_schemas
from auth_http import UserRead, get_current_user_via_http
from economy_api import get_db
from economy_crud import EconomyApiError

logger = logging.getLogger("character-service.sea_owned_api")

router = APIRouter(prefix="/characters", tags=["sea-owned"])

MSG_LOAD_FAILED = "Не удалось загрузить данные корабля"
MSG_WRITE_FAILED = "Не удалось выполнить действие с кораблём"


def _read(db: Session, action):
    try:
        return action()
    except EconomyApiError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    except SQLAlchemyError:
        logger.exception("own-ship read failed")
        raise HTTPException(status_code=500, detail=MSG_LOAD_FAILED)
    finally:
        db.rollback()


def _write(db: Session, action, conflict: str = sea_crud.MSG_RETRY):
    """Run, commit; map business errors / conflicts / DB errors (always rolled back)."""
    try:
        result = action()
        db.commit()
        return result
    except EconomyApiError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail=conflict)
    except SQLAlchemyError:
        db.rollback()
        logger.exception("own-ship write failed")
        raise HTTPException(status_code=500, detail=MSG_WRITE_FAILED)


async def _port_owner_context(db: Session, npc_id: int, character_id: int, user: UserRead, *, gated: bool):
    """Presence (P1) or presence + dialogue gate + reputation tier (P2–P4); the DB transaction is closed before the
    gate's HTTP call."""
    ctx = await run_in_threadpool(_read, db, lambda: sea_owned.resolve_port_owner(db, npc_id, character_id, user.id))
    if not gated:
        return ctx
    try:
        gate_open = await locations_client.check_npc_gate(character_id, ctx.location_id, npc_id)
    except locations_client.GateUnavailable:
        raise HTTPException(status_code=503, detail=sea_owned.MSG_GATE_UNAVAILABLE)
    if not gate_open:
        raise HTTPException(status_code=403, detail=sea_owned.MSG_GATE_CLOSED)
    await run_in_threadpool(_read, db, lambda: sea_owned.require_npc_tier(db, ctx))
    return ctx


def _owned_response(db: Session, result, what: str, user_id: int) -> dict:
    law_notify.publish(result.notices)
    logger.info("own ship %s: user=%s ship=%s", what, user_id, result.ship.id)
    return _read(db, lambda: sea_owned.owned_ship_out(db, result.ship))


def _after_crew(db: Session, result: "sea_owned.CrewResult") -> None:
    import sea_pass  # local: sea_pass imports most of the sea modules
    try:
        sea_pass.after_commit(db, result.outcome)
    except Exception:  # noqa: BLE001 — after_commit is best effort, the write is committed
        logger.exception("own ship %s: after-commit of a crew change failed", result.ship.id)


# ---------------------------------------------------------------------------------------------------- P1–P4

@router.get("/sea/shipyard/{npc_id}", response_model=schemas.ShipyardViewOut)
async def get_shipyard(
    npc_id: int = Path(..., ge=1),
    character_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    ctx = await _port_owner_context(db, npc_id, character_id, current_user, gated=False)
    return await run_in_threadpool(_read, db, lambda: sea_owned.shipyard_view(db, ctx))


async def _create_deck(plan: "sea_owned.PurchasePlan") -> int:
    """T1: reuse the orphan deck (rename + image) or create a new one; an orphan taken meanwhile → a new deck."""
    try:
        return await locations_client.create_ship_deck(plan.region_id, plan.name, plan.image_url, plan.orphan_id)
    except locations_client.ShipDeckError as exc:
        if plan.orphan_id and exc.status in (404, 409):
            try:
                return await locations_client.create_ship_deck(plan.region_id, plan.name, plan.image_url, None)
            except locations_client.ShipDeckError:
                pass
        logger.warning("shipyard: deck creation failed (region %s, orphan %s, status %s)", plan.region_id,
                       plan.orphan_id, exc.status)
        raise HTTPException(status_code=503, detail=sea_owned.MSG_SHIPYARD_CLOSED)


@router.post("/sea/shipyard/{npc_id}/buy", response_model=schemas.OwnedShipOut, status_code=201)
async def post_buy_ship(
    body: schemas.BuyShipIn,
    npc_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    ctx = await _port_owner_context(db, npc_id, body.character_id, current_user, gated=True)
    plan = await run_in_threadpool(_read, db, lambda: sea_owned.prepare_purchase(db, ctx, body.class_id, body.name))
    deck_id = await _create_deck(plan)

    def run():
        result = _write(db, lambda: sea_owned.buy_ship(db, ctx, plan, deck_id))
        return _owned_response(db, result, "bought", current_user.id)
    return await run_in_threadpool(run)


@router.post("/sea/shipyard/{npc_id}/repair", response_model=schemas.OwnedShipOut)
async def post_repair_ship(
    body: schemas.ShipyardShipIn,
    npc_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    ctx = await _port_owner_context(db, npc_id, body.character_id, current_user, gated=True)

    def run():
        result = _write(db, lambda: sea_owned.repair_ship(db, ctx, body.ship_id))
        return _owned_response(db, result, "repaired", current_user.id)
    return await run_in_threadpool(run)


@router.post("/sea/shipyard/{npc_id}/restore", response_model=schemas.OwnedShipOut)
async def post_restore_ship(
    body: schemas.ShipyardShipIn,
    npc_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    ctx = await _port_owner_context(db, npc_id, body.character_id, current_user, gated=True)

    def run():
        result = _write(db, lambda: sea_owned.restore_ship(db, ctx, body.ship_id))
        return _owned_response(db, result, "restore paid", current_user.id)
    return await run_in_threadpool(run)


# ---------------------------------------------------------------------------------------------------- P5, P7, P8

@router.get("/sea/ships/mine", response_model=schemas.OwnedShipsOut)
def get_my_ships(
    character_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    return _read(db, lambda: sea_owned.my_ships(db, character_id, current_user.id))


@router.put("/sea/ships/{ship_id}/settings", response_model=schemas.OwnedShipOut)
def put_ship_settings(
    body: schemas.OwnedSettingsIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    result = _write(db, lambda: sea_owned.update_settings(
        db, body.character_id, current_user.id, ship_id, body.voyage_port_id, body.ticket_price, body.npc_sailors))
    return _owned_response(db, result, "settings", current_user.id)


@router.post("/sea/ships/{ship_id}/crew/{member_id}/dismiss", response_model=schemas.OwnedShipOut)
def post_dismiss_member(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    member_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    result = _write(db, lambda: sea_owned.dismiss_member(db, body.character_id, current_user.id, ship_id, member_id))
    _after_crew(db, result)
    logger.info("own ship dismissal: user=%s ship=%s member=%s", current_user.id, ship_id, member_id)
    return _read(db, lambda: sea_owned.owned_ship_out(db, sea_crud.get_ship(db, ship_id)))


# ---------------------------------------------------------------------------------------------------- P15–P18

@router.get("/sea/owned/{ship_id}", response_model=schemas.OwnedShipCardOut)
def get_owned_card(
    ship_id: int = Path(..., ge=1),
    character_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    return _read(db, lambda: sea_owned.owned_card(db, ship_id, character_id, current_user.id))


def _pass_out(db: Session, result: "sea_crud.PassResult", what: str, user_id: int) -> dict:
    law_notify.publish(result.notices)
    logger.info("own ship %s: user=%s ship=%s pass=%s", what, user_id, result.ship.id, result.pass_row.id)
    return _read(db, lambda: sea_crud.pass_out(result.pass_row, result.ship))


@router.post("/sea/owned/{ship_id}/ticket", response_model=sea_schemas.PassOut, status_code=201)
def post_owned_ticket(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    result = _write(db, lambda: sea_owned.buy_owned_ticket(db, body.character_id, current_user.id, ship_id),
                    conflict=sea_crud.MSG_ALREADY_PASS)
    return _pass_out(db, result, "ticket", current_user.id)


@router.post("/sea/owned/{ship_id}/crew/join", response_model=sea_schemas.PassOut, status_code=201)
def post_join_crew(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    result = _write(db, lambda: sea_owned.join_crew(db, body.character_id, current_user.id, ship_id),
                    conflict=sea_crud.MSG_ALREADY_PASS)
    return _pass_out(db, result, "crew join", current_user.id)


@router.post("/sea/owned/{ship_id}/crew/leave", response_model=schemas.OkOut)
def post_leave_crew(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    result = _write(db, lambda: sea_owned.leave_crew(db, body.character_id, current_user.id, ship_id))
    _after_crew(db, result)
    logger.info("own ship crew leave: user=%s ship=%s character=%s", current_user.id, ship_id, body.character_id)
    return {"ok": True}


# ---------------------------------------------------------------------------------------------------- P6, P9–P13

@router.get("/sea/ships/{ship_id}/bridge", response_model=schemas.ShipBridgeOut)
def get_ship_bridge(
    ship_id: int = Path(..., ge=1),
    character_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    return _read(db, lambda: sea_owned.bridge_view(db, character_id, current_user.id, ship_id))


@router.post("/sea/ships/{ship_id}/depart", response_model=schemas.OwnedShipOut, status_code=202)
def post_ship_depart(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    import sea_owned_pass  # local: sea_owned_pass imports sea_pass
    result = _write(db, lambda: sea_owned_pass.request_departure(db, body.character_id, current_user.id, ship_id))
    return _owned_response(db, result, "departure ordered", current_user.id)


@router.post("/sea/ships/{ship_id}/course", response_model=schemas.OwnedShipOut)
def post_ship_course(
    body: schemas.CourseIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    import sea_owned_pass
    result = _write(db, lambda: sea_owned_pass.set_course(db, body.character_id, current_user.id, ship_id,
                                                          body.zone_id))
    return _owned_response(db, result, f"course -> {body.zone_id}", current_user.id)


@router.post("/sea/ships/{ship_id}/dock", response_model=schemas.OwnedShipOut, status_code=202)
def post_ship_dock(
    body: schemas.DockIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    import sea_owned_pass
    result = _write(db, lambda: sea_owned_pass.order_dock(db, body.character_id, current_user.id, ship_id,
                                                          body.port_id))
    return _owned_response(db, result, f"dock -> {body.port_id}", current_user.id)


@router.post("/sea/ships/{ship_id}/cargo/{caravan_id}", response_model=schemas.OwnedShipOut)
def post_take_cargo(
    body: schemas.CharacterIn,
    ship_id: int = Path(..., ge=1),
    caravan_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    import sea_owned_pass
    result = _write(db, lambda: sea_owned_pass.take_cargo(db, body.character_id, current_user.id, ship_id,
                                                          caravan_id))
    _after_crew(db, result)
    logger.info("own ship cargo taken: user=%s ship=%s caravan=%s", current_user.id, ship_id, caravan_id)
    return _read(db, lambda: sea_owned.owned_ship_out(db, sea_crud.get_ship(db, ship_id)))


@router.delete("/sea/ships/{ship_id}/cargo/{caravan_id}", response_model=schemas.OwnedShipOut)
def delete_cargo(
    ship_id: int = Path(..., ge=1),
    caravan_id: int = Path(..., ge=1),
    character_id: int = Query(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    import sea_owned_pass
    result = _write(db, lambda: sea_owned_pass.release_cargo(db, character_id, current_user.id, ship_id,
                                                             caravan_id))
    _after_crew(db, result)
    logger.info("own ship cargo released: user=%s ship=%s caravan=%s", current_user.id, ship_id, caravan_id)
    return _read(db, lambda: sea_owned.owned_ship_out(db, sea_crud.get_ship(db, ship_id)))


# ---------------------------------------------------------------------------------------------------- P14

@router.post("/sea/ships/{ship_id}/board", response_model=schemas.BoardingStartOut, status_code=201)
async def post_ship_board(
    body: schemas.BoardIn,
    ship_id: int = Path(..., ge=1),
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    """Board ``target_ship_id`` (the start transaction, then the battles over HTTP — run in the threadpool)."""
    import sea_boarding  # local: sea_boarding imports the sea pass modules

    def run():
        try:
            return sea_boarding.board(db, body.character_id, current_user.id, ship_id, body.target_ship_id)
        except EconomyApiError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        except IntegrityError:
            db.rollback()
            raise HTTPException(status_code=409, detail=sea_boarding.MSG_TARGET_BOARDED)
        except SQLAlchemyError:
            db.rollback()
            logger.exception("boarding failed")
            raise HTTPException(status_code=500, detail=MSG_WRITE_FAILED)
    result = await run_in_threadpool(run)
    logger.info("own ship boarding: user=%s ship=%s target=%s boarding=%s battles=%s free=%s", current_user.id,
                ship_id, body.target_ship_id, result["boarding_id"], result["battles"], result["free_win"])
    return result
