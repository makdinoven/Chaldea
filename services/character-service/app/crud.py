import asyncio
import threading
import httpx
import math
import re
import time
import models, schemas
import locations_client
import activity_lock
import caravan_escort_public
import unique_mobs
from config import settings
from sqlalchemy import text as sa_text
from sqlalchemy.exc import SQLAlchemyError, IntegrityError
from sqlalchemy.orm import joinedload
from sqlalchemy.orm import Session
from models import (
    CharacterRequest, Race, Subrace, Class, Character, LevelThreshold,
    MobTemplate, MobTemplateSkill, MobLootTable, LocationMobSpawn, ActiveMob,
    MobKill, CharacterLog, TeleportLink,
    MobPack, MobPackMember, ActiveMobPack,
)
from datetime import datetime, timedelta
from typing import NamedTuple, Optional
from fastapi import HTTPException
import econ_core
import econ_ledger
import location_events  # FEAT-250: move kinds for the movement feed
import logging

logger = logging.getLogger("character-service.crud")

# Максимальное число персонажей на пользователя (D13, правило 31).
# Настраивается переменной окружения MAX_CHARACTERS_PER_USER (config.Settings).
# Значение 0 (по умолчанию) или отрицательное = лимита нет, проверка выключена.
CHARACTER_LIMIT_DISABLED = 0


def _internal_token_headers() -> dict:
    """Headers for outgoing calls into another service's internal-only routes
    (FEAT-167 #17/#18: `POST /attributes/`, `POST /inventory/`).

    Imported lazily and read at call time: `auth_http` resolves the env var into
    a module-level constant at import time, and tests override that attribute.
    Mirrors `locations_client._internal_headers`.
    """
    import auth_http
    return {"X-Internal-Token": auth_http.INTERNAL_SERVICE_TOKEN}


# ---------------------------------------------------------------------------
# FEAT-168 #6: XP books — character-XP multiplier from inventory-service
# ---------------------------------------------------------------------------
# An item may accelerate a specific character-XP source (battles, roleplay
# posts, quests, titles, battle pass) or all of them at once. The buff rows live
# in inventory-service (`active_buffs`).
#
# **Ordering rule (review #2).** The multiplier is resolved at the *entry point*
# of a request — before any ORM object is loaded and before the transaction is
# opened — and handed down to the award function as the `xp_multiplier`
# parameter. A DB session must never wait on another service (prod incident
# 2026-09-04, QueuePool), and we must never end someone else's transaction to
# make room for a network call either: a rollback expires every loaded object
# and the caller then blows up on its next attribute read.

XP_SOURCE_BATTLE = "character_xp_battle_bonus"
XP_SOURCE_POST = "character_xp_post_bonus"
XP_SOURCE_QUEST = "character_xp_quest_bonus"
XP_SOURCE_TITLE = "character_xp_title_bonus"
XP_SOURCE_PASS = "character_xp_pass_bonus"

CHARACTER_XP_SOURCES = frozenset({
    XP_SOURCE_BATTLE,
    XP_SOURCE_POST,
    XP_SOURCE_QUEST,
    XP_SOURCE_TITLE,
    XP_SOURCE_PASS,
})

XP_MULTIPLIER_TIMEOUT_SECONDS = 5.0


class XpMultiplierLookup(NamedTuple):
    """Результат запроса множителя книги опыта.

    `multiplier` всегда пригоден для умножения (fail-open: 1.0 при любой беде —
    опыт терять нельзя). `ok` отличает «книги нет» от «спросить не получилось»:
    без этого флага молчаливая деградация неотличима от штатной работы, и
    пятисекундный таймаут спокойно доезжает до прода зелёным (ревью #5, #36).
    """
    multiplier: float
    ok: bool
    reason: Optional[str] = None
    elapsed_ms: int = 0


def _xp_multiplier_url(character_id: int) -> str:
    return f"{settings.INVENTORY_SERVICE_URL}internal/characters/{character_id}/xp-multiplier"


def _parse_xp_multiplier(payload, character_id: int, elapsed_ms: int) -> XpMultiplierLookup:
    """Разбор ответа inventory-service. Никогда не бросает — только 1.0 в худшем случае."""
    try:
        multiplier = float(payload.get("multiplier", 1.0))
    except Exception:
        logger.error(
            "Нечитаемый ответ множителя опыта для персонажа %s (%s мс) — "
            "начисляю без баффа, бонус потерян",
            character_id, elapsed_ms,
        )
        return XpMultiplierLookup(1.0, False, "bad_payload", elapsed_ms)
    # NaN/inf проходят через float() и через сравнение `< 1.0` (NaN ложно во всех
    # сравнениях), а int(xp * nan) уронил бы начисление — опыт важнее бонуса.
    if not math.isfinite(multiplier) or multiplier < 1.0:
        logger.error(
            "Некорректный множитель опыта %s для персонажа %s (%s мс) — использую 1.0",
            multiplier, character_id, elapsed_ms,
        )
        return XpMultiplierLookup(1.0, False, "out_of_range", elapsed_ms)
    return XpMultiplierLookup(multiplier, True, None, elapsed_ms)


def _xp_multiplier_failed(character_id: int, xp_source: str, exc, elapsed_ms: int) -> XpMultiplierLookup:
    """Провал запроса — это ошибка, а не рутина: бонус игрока молча пропал.

    Уровень `error` намеренный: `warning` тонет в шуме, а именно по этой записи
    видно, что книга опыта перестала работать (ревью #5, #36).
    """
    logger.error(
        "Не удалось получить множитель опыта (%s) для персонажа %s за %s мс: %s — "
        "начисляю базовый опыт, бонус книги потерян",
        xp_source, character_id, elapsed_ms, exc,
    )
    return XpMultiplierLookup(1.0, False, "request_failed", elapsed_ms)


def _unknown_xp_source(xp_source: str) -> XpMultiplierLookup:
    logger.warning("Неизвестный источник опыта %s, множитель 1.0", xp_source)
    return XpMultiplierLookup(1.0, False, "unknown_source", 0)


def lookup_character_xp_multiplier(character_id: int, xp_source: str) -> XpMultiplierLookup:
    """Запрос множителя с признаком успеха. **Только для синхронного контекста.**"""
    if xp_source not in CHARACTER_XP_SOURCES:
        return _unknown_xp_source(xp_source)
    started = time.monotonic()
    try:
        response = httpx.get(
            _xp_multiplier_url(character_id),
            params={"buff_type": xp_source},
            headers=_internal_token_headers(),
            timeout=XP_MULTIPLIER_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
    except Exception as exc:
        return _xp_multiplier_failed(
            character_id, xp_source, exc, int((time.monotonic() - started) * 1000),
        )
    return _parse_xp_multiplier(payload, character_id, int((time.monotonic() - started) * 1000))


async def lookup_character_xp_multiplier_async(character_id: int, xp_source: str) -> XpMultiplierLookup:
    """То же самое для `async def` обработчиков — не блокирует event loop."""
    if xp_source not in CHARACTER_XP_SOURCES:
        return _unknown_xp_source(xp_source)
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=XP_MULTIPLIER_TIMEOUT_SECONDS) as client:
            response = await client.get(
                _xp_multiplier_url(character_id),
                params={"buff_type": xp_source},
                headers=_internal_token_headers(),
            )
            response.raise_for_status()
            payload = response.json()
    except Exception as exc:
        return _xp_multiplier_failed(
            character_id, xp_source, exc, int((time.monotonic() - started) * 1000),
        )
    return _parse_xp_multiplier(payload, character_id, int((time.monotonic() - started) * 1000))


def get_character_xp_multiplier(character_id: int, xp_source: str) -> float:
    """Множитель опыта персонажа для одного источника (1.0, если баффа нет).

    **Только для синхронного контекста** — обработчиков, объявленных обычным
    `def` (FastAPI уводит их в threadpool, где блокирующий вызов никому не
    мешает). В `async def` брать `get_character_xp_multiplier_async`: этот
    вариант на 5 секунд останавливает весь event loop (ревью #3, находка 25).

    Fail-open by design: if inventory-service is unreachable, slow or answers
    with an error, the character still gets their XP at the base rate — losing
    XP because a buff lookup failed would be far worse than losing the bonus.
    Кому важно отличить «книги нет» от «спросить не вышло» —
    `lookup_character_xp_multiplier`, у неё есть флаг `ok`.
    """
    return lookup_character_xp_multiplier(character_id, xp_source).multiplier


async def get_character_xp_multiplier_async(character_id: int, xp_source: str) -> float:
    """То же самое для `async def` обработчиков — не блокирует event loop.

    Поведение (белый список источников, fail-open, зажим NaN/inf и значений
    меньше 1.0) полностью совпадает с синхронным вариантом.
    """
    return (await lookup_character_xp_multiplier_async(character_id, xp_source)).multiplier


def multiply_xp(xp: int, xp_multiplier: Optional[float]) -> int:
    """Опыт с учётом книги. Округление вниз — то же правило, что у опыта профессии."""
    if xp <= 0 or xp_multiplier is None:
        return xp
    return int(xp * xp_multiplier)


def get_character_limit() -> Optional[int]:
    """
    Действующий лимит персонажей на аккаунт или ``None``, если лимита нет.

    Читается из настроек при каждом вызове, чтобы значение можно было
    переопределить переменной окружения (и подменить в тестах).
    """
    try:
        limit = int(getattr(settings, "MAX_CHARACTERS_PER_USER", CHARACTER_LIMIT_DISABLED) or 0)
    except (TypeError, ValueError):
        return None
    return limit if limit > CHARACTER_LIMIT_DISABLED else None

# Допустимые значения пола (совпадают с Enum в models.CharacterRequest.sex)
ALLOWED_SEX_VALUES = ("male", "female", "genderless")

# Границы возраста персонажа
MIN_CHARACTER_AGE = 1
MAX_CHARACTER_AGE = 100000

# Число сегментов игрового года (YEAR_SEGMENTS в locations-service: 4 сезона + 4 перехода)
GAME_YEAR_SEGMENT_COUNT = 8



async def validate_character_request_payload(
    db: Session,
    request: schemas.CharacterRequestBase,
    user_id: int,
    check_character_limit: bool = True,
    exclude_request_id: Optional[int] = None,
) -> None:
    """
    Общая доменная валидация заявки на персонажа (FEAT-154, §3.2).

    Используется и при создании заявки (POST /characters/requests/),
    и при редактировании отклонённой заявки (PUT /characters/requests/{id}).

    ВАЖНО: проверка владельца (403) выполняется в эндпоинте ДО вызова этой
    функции — порядок проверок нагруженный (ownership 403 -> Pydantic 422 -> домен 400).

    :param db: сессия БД
    :param request: тело заявки (схема CharacterRequestBase или её наследник)
    :param user_id: id пользователя-владельца заявки (уже проверенный)
    :param check_character_limit: проверять ли лимит персонажей (правило 31, D13)
    :param exclude_request_id: id заявки, которую не учитывать в лимите
                              (сценарий редактирования собственной заявки)
    :raises HTTPException: 400 с русским сообщением при нарушении любого правила
    """
    # --- Имя -----------------------------------------------------------------
    name = (request.name or "").strip()
    if not name or len(name) > schemas.MAX_CHARACTER_NAME_LENGTH:
        raise HTTPException(status_code=400, detail="Имя обязательно и не длиннее 20 символов.")
    # Длина больше не ограничивается Pydantic-схемой, поэтому в БД (String(20))
    # должно уйти именно очищенное значение, а не исходное с пробелами по краям.
    request.name = name

    # --- Внешность -----------------------------------------------------------
    if not (request.appearance or "").strip():
        raise HTTPException(status_code=400, detail="Опишите внешность персонажа.")

    # --- Раса ----------------------------------------------------------------
    race = db.query(models.Race).filter(models.Race.id_race == request.id_race).first()
    if not race:
        raise HTTPException(status_code=400, detail="Указанная раса не найдена.")

    # --- Подраса и её принадлежность расе (правило 34) ------------------------
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == request.id_subrace).first()
    if not subrace or subrace.id_race != request.id_race:
        raise HTTPException(status_code=400, detail="Подраса не принадлежит выбранной расе.")

    # --- Класс ---------------------------------------------------------------
    character_class = db.query(models.Class).filter(models.Class.id_class == request.id_class).first()
    if not character_class:
        raise HTTPException(status_code=400, detail="Указанный класс не найден.")

    # --- Возраст -------------------------------------------------------------
    if request.age is not None and not (MIN_CHARACTER_AGE <= request.age <= MAX_CHARACTER_AGE):
        raise HTTPException(status_code=400, detail="Возраст указан некорректно.")

    # --- Пол -----------------------------------------------------------------
    if request.sex is not None and request.sex not in ALLOWED_SEX_VALUES:
        raise HTTPException(status_code=400, detail="Некорректное значение пола.")

    # --- Происхождение -------------------------------------------------------
    # Существование origin_id намеренно НЕ проверяется межсервисно (§3.2):
    # реестр происхождений живёт в locations-service, а решение принимает модератор.
    if request.origin_id is not None and request.origin_id <= 0:
        raise HTTPException(status_code=400, detail="Указано некорректное происхождение.")

    # --- Сегмент игрового года ------------------------------------------------
    if request.skitaltsy_since_segment is not None and not (
        0 <= request.skitaltsy_since_segment < GAME_YEAR_SEGMENT_COUNT
    ):
        raise HTTPException(status_code=400, detail="Некорректный сезон.")

    # --- Стартовая локация (мягкая межсервисная проверка) ---------------------
    if request.start_location_id is not None:
        probe = await locations_client.probe_starting_point(request.start_location_id)
        if probe is False:
            raise HTTPException(status_code=400, detail="Выбранная точка не входит в список стартовых.")
        # probe is None -> locations-service недоступен, проверка пропускается (graceful)

    # --- Стаж «в Скитальцах с» (правило 23, §3.5) -----------------------------
    if request.skitaltsy_since_year is not None:
        # Год НИКОГДА не хардкодится — читается из locations-service в рантайме.
        current_year = await locations_client.get_current_game_year()
        if current_year is not None:
            if request.skitaltsy_since_year > current_year:
                raise HTTPException(
                    status_code=400,
                    detail="Нельзя вступить в Скитальцы позже текущей игровой даты.",
                )
            if request.age is not None and (current_year - request.skitaltsy_since_year) > request.age:
                raise HTTPException(
                    status_code=400,
                    detail="Указанный стаж больше возраста персонажа.",
                )

    # --- Лимит персонажей (правило 31, D13) -----------------------------------
    if check_character_limit:
        _assert_character_limit_not_reached(db, user_id, exclude_request_id=exclude_request_id)


def _assert_character_limit_not_reached(db: Session, user_id: int,
                                        exclude_request_id: Optional[int] = None) -> None:
    """
    Проверка лимита персонажей при подаче заявки (правило 31, D13).

    Считаются активные персонажи пользователя (таблица user-service ``users_character``)
    и его собственные заявки на создание в статусе ``pending``.
    Счёт по ``users_character`` graceful — как в POST /requests/claim: если таблица
    недоступна, ошибка логируется и лимит по ней не применяется.
    """
    limit = get_character_limit()
    if limit is None:
        return

    pending_query = db.query(models.CharacterRequest).filter(
        models.CharacterRequest.user_id == user_id,
        models.CharacterRequest.request_type == 'creation',
        models.CharacterRequest.status == 'pending',
    )
    if exclude_request_id is not None:
        pending_query = pending_query.filter(models.CharacterRequest.id != exclude_request_id)
    pending_count = pending_query.count()

    char_count = 0
    try:
        char_count = db.execute(
            sa_text("SELECT COUNT(*) FROM users_character WHERE user_id = :uid"),
            {"uid": user_id},
        ).scalar() or 0
    except Exception as e:
        logger.warning(f"Не удалось проверить количество персонажей пользователя {user_id}: {e}")

    if char_count + pending_count >= limit:
        raise HTTPException(
            status_code=400,
            detail=f"Достигнут лимит персонажей (максимум {limit}).",
        )


# Функция для создания заявки на персонажа
def create_character_request(db: Session, request: schemas.CharacterRequestCreate, user_id: int):
    """
    Создание заявки на создание персонажа.
    """
    # Создаем экземпляр CharacterRequest, явно передавая user_id
    db_request = models.CharacterRequest(
        user_id=user_id,
        name=request.name,
        id_subrace=request.id_subrace,
        id_race=request.id_race,
        background=request.background,
        age=request.age,
        weight=request.weight,
        height=request.height,
        avatar=request.avatar,
        biography=request.biography,
        personality=request.personality,
        id_class=request.id_class,
        sex=request.sex,
        appearance=request.appearance,
        origin_id=request.origin_id,
        start_location_id=request.start_location_id,
        skitaltsy_since_year=request.skitaltsy_since_year,
        skitaltsy_since_segment=request.skitaltsy_since_segment,
    )
    db.add(db_request)
    db.commit()
    db.refresh(db_request)
    return db_request


## Функция для создания предварительного персонажа (с указанием user_id)
def resolve_character_avatar(db: Session, character_request: models.CharacterRequest) -> str:
    """
    Аватар персонажа при одобрении заявки (FEAT-154, решение D5).

    `characters.avatar` — NOT NULL, а в заявке аватар опционален (загрузка могла
    не состояться и это не должно блокировать подачу). Цепочка:
    аватар заявки -> изображение подрасы (`subraces.image`) -> пустая строка.
    """
    avatar = getattr(character_request, "avatar", None)
    if avatar:
        return avatar

    try:
        subrace = (
            db.query(models.Subrace)
            .filter(models.Subrace.id_subrace == character_request.id_subrace)
            .first()
        )
        if subrace and subrace.image:
            logger.info(
                f"Аватар не задан в заявке {character_request.id}, "
                f"используется изображение подрасы {character_request.id_subrace}"
            )
            return subrace.image
    except SQLAlchemyError as e:
        logger.warning(f"Не удалось прочитать изображение подрасы для запасного аватара: {e}")

    logger.warning(f"Для заявки {character_request.id} не найден ни аватар, ни изображение подрасы")
    return ""


def create_preliminary_character(db: Session, character_request: models.CharacterRequest,
                                 auto_commit: bool = True, granted_kit: Optional[dict] = None,
                                 starting_attributes: Optional[dict] = None):
    """
    Создает предварительную запись персонажа с указанием user_id из заявки.
    Персонаж создаётся с нулевым балансом: золото стартового набора начисляется
    проводкой `starter_kit` (FEAT-181 C1, `post_starter_kit`) после разрешения
    стартовой локации.
    При auto_commit=False вызывает flush вместо commit (для использования в транзакции).

    FEAT-154: сюда же переносится момент «вступления в Скитальцы» — проставляется
    `registered_at`, из заявки копируются `origin_id` и `skitaltsy_since_*`,
    а `granted_kit` записывается замороженным слепком выданного набора (правило 12d,
    решение D17). Слепок приходит снаружи: резолвер вызывается в хендлере ровно
    один раз, и один и тот же результат идёт и на выдачу, и в паспорт.

    FEAT-155: тем же способом замораживаются и стартовые характеристики
    (`starting_attributes`) — пресет подрасы разрешается в хендлере ровно один
    раз, и один и тот же результат уходит и в character-attributes-service, и в
    паспорт. Разойтись они не могут по построению.
    """
    new_character = models.Character(
        id_attributes=None,
        request_id=character_request.id,
        user_id=character_request.user_id,
        name=character_request.name,
        id_subrace=character_request.id_subrace,
        id_race=character_request.id_race,
        background=character_request.background,
        age=character_request.age,
        weight=character_request.weight,
        height=character_request.height,
        avatar=resolve_character_avatar(db, character_request),
        biography=character_request.biography,
        personality=character_request.personality,
        id_class=character_request.id_class,
        sex=character_request.sex,
        appearance=character_request.appearance,
        currency_balance=0,
        # FEAT-154: паспортные поля «Регистрации Скитальца»
        origin_id=getattr(character_request, "origin_id", None),
        skitaltsy_since_year=getattr(character_request, "skitaltsy_since_year", None),
        skitaltsy_since_segment=getattr(character_request, "skitaltsy_since_segment", None),
        registered_at=datetime.utcnow(),
        granted_kit=granted_kit,
        starting_attributes=starting_attributes,
    )
    db.add(new_character)
    if auto_commit:
        db.commit()
    else:
        db.flush()
    db.refresh(new_character)
    return new_character


