import os
import math
import asyncio
import threading
from typing import Optional
from fastapi import FastAPI, Depends, HTTPException, APIRouter
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
import models, schemas, crud
from database import SessionLocal, engine
import traceback
from fastapi.middleware.cors import CORSMiddleware
from config import settings
import httpx
import logging
from rabbitmq_consumer import start_consumer
from auth_http import (
    get_admin_user,
    get_current_user_via_http,
    require_permission,
    verify_internal_token,
    get_optional_user,
    UserRead,
)
import visibility
from sqlalchemy import text
from datetime import datetime
import regen
from constants import (
    REGEN_PERCENT_PER_HOUR, SATIETY_DURATION_HOURS, SATIETY_REGEN_BONUS_BY_RARITY,
    SATIETY_KIND_DRINK, SATIETY_KIND_FOOD, SATIETY_REGEN_BONUS_BY_KIND,
    HARMFUL_FOOD_MIN_HEALTH, HARMFUL_FOOD_MIN_OTHER,
)

# FEAT-272: the refusal when the slot is taken, per kind.
SATIETY_TAKEN_MESSAGES = {
    SATIETY_KIND_FOOD: "Вы уже наелись",
    SATIETY_KIND_DRINK: "Вы уже напились",
}


def _internal_token_headers() -> dict:
    """Headers for outgoing internal service-to-service calls (FEAT-162 §3.4)."""
    return {"X-Internal-Token": settings.INTERNAL_SERVICE_TOKEN}


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI()

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _run_consumer_thread():
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.run_until_complete(start_consumer())


@app.on_event("startup")
def startup():
    thread = threading.Thread(target=_run_consumer_thread, daemon=True)
    thread.start()


router = APIRouter(prefix="/attributes")


