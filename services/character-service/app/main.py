import os
import httpx
from datetime import datetime, timedelta
from fastapi import FastAPI, Depends, APIRouter, HTTPException, Query, Body, BackgroundTasks
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.orm import Session
import asyncio
import models, schemas, crud
import locations_client
import activity_lock
import reputation_crud
import reputation_notify
import law_core
import law_crud
import law_facility
import law_notify
import patrol_crud
import shadow_crud
import renown_crud
import faction_territory
import caravan_escort_crud
import caravan_escort_public
import sea_crud
import unique_mobs
import npc_fate
import location_events  # noqa: F401  FEAT-218 R10: registers the visit_location hook
import npc_follow  # FEAT-253: registers the follow-on-move hook (escorted NPCs)
from database import SessionLocal, engine
from config import settings
from producer import (
    send_character_approved_notification,
    publish_character_inventory,
    publish_character_skills,
    publish_character_attributes,
    send_title_unlocked_notification,
    send_character_request_rejected_notification,
)
from typing import List, Dict, Optional
from fastapi.middleware.cors import CORSMiddleware
from auth_http import (
    get_admin_user,
    get_current_user_via_http,
    get_optional_user,
    require_permission,
    verify_internal_token,
    OAUTH2_SCHEME,
    UserRead,
)
from visibility import can_view_private, require_private_access
from sqlalchemy import bindparam, text, or_
import logging

# Universal subrace skill applied to all subraces (1-16)
SUBRACE_SKILL_ID = 7  # "Выживание"

# Лимит персонажей на аккаунт настраивается через settings.MAX_CHARACTERS_PER_USER
# (0 = без ограничений). Читается через crud.get_character_limit() в момент проверки.

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("character-service")