# Сентинел: отличает "аргумент не передан" от явного None (сброс причины)
_UNSET = object()


# Обновление статуса заявки
def update_character_request_status(db: Session, request_id: int, status: str, auto_commit: bool = True,
                                    rejection_reason=_UNSET):
    """
    Обновляет статус заявки на персонажа.
    При auto_commit=False вызывает flush вместо commit (для использования в транзакции).
    rejection_reason: если аргумент передан — записывается в заявку
    (в том числе None, чтобы сбросить причину). Если не передан — поле не трогаем.
    """
    db_request = db.query(models.CharacterRequest).filter(models.CharacterRequest.id == request_id).first()
    if db_request:
        db_request.status = status
        if rejection_reason is not _UNSET:
            db_request.rejection_reason = rejection_reason
        if auto_commit:
            db.commit()
        else:
            db.flush()
        db.refresh(db_request)
        return db_request
    return None


# ===== FEAT-154: заявки игрока и публичный паспорт персонажа =====

# Поля заявки, которые игрок может изменить при переотправке (правило 30).
# user_id, status, request_type, character_id и created_at сюда намеренно не входят.
EDITABLE_REQUEST_FIELDS = (
    "name",
    "id_race",
    "id_subrace",
    "id_class",
    "biography",
    "personality",
    "appearance",
    "background",
    "sex",
    "age",
    "weight",
    "height",
    "avatar",
    "origin_id",
    "start_location_id",
    "skitaltsy_since_year",
    "skitaltsy_since_segment",
)


def _reference_names(db: Session, race_id, subrace_id, class_id):
    """Разворачивает id расы/подрасы/класса в имена (и подрасу целиком)."""
    race = db.query(models.Race).filter(models.Race.id_race == race_id).first() if race_id else None
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == subrace_id).first() if subrace_id else None
    character_class = db.query(models.Class).filter(models.Class.id_class == class_id).first() if class_id else None
    return race, subrace, character_class


def serialize_user_request(db: Session, db_request: models.CharacterRequest) -> dict:
    """
    Заявка в виде, ожидаемом схемой CharacterRequestMy (§3.1).
    Имена расы/подрасы/класса разворачиваются здесь, чтобы клиент не делал N+1.
    """
    race, subrace, character_class = _reference_names(
        db, db_request.id_race, db_request.id_subrace, db_request.id_class
    )
    return {
        "id": db_request.id,
        "status": db_request.status,
        "request_type": db_request.request_type,
        "created_at": db_request.created_at,
        "rejection_reason": db_request.rejection_reason,
        "name": db_request.name,
        "id_race": db_request.id_race,
        "id_subrace": db_request.id_subrace,
        "id_class": db_request.id_class,
        "race_name": race.name if race else None,
        "subrace_name": subrace.name if subrace else None,
        "class_name": character_class.name if character_class else None,
        "avatar": db_request.avatar,
        "origin_id": db_request.origin_id,
        "start_location_id": db_request.start_location_id,
        "biography": db_request.biography,
        "personality": db_request.personality,
        "appearance": db_request.appearance,
        "background": db_request.background,
        "sex": db_request.sex,
        "age": db_request.age,
        "weight": db_request.weight,
        "height": db_request.height,
        "skitaltsy_since_year": db_request.skitaltsy_since_year,
        "skitaltsy_since_segment": db_request.skitaltsy_since_segment,
        "character_id": db_request.character_id,
    }


def get_user_requests(db: Session, user_id: int) -> list:
    """Все заявки пользователя, новые сверху. Выборка всегда ограничена своим user_id."""
    requests = (
        db.query(models.CharacterRequest)
        .filter(models.CharacterRequest.user_id == user_id)
        .order_by(models.CharacterRequest.id.desc())
        .all()
    )
    return [serialize_user_request(db, r) for r in requests]


def resubmit_character_request(db: Session, db_request: models.CharacterRequest,
                               payload: schemas.CharacterRequestBase) -> models.CharacterRequest:
    """
    Обновляет отклонённую заявку и возвращает её в статус 'pending' (правило 30).

    Причина отказа сбрасывается явным None — иначе игрок увидел бы у новой
    заявки причину отклонения предыдущей версии.
    """
    for field in EDITABLE_REQUEST_FIELDS:
        setattr(db_request, field, getattr(payload, field))
    db_request.status = "pending"
    db_request.rejection_reason = None
    db.commit()
    db.refresh(db_request)
    return db_request


# Одиннадцать базовых характеристик (FEAT-201: + скрытность), из которых состоит пресет подрасы и которые
# печатает паспорт (правило 27). Всё остальное, что хранит
# character-attributes-service (текущие/максимальные пулы, резисты, вложенные
# игроком очки), к записи о вступлении отношения не имеет.
PASSPORT_STAT_KEYS = (
    "strength", "agility", "intelligence", "endurance", "health",
    "mana", "energy", "stamina", "charisma", "luck", "stealth",
)


def normalize_starting_attributes(raw) -> Optional[dict]:
    """
    Приводит пресет/слепок к одиннадцати целым ключам паспорта (старые слепки без
    скрытности просто не содержат этого ключа).

    Всё, что не число, отбрасывается; пустой результат — это None, и тогда блок
    «Оценка при вступлении» просто не рисуется. Никаких выдуманных значений.
    """
    if not isinstance(raw, dict):
        return None
    result = {}
    for key in PASSPORT_STAT_KEYS:
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        result[key] = int(value)
    return result or None


def resolve_passport_starting_attributes(db: Session, character: models.Character):
    """
    Стартовые характеристики для паспорта: слепок, а если его нет — реконструкция.

    Возвращает `(attributes, is_snapshot)`.

    * Слепок есть -> он и возвращается, `is_snapshot=True`.
    * Слепка нет (персонаж создан до FEAT-155) -> берём `stat_preset` его
      подрасы: он известен, и по смыслу это ровно то, с чем персонаж вступал.
      `is_snapshot=False` — паспорт помечает это как реконструкцию (D18).
    * Ни слепка, ни пресета -> `(None, False)`, блок не рисуется.

    **Текущие характеристики персонажа не читаются ни при каком раскладе** —
    character-attributes-service здесь принципиально не опрашивается: паспорт
    это запись о вступлении, а не текущее состояние, и чужой актуальный билд
    не должен утекать через публичный эндпоинт.
    """
    snapshot = normalize_starting_attributes(getattr(character, "starting_attributes", None))
    if snapshot:
        return snapshot, True

    subrace = (
        db.query(models.Subrace)
        .filter(models.Subrace.id_subrace == character.id_subrace)
        .first()
    )
    return normalize_starting_attributes(subrace.stat_preset if subrace else None), False


def get_character_public(db: Session, character_id: int) -> Optional[dict]:
    """
    Публичный паспорт персонажа (§3.1, правило 12d / D18).

    granted_kit возвращается дословно, если слепок есть (granted_kit_is_snapshot=True).
    Если колонка NULL — персонаж создан до FEAT-154, и паспорт честно реконструирует
    набор живым resolve_starter_kit с флагом granted_kit_is_snapshot=False.

    starting_attributes устроены так же (FEAT-155): слепок, а при его отсутствии —
    пресет подрасы с флагом starting_attributes_is_snapshot=False. Текущие статы
    персонажа эндпоинт не отдаёт вовсе.
    """
    character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if not character:
        return None

    race, subrace, character_class = _reference_names(
        db, character.id_race, character.id_subrace, character.id_class
    )

    granted_kit = character.granted_kit
    granted_kit_is_snapshot = granted_kit is not None
    if not granted_kit_is_snapshot:
        granted_kit = resolve_starter_kit(db, character.id_class, character.origin_id)

    starting_attributes, starting_attributes_is_snapshot = (
        resolve_passport_starting_attributes(db, character)
    )

    return {
        "id": character.id,
        "name": character.name,
        "avatar": character.avatar,
        "level": character.level,
        "id_race": character.id_race,
        "id_subrace": character.id_subrace,
        "id_class": character.id_class,
        "race_name": race.name if race else None,
        "subrace_name": subrace.name if subrace else None,
        "class_name": character_class.name if character_class else None,
        "subrace_image": subrace.image if subrace else None,
        "subrace_distinctive_features": subrace.distinctive_features if subrace else None,
        "sex": character.sex,
        "age": character.age,
        "weight": character.weight,
        "height": character.height,
        "appearance": character.appearance,
        "biography": character.biography,
        "personality": character.personality,
        "background": character.background,
        "origin_id": character.origin_id,
        "registered_at": character.registered_at,
        "skitaltsy_since_year": character.skitaltsy_since_year,
        "skitaltsy_since_segment": character.skitaltsy_since_segment,
        # FEAT-212 3.6: a caravan escort shows the frozen hire location
        "current_location_id": caravan_escort_public.public_location_id(db, character),
        "is_npc": bool(character.is_npc),
        "user_id": character.user_id,
        "username": None,  # заполняется в эндпоинте: имя живёт в user-service
        # Замороженные стартовые характеристики (FEAT-155). Это НЕ текущие статы:
        # паспорт их не показывает и эндпоинт их не запрашивает.
        "starting_attributes": starting_attributes,
        "starting_attributes_is_snapshot": starting_attributes_is_snapshot,
        "granted_kit": granted_kit,
        "granted_kit_is_snapshot": granted_kit_is_snapshot,
    }


# Функция для обновления персонажа после получения зависимостей
def update_character_with_dependencies(db: Session, character_id: int,
                                       skills_id: int, attributes_id: int, auto_commit: bool = True):
    """
    Обновляет поля персонажа с полученными навыками и атрибутами.
    При auto_commit=False вызывает flush вместо commit (для использования в транзакции).
    """
    db_character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if db_character:
        db_character.id_attributes = attributes_id
        if auto_commit:
            db.commit()
        else:
            db.flush()
        db.refresh(db_character)
        return db_character
    return None


# Функция для изменения статуса заявки на "approved"
def approve_character_request(db: Session, request_id: int):
    """
    Обновляет статус заявки на 'approved'.
    """
    db_request = db.query(models.CharacterRequest).filter(models.CharacterRequest.id == request_id).first()
    if db_request:
        db_request.status = 'approved'
        db.commit()
        db.refresh(db_request)
        return db_request
    return None


# Функция для изменения статуса заявки на "rejected"
def reject_character_request(db: Session, request_id: int):
    """
    Обновляет статус заявки на 'rejected'.
    """
    db_request = db.query(models.CharacterRequest).filter(models.CharacterRequest.id == request_id).first()
    if db_request:
        db_request.status = 'rejected'
        db.commit()
        db.refresh(db_request)
        return db_request
    return None


# Функция для удаления заявки после одобрения
def delete_character_request(db: Session, request_id: int):
    """
    Удаляет заявку на персонажа после её одобрения.
    """
    db_request = db.query(models.CharacterRequest).filter(models.CharacterRequest.id == request_id).first()
    if db_request:
        db.delete(db_request)
        db.commit()
        return True
    return False


# Функция для удаления персонажа
def delete_character(db: Session, character_id: int):
    """
    Удаление персонажа из базы данных по его ID.
    """
    db_character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if db_character:
        post_character_deletion(db, db_character)  # FEAT-181 C8
        db.delete(db_character)
        db.commit()
        return True
    return False


# Получение всех рас и подрас
def get_all_races_and_subraces(db: Session):
    races = db.query(models.Race).all()
    subraces = db.query(models.Subrace).all()

    # Создаем словарь, где ключ - это ID расы, а значение - это подрасы, относящиеся к этой расе
    races_data = {}

    for race in races:
        races_data[race.id_race] = {
            "id_race": race.id_race,
            "name": race.name,
            "description": race.description,
            "image": race.image,
            "subraces": []
        }

    for subrace in subraces:
        races_data[subrace.id_race]["subraces"].append({
            "id_subrace": subrace.id_subrace,
            "name": subrace.name,
            "description": subrace.description,
            "stat_preset": subrace.stat_preset,
            "image": subrace.image,
        })

    return races_data


async def send_equipment_slots_request(character_id: int):
    """
    Отправляет запрос на создание слотов экипировки для персонажа.

    :param character_id: ID персонажа
    :return: Ответ от микросервиса экипировки
    """
    equipment_slots_data = [
        {"character_id": character_id, "slot_type": "head", "item_id": None},
        {"character_id": character_id, "slot_type": "chest", "item_id": None},
        {"character_id": character_id, "slot_type": "legs", "item_id": None},
        {"character_id": character_id, "slot_type": "feet", "item_id": None},
        {"character_id": character_id, "slot_type": "weapon", "item_id": None},
        {"character_id": character_id, "slot_type": "accessory", "item_id": None},
    ]

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                f"{settings.EQUIPMENT_SERVICE_URL}/slots",
                json={"character_id": character_id, "equipment_slots": equipment_slots_data}
            )
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Ошибка при запросе слотов экипировки: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на слоты экипировки: {e}")
        return None


'''
# Получение заявок, которые находятся на модерации
def get_moderation_requests(db: Session):
    """
    Получает все заявки, которые находятся на модерации.
    """
    try:
        moderation_requests = db.query(models.CharacterRequest).filter(models.CharacterRequest.status.in_  (['pending','rejected','approved'])).all()
        return moderation_requests
    except Exception as e:
        print(f"Ошибка: {e}")
        return []
'''

def get_moderation_requests(db: Session):
    """
    Получает все заявки, которые находятся на модерации, с названиями класса, расы и подрасы.
    Результат: словарь, где ключом является id заявки, а значением словарь с остальными данными заявки.
    """
    try:
        # Выполняем запрос с соединениями таблиц для получения всех данных за один запрос
        moderation_requests = (
            db.query(
                CharacterRequest.id,
                CharacterRequest.user_id,
                CharacterRequest.name,
                CharacterRequest.biography,
                CharacterRequest.appearance,
                CharacterRequest.personality,
                CharacterRequest.background,
                CharacterRequest.age,
                CharacterRequest.weight,
                CharacterRequest.height,
                CharacterRequest.sex,
                CharacterRequest.status,
                CharacterRequest.created_at,
                CharacterRequest.id_class,
                Class.name.label('class_name'),
                CharacterRequest.id_race,
                Race.name.label('race_name'),
                CharacterRequest.id_subrace,
                Subrace.name.label('subrace_name'),
                CharacterRequest.avatar,  # добавляем поле avatar
                CharacterRequest.request_type,
                CharacterRequest.character_id,
                # FEAT-154 (N25): паспорт модератора печатает происхождение,
                # первое назначение, стаж в Скитальцах и причину отказа.
                CharacterRequest.origin_id,
                CharacterRequest.start_location_id,
                CharacterRequest.skitaltsy_since_year,
                CharacterRequest.skitaltsy_since_segment,
                CharacterRequest.rejection_reason,
            )
            .join(Race, CharacterRequest.id_race == Race.id_race, isouter=True)
            .join(Subrace, CharacterRequest.id_subrace == Subrace.id_subrace, isouter=True)
            .join(Class, CharacterRequest.id_class == Class.id_class, isouter=True)
            .filter(CharacterRequest.status.in_(['pending', 'rejected', 'approved']))
            .all()
        )

        # Собираем результаты
        results = {}
        for (
            request_id,
            user_id,
            name,
            biography,
            appearance,
            personality,
            background,
            age,
            weight,
            height,
            sex,
            status,
            created_at,
            id_class,
            class_name,
            id_race,
            race_name,
            id_subrace,
            subrace_name,
            avatar,  # поле avatar
            request_type,
            character_id,
            origin_id,
            start_location_id,
            skitaltsy_since_year,
            skitaltsy_since_segment,
            rejection_reason,
        ) in moderation_requests:
            created_at_str = created_at.strftime('%Y-%m-%dT%H:%M:%S') if created_at else None

            # Добавляем в словарь с ключом request_id
            results[request_id] = {
                "request_id": request_id,
                "user_id": user_id,
                "name": name,
                "biography": biography,
                "appearance": appearance,
                "personality": personality,
                "background": background,
                "age": age,
                "weight": weight,
                "height": height,
                "sex": sex,
                "id_class": id_class,
                "class_name": class_name if class_name else "Unknown",
                "id_race": id_race,
                "race_name": race_name if race_name else "Unknown",
                "id_subrace": id_subrace,
                "subrace_name": subrace_name if subrace_name else "Unknown",
                "status": status,
                "created_at": created_at_str,
                "avatar": avatar if avatar else "",  # возвращаем пустую строку, если avatar нет
                "request_type": request_type if request_type else "creation",
                "character_id": character_id,
                # FEAT-154 (N25) — аддитивные ключи, существующие не тронуты.
                "origin_id": origin_id,
                "start_location_id": start_location_id,
                "skitaltsy_since_year": skitaltsy_since_year,
                "skitaltsy_since_segment": skitaltsy_since_segment,
                "rejection_reason": rejection_reason,
            }

        # Возвращаем результат как словарь с ключом id заявки
        return results

    except SQLAlchemyError as e:
        logger.error(f"Ошибка при получении заявок на модерацию: {e}")
        raise


def count_pending_moderation_requests(db: Session) -> int:
    """FEAT-232: how many character requests (creation and claims) await moderation — the admin tile counter.

    A single COUNT instead of loading every request with its joins, as the admin page used to do.
    """
    from sqlalchemy import func as sa_func

    return int(
        db.query(sa_func.count(CharacterRequest.id))
        .filter(CharacterRequest.status == "pending")
        .scalar()
        or 0
    )


# Функция для создания титула
def create_title(db: Session, name: str, description: str = None):
    """
    Создание нового титула.
    """
    new_title = models.Title(name=name, description=description)
    db.add(new_title)
    db.commit()
    db.refresh(new_title)
    return new_title

# Функция для присвоения титула персонажу
def assign_title_to_character(db: Session, character_id: int, title_id: int):
    """
    Присваивает титул персонажу.
    """
    db_character = db.query(models.Character).filter(models.Character.id == character_id).first()
    db_title = db.query(models.Title).filter(models.Title.id_title == title_id).first()

    if db_character and db_title:
        # Создаем запись в промежуточной таблице CharacterTitle
        new_assignment = models.CharacterTitle(character_id=character_id, title_id=title_id)
        db.add(new_assignment)
        db.commit()
        db.refresh(new_assignment)

        # Log title grant
        try:
            create_character_log(
                db=db,
                character_id=character_id,
                event_type="title_granted",
                description=f"Получен титул: {db_title.name}",
                metadata={"title_id": title_id, "title_name": db_title.name},
            )
        except Exception as e:
            logger.warning(f"Failed to log title assignment for character {character_id}: {e}")

        return new_assignment
    return None