def verify_character_ownership(db: Session, character_id: int, user_id: int):
    """Check that the character belongs to the given user."""
    result = db.execute(text("SELECT user_id FROM characters WHERE id = :cid"), {"cid": character_id}).fetchone()
    if not result:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if result[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# -----------------------------
# 1. Создание атрибутов
# -----------------------------
@router.post("/", response_model=schemas.CharacterAttributesResponse)
def create_character_attributes(
    attributes: schemas.CharacterAttributesCreate,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Создание строки атрибутов для персонажа.

    Только для межсервисных вызовов (FEAT-167 #17): требуется заголовок
    `X-Internal-Token`. Единственные вызывающие — character-service
    (создание персонажа и спавн моба).
    """
    try:
        logger.info(f"Создание атрибутов для персонажа ID {attributes.character_id}")
        db_attributes = crud.create_character_attributes(db, attributes)
        return db_attributes
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при создании атрибутов: {e}")
        traceback.print_exc()
        raise HTTPException(status_code=500, detail="Internal Server Error")

# -----------------------------
# 2. Получение passive_experience
# -----------------------------
def _build_passive_experience(character_id: int, db: Session) -> dict:
    """Body of `GET /attributes/{id}/passive_experience`.

    FEAT-171 §3.5 (Pass A): extracted so the public route and the internal twin
    `GET /attributes/internal/{id}/passive_experience` share one implementation.
    """
    logger.info(f"Получение passive_experience для персонажа ID {character_id}")
    passive_experience = crud.get_passive_experience(db, character_id)
    if passive_experience is None:
        raise HTTPException(status_code=404, detail="Passive experience not found")
    return {"passive_experience": passive_experience}


@router.get(
    "/internal/{character_id}/passive_experience",
    response_model=schemas.PassiveExperienceResponse,
)
def internal_get_passive_experience(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Пассивный опыт персонажа (internal, service-to-service).

    FEAT-171 §3.4 A4i: тело идентично публичному маршруту. Единственный
    вызывающий — character-service (`full_profile`). Префикс
    /attributes/internal/ nginx отдаёт 403 снаружи, плюс X-Internal-Token.
    """
    return _build_passive_experience(character_id, db)


@router.get("/{character_id}/passive_experience", response_model=schemas.PassiveExperienceResponse)
def get_passive_experience_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    viewer: Optional[UserRead] = Depends(get_optional_user),
):
    """Пассивный опыт персонажа — приватно (FEAT-171 §3.4 A4, style B).

    Сервисные вызывающие ходят в двойник `/attributes/internal/{id}/passive_experience`.
    """
    visibility.require_private_access(db, character_id, viewer)
    return _build_passive_experience(character_id, db)

# =============================================================
# 14. Admin Perks CRUD (MUST be above /{character_id}/ routes!)
# =============================================================

# --- GET list (paginated) ---
@router.get("/admin/perks")
def admin_list_perks(
    page: int = 1,
    per_page: int = 20,
    category: str = None,
    rarity: str = None,
    search: str = None,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:read")),
):
    items, total = crud.get_perks_paginated(db, page, per_page, category, rarity, search)
    return {
        "items": [schemas.PerkResponse.from_orm(p) for p in items],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


# --- POST create perk ---
@router.post("/admin/perks", response_model=schemas.PerkResponse, status_code=201)
def admin_create_perk(
    perk_data: schemas.PerkCreate,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:create")),
):
    try:
        perk = crud.create_perk(db, perk_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании перка: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании перка")
    return perk


# --- PUT update perk ---
@router.put("/admin/perks/{perk_id}", response_model=schemas.PerkResponse)
def admin_update_perk(
    perk_id: int,
    perk_data: schemas.PerkUpdate,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:update")),
):
    try:
        perk, old_flat = crud.update_perk(db, perk_id, perk_data)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении перка: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении перка")

    if perk is None:
        raise HTTPException(status_code=404, detail="Перк не найден")

    # If flat bonuses changed and perk has holders, reverse old and apply new
    if old_flat is not None:
        try:
            holders = db.query(models.CharacterPerk).filter(
                models.CharacterPerk.perk_id == perk_id
            ).all()
            new_flat = perk.bonuses.get("flat", {}) if perk.bonuses else {}
            for holder in holders:
                # Reverse old bonuses
                old_modifiers = {}
                for key, value in old_flat.items():
                    if key in crud.VALID_FLAT_BONUS_KEYS and value != 0:
                        old_modifiers[key] = -value
                if old_modifiers:
                    crud._apply_modifiers_internal(db, holder.character_id, old_modifiers)
                # Apply new bonuses
                new_modifiers = {}
                for key, value in new_flat.items():
                    if key in crud.VALID_FLAT_BONUS_KEYS and value != 0:
                        new_modifiers[key] = value
                if new_modifiers:
                    crud._apply_modifiers_internal(db, holder.character_id, new_modifiers)
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"Ошибка при пересчёте бонусов перка {perk_id}: {e}")
            raise HTTPException(
                status_code=500,
                detail="Перк обновлён, но не удалось пересчитать бонусы у персонажей",
            )

    return perk


# --- DELETE perk ---
@router.delete("/admin/perks/{perk_id}")
def admin_delete_perk(
    perk_id: int,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:delete")),
):
    perk = crud.get_perk_by_id(db, perk_id)
    if perk is None:
        raise HTTPException(status_code=404, detail="Перк не найден")

    flat_bonuses = perk.bonuses.get("flat", {}) if perk.bonuses else {}

    # Get all holders before deletion
    holders = db.query(models.CharacterPerk).filter(
        models.CharacterPerk.perk_id == perk_id
    ).all()
    affected = len(holders)

    # Reverse flat bonuses for all holders
    if flat_bonuses:
        reverse_modifiers = {}
        for key, value in flat_bonuses.items():
            if key in crud.VALID_FLAT_BONUS_KEYS and value != 0:
                reverse_modifiers[key] = -value
        if reverse_modifiers:
            for holder in holders:
                crud._apply_modifiers_internal(db, holder.character_id, reverse_modifiers)
            db.flush()

    # Delete perk (CASCADE deletes character_perks entries)
    try:
        db.delete(perk)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении перка: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении перка")

    return {"detail": "Перк удалён", "affected_characters": affected}


# --- POST grant perk ---
@router.post("/admin/perks/grant")
def admin_grant_perk(
    payload: dict,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:grant")),
):
    character_id = payload.get("character_id")
    perk_id = payload.get("perk_id")

    if not character_id or not perk_id:
        raise HTTPException(status_code=400, detail="Необходимо указать character_id и perk_id")

    try:
        success, already_had, perk = crud.grant_perk(db, character_id, perk_id)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при выдаче перка: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при выдаче перка")

    if success is None:
        raise HTTPException(status_code=404, detail="Перк не найден")

    if already_had:
        return {"detail": "Перк уже выдан", "character_id": character_id, "perk_id": perk_id}

    # Trigger title evaluation after perk grant (non-fatal)
    try:
        httpx.post(
            f"{settings.CHARACTER_SERVICE_URL}/characters/internal/evaluate-titles",
            json={"character_id": character_id},
            headers=_internal_token_headers(),
            timeout=5.0,
        )
    except Exception as e:
        logger.error(f"Title evaluation error after perk grant for character {character_id}: {e}")

    # Log perk grant to character logs (fire-and-forget)
    try:
        httpx.post(
            f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/logs",
            json={
                "event_type": "perk_granted",
                "description": f"Получен перк: {perk.name}",
                "metadata": {"perk_id": perk_id, "perk_name": perk.name},
            },
            headers=_internal_token_headers(),
            timeout=5.0,
        )
    except Exception as e:
        logger.error(f"Character log error after perk grant for character {character_id}: {e}")

    return {"detail": "Перк выдан", "character_id": character_id, "perk_id": perk_id}


# --- DELETE revoke perk ---
@router.delete("/admin/perks/grant/{character_id}/{perk_id}")
def admin_revoke_perk(
    character_id: int,
    perk_id: int,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("perks:grant")),
):
    try:
        success, perk = crud.revoke_perk(db, character_id, perk_id)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при отзыве перка: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при отзыве перка")

    if success is None:
        raise HTTPException(status_code=404, detail="У персонажа нет этого перка")

    return {"detail": "Перк отозван"}


# -----------------------------
# 13. Player Perks: GET (public)
# -----------------------------
@router.get("/{character_id}/perks")
def get_character_perks(
    character_id: int,
    db: Session = Depends(get_db),
    viewer: Optional[UserRead] = Depends(get_optional_user),
):
    """
    Returns all active perks merged with character unlock status and progress data.
    Private (FEAT-171 §3.4 A2, style B): владелец, админ/модератор с
    `characters:read` и NPC; остальным 403.

    NB (FEAT-171 D8): этот GET ПИШЕТ в БД (`reconcile_perks` ниже) — известная
    проблема из ISSUES.md, гейт лишь сужает круг вызывающих. Чинится отдельно.
    """
    visibility.require_private_access(db, character_id, viewer)
    # Self-heal on view (FEAT-143 dynamic perks): reconcile so stale unlocks whose
    # conditions no longer hold are deactivated and newly-met ones activated
    # before we render the list. Non-fatal.
    try:
        from perk_evaluator import reconcile_perks
        reconcile_perks(db, character_id)
    except Exception as e:
        logger.error(f"Ошибка reconcile-perks при просмотре перков {character_id}: {e}")

    perks_list = crud.get_character_perks(db, character_id)
    return {
        "character_id": character_id,
        "perks": perks_list,
    }


# -----------------------------
# 3. Получение всех атрибутов
# -----------------------------
def _build_full_attributes(character_id: int, db: Session):
    """Body of `GET /attributes/{id}`.

    FEAT-171 §3.5 (Pass A): extracted so the public route and the internal twin
    `GET /attributes/internal/{id}` share one implementation.
    """
    # FEAT-164: lock → settle passive regen / satiety expiry → commit → return.
    try:
        attr = regen.settle_character(db, character_id)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка пересчёта восстановления персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось получить атрибуты персонажа")
    if not attr:
        raise HTTPException(status_code=404, detail="Attributes not found")
    return attr


@router.get("/internal/{character_id}", response_model=schemas.CharacterAttributesResponse)
def internal_get_full_attributes(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Атрибуты персонажа (internal, service-to-service).

    FEAT-171 §3.4 A1i: тело идентично публичному /attributes/{id}. Вызывающие —
    battle-service, character-service, locations-service, skills-service.
    Префикс /attributes/internal/ nginx отдаёт 403 снаружи, плюс X-Internal-Token.
    """
    return _build_full_attributes(character_id, db)


@router.get("/{character_id}", response_model=schemas.CharacterAttributesResponse)
def get_full_attributes(
    character_id: int,
    db: Session = Depends(get_db),
    viewer: Optional[UserRead] = Depends(get_optional_user),
):
    """Атрибуты персонажа — приватно (FEAT-171 §3.4 A1, style B).

    Сервисные вызывающие ходят в двойник `GET /attributes/internal/{id}`.
    """
    visibility.require_private_access(db, character_id, viewer)
    return _build_full_attributes(character_id, db)


# -----------------------------
# FEAT-164: восстановление в покое и сытость
# -----------------------------
def _build_satiety_info(satiety, now: datetime) -> schemas.SatietyInfo:
    expires_at = regen.to_datetime(satiety.expires_at)
    remaining = int((expires_at - now).total_seconds())
    return schemas.SatietyInfo(
        kind=satiety.kind or SATIETY_KIND_FOOD,
        item_id=satiety.item_id,
        source_item_name=satiety.source_item_name,
        rarity=satiety.rarity,
        regen_bonus_percent=int(round(float(satiety.regen_bonus or 0.0) * 100)),
        modifiers=satiety.modifiers or {},
        started_at=regen.to_datetime(satiety.started_at),
        expires_at=expires_at,
        remaining_seconds=max(0, remaining),
    )


@router.get("/{character_id}/rest-status", response_model=schemas.RestStatusResponse)
def get_rest_status(
    character_id: int,
    db: Session = Depends(get_db),
    viewer: Optional[UserRead] = Depends(get_optional_user),
):
    """Состояние восстановления и сытости — приватно (FEAT-171 §3.4 A5, style B)."""
    visibility.require_private_access(db, character_id, viewer)
    now = datetime.utcnow()
    try:
        attr = regen.settle_character(db, character_id, now)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка пересчёта восстановления персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось получить состояние восстановления")
    if not attr:
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    try:
        eligible = regen.is_regen_eligible(db, character_id)
    except SQLAlchemyError as e:
        logger.error(f"rest-status: не удалось проверить is_npc персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось получить состояние восстановления")

    if not eligible:
        return schemas.RestStatusResponse(
            character_id=character_id,
            is_resting=False,
            busy_reason=None,
            base_regen_percent_per_hour=REGEN_PERCENT_PER_HOUR,
            regen_percent_per_hour=REGEN_PERCENT_PER_HOUR,
            satiety=None,
        )

    try:
        busy_reason = regen.get_busy_reason(db, character_id, now)
    except SQLAlchemyError as e:
        logger.error(f"rest-status: ошибка чтения занятости персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось получить состояние восстановления")

    # FEAT-272: food and drink are separate slots; their regen bonuses add up.
    infos = {}
    satiety_bonus = 0.0
    for row in regen.get_satieties(db, character_id):
        infos[row.kind or SATIETY_KIND_FOOD] = _build_satiety_info(row, now)
        satiety_bonus += float(row.regen_bonus or 0.0)
    regen_rate = REGEN_PERCENT_PER_HOUR * (1.0 + satiety_bonus)
    satiety_info = infos.get(SATIETY_KIND_FOOD)
    drink_info = infos.get(SATIETY_KIND_DRINK)
    asleep_since, sleep_factor = regen.get_sleep(db, character_id)
    regen_rate *= sleep_factor
    shrine_until, shrine_bonus = regen.get_shrine_regen(db, character_id)
    if shrine_until is None or shrine_until <= now:
        shrine_until, shrine_bonus = None, 0.0
    regen_rate *= 1.0 + shrine_bonus

    return schemas.RestStatusResponse(
        character_id=character_id,
        is_resting=busy_reason is None,
        busy_reason=busy_reason,
        base_regen_percent_per_hour=REGEN_PERCENT_PER_HOUR,
        regen_percent_per_hour=regen_rate,
        satiety=satiety_info,
        drink=drink_info,
        asleep_since=asleep_since,
        shrine_regen_bonus=shrine_bonus,
        shrine_regen_until=shrine_until,
    )


@router.post("/internal/settle-regen", response_model=schemas.SettleRegenResponse)
def settle_regen_bulk(
    payload: schemas.SettleRegenRequest,
    db: Session = Depends(get_db),
    _internal=Depends(verify_internal_token),
):
    """Internal: settle regen for several characters, one short transaction each.

    Только service-to-service: требует заголовок `X-Internal-Token` (FEAT-169).
    """
    settled, missing = [], []
    for character_id in payload.character_ids:
        try:
            attr = regen.settle_character(db, character_id)
        except SQLAlchemyError as e:
            logger.error(f"settle-regen: ошибка для персонажа {character_id}: {e}")
            raise HTTPException(status_code=500, detail="Ошибка пересчёта восстановления")
        if attr is None:
            missing.append(character_id)
        else:
            settled.append(character_id)
    return schemas.SettleRegenResponse(settled=settled, missing=missing)


def _storm_damage_amount(maximum: int, pct: float) -> int:
    """ceil(max × pct / 100) without float noise (e.g. 100 × 10 % → 10, not 11)."""
    if maximum <= 0 or pct <= 0:
        return 0
    return math.ceil(round(maximum * pct / 100, 6))


@router.post("/internal/storm-damage", response_model=schemas.StormDamageResponse)
def apply_storm_damage(
    payload: schemas.StormDamageRequest,
    db: Session = Depends(get_db),
    _internal=Depends(verify_internal_token),
):
    """Internal (FEAT-214 §3.7): storm rocking on a ship deck.

    Per character, one short transaction: lock → settle regen → subtract a share
    of max HP / stamina. HP never drops below `min_health` and is never raised
    (a character already at/below the floor keeps their HP); stamina floors at 0.

    Только service-to-service: требует заголовок `X-Internal-Token`.
    """
    applied, missing = [], []
    for item in payload.items:
        character_id = item.character_id
        try:
            attr = regen.lock_attributes(db, character_id)
            if attr is None:
                db.rollback()
                missing.append(character_id)
                continue

            stats_changed = regen.settle_regen(db, attr)

            hp_before = int(attr.current_health or 0)
            st_before = int(attr.current_stamina or 0)
            dh = _storm_damage_amount(int(attr.max_health or 0), item.health_pct)
            ds = _storm_damage_amount(int(attr.max_stamina or 0), item.stamina_pct)

            if hp_before <= payload.min_health:
                hp_after = hp_before
            else:
                hp_after = max(payload.min_health, hp_before - dh)
            st_after = max(0, st_before - ds)

            attr.current_health = hp_after
            attr.current_stamina = st_after
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            logger.error(f"storm-damage: ошибка для персонажа {character_id}: {e}")
            raise HTTPException(status_code=500, detail="Ошибка применения урона от шторма")

        if stats_changed:
            regen.reconcile_perks_after_expiry(db, character_id)
        applied.append(schemas.StormDamageApplied(
            character_id=character_id,
            health_before=hp_before,
            health_after=hp_after,
            stamina_before=st_before,
            stamina_after=st_after,
        ))
    return schemas.StormDamageResponse(applied=applied, missing=missing)


@router.post("/internal/skill-cast", response_model=schemas.SkillCastResponse)
def skill_cast(
    payload: schemas.SkillCastRequest,
    db: Session = Depends(get_db),
    _internal=Depends(verify_internal_token),
):
    """Internal (FEAT-238 §3.6): a skill used in an RP post.

    One transaction: lock caster + targets (ascending id), settle regen, check
    mana/energy («Не хватает маны: нужно X, есть Y») and that every target is
    conscious, spend the costs, apply peaceful restores clamped at max (the
    caster's own restore applies after the spend). On a refusal nothing is
    spent (settle results are kept). Caller: locations-service only.
    """
    try:
        result, expired = crud.apply_skill_cast(db, payload)
    except crud.SkillCastError as e:
        for character_id in e.expired:
            regen.reconcile_perks_after_expiry(db, character_id)
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"skill-cast: ошибка БД: {e}")
        raise HTTPException(status_code=500, detail="Не удалось применить навык")
    for character_id in expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    logger.info(
        "skill-cast: caster=%s mana=%s energy=%s restores=%s",
        payload.caster_id, payload.cost_mana, payload.cost_energy, len(payload.restores),
    )
    return result


@router.post(
    "/internal/{character_id}/satiety",
    response_model=schemas.SatietyApplyResponse,
    status_code=201,
)
def apply_satiety(
    character_id: int,
    payload: schemas.SatietyApplyRequest,
    db: Session = Depends(get_db),
    _internal=Depends(verify_internal_token),
):
    """Internal: eat food or drink — settle, reject if that slot is taken, apply
    modifiers and instant recovery, create the satiety row. One transaction.

    FEAT-272: `kind` picks the slot ('food' | 'drink'); one of each may be active.

    Только service-to-service: требует заголовок `X-Internal-Token` (FEAT-169).
    """
    kind = payload.kind
    bonus_table = SATIETY_REGEN_BONUS_BY_KIND[kind]
    if payload.rarity not in bonus_table:
        raise HTTPException(status_code=400, detail="Недопустимая редкость еды")
    unknown = [k for k in payload.modifiers if k not in crud.VALID_FLAT_BONUS_KEYS]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимые модификаторы еды: {', '.join(sorted(unknown))}",
        )
    # FEAT-274: a negative value is harmful food / drink — it takes the resource away.
    recovery = payload.recovery.dict()
    recovery_applied = {}

    modifiers = {k: v for k, v in payload.modifiers.items() if v}
    now = datetime.utcnow()
    try:
        attr = regen.lock_attributes(db, character_id)
        if attr is None:
            db.rollback()
            raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

        expired = regen.settle_regen(db, attr, now)
        if regen.get_satiety(db, character_id, kind) is not None:
            # Keep the settle result, then reject.
            db.commit()
            if expired:
                regen.reconcile_perks_after_expiry(db, character_id)
            raise HTTPException(status_code=409, detail=SATIETY_TAKEN_MESSAGES[kind])

        if modifiers:
            # FEAT-195: food primaries carry their derived effects like gear;
            # the exact negation on expiry reverses them (eff deltas telescope).
            crud._apply_modifiers_internal(db, character_id, modifiers)

        for resource in ("health", "mana", "energy", "stamina"):
            amount = int(recovery.get(f"{resource}_recovery", 0) or 0)
            if amount:
                current = int(getattr(attr, f"current_{resource}") or 0)
                maximum = int(getattr(attr, f"max_{resource}") or 0)
                after = _apply_food_recovery(resource, current, maximum, amount)
                setattr(attr, f"current_{resource}", after)
                if after != current:
                    recovery_applied[resource] = after - current

        satiety = models.CharacterSatiety(
            character_id=character_id,
            kind=kind,
            item_id=payload.item_id,
            source_item_name=payload.source_item_name,
            rarity=payload.rarity,
            regen_bonus=bonus_table[payload.rarity],
            modifiers=modifiers,
            started_at=now,
            expires_at=regen.satiety_expires_at(now, payload.duration_hours),
        )
        db.add(satiety)
        db.commit()
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка применения сытости персонажу {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось применить сытость")

    stats_changed = bool(modifiers) or expired
    info = _build_satiety_info(satiety, now)
    if stats_changed:
        regen.reconcile_perks_after_expiry(db, character_id)

    logger.info(
        f"Персонаж {character_id}: сытость {kind} (item_id={payload.item_id}) до {info.expires_at}"
    )
    return schemas.SatietyApplyResponse(
        satiety=info, stats_changed=stats_changed, recovery_applied=recovery_applied,
    )


def _apply_food_recovery(resource: str, current: int, maximum: int, amount: int) -> int:
    """FEAT-274: the resource value after an instant food / drink recovery.

    A positive amount restores up to the maximum. A negative one (harmful food)
    takes the resource away with a floor, like the ship storm: HP never drops
    below `HARMFUL_FOOD_MIN_HEALTH` and a character already at / below it keeps
    their HP; mana, energy and stamina floor at `HARMFUL_FOOD_MIN_OTHER`.
    """
    if amount >= 0:
        return max(0, min(current + amount, maximum))
    floor = HARMFUL_FOOD_MIN_HEALTH if resource == "health" else HARMFUL_FOOD_MIN_OTHER
    if current <= floor:
        return current
    return max(floor, current + amount)

# -----------------------------
# 4. Прокачка (upgrade)
# -----------------------------
@router.post("/{character_id}/upgrade", response_model=schemas.AttributesResponse)
async def upgrade_attributes(
    character_id: int,
    upgrade_request: schemas.StatsUpgradeRequest,
    db: Session = Depends(get_db),
    current_user: UserRead = Depends(get_current_user_via_http),
):
    verify_character_ownership(db, character_id, current_user.id)
    logger.info(f"Запрос на прокачку статов у персонажа {character_id}")
    # --- Логика прокачки из вашего примера (запрос в character-service, списание stat_points, и т.д.) ---
    try:
        async with httpx.AsyncClient() as client:
            # FEAT-171 §3.5: internal twin C1i + X-Internal-Token.
            full_profile_url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/full_profile"
            resp = await client.get(full_profile_url, headers=_internal_token_headers())
            if resp.status_code != 200:
                raise HTTPException(status_code=404, detail="Character not found")
            char_data = resp.json()
            available_stat_points = char_data.get("stat_points", 0)
    except httpx.RequestError as e:
        logger.exception(f"Ошибка при запросе к character-service: {e}")
        raise HTTPException(status_code=500, detail="Failed to communicate with character-service")

    total_needed = (
        upgrade_request.strength +
        upgrade_request.agility +
        upgrade_request.intelligence +
        upgrade_request.endurance +
        upgrade_request.health +
        upgrade_request.energy +
        upgrade_request.mana +
        upgrade_request.stamina +
        upgrade_request.charisma +
        upgrade_request.luck +
        upgrade_request.stealth
    )
    if total_needed == 0:
        raise HTTPException(status_code=400, detail="No stats to upgrade")
    if available_stat_points < total_needed:
        raise HTTPException(status_code=400, detail="Not enough stat points")

    # Списываем stat_points
    try:
        async with httpx.AsyncClient() as client:
            deduct_url = f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/deduct_points"
            payload = {"points_to_deduct": total_needed}
            resp = await client.put(deduct_url, json=payload, headers=_internal_token_headers())
            if resp.status_code != 200:
                raise HTTPException(status_code=500, detail="Failed to deduct stat points")
            deduct_response = resp.json()
            remaining_points = deduct_response.get("remaining_points", available_stat_points - total_needed)
    except httpx.RequestError as e:
        logger.exception(f"Ошибка при списании stat_points: {e}")
        raise HTTPException(status_code=500, detail="Failed to communicate with character-service")

    # Применяем прокачку
    try:
        attr = db.query(models.CharacterAttributes).filter(
            models.CharacterAttributes.character_id == character_id
        ).with_for_update().first()
        if not attr:
            raise HTTPException(status_code=404, detail="Attributes not found")

        # FEAT-164: credit passive regen / satiety expiry before the upgrade.
        # (Perk reconcile below runs anyway.)
        regen.settle_regen(db, attr)

        # FEAT-195: same path as equipment / perks / food — derived stats move
        # by k * (eff(new) - eff(old)), resources by floor(m * eff) deltas.
        crud.apply_attribute_modifiers(attr, {
            "strength": upgrade_request.strength,
            "agility": upgrade_request.agility,
            "intelligence": upgrade_request.intelligence,
            "endurance": upgrade_request.endurance,
            "health": upgrade_request.health,
            "energy": upgrade_request.energy,
            "mana": upgrade_request.mana,
            "stamina": upgrade_request.stamina,
            "charisma": upgrade_request.charisma,
            "luck": upgrade_request.luck,
            "stealth": upgrade_request.stealth,
        })

        db.commit()
        db.refresh(attr)
    except SQLAlchemyError as e:
        db.rollback()
        raise HTTPException(status_code=500, detail="Failed to upgrade attributes")

    # Re-evaluate perks — upgrading stats can meet/unmeet attribute conditions
    # (FEAT-143 dynamic perks). Non-fatal.
    try:
        from perk_evaluator import reconcile_perks
        # In a worker thread: the check asks character-service, which calls back
        # into this service. On the event loop that froze both until the timeout.
        await run_in_threadpool(reconcile_perks, db, character_id)
    except Exception as e:
        logger.error(f"Ошибка reconcile-perks после апгрейда {character_id}: {e}")

    updated_attributes = {
        "strength": attr.strength,
        "agility": attr.agility,
        "intelligence": attr.intelligence,
        "endurance": attr.endurance,
        "health": attr.health,
        "max_health": attr.max_health,
        "current_health": attr.current_health,
        "mana": attr.mana,
        "max_mana": attr.max_mana,
        "current_mana": attr.current_mana,
        "energy": attr.energy,
        "max_energy": attr.max_energy,
        "stamina": attr.stamina,
        "max_stamina": attr.max_stamina,
        "current_stamina": attr.current_stamina,
        "charisma": attr.charisma,
        "luck": attr.luck,
        "stealth": attr.stealth,
        "dodge": attr.dodge,
        "critical_hit_chance": attr.critical_hit_chance,
        "res_physical": attr.res_physical,
        "res_catting": attr.res_catting,
        "res_crushing": attr.res_crushing,
        "res_piercing": attr.res_piercing,
        "res_magic": attr.res_magic,
        "res_fire": attr.res_fire,
        "res_ice": attr.res_ice,
        "res_watering": attr.res_watering,
        "res_electricity": attr.res_electricity,
        "res_sainting": attr.res_sainting,
        "res_wind": attr.res_wind,
        "res_damning": attr.res_damning,
        "res_effects": attr.res_effects,
    }

    return schemas.AttributesResponse(
        message="Stats upgraded successfully",
        stat_points_remaining=remaining_points,
        updated_attributes=updated_attributes
    )


# -----------------------------
# 5. apply_modifiers (общий)
# -----------------------------
@router.post("/{character_id}/apply_modifiers")
def apply_modifiers(
    character_id: int,
    modifiers: dict,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Применяем модификаторы к CharacterAttributes.

    Только для межсервисных вызовов (FEAT-167): требуется заголовок
    `X-Internal-Token`.
    FEAT-195: crud.apply_attribute_modifiers — 'health', 'mana', 'energy',
    'stamina' => max_/current_ через floor(m * eff); основные статы (сила,
    ловкость, ...) двигают производные на k * (eff(new) - eff(old));
    остальные поля (damage, res_fire и т.д.) просто складываем.
    """
    with db.begin():
        attr = db.query(models.CharacterAttributes).filter(
            models.CharacterAttributes.character_id == character_id
        ).with_for_update().first()

        if not attr:
            raise HTTPException(status_code=404, detail="Character attributes not found")

        # FEAT-164: credit passive regen / satiety expiry first.
        satiety_expired = regen.settle_regen(db, attr)

        crud.apply_attribute_modifiers(attr, modifiers)

        db.flush()

    if satiety_expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    db.refresh(attr)
    return {"detail": "Modifiers applied successfully"}

# -----------------------------
# 6. Восстановление (recover)
# -----------------------------
@router.post("/{character_id}/recover")
def recover_resources(
    character_id: int,
    recovery: dict,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Восстанавливаем здоровье, ману, энергию, выносливость (current_*) но не превышаем max_*.

    Только для межсервисных вызовов (FEAT-167): требуется заголовок
    `X-Internal-Token`.
    """
    with db.begin():
        attr = db.query(models.CharacterAttributes).filter(
            models.CharacterAttributes.character_id == character_id
        ).with_for_update().first()
        if not attr:
            raise HTTPException(status_code=404, detail="Character attributes not found")

        # FEAT-164: credit passive regen / satiety expiry first.
        satiety_expired = regen.settle_regen(db, attr)

        health_rec = recovery.get("health_recovery", 0)
        mana_rec = recovery.get("mana_recovery", 0)
        energy_rec = recovery.get("energy_recovery", 0)
        stamina_rec = recovery.get("stamina_recovery", 0)

        new_health = min(attr.current_health + health_rec, attr.max_health)
        attr.current_health = max(0, new_health)

        new_mana = min(attr.current_mana + mana_rec, attr.max_mana)
        attr.current_mana = max(0, new_mana)

        new_energy = min(attr.current_energy + energy_rec, attr.max_energy)
        attr.current_energy = max(0, new_energy)

        new_stamina = min(attr.current_stamina + stamina_rec, attr.max_stamina)
        attr.current_stamina = max(0, new_stamina)

        db.flush()

    if satiety_expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    db.refresh(attr)
    return {"detail": "Resources recovered successfully"}

@router.put("/{character_id}/active_experience")
def update_active_experience(
    character_id: int,
    request: schemas.UpdateActiveExperienceRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Увеличивает или уменьшает active_experience на указанное значение.
    request.amount > 0 => добавляем
    request.amount < 0 => снимаем

    Только для межсервисных вызовов (FEAT-167): требуется заголовок
    `X-Internal-Token`.
    """
    attr = db.query(models.CharacterAttributes).filter(
        models.CharacterAttributes.character_id == character_id
    ).first()

    if not attr:
        raise HTTPException(status_code=404, detail="Character attributes not found")

    new_value = attr.active_experience + request.amount
    if new_value < 0:
        # На ваше усмотрение: либо разрешаем уходить в минус, либо блокируем
        raise HTTPException(status_code=400, detail="active_experience cannot be negative")

    attr.active_experience = new_value

    db.commit()
    db.refresh(attr)

    return {
        "detail": "Active experience updated",
        "active_experience": attr.active_experience
    }


@router.put("/{character_id}/passive_experience")
def update_passive_experience(
    character_id: int,
    request: schemas.UpdatePassiveExperienceRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Увеличивает или уменьшает passive_experience на указанное значение.
    request.amount > 0 => добавляем
    request.amount < 0 => снимаем

    Только для межсервисных вызовов (FEAT-167): требуется заголовок
    `X-Internal-Token`.

    FEAT-241: положительное начисление приходит вместе с таким же активным
    опытом (1 к 1). Списание (amount < 0) активный опыт не трогает.
    """
    attr = db.query(models.CharacterAttributes).filter(
        models.CharacterAttributes.character_id == character_id
    ).first()

    if not attr:
        raise HTTPException(status_code=404, detail="Character attributes not found")

    new_value = (attr.passive_experience or 0) + request.amount
    if new_value < 0:
        raise HTTPException(status_code=400, detail="passive_experience cannot be negative")

    attr.passive_experience = new_value
    if request.amount > 0:
        attr.active_experience = (attr.active_experience or 0) + request.amount

    db.commit()
    db.refresh(attr)

    return {
        "detail": "Passive experience updated",
        "passive_experience": attr.passive_experience,
        "active_experience": attr.active_experience,
    }


@router.post("/{character_id}/consume_stamina")
def consume_stamina(
    character_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Списывает указанное количество выносливости (stamina) у персонажа.

    Только для межсервисных вызовов (FEAT-167): требуется заголовок
    `X-Internal-Token`.

    Запрос:
      {
          "amount": <целое число>
      }

    Если у персонажа недостаточно выносливости, возвращается ошибка.
    В случае успеха возвращается сообщение и оставшаяся выносливость.
    """
    amount = payload.get("amount")
    if amount is None or not isinstance(amount, int):
        raise HTTPException(status_code=400, detail="Поле 'amount' обязательно и должно быть целым числом")

    # FEAT-164: row lock (was missing) + passive regen settle before the check.
    attr = regen.lock_attributes(db, character_id)
    if not attr:
        db.rollback()
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    try:
        satiety_expired = regen.settle_regen(db, attr)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка пересчёта восстановления персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении выносливости")

    insufficient = attr.current_stamina < amount
    if not insufficient:
        attr.current_stamina -= amount
    try:
        # Commits the spend, or only the settle result when stamina is short.
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при списании выносливости: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении выносливости")
    if satiety_expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    if insufficient:
        raise HTTPException(status_code=400, detail="Недостаточно выносливости для списания")
    db.refresh(attr)

    return {
        "detail": "Выносливость списана успешно",
        "current_stamina": attr.current_stamina
    }


@router.post("/{character_id}/refund_stamina", response_model=schemas.RefundStaminaResponse)
def refund_stamina(
    character_id: int,
    payload: schemas.RefundStaminaRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Возвращает (рефандит) выносливость персонажу. Парный к consume_stamina эндпоинт (FEAT-128).

    Запрос:
      {
          "amount": <положительное целое число (>=1)>
      }

    Поведение:
      - Использует SELECT ... FOR UPDATE на строке атрибутов — конкурентные рефанды
        не двойно начислят.
      - Прибавляет `amount` к current_stamina, но кэпит на max_stamina.
      - Избыточный рефанд молча обрезается (не ошибка).
      - amount<=0 отвергается через Pydantic (422).

    Аутентификация: как у consume_stamina — только для межсервисных вызовов
    (FEAT-167), требуется заголовок `X-Internal-Token`.
    """
    attr, refunded = crud.refund_stamina(db, character_id, payload.amount)
    if attr is None:
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    return schemas.RefundStaminaResponse(
        character_id=attr.character_id,
        current_stamina=int(attr.current_stamina or 0),
        max_stamina=int(attr.max_stamina or 0),
        refunded=int(refunded),
    )


# -----------------------------
# 7. Admin: обновление атрибутов (partial update, без ограничений прокачки)
# -----------------------------
@router.put("/admin/{character_id}", response_model=schemas.CharacterAttributesResponse)
def admin_update_attributes(
    character_id: int,
    data: schemas.AdminAttributeUpdate,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("characters:update")),
):
    attr = regen.lock_attributes(db, character_id)
    if not attr:
        db.rollback()
        raise HTTPException(status_code=404, detail="Attributes not found")

    # FEAT-164: settle first; admin values then overwrite, anchor stays "now".
    satiety_expired = regen.settle_regen(db, attr)

    update_data = data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(attr, field, value)

    try:
        db.commit()
        db.refresh(attr)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при админском обновлении атрибутов: {e}")
        raise HTTPException(status_code=500, detail="Failed to update attributes")

    if satiety_expired:
        regen.reconcile_perks_after_expiry(db, character_id)
        db.refresh(attr)

    # Log experience changes to character-service (fire-and-forget)
    logged_fields = []
    if "passive_experience" in update_data:
        logged_fields.append(f"пассивный опыт → {update_data['passive_experience']}")
    if "active_experience" in update_data:
        logged_fields.append(f"активный опыт → {update_data['active_experience']}")

    if logged_fields:
        try:
            httpx.post(
                f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/logs",
                json={
                    "event_type": "admin_experience_change",
                    "description": f"Опыт изменён администратором: {', '.join(logged_fields)}",
                    "metadata": {
                        "passive_experience": update_data.get("passive_experience"),
                        "active_experience": update_data.get("active_experience"),
                        "admin_action": True,
                    },
                },
                headers=_internal_token_headers(),
                timeout=5.0,
            )
        except Exception:
            pass

    return attr


# -----------------------------
# 8. Admin: пересчёт производных статов
# -----------------------------
# FEAT-195: the rebuild needs what the character wears (inventory owns the item
# maths: sharpening, gems, durability, slot type).
RECALCULATE_BATCH_SIZE = 100
INVENTORY_MODIFIERS_TIMEOUT = 15.0


def _fetch_equipment_modifiers(character_ids) -> Optional[dict]:
    """{character_id: {stat: value}} from inventory-service, or None on any failure."""
    url = f"{settings.INVENTORY_SERVICE_URL.rstrip('/')}/internal/equipment-modifiers"
    try:
        resp = httpx.post(
            url,
            json={"character_ids": list(character_ids)},
            headers=_internal_token_headers(),
            timeout=INVENTORY_MODIFIERS_TIMEOUT,
        )
    except httpx.HTTPError as e:
        logger.error(f"[recalculate] inventory-service недоступен: {e}")
        return None
    if resp.status_code != 200:
        logger.error(f"[recalculate] inventory-service ответил {resp.status_code}")
        return None
    try:
        raw = resp.json().get("modifiers")
        return {int(cid): (mods or {}) for cid, mods in raw.items()}
    except (ValueError, AttributeError, TypeError):
        logger.error("[recalculate] некорректный ответ inventory-service")
        return None


@router.post("/{character_id}/recalculate")
def recalculate_attributes_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("characters:update")),
):
    """
    FEAT-195: абсолютный пересчёт производных статов с учётом снаряжения,
    перков и активной еды (crud.rebuild_derived_stats). Основные статы, урон,
    крит. урон и уязвимости не трогаются. Идемпотентен.
    Инвентарь недоступен -> 502, ничего не записано.
    """
    attr = regen.lock_attributes(db, character_id)
    if attr is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    # The row stays locked during the read-only inventory call: a concurrent
    # equip waits on apply_modifiers and lands its delta after this rebuild.
    modifiers = _fetch_equipment_modifiers([character_id])
    if modifiers is None:
        db.rollback()
        raise HTTPException(status_code=502, detail="Не удалось получить снаряжение персонажа")

    try:
        expired = regen.settle_regen(db, attr)
        crud.rebuild_derived_stats(db, attr, modifiers.get(character_id, {}))
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка пересчёта атрибутов персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось пересчитать атрибуты")
    if expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    return {"detail": "Attributes recalculated", "character_id": character_id}


@router.post("/internal/{character_id}/sync-level", response_model=schemas.SyncLevelResponse)
def sync_level_resources_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    FEAT-196: character-service сообщает, что уровень/класс персонажа мог
    измениться. Уровень и класс читаются из `characters`; максимумы ресурсов
    ставятся абсолютно (база + кап(очки) + уровень×ставка класса). Рост
    максимума двигает текущее значение на ту же разницу, падение — обрезает
    текущее. Идемпотентен. Только для межсервисных вызовов (X-Internal-Token,
    /attributes/internal/ закрыт nginx снаружи).
    """
    attr = regen.lock_attributes(db, character_id)
    if attr is None:
        db.rollback()
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    try:
        # Regen accrued so far is settled against the OLD max first.
        expired = regen.settle_regen(db, attr)
        level, class_id = crud.get_level_and_class(db, character_id)
        crud.sync_level_resources(attr, level, class_id)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка синхронизации ресурсов персонажа {character_id} по уровню: {e}")
        raise HTTPException(status_code=500, detail="Не удалось обновить ресурсы персонажа")
    if expired:
        regen.reconcile_perks_after_expiry(db, character_id)
    db.refresh(attr)
    return {
        "character_id": character_id,
        "level": level,
        "id_class": class_id,
        "max_health": attr.max_health,
        "max_mana": attr.max_mana,
        "max_energy": attr.max_energy,
        "max_stamina": attr.max_stamina,
    }


# -----------------------------
# 8b. Admin: grant/deduct active experience
# -----------------------------
@router.post("/admin/{character_id}/grant_active_xp", response_model=schemas.GrantActiveXpResponse)
def admin_grant_active_xp(
    character_id: int,
    data: schemas.GrantActiveXpRequest,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("characters:update")),
):
    """
    Выдаёт или снимает активный опыт персонажу. Итог клампается до 0.
    """
    try:
        new_value = crud.grant_active_experience(db, character_id, data.delta)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при изменении активного опыта: {e}")
        raise HTTPException(status_code=500, detail="Не удалось изменить активный опыт")

    if new_value is None:
        raise HTTPException(status_code=404, detail="Атрибуты персонажа не найдены")

    # Fire-and-forget лог в character-service
    try:
        httpx.post(
            f"{settings.CHARACTER_SERVICE_URL}/characters/internal/{character_id}/logs",
            json={
                "event_type": "admin_experience_change",
                "description": f"Админ изменил активный опыт на {data.delta:+d} (итог: {new_value})",
                "metadata": {
                    "active_experience": new_value,
                    "delta": data.delta,
                    "admin_action": True,
                },
            },
            headers=_internal_token_headers(),
            timeout=5.0,
        )
    except Exception:
        pass

    return {"character_id": character_id, "active_experience": new_value}


# -----------------------------
# 9. Admin: удаление атрибутов
# -----------------------------
@router.delete("/{character_id}")
def admin_delete_attributes(
    character_id: int,
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("characters:delete")),
):
    attr = db.query(models.CharacterAttributes).filter(
        models.CharacterAttributes.character_id == character_id
    ).first()
    if not attr:
        raise HTTPException(status_code=404, detail="Attributes not found")

    try:
        db.delete(attr)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении атрибутов: {e}")
        raise HTTPException(status_code=500, detail="Failed to delete attributes")

    return {"detail": "Attributes deleted"}


# -----------------------------
# 10. Admin: batch recalculate all characters
# -----------------------------
@router.post("/admin/recalculate_all")
def admin_recalculate_all(
    db: Session = Depends(get_db),
    admin: UserRead = Depends(require_permission("characters:update")),
):
    """
    FEAT-195: пересчитывает производные статы ВСЕХ персонажей с учётом
    снаряжения, перков и еды (crud.rebuild_derived_stats). Батчи по 100:
    один запрос в inventory-service на батч, коммит на батч. Батч, для
    которого инвентарь не ответил, пропускается (ничего не записано) и
    попадает в `skipped`. Идемпотентен — можно запускать повторно.
    """
    all_ids = [
        row[0] for row in db.query(models.CharacterAttributes.character_id)
        .order_by(models.CharacterAttributes.character_id).all()
    ]
    db.rollback()  # end the read snapshot before the locked batches
    total = len(all_ids)
    logger.info(f"[recalculate_all] Starting gear-aware rebuild for {total} characters")

    count = 0
    skipped = []
    for start in range(0, total, RECALCULATE_BATCH_SIZE):
        chunk = all_ids[start:start + RECALCULATE_BATCH_SIZE]
        try:
            attrs = (
                db.query(models.CharacterAttributes)
                .filter(models.CharacterAttributes.character_id.in_(chunk))
                .with_for_update()
                .all()
            )
            modifiers = _fetch_equipment_modifiers(chunk)
            if modifiers is None:
                db.rollback()
                skipped.extend(chunk)
                logger.error(f"[recalculate_all] batch skipped: {chunk[0]}..{chunk[-1]}")
                continue
            expired_ids = []
            for attr in attrs:
                if regen.settle_regen(db, attr):
                    expired_ids.append(attr.character_id)
                crud.rebuild_derived_stats(db, attr, modifiers.get(attr.character_id, {}))
            db.commit()
        except SQLAlchemyError as e:
            db.rollback()
            skipped.extend(chunk)
            logger.error(f"[recalculate_all] batch {chunk[0]}..{chunk[-1]} failed: {e}")
            continue
        count += len(attrs)
        for character_id in expired_ids:
            regen.reconcile_perks_after_expiry(db, character_id)
        logger.info(f"[recalculate_all] Committed batch — {count}/{total} characters rebuilt")

    logger.info(f"[recalculate_all] Done — {count} rebuilt, {len(skipped)} skipped")
    return {"detail": f"Recalculated {count} characters", "count": count, "skipped": skipped}


# -----------------------------
# 11. Cumulative Stats: GET
# -----------------------------
@router.get("/{character_id}/cumulative_stats", response_model=schemas.CumulativeStatsResponse)
def get_cumulative_stats(
    character_id: int,
    db: Session = Depends(get_db),
    viewer: Optional[UserRead] = Depends(get_optional_user),
):
    """
    Returns all cumulative stat counters for a character.
    If no row exists, returns all zeros without creating a row.

    Private (FEAT-171 §3.4 A3, style B): содержит заработанное/потраченное золото.
    """
    visibility.require_private_access(db, character_id, viewer)
    row = crud.get_cumulative_stats(db, character_id)
    if row is None:
        # Return default zeros without persisting
        return schemas.CumulativeStatsResponse(character_id=character_id)
    return row


# -----------------------------
# 12. Cumulative Stats: Increment (internal, service-to-service)
# -----------------------------
@router.post("/cumulative_stats/increment")
def increment_cumulative_stats(
    payload: schemas.CumulativeStatsIncrement,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Atomically increments cumulative stat counters for a character.
    Creates the row lazily if it doesn't exist.

    Только для межсервисных вызовов (FEAT-167 #17): требуется заголовок
    `X-Internal-Token`. Эндпоинт не только крутит счётчики (`pve_kills`,
    `pvp_wins`, суммарный урон, серии побед), но и открывает перки —
    без авторизации это бесплатная прокачка снаружи.
    """
    from crud import CUMULATIVE_STATS_COLUMNS

    # Validate field names to prevent SQL injection
    invalid_fields = []
    for field in payload.increments:
        if field not in CUMULATIVE_STATS_COLUMNS:
            invalid_fields.append(field)
    if payload.set_max:
        for field in payload.set_max:
            if field not in CUMULATIVE_STATS_COLUMNS:
                invalid_fields.append(field)
    if payload.resets:
        for field in payload.resets:
            if field not in CUMULATIVE_STATS_COLUMNS:
                invalid_fields.append(field)

    if invalid_fields:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимые поля: {', '.join(invalid_fields)}"
        )

    try:
        crud.increment_cumulative_stats(
            db,
            character_id=payload.character_id,
            increments=payload.increments,
            set_max=payload.set_max or {},
            resets=payload.resets or {},
        )
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении кумулятивной статистики: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении статистики")

    # Reconcile perks after stat update — activate/deactivate by current
    # conditions (FEAT-143 dynamic perks).
    newly_unlocked = []
    try:
        from perk_evaluator import reconcile_perks
        newly_unlocked = reconcile_perks(db, payload.character_id).get("granted", [])
    except Exception as e:
        logger.error(f"Ошибка при проверке перков для персонажа {payload.character_id}: {e}")
        # Non-fatal: stats are already updated, perks will be checked next time

    # Evaluate titles after stat update (non-fatal)
    try:
        resp = httpx.post(
            f"{settings.CHARACTER_SERVICE_URL}/characters/internal/evaluate-titles",
            json={"character_id": payload.character_id},
            headers=_internal_token_headers(),
            timeout=5.0,
        )
    except Exception as e:
        logger.error(f"Title evaluation error for character {payload.character_id}: {e}")

    return {"detail": "Stats updated", "newly_unlocked_perks": newly_unlocked}


@router.post("/internal/{character_id}/reconcile-perks")
def reconcile_perks_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    _internal=Depends(verify_internal_token),
):
    """Internal (service-to-service): re-evaluate all perks for a character —
    activate those whose conditions now hold, deactivate those that no longer
    do (FEAT-143 dynamic perks). Called on gear change, level-up, etc.

    Требует заголовок `X-Internal-Token` (FEAT-169). Внутрипроцессные вызовы
    `reconcile_perks` (GET /{cid}/perks, апгрейд, regen.py) не затронуты.
    """
    try:
        # FEAT-164: settle passive regen / satiety expiry first.
        regen.settle_character(db, character_id)
        from perk_evaluator import reconcile_perks
        result = reconcile_perks(db, character_id)
        return {"detail": "Perks reconciled", **result}
    except Exception as e:
        logger.error(f"Ошибка reconcile-perks для персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Perk reconcile failed")


app.include_router(router)