app = FastAPI()

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
router = APIRouter(prefix="/characters")
# Зависимость для получения сессии базы данных
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def verify_character_ownership(db: Session, character_id: int, user_id: int):
    """Check that the character belongs to the given user."""
    result = db.execute(text("SELECT user_id FROM characters WHERE id = :cid"), {"cid": character_id}).fetchone()
    if not result:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if result[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")


# Создание заявки на персонажа
@router.post("/requests/", response_model=schemas.CharacterRequest)
async def create_character_request(request: schemas.CharacterRequestCreate, db: Session = Depends(get_db), current_user = Depends(get_current_user_via_http)):
    """
    Создание заявки на персонажа.
    """
    # ВАЖНО (§3.1, test_endpoint_auth.py): проверка владельца идёт ПЕРВОЙ,
    # до любой доменной валидации — иначе вместо 403 вернётся 400/404.
    if request.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете создавать заявки только для себя")

    user_id = request.user_id
    # Доменная валидация (§3.2): 400 с русским сообщением
    await crud.validate_character_request_payload(db, request, user_id)

    try:
        db_request = crud.create_character_request(db, request, user_id)
        return db_request
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при создании заявки: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании заявки на персонажа.")


# Создание заявки на присвоение существующего персонажа
@router.post("/requests/claim", response_model=schemas.ClaimRequestResponse)
def create_claim_request(
    data: schemas.ClaimRequestCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Создаёт заявку на присвоение существующего свободного персонажа.
    """
    # 1. Check character exists
    character = db.query(models.Character).filter(models.Character.id == data.character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    # 2. Not NPC
    if character.is_npc:
        raise HTTPException(status_code=400, detail="Нельзя подать заявку на NPC")

    # 3. No owner
    if character.user_id is not None:
        raise HTTPException(status_code=400, detail="Персонаж уже принадлежит другому пользователю")

    # 4. User under character limit (пропускается, если лимит не задан)
    character_limit = crud.get_character_limit()
    if character_limit is not None:
        try:
            char_count = db.execute(
                text("SELECT COUNT(*) FROM users_character WHERE user_id = :uid"),
                {"uid": current_user.id}
            ).scalar() or 0
            if char_count >= character_limit:
                raise HTTPException(
                    status_code=400,
                    detail=f"Достигнут лимит персонажей (максимум {character_limit})"
                )
        except HTTPException:
            raise
        except Exception as e:
            logger.warning(f"Could not check character limit: {e}")

    # 5. No duplicate pending claim
    existing_claim = db.query(models.CharacterRequest).filter(
        models.CharacterRequest.user_id == current_user.id,
        models.CharacterRequest.character_id == data.character_id,
        models.CharacterRequest.request_type == 'claim',
        models.CharacterRequest.status == 'pending',
    ).first()
    if existing_claim:
        raise HTTPException(status_code=409, detail="Вы уже подали заявку на этого персонажа")

    # 6. Create claim request with bio fields copied from character
    db_request = models.CharacterRequest(
        user_id=current_user.id,
        character_id=data.character_id,
        request_type='claim',
        name=character.name,
        id_subrace=character.id_subrace,
        id_race=character.id_race,
        id_class=character.id_class,
        biography=character.biography,
        personality=character.personality,
        appearance=character.appearance,
        background=character.background,
        sex=character.sex,
        age=character.age,
        weight=character.weight,
        height=character.height,
        avatar=character.avatar,
    )
    try:
        db.add(db_request)
        db.commit()
        db.refresh(db_request)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании заявки на присвоение: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании заявки на присвоение персонажа")

    return db_request


# Получение количества персонажей текущего пользователя
@router.get("/my-character-count", response_model=schemas.CharacterCountResponse)
def get_my_character_count(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Возвращает количество персонажей текущего пользователя и лимит.
    """
    try:
        count = db.execute(
            text("SELECT COUNT(*) FROM users_character WHERE user_id = :uid"),
            {"uid": current_user.id}
        ).scalar() or 0
    except Exception as e:
        logger.warning(f"Could not get character count: {e}")
        count = 0

    # limit == null означает, что ограничения нет (settings.MAX_CHARACTERS_PER_USER <= 0)
    return {"count": count, "limit": crud.get_character_limit()}


# ВАЖНО (§3.1): /requests/my объявлен ДО всех маршрутов вида /requests/{request_id},
# иначе "my" будет разобран как значение int-параметра и эндпоинт вернёт 422.
@router.get("/requests/my", response_model=List[schemas.CharacterRequestMy])
async def get_my_character_requests(
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Заявки текущего пользователя (правило 29).

    Выборка жёстко ограничена current_user.id — назвать чужой id невозможно,
    параметра для этого нет.
    """
    try:
        return crud.get_user_requests(db, current_user.id)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении заявок пользователя: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении заявок.")


@router.put("/requests/{request_id}", response_model=schemas.CharacterRequestMy)
async def update_character_request(
    request_id: int,
    payload: schemas.CharacterRequestUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """
    Редактирование и переотправка отклонённой заявки (правило 30).

    Порядок проверок нагруженный: 404 -> владелец (403) -> статус (409) ->
    доменная валидация (400). Проверка владельца всегда идёт до доменной.
    """
    db_request = db.query(models.CharacterRequest).filter(
        models.CharacterRequest.id == request_id
    ).first()
    if not db_request:
        raise HTTPException(status_code=404, detail="Заявка не найдена")

    if db_request.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Вы можете редактировать только свои заявки")

    if db_request.status != "rejected":
        raise HTTPException(
            status_code=409,
            detail="Редактировать можно только отклонённую заявку.",
        )

    # Лимит персонажей считается без учёта самой редактируемой заявки:
    # переотправка не создаёт новую заявку и не должна упираться в лимит из-за себя же.
    await crud.validate_character_request_payload(
        db, payload, current_user.id, exclude_request_id=request_id
    )

    try:
        db_request = crud.resubmit_character_request(db, db_request, payload)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении заявки {request_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении заявки.")

    return crud.serialize_user_request(db, db_request)


# --- Стартовая локация при одобрении (FEAT-154 §3.6) --------------------------

# Шаг 2 цепочки: игрок выбрал точку, но она не подошла — назначена точка по умолчанию.
# Если игрок ничего не выбирал, предупреждение не выдаётся вовсе: назначение точки
# по умолчанию — штатный путь, а не деградация (см. N14).
START_LOCATION_FALLBACK_WARNING = "Выбранная стартовая точка недоступна, назначена точка по умолчанию."
# Шаг 3 цепочки: назначать нечего — это статус-кво (NULL), а не ошибка.
START_LOCATION_UNASSIGNED_WARNING = "Стартовая локация не назначена — обратитесь к администратору."


async def _resolve_start_location(db_request) -> tuple:
    """
    Цепочка разрешения стартовой локации при одобрении заявки (§3.6, D7, D8).

    1. Заявка указывает точку и locations-service подтверждает её -> берём её.
    2. Иначе -> первая точка из курируемого списка. Предупреждение выдаётся только
       если игрок точку выбирал и она не подошла; если выбора не было — это штатный
       путь, и ``location_warning`` остаётся ``None``.
    3. Иначе (список пуст или locations-service недоступен) -> NULL + предупреждение.

    Шаг 3 безопасен: `move_and_post` трактует NULL как «может перемещаться куда
    угодно бесплатно», поэтому персонаж не застревает. Именно поэтому вызов
    классифицирован как graceful, а не критический — функция никогда не бросает
    исключение и никогда не приводит к откату транзакции одобрения.

    :return: кортеж ``(current_location_id, location_warning)``.
    """
    requested_id = getattr(db_request, "start_location_id", None)
    try:
        requested_id = int(requested_id) if requested_id else None
    except (TypeError, ValueError):
        requested_id = None

    try:
        # Шаг 1 — проверяем выбор игрока
        if requested_id:
            is_starting_point = await locations_client.probe_starting_point(requested_id)
            if is_starting_point:
                return requested_id, None
            logger.warning(
                f"Стартовая точка {requested_id} из заявки недоступна "
                f"(ответ проверки: {is_starting_point}), пробуем точку по умолчанию"
            )

        # Шаг 2 — точка по умолчанию
        default_id = await locations_client.get_default_starting_point_id()
        if default_id:
            if requested_id:
                # Игрок выбирал точку, но она не подошла — это деградация.
                return default_id, START_LOCATION_FALLBACK_WARNING
            # Игрок ничего не выбирал: назначение точки по умолчанию штатно,
            # предупреждать модератора не о чем.
            logger.info(
                f"Заявка без выбранной стартовой точки: назначена точка по умолчанию {default_id}"
            )
            return default_id, None
    except Exception as e:  # pragma: no cover - defensive, шаг обязан быть graceful
        logger.warning(f"Не удалось разрешить стартовую локацию: {e}")

    # Шаг 3 — статус-кво: локация не назначена
    logger.warning(
        "Стартовая локация не назначена: не подтверждена выбранная точка и нет точки по умолчанию"
    )
    return None, START_LOCATION_UNASSIGNED_WARNING


# Эндпоинт для одобрения заявки
@router.post("/requests/{request_id}/approve")
async def approve_character_request(request_id: int, db: Session = Depends(get_db), current_user = Depends(require_permission("characters:approve")), token: str = Depends(OAUTH2_SCHEME)):
    """
    Одобряет заявку на создание персонажа:
    1) Проверяем, что заявка существует и имеет статус 'pending'.
    2) Разрешаем стартовый набор по паре (class_id, origin_id) — crud.resolve_starter_kit,
       ровно один вызов: результат идёт и на выдачу, и в слепок characters.granted_kit.
    3) Создаем запись персонажа в БД с currency_balance из стартового набора,
       registered_at, origin_id, skitaltsy_since_* и слепком granted_kit.
    4) Генерируем атрибуты по колонке subraces.stat_preset (presets.py — мёртвый код).
    5) Отправляем стартовые предметы в inventory-service (graceful).
    6) Формируем список навыков: класс + подрасовый (SUBRACE_SKILL_ID=7), вызываем skills-service (graceful).
    7) Создаем атрибуты через attributes-service.
    8) Обновляем персонажа (id_attributes).
    8.5) Разрешаем стартовую локацию по цепочке §3.6 (graceful).
    9) Меняем статус заявки на "approved".
    10) Привязываем персонажа к пользователю (через user-service).
    11) Отправляем уведомление через RabbitMQ.
    """
    try:
        logger.info(f"Начало обработки заявки с ID {request_id}")

        # 1) Проверка существования заявки + double-approve guard
        db_request = db.query(models.CharacterRequest).filter(models.CharacterRequest.id == request_id).first()
        if not db_request:
            raise HTTPException(status_code=404, detail="Заявка не найдена")
        if db_request.status != "pending":
            raise HTTPException(status_code=400, detail="Заявка уже обработана")

        logger.info(f"Заявка с ID {request_id} найдена, статус: {db_request.status}")

        # 1.5) Проверка лимита персонажей (пропускается, если лимит не задан)
        character_limit = crud.get_character_limit()
        if character_limit is not None:
            try:
                char_count = db.execute(
                    text("SELECT COUNT(*) FROM users_character WHERE user_id = :uid"),
                    {"uid": db_request.user_id}
                ).scalar() or 0
                if char_count >= character_limit:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Достигнут лимит персонажей (максимум {character_limit})"
                    )
            except HTTPException:
                raise
            except Exception as e:
                logger.warning(f"Could not check character limit: {e}")

        # --- CLAIM approval branch ---
        if getattr(db_request, 'request_type', 'creation') == 'claim':
            character_id = db_request.character_id
            if not character_id:
                raise HTTPException(status_code=400, detail="Заявка на присвоение не содержит ID персонажа")

            character = db.query(models.Character).filter(models.Character.id == character_id).first()
            if not character:
                raise HTTPException(status_code=404, detail="Персонаж не найден")
            if character.user_id is not None:
                raise HTTPException(status_code=400, detail="Персонаж уже принадлежит другому пользователю")

            # Set owner on the existing character
            character.user_id = db_request.user_id
            db.flush()

            # Mark request as approved
            crud.update_character_request_status(db, request_id, "approved", auto_commit=False)

            # Assign character to user in user-service
            assign_result = await crud.assign_character_to_user(db_request.user_id, character_id, token=token)
            if not assign_result:
                db.rollback()
                raise HTTPException(status_code=500, detail="Не удалось присвоить персонажа пользователю")

            db.commit()
            logger.info(f"Заявка на присвоение #{request_id} одобрена: персонаж {character_id} присвоен пользователю {db_request.user_id}")

            # Send notification (non-blocking)
            try:
                await send_character_approved_notification(db_request.user_id, character.name)
            except Exception as e:
                logger.warning(f"Не удалось отправить уведомление: {e}")

            return {"message": f"Персонаж с ID {character_id} успешно присвоен пользователю."}

        # 2) Разрешаем стартовый набор — ЕДИНСТВЕННЫЙ вызов резолвера в этом хендлере
        #    (правила 12a-12d, решение D17). Один и тот же результат идёт и на выдачу,
        #    и в слепок characters.granted_kit, поэтому паспорт не может разойтись
        #    с тем, что персонажу действительно выдали.
        class_id = db_request.id_class
        origin_id = getattr(db_request, "origin_id", None) or 0
        resolved_kit = crud.resolve_starter_kit(db, class_id, origin_id)

        kit_items = list(resolved_kit.get("items") or [])
        kit_skills = list(resolved_kit.get("skills") or [])
        currency_amount = resolved_kit.get("currency_amount") or 0

        # Слепок = результат резолвера + момент выдачи (N10)
        granted_kit_snapshot = dict(resolved_kit)
        granted_kit_snapshot["items"] = kit_items
        granted_kit_snapshot["skills"] = kit_skills
        granted_kit_snapshot["currency_amount"] = currency_amount
        granted_kit_snapshot["granted_at"] = datetime.utcnow().isoformat()

        logger.info(
            f"Стартовый набор для класса {class_id} / происхождения {origin_id} "
            f"(источник: {resolved_kit.get('resolved_from')}): {len(kit_items)} предметов, "
            f"{len(kit_skills)} навыков, {currency_amount} валюты"
        )

        # 2.5) Разрешаем пресет подрасы — ЕДИНСТВЕННЫЙ вызов в этом хендлере
        #      (FEAT-155, по образцу D17). Один и тот же результат уходит и в
        #      character-attributes-service (шаг 7), и в слепок
        #      characters.starting_attributes, поэтому паспорт не может
        #      разойтись с тем, что персонажу действительно начислили.
        attributes = crud.generate_attributes_for_subrace(db, db_request.id_subrace)
        logger.info(f"Сгенерированы атрибуты для подрасы {db_request.id_subrace}")
        starting_attributes_snapshot = crud.normalize_starting_attributes(attributes)

        # 3) Создаем предварительную запись персонажа с нулевым балансом (flush, не commit).
        #    Золото набора начисляется проводкой starter_kit перед единым коммитом (FEAT-181 C1).
        new_character = crud.create_preliminary_character(
            db, db_request,
            auto_commit=False,
            granted_kit=granted_kit_snapshot,
            starting_attributes=starting_attributes_snapshot,
        )
        logger.info(f"Создан персонаж с ID {new_character.id}, золото набора к начислению: {currency_amount}")

        # 4) Атрибуты уже разрешены на шаге 2.5 — второй раз резолвер не зовём.

        # 5) Отправка запроса на создание инвентаря (graceful — не блокирует одобрение)
        if kit_items:
            # Transform starter kit format to inventory-service format
            items_to_add = [{"item_id": item["item_id"], "quantity": item.get("quantity", 1)} for item in kit_items]
            try:
                inventory_response = await crud.send_inventory_request(new_character.id, items_to_add)
                if inventory_response:
                    logger.info(f"Инвентарь создан для персонажа {new_character.id}")
                else:
                    logger.warning(f"Не удалось создать инвентарь для персонажа {new_character.id}, продолжаем без предметов")
            except Exception as e:
                logger.warning(f"Ошибка при создании инвентаря для персонажа {new_character.id}: {e}")
        else:
            logger.info("Нет стартовых предметов для добавления")

        # 6) Назначение навыков (graceful — не блокирует одобрение)
        # Extract skill IDs from starter kit skills JSON
        skill_ids_for_character = [skill["skill_id"] for skill in kit_skills]
        # Add universal subrace skill
        skill_ids_for_character.append(SUBRACE_SKILL_ID)

        if skill_ids_for_character:
            try:
                skills_response = await crud.send_skills_presets_request(
                    character_id=new_character.id,
                    skill_ids=skill_ids_for_character
                )
                if skills_response:
                    logger.info(f"Навыки назначены для персонажа {new_character.id}")
                else:
                    logger.warning(f"Не удалось назначить навыки для персонажа {new_character.id}, продолжаем без навыков")
            except Exception as e:
                logger.warning(f"Ошибка при назначении навыков для персонажа {new_character.id}: {e}")

        # 7) Создаем атрибуты через attributes-service
        # FEAT-196: level/class in the body — the row is only flushed here.
        # A copy: `attributes` is also the `starting_attributes` snapshot.
        attributes_response = await crud.send_attributes_request(
            new_character.id,
            {**attributes, "level": new_character.level, "id_class": new_character.id_class},
        )
        if attributes_response:
            logger.info(f"Атрибуты созданы для персонажа {new_character.id}")
        else:
            logger.error("Ошибка при создании атрибутов")
            db.rollback()
            raise HTTPException(status_code=500, detail="Не удалось создать атрибуты")

        # 8) Обновляем персонажа с зависимостями (flush, не commit)
        updated_character = crud.update_character_with_dependencies(
            db, new_character.id,
            skills_id=None,
            attributes_id=attributes_response['id'],
            auto_commit=False
        )
        logger.info(f"Персонаж с ID {new_character.id} обновлен с id_attributes={attributes_response['id']}")

        # 8.5) Стартовая локация — graceful-цепочка §3.6 (решения D7, D8).
        # Ни один шаг не откатывает транзакцию: если locations-service недоступен,
        # персонаж создаётся с current_location_id = NULL и предупреждением.
        current_location_id, location_warning = await _resolve_start_location(db_request)
        try:
            updated_character.current_location_id = current_location_id
            db.flush()
        except SQLAlchemyError as e:
            logger.warning(f"Не удалось записать стартовую локацию персонажу {new_character.id}: {e}")

        # 9) Ставим заявке статус "approved" (flush, не commit)
        crud.update_character_request_status(db, request_id, "approved", auto_commit=False)
        logger.info(f"Заявка с ID {request_id} одобрена")

        # 10) Привязываем персонажа к пользователю
        assign_result = await crud.assign_character_to_user(db_request.user_id, updated_character.id, token=token)
        if assign_result:
            logger.info(f"Персонаж с ID {updated_character.id} успешно присвоен пользователю {db_request.user_id}")
        else:
            logger.error("Не удалось присвоить персонажа пользователю")
            db.rollback()
            raise HTTPException(status_code=500, detail="Не удалось присвоить персонажа пользователю")

        # 10.5) FEAT-181 C1: золото стартового набора — проводка из казны региона стартовой
        #       локации (без локации — «Казна Скитальцев»). Последний шаг перед коммитом:
        #       строка казны не держится открытой через HTTP-вызовы выше.
        crud.post_starter_kit(
            db, new_character.id, currency_amount, current_location_id,
            metadata={"class_id": class_id, "origin_id": origin_id, "request_id": request_id},
        )

        # Единый commit для шагов 3, 8, 9, 10.5 — после успешного выполнения всех критических шагов
        db.commit()
        logger.info("Все изменения в БД зафиксированы единым коммитом")

        # 11) Отправляем уведомление через RabbitMQ (non-blocking, async)
        try:
            await send_character_approved_notification(db_request.user_id, new_character.name)
            logger.info(f"Уведомление отправлено пользователю {db_request.user_id}")
        except Exception as e:
            logger.warning(f"Не удалось отправить уведомление: {e}")

        # 12) Публикуем в RabbitMQ очереди для параллельной обработки (alongside HTTP calls)
        # Inventory queue
        if kit_items:
            try:
                items_to_publish = [{"item_id": item["item_id"], "quantity": item.get("quantity", 1)} for item in kit_items]
                await publish_character_inventory(new_character.id, items_to_publish)
            except Exception as e:
                logger.warning(f"Не удалось опубликовать инвентарь в RabbitMQ: {e}")

        # Skills queue
        if skill_ids_for_character:
            try:
                await publish_character_skills(new_character.id, skill_ids_for_character)
            except Exception as e:
                logger.warning(f"Не удалось опубликовать навыки в RabbitMQ: {e}")

        # Attributes queue
        try:
            await publish_character_attributes(new_character.id, attributes)
        except Exception as e:
            logger.warning(f"Не удалось опубликовать атрибуты в RabbitMQ: {e}")

        logger.info(f"Завершение обработки заявки с ID {request_id}")
        return {
            "message": f"Персонаж с ID {new_character.id} успешно создан и присвоен пользователю.",
            "current_location_id": current_location_id,
            "location_warning": location_warning,
        }

    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при одобрении заявки: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    except Exception as e:
        db.rollback()
        logger.error(f"Непредвиденная ошибка при одобрении заявки: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


# ============================================================
# Admin endpoints — must be placed BEFORE /{character_id} routes
# ============================================================

@router.get("/admin/list", response_model=schemas.AdminCharacterListResponse)
def admin_list_characters(
    q: str = Query("", description="Search by character name"),
    user_id: Optional[int] = Query(None),
    level_min: Optional[int] = Query(None),
    level_max: Optional[int] = Query(None),
    id_race: Optional[int] = Query(None),
    id_class: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:read")),
):
    """
    Paginated list of player characters with search and filters. Admin only.

    NPCs and mobs live in the same `characters` table but are managed in their
    own admin sections (/admin/npcs, /admin/mob-templates), so they are
    excluded here.
    """
    try:
        query = db.query(models.Character).filter(models.Character.is_npc == False)

        if q:
            query = query.filter(models.Character.name.ilike(f"%{q}%"))
        if user_id is not None:
            query = query.filter(models.Character.user_id == user_id)
        if level_min is not None:
            query = query.filter(models.Character.level >= level_min)
        if level_max is not None:
            query = query.filter(models.Character.level <= level_max)
        if id_race is not None:
            query = query.filter(models.Character.id_race == id_race)
        if id_class is not None:
            query = query.filter(models.Character.id_class == id_class)

        total = query.count()
        offset = (page - 1) * page_size
        items = query.order_by(models.Character.id).offset(offset).limit(page_size).all()

        return schemas.AdminCharacterListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
        )
    except SQLAlchemyError as e:
        logger.error(f"Error fetching admin character list: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


async def _evaluate_titles_with_book(db: Session, character_id: int):
    """Автовыдача титулов с книгой опыта, без лишних походов в inventory-service.

    Три шага (ревью #3 и #4):
      1. решение — чисто чтение, сети не касается;
      2. множитель книги — ТОЛЬКО если титул реально открылся и у него есть
         пассивный опыт. На надевании предмета, когда титулов не открылось,
         обращений в inventory-service не происходит вовсе, поэтому круг
         «инвентарь ждёт нас, мы ждём инвентарь» не возникает;
      3. запись — одна транзакция, сетевых вызовов внутри нет.

    Осознанный размен: на шаге 2 транзакция уже открыта чтениями шага 1, то есть
    соединение БД удерживается на время запроса (до 5 с). Ветка редкая — титул
    открывается считанные разы за жизнь персонажа, — а «чинить» это откатом
    сессии НЕЛЬЗЯ: откат протухает загруженные объекты и ломает вызывающего
    (см. запись про battle-pass в docs/ISSUES.md). Вызов асинхронный, event loop
    не блокируется; при недоступном inventory-service множитель = 1.0.
    """
    candidates = crud.find_unlockable_titles(db, character_id)
    if not candidates:
        return []

    xp_multiplier = None
    if crud.title_reward_needs_the_book(candidates):
        xp_multiplier = await crud.get_character_xp_multiplier_async(
            character_id, crud.XP_SOURCE_TITLE,
        )
    return crud.grant_unlocked_titles(
        db, character_id, candidates, xp_multiplier=xp_multiplier,
    )


ECONOMY_ADJUST_PERMISSION = "economy:adjust"


def _require_balance_permission(user) -> None:
    """FEAT-181: changing a character's or NPC's gold needs economy:adjust on top of the
    route's own permission (403 otherwise)."""
    if ECONOMY_ADJUST_PERMISSION not in (getattr(user, "permissions", None) or []):
        raise HTTPException(status_code=403, detail="Недостаточно прав для изменения баланса")


@router.get("/admin/{character_id:int}", response_model=schemas.AdminCharacterListItem)
def admin_get_character(
    character_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:read")),
):
    """FEAT-200: one player character in the admin list shape (the admin card by a direct link).
    NPCs / mobs are excluded like in /admin/list -> 404. The `:int` converter keeps literal
    /admin/<section> paths (list, npcs, law, ...) from being shadowed."""
    character = db.query(models.Character).filter(
        models.Character.id == character_id,
        models.Character.is_npc == False,
    ).first()
    if character is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    return character


@router.put("/admin/{character_id}")
async def admin_update_character(
    character_id: int,
    data: schemas.AdminCharacterUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:update")),
    token: str = Depends(OAUTH2_SCHEME),
):
    """
    Admin update of character fields (level, stat_points, currency_balance).
    When level is changed, syncs passive_experience in attributes-service
    so that XP is never below the minimum threshold for the new level.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    update_data = data.dict(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    # Validation
    if "level" in update_data and update_data["level"] < 1:
        raise HTTPException(status_code=400, detail="Уровень должен быть >= 1")
    if "stat_points" in update_data and update_data["stat_points"] < 0:
        raise HTTPException(status_code=400, detail="Очки характеристик должны быть >= 0")
    if "currency_balance" in update_data and update_data["currency_balance"] < 0:
        raise HTTPException(status_code=400, detail="Баланс не может быть отрицательным")

    old_level = character.level
    old_stat_points = character.stat_points
    old_currency_balance = character.currency_balance

    # FEAT-181 C5: the balance is never set through the ORM. A changed value needs
    # economy:adjust and becomes an admin_adjust posting (delta computed under the row lock).
    # The admin card always sends the balance, so an unchanged value is simply ignored.
    target_balance = update_data.pop("currency_balance", None)
    if target_balance is not None and target_balance != old_currency_balance:
        _require_balance_permission(current_user)
    else:
        target_balance = None

    for field, value in update_data.items():
        setattr(character, field, value)

    # Auto-grant stat_points when admin increases level without explicitly changing stat_points.
    # The frontend always sends stat_points in the payload, so we compare against the old DB value
    # instead of checking key presence: if the sent stat_points equals the old value, the admin
    # didn't intentionally change it, and we should auto-grant level_diff * 10.
    if "level" in update_data:
        level_diff = update_data["level"] - old_level
        stat_points_changed_by_admin = (
            "stat_points" in update_data and update_data["stat_points"] != old_stat_points
        )
        if level_diff > 0 and not stat_points_changed_by_admin:
            character.stat_points = old_stat_points + level_diff * 10

    try:
        if target_balance is not None:
            adjusted = crud.admin_set_balance(
                db, character_id, target_balance,
                actor_user_id=current_user.id,
                comment=crud.ADMIN_CARD_ADJUST_COMMENT,
                metadata={"source": "admin_character_card"},
            )
            if adjusted is not None:
                old_currency_balance = adjusted[0]
        db.commit()
        db.refresh(character)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Error updating character {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    except crud.econ_ledger.EconomyError as e:
        db.rollback()
        logger.error(f"Balance adjustment failed for character {character_id}: {e}")
        raise HTTPException(status_code=400, detail="Не удалось изменить баланс")

    # FEAT-196: resource maximums follow the level (up or down); non-fatal.
    if character.level != old_level:
        await asyncio.to_thread(crud.notify_level_changed, character_id)

    # Log admin changes to character log
    try:
        if "level" in update_data and character.level != old_level:
            crud.create_character_log(db, character_id, "admin_level_change",
                f"Уровень изменён администратором: {old_level} → {character.level}",
                {"old_level": old_level, "new_level": character.level, "admin_action": True})
        if "stat_points" in update_data and character.stat_points != old_stat_points:
            crud.create_character_log(db, character_id, "admin_stat_change",
                f"Очки характеристик изменены администратором: {old_stat_points} → {character.stat_points}",
                {"old_value": old_stat_points, "new_value": character.stat_points, "field": "stat_points", "admin_action": True})
        if target_balance is not None and character.currency_balance != old_currency_balance:
            crud.create_character_log(db, character_id, "admin_currency_change",
                f"Баланс изменён администратором: {old_currency_balance} → {character.currency_balance}",
                {"old_value": old_currency_balance, "new_value": character.currency_balance, "admin_action": True})
    except Exception as e:
        logger.warning(f"Failed to log admin changes for character {character_id}: {e}")

    # Sync passive_experience when level is changed
    if "level" in update_data:
        new_level = update_data["level"]
        threshold = db.query(models.LevelThreshold).filter(
            models.LevelThreshold.level_number == new_level
        ).first()
        required_experience = threshold.required_experience if threshold else 0

        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                # Fetch current passive_experience
                resp = await client.get(
                    f"{settings.ATTRIBUTES_SERVICE_URL}{character_id}/passive_experience",
                    headers=headers,
                )
                if resp.status_code == 200:
                    passive_experience = resp.json().get("passive_experience", 0)
                    # Only update if current XP is below the threshold for the new level
                    if passive_experience < required_experience:
                        put_resp = await client.put(
                            f"{settings.ATTRIBUTES_SERVICE_URL}admin/{character_id}",
                            json={"passive_experience": required_experience},
                            headers=headers,
                        )
                        if put_resp.status_code == 200:
                            logger.info(
                                f"Synced passive_experience for character {character_id} "
                                f"to {required_experience} (level {new_level})"
                            )
                        else:
                            logger.warning(
                                f"Failed to update passive_experience for character {character_id}: "
                                f"{put_resp.status_code} - {put_resp.text}"
                            )
                else:
                    logger.warning(
                        f"Failed to fetch passive_experience for character {character_id}: "
                        f"{resp.status_code} - {resp.text}"
                    )
        except Exception as e:
            logger.warning(f"Error syncing XP for character {character_id} after level change: {e}")

        # Trigger title evaluation after admin level change (non-fatal)
        try:
            newly_unlocked = await _evaluate_titles_with_book(db, character_id)
            if newly_unlocked and character.user_id:
                for title_info in newly_unlocked:
                    try:
                        await send_title_unlocked_notification(
                            character.user_id, title_info["name"]
                        )
                    except Exception as e:
                        logger.warning(f"Не удалось отправить уведомление о титуле: {e}")
        except Exception as e:
            logger.warning(f"Ошибка при оценке титулов после изменения уровня для персонажа {character_id}: {e}")

    return {"detail": "Character updated", "character_id": character.id}


# ============================================================
# FEAT-162 — перенос персонажа администратором
# ============================================================
# Порядок операций — это и есть суть фичи (§3.3): КАЖДАЯ очистка выполняется
# ДО изменения состояния, а само изменение — одна локальная транзакция.
#
#   сбой отмены сбора      -> 502, не записано ничего
#   сбой гашения намерений -> 502, персонаж НЕ перенесён
#   сбой коммита           -> намерения погашены, персонаж НЕ перенесён
#                             (эквивалент «вышел и вернулся»)
#
# Нет такого порядка, при котором персонаж окажется в новой локации, сохранив
# живые намерения в старой.


def _is_in_battle(db: Session, character_id: int) -> bool:
    """Активный бой по общей БД (таблицы battle-service, только чтение)."""
    row = db.execute(
        text(
            "SELECT 1 FROM battles b "
            "JOIN battle_participants bp ON b.id = bp.battle_id "
            "WHERE bp.character_id = :cid "
            "AND b.status IN ('pending', 'in_progress') "
            "AND bp.dropped_out_at IS NULL LIMIT 1"
        ),
        {"cid": character_id},
    ).fetchone()
    return row is not None


def _is_in_dungeon_run(db: Session, character_id: int) -> bool:
    """Незавершённый забег в подземелье (таблицы dungeon-service, только чтение)."""
    row = db.execute(
        text(
            "SELECT 1 FROM dungeon_sessions ds "
            "JOIN dungeon_session_members dsm ON ds.id = dsm.session_id "
            "WHERE dsm.character_id = :cid "
            "AND ds.status IN ('forming', 'active') LIMIT 1"
        ),
        {"cid": character_id},
    ).fetchone()
    return row is not None


async def _prepare_move(db: Session, character_id: int, from_location_id, gather_reason: str) -> bool:
    """Steps 4–7 of a forced move (admin teleport, FEAT-180 home teleport scroll):
    refuse in battle / a dungeon run (409), cancel gathering, expire the intentions
    in the location being left (502 when locations-service fails — nothing moved),
    FEAT-212: release an active caravan escort job (no pay) before the move.
    Returns whether a gathering was cancelled."""
    # 4. Бой — отказ: выдёргивание из боя оставило бы бой неразрешимым.
    if _is_in_battle(db, character_id):
        raise HTTPException(status_code=409, detail="Персонаж находится в бою — перенос невозможен")

    # 5. Подземелье — отказ: забег привязан к локации подземелья и несёт
    #    состояние для остальных участников.
    if _is_in_dungeon_run(db, character_id):
        raise HTTPException(
            status_code=409,
            detail="Персонаж находится в подземелье — перенос невозможен",
        )

    # 6. Сбор ресурсов отменяем (идемпотентно, с возвратом 50% выносливости).
    try:
        cancel_payload = await locations_client.cancel_gathering(
            character_id, reason=gather_reason,
        )
    except locations_client.LocationsServiceError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Не удалось подготовить перенос: {e}. Перенос отменён.",
        )
    gathering_cancelled = bool(cancel_payload.get("cancelled"))

    # 7. Гашение намерений и заявок в покидаемой локации + роспуск группы.
    #    Критический шаг: при сбое персонаж НЕ переносится.
    try:
        await locations_client.notify_character_left_location(character_id, from_location_id)
    except locations_client.LocationsServiceError as e:
        raise HTTPException(
            status_code=502,
            detail=f"Не удалось подготовить перенос: {e}. Перенос отменён.",
        )

    # FEAT-212 3.5: охранник каравана снимается с охраны (без оплаты) — иначе
    # караван утащил бы его обратно на следующем шаге.
    try:
        released = caravan_escort_crud.release(db, character_id)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Не удалось снять персонажа {character_id} с охраны каравана: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    if released.notice is not None:
        law_notify.publish([released.notice])
    return gathering_cancelled


@router.post("/admin/{character_id}/move", response_model=schemas.AdminMoveCharacterResponse)
async def admin_move_character(
    character_id: int,
    data: schemas.AdminMoveCharacterRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:teleport")),
):
    """Перенести персонажа в произвольную локацию (только админ).

    Игнорирует обычные правила перемещения (соседство локаций, выносливость,
    кулдаун), но воспроизводит все побочные эффекты ухода из локации.

    Разрешение `characters:teleport` намеренно не выдано ни одной роли:
    админ получает его автоматически, модератор — нет (`characters:update`
    для этого не годится, он есть и у модератора).
    """
    if data.new_location_id is None or data.new_location_id <= 0:
        raise HTTPException(status_code=422, detail="Некорректный идентификатор локации")

    # 1. Персонаж. Блокировка строки здесь НЕ берётся: дальше идут HTTP-вызовы,
    #    и держать `FOR UPDATE` через сеть нельзя. Строка перечитывается под
    #    блокировкой в `crud.apply_admin_move`, уже без внешних вызовов.
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    from_location_id = character.current_location_id

    # 2. Локация назначения должна существовать (заодно даёт имя для журнала).
    to_location_name = crud._get_location_name(db, data.new_location_id)
    if to_location_name is None:
        raise HTTPException(status_code=404, detail="Локация назначения не найдена")
    # FEAT-213 G2: в морской зоне никто не стоит (на палубу корабля переносить можно — модерация).
    if sea_crud.is_sea_zone(db, data.new_location_id):
        db.rollback()
        raise HTTPException(status_code=409, detail=sea_crud.MSG_OPEN_SEA)

    # 3. Та же локация — безусловный no-op ДО любых проверок и очисток:
    #    ни записи в журнале, ни гашения намерений, ни сброса кулдауна.
    if from_location_id is not None and int(from_location_id) == int(data.new_location_id):
        return schemas.AdminMoveCharacterResponse(
            detail="Персонаж уже находится в этой локации",
            character_id=character_id,
            moved=False,
            from_location_id=from_location_id,
            from_location_name=to_location_name,
            to_location_id=data.new_location_id,
            to_location_name=to_location_name,
            gathering_cancelled=False,
        )

    from_location_name = crud._get_location_name(db, from_location_id)

    # 4–7. Бой/подземелье — отказ; сбор отменён, намерения погашены.
    gathering_cancelled = await _prepare_move(db, character_id, from_location_id, "admin_teleport")

    # 8. Одна локальная транзакция: локация + сброс кулдауна + запись в журнал.
    try:
        crud.apply_admin_move(
            db,
            character_id=character_id,
            from_location_id=from_location_id,
            from_location_name=from_location_name,
            to_location_id=data.new_location_id,
            to_location_name=to_location_name,
            admin_user_id=current_user.id,
            admin_username=current_user.username,
            gathering_cancelled=gathering_cancelled,
        )
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при переносе персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")

    return schemas.AdminMoveCharacterResponse(
        detail="Персонаж перенесён",
        character_id=character_id,
        moved=True,
        from_location_id=from_location_id,
        from_location_name=from_location_name,
        to_location_id=data.new_location_id,
        to_location_name=to_location_name,
        gathering_cancelled=gathering_cancelled,
    )



@router.post("/internal/{character_id}/home-teleport", response_model=schemas.HomeTeleportResponse)
async def internal_home_teleport(
    character_id: int,
    data: schemas.HomeTeleportRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-180 stage 6b: inventory-service moves a character home with a home
    teleport scroll (it checked the scroll and the house). The same side effects
    as the admin move (gathering cancelled, intentions expired, travel cooldown
    reset, a `home_teleport` journal row); 409 in battle, a dungeon run or
    another activity lock, 400 when already there. Lives under
    /characters/internal/ (nginx answers 403 from outside) + X-Internal-Token."""
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    to_location_name = crud._get_location_name(db, data.location_id)
    if to_location_name is None:
        raise HTTPException(status_code=404, detail="Локация назначения не найдена")
    # FEAT-213 G3: a home teleport never lands on a ship's deck or in a sea zone (leaving a deck by scroll is fine)
    sea_refusal = sea_crud.teleport_target_refusal(db, data.location_id)
    if sea_refusal:
        db.rollback()
        raise HTTPException(status_code=409, detail=sea_refusal)
    from_location_id = character.current_location_id
    if from_location_id is not None and int(from_location_id) == int(data.location_id):
        raise HTTPException(status_code=400, detail="Персонаж уже в этой локации")
    lock_text = activity_lock.lock_message(activity_lock.lock_for_character(character))
    if lock_text:
        raise HTTPException(status_code=409, detail=lock_text)
    from_location_name = crud._get_location_name(db, from_location_id)

    gathering_cancelled = await _prepare_move(db, character_id, from_location_id, "home_teleport")
    try:
        crud.apply_admin_move(
            db,
            character_id=character_id,
            from_location_id=from_location_id,
            from_location_name=from_location_name,
            to_location_id=data.location_id,
            to_location_name=to_location_name,
            gathering_cancelled=gathering_cancelled,
            event_type="home_teleport",
            house_room_id=data.house_room_id,
            description=(
                f"Вернулся домой свитком: «{from_location_name or '—'}» → «{to_location_name or '—'}»"
            ),
        )
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при телепорте домой персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    return schemas.HomeTeleportResponse(
        character_id=character_id, from_location_id=from_location_id, location_id=data.location_id,
        location_name=to_location_name, gathering_cancelled=gathering_cancelled,
    )


@router.post("/internal/{character_id}/npc-teleport", response_model=schemas.HomeTeleportResponse)
async def internal_npc_teleport(
    character_id: int,
    data: schemas.NpcTeleportRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-218 R14: locations-service executes an NPC dialogue `teleport` action (it checked the node, the
    dialogue gate and the NPC tier). Mirror of the home teleport: 409 in battle, a dungeon run, jail or another
    activity lock, onto a ship's deck / into a sea zone, or into a closed faction territory; 400 when already
    there; same cleanup (`_prepare_move`) and an `npc_teleport` journal row. Free. Lives under
    /characters/internal/ (nginx answers 403 from outside) + X-Internal-Token."""
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if character.is_npc:
        raise HTTPException(status_code=400, detail="Телепорт доступен только персонажам игроков")
    to_location_name = crud._get_location_name(db, data.location_id)
    if to_location_name is None:
        raise HTTPException(status_code=404, detail="Локация назначения не найдена")
    sea_refusal = sea_crud.teleport_target_refusal(db, data.location_id)
    if sea_refusal:
        db.rollback()
        raise HTTPException(status_code=409, detail=sea_refusal)
    from_location_id = character.current_location_id
    if from_location_id is not None and int(from_location_id) == int(data.location_id):
        raise HTTPException(status_code=400, detail="Персонаж уже в этой локации")
    lock_text = activity_lock.lock_message(activity_lock.lock_for_character(character))
    if lock_text:
        raise HTTPException(status_code=409, detail=lock_text)
    # FEAT-207: a closed faction territory refuses the player, whatever the way in.
    territory_refusal = faction_territory.location_refusal(db, character, data.location_id)
    if territory_refusal:
        db.rollback()
        raise HTTPException(status_code=409, detail=territory_refusal)
    from_location_name = crud._get_location_name(db, from_location_id)
    npc_name = None
    if data.npc_id is not None:
        npc_name = db.execute(
            text("SELECT name FROM characters WHERE id = :id AND is_npc = 1"), {"id": int(data.npc_id)}
        ).scalar()

    gathering_cancelled = await _prepare_move(db, character_id, from_location_id, "npc_teleport")
    try:
        crud.apply_admin_move(
            db,
            character_id=character_id,
            from_location_id=from_location_id,
            from_location_name=from_location_name,
            to_location_id=data.location_id,
            to_location_name=to_location_name,
            gathering_cancelled=gathering_cancelled,
            event_type="npc_teleport",
            description=(
                f"Перенесён НПС{f' «{npc_name}»' if npc_name else ''}: "
                f"«{from_location_name or '—'}» → «{to_location_name or '—'}»"
            ),
        )
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при телепорте НПС персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    return schemas.HomeTeleportResponse(
        character_id=character_id, from_location_id=from_location_id, location_id=data.location_id,
        location_name=to_location_name, gathering_cancelled=gathering_cancelled,
    )


@router.post("/admin/{character_id}/unlink")
async def admin_unlink_character(
    character_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:update")),
    token: str = Depends(OAUTH2_SCHEME),
):
    """
    Unlink a character from its owning user.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    if character.user_id is None:
        raise HTTPException(status_code=400, detail="Персонаж не привязан к пользователю")

    previous_user_id = character.user_id
    headers = {"Authorization": f"Bearer {token}"}

    # Call user-service to delete the user-character relation
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.USER_SERVICE_URL}/users/user_characters/{previous_user_id}/{character_id}",
                headers=headers,
            )
            if resp.status_code not in (200, 404):
                logger.error(f"Failed to delete user-character relation: {resp.status_code} - {resp.text}")
                raise HTTPException(status_code=502, detail="Ошибка при удалении связи пользователь-персонаж")
    except httpx.RequestError as e:
        logger.error(f"Error calling user-service to delete relation: {e}")
        raise HTTPException(status_code=502, detail="Сервис пользователей недоступен")

    # Call user-service to clear current_character
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{settings.USER_SERVICE_URL}/users/{previous_user_id}/clear_current_character",
                json={"character_id": character_id},
                headers=headers,
            )
            if resp.status_code not in (200, 404):
                logger.warning(f"Failed to clear current_character: {resp.status_code} - {resp.text}")
    except httpx.RequestError as e:
        logger.warning(f"Error calling user-service to clear current_character: {e}")

    # Set user_id to None locally
    character.user_id = None
    try:
        db.commit()
        db.refresh(character)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Error unlinking character {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")

    return {
        "detail": "Character unlinked from user",
        "character_id": character_id,
        "previous_user_id": previous_user_id,
    }


class InternalUnlinkRequest(schemas.BaseModel):
    character_id: int


@router.post("/internal/unlink")
async def internal_unlink_character(
    body: InternalUnlinkRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Отвязка персонажа от аккаунта (internal, service-to-service).
    Вызывается battle-service после смертельного дуэля, чтобы "убить"
    персонажа проигравшего.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт наружу как 403, и дополнительно требует заголовок X-Internal-Token.
    Один только nginx не закрывает эндпоинт изнутри compose-сети, а один только
    токен оставляет его публично роутируемым — поэтому нужны оба слоя.
    """
    character = db.query(models.Character).filter(
        models.Character.id == body.character_id
    ).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    if character.user_id is None:
        # Already unlinked — idempotent success
        return {"detail": "Character already unlinked", "character_id": body.character_id}

    previous_user_id = character.user_id

    # Три записи ниже идут в нашу же БД и в один коммит. Ошибку любой из них
    # глотать нельзя: раньше `except Exception` + logger.warning прятали опечатку
    # в имени колонки, и battle-service получал 200 при том, что не выполнилось
    # ничего. Поэтому — единый try/except вокруг всей транзакции и 500 наружу.
    try:
        # Clear user-character relation in shared DB directly (no auth needed)
        # Таблица называется users_character (не user_characters) — см. models
        # user-service и остальные запросы в этом файле.
        db.execute(
            text(
                "DELETE FROM users_character WHERE user_id = :uid AND character_id = :cid"
            ),
            {"uid": previous_user_id, "cid": body.character_id},
        )

        # Clear current_character in users table if it matches.
        # Колонка называется current_character (не current_character_id).
        db.execute(
            text(
                "UPDATE users SET current_character = NULL "
                "WHERE id = :uid AND current_character = :cid"
            ),
            {"uid": previous_user_id, "cid": body.character_id},
        )

        # Set user_id to None on the character
        character.user_id = None
        db.commit()
        db.refresh(character)
    except Exception as e:
        db.rollback()
        logger.error(f"Error unlinking character {body.character_id}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail="Не удалось отвязать персонажа")

    logger.info(
        f"Internal unlink: character {body.character_id} unlinked from user {previous_user_id}"
    )
    return {
        "detail": "Character unlinked from user",
        "character_id": body.character_id,
        "previous_user_id": previous_user_id,
    }


# ============================================================
# Admin Title endpoints — BEFORE /{character_id} routes (FEAT-080)
# ============================================================

@router.get("/admin/titles", response_model=schemas.TitleAdminListResponse)
def admin_list_titles(
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    rarity: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:read")),
):
    """Paginated list of all titles. Admin only."""
    try:
        items, total = crud.get_all_titles_admin(db, page, per_page, search, rarity)
        return schemas.TitleAdminListResponse(
            items=items, total=total, page=page, per_page=per_page
        )
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении списка титулов: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/admin/titles", response_model=schemas.TitleAdminResponse, status_code=201)
def admin_create_title(
    data: schemas.TitleCreateFull,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:create")),
):
    """Create a new title with full fields. Admin only."""
    try:
        title = crud.create_title_full(db, data)
        return schemas.TitleAdminResponse(
            id_title=title.id_title,
            name=title.name,
            description=title.description,
            rarity=title.rarity,
            conditions=title.conditions,
            icon=title.icon,
            sort_order=title.sort_order,
            is_active=title.is_active,
            reward_passive_exp=title.reward_passive_exp,
            reward_active_exp=title.reward_active_exp,
            created_at=title.created_at,
            updated_at=title.updated_at,
            holders_count=0,
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Титул с таким именем уже существует")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании титула: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.put("/admin/titles/{title_id}", response_model=schemas.TitleAdminResponse)
def admin_update_title(
    title_id: int,
    data: schemas.TitleUpdateFull,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:update")),
):
    """Update an existing title. Admin only."""
    try:
        title = crud.update_title_full(db, title_id, data)
        if not title:
            raise HTTPException(status_code=404, detail="Титул не найден")
        holders_count = db.query(models.CharacterTitle).filter(
            models.CharacterTitle.title_id == title_id
        ).count()
        return schemas.TitleAdminResponse(
            id_title=title.id_title,
            name=title.name,
            description=title.description,
            rarity=title.rarity,
            conditions=title.conditions,
            icon=title.icon,
            sort_order=title.sort_order,
            is_active=title.is_active,
            reward_passive_exp=title.reward_passive_exp,
            reward_active_exp=title.reward_active_exp,
            created_at=title.created_at,
            updated_at=title.updated_at,
            holders_count=holders_count,
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Титул с таким именем уже существует")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении титула: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.delete("/admin/titles/{title_id}")
def admin_delete_title(
    title_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:delete")),
):
    """Delete a title. Admin only."""
    try:
        result = crud.delete_title_full(db, title_id)
        if not result:
            raise HTTPException(status_code=404, detail="Титул не найден")
        return {"detail": "Титул удалён"}
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении титула: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/admin/titles/grant")
def admin_grant_title(
    data: schemas.TitleGrantRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:grant")),
):
    """Grant a title to a character. Admin only."""
    # FEAT-168 #6: множитель книги опыта берём до любой работы с БД, чтобы
    # проверка «уже есть титул» и вставка остались в одной транзакции.
    # Обработчик синхронный (обычный `def` — FastAPI уводит его в threadpool),
    # поэтому здесь правильный вариант именно блокирующий.
    xp_multiplier = crud.get_character_xp_multiplier(data.character_id, crud.XP_SOURCE_TITLE)
    try:
        result, status = crud.grant_title(
            db, data.character_id, data.title_id, xp_multiplier=xp_multiplier,
        )
        if status == "title_not_found":
            raise HTTPException(status_code=404, detail="Титул не найден")
        if status == "character_not_found":
            raise HTTPException(status_code=404, detail="Персонаж не найден")
        if status == "already_has":
            return {"detail": "Персонаж уже имеет этот титул"}
        return {"detail": "Титул выдан персонажу"}
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при выдаче титула: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.delete("/admin/titles/grant/{character_id}/{title_id}")
def admin_revoke_title(
    character_id: int,
    title_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("titles:grant")),
):
    """Revoke a title from a character. Admin only."""
    try:
        result = crud.revoke_title(db, character_id, title_id)
        if not result:
            raise HTTPException(status_code=404, detail="Титул не найден у персонажа")
        return {"detail": "Титул отозван у персонажа"}
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при отзыве титула: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


# Internal endpoint for title evaluation (FEAT-080)

class InternalEvaluateTitlesRequest(schemas.BaseModel):
    character_id: int


@router.post("/internal/evaluate-titles")
async def internal_evaluate_titles(
    body: InternalEvaluateTitlesRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Пересчёт и автовыдача титулов персонажу (internal, service-to-service).
    Вызывается character-attributes-service после инкремента накопительных
    характеристик и inventory-service после (сня)надевания предмета.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт наружу как 403, и дополнительно требует заголовок X-Internal-Token.
    """
    # FEAT-168 #6: множитель книги спрашивается только если титул реально
    # открылся (см. _evaluate_titles_with_book). Этот роут зовёт inventory-service
    # после надевания предмета, поэтому безусловный запрос замыкал бы круг.
    try:
        newly_unlocked = await _evaluate_titles_with_book(db, body.character_id)

        # Send notification for each newly unlocked title
        for title_info in newly_unlocked:
            # Get user_id for the character
            character = db.query(models.Character).filter(
                models.Character.id == body.character_id
            ).first()
            if character and character.user_id:
                try:
                    await send_title_unlocked_notification(
                        character.user_id, title_info["name"]
                    )
                except Exception as e:
                    logger.warning(f"Не удалось отправить уведомление о титуле: {e}")

        return {"newly_unlocked_titles": newly_unlocked}
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при оценке титулов для персонажа {body.character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/internal/titles/grant", response_model=schemas.InternalTitleGrantOut)
async def internal_grant_title(
    body: schemas.InternalTitleGrantIn,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-233: выдача титула-награды за задание (locations-service, после коммита сдачи).

    Идемпотентно: если титул у персонажа уже есть — 200 с ``already_had`` (повтор запроса,
    титул за другое задание или выданный вручную — не ошибка). Новый титул выдаётся как
    админский (``is_custom``, через ``crud.grant_title``: опыт за титул с книгой опыта,
    запись в журнал персонажа) и игрок получает то же уведомление «Вы получили новый титул»,
    что и при автовыдаче. 404 — титула или персонажа нет.
    """
    title = db.query(models.Title).filter(models.Title.id_title == body.title_id).first()
    if title is None:
        raise HTTPException(status_code=404, detail="Титул не найден")
    character = db.query(models.Character).filter(models.Character.id == body.character_id).first()
    if character is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    title_name, user_id = title.name, character.user_id
    has_it = db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == body.character_id,
        models.CharacterTitle.title_id == body.title_id,
    ).first() is not None
    if has_it:
        return {"granted": False, "already_had": True, "title_name": title_name}

    # FEAT-168 #6: the XP-book multiplier is resolved before the check-and-insert (and only when the title
    # carries XP at all — no needless call to inventory-service)
    xp_multiplier = None
    if (title.reward_passive_exp or 0) > 0 or (title.reward_active_exp or 0) > 0:
        xp_multiplier = await crud.get_character_xp_multiplier_async(body.character_id, crud.XP_SOURCE_TITLE)
    try:
        result, status = crud.grant_title(db, body.character_id, body.title_id, xp_multiplier=xp_multiplier)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при выдаче титула {body.title_id} персонажу {body.character_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    if status == "title_not_found":
        raise HTTPException(status_code=404, detail="Титул не найден")
    if status == "character_not_found":
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    granted = status == "granted"
    if granted and user_id:
        try:
            await send_title_unlocked_notification(user_id, title_name)
        except Exception as e:  # the title is already committed — a lost notification is not an error
            logger.warning(f"Не удалось отправить уведомление о титуле: {e}")
    return {"granted": granted, "already_had": not granted, "title_name": title_name}


# Эндпоинт для удаления персонажа (enhanced with cascade cleanup)
@router.delete("/{character_id}")
async def delete_character(
    character_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:delete")),
    token: str = Depends(OAUTH2_SCHEME),
):
    """
    Удаление персонажа по его ID с каскадной очисткой зависимых сервисов.

    Порядок важен. Очистка в соседних сервисах идёт по HTTP и не может войти в
    транзакцию нашей БД, поэтому полной атомарности здесь не существует.
    Выбираем безопасный режим отказа: сначала удаляем строку персонажа, и
    только после успешного коммита запускаем best-effort очистку. Если удаление
    падает — данные персонажа целы, и админ видит ошибку. Обратный порядок
    (как было раньше) при падении оставлял «выпотрошенного» персонажа: инвентарь,
    навыки и атрибуты уже стёрты, а сам персонаж остался в списке.

    Цена такого порядка — при падении очистки в соседях остаются осиротевшие
    строки (инвентарь/навыки/атрибуты несуществующего персонажа). Это видно в
    логах и чинится повторным вызовом соседних admin-эндпоинтов; игроку такой
    мусор не показывается, в отличие от «выпотрошенного» персонажа.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    headers = {"Authorization": f"Bearer {token}"}
    user_id = character.user_id

    # 0. Delete the character row FIRST — see the docstring. Everything below is
    #    best-effort cleanup that must not run unless the character is really gone.
    try:
        # FEAT-181 C8: золото персонажа уходит проводкой в казну его локации
        # (иначе «Казна Скитальцев») в той же транзакции, что и удаление строки.
        crud.post_character_deletion(db, character)
        db.delete(character)
        db.commit()
    except Exception as e:
        # Не только SQLAlchemyError: составной первичный ключ в character_titles
        # раньше приводил к AssertionError, который уходил наружу пустым 500 без
        # detail и без отката.
        db.rollback()
        logger.error(f"Error deleting character {character_id}: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=(
                f"Не удалось удалить персонажа (ID {character_id}). "
                "Данные персонажа не пострадали. Подробности — в логах character-service."
            ),
        )

    # 1. Delete all inventory (graceful)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.INVENTORY_SERVICE_URL}{character_id}/all",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Inventory cleared for character {character_id}")
            else:
                logger.warning(f"Failed to clear inventory for character {character_id}: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error clearing inventory for character {character_id}: {e}")

    # 2. Delete all character skills (graceful)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.SKILLS_SERVICE_URL}admin/character_skills/by_character/{character_id}",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Skills cleared for character {character_id}")
            else:
                logger.warning(f"Failed to clear skills for character {character_id}: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error clearing skills for character {character_id}: {e}")

    # 3. Delete character attributes (graceful)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.ATTRIBUTES_SERVICE_URL}{character_id}",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Attributes cleared for character {character_id}")
            else:
                logger.warning(f"Failed to clear attributes for character {character_id}: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error clearing attributes for character {character_id}: {e}")

    # 4. If user_id exists, clean up user-character relation (graceful)
    if user_id:
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.delete(
                    f"{settings.USER_SERVICE_URL}/users/user_characters/{user_id}/{character_id}",
                    headers=headers,
                )
                if resp.status_code == 200:
                    logger.info(f"User-character relation deleted for user {user_id}, character {character_id}")
                else:
                    logger.warning(f"Failed to delete user-character relation: {resp.status_code} - {resp.text}")
        except Exception as e:
            logger.warning(f"Error deleting user-character relation: {e}")

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"{settings.USER_SERVICE_URL}/users/{user_id}/clear_current_character",
                    json={"character_id": character_id},
                    headers=headers,
                )
                if resp.status_code == 200:
                    logger.info(f"Current character cleared for user {user_id}")
                else:
                    logger.warning(f"Failed to clear current_character for user {user_id}: {resp.status_code} - {resp.text}")
        except Exception as e:
            logger.warning(f"Error clearing current_character for user {user_id}: {e}")

    # 4.5. Delete post drafts in locations-service (graceful)
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.LOCATIONS_SERVICE_URL}/locations/admin/drafts/by_character/{character_id}",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Post drafts cleared for character {character_id}")
            else:
                logger.warning(f"Failed to clear post drafts for character {character_id}: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error clearing post drafts for character {character_id}: {e}")

    # 4.6. FEAT-180: its houses pass to their heirs or are seized; it stops living
    #      in other houses (graceful — locations-service also does this lazily).
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                f"{settings.LOCATIONS_SERVICE_URL}/locations/houses/internal/character-deleted/{character_id}",
                headers=crud._internal_token_headers(),
            )
            if resp.status_code != 200:
                logger.warning(f"Failed to settle houses of character {character_id}: {resp.status_code} - {resp.text}")
    except Exception as e:
        logger.warning(f"Error settling houses of character {character_id}: {e}")

    return {"message": f"Персонаж с ID {character_id} успешно удален."}