# Функция для выбора текущего титула персонажем
def set_current_title(db: Session, character_id: int, title_id: int):
    """
    Выбирает титул как текущий для персонажа.
    """
    db_character = db.query(models.Character).filter(models.Character.id == character_id).first()
    if db_character:
        db_character.current_title_id = title_id
        db.commit()
        db.refresh(db_character)
        return db_character
    return None


# Функция для получения всех титулов
def get_all_titles(db: Session):
    """
    Возвращает список всех титулов.
    """
    return db.query(models.Title).all()

# Функция для получения всех титулов персонажа
def get_titles_for_character(db: Session, character_id: int):
    """
    Получает все титулы для конкретного персонажа.
    """
    titles = (
        db.query(models.Title)
        .join(models.CharacterTitle, models.Title.id_title == models.CharacterTitle.title_id)
        .filter(models.CharacterTitle.character_id == character_id)
        .all()
    )
    return titles

def generate_attributes_for_subrace(db: Session, subrace_id: int) -> dict:
    """
    Генерирует атрибуты для персонажа на основе его подрасы.
    Читает stat_preset из таблицы subraces в БД.

    :param db: SQLAlchemy Session
    :param subrace_id: ID подрасы
    :return: Словарь с атрибутами
    """
    subrace = db.query(models.Subrace).filter(models.Subrace.id_subrace == subrace_id).first()
    if subrace and subrace.stat_preset:
        return dict(subrace.stat_preset)

    # Дефолтные значения, если пресет не найден
    logger.warning(f"Пресет статов для подрасы {subrace_id} не найден, используются значения по умолчанию")
    return {
        "strength": 10,
        "agility": 10,
        "intelligence": 10,
        "endurance": 10,
        "health": 10,
        "energy": 10,
        "mana": 10,
        "stamina": 10,
        "charisma": 10,
        "luck": 10,
        "stealth": 0,
    }


async def send_inventory_request(character_id: int, items: list):
    """
    Отправляет запрос на создание инвентаря в микросервис инвентаря.

    :param character_id: ID персонажа
    :param items: Список предметов для добавления в инвентарь
    :return: Ответ от микросервиса инвентаря
    """
    inventory_data = {
        "character_id": character_id,
        "items": items  # Формат: [{'item_id': int, 'quantity': int}, ...]
    }

    logger.info(f"Отправка запроса на создание инвентаря для персонажа {character_id} с данными: {inventory_data}")

    try:
        async with httpx.AsyncClient() as client:
            # FEAT-167 #18: POST /inventory/ is internal-only — send the token.
            response = await client.post(
                f"{settings.INVENTORY_SERVICE_URL}",
                json=inventory_data,
                headers=_internal_token_headers(),
            )
            logger.info(f"Ответ от inventory-service: статус {response.status_code}, тело {response.text}")
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Ошибка при создании инвентаря: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на инвентарь: {e}")
        return None


async def send_skills_request(character_id: int):
    """
    Отправляет запрос на создание навыков в микросервис навыков.

    :param character_id: ID персонажа
    :return: Ответ от микросервиса навыков
    """
    try:
        async with httpx.AsyncClient() as client:
            logger.info(f"Отправка запроса на создание навыков для персонажа {character_id}")
            # FEAT-169 #17: legacy POST /skills/ теперь закрыт internal-токеном.
            response = await client.post(
                f"{settings.SKILLS_SERVICE_URL}",
                json={"character_id": character_id},
                headers=_internal_token_headers(),
            )

            logger.info(f"Статус-код ответа от сервиса навыков: {response.status_code}")
            logger.info(f"Тело ответа от сервиса навыков: {response.text}")

            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Ошибка при создании навыков: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на навыки: {e}")
        return None


async def send_attributes_request(character_id: int, attributes: dict):
    """
    Отправляет запрос на создание атрибутов в микросервис атрибутов.

    :param character_id: ID персонажа
    :param attributes: Словарь с атрибутами персонажа
    :return: Ответ от микросервиса атрибутов
    """
    try:
        # Добавляем character_id в данные запроса
        attributes["character_id"] = character_id
        async with httpx.AsyncClient() as client:
            logger.info(f"Отправка запроса на создание атрибутов для персонажа {character_id} с данными: {attributes}")

            # FEAT-167 #17: POST /attributes/ is internal-only — send the token.
            response = await client.post(
                f"{settings.ATTRIBUTES_SERVICE_URL}",
                json=attributes,
                headers=_internal_token_headers(),
            )

            logger.info(f"Статус-код ответа от сервиса атрибутов: {response.status_code}")
            logger.info(f"Тело ответа: {response.text}")

            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Ошибка при создании атрибутов: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на атрибуты: {e}")
        return None


async def send_attributes_update_request(character_id: int, attributes: dict, token: str):
    """
    Отправляет PUT-запрос на обновление атрибутов персонажа в микросервис атрибутов.

    :param character_id: ID персонажа
    :param attributes: Словарь с атрибутами для обновления
    :param token: JWT-токен для авторизации
    :return: Ответ от микросервиса атрибутов или None при ошибке
    """
    try:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            logger.info(f"Отправка PUT-запроса на обновление атрибутов для персонажа {character_id}")
            response = await client.put(
                f"{settings.ATTRIBUTES_SERVICE_URL}admin/{character_id}",
                json=attributes,
                headers=headers,
            )
            if response.status_code == 200:
                logger.info(f"Атрибуты персонажа {character_id} успешно обновлены")
                return response.json()
            else:
                logger.error(f"Ошибка при обновлении атрибутов: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке PUT-запроса на атрибуты: {e}")
        return None


async def send_recalculate_request(character_id: int, token: str):
    """
    Отправляет POST-запрос на пересчёт производных статов персонажа.

    :param character_id: ID персонажа
    :param token: JWT-токен для авторизации
    :return: Ответ от микросервиса атрибутов или None при ошибке
    """
    try:
        headers = {"Authorization": f"Bearer {token}"}
        async with httpx.AsyncClient(timeout=10.0) as client:
            logger.info(f"Отправка запроса на пересчёт атрибутов для персонажа {character_id}")
            response = await client.post(
                f"{settings.ATTRIBUTES_SERVICE_URL}{character_id}/recalculate",
                headers=headers,
            )
            if response.status_code == 200:
                logger.info(f"Атрибуты персонажа {character_id} успешно пересчитаны")
                return response.json()
            else:
                logger.error(f"Ошибка при пересчёте атрибутов: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на пересчёт атрибутов: {e}")
        return None


async def assign_character_to_user(user_id: int, character_id: int, token: str = None):
    """
    Отправляет запрос в микросервис пользователей для присвоения персонажа пользователю.
    """
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        async with httpx.AsyncClient() as client:
            # Шаг 1: Создание записи в user_characters
            logger.info(f"Отправляем запрос на создание связи между пользователем {user_id} и персонажем {character_id}")
            create_relation_response = await client.post(
                f"{settings.USER_SERVICE_URL}/users/user_characters/",
                json={"user_id": user_id, "character_id": character_id}
            )

            if create_relation_response.status_code not in [200, 201]:
                logger.error(f"Ошибка при создании записи в user_characters: {create_relation_response.status_code}")
                logger.error(f"Ответ от сервера: {create_relation_response.text}")
                return False

            logger.info(f"Запись в user_characters успешно создана для пользователя {user_id} и персонажа {character_id}")

            # Шаг 2: Обновление поля current_character у пользователя
            logger.info(f"Отправляем запрос на обновление current_character для пользователя {user_id} с персонажем {character_id}")
            update_user_response = await client.put(
                f"{settings.USER_SERVICE_URL}/users/{user_id}/update_character",
                json={"current_character": character_id},
                headers=headers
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


# FEAT-196: timeout of the "level/class changed" notification to attributes.
LEVEL_SYNC_TIMEOUT_SECONDS = 5.0


def notify_level_changed(character_id: int) -> bool:
    """FEAT-196: tell character-attributes-service that the level and/or class
    of a character may have changed; it re-reads them from `characters` and
    sets the resource maximums (per-level growth by class).

    Call only AFTER the change is committed. Non-fatal: any error is logged
    and swallowed (the next sync, /recalculate or recalculate_all repairs it,
    every one of them is absolute).

    check_and_update_level is also reached from ASYNC handlers (full_profile,
    titles) on the event-loop thread. A blocking post there would freeze the
    whole (single-worker) service for the round trip — and attributes may call
    back /characters/internal/{id}/full_profile while settling an expired
    satiety, which then cannot be served until the 5 s timeout. So on the loop
    thread the post goes to a daemon thread (fire-and-forget, returns True =
    scheduled); from worker threads / sync code it stays synchronous.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _post_sync_level(character_id)
    threading.Thread(
        target=_post_sync_level, args=(character_id,),
        name=f"sync-level-{character_id}", daemon=True,
    ).start()
    return True


def _post_sync_level(character_id: int) -> bool:
    """The actual blocking POST of notify_level_changed; never raises."""
    try:
        response = httpx.post(
            f"{settings.ATTRIBUTES_SERVICE_URL}internal/{character_id}/sync-level",
            headers=_internal_token_headers(),
            timeout=LEVEL_SYNC_TIMEOUT_SECONDS,
        )
    except Exception as e:
        logger.warning(f"[sync-level] персонаж {character_id}: attributes-service недоступен: {e}")
        return False
    if response.status_code != 200:
        logger.warning(
            f"[sync-level] персонаж {character_id}: attributes-service ответил {response.status_code}"
        )
        return False
    return True


def check_and_update_level(db: Session, character_id: int, passive_experience: int):
    """
    Проверяет и обновляет уровень персонажа на основе пассивного опыта.
    Повышает уровень и начисляет stat_points до тех пор, пока опыт позволяет.
    """
    character = db.query(Character).filter(Character.id == character_id).first()
    if not character:
        logger.error(f"Персонаж ID {character_id} не найден при проверке уровня.")
        return None

    leveled_up = False

    while True:
        next_level = character.level + 1
        threshold = db.query(LevelThreshold).filter(LevelThreshold.level_number == next_level).first()
        if not threshold:
            logger.info(f"Нет порога для уровня {next_level}. Уровень персонажа останется {character.level}.")
            break

        # `required_experience` is the TOTAL experience for the level (as the profile's bar and the
        # admin level change read it), so the character's total is compared as it is, not spent.
        required_exp = threshold.required_experience
        if passive_experience >= required_exp:
            # Повышаем уровень
            character.level += 1
            character.stat_points += 10
            leveled_up = True
            logger.info(f"Персонаж ID {character_id} повысился до уровня {character.level}. stat_points += 10. Опыт: {passive_experience}")
        else:
            break

    if leveled_up:
        # Обновляем только локальные поля, не пытаясь изменить passive_experience
        # Если passive_experience должен быть обновлён в attributes-service, реализуйте это отдельно
        db.commit()
        db.refresh(character)
        logger.info(f"Персонаж ID {character_id} обновлен после повышения уровня. Новый уровень: {character.level}, stat_points: {character.stat_points}")
        # FEAT-196: resource maximums grow with the level (by class).
        notify_level_changed(character_id)
        # FEAT-205 §3.7: faction ranks with a level condition. Non-fatal: never breaks the caller.
        try:
            import faction_hooks  # late: faction modules import crud lazily
            faction_hooks.after_level_up(db, character_id)
        except Exception:
            db.rollback()
            logger.exception("faction rank re-check after level-up failed for character %s", character_id)

    return character

async def get_character_experience(character_id: int):
    try:
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{settings.ATTRIBUTES_SERVICE_URL}/{character_id}/experience")
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"Ошибка при получении опыта персонажа {character_id}: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на получение опыта персонажа {character_id}: {e}")
        return None

# FEAT-154 (D16): origin_id = 0 — это «набор класса по умолчанию».
# origin_countries.id в locations-service — AUTO_INCREMENT и никогда не равен 0.
DEFAULT_ORIGIN_ID = 0


def get_all_starter_kits(db: Session, include_origins: bool = False):
    """
    Возвращает стартовые наборы.

    По умолчанию — только наборы классов по умолчанию (origin_id = 0), то есть
    ровно тот набор строк, который существовал до FEAT-154 (обратная совместимость).
    include_origins=True возвращает и переопределения под происхождение.
    """
    query = db.query(models.StarterKit)
    if not include_origins:
        query = query.filter(models.StarterKit.origin_id == DEFAULT_ORIGIN_ID)
    return query.all()


def upsert_starter_kit(
    db: Session,
    class_id: int,
    data: schemas.StarterKitUpdate,
    origin_id: int = DEFAULT_ORIGIN_ID,
):
    """
    Создаёт или обновляет стартовый набор для пары (класс, происхождение).

    origin_id по умолчанию 0 — набор класса по умолчанию, поведение до FEAT-154.
    """
    origin_id = origin_id or DEFAULT_ORIGIN_ID
    db_kit = (
        db.query(models.StarterKit)
        .filter(
            models.StarterKit.class_id == class_id,
            models.StarterKit.origin_id == origin_id,
        )
        .first()
    )
    if db_kit:
        db_kit.items = [item.dict() for item in data.items]
        db_kit.skills = [skill.dict() for skill in data.skills]
        db_kit.currency_amount = data.currency_amount
    else:
        db_kit = models.StarterKit(
            class_id=class_id,
            origin_id=origin_id,
            items=[item.dict() for item in data.items],
            skills=[skill.dict() for skill in data.skills],
            currency_amount=data.currency_amount,
        )
        db.add(db_kit)
    db.commit()
    db.refresh(db_kit)
    return db_kit


def delete_starter_kit_override(db: Session, class_id: int, origin_id: int) -> bool:
    """
    Удаляет переопределение набора для пары (класс, происхождение).

    Возвращает True, если строка была удалена, False — если её не было.
    Набор класса по умолчанию (origin_id = 0) через эту функцию не удаляется.
    """
    if not origin_id or origin_id == DEFAULT_ORIGIN_ID:
        return False
    db_kit = (
        db.query(models.StarterKit)
        .filter(
            models.StarterKit.class_id == class_id,
            models.StarterKit.origin_id == origin_id,
        )
        .first()
    )
    if not db_kit:
        return False
    db.delete(db_kit)
    db.commit()
    return True


def resolve_starter_kit(db: Session, class_id: int, origin_id: Optional[int] = None) -> dict:
    """
    Единственная точка разрешения стартового набора (FEAT-154, rules 12a-12c).

    Цепочка:
      1) точная пара (class_id, origin_id) -> resolved_from = "exact"
      2) набор класса по умолчанию (class_id, 0) -> resolved_from = "class_default"
      3) иначе пустой набор -> resolved_from = "none"

    Вызывается из трёх мест и никем не дублируется: превью мастера создания,
    одобрение заявки (ровно один раз — результат идёт и на выдачу, и в слепок
    characters.granted_kit) и паспорт, когда слепка нет (D18).

    Возвращает обычный dict, пригодный и как ответ API, и как JSON-слепок.
    """
    origin_id = int(origin_id or DEFAULT_ORIGIN_ID)

    db_kit = None
    resolved_from = "none"

    if origin_id != DEFAULT_ORIGIN_ID:
        db_kit = (
            db.query(models.StarterKit)
            .filter(
                models.StarterKit.class_id == class_id,
                models.StarterKit.origin_id == origin_id,
            )
            .first()
        )
        if db_kit:
            resolved_from = "exact"

    if db_kit is None:
        db_kit = (
            db.query(models.StarterKit)
            .filter(
                models.StarterKit.class_id == class_id,
                models.StarterKit.origin_id == DEFAULT_ORIGIN_ID,
            )
            .first()
        )
        if db_kit:
            # Точное совпадение с дефолтом — это тоже "exact", а не фолбэк.
            resolved_from = "exact" if origin_id == DEFAULT_ORIGIN_ID else "class_default"

    if db_kit is None:
        return {
            "class_id": class_id,
            "origin_id": origin_id,
            "resolved_from": "none",
            "items": [],
            "skills": [],
            "currency_amount": 0,
        }

    return {
        "class_id": class_id,
        "origin_id": origin_id,
        "resolved_from": resolved_from,
        "items": list(db_kit.items or []),
        "skills": list(db_kit.skills or []),
        "currency_amount": db_kit.currency_amount or 0,
    }


def get_starter_kit_coverage(db: Session) -> dict:
    """
    Матрица заполненности наборов: у каких классов есть набор по умолчанию
    и какие пары (класс, происхождение) переопределены. Чеклист наполнения
    контентом для админки (FEAT-154, §3.10).
    """
    kits = db.query(models.StarterKit).all()
    classes_with_default = {
        kit.class_id for kit in kits if (kit.origin_id or DEFAULT_ORIGIN_ID) == DEFAULT_ORIGIN_ID
    }
    overrides = [
        {"class_id": kit.class_id, "origin_id": kit.origin_id}
        for kit in kits
        if (kit.origin_id or DEFAULT_ORIGIN_ID) != DEFAULT_ORIGIN_ID
    ]
    overrides.sort(key=lambda row: (row["class_id"], row["origin_id"]))

    classes = db.query(models.Class).order_by(models.Class.id_class).all()
    return {
        "classes": [
            {
                "id_class": cls.id_class,
                "name": cls.name,
                "has_default": cls.id_class in classes_with_default,
            }
            for cls in classes
        ],
        "overrides": overrides,
    }


async def send_skills_presets_request(character_id: int, skill_ids: list[int]):
    """
    Массовое назначение нескольких навыков персонажу.
    FEAT-125: ранги удалены — отправляем только skill_id.
    """
    request_body = {
        "character_id": character_id,
        "skills": [{"skill_id": sid} for sid in skill_ids],
    }

    try:
        async with httpx.AsyncClient() as client:
            # FEAT-169 #16: публичный /skills/assign_multiple ушёл под RBAC
            # (админский редактор НПС), сервисный вызов — на internal-двойника.
            response = await client.post(
                f"{settings.SKILLS_SERVICE_URL}internal/assign_multiple",
                json=request_body,
                headers=_internal_token_headers(),
            )
            if response.status_code == 200:
                return response.json()  # Возвращаем ответ от сервиса
            else:
                logger.error(f"Ошибка при массовом назначении навыков: {response.status_code} - {response.text}")
                return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса в сервис навыков: {e}")
        return None


# ============================================================
# Mob Template CRUD
# ============================================================

# Default XP of a mob by level and tier (2026-10-25): a normal mob of level L gives
# MOB_XP_BASE + MOB_XP_PER_LEVEL x L, an elite three times that, a boss ten times.
# Fitted to the first hand-filled templates; only fills templates still at 0.
MOB_XP_BASE = 20
MOB_XP_PER_LEVEL = 6
MOB_XP_TIER_FACTOR = {"normal": 1, "elite": 3, "boss": 10}


def default_mob_xp(level: int, tier: str) -> int:
    tier = getattr(tier, "value", tier)
    return (MOB_XP_BASE + MOB_XP_PER_LEVEL * max(1, level or 1)) * MOB_XP_TIER_FACTOR.get(tier, 1)


def raise_xp_to_level_thresholds(db: Session) -> int:
    """Every player whose experience is below the threshold of the level they hold (a level set
    by hand, or a table made steeper) gets exactly that threshold, so their bar starts at 0 of the
    level instead of far below it. `character_attributes` belongs to attributes-service; it is
    written here directly, as add_rewards already does. Does not commit. Returns how many."""
    from sqlalchemy import text as sa_text
    threshold = (
        "(SELECT lt.required_experience FROM characters c "
        "JOIN level_thresholds lt ON lt.level_number = c.level "
        "WHERE c.id = character_attributes.character_id AND c.is_npc = 0)"
    )
    result = db.execute(sa_text(
        f"UPDATE character_attributes SET passive_experience = {threshold} "
        f"WHERE passive_experience < {threshold}"
    ))
    return result.rowcount or 0


def fill_mob_xp(db: Session, dry_run: bool = False) -> int:
    """Give every template with no XP the default for its level and tier. Returns how many."""
    empty = db.query(MobTemplate).filter((MobTemplate.xp_reward == 0) | (MobTemplate.xp_reward.is_(None))).all()
    if not dry_run:
        for template in empty:
            template.xp_reward = default_mob_xp(template.level, template.tier)
        db.commit()
    return len(empty)


def get_mob_templates(
    db: Session,
    q: str = "",
    tier: str = None,
    page: int = 1,
    page_size: int = 20,
    location_ids: Optional[list] = None,
    ready: Optional[bool] = None,
):
    """Paginated list of mob templates with optional search, tier, spawn-location scope and ready filters.

    FEAT-210: ``location_ids`` (not None) keeps templates with at least one ``location_mob_spawns`` row (enabled or
    not) in those locations; templates without spawns never match.
    """
    query = db.query(MobTemplate)
    if q:
        query = query.filter(MobTemplate.name.ilike(f"%{q}%"))
    if tier:
        query = query.filter(MobTemplate.tier == tier)
    if location_ids is not None:
        spawn_scope = db.query(models.LocationMobSpawn.mob_template_id).filter(
            models.LocationMobSpawn.location_id.in_(location_ids)
        )
        query = query.filter(MobTemplate.id.in_(spawn_scope))
    if ready is not None:
        query = query.filter(MobTemplate.admin_ready == ready)
    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(MobTemplate.id).offset(offset).limit(page_size).all()
    return items, total


def mob_template_spawn_counts(db: Session, template_ids: list) -> dict:
    """FEAT-210: {template_id: number of location_mob_spawns rows (enabled or not)} in one grouped query."""
    from sqlalchemy import func as sa_func
    if not template_ids:
        return {}
    rows = db.query(models.LocationMobSpawn.mob_template_id, sa_func.count(models.LocationMobSpawn.id)).filter(
        models.LocationMobSpawn.mob_template_id.in_(template_ids)
    ).group_by(models.LocationMobSpawn.mob_template_id).all()
    return {int(tid): int(cnt) for tid, cnt in rows}


def get_mob_template_by_id(db: Session, template_id: int):
    """Get a single mob template by ID with relationships loaded."""
    return db.query(MobTemplate).options(
        joinedload(MobTemplate.skills),
        joinedload(MobTemplate.loot_entries),
        joinedload(MobTemplate.spawn_locations),
    ).filter(MobTemplate.id == template_id).first()


def create_mob_template(db: Session, data: schemas.MobTemplateCreate):
    """Create a new mob template."""
    template = MobTemplate(
        name=data.name,
        description=data.description,
        tier=data.tier,
        level=data.level,
        avatar=data.avatar,
        id_race=data.id_race,
        id_subrace=data.id_subrace,
        id_class=data.id_class,
        sex=data.sex,
        base_attributes=data.base_attributes,
        xp_reward=data.xp_reward,
        gold_reward=data.gold_reward,
        respawn_enabled=data.respawn_enabled,
        respawn_seconds=data.respawn_seconds,
        # FEAT-227: not given -> bosses are unique by default
        is_unique=data.is_unique if data.is_unique is not None else data.tier == "boss",
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return template


def sync_spawned_mob_avatars(db: Session, template_id: int, new_avatar: str, old_avatar: str) -> None:
    """Pass a template's new picture on to the mobs already spawned from it (no commit).

    A spawned mob copies the template avatar into its own `characters` row at spawn time, so mobs placed before
    the picture was set keep an empty one. Only rows still empty or still showing the old template picture change.
    """
    db.execute(
        sa_text(
            "UPDATE characters SET avatar = :new_avatar "
            "WHERE id IN (SELECT character_id FROM active_mobs WHERE mob_template_id = :template_id) "
            "AND (avatar IS NULL OR avatar = '' OR avatar = :old_avatar)"
        ),
        {"new_avatar": new_avatar, "template_id": template_id, "old_avatar": old_avatar},
    )


def update_mob_template(db: Session, template: MobTemplate, data: schemas.MobTemplateUpdate):
    """Update an existing mob template."""
    update_data = data.dict(exclude_unset=True)
    if update_data.get("is_unique", False) is None:
        update_data.pop("is_unique")  # FEAT-227: NOT NULL column — null means «unchanged»
    old_avatar = template.avatar or ""
    for field, value in update_data.items():
        setattr(template, field, value)
    if "avatar" in update_data and (template.avatar or "") != old_avatar:
        sync_spawned_mob_avatars(db, template.id, template.avatar or "", old_avatar)
    db.commit()
    db.refresh(template)
    return template


def delete_mob_template(db: Session, template: MobTemplate):
    """Delete a mob template (cascades to skills, loot, spawns, active mobs)."""
    db.delete(template)
    db.commit()


def replace_mob_skills(db: Session, template_id: int, skill_ids: list):
    """Replace all skills for a mob template (FEAT-125: skill_id, not skill_rank_id)."""
    db.query(MobTemplateSkill).filter(MobTemplateSkill.mob_template_id == template_id).delete()
    for sid in skill_ids:
        db.add(MobTemplateSkill(mob_template_id=template_id, skill_id=sid))
    db.commit()


def replace_mob_loot(db: Session, template_id: int, entries: list):
    """Replace all loot entries for a mob template."""
    db.query(MobLootTable).filter(MobLootTable.mob_template_id == template_id).delete()
    for entry in entries:
        db.add(MobLootTable(
            mob_template_id=template_id,
            item_id=entry.item_id,
            drop_chance=entry.drop_chance,
            min_quantity=entry.min_quantity,
            max_quantity=entry.max_quantity,
        ))
    db.commit()


def replace_mob_spawns(db: Session, template_id: int, spawns: list):
    """Replace all spawn rules for a mob template."""
    db.query(LocationMobSpawn).filter(LocationMobSpawn.mob_template_id == template_id).delete()
    for spawn in spawns:
        db.add(LocationMobSpawn(
            mob_template_id=template_id,
            location_id=spawn.location_id,
            spawn_chance=spawn.spawn_chance,
            max_active=spawn.max_active,
            is_enabled=spawn.is_enabled,
        ))
    db.commit()


# ============================================================
# Mob Spawning & Lifecycle (Phase 3)
# ============================================================

def despawn_dungeon_mobs(db: Session, character_ids) -> int:
    """FEAT-175 (extracted by FEAT-211): remove the ``spawn_type='dungeon'`` active-mob rows of these characters
    (dungeon fights, caravan guards) and commit. The hidden ``npc_role='mob'`` character rows stay (battle history
    and logs still point at them). Idempotent; returns the number of rows removed."""
    ids = [int(c) for c in (character_ids or [])]
    if not ids:
        return 0
    removed = (
        db.query(models.ActiveMob)
        .filter(
            models.ActiveMob.character_id.in_(ids),
            models.ActiveMob.spawn_type == "dungeon",
        )
        .delete(synchronize_session=False)
    )
    db.commit()
    return removed


def spawn_mob_from_template(
    db: Session,
    template_id: int,
    location_id: int,
    spawn_type: str = "random",
    stat_multiplier: float = 1.0,
):
    """
    Create a mob instance from a template:
    1. Load MobTemplate
    2. Create a Character record (is_npc=True, npc_role='mob')
    3. Call character-attributes-service to create attributes
    4. Call skills-service to assign skills (via shared DB)
    5. Create an ActiveMob record
    Returns (active_mob, character) tuple.
    """
    import asyncio
    from sqlalchemy import text as sa_text

    template = db.query(MobTemplate).filter(MobTemplate.id == template_id).first()
    if not template:
        raise ValueError(f"MobTemplate {template_id} не найден")

    # FEAT-227: a unique template (non-dungeon spawn) exists once and never comes back after its death. Takes the
    # template row lock — held until the commit at the end of this function. Raises unique_mobs.UniqueMobBlocked.
    unique_mobs.check_can_spawn(db, template_id, spawn_type)

    # 1. Create Character record
    new_character = Character(
        name=template.name,
        id_race=template.id_race,
        id_subrace=template.id_subrace,
        id_class=template.id_class,
        sex=template.sex or "genderless",
        level=template.level,
        avatar=template.avatar or "",
        appearance="",
        is_npc=True,
        npc_role="mob",
        user_id=None,
        request_id=None,
        currency_balance=0,
        stat_points=0,
        current_location_id=location_id,
    )
    db.add(new_character)
    db.flush()
    db.refresh(new_character)
    logger.info(f"Создан персонаж моба ID {new_character.id} из шаблона {template.name}")

    # 2. Create attributes via character-attributes-service
    attributes = template.base_attributes or {}
    if not attributes:
        # Fallback: generate from subrace
        attributes = generate_attributes_for_subrace(db, template.id_subrace)

    attributes = dict(attributes)
    # FEAT-175: dungeon `mob_multiplier` scales every numeric base stat
    # (health, strength, agility, ...). 1.0 = template as authored.
    if stat_multiplier and stat_multiplier != 1.0:
        attributes = _scale_mob_attributes(attributes, stat_multiplier)

    # FEAT-196: level/class for the per-level resource growth — the row is only
    # flushed, attributes-service cannot read it yet. Added AFTER the scaling:
    # the dungeon multiplier never scales the level.
    attributes["level"] = new_character.level
    attributes["id_class"] = new_character.id_class

    attributes_response = _sync_send_attributes_request(new_character.id, attributes)

    if attributes_response:
        new_character.id_attributes = attributes_response.get("id")
        db.flush()
        logger.info(f"Атрибуты созданы для моба {new_character.id}")
    else:
        logger.warning(f"Не удалось создать атрибуты для моба {new_character.id}")

    # 3. Assign skills from template via shared DB (direct INSERT into character_skills)
    template_skills = db.query(MobTemplateSkill).filter(
        MobTemplateSkill.mob_template_id == template_id
    ).all()
    for ts in template_skills:
        try:
            db.execute(
                sa_text(
                    "INSERT INTO character_skills (character_id, skill_id, level) "
                    "VALUES (:cid, :sid, 0)"
                ),
                {"cid": new_character.id, "sid": ts.skill_id},
            )
        except Exception as e:
            logger.warning(f"Не удалось назначить навык skill_id={ts.skill_id} мобу {new_character.id}: {e}")
    if template_skills:
        logger.info(f"Назначено {len(template_skills)} навыков мобу {new_character.id}")

    # 4. Create ActiveMob record
    active_mob = ActiveMob(
        mob_template_id=template_id,
        character_id=new_character.id,
        location_id=location_id,
        status="alive",
        spawn_type=spawn_type,
    )
    db.add(active_mob)
    db.commit()
    db.refresh(active_mob)
    logger.info(f"ActiveMob ID {active_mob.id} создан на локации {location_id}")

    return active_mob, new_character


def _scale_mob_attributes(attributes: dict, multiplier: float) -> dict:
    """Scale numeric mob base attributes; non-numeric values pass through.
    Positive stats never drop below 1 so a weak multiplier can't zero them."""
    scaled = {}
    for key, value in attributes.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            scaled[key] = value
            continue
        new_value = int(round(value * multiplier))
        if value > 0 and new_value < 1:
            new_value = 1
        scaled[key] = new_value
    return scaled


def _sync_send_attributes_request(character_id: int, attributes: dict):
    """Synchronous version of send_attributes_request for use in sync context."""
    attributes["character_id"] = character_id
    try:
        response = httpx.post(
            f"{settings.ATTRIBUTES_SERVICE_URL}",
            json=attributes,
            # FEAT-167 #17: POST /attributes/ is internal-only — send the token.
            headers=_internal_token_headers(),
            timeout=10.0,
        )
        if response.status_code == 200:
            return response.json()
        else:
            logger.error(f"Ошибка при создании атрибутов моба: {response.status_code} - {response.text}")
            return None
    except httpx.RequestError as e:
        logger.error(f"Ошибка при отправке запроса на атрибуты моба: {e}")
        return None


def try_spawn_at_location(db: Session, location_id: int):
    """
    Check spawn rules for a location and try to spawn a mob.
    Returns (active_mob, character) if spawned, or None.
    """
    import random

    spawn_rules = db.query(LocationMobSpawn).filter(
        LocationMobSpawn.location_id == location_id,
        LocationMobSpawn.is_enabled == True,
    ).all()

    if not spawn_rules:
        return None

    # FEAT-227: a dead unique template never chance-spawns; a living one is not doubled (re-checked under the
    # lock inside spawn_mob_from_template).
    blocked = unique_mobs.blocked_templates(db, [r.mob_template_id for r in spawn_rules])

    for rule in spawn_rules:
        if rule.mob_template_id in blocked:
            continue
        # Count current active mobs of this template at this location
        active_count = db.query(ActiveMob).filter(
            ActiveMob.mob_template_id == rule.mob_template_id,
            ActiveMob.location_id == location_id,
            ActiveMob.status != "dead",
        ).count()

        if active_count >= rule.max_active:
            continue

        # Roll the dice
        roll = random.random() * 100
        if roll < rule.spawn_chance:
            try:
                active_mob, character = spawn_mob_from_template(
                    db, rule.mob_template_id, location_id, "random"
                )
                template = db.query(MobTemplate).filter(MobTemplate.id == rule.mob_template_id).first()
                return active_mob, character, template
            except unique_mobs.UniqueMobBlocked:
                db.rollback()
                continue
            except Exception as e:
                logger.error(f"Ошибка при спавне моба template={rule.mob_template_id} на локации {location_id}: {e}")
                db.rollback()
                continue

    return None


def get_active_mobs(
    db: Session,
    location_id: int = None,
    status: str = None,
    template_id: int = None,
    page: int = 1,
    page_size: int = 20,
):
    """Paginated list of active mobs with optional filters."""
    query = db.query(ActiveMob)
    if location_id is not None:
        query = query.filter(ActiveMob.location_id == location_id)
    if status is not None:
        query = query.filter(ActiveMob.status == status)
    if template_id is not None:
        query = query.filter(ActiveMob.mob_template_id == template_id)

    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(ActiveMob.id.desc()).offset(offset).limit(page_size).all()
    return items, total


def get_active_mob_by_id(db: Session, active_mob_id: int):
    """Get a single active mob by ID."""
    return db.query(ActiveMob).filter(ActiveMob.id == active_mob_id).first()


def delete_active_mob(db: Session, active_mob: ActiveMob):
    """Delete an active mob and its associated Character record."""
    character_id = active_mob.character_id

    # Delete the active mob record
    db.delete(active_mob)
    db.flush()

    # Delete the associated Character record
    character = db.query(Character).filter(Character.id == character_id).first()
    if character:
        db.delete(character)

    db.commit()
    logger.info(f"ActiveMob ID {active_mob.id} и персонаж ID {character_id} удалены")


def _get_mob_hp_map(db: Session, character_ids):
    """Batched read of persisted HP for mob characters (FEAT-152).

    character_attributes belongs to character-attributes-service but shares
    the same DB (established cross-table read pattern). Returns
    {character_id: (current_health, max_health)}. Parameterized IN — one
    named bind per id, no string interpolation of values.
    Wrapped in try/except for test isolation (table may not exist).
    """
    ids = list(character_ids)
    if not ids:
        return {}
    try:
        placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
        params = {f"id{i}": cid for i, cid in enumerate(ids)}
        rows = db.execute(
            sa_text(
                "SELECT character_id, current_health, max_health "
                "FROM character_attributes "
                f"WHERE character_id IN ({placeholders})"
            ),
            params,
        ).fetchall()
        return {row[0]: (row[1], row[2]) for row in rows}
    except Exception:
        logger.warning("Could not read HP from character_attributes (table may not exist)")
        return {}


def get_mobs_at_location(db: Session, location_id: int):
    """Get alive/in_battle mobs at a location. Respawn dead mobs if respawn_at has passed."""
    from datetime import datetime

    # 1. Lazy respawn: find dead mobs at this location whose respawn_at <= now
    now = datetime.utcnow()
    # FEAT-175: dungeon mobs never respawn on (or show up at) the surface.
    dead_mobs = db.query(ActiveMob).filter(
        ActiveMob.location_id == location_id,
        ActiveMob.status == "dead",
        ActiveMob.spawn_type != "dungeon",
        ActiveMob.respawn_at != None,
        ActiveMob.respawn_at <= now,
    ).all()
    # FEAT-227: a unique mob never respawns (also guards rows that got a respawn timer before migration 058).
    unique_dead = unique_mobs.unique_template_ids(db, [m.mob_template_id for m in dead_mobs])
    dead_mobs = [m for m in dead_mobs if m.mob_template_id not in unique_dead]

    for mob in dead_mobs:
        mob.status = "alive"
        mob.battle_id = None
        mob.killed_at = None
        mob.respawn_at = None
        mob.spawned_at = now

        # Reset mob HP/mana/energy/stamina to max on respawn
        # character_attributes table belongs to character-attributes-service
        # but shares the same DB — wrap in try/except for test isolation
        try:
            db.execute(
                sa_text(
                    "UPDATE character_attributes "
                    "SET current_health = max_health, "
                    "    current_mana = max_mana, "
                    "    current_energy = max_energy, "
                    "    current_stamina = max_stamina "
                    "WHERE character_id = :cid"
                ),
                {"cid": mob.character_id},
            )
        except Exception:
            logger.warning(f"Could not reset HP for mob character_id={mob.character_id} (table may not exist)")

    if dead_mobs:
        db.commit()

    # 2. Standalone mobs only — pack members are shown via the pack card (FEAT-147),
    #    never as individual mobs.
    active_mobs = db.query(ActiveMob).filter(
        ActiveMob.location_id == location_id,
        ActiveMob.status.in_(["alive", "in_battle"]),
        ActiveMob.pack_group_id == None,  # noqa: E711
        ActiveMob.spawn_type != "dungeon",
    ).all()

    # FEAT-152: one batched query for persisted HP (after the lazy-respawn pass,
    # so respawned mobs already have current_health = max_health).
    hp_map = _get_mob_hp_map(db, [am.character_id for am in active_mobs])

    result = []
    for am in active_mobs:
        template = db.query(MobTemplate).filter(MobTemplate.id == am.mob_template_id).first()
        character = db.query(Character).filter(Character.id == am.character_id).first()
        if template and character:
            hp = hp_map.get(am.character_id)
            result.append({
                "active_mob_id": am.id,
                "character_id": am.character_id,
                "name": character.name,
                "level": character.level,
                "tier": template.tier,
                "avatar": character.avatar,
                "status": am.status,
                "current_hp": hp[0] if hp else None,
                "max_hp": hp[1] if hp else None,
            })
    return result


# ============================================================
# Mob Packs (FEAT-147)
# ============================================================

def get_mob_packs(db: Session, q: str = "", page: int = 1, page_size: int = 20):
    """Paginated list of mob pack templates with member counts."""
    query = db.query(MobPack)
    if q:
        query = query.filter(MobPack.name.ilike(f"%{q}%"))
    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(MobPack.id.desc()).offset(offset).limit(page_size).all()

    result = []
    for p in items:
        members = db.query(MobPackMember).filter(MobPackMember.pack_id == p.id).all()
        result.append({
            "id": p.id,
            "name": p.name,
            "avatar": p.avatar,
            "respawn_enabled": p.respawn_enabled,
            "respawn_seconds": p.respawn_seconds,
            "member_count": len(members),
            "total_mobs": sum(m.quantity for m in members),
        })
    return result, total