# Отправка запроса на обновление пользователя в user-service
async def update_user_with_character(user_id: int, character_id: int):
    try:
        # Отправляем запрос в микросервис пользователей для добавления записи в таблицу user_characters
        async with httpx.AsyncClient() as client:
            logger.info(f"Отправляем запрос на создание связи между пользователем {user_id} и персонажем {character_id}")
            create_relation_response = await client.post(
                f"{settings.USER_SERVICE_URL}/users/user_characters/",
                json={"user_id": user_id, "character_id": character_id}
            )

            if create_relation_response.status_code not in [200, 201]:
                logger.error(f"Ошибка при создании записи в user_characters: {create_relation_response.status_code}")
                return False

            logger.info(f"Запись в user_characters успешно создана для пользователя {user_id} и персонажа {character_id}")

            # Второй запрос: обновляем поле current_character у пользователя
            logger.info(f"Отправляем запрос на обновление current_character для пользователя {user_id} с персонажем {character_id}")
            update_user_response = await client.put(
                f"{settings.USER_SERVICE_URL}/users/{user_id}/update_character",
                json={"current_character": character_id}
            )

            if update_user_response.status_code == 200:
                logger.info(f"Пользователь с ID {user_id} успешно обновлен с персонажем ID {character_id}")
                return True
            else:
                logger.error(f"Ошибка при обновлении пользователя: {update_user_response.status_code}")
                logger.error(f"Ответ от сервера: {update_user_response.text}")
                return False

    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запросов на обновление пользователя: {e}")
        return False


@router.post("/requests/{request_id}/reject")
async def reject_character_request(
    request_id: int,
    payload: Optional[schemas.CharacterRequestReject] = Body(None),
    db: Session = Depends(get_db),
    current_user = Depends(require_permission("characters:approve")),
):
    """
    Отклоняет заявку на создание персонажа и обновляет статус на 'rejected'.

    Тело запроса необязательно. Если передана причина отклонения, она
    сохраняется в заявке и отправляется игроку в уведомлении.
    """
    reason = payload.reason if payload else None

    # Правило 30b: слишком длинная причина -> 400 с русским сообщением,
    # а не 422 от Pydantic (все ошибки API, видимые пользователю, на русском).
    if reason is not None and len(reason) > schemas.MAX_REJECTION_REASON_LENGTH:
        raise HTTPException(
            status_code=400,
            detail=(
                "Причина отклонения не должна превышать "
                f"{schemas.MAX_REJECTION_REASON_LENGTH} символов."
            ),
        )

    # Правило 30a: отклонить можно только заявку в статусе 'pending'.
    # Без этой проверки можно было отклонить уже одобренную заявку, оставив
    # созданного персонажа привязанным к отклонённой заявке.
    existing = db.query(models.CharacterRequest).filter(
        models.CharacterRequest.id == request_id
    ).first()
    if not existing:
        raise HTTPException(status_code=404, detail="Заявка не найдена")
    if existing.status != "pending":
        raise HTTPException(
            status_code=409,
            detail="Отклонить можно только заявку, ожидающую рассмотрения.",
        )

    try:
        db_request = crud.update_character_request_status(
            db, request_id, "rejected", rejection_reason=reason
        )
        if not db_request:
            raise HTTPException(status_code=404, detail="Заявка не найдена")

    except SQLAlchemyError as e:
        logger.error(f"Ошибка при отклонении заявки: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при отклонении заявки")

    # Уведомление игрока (не блокирует отклонение заявки)
    try:
        await send_character_request_rejected_notification(
            db_request.user_id, request_id, reason
        )
    except Exception as e:
        logger.warning(f"Не удалось отправить уведомление об отклонении заявки: {e}")

    return {"message": f"Заявка с ID {request_id} была отклонена."}

#Возвращает список всех рас, их подрас и атрибуты для каждой подрасы.
@router.get("/metadata", response_model=List[dict])
async def get_races_and_subraces(db: Session = Depends(get_db)):
    try:
        races_data = crud.get_all_races_and_subraces(db)
        # stat_preset и image уже включены из БД через crud.get_all_races_and_subraces
        # Добавляем обратную совместимость: "attributes" = stat_preset
        for race_id, race_info in races_data.items():
            for subrace in race_info["subraces"]:
                subrace["attributes"] = subrace.get("stat_preset") or {}
        # Преобразуем словарь в список
        return list(races_data.values())
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении рас и подрас: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении рас и подрас.")



@router.get("/moderation-requests/count", response_model=schemas.PendingRequestsCount)
def count_moderation_requests(db: Session = Depends(get_db), current_user = Depends(require_permission("characters:approve"))):
    """FEAT-232: the number of pending character requests — the «Заявки» admin tile counter."""
    try:
        return {"pending": crud.count_pending_moderation_requests(db)}
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при подсчёте заявок на модерацию: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при подсчёте заявок на модерацию.")


@router.get("/moderation-requests", response_model=Dict)
async def get_moderation_requests(db: Session = Depends(get_db), current_user = Depends(require_permission("characters:approve"))):
    """
    Эндпоинт для получения всех заявок на модерации
    """
    try:
        requests = crud.get_moderation_requests(db)  # Вызов функции из CRUD для получения заявок

        if not requests:
            return {}

        return requests
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении заявок на модерацию: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении заявок на модерацию.")


@router.get("/starter-kits", response_model=List[schemas.StarterKitResponse])
async def get_starter_kits(
    include_origins: bool = Query(False, description="Вернуть и переопределения под происхождение"),
    db: Session = Depends(get_db),
):
    """
    Возвращает стартовые наборы.

    Без параметров — только наборы классов по умолчанию (origin_id = 0), то есть
    ровно тот набор строк, который возвращался до FEAT-154 (обратная совместимость).
    include_origins=true добавляет переопределения под происхождение.
    """
    try:
        kits = crud.get_all_starter_kits(db, include_origins=include_origins)
        return kits
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении стартовых наборов: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении стартовых наборов.")