def get_mob_pack_detail(db: Session, pack_id: int):
    """Full pack template with resolved member template info."""
    p = db.query(MobPack).filter(MobPack.id == pack_id).first()
    if not p:
        return None
    members = []
    for m in db.query(MobPackMember).filter(MobPackMember.pack_id == pack_id).all():
        tmpl = db.query(MobTemplate).filter(MobTemplate.id == m.mob_template_id).first()
        members.append({
            "mob_template_id": m.mob_template_id,
            "quantity": m.quantity,
            "template_name": tmpl.name if tmpl else None,
            "template_tier": tmpl.tier if tmpl else None,
            "template_level": tmpl.level if tmpl else None,
            "template_avatar": tmpl.avatar if tmpl else None,
        })
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "avatar": p.avatar,
        "respawn_enabled": p.respawn_enabled,
        "respawn_seconds": p.respawn_seconds,
        "members": members,
    }


def create_mob_pack(db: Session, data: schemas.MobPackCreate):
    pack = MobPack(
        name=data.name,
        description=data.description,
        avatar=data.avatar,
        respawn_enabled=data.respawn_enabled,
        respawn_seconds=data.respawn_seconds,
    )
    db.add(pack)
    db.flush()
    for m in (data.members or []):
        db.add(MobPackMember(pack_id=pack.id, mob_template_id=m.mob_template_id, quantity=m.quantity))
    db.commit()
    db.refresh(pack)
    return pack


def update_mob_pack(db: Session, pack: MobPack, data: schemas.MobPackUpdate):
    upd = data.dict(exclude_unset=True)
    for field in ("name", "description", "avatar", "respawn_enabled", "respawn_seconds"):
        if field in upd:
            setattr(pack, field, upd[field])
    if data.members is not None:
        db.query(MobPackMember).filter(MobPackMember.pack_id == pack.id).delete()
        db.flush()
        for m in data.members:
            db.add(MobPackMember(pack_id=pack.id, mob_template_id=m.mob_template_id, quantity=m.quantity))
    db.commit()
    db.refresh(pack)
    return pack


def delete_active_mob_pack(db: Session, active_pack: ActiveMobPack):
    """Remove a spawned pack instance and all its member mobs + Character records."""
    members = db.query(ActiveMob).filter(ActiveMob.pack_group_id == active_pack.id).all()
    for m in members:
        cid = m.character_id
        db.delete(m)
        db.flush()
        character = db.query(Character).filter(Character.id == cid).first()
        if character:
            db.delete(character)
    db.flush()
    db.delete(active_pack)
    db.commit()
    logger.info(f"ActiveMobPack ID {active_pack.id} и {len(members)} мобов удалены")


def delete_mob_pack(db: Session, pack: MobPack):
    """Delete a pack template. First tears down any spawned instances so their
    mobs don't leak onto locations as standalone (pack_group_id would be nulled)."""
    active = db.query(ActiveMobPack).filter(ActiveMobPack.pack_id == pack.id).all()
    for ap in active:
        delete_active_mob_pack(db, ap)
    db.delete(pack)
    db.commit()


def place_pack_on_location(db: Session, pack_id: int, location_id: int):
    """Spawn every member of a pack (template × quantity) on a location, tagged
    with a shared active_mob_packs id. Returns (active_pack, created_count)."""
    pack = db.query(MobPack).filter(MobPack.id == pack_id).first()
    if not pack:
        raise ValueError(f"MobPack {pack_id} не найден")
    members = db.query(MobPackMember).filter(MobPackMember.pack_id == pack_id).all()
    if not members:
        raise ValueError("Стая пуста — нельзя разместить")

    # FEAT-227: a dead or already living unique member refuses the whole placement (UniqueMobBlocked -> 409);
    # a unique member is spawned at most once whatever its quantity.
    unique_ids = unique_mobs.unique_template_ids(db, [m.mob_template_id for m in members])
    blocked = unique_mobs.blocked_templates(db, unique_ids)
    for m in members:
        if m.mob_template_id in blocked:
            tmpl = db.query(MobTemplate).filter(MobTemplate.id == m.mob_template_id).first()
            raise unique_mobs.UniqueMobBlocked(tmpl.name if tmpl else None, blocked[m.mob_template_id])

    active_pack = ActiveMobPack(pack_id=pack_id, location_id=location_id, status="alive")
    db.add(active_pack)
    db.commit()
    db.refresh(active_pack)

    created = 0
    spawned_unique = set()
    for m in members:
        if m.mob_template_id in unique_ids:
            if m.mob_template_id in spawned_unique:
                continue
            spawned_unique.add(m.mob_template_id)
        for _ in range(1 if m.mob_template_id in unique_ids else m.quantity):
            active_mob, _character = spawn_mob_from_template(db, m.mob_template_id, location_id, "manual")
            active_mob.pack_group_id = active_pack.id
            created += 1
    db.commit()
    logger.info(f"Стая {pack.name} размещена на локации {location_id}: {created} мобов")
    return active_pack, created


def get_active_mob_packs(db: Session, location_id: int = None, status: str = None,
                         pack_id: int = None, page: int = 1, page_size: int = 20):
    """Paginated list of spawned pack instances (admin monitor)."""
    query = db.query(ActiveMobPack)
    if location_id is not None:
        query = query.filter(ActiveMobPack.location_id == location_id)
    if status is not None:
        query = query.filter(ActiveMobPack.status == status)
    if pack_id is not None:
        query = query.filter(ActiveMobPack.pack_id == pack_id)

    total = query.count()
    offset = (page - 1) * page_size
    items = query.order_by(ActiveMobPack.id.desc()).offset(offset).limit(page_size).all()

    result = []
    for ap in items:
        pack = db.query(MobPack).filter(MobPack.id == ap.pack_id).first()
        members = db.query(ActiveMob).filter(ActiveMob.pack_group_id == ap.id).all()
        alive = sum(1 for m in members if m.status in ("alive", "in_battle"))
        result.append({
            "id": ap.id,
            "pack_id": ap.pack_id,
            "location_id": ap.location_id,
            "status": ap.status,
            "pack_name": pack.name if pack else None,
            "alive_count": alive,
            "total_count": len(members),
            "spawned_at": ap.spawned_at,
            "killed_at": ap.killed_at,
            "respawn_at": ap.respawn_at,
        })
    return result, total


def get_active_mob_pack_by_id(db: Session, active_pack_id: int):
    return db.query(ActiveMobPack).filter(ActiveMobPack.id == active_pack_id).first()


def _respawn_plan(db: Session, pack_members) -> list:
    """FEAT-227: [(template_id, count)] a pack respawn would spawn — dead unique templates are left out, a unique
    template is spawned at most once and only if no living copy exists elsewhere."""
    unique_ids = unique_mobs.unique_template_ids(db, [pm.mob_template_id for pm in pack_members])
    blocked = unique_mobs.blocked_templates(db, unique_ids)
    plan = []
    for pm in pack_members:
        if pm.mob_template_id in unique_ids:
            if pm.mob_template_id not in blocked and pm.quantity > 0:
                plan.append((pm.mob_template_id, 1))
                blocked[pm.mob_template_id] = unique_mobs.REASON_ALIVE
        elif pm.quantity > 0:
            plan.append((pm.mob_template_id, pm.quantity))
    return plan


def _respawn_pack(db: Session, active_pack: ActiveMobPack):
    """Recreate a dead pack's members from its template and reset it to alive.

    FEAT-227: without its dead unique members (see _respawn_plan). When nothing would be spawned the pack stays
    dead with respawn_at = NULL (not rebuilt; the admin sees it in the monitor) and its old rows are kept."""
    pack_members = db.query(MobPackMember).filter(MobPackMember.pack_id == active_pack.pack_id).all()
    plan = _respawn_plan(db, pack_members)
    if not plan:
        active_pack.respawn_at = None
        db.commit()
        logger.info(f"Стая (active_pack {active_pack.id}) не возрождается: остались только убитые уникальные мобы")
        return

    old_members = db.query(ActiveMob).filter(ActiveMob.pack_group_id == active_pack.id).all()
    for m in old_members:
        cid = m.character_id
        db.delete(m)
        db.flush()
        character = db.query(Character).filter(Character.id == cid).first()
        if character:
            db.delete(character)
    db.flush()

    for template_id, count in plan:
        for _ in range(count):
            try:
                active_mob, _character = spawn_mob_from_template(db, template_id, active_pack.location_id, "manual")
            except unique_mobs.UniqueMobBlocked:
                # a copy appeared elsewhere in between — the pack comes back without it. The refusal is raised
                # before spawn_mob_from_template writes anything, so the flushed teardown above stays pending.
                continue
            active_mob.pack_group_id = active_pack.id

    active_pack.status = "alive"
    active_pack.killed_at = None
    active_pack.respawn_at = None
    active_pack.spawned_at = datetime.utcnow()
    db.commit()
    logger.info(f"Стая (active_pack {active_pack.id}) возрождена на локации {active_pack.location_id}")


def get_packs_at_location(db: Session, location_id: int):
    """Public: alive/in_battle packs at a location, with lazy pack-level respawn."""
    now = datetime.utcnow()

    dead_packs = db.query(ActiveMobPack).filter(
        ActiveMobPack.location_id == location_id,
        ActiveMobPack.status == "dead",
        ActiveMobPack.respawn_at != None,  # noqa: E711
        ActiveMobPack.respawn_at <= now,
    ).all()
    for ap in dead_packs:
        try:
            _respawn_pack(db, ap)
        except Exception as e:
            logger.error(f"Не удалось возродить стаю {ap.id}: {e}")
            db.rollback()

    packs = db.query(ActiveMobPack).filter(
        ActiveMobPack.location_id == location_id,
        ActiveMobPack.status.in_(["alive", "in_battle"]),
    ).all()

    result = []
    for ap in packs:
        members = db.query(ActiveMob).filter(
            ActiveMob.pack_group_id == ap.id,
            ActiveMob.status.in_(["alive", "in_battle"]),
        ).all()
        if not members:
            continue
        pack = db.query(MobPack).filter(MobPack.id == ap.pack_id).first()
        lead = min(members, key=lambda m: m.character_id)

        # FEAT-152: batched persisted HP for this pack's living members.
        # Members are aggregated by template, so the group carries the SUM of
        # its members' HP; None when no attributes rows found for the group.
        hp_map = _get_mob_hp_map(db, [m.character_id for m in members])

        comp: dict = {}
        for m in members:
            tmpl = db.query(MobTemplate).filter(MobTemplate.id == m.mob_template_id).first()
            character = db.query(Character).filter(Character.id == m.character_id).first()
            key = m.mob_template_id
            if key not in comp:
                comp[key] = {
                    "name": (tmpl.name if tmpl else None) or (character.name if character else "Моб"),
                    "tier": tmpl.tier if tmpl else "normal",
                    "level": (tmpl.level if tmpl else None) or (character.level if character else 1),
                    "avatar": (character.avatar if character else None) or (tmpl.avatar if tmpl else None),
                    "count": 0,
                    "current_hp": None,
                    "max_hp": None,
                }
            comp[key]["count"] += 1
            hp = hp_map.get(m.character_id)
            if hp is not None and hp[0] is not None and hp[1] is not None:
                comp[key]["current_hp"] = (comp[key]["current_hp"] or 0) + hp[0]
                comp[key]["max_hp"] = (comp[key]["max_hp"] or 0) + hp[1]

        result.append({
            "active_pack_id": ap.id,
            "name": pack.name if pack else "Стая",
            "avatar": pack.avatar if pack else None,
            "status": ap.status,
            "lead_character_id": lead.character_id,
            "members": list(comp.values()),
        })
    return result


def get_pack_roster(db: Session, active_pack_id: int):
    """Internal (battle-service): living member character_ids of a spawned pack."""
    ap = db.query(ActiveMobPack).filter(ActiveMobPack.id == active_pack_id).first()
    if not ap:
        return None
    members = db.query(ActiveMob).filter(
        ActiveMob.pack_group_id == active_pack_id,
        ActiveMob.status.in_(["alive", "in_battle"]),
    ).order_by(ActiveMob.character_id.asc()).all()
    ids = [m.character_id for m in members]
    return {
        "active_pack_id": ap.id,
        "location_id": ap.location_id,
        "status": ap.status,
        "member_character_ids": ids,
        "lead_character_id": ids[0] if ids else None,
    }


# ============================================================
# Economy writers (FEAT-181 B2)
# ============================================================
# Every gold change of a character goes through econ_ledger.post_operation (double entry,
# see docs/services/character-service.md «Economy ledger»). gold_transactions is frozen:
# character-service no longer writes it.

ECON_SOURCE_SERVICE = "character-service"

# add_rewards: which op types a caller may ask for, and who pays.
REWARD_GOLD_OP_TYPES = frozenset({
    econ_core.OP_BATTLE_REWARD, econ_core.OP_BATTLE_PASS_REWARD, econ_core.OP_DUNGEON_REWARD,
})
PAYER_LOCATION = "location"
PAYER_WORLD = "world"
REWARD_PAYERS = frozenset({PAYER_LOCATION, PAYER_WORLD})

# /internal/deduct-gold: player -> treasury spends only.
DEDUCT_GOLD_OP_TYPES = frozenset({
    econ_core.OP_DUNGEON_EXPENSE, econ_core.OP_TELEPORT, econ_core.OP_NPC_SHOP_BUY,
    econ_core.OP_HOUSE_PURCHASE, econ_core.OP_HOUSE_BUILD, econ_core.OP_HOUSE_TAX,
})

ADMIN_CARD_ADJUST_COMMENT = "Правка в карточке персонажа"
NPC_FORM_ADJUST_COMMENT = "Правка денег НПС"


def currency_forms(db: Session) -> econ_ledger.CurrencyForms:
    """Currency word forms from econ_settings (60 s cache, defaults on failure)."""
    return econ_ledger.get_currency_forms(db)


def insufficient_funds_message(db: Session) -> str:
    return f"Недостаточно {currency_forms(db).genitive}"


def operation_exists(db: Session, idempotency_key: str) -> bool:
    """True when an econ operation with this idempotency key was already posted."""
    row = db.execute(sa_text(econ_core.SQL_SELECT_OPERATION_BY_KEY), {"key": idempotency_key}).first()
    return row is not None


def payer_account(db: Session, location_id: Optional[int]) -> econ_ledger.AccountRef:
    """Region treasury of the location, else «Казна Скитальцев»."""
    return econ_ledger.treasury_for_location(db, location_id)


def post_starter_kit(db: Session, character_id: int, amount: int, location_id: Optional[int],
                     metadata: Optional[dict] = None) -> None:
    """C1: starter-kit gold, start-location treasury -> new character. No-op for amount <= 0."""
    if not amount or amount <= 0:
        return
    econ_ledger.post_operation(
        db,
        op_type=econ_core.OP_STARTER_KIT,
        legs=[econ_ledger.Leg(payer_account(db, location_id), econ_ledger.AccountRef.character(character_id),
                              int(amount))],
        source_service=ECON_SOURCE_SERVICE,
        location_id=location_id,
        metadata=metadata,
        idempotency_key=f"starter_kit:c:{character_id}",
    )


def admin_set_balance(db: Session, character_id: int, target: int, *, actor_user_id: Optional[int],
                      comment: str, metadata: Optional[dict] = None):
    """C5/C6: bring a balance to an absolute value as an `admin_adjust` posting.

    The delta is computed under the character row lock, so a concurrent spend/credit in
    another service cannot be overwritten. Returns (old_balance, new_balance), or None when
    the character does not exist. Never commits.
    """
    locked = econ_ledger.lock_characters(db, [character_id])
    if character_id not in locked:
        return None
    old_balance = locked[character_id]
    delta = int(target) - old_balance
    if delta == 0:
        return old_balance, old_balance
    char_ref = econ_ledger.AccountRef.character(character_id)
    adj_ref = econ_ledger.AccountRef.adjustment()
    leg = (econ_ledger.Leg(adj_ref, char_ref, delta) if delta > 0
           else econ_ledger.Leg(char_ref, adj_ref, -delta))
    result = econ_ledger.post_operation(
        db,
        op_type=econ_core.OP_ADMIN_ADJUST,
        legs=[leg],
        source_service=ECON_SOURCE_SERVICE,
        actor_user_id=actor_user_id,
        comment=comment,
        metadata={**(metadata or {}), "old_balance": old_balance, "new_balance": int(target)},
        apply_tax=False,
    )
    return old_balance, result.balances.get(character_id, int(target))


def post_character_deletion(db: Session, character: Character) -> int:
    """C8: before deleting a character, move its whole balance to the treasury of its current
    location (else «Казна Скитальцев») and deactivate its account. Same transaction as the
    delete; never commits. Returns the amount moved from the wallet.

    FEAT-184 (3.12): first (lock order 3.8: econ_banks → deposits → loans → character) the
    open bank deposits go `bank_deposits(Y) → treasury(Y)` (world when region Y is gone) in
    the same `character_deleted` operation, and an open loan is written off (no money)."""
    import economy_bank_crud  # late: avoids an import cycle through economy_crud
    character_id = character.id
    bank_legs, bank_meta = ([], {}) if character.is_npc else economy_bank_crud.close_character_positions(
        db, character_id, economy_bank_crud.now_utc())
    locked = econ_ledger.lock_characters(db, [character_id])
    balance = locked.get(character_id, 0)
    legs = list(bank_legs)
    if balance > 0:
        legs.insert(0, econ_ledger.Leg(econ_ledger.AccountRef.character(character_id),
                                       payer_account(db, character.current_location_id), balance))
    if legs:
        econ_ledger.post_operation(
            db,
            op_type=econ_core.OP_CHARACTER_DELETED,
            legs=legs,
            source_service=ECON_SOURCE_SERVICE,
            location_id=character.current_location_id,
            metadata={"character_id": character_id, "name": character.name, "is_npc": bool(character.is_npc),
                      **bank_meta},
            idempotency_key=f"character_deleted:c:{character_id}",
        )
    econ_ledger.deactivate_account(db, econ_ledger.AccountRef.character(character_id))
    return balance


# ============================================================
# Rewards (Phase 4)
# ============================================================

class RewardResult(NamedTuple):
    new_balance: int
    new_xp: Optional[int]
    duplicate: bool = False


def add_rewards_to_character(
    db: Session,
    character_id: int,
    xp: int,
    gold: int,
    xp_source: str = XP_SOURCE_BATTLE,
    xp_multiplier: Optional[float] = None,
    *,
    gold_op_type: str = econ_core.OP_BATTLE_REWARD,
    location_id: Optional[int] = None,
    payer: str = PAYER_LOCATION,
    idempotency_key: Optional[str] = None,
):
    """
    Adds gold (ledger posting) and XP (character_attributes in the shared DB) to a character.
    Returns RewardResult(new_balance, new_xp, duplicate) or None if character not found.

    FEAT-168 #6: `xp_source` says which XP book applies. It defaults to battle
    XP — the source this helper was written for — so every caller written before
    this feature keeps its exact behaviour. The battle pass passes its own source.

    `xp_multiplier` is resolved by the caller, before any DB work (see the
    ordering rule above). `None` simply means «no book» and awards the base XP —
    this function never makes a network call of its own.

    FEAT-181 C2: gold is posted as `gold_op_type` from the payer — `payer="world"` →
    «Казна Скитальцев»; `payer="location"` → treasury of `location_id`, else of the
    character's current location, else the world treasury. A repeated `idempotency_key`
    returns duplicate=True and adds neither XP nor gold. The key only exists once an
    operation was written, i.e. it guards rewards with gold > 0.
    """
    from sqlalchemy import text as sa_text

    # FEAT-168 #6: книга опыта персонажа.
    xp = multiply_xp(xp, xp_multiplier)

    character = db.query(Character).filter(Character.id == character_id).first()
    if not character:
        return None

    if idempotency_key is not None and operation_exists(db, idempotency_key):
        return RewardResult(int(character.currency_balance or 0), None, True)

    if gold > 0:
        if payer == PAYER_WORLD:
            src = econ_ledger.AccountRef.world()
            payer_location = location_id
        else:
            payer_location = location_id if location_id is not None else character.current_location_id
            src = payer_account(db, payer_location)
        try:
            econ_ledger.post_operation(
                db,
                op_type=gold_op_type,
                legs=[econ_ledger.Leg(src, econ_ledger.AccountRef.character(character_id), int(gold))],
                source_service=ECON_SOURCE_SERVICE,
                location_id=payer_location,
                metadata={"xp": xp, "xp_source": xp_source, "payer": payer},
                idempotency_key=idempotency_key,
            )
        except econ_ledger.DuplicateOperation:
            # Lost a race with the same key between the check above and the insert.
            db.rollback()
            db.refresh(character)
            return RewardResult(int(character.currency_balance or 0), None, True)

    # Add XP via shared DB — directly update character_attributes table
    new_xp = None
    try:
        # Get current passive_experience from shared DB
        row = db.execute(
            sa_text("SELECT passive_experience FROM character_attributes WHERE character_id = :cid"),
            {"cid": character_id},
        ).fetchone()
        if row:
            current_xp = row[0] or 0
            new_xp = current_xp + xp
            # FEAT-241: every passive XP gain brings the same active XP (1:1); a deduction does not.
            db.execute(
                sa_text("UPDATE character_attributes SET passive_experience = :xp, "
                        "active_experience = COALESCE(active_experience, 0) + :axp WHERE character_id = :cid"),
                {"xp": new_xp, "axp": max(int(xp), 0), "cid": character_id},
            )
            logger.info(f"XP обновлён для персонажа {character_id}: {current_xp} -> {new_xp}")
        else:
            logger.error(f"Атрибуты не найдены для персонажа {character_id}")
    except Exception as e:
        logger.error(f"Ошибка при обновлении XP для персонажа {character_id}: {e}")

    db.commit()
    db.refresh(character)
    new_balance = int(character.currency_balance or 0)

    # Check and update level based on new XP
    if new_xp is not None:
        check_and_update_level(db, character_id, new_xp)

    return RewardResult(new_balance, new_xp, False)


def get_mob_reward_data(db: Session, character_id: int):
    """
    Given a mob's character_id, find the active_mob record, then load the mob_template.
    Returns reward data dict or None if not a mob.
    """
    # Verify this is a mob character
    character = db.query(Character).filter(
        Character.id == character_id,
        Character.is_npc == True,
        Character.npc_role == 'mob',
    ).first()
    if not character:
        return None

    # Find active_mob record for this character
    active_mob = db.query(ActiveMob).filter(
        ActiveMob.character_id == character_id,
    ).first()
    if not active_mob:
        return None

    # Load template with loot entries
    template = db.query(MobTemplate).options(
        joinedload(MobTemplate.loot_entries),
    ).filter(MobTemplate.id == active_mob.mob_template_id).first()
    if not template:
        return None

    loot_table = []
    for entry in template.loot_entries:
        loot_table.append({
            "item_id": entry.item_id,
            "drop_chance": entry.drop_chance,
            "min_quantity": entry.min_quantity,
            "max_quantity": entry.max_quantity,
        })

    return {
        "xp_reward": template.xp_reward,
        "gold_reward": template.gold_reward,
        "loot_table": loot_table,
        "template_name": template.name,
        "tier": template.tier,
    }


def update_active_mob_status(db: Session, character_id: int, new_status: str,
                             battle_id: Optional[int] = None, killer_character_ids=None):
    """Update the status of an active mob by its character_id. Returns the active mob or None."""
    active_mob, _death_id = set_active_mob_status(db, character_id, new_status, battle_id=battle_id,
                                                  killer_character_ids=killer_character_ids)
    return active_mob


def set_active_mob_status(db: Session, character_id: int, new_status: str,
                          battle_id: Optional[int] = None, killer_character_ids=None):
    """Update the status of an active mob by its character_id -> (active_mob | None, unique_death_id | None).

    FEAT-227: the death of a non-dungeon copy of a unique template is recorded in ``unique_mob_deaths`` in the same
    commit (a repeated report returns the same death id and records nothing new) and that mob never gets a respawn
    timer. ``battle_id`` / ``killer_character_ids`` (the winning side) are stored on the death record."""
    active_mob = db.query(ActiveMob).filter(
        ActiveMob.character_id == character_id,
    ).first()
    if not active_mob:
        return None, None

    death_id = None
    active_mob.status = new_status
    if new_status == 'dead':
        active_mob.killed_at = datetime.utcnow()
        template = db.query(MobTemplate).filter(MobTemplate.id == active_mob.mob_template_id).first()
        if unique_mobs.never_respawns(template, active_mob.spawn_type):
            active_mob.respawn_at = None
            death_id = unique_mobs.record_death(db, active_mob, battle_id=battle_id,
                                                killer_character_ids=killer_character_ids)
        # Individual respawn only for standalone mobs. Pack members respawn at the
        # pack level (all-dead rollup below), never individually.
        # Dungeon mobs (FEAT-175) never respawn — they are despawned by
        # dungeon-service when the fight is over.
        elif active_mob.pack_group_id is None and active_mob.spawn_type != "dungeon":
            if template and template.respawn_enabled and template.respawn_seconds:
                active_mob.respawn_at = datetime.utcnow() + timedelta(seconds=template.respawn_seconds)

    # Pack rollup (FEAT-147): recompute the parent pack's status from its members.
    if active_mob.pack_group_id is not None:
        _rollup_pack_status(db, active_mob.pack_group_id)

    db.commit()
    db.refresh(active_mob)
    return active_mob, death_id


def _rollup_pack_status(db: Session, active_pack_id: int):
    """Recompute an active pack's status from its member mobs (FEAT-147).

    All members dead -> pack dead (+killed_at, +respawn_at if the pack template
    enables respawn). Any member in battle -> in_battle. Otherwise -> alive.
    Does not commit — the caller owns the transaction.
    """
    pack = db.query(ActiveMobPack).filter(ActiveMobPack.id == active_pack_id).first()
    if not pack:
        return
    members = db.query(ActiveMob).filter(ActiveMob.pack_group_id == active_pack_id).all()
    if not members:
        return

    statuses = {m.status for m in members}
    if statuses <= {'dead'}:
        if pack.status != 'dead':
            pack.status = 'dead'
            pack.killed_at = datetime.utcnow()
            template = db.query(MobPack).filter(MobPack.id == pack.pack_id).first()
            if template and template.respawn_enabled and template.respawn_seconds:
                pack.respawn_at = datetime.utcnow() + timedelta(seconds=template.respawn_seconds)
    elif 'in_battle' in statuses:
        pack.status = 'in_battle'
    else:
        pack.status = 'alive'


# ============================================================
# Bestiary CRUD
# ============================================================

def record_mob_kill(db: Session, character_id: int, mob_character_id: int):
    """
    Record that a player character killed a mob.
    Resolves mob_template_id via ActiveMob lookup (same pattern as get_mob_reward_data).
    Returns dict with result or None if mob not found.
    """
    # Find active_mob record for the defeated mob's character_id
    active_mob = db.query(ActiveMob).filter(
        ActiveMob.character_id == mob_character_id,
    ).first()
    if not active_mob or not active_mob.mob_template_id:
        return None

    template_id = active_mob.mob_template_id

    # Try to insert the kill record
    kill = MobKill(character_id=character_id, mob_template_id=template_id)
    try:
        db.add(kill)
        db.commit()
        return {"ok": True, "mob_template_id": template_id, "already_recorded": False}
    except IntegrityError:
        db.rollback()
        return {"ok": True, "mob_template_id": template_id, "already_recorded": True}


def _query_names_by_ids(db: Session, query: str, ids: set):
    """Execute a query with IN clause for a set of IDs. Returns dict {id: name}."""
    if not ids:
        return {}
    # Build safe IN clause with numbered params
    id_list = list(ids)
    placeholders = ", ".join(f":id_{i}" for i in range(len(id_list)))
    params = {f"id_{i}": v for i, v in enumerate(id_list)}
    rows = db.execute(sa_text(query.replace(":ids", placeholders)), params).fetchall()
    return {r[0]: r[1] for r in rows}


def _load_name_lookups(db: Session, templates):
    """Load name lookups for skills, items, and locations from shared DB."""
    skill_ids = set()
    item_ids = set()
    location_ids = set()
    for t in templates:
        for s in t.skills:
            skill_ids.add(s.skill_id)
        for le in t.loot_entries:
            item_ids.add(le.item_id)
        for sl in t.spawn_locations:
            location_ids.add(sl.location_id)

    skill_names = _query_names_by_ids(
        db,
        "SELECT id, name FROM skills WHERE id IN (:ids)",
        skill_ids,
    )

    item_names = _query_names_by_ids(
        db,
        "SELECT id, name FROM items WHERE id IN (:ids)",
        item_ids,
    )

    location_names = _query_names_by_ids(
        db,
        "SELECT id, name FROM Locations WHERE id IN (:ids)",
        location_ids,
    )

    return skill_names, item_names, location_names


def _load_resistances_for_template(db: Session, template_id: int):
    """Load resistances from character_attributes for one active mob of this template."""
    row = db.execute(
        sa_text(
            "SELECT ca.res_physical, ca.res_magic, ca.res_fire, ca.res_ice, "
            "ca.res_electricity, ca.res_catting, ca.res_crushing, ca.res_piercing, "
            "ca.res_watering, ca.res_sainting, ca.res_wind, ca.res_damning "
            "FROM character_attributes ca "
            "JOIN characters c ON ca.character_id = c.id "
            "JOIN active_mobs am ON am.character_id = c.id "
            "WHERE am.mob_template_id = :tid "
            "LIMIT 1"
        ),
        {"tid": template_id},
    ).fetchone()
    if not row:
        return {}
    keys = [
        "res_physical", "res_magic", "res_fire", "res_ice",
        "res_electricity", "res_catting", "res_crushing", "res_piercing",
        "res_watering", "res_sainting", "res_wind", "res_damning",
    ]
    return {k: (v if v is not None else 0) for k, v in zip(keys, row)}


def get_bestiary(db: Session, character_id: int = None):
    """
    Load all MobTemplates with relationships and apply visibility rules.
    If character_id is given, check mob_kills for killed status.
    Enriches data with names from shared DB and resistances from character_attributes.
    """
    # Load all templates with relationships
    templates = db.query(MobTemplate).options(
        joinedload(MobTemplate.skills),
        joinedload(MobTemplate.loot_entries),
        joinedload(MobTemplate.spawn_locations),
    ).order_by(MobTemplate.id).all()

    # Get set of killed template IDs for this character
    killed_ids = set()
    if character_id is not None:
        kills = db.query(MobKill.mob_template_id).filter(
            MobKill.character_id == character_id,
        ).all()
        killed_ids = {k[0] for k in kills}

    # Load name lookups (non-critical — fallback to empty if tables don't exist)
    try:
        skill_names, item_names, location_names = _load_name_lookups(db, templates)
    except Exception as e:
        logger.warning(f"Не удалось загрузить имена для бестиария: {e}")
        skill_names, item_names, location_names = {}, {}, {}

    entries = []
    for t in templates:
        killed = t.id in killed_ids
        is_elite_or_boss = t.tier in ('elite', 'boss')

        entry = {
            "id": t.id,
            "name": t.name,
            "tier": t.tier,
            "level": t.level,
            "avatar": t.avatar,
            "killed": killed,
        }

        # Enrich base_attributes with resistances from character_attributes
        def _get_full_attributes():
            attrs = dict(t.base_attributes) if t.base_attributes else {}
            try:
                resistances = _load_resistances_for_template(db, t.id)
                attrs.update(resistances)
            except Exception as e:
                logger.warning(f"Не удалось загрузить сопротивления для шаблона {t.id}: {e}")
            return attrs if attrs else None

        def _get_skills():
            return [
                {"skill_id": s.skill_id, "skill_name": skill_names.get(s.skill_id)}
                for s in t.skills
            ]

        def _get_loot():
            return [
                {
                    "item_id": le.item_id,
                    "item_name": item_names.get(le.item_id),
                    "drop_chance": le.drop_chance,
                    "min_quantity": le.min_quantity,
                    "max_quantity": le.max_quantity,
                }
                for le in t.loot_entries
            ]

        def _get_spawns():
            return [
                {"location_id": sl.location_id, "location_name": location_names.get(sl.location_id)}
                for sl in t.spawn_locations
            ]

        # Visibility rules:
        # Normal not killed: show description + attributes, hide skills/loot/spawns
        # Normal killed: show everything
        # Elite/Boss not killed: hide all except id/name/tier/level/avatar
        # Elite/Boss killed: show everything

        if killed:
            entry["description"] = t.description
            entry["base_attributes"] = _get_full_attributes()
            entry["skills"] = _get_skills()
            entry["loot_entries"] = _get_loot()
            entry["spawn_locations"] = _get_spawns()
        elif is_elite_or_boss:
            entry["description"] = None
            entry["base_attributes"] = None
            entry["skills"] = None
            entry["loot_entries"] = None
            entry["spawn_locations"] = None
        else:
            entry["description"] = t.description
            entry["base_attributes"] = _get_full_attributes()
            entry["skills"] = None
            entry["loot_entries"] = None
            entry["spawn_locations"] = None

        entries.append(entry)

    return {
        "entries": entries,
        "total": len(templates),
        "killed_count": len(killed_ids),
    }


# ========== Title CRUD + XP Rewards ==========


def _grant_title_xp(
    db: Session,
    character_id: int,
    passive_exp: int,
    active_exp: int,
    *,
    xp_multiplier: Optional[float],
):
    """
    Grant XP rewards for unlocking a title.
    Updates passive_experience and active_experience in character_attributes (shared DB).
    Checks for level-up based on new passive experience.

    FEAT-168 #6: `xp_multiplier` is **required** (keyword-only) and must already
    be resolved by the caller, before the transaction was opened — this function
    runs deep inside one and may not make a network call. `None` means «no book»
    and awards the base XP.
    """
    if passive_exp <= 0 and active_exp <= 0:
        return

    # FEAT-168 #6: книга опыта за титулы ускоряет только пассивный опыт;
    # активный опыт (очки навыков) книгами не ускоряется.
    passive_exp = multiply_xp(passive_exp, xp_multiplier)

    new_passive_xp = None
    try:
        row = db.execute(
            sa_text("SELECT passive_experience, active_experience FROM character_attributes WHERE character_id = :cid"),
            {"cid": character_id},
        ).fetchone()
        if row:
            current_passive = row[0] or 0
            current_active = row[1] or 0
            new_passive_xp = current_passive + passive_exp
            new_active_xp = current_active + active_exp
            db.execute(
                sa_text(
                    "UPDATE character_attributes "
                    "SET passive_experience = :pxp, active_experience = :axp "
                    "WHERE character_id = :cid"
                ),
                {"pxp": new_passive_xp, "axp": new_active_xp, "cid": character_id},
            )
            db.flush()
            logger.info(
                f"XP за титул начислен персонажу {character_id}: "
                f"passive +{passive_exp} (={new_passive_xp}), active +{active_exp} (={new_active_xp})"
            )
        else:
            logger.error(f"Атрибуты не найдены для персонажа {character_id} при начислении XP за титул")
    except Exception as e:
        logger.error(f"Ошибка при начислении XP за титул для персонажа {character_id}: {e}")

    # Check for level-up
    if new_passive_xp is not None and passive_exp > 0:
        check_and_update_level(db, character_id, new_passive_xp)


def add_passive_xp(db: Session, character_id: int, xp: int) -> Optional[int]:
    """FEAT-205 §3.6: add passive XP in the caller's transaction (no commit, no level check — the caller runs
    `check_and_update_level` after its commit). Returns the new total, None when the attributes row is missing.
    FEAT-241: the same amount of active XP comes with it (1:1)."""
    if xp <= 0:
        return None
    updated = db.execute(
        sa_text("UPDATE character_attributes SET passive_experience = COALESCE(passive_experience, 0) + :xp, "
                "active_experience = COALESCE(active_experience, 0) + :xp "
                "WHERE character_id = :cid"),
        {"xp": int(xp), "cid": int(character_id)},
    ).rowcount
    if not updated:
        return None
    row = db.execute(
        sa_text("SELECT passive_experience FROM character_attributes WHERE character_id = :cid"),
        {"cid": int(character_id)},
    ).first()
    return int(row[0] or 0) if row is not None else None


def create_title_full(db: Session, data):
    """Create title with all fields. Validates rarity enum."""
    rarity = getattr(data, "rarity", "common") or "common"
    if rarity not in ("common", "rare", "legendary"):
        raise ValueError("Редкость должна быть common, rare или legendary")

    conditions = None
    if data.conditions:
        conditions = [c.dict() if hasattr(c, "dict") else c for c in data.conditions]

    title = models.Title(
        name=data.name,
        description=data.description,
        rarity=rarity,
        conditions=conditions,
        icon=getattr(data, "icon", None),
        sort_order=getattr(data, "sort_order", 0) or 0,
        reward_passive_exp=getattr(data, "reward_passive_exp", 0) or 0,
        reward_active_exp=getattr(data, "reward_active_exp", 0) or 0,
    )
    db.add(title)
    db.commit()
    db.refresh(title)
    return title


def update_title_full(db: Session, title_id: int, data):
    """Update title fields. Purely cosmetic — no bonus recomputation needed."""
    title = db.query(models.Title).filter(models.Title.id_title == title_id).first()
    if not title:
        return None

    update_dict = data.dict(exclude_unset=True) if hasattr(data, "dict") else data

    # Apply updates
    for field, value in update_dict.items():
        if field == "conditions" and value is not None:
            value = [c.dict() if hasattr(c, "dict") else c for c in value]
        setattr(title, field, value)

    db.commit()
    db.refresh(title)
    return title


def delete_title_full(db: Session, title_id: int):
    """
    Delete title. Clear current_title_id for holders. Delete all character_titles
    records. Delete title. All in transaction.
    """
    title = db.query(models.Title).filter(models.Title.id_title == title_id).first()
    if not title:
        return False

    # Find all holders who have this as their active title and clear it
    active_holders = db.query(Character).filter(
        Character.current_title_id == title_id
    ).all()

    for holder in active_holders:
        holder.current_title_id = None

    db.flush()

    # Delete all character_titles records for this title
    db.query(models.CharacterTitle).filter(
        models.CharacterTitle.title_id == title_id
    ).delete(synchronize_session="fetch")

    # Delete the title
    db.delete(title)
    db.commit()
    return True