@router.get("/starter-kits/resolve", response_model=schemas.StarterKitResolved)
async def resolve_starter_kit_endpoint(
    class_id: int = Query(..., description="ID класса"),
    origin_id: Optional[int] = Query(None, description="ID происхождения; 0 или пусто — набор класса по умолчанию"),
    db: Session = Depends(get_db),
):
    """
    Разрешает стартовый набор для пары (класс, происхождение):
    точное совпадение -> набор класса по умолчанию -> пустой набор.

    Это то, что показывает игроку шаг «Путь» мастера создания персонажа.
    """
    try:
        db_class = db.query(models.Class).filter(models.Class.id_class == class_id).first()
        if not db_class:
            raise HTTPException(status_code=404, detail=f"Класс с ID {class_id} не найден")

        return crud.resolve_starter_kit(db, class_id, origin_id)
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при разрешении стартового набора (класс {class_id}, происхождение {origin_id}): {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении стартового набора.")


@router.get("/starter-kits/coverage", response_model=schemas.StarterKitCoverageResponse)
async def get_starter_kits_coverage(
    db: Session = Depends(get_db),
    current_user = Depends(require_permission("characters:update")),
):
    """
    Матрица заполненности стартовых наборов: у каких классов есть набор
    по умолчанию и какие пары (класс, происхождение) переопределены.
    """
    try:
        return crud.get_starter_kit_coverage(db)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении покрытия стартовых наборов: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении покрытия стартовых наборов.")


@router.put("/starter-kits/{class_id}", response_model=schemas.StarterKitResponse)
async def upsert_starter_kit(class_id: int, data: schemas.StarterKitUpdate, db: Session = Depends(get_db), current_user = Depends(require_permission("characters:update"))):
    """
    Создаёт или обновляет стартовый набор класса по умолчанию (origin_id = 0).
    """
    try:
        # Validate that the class exists
        db_class = db.query(models.Class).filter(models.Class.id_class == class_id).first()
        if not db_class:
            raise HTTPException(status_code=404, detail=f"Класс с ID {class_id} не найден")

        kit = crud.upsert_starter_kit(db, class_id, data)
        return kit
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при обновлении стартового набора для класса {class_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении стартового набора.")


@router.put("/starter-kits/{class_id}/origins/{origin_id}", response_model=schemas.StarterKitResponse)
async def upsert_starter_kit_for_origin(
    class_id: int,
    origin_id: int,
    data: schemas.StarterKitUpdate,
    db: Session = Depends(get_db),
    current_user = Depends(require_permission("characters:update")),
):
    """
    Создаёт или обновляет стартовый набор для пары (класс, происхождение).

    origin_id = 0 здесь запрещён: набор класса по умолчанию пишется через
    PUT /starter-kits/{class_id} — способ записать дефолт должен быть один.
    """
    try:
        if origin_id <= 0:
            raise HTTPException(
                status_code=400,
                detail="Для набора класса по умолчанию используйте PUT /characters/starter-kits/{class_id}.",
            )

        db_class = db.query(models.Class).filter(models.Class.id_class == class_id).first()
        if not db_class:
            raise HTTPException(status_code=404, detail=f"Класс с ID {class_id} не найден")

        kit = crud.upsert_starter_kit(db, class_id, data, origin_id=origin_id)
        return kit
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        logger.error(
            f"Ошибка при обновлении стартового набора для класса {class_id} и происхождения {origin_id}: {e}"
        )
        raise HTTPException(status_code=500, detail="Ошибка при обновлении стартового набора.")


@router.delete("/starter-kits/{class_id}/origins/{origin_id}")
async def delete_starter_kit_for_origin(
    class_id: int,
    origin_id: int,
    db: Session = Depends(get_db),
    current_user = Depends(require_permission("characters:update")),
):
    """
    Удаляет переопределение набора для пары (класс, происхождение).
    После удаления пара снова разрешается в набор класса по умолчанию.
    """
    try:
        if origin_id <= 0:
            raise HTTPException(
                status_code=400,
                detail="Набор класса по умолчанию удалить нельзя.",
            )

        deleted = crud.delete_starter_kit_override(db, class_id, origin_id)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail="Переопределение стартового набора для этой пары не найдено.",
            )
        return {"message": "Стартовый набор для пары класс/происхождение удалён."}
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        logger.error(
            f"Ошибка при удалении стартового набора для класса {class_id} и происхождения {origin_id}: {e}"
        )
        raise HTTPException(status_code=500, detail="Ошибка при удалении стартового набора.")


@router.post("/titles/", response_model=schemas.Title)
async def create_title(request: schemas.TitleCreate, db: Session = Depends(get_db), current_user = Depends(require_permission("characters:create"))):
    """
    Создание нового титула.
    """
    try:
        title = crud.create_title(db, request.name, request.description)
        return title
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при создании титула: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании титула.")

@router.post("/{character_id}/titles/{title_id}")
async def assign_title(character_id: int, title_id: int, db: Session = Depends(get_db), current_user = Depends(require_permission("characters:update"))):
    """
    Присваивает титул персонажу.
    """
    try:
        assignment = crud.assign_title_to_character(db, character_id, title_id)
        if not assignment:
            raise HTTPException(status_code=404, detail="Персонаж или титул не найден")
        return {"message": f"Титул с ID {title_id} успешно присвоен персонажу с ID {character_id}."}
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при присвоении титула: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при присвоении титула персонажу.")


@router.post("/{character_id}/current-title/{title_id}")
async def set_current_title(character_id: int, title_id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user_via_http)):
    """
    Устанавливает текущий титул для персонажа (косметический выбор).
    """
    verify_character_ownership(db, character_id, current_user.id)
    try:
        character, status = crud.set_current_title_cosmetic(db, character_id, title_id)
        if status == "character_not_found":
            raise HTTPException(status_code=404, detail="Персонаж не найден")
        if status == "title_not_owned":
            raise HTTPException(status_code=400, detail="У персонажа нет этого титула")
        if status == "title_not_found":
            raise HTTPException(status_code=404, detail="Титул не найден")
        return {"message": "Титул установлен как текущий"}
    except HTTPException:
        raise
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при установке текущего титула: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при установке титула.")


@router.delete("/{character_id}/current-title")
async def unset_current_title_endpoint(character_id: int, db: Session = Depends(get_db), current_user = Depends(get_current_user_via_http)):
    """
    Снимает активный титул с персонажа.
    """
    verify_character_ownership(db, character_id, current_user.id)
    try:
        character = crud.unset_current_title(db, character_id)
        if not character:
            raise HTTPException(status_code=404, detail="Персонаж не найден")
        return {"message": "Активный титул снят"}
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при снятии титула: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при снятии титула.")


@router.get("/titles/", response_model=List[schemas.Title])
async def get_titles(db: Session = Depends(get_db)):
    """
    Получить список всех титулов.
    """
    try:
        titles = crud.get_all_titles(db)
        return titles
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении титулов: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении титулов.")

@router.get("/{character_id}/titles", response_model=List[schemas.CharacterTitleResponse])
async def get_titles_for_character(character_id: int, db: Session = Depends(get_db)):
    """
    Получить все титулы для конкретного персонажа с информацией о прогрессе.
    Перед возвратом данных выполняет evaluate_titles для автоматической выдачи заслуженных титулов.
    """
    try:
        # Evaluate titles first (safety net) to auto-grant any newly earned titles
        # FEAT-168 #6: горячий эндпоинт чтения — за множителем ходим только в тот
        # редкий раз, когда титул действительно открылся.
        try:
            newly_unlocked = await _evaluate_titles_with_book(db, character_id)
            # Send notifications for newly unlocked titles
            if newly_unlocked:
                character = db.query(models.Character).filter(
                    models.Character.id == character_id
                ).first()
                if character and character.user_id:
                    for title_info in newly_unlocked:
                        try:
                            await send_title_unlocked_notification(
                                character.user_id, title_info["name"]
                            )
                        except Exception as e:
                            logger.warning(f"Не удалось отправить уведомление о титуле: {e}")
        except Exception as e:
            logger.warning(f"Ошибка при оценке титулов для персонажа {character_id}: {e}")

        titles = crud.get_character_titles_with_progress(db, character_id)
        return titles
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении титулов для персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении титулов для персонажа.")

@router.put("/internal/{character_id}/deduct_points")
def deduct_points(
    character_id: int,
    data: dict,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Списание stat_points у персонажа (internal, service-to-service).

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт наружу как 403, и дополнительно требует заголовок X-Internal-Token.
    Раньше эндпоинт был публичным, и любой мог обнулить чужие очки характеристик.
    Единственный вызывающий — character-attributes-service (upgrade_attributes).
    """
    points_to_deduct = data.get("points_to_deduct", 0)
    logger.info(f"Получен запрос на списание {points_to_deduct} stat_points для персонажа ID {character_id}")

    if not isinstance(points_to_deduct, int) or points_to_deduct <= 0:
        logger.warning(f"Неверное количество stat_points для списания: {points_to_deduct}")
        raise HTTPException(status_code=400, detail="Invalid points to deduct")

    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        logger.error(f"Персонаж ID {character_id} не найден.")
        raise HTTPException(status_code=404, detail="Character not found")

    if character.stat_points < points_to_deduct:
        logger.warning(f"Недостаточно stat_points для списания: требуется {points_to_deduct}, доступно {character.stat_points}")
        raise HTTPException(status_code=400, detail="Not enough stat points")

    character.stat_points -= points_to_deduct
    db.commit()
    db.refresh(character)
    logger.info(f"stat_points успешно списаны. Остаток stat_points: {character.stat_points}")

    return {"message": "Stat points deducted", "remaining_points": character.stat_points}

# character-service/main.py

async def _build_full_profile(character_id: int, db: Session) -> schemas.FullProfileResponse:
    """Body of `GET /characters/{id}/full_profile`.

    FEAT-171 §3.5 (Pass A): extracted so the public route and the internal twin
    `GET /characters/internal/{id}/full_profile` share one implementation — no
    logic fork, no second field list to drift.
    """
    # Получаем персонажа
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        logger.error(f"Персонаж ID {character_id} не найден.")
        raise HTTPException(status_code=404, detail="Character not found")

    # Получаем passive_experience из attributes-service
    try:
        async with httpx.AsyncClient() as client:
            # Исправлен URL с добавлением '/attributes/'
            # FEAT-171 §3.5: internal twin A4i + X-Internal-Token.
            attributes_url = f"{settings.ATTRIBUTES_SERVICE_URL}internal/{character_id}/passive_experience"
            logger.info(f"Отправка запроса на получение passive_experience персонажа по URL: {attributes_url}")
            response = await client.get(attributes_url, headers=crud._internal_token_headers())
            if response.status_code != 200:
                logger.error(f"Не удалось получить passive_experience персонажа ID {character_id}: {response.status_code} - {response.text}")
                raise HTTPException(status_code=404, detail="Passive experience not found in attributes-service")
            passive_experience = response.json().get("passive_experience", 0)
            logger.info(f"passive_experience персонажа ID {character_id}: {passive_experience}")
    except httpx.RequestError as e:
        logger.exception(f"Ошибка при запросе к attributes-service: {e}")
        raise HTTPException(status_code=500, detail="Failed to communicate with attributes-service")

    # Проверка и обновление уровня на основе текущего пассивного опыта
    old_level = character.level
    character = crud.check_and_update_level(db, character_id, passive_experience)
    if not character:
        raise HTTPException(status_code=404, detail="Character not found")

    # Trigger title evaluation if character leveled up
    if character.level > old_level:
        try:
            # FEAT-168 #6: и ветка редкая (реальное повышение уровня), и внутри
            # за множителем ходим только если титул открылся.
            newly_unlocked = await _evaluate_titles_with_book(db, character_id)
            if newly_unlocked and character.user_id:
                for title_info in newly_unlocked:
                    try:
                        await send_title_unlocked_notification(
                            character.user_id, title_info["name"]
                        )
                    except Exception as e:
                        logger.warning(f"Не удалось отправить уведомление о титуле: {e}")
        except Exception as e:
            logger.warning(f"Ошибка при оценке титулов после повышения уровня для персонажа {character_id}: {e}")

        # Re-evaluate perks — leveling up can meet character_level conditions
        # (FEAT-143 dynamic perks). Non-fatal.
        try:
            async with httpx.AsyncClient() as client:
                await client.post(
                    f"{settings.ATTRIBUTES_SERVICE_URL}internal/{character_id}/reconcile-perks",
                    headers=crud._internal_token_headers(),
                    timeout=5.0,
                )
        except Exception as e:
            logger.warning(f"Ошибка reconcile-perks после левелапа для персонажа {character_id}: {e}")

    # Получаем атрибуты персонажа из attributes-service
    try:
        async with httpx.AsyncClient() as client:
            # FEAT-171 §3.5: internal twin A1i + X-Internal-Token.
            attributes_url = f"{settings.ATTRIBUTES_SERVICE_URL}internal/{character_id}"
            logger.info(f"Отправка запроса на получение атрибутов персонажа по URL: {attributes_url}")
            response = await client.get(attributes_url, headers=crud._internal_token_headers())
            if response.status_code != 200:
                logger.error(f"Не удалось получить атрибуты персонажа ID {character_id}: {response.status_code} - {response.text}")
                raise HTTPException(status_code=404, detail="Attributes not found")
            attr_data = response.json()
    except httpx.RequestError as e:
        logger.exception(f"Ошибка при запросе к attributes-service: {e}")
        raise HTTPException(status_code=500, detail="Failed to communicate with attributes-service")

    # Получаем порог для текущего уровня и следующего уровня
    current_level = character.level
    current_threshold = db.query(models.LevelThreshold).filter(models.LevelThreshold.level_number == current_level).first()
    next_level = current_level + 1
    next_threshold = db.query(models.LevelThreshold).filter(models.LevelThreshold.level_number == next_level).first()
    progress = level_progress(
        passive_experience,
        current_threshold.required_experience if current_threshold else 0,
        next_threshold.required_experience if next_threshold else None,
        next_level,
    )

    # Получаем текущий активный титул (если есть)
    active_title_name = character.current_title.name if character.current_title else None
    active_title_rarity = character.current_title.rarity if character.current_title else None

    # Формируем ответ с нужными данными
    return schemas.FullProfileResponse(
        name=character.name,
        currency_balance=character.currency_balance,
        level=current_level,
        stat_points=character.stat_points,
        level_progress=progress,
        attributes={
            "health": {
                "current": attr_data["current_health"],
                "max": attr_data["max_health"]
            },
            "mana": {
                "current": attr_data["current_mana"],
                "max": attr_data["max_mana"]
            },
            "energy": {
                "current": attr_data["current_energy"],
                "max": attr_data["max_energy"]
            },
            "stamina": {
                "current": attr_data["current_stamina"],
                "max": attr_data["max_stamina"]
            }
        },
        active_title=active_title_name,
        active_title_rarity=active_title_rarity,
        avatar=character.avatar
    )


def level_progress(total_xp: int, level_xp: int, next_xp: Optional[int], next_level: int) -> schemas.LevelProgress:
    """The profile's experience bar. Thresholds are TOTAL experience: `level_xp` for the current
    level, `next_xp` for the next (None past the table's last level). Earned-in-level never goes
    below 0 — a level set by hand may sit above the character's experience."""
    if next_xp is None:
        return schemas.LevelProgress(current_exp_in_level=0, exp_to_next_level=0, progress_fraction=1.0,
                                     exp_for_level=0, next_level=None, max_level=True, total_exp=total_xp)
    step = max(1, next_xp - level_xp)
    earned = min(max(0, total_xp - level_xp), step)
    return schemas.LevelProgress(
        current_exp_in_level=earned,
        exp_to_next_level=max(0, next_xp - total_xp),
        progress_fraction=round(earned / step, 4),
        exp_for_level=step,
        next_level=next_level,
        total_exp=total_xp,
    )


@router.get("/internal/{character_id}/full_profile", response_model=schemas.FullProfileResponse)
async def internal_get_full_profile(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Полный профиль персонажа (internal, service-to-service).

    FEAT-171 §3.4 C1i: тело идентично публичному /characters/{id}/full_profile
    на момент Pass A. Живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс проверка X-Internal-Token в самом сервисе.
    """
    return await _build_full_profile(character_id, db)


@router.get(
    "/{character_id}/full_profile",
    response_model=None,
    responses={
        200: {
            "description": (
                "Владелец, админ/модератор с characters:read и NPC получают "
                "FullProfileResponse; любой другой зритель — PublicProfileResponse "
                "(без currency_balance, stat_points, level_progress и attributes)."
            )
        }
    },
)
async def get_full_profile(
    character_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """FEAT-171 §3.4 C1 (стиль A): один путь — две формы ответа.

    response_model=None + явная сборка модели: приватные ключи ОТСУТСТВУЮТ в
    JSON, а не приходят как null (§3.2 D4).
    """
    # 404 раньше любой другой логики — существование персонажа не раскрываем.
    allowed = can_view_private(db, character_id, current_user)
    full = await _build_full_profile(character_id, db)
    if allowed:
        return full
    return schemas.public_profile(character_id, full)


@router.get("/{character_id}/race_info", response_model=schemas.CharacterBaseInfoResponse)
def get_basic_info(character_id: int, db: Session = Depends(get_db)):
    """
    Возвращает основные данные о персонаже:
    - ID персонажа
    - id_class
    - id_race
    - id_subrace
    - level
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        logger.error(f"Персонаж ID {character_id} не найден.")
        raise HTTPException(status_code=404, detail="Character not found")

    return schemas.CharacterBaseInfoResponse(
        id=character.id,
        id_class=character.id_class,
        id_race=character.id_race,
        id_subrace=character.id_subrace,
        level=character.level
    )


@router.get("/by_location", response_model=List[schemas.PlayerInLocation])
def get_characters_by_location(location_id: int, db: Session = Depends(get_db)):
    """
    Возвращает список всех персонажей, находящихся в заданной локации.
    Используется поле current_location_id у модели Character.

    Ответ содержит для каждого персонажа:
      - character_name: имя персонажа,
      - character_title: имя текущего титула (если установлен; иначе пустая строка),
      - character_photo: фотография персонажа (например, avatar).
    """
    houses_inside = _houses_inside(db, location_id)
    characters = db.query(models.Character).filter(
        models.Character.current_location_id == location_id,
        models.Character.is_npc == False,
        # FEAT-212 3.6: a caravan escort rides hidden inside the wagon
        models.Character.escort_caravan_id.is_(None),
    ).all()
    result = []
    for ch in characters:
        race = db.query(models.Race).filter(models.Race.id_race == ch.id_race).first()
        cls = db.query(models.Class).filter(models.Class.id_class == ch.id_class).first()
        result.append({
            "id": ch.id,
            "name": ch.name,
            "avatar": ch.avatar,
            "level": ch.level,
            "class_name": cls.name if cls else None,
            "race_name": race.name if race else None,
            "character_title": ch.current_title.name if ch.current_title else "",
            "character_title_rarity": ch.current_title.rarity if ch.current_title else None,
            "user_id": ch.user_id,
            "in_house": houses_inside.get(ch.id),
        })
    return result


def _current_house(db: Session, ch: models.Character) -> Optional[dict]:
    """FEAT-180 stage 7: the house room the character stands in now —
    {house_id, house_name, room_id, room_name} — or None. Same rule as
    `_houses_inside`: the room's house must stand in the character's location."""
    if not ch.house_room_id or not ch.current_location_id:
        return None
    try:
        row = db.execute(text(
            "SELECT h.id, h.name, r.id, r.name FROM house_rooms r "
            "JOIN houses h ON h.id = r.house_id "
            "JOIN house_plots p ON p.id = h.plot_id "
            "WHERE r.id = :room AND p.location_id = :loc"
        ), {"room": ch.house_room_id, "loc": ch.current_location_id}).fetchone()
    except SQLAlchemyError:
        # Stand-in schemas without the house tables: nobody is inside.
        db.rollback()
        return None
    if row is None:
        return None
    return {"house_id": row[0], "house_name": row[1], "room_id": row[2], "room_name": row[3]}


def _houses_inside(db: Session, location_id: int) -> dict:
    """FEAT-180 stage 7: character id -> {house_id, house_name} for characters standing inside a
    house of this location (locations-service tables, read straight from the shared DB). The room
    is not told. A room whose house stands elsewhere does not count."""
    try:
        rows = db.execute(text(
            "SELECT c.id, h.id, h.name FROM characters c "
            "JOIN house_rooms r ON r.id = c.house_room_id "
            "JOIN houses h ON h.id = r.house_id "
            "JOIN house_plots p ON p.id = h.plot_id "
            "WHERE c.current_location_id = :loc AND p.location_id = :loc"
        ), {"loc": location_id}).fetchall()
    except SQLAlchemyError:
        # Stand-in schemas without the house tables: nobody is inside.
        db.rollback()
        return {}
    return {r[0]: {"house_id": r[1], "house_name": r[2]} for r in rows}


def _prison_move_allowed(db: Session, character, new_location_id) -> bool:
    """FEAT-202: a country-prison prisoner may move only inside the prison district SUBTREE of the term snapshot
    (``characters.jail_district_id``); a station prisoner (no snapshot) may not move at all."""
    if not character.jail_district_id:
        return False
    try:
        destination = int(new_location_id)
    except (TypeError, ValueError):
        return False
    return destination in law_facility.prison_location_ids(db, int(character.jail_district_id))


@router.put("/internal/{character_id}/update_location")
def update_location(
    character_id: int,
    payload: dict,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Обновляет текущую локацию персонажа (internal, service-to-service).

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт наружу как 403, и дополнительно требует заголовок X-Internal-Token.

    Запрос:
      {
          "new_location_id": <идентификатор новой локации>
      }

    Если персонаж не найден или не передан new_location_id, возвращает ошибку.
    В случае успеха – обновляет поле current_location_id и возвращает подтверждение.
    """
    new_location_id = payload.get("new_location_id")
    if new_location_id is None:
        raise HTTPException(status_code=400, detail="Поле 'new_location_id' обязательно для передачи")
    # FEAT-198: optional "move" | "quick_move" (the encounter snapshot); anything else counts as a move.
    source = payload.get("source")
    if source not in law_core.MOVE_SOURCES:
        source = law_core.SOURCE_MOVE

    # FEAT-213 §3.6: lock order ship → character (the same as a departure). The current location is read without a
    # lock, the ships whose deck is the current / new location are locked, then the character; a location changed
    # in between → 409.
    peek = db.query(models.Character.current_location_id).filter(models.Character.id == character_id).first()
    if peek is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    ships = sea_crud.lock_ships_for_move(db, peek[0], new_location_id)

    # FEAT-198: the row is locked so a second tab / quick move cannot slip past a jail term or a pending
    # guard encounter, and the encounter is created in the same commit as the new location.
    character = db.query(models.Character).filter(models.Character.id == character_id).with_for_update().first()
    if not character:
        db.rollback()
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if str(character.current_location_id) != str(peek[0]):
        db.rollback()
        raise HTTPException(status_code=409, detail=sea_crud.MSG_RETRY)
    lock = activity_lock.lock_for_character(character)
    # FEAT-212 3.5: an escort rides with the caravan (defence in depth — locations-service refuses first)
    if lock["reason"] in (activity_lock.REASON_LAW_ENCOUNTER, activity_lock.REASON_CARAVAN_ESCORT) or (
            lock["reason"] == activity_lock.REASON_JAIL and not _prison_move_allowed(db, character, new_location_id)):
        db.rollback()
        raise HTTPException(status_code=409, detail=activity_lock.lock_message(lock))

    from_location_id = character.current_location_id
    moving = from_location_id is None or str(from_location_id) != str(new_location_id)
    if moving:
        # FEAT-213 G1 / G2: a deck only through the passage of a docked ship (with a pass to board), never into a
        # sea zone (authoritative; locations-service pre-checks first)
        refusal = sea_crud.move_refusal(db, character, from_location_id, new_location_id, ships)
        if refusal:
            db.rollback()
            raise HTTPException(status_code=409, detail=refusal)
        # FEAT-207: a closed faction territory (players only; NPC patrols never pass here)
        refusal = faction_territory.location_refusal(db, character, new_location_id)
        if refusal:
            db.rollback()
            raise HTTPException(status_code=409, detail=refusal)
        character.house_room_id = None  # FEAT-180 stage 7: leaving the location leaves any house
        # FEAT-250: a walk in the movement feed; a move-and-post already announces the arrival by its post
        location_events.tag_move(db, character.id, kind=location_events.KIND_WALK,
                                 announced=source == law_core.SOURCE_MOVE)
    character.current_location_id = new_location_id
    encounter = None
    slipped = False
    try:
        if moving:
            entry = law_crud.check_entry(
                db, character, int(new_location_id), source,
                from_location_id=int(from_location_id) if from_location_id is not None else None)
            encounter, slipped = entry.encounter, entry.slipped
        db.commit()
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении локации персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении локации")
    db.refresh(character)

    encounter_out = None
    if encounter is not None:
        # The move and the encounter are committed: a read failure here must not report the move as failed
        # (the lock reason in /users/me still opens the guard window).
        try:
            encounter_out = law_crud.encounter_out(db, encounter)
            law_notify.publish([law_crud.encounter_notice(db, encounter)])
        except Exception:
            db.rollback()
            logger.exception("law encounter %s: response/notification failed", encounter.id)
    if slipped:
        # FEAT-203: the guards did not notice the character (the slip log row is committed with the move)
        try:
            law_notify.publish([law_crud.slip_notice(db, character.id, int(new_location_id))])
        except Exception:
            db.rollback()
            logger.exception("law slip notification of character %s failed", character.id)

    return {
        "detail": "Текущая локация персонажа обновлена",
        "character_id": character.id,
        "current_location_id": character.current_location_id,
        "law_encounter": encounter_out,
        "law_slipped": bool(slipped),
    }


@router.get("/internal/{character_id}/profile", response_model=schemas.CharacterProfileResponse)
async def internal_get_character_profile(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Профиль персонажа (internal, service-to-service) — реальные локация и блокировка.

    FEAT-212 Task 16: публичный `/characters/{id}/profile` маскирует охранника
    каравана (замороженная локация найма, без блокировки `caravan_escort`);
    сервисы, решающие по локации/блокировке (locations, dungeon), читают этот
    двойник. Префикс /characters/internal/ закрыт nginx снаружи.
    """
    return await _build_character_profile(character_id, db, masked=False)


@router.get("/{character_id}/profile", response_model=schemas.CharacterProfileResponse)
async def get_character_profile(character_id: int, db: Session = Depends(get_db)):
    """Публичный профиль персонажа (FEAT-212 3.6: охранник каравана замаскирован)."""
    return await _build_character_profile(character_id, db, masked=True)


async def _build_character_profile(character_id: int, db: Session, masked: bool) -> dict:
    """
    Возвращает профиль персонажа, включая:
      - character_photo: фото персонажа (например, поле avatar),
      - character_title: имя текущего титула (если установлен, иначе пустая строка),
      - user_id: идентификатор пользователя, которому принадлежит персонаж,
      - user_nickname: имя пользователя, полученное через вызов user‑service по эндпоинту GET /users/{user_id}.

    Если персонаж не найден, возвращает 404.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Character not found")

    # Materialise everything we need (including the lazy `current_title`
    # relationship) while the session is still open, so the DB connection can go
    # back to the pool before we make the cross-service call below.
    user_id = character.user_id
    profile = {
        "character_photo": character.avatar,
        "character_title": character.current_title.name if character.current_title else "",
        "character_title_rarity": character.current_title.rarity if character.current_title else None,
        "character_level": character.level,
        "character_class_id": character.id_class,
        "user_id": user_id,
        "user_nickname": "",
        "character_name": character.name,
        "current_location_id": character.current_location_id,
        "travel_cooldown_until": character.travel_cooldown_until,
        "activity_lock": activity_lock.lock_for_character(character),
    }
    if masked:
        # FEAT-212 3.6: strangers see a caravan escort at his hire location and unlocked
        caravan_escort_public.mask_body(db, character, profile)

    # Release the pooled connection before calling user-service. user-service's
    # own GET /users/me calls back into this service (/short_info), so holding a
    # connection across this await lets the two services drain each other's
    # pools under concurrent load until QueuePool is exhausted and both hang.
    # get_db()'s finally-block close() is idempotent, so closing early is safe.
    db.close()

    if user_id:
        user_profile_url = f"{settings.USER_SERVICE_URL}/users/{user_id}"
        async with httpx.AsyncClient(timeout=5.0) as client:
            try:
                resp = await client.get(user_profile_url)
                if resp.status_code == 200:
                    user_data = resp.json()
                    # Предполагаем, что в ответе есть ключ "username"
                    profile["user_nickname"] = user_data.get("username", "")
                else:
                    logger.error(f"Не удалось получить профиль пользователя user_id {user_id}: {resp.status_code} - {resp.text}")
            except httpx.RequestError as e:
                logger.error(f"Ошибка при получении профиля пользователя с user_id {user_id}: {e}")
                # Можно вернуть пустое значение или сообщить об ошибке – здесь выбираем оставить пустое имя.

    return profile

def _build_short_info(character_id: int, db: Session, masked: bool = False) -> dict:
    """Body of `GET /characters/{id}/short_info`.

    FEAT-171 §3.5 (Pass A): extracted so the public route and the internal twin
    `GET /characters/internal/{id}/short_info` share one implementation. The
    twin is the one that keeps `currency_balance` once Pass B drops it from the
    public body (§3.4 D7) — in Pass A both still return it.
    """
    ch = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not ch:
        raise HTTPException(status_code=404, detail="Character not found")

    # Fetch race, subrace, class names via joins
    race = db.query(models.Race).filter(models.Race.id_race == ch.id_race).first()
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == ch.id_subrace).first()
    char_class = db.query(models.Class).filter(models.Class.id_class == ch.id_class).first()

    body = {
        "id": ch.id,
        "name": ch.name,
        "avatar": ch.avatar,
        "level": ch.level,
        "current_location_id": ch.current_location_id,
        "id_race": ch.id_race,
        "id_class": ch.id_class,
        "id_subrace": ch.id_subrace,
        "race_name": race.name if race else None,
        "class_name": char_class.name if char_class else None,
        "subrace_name": subrace.name if subrace else None,
        "is_npc": ch.is_npc,
        "npc_role": ch.npc_role,
        "biography": ch.biography,
        "personality": ch.personality,
        "sex": ch.sex,
        "age": ch.age,
        "travel_cooldown_until": ch.travel_cooldown_until.isoformat() if ch.travel_cooldown_until else None,
        "currency_balance": ch.currency_balance,
        # FEAT-175: banner data for the frontend (via /users/me).
        "activity_lock": activity_lock.lock_for_character(ch),
    }
    if masked:
        # FEAT-212 3.6: strangers see a caravan escort at the hire location and unlocked
        caravan_escort_public.mask_body(db, ch, body)
    return body


@router.get("/internal/{character_id}/short_info")
def internal_get_short_info(
    character_id: int,
    masked: bool = Query(False),
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Краткая карточка персонажа (internal, service-to-service).

    FEAT-171 §3.4 C4i: всегда содержит `currency_balance` — именно этот маршрут
    питает /users/me и счётчик золота в шапке. Живёт под префиксом
    /characters/internal/ (nginx отдаёт 403 снаружи) + X-Internal-Token.

    FEAT-212 3.6: `masked=true` — вид для чужих (охранник каравана: локация
    найма, без блокировки) для сервисов, которые показывают карточку посторонним.
    """
    body = _build_short_info(character_id, db, masked=masked)
    # FEAT-180 stage 7: the header's «back to the house» link (via /users/me).
    # Internal only — the room is private to the house's people.
    ch = db.query(models.Character).filter(models.Character.id == character_id).first()
    body["current_house"] = _current_house(db, ch)
    return body


@router.get("/{character_id}/short_info")
def get_short_info(character_id: int, db: Session = Depends(get_db)):
    """Краткая карточка персонажа — публичная, БЕЗ золота (FEAT-171 §3.4 D7).

    `currency_balance` убран безусловно, в том числе для владельца: маршрут
    читают сервис-в-сервис (user-service, locations-service), и optional-auth
    здесь тихо обеднил бы /users/me. Золото живёт во внутреннем двойнике C4i.
    """
    body = _build_short_info(character_id, db, masked=True)
    body.pop("currency_balance", None)
    return body


SEARCH_QUERY_MIN = 2
SEARCH_QUERY_MAX = 50
SEARCH_QUERY_TOO_SHORT = "Введите хотя бы 2 символа"


@router.get("/search", response_model=List[schemas.CharacterSearchItem])
def search_characters(
    q: str = Query(..., min_length=SEARCH_QUERY_MIN, max_length=SEARCH_QUERY_MAX),
    db: Session = Depends(get_db),
):
    """Public header search by character name: at most 8 player characters, prefix matches first."""
    q = q.strip()
    if len(q) < SEARCH_QUERY_MIN:
        raise HTTPException(status_code=422, detail=SEARCH_QUERY_TOO_SHORT)
    return crud.search_player_characters(db, q)


@router.get("/list")
def list_characters(
    q: Optional[str] = Query(None),
    id_class: Optional[int] = Query(None),
    id_race: Optional[int] = Query(None),
    include_npcs: bool = Query(False),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Public list of all characters with search/filters."""
    query = db.query(models.Character)
    if not include_npcs:
        query = query.filter(models.Character.is_npc == False)
    if q:
        query = query.filter(models.Character.name.ilike(f"%{q}%"))
    if id_class is not None:
        query = query.filter(models.Character.id_class == id_class)
    if id_race is not None:
        query = query.filter(models.Character.id_race == id_race)

    total = query.count()
    characters = query.order_by(models.Character.id.desc()).offset((page - 1) * page_size).limit(page_size).all()

    # Batch-fetch usernames for all unique user_ids
    unique_user_ids = set()
    for ch in characters:
        if ch.user_id is not None:
            unique_user_ids.add(ch.user_id)

    username_map = {}
    for uid in unique_user_ids:
        try:
            resp = httpx.get(f"{settings.USER_SERVICE_URL}/users/{uid}", timeout=5.0)
            if resp.status_code == 200:
                username_map[uid] = resp.json().get("username")
        except Exception as e:
            logger.warning(f"Не удалось получить username для user_id {uid}: {e}")

    # FEAT-212 3.6: caravan escorts show the frozen hire location (one batch query)
    public_locations = caravan_escort_public.public_locations(db, characters)
    result = []
    for ch in characters:
        race = db.query(models.Race).filter(models.Race.id_race == ch.id_race).first()
        cls = db.query(models.Class).filter(models.Class.id_class == ch.id_class).first()
        subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == ch.id_subrace).first()
        result.append({
            "id": ch.id,
            "name": ch.name,
            "avatar": ch.avatar,
            "level": ch.level,
            "id_class": ch.id_class,
            "id_race": ch.id_race,
            "id_subrace": ch.id_subrace,
            "biography": ch.biography,
            "personality": ch.personality,
            "appearance": ch.appearance,
            "background": ch.background,
            "sex": ch.sex,
            "age": ch.age,
            "is_npc": ch.is_npc,
            "user_id": ch.user_id,
            "username": username_map.get(ch.user_id) if ch.user_id else None,
            "class_name": cls.name if cls else None,
            "race_name": race.name if race else None,
            "subrace_name": subrace.name if subrace else None,
            # FEAT-154: аддитивные ключи для компактной карточки-паспорта.
            # Существующие ключи выше не тронуты — только добавление.
            "origin_id": ch.origin_id,
            "registered_at": ch.registered_at,
            "skitaltsy_since_year": ch.skitaltsy_since_year,
            "skitaltsy_since_segment": ch.skitaltsy_since_segment,
            "height": ch.height,
            "weight": ch.weight,
            "current_location_id": public_locations.get(int(ch.id), ch.current_location_id),
            "subrace_image": subrace.image if subrace else None,
        })
    return {"items": result, "total": total, "page": page, "page_size": page_size}


@router.get("/classes", response_model=List[schemas.ClassResponse])
def get_all_classes(db: Session = Depends(get_db)):
    """
    Публичный справочник игровых классов (правило 12).
    Заменяет фиктивный INITIAL_CLASSES на фронтенде.
    """
    try:
        return db.query(models.Class).order_by(models.Class.id_class).all()
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении списка классов: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении списка классов.")


# Путь именно /{character_id}/public, а не голый /{character_id}: так он не
# конфликтует со статическими сегментами /list, /races, /metadata, /classes,
# /starter-kits (§3.1).
@router.get(
    "/{character_id}/public",
    response_model=None,
    responses={
        200: {
            "description": (
                "Владелец, админ/модератор с characters:read и NPC получают "
                "CharacterPublicResponse; чужой зритель — "
                "CharacterPublicStrangerResponse (без starting_attributes и "
                "starting_attributes_is_snapshot)."
            )
        }
    },
)
def get_character_public(
    character_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """
    Публичный паспорт персонажа: данные анкеты, подраса и выданный стартовый набор.

    granted_kit — замороженный слепок (правило 12d). Если слепка нет (персонаж
    создан до FEAT-154), возвращается живой resolve и granted_kit_is_snapshot=False (D18).

    starting_attributes — такой же замороженный слепок стартовых характеристик
    (FEAT-155). Эндпоинт НЕ ходит в character-attributes-service и не отдаёт
    текущие статы персонажа: паспорт это запись о вступлении, а актуальный билд
    игрока не должен утекать через публичную анкету.

    FEAT-171 §3.4 C3 (стиль A): чужому не отдаются и стартовые характеристики —
    ключей starting_attributes / starting_attributes_is_snapshot в его ответе
    просто нет. granted_kit остаётся публичным.
    """
    try:
        data = crud.get_character_public(db, character_id)
        if data:
            # FEAT-199: fame is public (a tier name only, never the number)
            fame_tier = renown_crud.fame_tier_of(db, character_id)
            data["fame_tier_code"], data["fame_tier_name"] = fame_tier.code, fame_tier.name
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении персонажа {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении персонажа.")

    if not data:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    # Имя владельца живёт в user-service; его недоступность не должна ломать паспорт.
    if data.get("user_id"):
        try:
            resp = httpx.get(f"{settings.USER_SERVICE_URL}/users/{data['user_id']}", timeout=5.0)
            if resp.status_code == 200:
                data["username"] = resp.json().get("username")
        except Exception as e:
            logger.warning(f"Не удалось получить username для user_id {data['user_id']}: {e}")

    if can_view_private(db, character_id, current_user):
        return schemas.CharacterPublicResponse(**data)
    return schemas.CharacterPublicStrangerResponse(**data)


# ============================================================
# Public races endpoint
# ============================================================

def _normalize_origin_ids(raw):
    """Приводит JSON-колонку typical_origin_ids к списку int (или None)."""
    if raw is None:
        return None
    if isinstance(raw, (list, tuple)):
        result = []
        for value in raw:
            try:
                result.append(int(value))
            except (TypeError, ValueError):
                continue
        return result
    return None


@router.get("/races", response_model=List[schemas.RaceWithSubraces])
def get_all_races(db: Session = Depends(get_db)):
    """
    Возвращает все расы с подрасами и пресетами статов.
    Публичный эндпоинт для страницы создания персонажа.
    """
    try:
        races = db.query(models.Race).all()
        result = []
        for race in races:
            subraces_data = []
            for sr in race.subraces:
                subraces_data.append(schemas.SubraceWithPreset(
                    id_subrace=sr.id_subrace,
                    id_race=race.id_race,
                    name=sr.name,
                    description=sr.description,
                    stat_preset=sr.stat_preset,
                    image=sr.image,
                    distinctive_features=sr.distinctive_features,
                    height_min=sr.height_min,
                    height_max=sr.height_max,
                    typical_origin_ids=_normalize_origin_ids(sr.typical_origin_ids),
                ))
            result.append(schemas.RaceWithSubraces(
                id_race=race.id_race,
                name=race.name,
                description=race.description,
                image=race.image,
                subraces=subraces_data,
            ))
        return result
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении рас: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при получении рас.")


# ============================================================
# Admin Race/Subrace CRUD endpoints
# ============================================================

@router.post("/admin/races", response_model=schemas.RaceResponse, status_code=201)
def admin_create_race(
    data: schemas.RaceCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:create")),
):
    """Создание новой расы."""
    # Check for duplicate name
    existing = db.query(models.Race).filter(models.Race.name == data.name).first()
    if existing:
        raise HTTPException(status_code=409, detail="Раса с таким именем уже существует")

    race = models.Race(name=data.name, description=data.description)
    db.add(race)
    try:
        db.commit()
        db.refresh(race)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании расы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании расы")
    return race


@router.put("/admin/races/{race_id}", response_model=schemas.RaceResponse)
def admin_update_race(
    race_id: int,
    data: schemas.RaceUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:update")),
):
    """Обновление расы."""
    race = db.query(models.Race).filter(models.Race.id_race == race_id).first()
    if not race:
        raise HTTPException(status_code=404, detail="Раса не найдена")

    update_data = data.dict(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    # Check for duplicate name if name is being changed
    if "name" in update_data and update_data["name"] != race.name:
        existing = db.query(models.Race).filter(models.Race.name == update_data["name"]).first()
        if existing:
            raise HTTPException(status_code=409, detail="Раса с таким именем уже существует")

    for field, value in update_data.items():
        setattr(race, field, value)

    try:
        db.commit()
        db.refresh(race)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении расы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении расы")
    return race


@router.delete("/admin/races/{race_id}")
def admin_delete_race(
    race_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:delete")),
):
    """Удаление расы. Запрещено при наличии связанных подрас или персонажей."""
    race = db.query(models.Race).filter(models.Race.id_race == race_id).first()
    if not race:
        raise HTTPException(status_code=404, detail="Раса не найдена")

    # Check for subraces
    subrace_count = db.query(models.Subrace).filter(models.Subrace.id_race == race_id).count()
    if subrace_count > 0:
        raise HTTPException(
            status_code=409,
            detail="Невозможно удалить расу: существуют связанные подрасы или персонажи",
        )

    # Check for characters
    character_count = db.query(models.Character).filter(models.Character.id_race == race_id).count()
    if character_count > 0:
        raise HTTPException(
            status_code=409,
            detail="Невозможно удалить расу: существуют связанные подрасы или персонажи",
        )

    try:
        db.delete(race)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении расы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении расы")

    return {"detail": "Race deleted"}


@router.post("/admin/subraces", response_model=schemas.SubraceResponse, status_code=201)
def admin_create_subrace(
    data: schemas.SubraceCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:create")),
):
    """Создание новой подрасы с пресетом статов."""
    # Verify race exists
    race = db.query(models.Race).filter(models.Race.id_race == data.id_race).first()
    if not race:
        raise HTTPException(status_code=404, detail="Раса не найдена")

    subrace = models.Subrace(
        id_race=data.id_race,
        name=data.name,
        description=data.description,
        stat_preset=data.stat_preset.dict(),
        distinctive_features=data.distinctive_features,
        height_min=data.height_min,
        height_max=data.height_max,
        typical_origin_ids=data.typical_origin_ids,
    )
    db.add(subrace)
    try:
        db.commit()
        db.refresh(subrace)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании подрасы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании подрасы")
    return subrace


@router.put("/admin/subraces/{subrace_id}", response_model=schemas.SubraceResponse)
def admin_update_subrace(
    subrace_id: int,
    data: schemas.SubraceUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:update")),
):
    """Обновление подрасы."""
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == subrace_id).first()
    if not subrace:
        raise HTTPException(status_code=404, detail="Подраса не найдена")

    update_data = data.dict(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    # If race is being changed, verify the new race exists
    if "id_race" in update_data:
        race = db.query(models.Race).filter(models.Race.id_race == update_data["id_race"]).first()
        if not race:
            raise HTTPException(status_code=404, detail="Раса не найдена")

    # Convert stat_preset from Pydantic model to dict if present
    if "stat_preset" in update_data and update_data["stat_preset"] is not None:
        update_data["stat_preset"] = data.stat_preset.dict()

    for field, value in update_data.items():
        setattr(subrace, field, value)

    try:
        db.commit()
        db.refresh(subrace)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении подрасы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении подрасы")
    return subrace


@router.delete("/admin/subraces/{subrace_id}")
def admin_delete_subrace(
    subrace_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("races:delete")),
):
    """Удаление подрасы. Запрещено при наличии связанных персонажей."""
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == subrace_id).first()
    if not subrace:
        raise HTTPException(status_code=404, detail="Подраса не найдена")

    # Check for characters referencing this subrace
    character_count = db.query(models.Character).filter(
        models.Character.id_subrace == subrace_id
    ).count()
    if character_count > 0:
        raise HTTPException(
            status_code=409,
            detail="Невозможно удалить подрасу: существуют связанные персонажи",
        )

    try:
        db.delete(subrace)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении подрасы: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении подрасы")

    return {"detail": "Subrace deleted"}


# ============================================================
# NPC Admin endpoints
# ============================================================

@router.get("/admin/npcs", response_model=schemas.NpcListResponse)
def admin_list_npcs(
    q: str = Query("", description="Search by NPC name"),
    npc_role: Optional[str] = Query(None, description="Filter by NPC role"),
    location_id: Optional[int] = Query(None, description="Filter by location"),
    npc_status: Optional[str] = Query(None, description="Filter by NPC status (alive/dead)"),
    country_id: Optional[int] = Query(None, ge=1, description="FEAT-209: NPCs in locations of this country"),
    region_id: Optional[int] = Query(None, ge=1, description="FEAT-209: NPCs in locations of this region"),
    ready: Optional[bool] = Query(None, description="FEAT-209: filter by the admin «Готов» mark"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:read")),
):
    """Paginated list of all NPCs with search and filters. Admin only."""
    empty = schemas.NpcListResponse(items=[], total=0, page=page, page_size=page_size)
    try:
        # FEAT-209 §3.2 (shared with the mob list, FEAT-210 §3.4): None = no geo filter, [] = empty scope.
        geo_location_ids = reputation_crud.admin_geo_location_ids(db, country_id, region_id)
        if geo_location_ids is not None and not geo_location_ids:
            return empty

        query = db.query(models.Character).filter(
            models.Character.is_npc == True,
            # NULL npc_role is a regular NPC (SQL `NULL != 'mob'` is NULL)
            or_(models.Character.npc_role.is_(None), models.Character.npc_role != 'mob'),
        )

        if q:
            query = query.filter(models.Character.name.ilike(f"%{q}%"))
        if npc_role is not None:
            query = query.filter(models.Character.npc_role == npc_role)
        if location_id is not None:
            query = query.filter(models.Character.current_location_id == location_id)
        if npc_status is not None:
            query = query.filter(models.Character.npc_status == npc_status)
        if geo_location_ids is not None:
            query = query.filter(models.Character.current_location_id.in_(geo_location_ids))
        if ready is not None:
            query = query.filter(models.Character.npc_ready == ready)

        total = query.count()
        offset = (page - 1) * page_size
        rows = query.order_by(models.Character.id).offset(offset).limit(page_size).all()
        location_ids = sorted({r.current_location_id for r in rows if r.current_location_id is not None})
        names = {}
        if location_ids:
            names = {int(lid): name for lid, name in db.execute(
                text("SELECT id, name FROM Locations WHERE id IN :ids").bindparams(bindparam("ids", expanding=True)),
                {"ids": location_ids},
            ).fetchall()}
        items = []
        for r in rows:
            item = schemas.NpcListItem.from_orm(r)
            item.location_name = names.get(r.current_location_id)
            items.append(item)

        return schemas.NpcListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
        )
    except SQLAlchemyError as e:
        logger.error(f"Error fetching NPC list: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/admin/npcs")
async def admin_create_npc(
    data: schemas.NpcCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:create")),
):
    """Create a new NPC character (is_npc=True, user_id=None, request_id=None).

    FEAT-181 C6: the NPC is inserted with 0 gold; a non-zero `currency_balance` needs
    economy:adjust and is posted as admin_adjust in the same commit.
    """
    initial_gold = data.currency_balance or 0
    if initial_gold < 0:
        raise HTTPException(status_code=400, detail="Баланс не может быть отрицательным")
    if initial_gold:
        _require_balance_permission(current_user)
    try:
        new_npc = models.Character(
            name=data.name,
            id_class=data.id_class,
            id_race=data.id_race,
            id_subrace=data.id_subrace,
            npc_role=data.npc_role,
            biography=data.biography,
            personality=data.personality,
            appearance=data.appearance,
            background=data.background,
            sex=data.sex,
            age=data.age,
            weight=data.weight,
            height=data.height,
            avatar=data.avatar,
            level=data.level,
            stat_points=data.stat_points,
            currency_balance=0,
            current_location_id=data.current_location_id,
            is_npc=True,
            user_id=None,
            request_id=None,
            reputation_min_tier=data.reputation_min_tier,
            reputation_kill_points=data.reputation_kill_points,
            npc_ai_enabled=bool(data.npc_ai_enabled),  # FEAT-246
            npc_romance=data.npc_romance,
        )
        db.add(new_npc)
        db.flush()
        db.refresh(new_npc)

        # Create attributes via character-attributes-service
        attributes = crud.generate_attributes_for_subrace(db, data.id_subrace)
        # FEAT-196: level/class in the body — the row is only flushed here.
        attributes["level"] = new_npc.level
        attributes["id_class"] = new_npc.id_class
        attributes_response = await crud.send_attributes_request(new_npc.id, attributes)
        if attributes_response:
            new_npc.id_attributes = attributes_response.get("id")
            logger.info(f"Attributes created for NPC {new_npc.id}")
        else:
            logger.warning(f"Failed to create attributes for NPC {new_npc.id}, continuing without attributes")

        if initial_gold:
            crud.admin_set_balance(
                db, new_npc.id, initial_gold,
                actor_user_id=current_user.id,
                comment=crud.NPC_FORM_ADJUST_COMMENT,
                metadata={"source": "admin_npc_create"},
            )

        db.commit()
        db.refresh(new_npc)

        return {
            "id": new_npc.id,
            "name": new_npc.name,
            "level": new_npc.level,
            "npc_role": new_npc.npc_role,
            "current_location_id": new_npc.current_location_id,
            "detail": "NPC создан",
        }
    except (SQLAlchemyError, crud.econ_ledger.EconomyError) as e:
        db.rollback()
        logger.error(f"Error creating NPC: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании NPC")


@router.get("/admin/npcs/{npc_id}")
def admin_get_npc(
    npc_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:read")),
):
    """Get NPC detail by ID. Verifies the character is actually an NPC."""
    npc = db.query(models.Character).filter(
        models.Character.id == npc_id,
        models.Character.is_npc == True,
    ).first()
    if not npc:
        raise HTTPException(status_code=404, detail="NPC не найден")

    race = db.query(models.Race).filter(models.Race.id_race == npc.id_race).first()
    cls = db.query(models.Class).filter(models.Class.id_class == npc.id_class).first()
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == npc.id_subrace).first()

    return {
        "id": npc.id,
        "name": npc.name,
        "level": npc.level,
        "stat_points": npc.stat_points,
        "currency_balance": npc.currency_balance,
        "id_race": npc.id_race,
        "race_name": race.name if race else None,
        "id_class": npc.id_class,
        "class_name": cls.name if cls else None,
        "id_subrace": npc.id_subrace,
        "subrace_name": subrace.name if subrace else None,
        "npc_role": npc.npc_role,
        "biography": npc.biography,
        "personality": npc.personality,
        "appearance": npc.appearance,
        "background": npc.background,
        "sex": npc.sex,
        "age": npc.age,
        "weight": npc.weight,
        "height": npc.height,
        "avatar": npc.avatar,
        "current_location_id": npc.current_location_id,
        "npc_status": npc.npc_status,
        "reputation_min_tier": npc.reputation_min_tier,
        "reputation_kill_points": npc.reputation_kill_points,
        # FEAT-246: AI replies toggle and romance attitude
        "npc_ai_enabled": bool(npc.npc_ai_enabled),
        "npc_romance": npc.npc_romance,
        # FEAT-209: admin-only «Готов» mark
        "npc_ready": bool(npc.npc_ready),
        "npc_ready_at": npc.npc_ready_at,
        "npc_ready_by": npc.npc_ready_by,
    }


@router.put("/admin/npcs/{npc_id}/ready", response_model=schemas.NpcReadyResponse)
def admin_set_npc_ready(
    npc_id: int,
    data: schemas.NpcReadyUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:update")),
):
    """FEAT-209 §3.4: toggle the admin «Готов» mark. Idempotent — re-setting keeps the original who/when."""
    npc = db.query(models.Character).filter(
        models.Character.id == npc_id,
        models.Character.is_npc == True,
        or_(models.Character.npc_role.is_(None), models.Character.npc_role != 'mob'),
    ).first()
    if not npc:
        raise HTTPException(status_code=404, detail="NPC не найден")
    try:
        if data.ready:
            if not npc.npc_ready:
                npc.npc_ready = True
                npc.npc_ready_at = datetime.utcnow()
                npc.npc_ready_by = current_user.username
        else:
            npc.npc_ready = False
            npc.npc_ready_at = None
            npc.npc_ready_by = None
        db.commit()
        db.refresh(npc)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Error setting ready mark for NPC {npc_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    return schemas.NpcReadyResponse(
        id=npc.id,
        npc_ready=bool(npc.npc_ready),
        npc_ready_at=npc.npc_ready_at,
        npc_ready_by=npc.npc_ready_by,
    )


@router.put("/admin/npcs/{npc_id}")
async def admin_update_npc(
    npc_id: int,
    data: schemas.NpcUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:update")),
    token: str = Depends(OAUTH2_SCHEME),
):
    """Update NPC fields."""
    npc = db.query(models.Character).filter(
        models.Character.id == npc_id,
        models.Character.is_npc == True,
    ).first()
    if not npc:
        raise HTTPException(status_code=404, detail="NPC не найден")

    update_data = data.dict(exclude_unset=True)
    # FEAT-246: an explicit null on the NOT NULL toggle means «off», not a DB error.
    if "npc_ai_enabled" in update_data and update_data["npc_ai_enabled"] is None:
        update_data["npc_ai_enabled"] = False
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    old_subrace_id = npc.id_subrace
    old_role = npc.npc_role
    old_level = npc.level
    old_class_id = npc.id_class
    old_status = npc.npc_status

    # FEAT-181 C6: gold is not an ORM field here — a changed value needs economy:adjust and
    # becomes an admin_adjust posting in the same commit.
    target_balance = update_data.pop("currency_balance", None)
    if target_balance is not None and target_balance < 0:
        raise HTTPException(status_code=400, detail="Баланс не может быть отрицательным")
    if target_balance is not None and target_balance != npc.currency_balance:
        _require_balance_permission(current_user)
    else:
        target_balance = None

    old_location_id = npc.current_location_id
    for field, value in update_data.items():
        setattr(npc, field, value)

    # FEAT-253: an admin move or status change of an escorted NPC ends the follow (the escort sweep closes it)
    if npc.current_location_id != old_location_id or npc.npc_status != old_status:
        npc_follow.clear_pointer(npc)

    if update_data.get("npc_status") == "alive" and old_status == "dead":
        _restore_revived_npc(db, npc.id)  # FEAT-200 (fix 1): an admin revival restores health too

    # FEAT-123 / FEAT-204 (shared with the FEAT-252 fate): teleport-link purge, a guard back to a fixed post
    if "npc_role" in update_data:
        npc_fate.apply_role_change(db, npc, old_role)

    try:
        if target_balance is not None:
            crud.admin_set_balance(
                db, npc.id, target_balance,
                actor_user_id=current_user.id,
                comment=crud.NPC_FORM_ADJUST_COMMENT,
                metadata={"source": "admin_npc_update"},
            )
        db.commit()
        db.refresh(npc)
    except (SQLAlchemyError, crud.econ_ledger.EconomyError) as e:
        db.rollback()
        logger.error(f"Error updating NPC {npc_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении NPC")

    # Apply subrace stat preset if id_subrace changed
    new_subrace_id = update_data.get("id_subrace")
    if new_subrace_id is not None and new_subrace_id != old_subrace_id:
        attributes = crud.generate_attributes_for_subrace(db, new_subrace_id)
        if attributes:
            try:
                await crud.send_attributes_update_request(npc.id, attributes, token)
                await crud.send_recalculate_request(npc.id, token)
            except Exception as e:
                logger.warning(f"Failed to update attributes for NPC {npc_id} after subrace change: {e}")

    # FEAT-196: resource maximums follow the level and the class; non-fatal.
    if npc.level != old_level or npc.id_class != old_class_id:
        await asyncio.to_thread(crud.notify_level_changed, npc.id)

    return {"detail": "NPC обновлен", "id": npc.id}


@router.delete("/admin/npcs/{npc_id}")
async def admin_delete_npc(
    npc_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("npcs:delete")),
    token: str = Depends(OAUTH2_SCHEME),
):
    """Delete NPC with cascade cleanup (attributes, inventory, skills)."""
    npc = db.query(models.Character).filter(
        models.Character.id == npc_id,
        models.Character.is_npc == True,
    ).first()
    if not npc:
        raise HTTPException(status_code=404, detail="NPC не найден")

    headers = {"Authorization": f"Bearer {token}"}

    # Cascade cleanup: inventory
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.INVENTORY_SERVICE_URL}{npc_id}/all",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Inventory cleared for NPC {npc_id}")
            else:
                logger.warning(f"Failed to clear inventory for NPC {npc_id}: {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error clearing inventory for NPC {npc_id}: {e}")

    # Cascade cleanup: skills
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.SKILLS_SERVICE_URL}admin/character_skills/by_character/{npc_id}",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Skills cleared for NPC {npc_id}")
            else:
                logger.warning(f"Failed to clear skills for NPC {npc_id}: {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error clearing skills for NPC {npc_id}: {e}")

    # Cascade cleanup: attributes
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.delete(
                f"{settings.ATTRIBUTES_SERVICE_URL}{npc_id}",
                headers=headers,
            )
            if resp.status_code == 200:
                logger.info(f"Attributes cleared for NPC {npc_id}")
            else:
                logger.warning(f"Failed to clear attributes for NPC {npc_id}: {resp.status_code}")
    except Exception as e:
        logger.warning(f"Error clearing attributes for NPC {npc_id}: {e}")

    # Delete the NPC row (FEAT-181 C8: its gold is posted to the location treasury first)
    try:
        crud.post_character_deletion(db, npc)
        patrol_crud.delete_patrol(db, npc.id)   # FEAT-204: no FK on guard_patrols -> explicit cleanup
        db.delete(npc)
        db.commit()
    except (SQLAlchemyError, crud.econ_ledger.EconomyError) as e:
        db.rollback()
        logger.error(f"Error deleting NPC {npc_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении NPC")

    return {"detail": f"NPC с ID {npc_id} удален"}


# ============================================================
# NPC Public endpoint
# ============================================================

@router.get("/npcs/by_location", response_model=List[schemas.NpcInLocation])
def get_npcs_by_location(location_id: int, db: Session = Depends(get_db)):
    """Returns list of NPCs at a given location (excludes mobs, dead NPCs and knocked-out guards)."""
    now = datetime.utcnow()
    npcs = db.query(models.Character).filter(
        models.Character.current_location_id == location_id,
        models.Character.is_npc == True,
        # NULL npc_role is a regular NPC (SQL `NULL != 'mob'` is NULL, so test it explicitly)
        or_(models.Character.npc_role.is_(None), models.Character.npc_role != 'mob'),
        models.Character.npc_status != 'dead',
        # FEAT-198: a guard knocked out after a lost fight is away until it recovers
        or_(models.Character.unconscious_until.is_(None), models.Character.unconscious_until <= now),
    ).all()

    # FEAT-204: a patrolling guard shows only a coarse departure bucket (soon / short / long), never minutes
    hints = patrol_crud.departure_hints(
        db, [npc.id for npc in npcs if npc.npc_role == law_core.GUARD_ROLE], now) if npcs else {}
    # FEAT-253: an escorted NPC is listed where its leader stands, marked «В пути с …»
    escorts = npc_follow.escorted_by(
        db, [npc.id for npc in npcs if getattr(npc, "npc_follow_character_id", None)]) if npcs else {}

    result = []
    for npc in npcs:
        race = db.query(models.Race).filter(models.Race.id_race == npc.id_race).first()
        cls = db.query(models.Class).filter(models.Class.id_class == npc.id_class).first()
        result.append({
            "id": npc.id,
            "name": npc.name,
            "avatar": npc.avatar,
            "level": npc.level,
            "class_name": cls.name if cls else None,
            "race_name": race.name if race else None,
            "npc_role": npc.npc_role,
            "patrol_departure": hints.get(npc.id),
            "escorted_by": escorts.get(npc.id),
        })
    return result


# ============================================================
# Mob Template Admin endpoints
# ============================================================

@router.get("/admin/mob-templates", response_model=schemas.MobTemplateListResponse)
def admin_list_mob_templates(
    q: str = Query("", description="Поиск по имени моба"),
    tier: Optional[str] = Query(None, description="Фильтр по типу: normal, elite, boss"),
    country_id: Optional[int] = Query(None, ge=1, description="FEAT-210: mobs spawning in locations of this country"),
    region_id: Optional[int] = Query(None, ge=1, description="FEAT-210: mobs spawning in locations of this region"),
    ready: Optional[bool] = Query(None, description="FEAT-210: filter by the admin «Готов» mark"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Paginated list of mob templates with search, tier, geo (via spawn locations) and ready filters. Admin only."""
    try:
        geo_location_ids = reputation_crud.admin_geo_location_ids(db, country_id, region_id)
        if geo_location_ids is not None and not geo_location_ids:
            return schemas.MobTemplateListResponse(items=[], total=0, page=page, page_size=page_size)
        rows, total = crud.get_mob_templates(db, q=q, tier=tier, page=page, page_size=page_size,
                                             location_ids=geo_location_ids, ready=ready)
        spawn_counts = crud.mob_template_spawn_counts(db, [r.id for r in rows])
        states = unique_mobs.unique_states(db, [r.id for r in rows])
        items = []
        for r in rows:
            item = schemas.MobTemplateResponse.from_orm(r)
            item.spawn_count = spawn_counts.get(r.id, 0)
            item.unique_state = schemas.UniqueMobState(**states[r.id]) if r.id in states else None
            items.append(item)
        return schemas.MobTemplateListResponse(
            items=items,
            total=total,
            page=page,
            page_size=page_size,
        )
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении шаблонов мобов: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.get("/admin/levels/thresholds", response_model=List[schemas.LevelThresholdItem])
def admin_list_level_thresholds(
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:read")),
):
    """Сколько опыта всего нужно для каждого уровня (со 2-го)."""
    return db.query(models.LevelThreshold).order_by(models.LevelThreshold.level_number).all()


@router.put("/admin/levels/thresholds", response_model=schemas.LevelThresholdsSaved)
def admin_save_level_thresholds(
    data: schemas.LevelThresholdsUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("characters:update")),
):
    """Заменить таблицу уровней целиком. Уже набранные уровни у персонажей не отнимаются, а их опыт,
    если он ниже порога их уровня, подтягивается до этого порога."""
    try:
        db.query(models.LevelThreshold).delete(synchronize_session=False)
        for t in data.thresholds:
            db.add(models.LevelThreshold(level_number=t.level_number, required_experience=t.required_experience))
        db.flush()
        raised = crud.raise_xp_to_level_thresholds(db)
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при сохранении таблицы уровней: {e}")
        raise HTTPException(status_code=500, detail="Не удалось сохранить таблицу уровней")
    return schemas.LevelThresholdsSaved(
        thresholds=db.query(models.LevelThreshold).order_by(models.LevelThreshold.level_number).all(),
        raised=raised,
    )


@router.post("/admin/mob-templates/fill-xp")
def admin_fill_mob_xp(
    dry_run: bool = Query(False, description="Только посчитать, сколько шаблонов будет заполнено"),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Опыт по формуле всем шаблонам, у которых он 0: обычный моб 20 + 6 x уровень,
    элитный x3, босс x10. Заполненные вручную не трогаются."""
    try:
        count = crud.fill_mob_xp(db, dry_run=dry_run)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при заполнении опыта мобов: {e}")
        raise HTTPException(status_code=500, detail="Не удалось заполнить опыт мобов")
    return {"count": count, "dry_run": dry_run}


@router.post("/admin/mob-templates", status_code=201)
def admin_create_mob_template(
    data: schemas.MobTemplateCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Create a new mob template. Admin only."""
    try:
        template = crud.create_mob_template(db, data)
        return {
            "id": template.id,
            "name": template.name,
            "description": template.description,
            "tier": template.tier,
            "level": template.level,
            "avatar": template.avatar,
            "id_race": template.id_race,
            "id_subrace": template.id_subrace,
            "id_class": template.id_class,
            "sex": template.sex,
            "base_attributes": template.base_attributes,
            "xp_reward": template.xp_reward,
            "gold_reward": template.gold_reward,
            "respawn_enabled": template.respawn_enabled,
            "respawn_seconds": template.respawn_seconds,
            "is_unique": bool(template.is_unique),
        }
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании шаблона моба: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании шаблона моба")


@router.get("/admin/mob-templates/{template_id}", response_model=schemas.MobTemplateDetailResponse)
def admin_get_mob_template(
    template_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Get mob template detail with skills, loot, and spawn config. Admin only."""
    template = crud.get_mob_template_by_id(db, template_id)
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")
    result = schemas.MobTemplateDetailResponse.from_orm(template)
    state = unique_mobs.unique_states(db, [template.id]).get(template.id)
    result.unique_state = schemas.UniqueMobState(**state) if state else None
    return result


@router.put("/admin/mob-templates/{template_id}/ready", response_model=schemas.MobReadyResponse)
def admin_set_mob_ready(
    template_id: int,
    data: schemas.NpcReadyUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """FEAT-210 §3.4: toggle the admin «Готов» mark. Idempotent — re-setting keeps the original who/when."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")
    try:
        if data.ready:
            if not template.admin_ready:
                template.admin_ready = True
                template.admin_ready_at = datetime.utcnow()
                template.admin_ready_by = current_user.username
        else:
            template.admin_ready = False
            template.admin_ready_at = None
            template.admin_ready_by = None
        db.commit()
        db.refresh(template)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Error setting ready mark for mob template {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")
    return schemas.MobReadyResponse(
        id=template.id,
        admin_ready=bool(template.admin_ready),
        admin_ready_at=template.admin_ready_at,
        admin_ready_by=template.admin_ready_by,
    )


@router.put("/admin/mob-templates/{template_id}")
def admin_update_mob_template(
    template_id: int,
    data: schemas.MobTemplateUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Update mob template. Admin only."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    update_data = data.dict(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")

    try:
        updated = crud.update_mob_template(db, template, data)
        return {
            "id": updated.id,
            "name": updated.name,
            "description": updated.description,
            "tier": updated.tier,
            "level": updated.level,
            "avatar": updated.avatar,
            "id_race": updated.id_race,
            "id_subrace": updated.id_subrace,
            "id_class": updated.id_class,
            "sex": updated.sex,
            "base_attributes": updated.base_attributes,
            "xp_reward": updated.xp_reward,
            "gold_reward": updated.gold_reward,
            "respawn_enabled": updated.respawn_enabled,
            "respawn_seconds": updated.respawn_seconds,
            "is_unique": bool(updated.is_unique),
        }
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении шаблона моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении шаблона моба")


@router.delete("/admin/mob-templates/{template_id}")
def admin_delete_mob_template(
    template_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Delete mob template. Admin only."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    try:
        crud.delete_mob_template(db, template)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении шаблона моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении шаблона моба")

    return {"detail": "Шаблон моба удалён"}


# ============================================================
# Mob Template Skills, Loot, Spawn Config endpoints
# ============================================================

@router.put("/admin/mob-templates/{template_id}/skills")
def admin_update_mob_skills(
    template_id: int,
    data: schemas.MobSkillsUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Replace all skills for a mob template. Admin only."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    try:
        crud.replace_mob_skills(db, template_id, data.skill_ids)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении навыков моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении навыков моба")

    return {"detail": "Навыки обновлены", "skill_ids": data.skill_ids}


@router.put("/admin/mob-templates/{template_id}/loot")
def admin_update_mob_loot(
    template_id: int,
    data: schemas.MobLootUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Replace all loot entries for a mob template. Admin only."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    try:
        crud.replace_mob_loot(db, template_id, data.entries)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении лут-таблицы моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении лут-таблицы моба")

    return {
        "detail": "Лут-таблица обновлена",
        "entries": [e.dict() for e in data.entries],
    }


@router.put("/admin/mob-templates/{template_id}/spawns")
def admin_update_mob_spawns(
    template_id: int,
    data: schemas.MobSpawnUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Replace all spawn rules for a mob template. Admin only."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    try:
        crud.replace_mob_spawns(db, template_id, data.spawns)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении спавн-конфигурации моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении спавн-конфигурации моба")

    return {
        "detail": "Спавн-конфигурация обновлена",
        "spawns": [s.dict() for s in data.spawns],
    }


# ============================================================
# Mob Spawning & Lifecycle endpoints (Phase 3)
# ============================================================

@router.post("/internal/try-spawn")
def internal_try_spawn(
    data: schemas.TrySpawnRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — called by locations-service after post creation.
    Queries spawn rules for the given location, rolls chance, spawns mob if successful.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.
    """
    try:
        result = crud.try_spawn_at_location(db, data.location_id)
        if result is None:
            return {"spawned": False}

        active_mob, character, template = result
        return {
            "spawned": True,
            "mob": {
                "active_mob_id": active_mob.id,
                "character_id": character.id,
                "name": character.name,
                "tier": template.tier,
            },
        }
    except Exception as e:
        logger.error(f"Ошибка при попытке спавна моба на локации {data.location_id}: {e}")
        return {"spawned": False}


# FEAT-218 R14: `active_mobs.spawn_type` is an ENUM('random','manual','dungeon') — a dialogue mob is stored as a
# visible location mob like an admin spawn (no schema change); the dialogue claim keeps its character id.
DIALOGUE_SPAWN_DB_TYPE = "manual"


@router.post("/internal/mobs/spawn", response_model=schemas.InternalMobSpawnResponse, status_code=201)
def internal_spawn_mob(
    data: schemas.InternalMobSpawnRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-218 R14: locations-service spawns the mob of an NPC dialogue `start_battle` action at the NPC's
    location (it decided that no live dialogue mob of this character/node exists). Returns the mob's character id
    for `POST /battles/internal/dialogue-battle`. Lives under /characters/internal/ + X-Internal-Token."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == data.mob_template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")
    if crud._get_location_name(db, data.location_id) is None:
        raise HTTPException(status_code=404, detail="Локация не найдена")
    if sea_crud.is_sea_zone(db, data.location_id):
        db.rollback()
        raise HTTPException(status_code=409, detail=sea_crud.MSG_OPEN_SEA)
    try:
        active_mob, character = crud.spawn_mob_from_template(
            db, data.mob_template_id, data.location_id, DIALOGUE_SPAWN_DB_TYPE
        )
    except unique_mobs.UniqueMobBlocked as e:
        # FEAT-227: player-facing text — locations-service shows the detail in the dialogue
        db.rollback()
        raise HTTPException(status_code=409, detail=e.player_message)
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при спавне моба диалога (шаблон {data.mob_template_id}, "
                     f"локация {data.location_id}): {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании моба")
    return schemas.InternalMobSpawnResponse(
        mob_character_id=int(character.id), active_mob_id=int(active_mob.id),
        location_id=int(active_mob.location_id),
    )


@router.post("/admin/active-mobs/spawn", status_code=201)
def admin_manual_spawn(
    data: schemas.ManualSpawnRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Admin manually spawns a mob at a location."""
    template = db.query(models.MobTemplate).filter(models.MobTemplate.id == data.mob_template_id).first()
    if not template:
        raise HTTPException(status_code=404, detail="Шаблон моба не найден")

    try:
        active_mob, character = crud.spawn_mob_from_template(
            db, data.mob_template_id, data.location_id, "manual"
        )
        return {
            "id": active_mob.id,
            "character_id": character.id,
            "location_id": active_mob.location_id,
            "status": active_mob.status,
        }
    except unique_mobs.UniqueMobBlocked as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=e.admin_message)
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при ручном спавне моба: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании моба")


@router.get("/admin/active-mobs", response_model=schemas.ActiveMobListResponse)
def admin_list_active_mobs(
    location_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    template_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """List active mobs with filters. Admin only."""
    try:
        items, total = crud.get_active_mobs(
            db, location_id=location_id, status=status,
            template_id=template_id, page=page, page_size=page_size,
        )
        result_items = []
        for am in items:
            template = db.query(models.MobTemplate).filter(models.MobTemplate.id == am.mob_template_id).first()
            result_items.append(schemas.ActiveMobResponse(
                id=am.id,
                mob_template_id=am.mob_template_id,
                character_id=am.character_id,
                location_id=am.location_id,
                status=am.status,
                battle_id=am.battle_id,
                spawn_type=am.spawn_type,
                spawned_at=am.spawned_at,
                killed_at=am.killed_at,
                respawn_at=am.respawn_at,
                template_name=template.name if template else None,
                template_tier=template.tier if template else None,
                template_level=template.level if template else None,
            ))
        return schemas.ActiveMobListResponse(
            items=result_items,
            total=total,
            page=page,
            page_size=page_size,
        )
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении активных мобов: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.delete("/admin/active-mobs/{active_mob_id}")
def admin_delete_active_mob(
    active_mob_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Remove an active mob and its Character record. Admin only."""
    active_mob = crud.get_active_mob_by_id(db, active_mob_id)
    if not active_mob:
        raise HTTPException(status_code=404, detail="Активный моб не найден")

    try:
        crud.delete_active_mob(db, active_mob)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении активного моба {active_mob_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении моба")

    return {"detail": "Моб удалён"}


@router.get("/mobs/by_location", response_model=List[schemas.MobInLocation])
def get_mobs_by_location(
    location_id: int = Query(..., description="ID локации"),
    db: Session = Depends(get_db),
):
    """Public endpoint: returns alive/in_battle mobs at a given location."""
    try:
        return crud.get_mobs_at_location(db, location_id)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении мобов на локации {location_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.get("/home-leaderboards", response_model=schemas.HomeLeaderboardsResponse)
def get_home_leaderboards(
    limit: int = Query(3, ge=1, le=10, description="Сколько игроков в каждом топе"),
    db: Session = Depends(get_db),
):
    """Public: top players for the home-page mini-stats block — characters
    written in the last 24h, PvP wins, and PvE points (sum of defeated mob
    levels), each as a top-N list with name/avatar."""
    try:
        return crud.get_home_leaderboards(db, limit=limit)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении статистики для главной: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


# ============================================================
# Mob Packs (FEAT-147)
# ============================================================

@router.get("/admin/mob-packs", response_model=schemas.MobPackListResponse)
def admin_list_mob_packs(
    q: str = Query("", description="Поиск по имени стаи"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Paginated list of mob pack templates. Admin only."""
    try:
        items, total = crud.get_mob_packs(db, q=q, page=page, page_size=page_size)
        return schemas.MobPackListResponse(items=items, total=total, page=page, page_size=page_size)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении списка стай: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/admin/mob-packs", status_code=201, response_model=schemas.MobPackDetailResponse)
def admin_create_mob_pack(
    data: schemas.MobPackCreate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Create a mob pack template (name + heterogeneous members). Admin only."""
    try:
        pack = crud.create_mob_pack(db, data)
        return crud.get_mob_pack_detail(db, pack.id)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при создании стаи: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при создании стаи")


@router.get("/admin/mob-packs/{pack_id}", response_model=schemas.MobPackDetailResponse)
def admin_get_mob_pack(
    pack_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Get a mob pack template with its members. Admin only."""
    detail = crud.get_mob_pack_detail(db, pack_id)
    if not detail:
        raise HTTPException(status_code=404, detail="Стая не найдена")
    return detail


@router.put("/admin/mob-packs/{pack_id}", response_model=schemas.MobPackDetailResponse)
def admin_update_mob_pack(
    pack_id: int,
    data: schemas.MobPackUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Update a mob pack template. Admin only."""
    pack = db.query(models.MobPack).filter(models.MobPack.id == pack_id).first()
    if not pack:
        raise HTTPException(status_code=404, detail="Стая не найдена")
    try:
        crud.update_mob_pack(db, pack, data)
        return crud.get_mob_pack_detail(db, pack_id)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении стаи {pack_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении стаи")


@router.delete("/admin/mob-packs/{pack_id}")
def admin_delete_mob_pack(
    pack_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Delete a mob pack template (and any spawned instances). Admin only."""
    pack = db.query(models.MobPack).filter(models.MobPack.id == pack_id).first()
    if not pack:
        raise HTTPException(status_code=404, detail="Стая не найдена")
    try:
        crud.delete_mob_pack(db, pack)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении стаи {pack_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении стаи")
    return {"detail": "Стая удалена"}


@router.post("/admin/mob-packs/place", status_code=201)
def admin_place_pack(
    data: schemas.PlacePackRequest,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Manually place a pack on a location — spawns all its members. Admin only."""
    try:
        active_pack, created = crud.place_pack_on_location(db, data.pack_id, data.location_id)
    except unique_mobs.UniqueMobBlocked as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=e.admin_message)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        db.rollback()
        logger.error(f"Ошибка при размещении стаи {data.pack_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при размещении стаи")
    return {
        "id": active_pack.id,
        "pack_id": active_pack.pack_id,
        "location_id": active_pack.location_id,
        "status": active_pack.status,
        "spawned_mobs": created,
    }


@router.get("/admin/active-mob-packs", response_model=schemas.ActiveMobPackListResponse)
def admin_list_active_mob_packs(
    location_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    pack_id: Optional[int] = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """List spawned pack instances. Admin only."""
    try:
        items, total = crud.get_active_mob_packs(
            db, location_id=location_id, status=status,
            pack_id=pack_id, page=page, page_size=page_size,
        )
        return schemas.ActiveMobPackListResponse(items=items, total=total, page=page, page_size=page_size)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении активных стай: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.delete("/admin/active-mob-packs/{active_pack_id}")
def admin_delete_active_mob_pack(
    active_pack_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Remove a spawned pack and all its mobs. Admin only."""
    active_pack = crud.get_active_mob_pack_by_id(db, active_pack_id)
    if not active_pack:
        raise HTTPException(status_code=404, detail="Активная стая не найдена")
    try:
        crud.delete_active_mob_pack(db, active_pack)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при удалении активной стаи {active_pack_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении стаи")
    return {"detail": "Стая удалена с локации"}


@router.get("/mob-packs/by_location", response_model=List[schemas.MobPackInLocation])
def get_mob_packs_by_location(
    location_id: int = Query(..., description="ID локации"),
    db: Session = Depends(get_db),
):
    """Public: alive/in_battle packs at a location, one entry per pack."""
    try:
        return crud.get_packs_at_location(db, location_id)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении стай на локации {location_id}: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.get("/internal/mob-pack/{active_pack_id}", response_model=schemas.MobPackRosterResponse)
def internal_get_pack_roster(
    active_pack_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Internal (battle-service): living member character_ids of a spawned pack.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.
    """
    roster = crud.get_pack_roster(db, active_pack_id)
    if roster is None:
        raise HTTPException(status_code=404, detail="Активная стая не найдена")
    return roster


# ============================================================
# Rewards & Internal Mob Endpoints (Phase 4)
# ============================================================

@router.post("/{character_id}/add_rewards", response_model=schemas.AddRewardsResponse)
def add_rewards(
    character_id: int,
    data: schemas.AddRewardsRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — adds XP and gold to a character.

    FEAT-169 §3.1: вызывают только контейнеры (battle-service после победы в
    PvE, battle-pass-service и dungeon-service при выдаче наград), с фронтенда
    маршрут не дёргается. Обязателен заголовок X-Internal-Token; nginx с его
    правилом `return 403` остаётся вторым слоем, а не единственным.
    """
    # FEAT-168 #6: книга опыта запрашивается до любой работы с БД — сессия не
    # должна ждать соседний сервис с открытой транзакцией (инцидент 2026-09-04).
    # Обработчик синхронный (обычный `def`), поэтому блокирующий вызов уместен:
    # он исполняется в threadpool и event loop не трогает.
    xp_multiplier = (
        crud.get_character_xp_multiplier(character_id, data.xp_source)
        if data.xp > 0 else None
    )
    # FEAT-181 C2: золото — проводка из казны (payer/location_id), повтор
    # idempotency_key → duplicate=true без опыта и золота. Старые клиенты новых
    # полей не шлют и получают прежнее поведение (battle_reward из казны локации).
    result = crud.add_rewards_to_character(
        db, character_id, data.xp, data.gold,
        xp_source=data.xp_source, xp_multiplier=xp_multiplier,
        gold_op_type=data.gold_op_type,
        location_id=data.location_id,
        payer=data.payer,
        idempotency_key=data.idempotency_key,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    return schemas.AddRewardsResponse(
        ok=True,
        new_balance=result.new_balance,
        new_xp=result.new_xp,
        duplicate=result.duplicate,
    )


@router.get("/internal/mob-reward-data/{character_id}", response_model=schemas.MobRewardDataResponse)
def get_mob_reward_data_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — returns mob template reward data for a given mob character_id.
    Used by battle-service to determine PvE rewards.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.
    """
    reward_data = crud.get_mob_reward_data(db, character_id)
    if reward_data is None:
        raise HTTPException(status_code=404, detail="Персонаж не является мобом или не найден")
    return reward_data


@router.put("/internal/active-mob-status/{character_id}")
def update_mob_status(
    character_id: int,
    data: schemas.UpdateActiveMobStatusRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — updates active mob status.
    Called by battle-service after PvE battle ends.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.

    FEAT-227: optional `battle_id` / `killer_character_ids`. The death of a unique mob (non-dungeon) is recorded in
    `unique_mob_deaths` in the same commit (a repeated report records nothing new) and, after the response,
    locations-service is nudged (`unique-mob-sync`) — best effort, its sweep reconciles a lost nudge.
    """
    try:
        result, death_id = crud.set_active_mob_status(
            db, character_id, data.status,
            battle_id=data.battle_id, killer_character_ids=data.killer_character_ids,
        )
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении статуса моба {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении статуса моба")
    if result is None:
        raise HTTPException(status_code=404, detail="Активный моб не найден")
    if death_id is not None:
        background_tasks.add_task(locations_client.sync_unique_mob_death, death_id)
    return {"ok": True, "status": result.status, "unique_death_id": death_id}


# ============================================================
# FEAT-227: unique mobs (admin «Мир» → «Уникальные мобы»)
# ============================================================

@router.get("/admin/unique-mobs", response_model=List[schemas.UniqueMobAdminItem])
def admin_list_unique_mobs(
    status: str = Query("all", description="alive (не убит: жив или не размещён) | dead | all"),
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """Every unique template (+ any template still holding an open death row) with its state: 'alive' (a living
    non-dungeon copy exists), 'dead' (open death row: killers, battle, place), 'absent' (neither)."""
    if status not in unique_mobs.LIST_FILTERS:
        raise HTTPException(status_code=422, detail="Фильтр должен быть alive, dead или all")
    try:
        return unique_mobs.list_unique_mobs(db, status)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении уникальных мобов: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


@router.post("/admin/unique-mobs/{template_id}/reset")
def admin_reset_unique_mob(
    template_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user=Depends(require_permission("mobs:manage")),
):
    """«Воскресить»: closes the open death row (reset_at / reset_by_user_id). The mob is NOT placed — spawn it or
    place its pack again. locations-service is nudged (chronicle `unique_mob_reset`). 404 — no such template / not
    unique, 409 «Моб жив» — no open death."""
    try:
        death_id = unique_mobs.reset_death(db, template_id, getattr(current_user, "id", None))
    except unique_mobs.UniqueMobError as e:
        raise HTTPException(status_code=e.status_code, detail=e.message)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при сбросе уникального моба {template_id}: {e}")
        raise HTTPException(status_code=500, detail="Не удалось сбросить моба")
    background_tasks.add_task(locations_client.sync_unique_mob_death, death_id)
    return {"ok": True}


# ============================================================
# Internal: NPC status update (used by battle-service)
# ============================================================

def _restore_revived_npc(db: Session, npc_id: int) -> None:
    """FEAT-200 (fix 1): a revived NPC comes back at full health / resources, otherwise an attack on it
    starts a battle whose target is already down. Best effort: the revival itself must not fail on it
    (battle-service also refuses a battle against an NPC with no health)."""
    try:
        law_crud.heal_guard(db, npc_id)  # generic "current = max" for every resource, not guard-specific
    except SQLAlchemyError as e:
        logger.warning(f"Не удалось восстановить здоровье NPC {npc_id} при оживлении: {e}")


@router.put("/internal/npc-status/{character_id}")
def update_npc_status(
    character_id: int,
    data: schemas.UpdateNpcStatusRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — updates NPC status (alive/dead).
    Called by battle-service after a battle where an NPC is defeated.
    Only works for NPCs (is_npc=True, npc_role != 'mob').

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.

    FEAT-197: 'dead' is a conditional alive -> dead transition (a repeated report is
    a no-op, `killed` = false). Only on a real transition, and when the optional
    `killer_character_ids` are given, every PLAYER among them gets the kill
    reputation in the NPC's region (same transaction, idempotent per battle/killer).
    """
    npc = db.query(models.Character).filter(
        models.Character.id == character_id,
        models.Character.is_npc == True,
        # NULL npc_role is a regular NPC (SQL `NULL != 'mob'` is NULL, so test it explicitly)
        or_(models.Character.npc_role.is_(None), models.Character.npc_role != 'mob'),
    ).first()
    if not npc:
        raise HTTPException(status_code=404, detail="NPC не найден")

    killed = False
    knocked_out_until = None
    outcome = None
    try:
        if data.status == "dead":
            if (npc.npc_role or "") == law_core.GUARD_ROLE:
                # FEAT-198 (user decision 3, §3.14 A2): a guard is never killed — a knock-out instead; the
                # reputation and the crime apply on that transition exactly like a kill.
                knocked_out_until = law_crud.knock_out_guard(db, npc.id, battle_id=data.battle_id)
                killed = knocked_out_until is not None
            else:
                killed = db.query(models.Character).filter(
                    models.Character.id == character_id,
                    models.Character.npc_status == "alive",
                ).update({models.Character.npc_status: "dead"}, synchronize_session=False) == 1
                if killed:
                    npc_follow.clear_pointer(npc)  # FEAT-253: a dead NPC follows nobody
            if killed and data.killer_character_ids:
                # FEAT-199: one orchestrator — the witness roll sits BEFORE both the kill reputation and the
                # crime (FEAT-197/198); unseen / masked kills are deferred (same transaction, same keys)
                outcome = shadow_crud.npc_kill_consequences(
                    db, npc, battle_id=data.battle_id, killer_ids=data.killer_character_ids)
        else:
            npc.npc_status = data.status
            if data.status == "alive":
                # FEAT-198: reviving also ends a guard's knock-out, so the NPC is visible / on duty at once
                npc.unconscious_until = None
                _restore_revived_npc(db, npc.id)
        db.commit()
        db.refresh(npc)
    except (SQLAlchemyError, reputation_crud.ReputationError, law_crud.LawError) as e:
        db.rollback()
        logger.error(f"Ошибка при обновлении статуса NPC {character_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении статуса NPC")

    if outcome is not None:
        outcome.publish()
    return {
        "ok": True,
        "status": npc.npc_status,
        "killed": killed,
        "knocked_out_until": knocked_out_until.isoformat() if knocked_out_until else None,
    }


# ============================================================
# Internal: FEAT-252 «судьба жителя» (used by locations-service)
# ============================================================

@router.post("/internal/npc-fate/apply")
def apply_npc_fate(
    req: schemas.NpcFateApplyRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Apply a quest-ending fate to an NPC in one transaction: death «за кадром» (no reputation / crime), move or
    hide, role (same side effects as the admin form), biography line. Idempotent by value.
    404 — no such NPC (or a mob); 409 — the NPC is in an active battle; 422 — the location does not exist."""
    try:
        return npc_fate.apply_fate(db, req)
    except npc_fate.FateError as e:
        db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"FEAT-252: fate {req.op_key} for NPC {req.npc_id} failed: {e}")
        raise HTTPException(status_code=500, detail="Не удалось применить судьбу жителя")


# ============================================================
# Internal: FEAT-253 «Сопроводить жителя» (used by locations-service)
# ============================================================

@router.post("/internal/npc-escort/start", response_model=schemas.NpcEscortStartResponse)
def start_npc_escort(
    req: schemas.NpcEscortStartRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """The NPC starts following the player. 404 — no such NPC / player; 409 — dead, a guard, following someone
    else, in battle, in another location, or the player is activity-locked. The same player again → 200."""
    try:
        result = npc_follow.start(db, req.npc_id, req.character_id)
        db.commit()
        return result
    except npc_follow.EscortError as e:
        db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"FEAT-253: escort start NPC {req.npc_id} / character {req.character_id} failed: {e}")
        raise HTTPException(status_code=500, detail="Не удалось взять жителя с собой")


@router.post("/internal/npc-escort/stop", response_model=schemas.NpcEscortStopResponse)
def stop_npc_escort(
    req: schemas.NpcEscortStopRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """The NPC stops following the player and, when ``return_location_id`` is given, goes there (home).
    Idempotent: a pointer that is not this player's → 200 ``stopped: false``. 409 — the NPC is in battle."""
    try:
        result = npc_follow.stop(db, req.npc_id, req.character_id, req.return_location_id)
        db.commit()
        return result
    except npc_follow.EscortError as e:
        db.rollback()
        raise HTTPException(status_code=e.status_code, detail=e.detail)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"FEAT-253: escort stop NPC {req.npc_id} / character {req.character_id} failed: {e}")
        raise HTTPException(status_code=500, detail="Не удалось отпустить жителя")


# ============================================================
# Internal: Record mob kill (used by battle-service for bestiary)
# ============================================================

@router.post("/internal/record-mob-kill", response_model=schemas.RecordMobKillResponse)
def record_mob_kill_endpoint(
    req: schemas.RecordMobKillRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — records a mob kill for the bestiary.
    Called by battle-service after PvE battle ends.
    Idempotent — duplicate calls return already_recorded=true.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.
    """
    result = crud.record_mob_kill(db, req.character_id, req.mob_character_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Моб не найден по указанному character_id")
    return result


# ============================================================
# Internal: Spawn dungeon mobs (used by dungeon-service)
# ============================================================

@router.post(
    "/internal/spawn-dungeon-mobs",
    response_model=schemas.SpawnDungeonMobsResponse,
    status_code=201,
)
def spawn_dungeon_mobs_endpoint(
    req: schemas.SpawnDungeonMobsRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — spawns ActiveMob entries from given mob templates.
    Called by dungeon-service when party enters a battle/boss room or triggers corridor battle.
    Creates a Character (is_npc=True) + ActiveMob record for each template.
    Returns list of character_ids for the spawned mobs.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.
    """
    character_ids = []
    for template_id in req.mob_template_ids:
        template = db.query(models.MobTemplate).filter(
            models.MobTemplate.id == template_id
        ).first()
        if not template:
            logger.warning(
                f"Шаблон моба {template_id} не найден при спавне для подземелья"
            )
            continue
        try:
            active_mob, character = crud.spawn_mob_from_template(
                db, template_id, req.location_id, "dungeon",
                stat_multiplier=req.stat_multiplier,
            )
            character_ids.append(character.id)
        except Exception as e:
            db.rollback()
            logger.error(
                f"Ошибка при спавне моба из шаблона {template_id} для подземелья: {e}"
            )
            raise HTTPException(
                status_code=500,
                detail=f"Ошибка при создании моба из шаблона {template_id}",
            )

    if not character_ids:
        raise HTTPException(
            status_code=400,
            detail="Не удалось создать ни одного моба — шаблоны не найдены",
        )

    return schemas.SpawnDungeonMobsResponse(character_ids=character_ids)


@router.post("/internal/despawn-dungeon-mobs")
def despawn_dungeon_mobs_endpoint(
    req: schemas.DespawnDungeonMobsRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """FEAT-175: remove dungeon mobs once their fight is over, so they never
    linger (or respawn) on the surface. Only `spawn_type='dungeon'` rows are
    touched; the hidden `npc_role='mob'` character rows stay (battle history
    and logs still point at them). Idempotent."""
    return {"removed": crud.despawn_dungeon_mobs(db, req.character_ids)}


# ============================================================
# Internal: Activity lock (FEAT-175, used by dungeon-service)
# ============================================================

def _lock_rows(db: Session, character_ids: List[int]):
    ids = sorted(set(int(c) for c in character_ids))
    if not ids:
        return []
    # Sorted ids + FOR UPDATE: concurrent callers lock rows in the same order.
    return (
        db.query(models.Character)
        .filter(models.Character.id.in_(ids))
        .order_by(models.Character.id)
        .with_for_update()
        .all()
    )


@router.get(
    "/internal/{character_id}/activity-lock",
    response_model=schemas.ActivityLockResponse,
)
def internal_get_activity_lock(
    character_id: int,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    return activity_lock.lock_for_character(character)


@router.post("/internal/activity-lock/dungeon")
def internal_set_dungeon_lock(
    req: schemas.DungeonLockRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Lock characters into a dungeon run — all or nothing.

    409 (nothing written) if any character is missing, knocked out, or already
    locked into a different session. Re-locking into the same session is a
    no-op, so the call is idempotent.
    """
    rows = _lock_rows(db, req.character_ids)
    found = {c.id for c in rows}
    missing = sorted(set(int(c) for c in req.character_ids) - found)
    if missing:
        db.rollback()
        raise HTTPException(status_code=404, detail=f"Персонаж не найден: {missing[0]}")
    for c in rows:
        lock = activity_lock.lock_for_character(c)
        if lock["locked"] and not (
            lock["reason"] == activity_lock.REASON_DUNGEON
            and lock["dungeon_session_id"] == req.session_id
        ):
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail={
                    "character_id": c.id,
                    "message": activity_lock.lock_message(lock, subject=c.name),
                    "activity_lock": lock,
                },
            )
    for c in rows:
        c.dungeon_session_id = req.session_id
    db.commit()
    return {"locked": sorted(found), "session_id": req.session_id}


@router.post("/internal/activity-lock/dungeon/clear")
def internal_clear_dungeon_lock(
    req: schemas.DungeonLockRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Release the dungeon lock — only where it still points at this session
    (a newer run must never be unlocked by an old one). Idempotent."""
    cleared = []
    for c in _lock_rows(db, req.character_ids):
        if c.dungeon_session_id == req.session_id:
            c.dungeon_session_id = None
            cleared.append(c.id)
    db.commit()
    return {"cleared": cleared}


@router.post("/internal/activity-lock/knockout")
def internal_knockout(
    req: schemas.KnockoutRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Knock characters out until now + seconds (dungeon wipe). Also releases
    their dungeon lock and, if `return_location_id` is given, puts anyone who
    is somewhere else back on that location. Idempotent: re-applying only
    extends `unconscious_until` to the later moment."""
    until = datetime.utcnow() + timedelta(seconds=req.seconds)
    result = []
    for c in _lock_rows(db, req.character_ids):
        if req.session_id is None or c.dungeon_session_id == req.session_id:
            c.dungeon_session_id = None
        if c.unconscious_until is None or c.unconscious_until < until:
            c.unconscious_until = until
        moved = False
        if req.return_location_id is not None and c.current_location_id != req.return_location_id:
            c.current_location_id = req.return_location_id
            c.house_room_id = None  # FEAT-180 stage 7: out of any house
            moved = True
        result.append({"character_id": c.id, "moved": moved})
    db.commit()
    return {"until": until.isoformat(), "characters": result}


# ============================================================
# Internal: Deduct gold (used by dungeon-service)
# ============================================================

@router.post(
    "/internal/deduct-gold",
    response_model=schemas.DeductGoldResponse,
)
def deduct_gold_endpoint(
    req: schemas.DeductGoldRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Internal endpoint — charges a character (player → treasury posting).
    Called by dungeon-service for merchant purchases, rest costs, revive costs.
    Returns 400 if insufficient gold.

    FEAT-162 §3.4: живёт под префиксом /characters/internal/, который nginx
    отдаёт 403 снаружи, плюс обязательный заголовок X-Internal-Token.

    FEAT-181 C3: `op_type` (default dungeon_expense) is posted to the treasury of
    `location_id`, else of the character's current location, else «Казна Скитальцев».
    A repeated `idempotency_key` charges nothing and returns duplicate=true.
    """
    character = db.query(models.Character).filter(
        models.Character.id == req.character_id
    ).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    if req.idempotency_key and crud.operation_exists(db, req.idempotency_key):
        return schemas.DeductGoldResponse(ok=True, new_balance=character.currency_balance, duplicate=True)

    forms = crud.currency_forms(db)
    current_balance = crud.econ_ledger.lock_characters(db, [req.character_id]).get(req.character_id, 0)

    def _insufficient() -> HTTPException:
        return HTTPException(
            status_code=400,
            detail=(
                f"Недостаточно {forms.genitive} (имеется "
                f"{crud.econ_ledger.format_currency(current_balance, forms)}, нужно "
                f"{crud.econ_ledger.format_currency(req.amount, forms)})"
            ),
        )

    if current_balance < req.amount:
        db.rollback()
        raise _insufficient()

    location_id = req.location_id if req.location_id is not None else character.current_location_id
    try:
        result = crud.econ_ledger.post_operation(
            db,
            op_type=req.op_type,
            legs=[crud.econ_ledger.Leg(
                crud.econ_ledger.AccountRef.character(req.character_id),
                crud.payer_account(db, location_id),
                req.amount,
            )],
            source_service=crud.ECON_SOURCE_SERVICE,
            location_id=location_id,
            metadata={"caller": "internal/deduct-gold"},
            idempotency_key=req.idempotency_key,
        )
    except crud.econ_ledger.DuplicateOperation:
        db.rollback()
        db.refresh(character)
        return schemas.DeductGoldResponse(ok=True, new_balance=character.currency_balance, duplicate=True)
    except crud.econ_ledger.InsufficientFunds:
        db.rollback()
        raise _insufficient()

    db.commit()

    return schemas.DeductGoldResponse(
        ok=True,
        new_balance=result.balances.get(req.character_id, current_balance - req.amount),
    )


# ============================================================
# Public: Bestiary endpoint
# ============================================================

@router.get("/bestiary", response_model=schemas.BestiaryResponse)
def get_bestiary_endpoint(
    character_id: Optional[int] = Query(None, description="ID персонажа для проверки убийств"),
    db: Session = Depends(get_db),
):
    """
    Public endpoint (no auth) — returns bestiary data with visibility rules.
    If character_id is given, shows which mobs the character has killed.
    """
    try:
        return crud.get_bestiary(db, character_id=character_id)
    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении бестиария: {e}")
        raise HTTPException(status_code=500, detail="Внутренняя ошибка сервера")


# ============================================================
# Character Logs (FEAT-095)
# ============================================================

@router.post("/internal/{character_id}/logs", response_model=schemas.CharacterLogResponse, status_code=201)
def create_character_log_endpoint(
    character_id: int,
    data: schemas.CreateCharacterLogRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """
    Запись события в журнал персонажа (internal, service-to-service).

    FEAT-162 §3.4: живёт под префиксом /characters/internal/ (nginx отдаёт 403
    снаружи) и требует заголовок X-Internal-Token. Раньше эндпоинт был публичным,
    и кто угодно мог подделать записи в журнале любого персонажа.
    Вызывающие: character-attributes-service, locations-service.
    GET /characters/{character_id}/logs остаётся публичным чтением — его читает
    фронтенд (api/characterLogs.ts).
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    log_entry = crud.create_character_log(
        db,
        character_id=character_id,
        event_type=data.event_type,
        description=data.description,
        metadata=data.metadata,
    )
    return schemas.CharacterLogResponse(
        id=log_entry.id,
        character_id=log_entry.character_id,
        event_type=log_entry.event_type,
        description=log_entry.description,
        metadata=log_entry.metadata_,
        created_at=log_entry.created_at,
    )


@router.get("/{character_id}/logs", response_model=schemas.CharacterLogsListResponse)
def get_character_logs_endpoint(
    character_id: int,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    event_type: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """Журнал событий персонажа — только владелец, админ/модератор и NPC.

    FEAT-171 §3.4 C8 (стиль B, решение Q4a): в описаниях и metadata лежат лут,
    золото и опыт, поэтому 403 для чужого и 404 для несуществующего персонажа.
    """
    require_private_access(db, character_id, current_user)
    logs, total = crud.get_character_logs(db, character_id, limit=limit, offset=offset, event_type=event_type)
    return schemas.CharacterLogsListResponse(
        logs=[
            schemas.CharacterLogResponse(
                id=log.id,
                character_id=log.character_id,
                event_type=log.event_type,
                description=log.description,
                metadata=log.metadata_,
                created_at=log.created_at,
            )
            for log in logs
        ],
        total=total,
    )


@router.get(
    "/{character_id}/post-history",
    response_model=None,
    responses={
        200: {
            "description": (
                "Владелец, админ/модератор с characters:read и NPC получают "
                "PostHistoryResponse с xp_earned; чужой зритель — "
                "PublicPostHistoryResponse без этого поля."
            )
        }
    },
)
def get_character_post_history_endpoint(
    character_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[UserRead] = Depends(get_optional_user),
):
    """История постов персонажа — публичная, но без начисленного опыта.

    FEAT-171 §3.4 C7 (стиль A, решение Q4b): у чужого зрителя ключа `xp_earned`
    в постах просто нет.
    """
    allowed = can_view_private(db, character_id, current_user)
    posts = crud.get_character_post_history(db, character_id)
    if allowed:
        return schemas.PostHistoryResponse(
            posts=[schemas.PostHistoryItem(**p) for p in posts],
        )
    return schemas.PublicPostHistoryResponse(
        posts=[schemas.PublicPostHistoryItem(**p) for p in posts],
    )


# ============================================================
# Teleport (FEAT-123) — endpoints
# ============================================================

@router.get("/npcs/{npc_id}/teleport-options", response_model=schemas.TeleportOptionsResponse)
def get_teleport_options(
    npc_id: int,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """List teleport destinations for a teleport-master NPC.

    FEAT-197: `locked_reason` (NPC gate) and per-option `locked_reason` (link gate)
    are computed for the player's active character («Нужна репутация: X»).
    """
    options = crud.list_teleport_options_for_npc(db, npc_id)
    if options is None:
        raise HTTPException(status_code=404, detail="NPC не является Мастером Телепорта")

    # Cooldown belongs to the player's active character (if any)
    cooldown = 0
    npc_locked = None
    row = db.execute(
        text("SELECT current_character FROM users WHERE id = :uid"),  # столбец в users называется current_character
        {"uid": current_user.id},
    ).fetchone()
    if row and row[0]:
        active = db.query(models.Character).filter(models.Character.id == row[0]).first()
        if active is not None:
            cooldown = crud.get_cooldown_seconds_remaining(active)
            npc_locked = crud.teleport_lock_reasons(db, active.id, npc_id, options)

    return schemas.TeleportOptionsResponse(
        from_npc_id=npc_id,
        cooldown_seconds_remaining=cooldown,
        options=[schemas.TeleportOption(**opt) for opt in options],
        locked_reason=npc_locked,
    )


@router.post("/npcs/{npc_id}/teleport", response_model=schemas.TeleportResult)
def post_teleport(
    npc_id: int,
    body: schemas.TeleportRequest,
    db: Session = Depends(get_db),
    current_user=Depends(get_current_user_via_http),
):
    """Execute teleport from source NPC via the chosen link."""
    result = crud.execute_teleport(
        db=db,
        user_id=current_user.id,
        source_npc_id=npc_id,
        link_id=body.link_id,
    )
    if result.get("law_encounter_id"):         # FEAT-198: stopped by the guards on arrival (already committed)
        try:
            encounter = law_crud.get_encounter(db, result["law_encounter_id"])
            law_notify.publish([law_crud.encounter_notice(db, encounter)])
        except Exception:
            logger.exception("law encounter notification after teleport failed")
    if result.get("law_slipped"):              # FEAT-203: the guards did not notice the arrival (already committed)
        try:
            law_notify.publish([law_crud.slip_notice(db, result["character_id"], result["new_location_id"])])
        except Exception:
            logger.exception("law slip notification after teleport failed")
    return schemas.TeleportResult(**result)


# Admin CRUD for teleport links

@router.get("/admin/teleport-links", response_model=List[schemas.TeleportLinkRead])
def admin_list_teleport_links(
    npc_id: Optional[int] = Query(None, description="Filter by from_npc_id"),
    db: Session = Depends(get_db),
    current_user=Depends(get_admin_user),
):
    if npc_id is not None:
        rows = crud.list_teleport_links_by_npc(db, npc_id)
    else:
        rows = db.query(models.TeleportLink).all()
    return rows


@router.post("/admin/teleport-links")
def admin_create_teleport_link(
    data: schemas.TeleportLinkCreate,
    db: Session = Depends(get_db),
    current_user=Depends(get_admin_user),
):
    created = crud.create_teleport_link(db, data)
    return {
        "detail": "Связь телепорта создана",
        "items": [
            {
                "id": row.id,
                "from_npc_id": row.from_npc_id,
                "to_npc_id": row.to_npc_id,
                "cost_gold": row.cost_gold,
                "min_reputation_tier": row.min_reputation_tier,
            }
            for row in created
        ],
    }


@router.patch("/admin/teleport-links/{link_id}", response_model=schemas.TeleportLinkRead)
def admin_patch_teleport_link(
    link_id: int,
    data: schemas.TeleportLinkUpdate,
    db: Session = Depends(get_db),
    current_user=Depends(get_admin_user),
):
    tier_set = "min_reputation_tier" in data.__fields_set__
    if data.cost_gold is None and not tier_set:
        raise HTTPException(status_code=400, detail="Нет данных для обновления")
    return crud.update_teleport_link_cost(
        db, link_id, data.cost_gold,
        min_reputation_tier=data.min_reputation_tier, set_tier=tier_set,
    )


@router.delete("/admin/teleport-links/{link_id}")
def admin_delete_teleport_link(
    link_id: int,
    delete_reverse: bool = Query(True),
    db: Session = Depends(get_db),
    current_user=Depends(get_admin_user),
):
    crud.delete_teleport_link(db, link_id, delete_reverse=delete_reverse)
    return {"detail": "Связь телепорта удалена"}


# ============================================================
# Travel Cooldown (internal, service-to-service)
# ============================================================

@router.post("/internal/{character_id}/set_travel_cooldown")
def set_travel_cooldown(
    character_id: int,
    body: schemas.SetTravelCooldownRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Set or clear travel cooldown for a character (internal endpoint).

    FEAT-162 §3.4: nginx блокирует /characters/internal/ снаружи (403), плюс
    обязательный заголовок X-Internal-Token. Раньше эндпоинт был публичным,
    и любой игрок мог обнулить себе кулдаун перемещения.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    if body.minutes <= 0:
        character.travel_cooldown_until = None
    else:
        character.travel_cooldown_until = datetime.utcnow() + timedelta(minutes=body.minutes)

    try:
        db.commit()
        db.refresh(character)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Ошибка при установке кулдауна перемещения: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении кулдауна перемещения")

    return {
        "travel_cooldown_until": character.travel_cooldown_until.isoformat() if character.travel_cooldown_until else None
    }


# FEAT-181: economy API. Included BEFORE the main router so its static paths
# (/characters/economy/..., /characters/admin/economy/...) win over /characters/{character_id}/... routes.
from economy_api import router as economy_router  # noqa: E402
from reputation_api import router as reputation_router  # noqa: E402
from law_api import router as law_router  # noqa: E402
from shadow_api import router as shadow_router  # noqa: E402
from patrol_api import router as patrol_router  # noqa: E402
from faction_api import router as faction_router  # noqa: E402
from caravan_api import router as caravan_router  # noqa: E402
from fence_api import router as fence_router  # noqa: E402
from caravan_escort_api import router as caravan_escort_router  # noqa: E402
from sea_api import router as sea_router  # noqa: E402
from sea_admin import router as sea_admin_router  # noqa: E402
from sea_owned_api import router as sea_owned_router  # noqa: E402
from customs_api import router as customs_router  # noqa: E402
app.include_router(customs_router)       # FEAT-216; first: /admin/economy/caravans/customs beats .../caravans/{caravan_id}
app.include_router(economy_router)
app.include_router(caravan_router)      # FEAT-211; after the economy router (its /admin/economy/caravans/overview)
app.include_router(caravan_escort_router)  # FEAT-212; player escorts C1–C6 (static /caravans/escort... paths)
app.include_router(sea_router)          # FEAT-213; sea routes S1–S5 (static /sea/... paths)
app.include_router(sea_owned_router)    # FEAT-217; own ships P1–P5, P7, P8, P15–P18 (static /sea/... paths)
app.include_router(sea_admin_router)    # FEAT-213; ship admin A1–A7 (static /admin/sea/... paths)
app.include_router(reputation_router)   # FEAT-197; before the main router like the economy one
app.include_router(law_router)          # FEAT-198; before the main router (static /law/..., /admin/law/... paths)
app.include_router(shadow_router)       # FEAT-199; before the main router (static /renown/..., /admin/shadow/... paths)
app.include_router(patrol_router)       # FEAT-204; /admin/npcs/{id}/patrol[/step]
app.include_router(fence_router)        # FEAT-211; /admin/npcs/{id}/fence
app.include_router(faction_router)      # FEAT-205; before the main router (static /factions/..., /admin/factions/...)
app.include_router(router)


# FEAT-182: living-regions tick. Starts a daemon thread only when ECON_TICK_ENABLED is truthy
# (never under pytest); the slot claim in econ_tick keeps --reload restarts / replicas single-run.
import econ_scheduler  # noqa: E402


@app.on_event("startup")
def start_econ_tick_scheduler():
    econ_scheduler.start_scheduler()