def grant_title(
    db: Session,
    character_id: int,
    title_id: int,
    xp_multiplier: Optional[float] = None,
):
    """
    Grant title to character with is_custom=True. Idempotent.
    Does NOT auto-set as active. Grants XP reward on first grant.

    FEAT-168 #6: `xp_multiplier` comes from the endpoint, resolved before any DB
    work. `None` = «no book» and awards the base XP; this function never makes a
    network call, so the check-and-insert below is one uninterrupted transaction.
    """
    title = db.query(models.Title).filter(models.Title.id_title == title_id).first()
    if not title:
        return None, "title_not_found"

    character = db.query(Character).filter(Character.id == character_id).first()
    if not character:
        return None, "character_not_found"

    # Check if already has the title
    existing = db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == character_id,
        models.CharacterTitle.title_id == title_id,
    ).first()
    if existing:
        return True, "already_has"

    ct = models.CharacterTitle(
        character_id=character_id,
        title_id=title_id,
        is_custom=True,
    )
    db.add(ct)
    try:
        db.flush()
    except IntegrityError:
        # Проигранная гонка: между проверкой выше и вставкой тот же титул выдал
        # другой запрос (двойной клик в админке, два автоисточника разом).
        # Первичный ключ character_titles ловит это за нас — отвечаем так же,
        # как при обычном повторе. Награда опытом НЕ выдаётся: flush падает до
        # неё, и откат снимает вставку целиком.
        db.rollback()
        logger.info(
            "Титул %s персонажу %s уже выдан параллельным запросом",
            title_id, character_id,
        )
        return True, "already_has"

    # Grant XP reward
    if title.reward_passive_exp > 0 or title.reward_active_exp > 0:
        _grant_title_xp(
            db, character_id, title.reward_passive_exp, title.reward_active_exp,
            xp_multiplier=xp_multiplier,
        )

    db.commit()

    # Log title grant
    try:
        create_character_log(
            db=db,
            character_id=character_id,
            event_type="title_granted",
            description=f"Получен титул: {title.name}",
            metadata={"title_id": title_id, "title_name": title.name},
        )
    except Exception as e:
        logger.warning(f"Failed to log title grant for character {character_id}: {e}")

    return True, "granted"


def revoke_title(db: Session, character_id: int, title_id: int):
    """
    Revoke title from character. If active title: clear current_title_id.
    Delete character_titles record.
    """
    ct = db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == character_id,
        models.CharacterTitle.title_id == title_id,
    ).first()
    if not ct:
        return False

    character = db.query(Character).filter(Character.id == character_id).first()
    if character and character.current_title_id == title_id:
        character.current_title_id = None

    db.delete(ct)
    db.commit()
    return True


def set_current_title_cosmetic(db: Session, character_id: int, title_id: int):
    """
    Set active title (purely cosmetic). Verify character owns the title.
    """
    character = db.query(Character).filter(Character.id == character_id).first()
    if not character:
        return None, "character_not_found"

    # Verify character owns the title
    ct = db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == character_id,
        models.CharacterTitle.title_id == title_id,
    ).first()
    if not ct:
        return None, "title_not_owned"

    new_title = db.query(models.Title).filter(models.Title.id_title == title_id).first()
    if not new_title:
        return None, "title_not_found"

    # Set new current_title_id
    character.current_title_id = title_id

    db.commit()
    db.refresh(character)
    return character, "ok"


def unset_current_title(db: Session, character_id: int):
    """Set current_title_id = NULL (purely cosmetic)."""
    character = db.query(Character).filter(Character.id == character_id).first()
    if not character:
        return None

    character.current_title_id = None
    db.commit()
    db.refresh(character)
    return character


def get_all_titles_admin(db: Session, page: int = 1, per_page: int = 20,
                         search: str = None, rarity: str = None):
    """Paginated list of titles with filters and holders_count."""
    from sqlalchemy import func as sa_func

    query = db.query(models.Title)

    if search:
        query = query.filter(models.Title.name.ilike(f"%{search}%"))
    if rarity:
        query = query.filter(models.Title.rarity == rarity)

    total = query.count()

    titles = query.order_by(models.Title.sort_order, models.Title.id_title).offset(
        (page - 1) * per_page
    ).limit(per_page).all()

    # Get holders count for each title
    title_ids = [t.id_title for t in titles]
    holders_counts = {}
    if title_ids:
        counts = db.query(
            models.CharacterTitle.title_id,
            sa_func.count(models.CharacterTitle.character_id),
        ).filter(
            models.CharacterTitle.title_id.in_(title_ids)
        ).group_by(models.CharacterTitle.title_id).all()
        holders_counts = {tid: cnt for tid, cnt in counts}

    items = []
    for t in titles:
        items.append({
            "id_title": t.id_title,
            "name": t.name,
            "description": t.description,
            "rarity": t.rarity,
            "conditions": t.conditions,
            "icon": t.icon,
            "sort_order": t.sort_order,
            "is_active": t.is_active,
            "reward_passive_exp": t.reward_passive_exp,
            "reward_active_exp": t.reward_active_exp,
            "created_at": t.created_at,
            "updated_at": t.updated_at,
            "holders_count": holders_counts.get(t.id_title, 0),
        })

    return items, total


def get_character_titles_with_progress(db: Session, character_id: int):
    """
    Return ALL active titles with progress info for the character.
    Queries character_cumulative_stats and character.level for progress computation.
    """
    # 1. Get all active titles
    all_titles = db.query(models.Title).filter(
        models.Title.is_active == True
    ).order_by(models.Title.sort_order, models.Title.id_title).all()

    if not all_titles:
        return []

    # 2. Get character's earned titles
    char_titles = db.query(models.CharacterTitle).filter(
        models.CharacterTitle.character_id == character_id
    ).all()
    char_titles_map = {ct.title_id: ct for ct in char_titles}

    # 3. Get cumulative stats for progress
    cumulative_row = db.execute(
        sa_text("SELECT * FROM character_cumulative_stats WHERE character_id = :cid"),
        {"cid": character_id},
    ).fetchone()

    cumulative_dict = {}
    if cumulative_row:
        row_map = dict(cumulative_row._mapping) if hasattr(cumulative_row, '_mapping') else dict(cumulative_row)
        for col_name, val in row_map.items():
            if col_name not in ("id", "character_id"):
                cumulative_dict[col_name] = val or 0

    # 4. Get character level
    character = db.query(Character).filter(Character.id == character_id).first()
    character_level = character.level if character else 1

    # 4.5. Fetch character attributes
    attrs_row = db.execute(
        sa_text("SELECT * FROM character_attributes WHERE character_id = :cid"),
        {"cid": character_id},
    ).fetchone()

    attrs_dict = {}
    if attrs_row:
        row_map = dict(attrs_row._mapping) if hasattr(attrs_row, '_mapping') else dict(attrs_row)
        for col_name, val in row_map.items():
            if col_name not in ("id", "character_id"):
                attrs_dict[col_name] = val or 0

    # 5. Merge titles with unlock status and progress
    result = []
    for title in all_titles:
        ct = char_titles_map.get(title.id_title)
        is_unlocked = ct is not None
        unlocked_at = ct.assigned_at if ct else None
        is_custom = ct.is_custom if ct else False

        # Compute progress for each condition
        progress = {}
        conditions = title.conditions if isinstance(title.conditions, list) else []
        for cond in conditions:
            cond_type = cond.get("type")
            stat_name = cond.get("stat")
            required_value = cond.get("value")

            if cond_type == "cumulative_stat" and stat_name:
                current_value = cumulative_dict.get(stat_name, 0)
                progress[stat_name] = {
                    "current": current_value,
                    "required": required_value,
                }
            elif cond_type == "attribute" and stat_name:
                current_value = attrs_dict.get(stat_name, 0)
                progress[stat_name] = {
                    "current": current_value,
                    "required": required_value,
                }
            elif cond_type == "character_level":
                progress["level"] = {
                    "current": character_level,
                    "required": required_value,
                }

        result.append({
            "id_title": title.id_title,
            "name": title.name,
            "description": title.description,
            "rarity": title.rarity,
            "conditions": conditions,
            "icon": title.icon,
            "reward_passive_exp": title.reward_passive_exp,
            "reward_active_exp": title.reward_active_exp,
            "is_unlocked": is_unlocked,
            "unlocked_at": unlocked_at,
            "is_custom": is_custom,
            "progress": progress,
        })

    return result


def _compare(current_value, operator: str, target_value) -> bool:
    """Compare values using the given operator."""
    try:
        current_value = float(current_value)
        target_value = float(target_value)
    except (TypeError, ValueError):
        return False

    if operator == ">=":
        return current_value >= target_value
    elif operator == "<=":
        return current_value <= target_value
    elif operator == "==":
        return current_value == target_value
    elif operator == ">":
        return current_value > target_value
    elif operator == "<":
        return current_value < target_value
    return False


def evaluate_titles(db: Session, character_id: int, xp_multiplier: Optional[float] = None):
    """Decide **and** grant in one call — the synchronous convenience wrapper.

    `async def` handlers should use the two halves instead
    (`find_unlockable_titles` + `grant_unlocked_titles`), so the XP-book lookup
    can be awaited between them and only when something actually unlocks.

    FEAT-168 #6: `xp_multiplier` is supplied by the caller; `None` = «no book»
    and awards the base XP. This function never makes a network call.
    """
    return grant_unlocked_titles(
        db, character_id, find_unlockable_titles(db, character_id),
        xp_multiplier=xp_multiplier,
    )


def find_unlockable_titles(db: Session, character_id: int):
    """Read-only phase: which active titles this character has just earned.

    Writes nothing, so a caller may await the XP-book lookup on its result and
    only pay for it when the list is non-empty (review #4).
    """
    # 1. Query all active titles not yet earned
    earned_ids_rows = db.query(models.CharacterTitle.title_id).filter(
        models.CharacterTitle.character_id == character_id
    ).all()
    earned_ids = {row[0] for row in earned_ids_rows}

    all_active_titles = db.query(models.Title).filter(
        models.Title.is_active == True
    ).all()

    unearned = [t for t in all_active_titles if t.id_title not in earned_ids]

    if not unearned:
        return []

    # 2. Fetch cumulative stats
    cumulative_row = db.execute(
        sa_text("SELECT * FROM character_cumulative_stats WHERE character_id = :cid"),
        {"cid": character_id},
    ).fetchone()

    cumulative_dict = {}
    if cumulative_row:
        row_map = dict(cumulative_row._mapping) if hasattr(cumulative_row, '_mapping') else dict(cumulative_row)
        for col_name, val in row_map.items():
            if col_name not in ("id", "character_id"):
                cumulative_dict[col_name] = val or 0

    # 3. Get character level
    character = db.query(Character).filter(Character.id == character_id).first()
    character_level = character.level if character else None

    # 3.5. Fetch character attributes
    attrs_row = db.execute(
        sa_text("SELECT * FROM character_attributes WHERE character_id = :cid"),
        {"cid": character_id},
    ).fetchone()

    attrs_dict = {}
    if attrs_row:
        row_map = dict(attrs_row._mapping) if hasattr(attrs_row, '_mapping') else dict(attrs_row)
        for col_name, val in row_map.items():
            if col_name not in ("id", "character_id"):
                attrs_dict[col_name] = val or 0

    # 4. Evaluate each title
    unlockable = []

    for title in unearned:
        conditions = title.conditions if isinstance(title.conditions, list) else []

        # Titles with no conditions should NOT auto-unlock
        if not conditions:
            continue

        # Skip admin_grant-only titles
        condition_types = {c.get("type") for c in conditions if isinstance(c, dict)}
        if condition_types == {"admin_grant"}:
            continue

        # AND logic: all conditions must be true
        all_met = True
        for cond in conditions:
            if not isinstance(cond, dict):
                all_met = False
                break

            ctype = cond.get("type")
            stat = cond.get("stat")
            operator = cond.get("operator", ">=")
            value = cond.get("value")

            if ctype == "cumulative_stat":
                if not stat:
                    all_met = False
                    break
                current = cumulative_dict.get(stat, 0)
                if not _compare(current, operator, value):
                    all_met = False
                    break
            elif ctype == "character_level":
                if character_level is None:
                    all_met = False
                    break
                if not _compare(character_level, operator, value):
                    all_met = False
                    break
            elif ctype == "attribute":
                if not stat:
                    all_met = False
                    break
                current = attrs_dict.get(stat, 0)
                if not _compare(current, operator, value):
                    all_met = False
                    break
            elif ctype == "admin_grant":
                all_met = False
                break
            else:
                # Unknown condition type
                all_met = False
                break

        if not all_met:
            continue

        unlockable.append(title)

    return unlockable


def title_reward_needs_the_book(candidates) -> bool:
    """True when at least one earned title carries passive XP.

    The signal a caller uses to decide whether the XP-book lookup is worth a
    network call at all — a title without a passive reward never needs one.
    """
    return any((t.reward_passive_exp or 0) > 0 for t in candidates or [])


def grant_unlocked_titles(
    db: Session,
    character_id: int,
    candidates,
    xp_multiplier: Optional[float] = None,
):
    """Write phase: grant the titles `find_unlockable_titles` selected.

    FEAT-168 #6: `xp_multiplier` comes from the caller (`None` = «no book»,
    base XP). No network call happens here — the duplicate re-check, the INSERT
    and the XP write share one transaction.
    """
    newly_unlocked = []

    for title in candidates or []:
        # Check race condition
        existing = db.query(models.CharacterTitle).filter(
            models.CharacterTitle.character_id == character_id,
            models.CharacterTitle.title_id == title.id_title,
        ).first()
        if existing:
            continue

        # Grant the title
        ct = models.CharacterTitle(
            character_id=character_id,
            title_id=title.id_title,
            is_custom=False,
        )
        db.add(ct)
        db.flush()

        # Grant XP reward
        if title.reward_passive_exp > 0 or title.reward_active_exp > 0:
            _grant_title_xp(
                db, character_id, title.reward_passive_exp, title.reward_active_exp,
                xp_multiplier=xp_multiplier,
            )

        newly_unlocked.append({
            "id_title": title.id_title,
            "name": title.name,
        })

        logger.info(
            f"Титул '{title.name}' (id={title.id_title}) автоматически разблокирован "
            f"для персонажа {character_id}"
        )

    if newly_unlocked:
        db.commit()

        # Log each auto-granted title
        for unlocked in newly_unlocked:
            try:
                create_character_log(
                    db=db,
                    character_id=character_id,
                    event_type="title_granted",
                    description=f"Получен титул: {unlocked['name']}",
                    metadata={"title_id": unlocked["id_title"], "title_name": unlocked["name"]},
                )
            except Exception as e:
                logger.warning(f"Failed to log auto-granted title for character {character_id}: {e}")

    return newly_unlocked


# ============================================================
# Character Logs & Post History (FEAT-095)
# ============================================================

def create_character_log(db: Session, character_id: int, event_type: str, description: str, metadata=None):
    """
    Creates a CharacterLog entry for the given character.
    Returns the created log ORM object.
    """
    log_entry = CharacterLog(
        character_id=character_id,
        event_type=event_type,
        description=description,
        metadata_=metadata,
    )
    db.add(log_entry)
    db.commit()
    db.refresh(log_entry)
    return log_entry


def get_character_logs(db: Session, character_id: int, limit: int = 50, offset: int = 0, event_type: str = None):
    """
    Returns paginated character logs ordered by created_at DESC.
    If event_type is provided, filters by it.
    Returns (logs_list, total_count).
    """
    query = db.query(CharacterLog).filter(CharacterLog.character_id == character_id)
    if event_type:
        query = query.filter(CharacterLog.event_type == event_type)

    total = query.count()
    logs = query.order_by(CharacterLog.created_at.desc()).offset(offset).limit(limit).all()
    return logs, total


def get_character_post_history(db: Session, character_id: int):
    """
    Raw SQL query on the shared 'posts' table with JOIN on 'Locations' to get location names.
    Returns list of dicts with post data including computed char_count and xp_earned.
    """
    sql = sa_text("""
        SELECT p.id, p.character_id, p.location_id, L.name AS location_name,
               p.content, p.created_at
        FROM posts p
        JOIN Locations L ON L.id = p.location_id
        WHERE p.character_id = :cid
        ORDER BY p.created_at DESC
    """)
    rows = db.execute(sql, {"cid": character_id}).fetchall()

    result = []
    for row in rows:
        content = row[4] or ""
        plain_text = re.sub(r'<[^>]*>', '', content).strip()
        char_count = len(plain_text)
        xp_earned = math.floor(char_count / 100 + 0.5) if char_count >= 300 else 0

        result.append({
            "id": row[0],
            "character_id": row[1],
            "location_id": row[2],
            "location_name": row[3] or "",
            "content": content,
            "char_count": char_count,
            "xp_earned": xp_earned,
            "created_at": row[5],
        })

    return result


# ============================================================
# Teleport (FEAT-123) — Teleport Master NPC
# ============================================================

TELEPORT_COOLDOWN = timedelta(hours=24)
TELEPORT_ROLE = "teleport_master"


def _get_location_name(db: Session, location_id):
    if location_id is None:
        return None
    row = db.execute(
        sa_text("SELECT name FROM Locations WHERE id = :lid"),
        {"lid": location_id},
    ).fetchone()
    return row[0] if row else None


def _is_teleport_master(npc):
    return bool(npc and npc.is_npc and (npc.npc_role or "") == TELEPORT_ROLE)


def list_teleport_options_for_npc(db: Session, source_npc_id: int):
    """Return enriched teleport options from the given source teleport-master NPC.

    Filters out broken links: target NPC missing, role no longer teleport_master,
    or target NPC has no current_location_id. Returns None if source is not a
    valid teleport master (so callers can return 404).
    """
    source = db.query(Character).filter(Character.id == source_npc_id).first()
    if not _is_teleport_master(source):
        return None

    links = db.query(TeleportLink).filter(TeleportLink.from_npc_id == source_npc_id).all()
    options = []
    for link in links:
        target = db.query(Character).filter(Character.id == link.to_npc_id).first()
        if not _is_teleport_master(target):
            continue
        if target.current_location_id is None:
            continue
        options.append({
            "link_id": link.id,
            "to_npc_id": target.id,
            "to_npc_name": target.name,
            "to_location_id": target.current_location_id,
            "to_location_name": _get_location_name(db, target.current_location_id),
            "cost_gold": link.cost_gold,
        })
    return options


def teleport_lock_reasons(db: Session, character_id: int, source_npc_id: int, options: list):
    """FEAT-197: fill ``locked_reason`` of every option (link gate) for the character and return the NPC-level
    gate text (None = open). The region is the source NPC's region."""
    import reputation_crud  # local: reputation_crud imports economy modules that import crud

    source = db.query(Character).filter(Character.id == source_npc_id).first()
    region_id = reputation_crud.location_region(db, source.current_location_id) if source else None
    npc_locked = reputation_crud.npc_gate_failure(db, character_id, source_npc_id, region_id)
    tiers = {link.id: link.min_reputation_tier for link in
             db.query(TeleportLink).filter(TeleportLink.from_npc_id == source_npc_id).all()}
    import faction_territory  # local: FEAT-207 closed faction territories
    ch = db.query(Character).filter(Character.id == character_id).first()
    for opt in options:
        opt["locked_reason"] = reputation_crud.gate_failure(db, character_id, region_id, tiers.get(opt["link_id"]))
        if not opt["locked_reason"] and ch is not None:
            opt["locked_reason"] = faction_territory.location_refusal(db, ch, opt.get("to_location_id"))
    return npc_locked


def get_cooldown_seconds_remaining(character) -> int:
    if character.last_teleport_at is None:
        return 0
    elapsed = datetime.utcnow() - character.last_teleport_at
    remaining = TELEPORT_COOLDOWN - elapsed
    if remaining.total_seconds() <= 0:
        return 0
    return int(remaining.total_seconds())


def execute_teleport(db: Session, user_id: int, source_npc_id: int, link_id: int):
    """Atomic teleport flow per FEAT-123 §3.6.

    Raises HTTPException with appropriate status on validation failure.
    Returns dict on success.
    """
    user_row = db.execute(
        sa_text("SELECT current_character FROM users WHERE id = :uid"),  # столбец в users называется current_character
        {"uid": user_id},
    ).fetchone()
    if not user_row or user_row[0] is None:
        raise HTTPException(status_code=404, detail="Активный персонаж не выбран")

    character_id = user_row[0]
    character = (
        db.query(Character)
        .filter(Character.id == character_id)
        .with_for_update()
        .first()
    )
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    # FEAT-175: no teleport while in a dungeon run or knocked out.
    lock_text = activity_lock.lock_message(activity_lock.lock_for_character(character))
    if lock_text:
        raise HTTPException(status_code=409, detail=lock_text)

    source = db.query(Character).filter(Character.id == source_npc_id).first()
    if not source or not source.is_npc:
        raise HTTPException(status_code=404, detail="NPC не найден")
    if (source.npc_role or "") != TELEPORT_ROLE:
        raise HTTPException(status_code=422, detail="NPC не является Мастером Телепорта")
    if character.current_location_id != source.current_location_id:
        raise HTTPException(
            status_code=422,
            detail="Вы должны находиться в локации с этим NPC",
        )

    link = db.query(TeleportLink).filter(TeleportLink.id == link_id).first()
    if not link or link.from_npc_id != source_npc_id:
        raise HTTPException(status_code=404, detail="Связь телепорта не найдена")

    target = db.query(Character).filter(Character.id == link.to_npc_id).first()
    if not target or (target.npc_role or "") != TELEPORT_ROLE or target.current_location_id is None:
        raise HTTPException(status_code=422, detail="Связь телепорта недействительна")

    # FEAT-213 G3: never onto a ship's deck or into a sea zone (a back door onto a ship at sea)
    import sea_crud  # local: sea_crud imports crud lazily itself
    sea_refusal = sea_crud.teleport_target_refusal(db, target.current_location_id)
    if sea_refusal:
        raise HTTPException(status_code=409, detail=sea_refusal)

    # FEAT-197: reputation gates in the source NPC's region (the NPC itself, then the link)
    import reputation_crud  # local: avoids an import cycle through the economy modules
    rep_region = reputation_crud.location_region(db, source.current_location_id)
    rep_locked = (reputation_crud.npc_gate_failure(db, character.id, source.id, rep_region)
                  or reputation_crud.gate_failure(db, character.id, rep_region, link.min_reputation_tier))
    if rep_locked:
        raise HTTPException(status_code=403, detail=rep_locked)

    # FEAT-207: a closed faction territory at the target (before any charge)
    import faction_territory  # local: faction modules import this module lazily
    faction_refusal = faction_territory.location_refusal(db, character, target.current_location_id)
    if faction_refusal:
        raise HTTPException(status_code=403, detail=faction_refusal)

    cooldown = get_cooldown_seconds_remaining(character)
    if cooldown > 0:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "cooldown_active",
                "message": "Телепорт ещё на перезарядке",
                "cooldown_seconds_remaining": cooldown,
            },
        )

    balance = character.currency_balance or 0

    def _insufficient(current_balance: int) -> HTTPException:
        return HTTPException(
            status_code=402,
            detail={
                "error": "insufficient_gold",
                "message": insufficient_funds_message(db),
                "required": link.cost_gold,
                "balance": current_balance,
            },
        )

    if balance < link.cost_gold:
        raise _insufficient(balance)

    # FEAT-181 C4: the fare goes to the treasury of the source NPC's region. The character
    # row is already locked above; the posting's conditional debit is the final guard.
    try:
        econ_ledger.post_operation(
            db,
            op_type=econ_core.OP_TELEPORT,
            legs=[econ_ledger.Leg(econ_ledger.AccountRef.character(character.id),
                                  payer_account(db, source.current_location_id), int(link.cost_gold or 0))],
            source_service=ECON_SOURCE_SERVICE,
            location_id=source.current_location_id,
            metadata={"link_id": link.id, "from_npc_id": source.id, "to_npc_id": target.id},
        )
    except econ_ledger.InsufficientFunds:
        db.rollback()
        raise _insufficient(balance)

    # FEAT-162 task #6: remember where the character is leaving FROM — the
    # cleanup below must be told the *pre*-teleport location, and the field is
    # about to be overwritten.
    previous_location_id = character.current_location_id

    character.current_location_id = target.current_location_id
    location_events.tag_move(db, character.id, kind=location_events.KIND_TELEPORT)  # FEAT-250
    character.house_room_id = None  # FEAT-180 stage 7: out of any house
    character.last_teleport_at = datetime.utcnow()
    db.flush()

    # FEAT-198 (user decision 4): the teleport master counts as entering — guards there stop a wanted / outlaw
    # character, in the same commit as the arrival.
    import law_crud  # local: law_crud imports this module lazily itself
    encounter = None
    slipped = False
    if previous_location_id is None or int(previous_location_id) != int(target.current_location_id):
        entry = law_crud.check_entry(db, character, int(target.current_location_id), "teleport",
                                     from_location_id=previous_location_id)
        encounter, slipped = entry.encounter, entry.slipped  # FEAT-203: the detection roll applies to a teleport

    location_name = _get_location_name(db, character.current_location_id)

    db.commit()
    db.refresh(character)

    # FEAT-162 task #6 — the shared "a character left a location" cleanup
    # (expire action gates + gate requests + party prune). Before this, the
    # Teleport Master left open gates behind permanently, so a teleported
    # character could still be attacked in — and attack from — a location they
    # had left.
    #
    # Deliberately best-effort and AFTER the commit, unlike the admin teleport
    # which aborts on a cleanup failure (§3.5): this function is sync, held a
    # `with_for_update` lock we must not carry across an HTTP call, and has
    # already charged the player gold, so it cannot abort. The trade-off is a
    # millisecond-wide window where the old gates are still live — replacing a
    # permanent leak. The helper never raises.
    if previous_location_id is not None and previous_location_id != character.current_location_id:
        locations_client.notify_character_left_location_sync(
            character.id, previous_location_id,
        )

    encounter_out = None
    if encounter is not None:
        try:
            encounter_out = law_crud.encounter_out(db, encounter)
        except Exception:  # committed already: the lock reason in /users/me still opens the guard window
            logger.exception("law encounter %s: teleport response failed", encounter.id)

    return {
        "new_location_id": character.current_location_id,
        "new_location_name": location_name,
        "currency_balance": character.currency_balance,
        "last_teleport_at": character.last_teleport_at,
        "law_encounter": encounter_out,
        "law_encounter_id": int(encounter.id) if encounter is not None else None,  # not in TeleportResult
        "law_slipped": bool(slipped),
        "character_id": int(character.id),  # not in TeleportResult (the slip notice after the commit)
    }


def create_teleport_link(db: Session, data):
    """Create one or two teleport_links rows in a single transaction."""
    if data.from_npc_id == data.to_npc_id:
        raise HTTPException(status_code=422, detail="Нельзя создать связь NPC с самим собой")

    src = db.query(Character).filter(Character.id == data.from_npc_id).first()
    dst = db.query(Character).filter(Character.id == data.to_npc_id).first()
    if not src or not dst:
        raise HTTPException(status_code=404, detail="NPC не найден")
    if not _is_teleport_master(src) or not _is_teleport_master(dst):
        raise HTTPException(
            status_code=422,
            detail="Оба NPC должны иметь роль Мастера Телепорта",
        )

    # FEAT-213 G3: a teleport target can't be a ship's deck or a sea zone (both ends when bidirectional)
    import sea_crud  # local: sea_crud imports crud lazily itself
    targets = [dst] + ([src] if data.bidirectional else [])
    for npc in targets:
        sea_refusal = sea_crud.teleport_target_refusal(db, npc.current_location_id)
        if sea_refusal:
            raise HTTPException(status_code=422, detail=f"«{npc.name}»: {sea_refusal}")

    created = []
    try:
        forward = TeleportLink(
            from_npc_id=data.from_npc_id,
            to_npc_id=data.to_npc_id,
            cost_gold=data.cost_gold,
            min_reputation_tier=getattr(data, "min_reputation_tier", None),
        )
        db.add(forward)
        db.flush()
        created.append(forward)

        if data.bidirectional:
            reverse = TeleportLink(
                from_npc_id=data.to_npc_id,
                to_npc_id=data.from_npc_id,
                cost_gold=data.cost_gold,
                min_reputation_tier=getattr(data, "min_reputation_tier", None),
            )
            db.add(reverse)
            db.flush()
            created.append(reverse)

        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Такая связь телепорта уже существует")

    for row in created:
        db.refresh(row)
    return created


def update_teleport_link_cost(db: Session, link_id: int, cost_gold, *, min_reputation_tier=None,
                              set_tier: bool = False):
    """Update the fare (when not None) and, with ``set_tier``, the FEAT-197 reputation gate (None clears it)."""
    link = db.query(TeleportLink).filter(TeleportLink.id == link_id).first()
    if not link:
        raise HTTPException(status_code=404, detail="Связь телепорта не найдена")
    if cost_gold is not None:
        link.cost_gold = cost_gold
    if set_tier:
        link.min_reputation_tier = min_reputation_tier
    try:
        db.commit()
        db.refresh(link)
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Failed to update teleport link {link_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при обновлении связи телепорта")
    return link


def delete_teleport_link(db: Session, link_id: int, delete_reverse: bool = True):
    link = db.query(TeleportLink).filter(TeleportLink.id == link_id).first()
    if not link:
        raise HTTPException(status_code=404, detail="Связь телепорта не найдена")

    from_id, to_id = link.from_npc_id, link.to_npc_id
    db.delete(link)

    if delete_reverse:
        reverse = db.query(TeleportLink).filter(
            TeleportLink.from_npc_id == to_id,
            TeleportLink.to_npc_id == from_id,
        ).first()
        if reverse:
            db.delete(reverse)

    try:
        db.commit()
    except SQLAlchemyError as e:
        db.rollback()
        logger.error(f"Failed to delete teleport link {link_id}: {e}")
        raise HTTPException(status_code=500, detail="Ошибка при удалении связи телепорта")


def list_teleport_links_by_npc(db: Session, npc_id: int):
    return db.query(TeleportLink).filter(TeleportLink.from_npc_id == npc_id).all()


def purge_teleport_links_for_npc(db: Session, npc_id: int):
    """Delete every link where this NPC is an endpoint. Caller is responsible for commit."""
    db.query(TeleportLink).filter(
        (TeleportLink.from_npc_id == npc_id) | (TeleportLink.to_npc_id == npc_id)
    ).delete(synchronize_session=False)


# The home «Символов за сутки» board counts the current calendar day in Kyiv (the project's day, like the daily
# activities): at 00:00 Kyiv time everybody starts again from zero instead of a rolling 24h window.
LEADERBOARD_DAY_TZ = "Europe/Kyiv"


def kyiv_day_start_utc(now=None):
    """Start of today's Kyiv calendar day as a naive UTC datetime (character_logs.created_at is naive UTC).
    DST-aware: 22:00 UTC in winter, 21:00 UTC in summer."""
    from datetime import datetime, time, timezone
    from zoneinfo import ZoneInfo

    tz = ZoneInfo(LEADERBOARD_DAY_TZ)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local_midnight = datetime.combine(now.astimezone(tz).date(), time.min, tzinfo=tz)
    return local_midnight.astimezone(timezone.utc).replace(tzinfo=None)


def get_home_leaderboards(db: Session, limit: int = 3, now=None) -> dict:
    """
    Top-N players for the home-page mini-stats block, three boards:
      - symbols_daily: characters written in roleplay posts today (Kyiv calendar day, reset at 00:00 Kyiv)
        (summed from character_logs.metadata.char_count, event_type='rp_post').
      - pvp: PvP wins all-time (character_cumulative_stats.pvp_wins).
      - pve: PvE points all-time = sum of defeated mob levels
        (character_cumulative_stats.pve_points).

    NPCs are excluded. Rows with a zero/empty value are omitted so the board only
    shows real activity. character_cumulative_stats is owned by
    character-attributes-service but lives in the same MySQL DB — read directly
    here to keep this a single query per board (no cross-service HTTP fan-out).
    """
    # 1. Symbols written since 00:00 Kyiv today. Portable SQL (runs on MySQL prod and
    #    SQLite tests): `json_extract` + `+ 0` coerces the JSON number in both
    #    dialects; the window bound is passed as a param (assumes app and DB
    #    share a clock — both run UTC in this deployment).

    since = kyiv_day_start_utc(now)
    symbols_rows = db.execute(
        sa_text("""
            SELECT cl.character_id,
                   c.name,
                   c.avatar,
                   SUM(json_extract(cl.metadata, '$.char_count') + 0) AS value
            FROM character_logs cl
            JOIN characters c ON c.id = cl.character_id
            WHERE cl.event_type = 'rp_post'
              AND cl.created_at >= :since
              AND c.is_npc = 0
            GROUP BY cl.character_id, c.name, c.avatar
            HAVING value > 0
            ORDER BY value DESC
            LIMIT :limit
        """),
        {"since": since, "limit": limit},
    ).fetchall()

    def _stat_board(metric_column: str):
        # metric_column is a fixed literal (not user input) — safe to interpolate.
        return db.execute(
            sa_text(f"""
                SELECT s.character_id, c.name, c.avatar, s.{metric_column} AS value
                FROM character_cumulative_stats s
                JOIN characters c ON c.id = s.character_id
                WHERE c.is_npc = 0 AND s.{metric_column} > 0
                ORDER BY s.{metric_column} DESC
                LIMIT :limit
            """),
            {"limit": limit},
        ).fetchall()

    pvp_rows = _stat_board("pvp_wins")
    pve_rows = _stat_board("pve_points")

    def _to_entries(rows):
        return [
            {
                "character_id": r[0],
                "name": r[1],
                "avatar": r[2] or "",
                "value": int(r[3] or 0),
            }
            for r in rows
        ]

    return {
        "symbols_daily": _to_entries(symbols_rows),
        "pvp": _to_entries(pvp_rows),
        "pve": _to_entries(pve_rows),
    }


# ============================================================
# FEAT-162 — admin teleport: the single local transaction
# ============================================================


# FEAT-250: apply_admin_move event_type -> movement-feed kind (anything else is a teleport)
ADMIN_MOVE_FEED_KINDS = {
    "jail": location_events.KIND_JAIL,
    "law_flee": location_events.KIND_FLEE,
    "faction_eject": location_events.KIND_EJECT,
}


def apply_admin_move(
    db: Session,
    *,
    character_id: int,
    from_location_id,
    from_location_name,
    to_location_id: int,
    to_location_name,
    admin_user_id: Optional[int] = None,
    admin_username: Optional[str] = None,
    gathering_cancelled: bool = False,
    event_type: str = "admin_teleport",
    description: Optional[str] = None,
    house_room_id: Optional[int] = None,
    commit: bool = True,
):
    """Write the move itself — location, cooldown and audit row — in ONE commit.

    FEAT-198: with commit=False the writes are only flushed, so a caller (the forced move to jail, the move back
    after a successful flee) can add its own writes to the same transaction and commit them together.

    FEAT-180 stage 6b: a home teleport scroll moves the same way, logged with
    `event_type="home_teleport"`, its own description and no admin fields.

    Called only after every cleanup has already succeeded (FEAT-162 §3.3), so
    a failure here leaves the character where they were, with their gates
    already expired: the harmless "left and came back" state. The three writes
    share a single transaction on purpose — a half-written move (moved but not
    logged, or logged but not moved) would be worse than no move at all.

    `create_character_log` is NOT reused here: it commits on its own, which
    would split this into two transactions.
    """
    character = (
        db.query(Character)
        .filter(Character.id == character_id)
        .with_for_update()
        .first()
    )
    if not character:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    character.current_location_id = to_location_id
    # FEAT-250: admin / home scroll / NPC teleports read as a teleport in the movement feed
    location_events.tag_move(db, character.id, kind=ADMIN_MOVE_FEED_KINDS.get(event_type, location_events.KIND_TELEPORT))
    # FEAT-180 stage 7: out of any house; a home teleport puts it straight into the circle room.
    character.house_room_id = house_room_id
    # Перенос не должен наказывать игрока невозможностью ходить дальше.
    character.travel_cooldown_until = None

    metadata = {
        "from_location_id": from_location_id,
        "from_location_name": from_location_name,
        "to_location_id": to_location_id,
        "to_location_name": to_location_name,
        "gathering_cancelled": gathering_cancelled,
    }
    if event_type == "admin_teleport":
        metadata.update(admin_user_id=admin_user_id, admin_username=admin_username, admin_action=True)
    db.add(CharacterLog(
        character_id=character_id,
        event_type=event_type,
        description=description or (
            f"Перенесён администратором: «{from_location_name or '—'}» "
            f"→ «{to_location_name or '—'}»"
        ),
        metadata_=metadata,
    ))

    if not commit:
        db.flush()
        return character
    db.commit()
    db.refresh(character)
    return character


# --------------------------------------------------------------------
# Site-wide header search (public, light): player characters by name
# --------------------------------------------------------------------
CHARACTER_SEARCH_LIMIT = 8
SEARCH_LIKE_ESCAPE = "!"


def search_like_patterns(q: str):
    """(prefix, contains) LIKE patterns for `q` with `%`, `_` and the escape char itself escaped."""
    esc = SEARCH_LIKE_ESCAPE
    safe = q.replace(esc, esc + esc).replace("%", esc + "%").replace("_", esc + "_")
    return f"{safe}%", f"%{safe}%"


def search_player_characters(db: Session, q: str, limit: int = CHARACTER_SEARCH_LIMIT) -> list:
    """Player characters (never NPCs or mobs — both are `is_npc`) whose name contains `q`, prefix matches first.

    Only the public card line: id, name, avatar, level, race / subrace / class names. One query, no outbound calls.
    """
    from sqlalchemy import func
    prefix, contains = search_like_patterns(q)
    rows = (
        db.query(
            models.Character.id, models.Character.name, models.Character.avatar, models.Character.level,
            models.Race.name, models.Subrace.name, models.Class.name,
        )
        .outerjoin(models.Race, models.Race.id_race == models.Character.id_race)
        .outerjoin(models.Subrace, models.Subrace.id_subrace == models.Character.id_subrace)
        .outerjoin(models.Class, models.Class.id_class == models.Character.id_class)
        .filter(models.Character.is_npc == False)  # noqa: E712
        .filter(models.Character.name.ilike(contains, escape=SEARCH_LIKE_ESCAPE))
        .order_by(
            func.lower(models.Character.name).like(prefix.lower(), escape=SEARCH_LIKE_ESCAPE).desc(),
            models.Character.name.asc(),
            models.Character.id.asc(),
        )
        .limit(limit)
        .all()
    )
    return [
        {
            "id": int(cid), "name": name, "avatar": avatar, "level": level,
            "race_name": race, "subrace_name": subrace, "class_name": cls,
        }
        for cid, name, avatar, level, race, subrace, cls in rows
    ]
