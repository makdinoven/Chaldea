from typing import List, Optional

from fastapi import BackgroundTasks, FastAPI, Depends, HTTPException, status, APIRouter, Query, Request
from fastapi.security import OAuth2PasswordBearer
from pydantic import BaseModel, Field
import models
import schemas
from crud import (
    create_user, get_user_by_email, get_user_by_username, authenticate_user,
    get_effective_permissions, require_permission, require_admin, is_admin, is_admin_or_moderator,
    get_all_frames, get_all_backgrounds, get_user_unlocked_frames, get_user_unlocked_backgrounds,
    user_can_equip_frame, user_can_equip_background, get_frame_by_slug, get_background_by_slug,
    get_frame_by_id, get_background_by_id, create_frame, update_frame, delete_frame,
    create_background, update_background, delete_background, grant_cosmetic_to_user,
)
from auth import *
from auth import SECRET_KEY, ALGORITHM, verify_internal_token
from auth import (
    AuthContext, authenticate_access_token, get_current_auth, issue_token_pair,
    user_from_payload,
)
import sessions as session_store
from crud import pwd_context
from database import SessionLocal, engine, get_db
from jose import JWTError, jwt
import os
from fastapi.middleware.cors import CORSMiddleware
from producer import send_notification_event, send_social_notification
import httpx
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from datetime import datetime, timedelta
import bleach
import re
import asyncio
import json
import logging

logger = logging.getLogger(__name__)

ALLOWED_TAGS = [
    "p", "br", "strong", "em", "u", "s",
    "h1", "h2", "h3",
    "ul", "ol", "li",
    "blockquote",
    "a", "img", "span", "mark",
    "figure", "div",
    "pre", "code",
]

ALLOWED_ATTRIBUTES = {
    "a": ["href", "target", "rel", "class"],
    "img": ["src", "alt", "class", "width", "height"],
    "span": ["style", "class"],
    "mark": ["style", "data-color", "class"],
    "figure": ["data-type", "data-align", "style", "class"],
    "div": ["style", "class", "data-node-view-wrapper"],
    "p": ["style", "class"],
    "h1": ["style", "class"],
    "h2": ["style", "class"],
    "h3": ["style", "class"],
}

ALLOWED_CSS_PROPERTIES = [
    "color", "background-color", "text-align", "width",
    "max-width", "display",
    "margin", "margin-top", "margin-bottom", "margin-left", "margin-right",
    "padding", "padding-top", "padding-bottom", "padding-left", "padding-right",
]

from bleach.css_sanitizer import CSSSanitizer

_css_sanitizer = CSSSanitizer(allowed_css_properties=ALLOWED_CSS_PROPERTIES)

def sanitize_html(html: str) -> str:
    """Sanitize HTML content, allowing safe tags and styles from WYSIWYG editor."""
    return bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRIBUTES,
        css_sanitizer=_css_sanitizer,
        strip=True,
    )

app = FastAPI()

cors_origins = os.environ.get("CORS_ORIGINS", "*").split(",")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

router = APIRouter(prefix="/users")

CHARACTER_SERVICE_URL = os.getenv("CHARACTER_SERVICE_URL", "http://character-service:8005")
LOCATION_SERVICE_URL = os.getenv("LOCATION_SERVICE_URL", "http://locations-service:8006")


def _internal_token_headers() -> dict:
    """Заголовок для обращений во внутренние двойники соседних сервисов.

    FEAT-171 C4i: `/users/me` и `/users/{id}/profile` собираются из
    `short_info` персонажа, а публичный `short_info` теряет `currency_balance`.
    Баланс остаётся только во внутреннем двойнике, поэтому user-service ходит
    туда с X-Internal-Token. Токен читается из окружения в момент вызова.
    """
    return {"X-Internal-Token": os.environ.get("INTERNAL_SERVICE_TOKEN", "")}

# Optional OAuth2 scheme that doesn't raise 401 when no token is present
optional_oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login", auto_error=False)


def get_optional_user(
    db: Session = Depends(get_db),
    token: Optional[str] = Depends(optional_oauth2_scheme),
):
    """Returns current user if valid token provided, None otherwise."""
    if token is None:
        return None
    # Same checks as get_current_user (incl. revoked sessions): a token of a
    # logged-out session must not keep identifying its owner here either.
    try:
        return authenticate_access_token(db, token).user
    except HTTPException:
        return None


# ==================== PRIVILEGED-VIEWER RULE (FEAT-171 §5 #4/#5) ====================
# Локальный аналог `visibility.can_view_private` из character-/inventory-/
# character-attributes-/skills-service: привилегированный зритель — это роль
# admin/moderator **и** конкретное разрешение. Проверять одну роль мало:
# у модератора разрешение может быть отозвано через `user_permissions`, и
# тогда он получает 403 на `/characters/{id}/full_profile`, но раньше всё
# равно видел золото здесь.
PRIVILEGED_ROLES = ("admin", "moderator")
CHARACTER_PRIVATE_PERMISSION = "characters:read"   # приватный слой персонажа
USER_PRIVATE_PERMISSION = "users:read"             # персональные данные учётки


def _is_privileged_viewer(db: Session, user, permission: str) -> bool:
    """True, если `user` — админ/модератор И у него есть `permission`."""
    if user is None:
        return False
    if not is_admin_or_moderator(db, user):
        return False
    return permission in get_effective_permissions(db, user)


# ==================== PRIVACY / AUDIENCE RULES ====================
# One audience rule for every privacy setting (wall view/post, friends list):
#   owner        -> always allowed
#   'all'        -> anyone, including anonymous viewers
#   'friends'    -> viewer has an ACCEPTED friendship with the owner (either direction)
#   'nobody'     -> owner only
# There is deliberately no admin/moderator bypass.
AUDIENCE_ALL = "all"
AUDIENCE_FRIENDS = "friends"
AUDIENCE_NOBODY = "nobody"
AUDIENCE_VALUES = (AUDIENCE_ALL, AUDIENCE_FRIENDS, AUDIENCE_NOBODY)
FRIEND_REQUEST_PRIVACY_VALUES = (AUDIENCE_ALL, AUDIENCE_NOBODY)
PRIVACY_AUDIENCE_FIELDS = ("message_privacy", "wall_view_privacy", "wall_post_privacy", "friends_list_privacy")

PRIVACY_INVALID_VALUE_DETAIL = "Недопустимое значение настройки приватности"
WALL_HIDDEN_DETAIL = "Пользователь скрыл свою стену"
WALL_POST_BLOCKED_DETAIL = "Вы не можете писать на стене этого пользователя"
WALL_POST_RESTRICTED_DETAIL = "Пользователь ограничил записи на своей стене"
FRIENDS_HIDDEN_DETAIL = "Пользователь скрыл список друзей"
FRIEND_REQUEST_BLOCKED_DETAIL = "Нельзя отправить заявку этому пользователю"
FRIEND_REQUEST_DISABLED_DETAIL = "Пользователь не принимает заявки в друзья"

SITE_BACKGROUND_URL_MAX_LENGTH = 512
SITE_BACKGROUND_URL_SCHEMES = ("http://", "https://")
# Characters that could break out of a CSS `url(...)` / HTML attribute context.
_SITE_BACKGROUND_URL_FORBIDDEN = re.compile(r"[\s\"'()<>\\]")


def _are_friends(db: Session, user_a_id: int, user_b_id: int) -> bool:
    """True if the two users have an accepted friendship (either direction)."""
    return db.query(models.Friendship.id).filter(
        models.Friendship.status == "accepted",
        (
            (models.Friendship.user_id == user_a_id) &
            (models.Friendship.friend_id == user_b_id)
        ) | (
            (models.Friendship.user_id == user_b_id) &
            (models.Friendship.friend_id == user_a_id)
        ),
    ).first() is not None


def _has_block_between(db: Session, user_a_id: int, user_b_id: int) -> bool:
    """True if either user has blocked the other."""
    return db.query(models.UserBlock.id).filter(
        (
            (models.UserBlock.user_id == user_a_id) &
            (models.UserBlock.blocked_user_id == user_b_id)
        ) | (
            (models.UserBlock.user_id == user_b_id) &
            (models.UserBlock.blocked_user_id == user_a_id)
        ),
    ).first() is not None


def _audience_allows(db: Session, owner, viewer, setting: Optional[str]) -> bool:
    """Apply the audience rule of one privacy setting of `owner` to `viewer` (may be None)."""
    if viewer is not None and viewer.id == owner.id:
        return True
    value = setting or AUDIENCE_ALL
    if value == AUDIENCE_ALL:
        return True
    if value == AUDIENCE_FRIENDS:
        return viewer is not None and _are_friends(db, owner.id, viewer.id)
    # 'nobody' and any unexpected value: owner only (fail closed)
    return False


def _shows_online_to(user, viewer) -> bool:
    """Whether `user`'s online status / last_active_at may be shown to `viewer`."""
    if viewer is not None and viewer.id == user.id:
        return True
    return user.show_online is not False


def _visible_last_active_at(user, viewer):
    return user.last_active_at if _shows_online_to(user, viewer) else None


def _can_post_on_wall(db: Session, owner, viewer) -> bool:
    if viewer is None:
        return False
    if viewer.id == owner.id:
        return True
    if _has_block_between(db, owner.id, viewer.id):
        return False
    return _audience_allows(db, owner, viewer, owner.wall_post_privacy)


def _can_send_friend_request(db: Session, owner, viewer) -> bool:
    if viewer is None or viewer.id == owner.id:
        return False
    if (owner.friend_request_privacy or AUDIENCE_ALL) != AUDIENCE_ALL:
        return False
    if _has_block_between(db, owner.id, viewer.id):
        return False
    existing = db.query(models.Friendship.id).filter(
        (
            (models.Friendship.user_id == viewer.id) &
            (models.Friendship.friend_id == owner.id)
        ) | (
            (models.Friendship.user_id == owner.id) &
            (models.Friendship.friend_id == viewer.id)
        )
    ).first()
    return existing is None


def _viewer_permissions(db: Session, owner, viewer) -> schemas.ViewerPermissions:
    return schemas.ViewerPermissions(
        can_view_wall=_audience_allows(db, owner, viewer, owner.wall_view_privacy),
        can_post_wall=_can_post_on_wall(db, owner, viewer),
        can_view_friends=_audience_allows(db, owner, viewer, owner.friends_list_privacy),
        can_send_friend_request=_can_send_friend_request(db, owner, viewer),
    )


def _privacy_settings_response(user) -> schemas.PrivacySettingsResponse:
    return schemas.PrivacySettingsResponse(
        message_privacy=user.message_privacy or AUDIENCE_ALL,
        wall_view_privacy=user.wall_view_privacy or AUDIENCE_ALL,
        wall_post_privacy=user.wall_post_privacy or AUDIENCE_ALL,
        friends_list_privacy=user.friends_list_privacy or AUDIENCE_ALL,
        friend_request_privacy=user.friend_request_privacy or AUDIENCE_ALL,
        show_online=user.show_online is not False,
    )


def _normalize_site_background_url(value: Optional[str]) -> Optional[str]:
    """Empty/None clears the background; otherwise require a plain http(s) URL."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > SITE_BACKGROUND_URL_MAX_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=f"Ссылка на фон сайта слишком длинная. Максимум {SITE_BACKGROUND_URL_MAX_LENGTH} символов",
        )
    if not value.lower().startswith(SITE_BACKGROUND_URL_SCHEMES):
        raise HTTPException(
            status_code=422,
            detail="Ссылка на фон сайта должна начинаться с http:// или https://",
        )
    if _SITE_BACKGROUND_URL_FORBIDDEN.search(value):
        raise HTTPException(
            status_code=422,
            detail="Ссылка на фон сайта содержит недопустимые символы",
        )
    return value


async def _fetch_character_short(char_id: int, with_house: bool = False, masked: bool = False):
    """Fetch character short info + location, reused by /me and /profile.

    FEAT-171 C4i: публичный `short_info` больше не отдаёт `currency_balance`,
    поэтому баланс для счётчика золота берётся из внутреннего двойника
    `/characters/internal/{id}/short_info` с заголовком X-Internal-Token.

    FEAT-212: `masked=True` (карточки для посторонних) просит character-service
    замаскировать локацию и блокировку охранника каравана (`?masked=true`):
    локация застывает на месте найма, блокировка не показывается. Старый
    character-service параметр игнорирует — тогда данные реальные (как раньше).
    """
    char_url = f"{CHARACTER_SERVICE_URL}/characters/internal/{char_id}/short_info"
    query = {"masked": "true"} if masked else None
    async with httpx.AsyncClient(timeout=5.0) as client:
        try:
            if query:
                resp = await client.get(char_url, headers=_internal_token_headers(), params=query)
            else:
                resp = await client.get(char_url, headers=_internal_token_headers())
            resp.raise_for_status()
        except Exception as exc:
            logger.warning(
                "short_info lookup failed for character %s via %s: %s",
                char_id, char_url, exc,
            )
            return None

        ch_json = resp.json()

        loc_json = None
        loc_id = ch_json.get("current_location_id")
        if loc_id:
            loc_url = f"{LOCATION_SERVICE_URL}/locations/{loc_id}/details"
            try:
                loc_resp = await client.get(loc_url)
                if loc_resp.status_code == 200:
                    lj = loc_resp.json()
                    loc_json = {
                        "id": lj["id"],
                        "name": lj["name"],
                        "image_url": lj.get("image_url") or ""
                    }
            except Exception:
                pass

        return {
            "id": ch_json["id"],
            "name": ch_json["name"],
            "avatar": ch_json["avatar"],
            "level": ch_json.get("level"),
            "current_location": loc_json,
            "id_race": ch_json.get("id_race"),
            "id_class": ch_json.get("id_class"),
            "id_subrace": ch_json.get("id_subrace"),
            "race_name": ch_json.get("race_name"),
            "class_name": ch_json.get("class_name"),
            "subrace_name": ch_json.get("subrace_name"),
            "travel_cooldown_until": ch_json.get("travel_cooldown_until"),
            "currency_balance": ch_json.get("currency_balance"),
            "activity_lock": ch_json.get("activity_lock"),
            # FEAT-180 stage 7: the house room the character stands in — only for
            # the owner's own /me (the room is private to the house's people).
            **({"current_house": ch_json.get("current_house")} if with_house else {}),
        }


async def _fetch_character_post_stats(character_ids: list) -> dict:
    """Fetch RP post counts and last post dates from locations-service.

    Returns a dict keyed by character_id (str) with {count, last_date} values.
    On failure returns empty dict (graceful degradation).
    """
    if not character_ids:
        return {}
    ids_param = ",".join(str(cid) for cid in character_ids)
    url = f"{LOCATION_SERVICE_URL}/locations/posts/character-stats?character_ids={ids_param}"
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            return data.get("stats", {})
    except Exception:
        return {}


# ==================== AUTH & REGISTRATION ====================

def _user_agent(request: Request) -> Optional[str]:
    return request.headers.get("user-agent")


@router.post("/register")
def register_user(user: UserCreate, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    db_user_email = get_user_by_email(db, email=user.email)
    if db_user_email:
        raise HTTPException(status_code=400, detail="Этот email уже зарегистрирован")

    db_user_username = get_user_by_username(db, username=user.username)
    if db_user_username:
        raise HTTPException(status_code=400, detail="Этот никнейм уже занят")

    new_user = create_user(db=db, user=user)
    background_tasks.add_task(send_notification_event, new_user.id)

    session = session_store.create_session(db, new_user.id, _user_agent(request))
    tokens = issue_token_pair(new_user, session.id)
    return {"access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"]}


@router.post("/login")
def login_user(data: Login, request: Request, db: Session = Depends(get_db)):
    user = authenticate_user(db, data.identifier, data.password)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Неверный email или пароль"
        )

    session_store.purge_stale_sessions(db, user.id)
    session = session_store.create_session(db, user.id, _user_agent(request))
    tokens = issue_token_pair(user, session.id)
    return {"access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"]}


@router.post("/refresh", response_model=schemas.TokenResponse)
def refresh_token(body: schemas.RefreshRequest, request: Request, db: Session = Depends(get_db)):
    # One generic error for every failure mode (no oracle about why it failed)
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Недействительный или истёкший refresh-токен",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(body.refresh_token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise credentials_exception
    # Reject access tokens sent as refresh tokens.
    # Tokens without a "type" claim are legacy and stay accepted.
    if payload.get("type") == "access":
        raise credentials_exception
    if payload.get("sub") is None:
        raise credentials_exception

    user = user_from_payload(db, payload)
    if user is None:
        raise credentials_exception

    session_id = payload.get("sid")
    if session_id is not None:
        # The pair keeps its session: the sid survives rotation.
        session = session_store.get_live_session(db, str(session_id), user.id)
        if session is None:
            raise credentials_exception
        session_store.touch_session(db, session, force=True)
    else:
        # Legacy refresh token (issued before sessions): migrate it to a new
        # session so current players are not logged out — unless the account
        # already dropped every legacy token.
        if user.tokens_valid_after is not None:
            raise credentials_exception
        session = session_store.create_session(db, user.id, _user_agent(request))

    session_store.purge_stale_sessions(db, user.id)
    # current_character is re-read from the DB (D2: stateless rotation of the pair)
    return issue_token_pair(user, session.id)


@router.post("/logout")
def logout(body: schemas.LogoutRequest, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """End the session the given token belongs to.

    Takes the refresh token in the body (it outlives the access token, so
    logout works even after the access token expired). The signature is
    verified, expiry is not: logging out with a just-expired token is harmless.
    Idempotent: an already-deleted session, or a legacy token without `sid`,
    is still 200.
    """
    try:
        payload = jwt.decode(
            body.refresh_token, SECRET_KEY, algorithms=[ALGORITHM],
            options={"verify_exp": False},
        )
    except JWTError:
        raise HTTPException(status_code=401, detail="Недействительный токен")

    session_id = payload.get("sid")
    if session_id is not None:
        user = user_from_payload(db, payload)
        if user is not None:
            deleted = db.query(models.UserSession).filter(
                models.UserSession.id == str(session_id),
                models.UserSession.user_id == user.id,
            ).delete(synchronize_session=False)
            db.commit()
            if deleted:
                background_tasks.add_task(
                    session_store.notify_sessions_revoked, user.id, session_ids=[str(session_id)]
                )
    return {"detail": "Вы вышли из аккаунта"}


# ==================== ACCOUNT SECURITY ====================
# Declared before every /{user_id}/... route so "me" is never parsed as an id.

@router.get("/me/sessions", response_model=schemas.SessionListResponse)
def list_my_sessions(auth: AuthContext = Depends(get_current_auth), db: Session = Depends(get_db)):
    """The user's active sessions, most recently used first."""
    session_store.purge_stale_sessions(db, auth.user.id)
    rows = session_store.list_sessions(db, auth.user.id)
    return {
        "sessions": [
            {
                "id": row.id,
                "created_at": row.created_at,
                "last_used_at": row.last_used_at,
                "user_agent": row.user_agent,
                "current": row.id == auth.session_id,
            }
            for row in rows
        ]
    }


def _revoke_other_sessions(db: Session, auth: AuthContext) -> int:
    """Delete all sessions but the current one and stamp tokens_valid_after.

    Does not commit. The current session keeps working because its tokens
    carry `sid`; tokens_valid_after only affects legacy tokens without one.
    """
    query = db.query(models.UserSession).filter(models.UserSession.user_id == auth.user.id)
    if auth.session_id is not None:
        query = query.filter(models.UserSession.id != auth.session_id)
    revoked = query.delete(synchronize_session=False)
    db.query(models.User).filter(models.User.id == auth.user.id).update(
        {models.User.tokens_valid_after: datetime.utcnow()}, synchronize_session=False
    )
    return revoked


@router.post("/me/sessions/revoke-others")
def revoke_other_sessions(
    background_tasks: BackgroundTasks,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """End every session except the current one and kill all legacy tokens."""
    revoked = _revoke_other_sessions(db, auth)
    db.commit()
    background_tasks.add_task(
        session_store.notify_sessions_revoked, auth.user.id, all_except=auth.session_id
    )
    return {"detail": "Остальные сеансы завершены", "revoked": revoked}


@router.delete("/me/sessions/{session_id}")
def revoke_session(
    session_id: str,
    background_tasks: BackgroundTasks,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """End one of the user's own sessions (the current one = log out)."""
    deleted = db.query(models.UserSession).filter(
        models.UserSession.id == session_id,
        models.UserSession.user_id == auth.user.id,
    ).delete(synchronize_session=False)
    db.commit()
    if not deleted:
        raise HTTPException(status_code=404, detail="Сессия не найдена")
    background_tasks.add_task(
        session_store.notify_sessions_revoked, auth.user.id, session_ids=[session_id]
    )
    return {"detail": "Сессия завершена"}


@router.put("/me/password")
def change_password(
    data: schemas.PasswordChangeRequest,
    background_tasks: BackgroundTasks,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """Change the password; every other session is logged out."""
    user = db.query(models.User).filter(models.User.id == auth.user.id).first()
    if not pwd_context.verify(data.current_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Неверный текущий пароль")
    rule_error = schemas.password_rule_error(data.new_password)
    if rule_error:
        raise HTTPException(status_code=400, detail=rule_error)
    if data.new_password == data.current_password:
        raise HTTPException(status_code=400, detail="Новый пароль совпадает с текущим")

    user.hashed_password = pwd_context.hash(data.new_password)
    _revoke_other_sessions(db, auth)
    db.commit()
    background_tasks.add_task(
        session_store.notify_sessions_revoked, auth.user.id, all_except=auth.session_id
    )
    return {"detail": "Пароль изменён"}


@router.put("/me/email", response_model=schemas.TokenResponse)
def change_email(
    data: schemas.EmailChangeRequest,
    request: Request,
    auth: AuthContext = Depends(get_current_auth),
    db: Session = Depends(get_db),
):
    """Change the login email. Returns a fresh token pair for the current
    session: the old tokens' `sub` still names the previous email.

    No confirmation mail is sent: there is no mail stack yet (docs/ISSUES.md).
    """
    user = db.query(models.User).filter(models.User.id == auth.user.id).first()
    if not pwd_context.verify(data.password, user.hashed_password):
        raise HTTPException(status_code=400, detail="Неверный пароль")

    new_email = data.new_email.strip()
    if new_email.lower() == (user.email or "").lower():
        raise HTTPException(status_code=400, detail="Это ваша текущая почта")
    taken = db.query(models.User).filter(
        func.lower(models.User.email) == new_email.lower(),
        models.User.id != user.id,
    ).first()
    if taken:
        raise HTTPException(status_code=409, detail="Эта почта уже занята")

    user.email = new_email
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Эта почта уже занята")
    db.refresh(user)

    session_id = auth.session_id
    if session_id is None:
        # Legacy token: move the caller onto a real session.
        session_id = session_store.create_session(db, user.id, _user_agent(request)).id
    return issue_token_pair(user, session_id)


# ==================== CURRENT USER ====================

@router.get("/me", response_model=schemas.MeResponse)
async def read_users_me(current_user: models.User = Depends(get_current_user), db: Session = Depends(get_db)):
    # Update last_active_at for online tracking.
    # current_user may be bound to a different session (from get_current_user),
    # so we update via a direct query on the handler's db session.
    # Wrapped in try/except so the endpoint still works if the migration
    # adding last_active_at has not been applied yet.
    try:
        db.query(models.User).filter(models.User.id == current_user.id).update(
            {models.User.last_active_at: datetime.utcnow()}
        )
        db.commit()
    except Exception:
        db.rollback()

    # Compute role name from roles table, fallback to legacy string column
    role_name = current_user.role or "user"
    if current_user.role_id:
        role_obj = db.query(models.Role).filter(models.Role.id == current_user.role_id).first()
        if role_obj:
            role_name = role_obj.name

    permissions = get_effective_permissions(db, current_user)

    me_data = {
        "id": current_user.id,
        "email": current_user.email,
        "username": current_user.username,
        "avatar": current_user.avatar,
        "balance": current_user.balance,
        "donate_coins": current_user.donate_coins or 0,
        "role": role_name,
        "role_display_name": current_user.role_display_name,
        "permissions": permissions,
        "current_character_id": current_user.current_character,
        "character": None,
        "site_background_url": current_user.site_background_url,
    }

    if current_user.current_character:
        char_data = await _fetch_character_short(current_user.current_character, with_house=True)
        if char_data:
            me_data["character"] = char_data

    return schemas.MeResponse(**me_data)


# ==================== PROFILE SETTINGS & USERNAME ====================

HEX_COLOR_REGEX = re.compile(r'^#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$')
BG_POSITION_REGEX = re.compile(r'^\d{1,3}%\s\d{1,3}%$')
USERNAME_REGEX = re.compile(r'^[a-zA-Zа-яА-ЯёЁ0-9_-]+$')

# Maximum size (in chars) for serialized profile_style_settings JSON
PROFILE_STYLE_SETTINGS_MAX_SIZE = 2048

# Allowed keys and their validation rules for profile_style_settings
_STYLE_FLOAT_FIELDS = {
    "post_color_opacity": (0.0, 1.0),
    "post_color_blur": (0.0, 20.0),
    "post_color_glow": (0.0, 20.0),
    "post_color_saturation": (0.0, 2.0),
    "bg_color_opacity": (0.0, 1.0),
    "bg_color_blur": (0.0, 20.0),
    "bg_color_glow": (0.0, 20.0),
    "bg_color_saturation": (0.0, 2.0),
    "avatar_effect_opacity": (0.0, 1.0),
    "avatar_effect_blur": (0.0, 20.0),
    "avatar_effect_glow": (0.0, 20.0),
    "avatar_effect_saturation": (0.0, 2.0),
    "nickname_brightness": (0.5, 2.0),
    "nickname_contrast": (0.5, 2.0),
    "nickname_glow": (0.0, 20.0),
    "nickname_text_shadow": (0.0, 10.0),
}
_STYLE_INT_FIELDS = {
    "nickname_gradient_angle": (0, 360),
}
_STYLE_BOOL_FIELDS = {"nickname_shimmer", "text_shadow_enabled", "text_backdrop_enabled", "nickname_pulse"}
_STYLE_HEX_FIELDS = {"nickname_color_2"}
_STYLE_FONT_ALLOWED = {
    "",
    "Georgia, serif",
    "Impact, sans-serif",
    '"Courier New", monospace',
    '"Trebuchet MS", sans-serif',
    "Palatino, serif",
    "Copperplate, fantasy",
}
_STYLE_FONT_FIELDS = {"nickname_font"}


def _validate_profile_style_settings(raw: dict) -> dict:
    """Validate and sanitize profile_style_settings dict.

    - Unknown keys are silently dropped.
    - Float/int values are clamped to their allowed ranges.
    - Hex strings are validated with the same regex as other color fields.
    - Boolean fields must be bool.
    - The resulting JSON string must not exceed PROFILE_STYLE_SETTINGS_MAX_SIZE chars.
    """
    cleaned: dict = {}

    for key, (lo, hi) in _STYLE_FLOAT_FIELDS.items():
        if key in raw:
            val = raw[key]
            if not isinstance(val, (int, float)):
                raise HTTPException(
                    status_code=422,
                    detail=f"Поле '{key}' должно быть числом",
                )
            cleaned[key] = max(lo, min(hi, float(val)))

    for key, (lo, hi) in _STYLE_INT_FIELDS.items():
        if key in raw:
            val = raw[key]
            if not isinstance(val, (int, float)):
                raise HTTPException(
                    status_code=422,
                    detail=f"Поле '{key}' должно быть числом",
                )
            cleaned[key] = max(lo, min(hi, int(val)))

    for key in _STYLE_BOOL_FIELDS:
        if key in raw:
            val = raw[key]
            if not isinstance(val, bool):
                raise HTTPException(
                    status_code=422,
                    detail=f"Поле '{key}' должно быть булевым значением (true/false)",
                )
            cleaned[key] = val

    for key in _STYLE_HEX_FIELDS:
        if key in raw:
            val = raw[key]
            if not isinstance(val, str) or not HEX_COLOR_REGEX.match(val):
                raise HTTPException(
                    status_code=422,
                    detail=f"Некорректный формат цвета для '{key}'. Ожидается HEX (например, #fff или #1a1a2e)",
                )
            cleaned[key] = val

    for key in _STYLE_FONT_FIELDS:
        if key in raw:
            val = raw[key]
            if not isinstance(val, str):
                raise HTTPException(
                    status_code=422,
                    detail=f"Поле '{key}' должно быть строкой",
                )
            if val not in _STYLE_FONT_ALLOWED:
                raise HTTPException(
                    status_code=422,
                    detail=f"Недопустимое значение для '{key}'. Допустимые шрифты: {', '.join(sorted(f for f in _STYLE_FONT_ALLOWED if f))}",
                )
            cleaned[key] = val

    # Check serialized size
    serialized = json.dumps(cleaned, ensure_ascii=False)
    if len(serialized) > PROFILE_STYLE_SETTINGS_MAX_SIZE:
        raise HTTPException(
            status_code=422,
            detail=f"Настройки стилей слишком большие. Максимум {PROFILE_STYLE_SETTINGS_MAX_SIZE} символов",
        )

    return cleaned


@router.put("/me/settings", response_model=schemas.ProfileSettingsResponse)
def update_profile_settings(
    data: schemas.ProfileSettingsUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Обновить настройки кастомизации профиля."""
    # Validate hex colors
    for field_name in ('profile_bg_color', 'nickname_color', 'avatar_effect_color', 'post_color'):
        value = getattr(data, field_name)
        if value is not None and not HEX_COLOR_REGEX.match(value):
            raise HTTPException(
                status_code=422,
                detail=f"Некорректный формат цвета для {field_name}. Ожидается HEX (например, #fff или #1a1a2e)"
            )

    # Validate avatar_frame against DB
    if data.avatar_frame is not None:
        frame = get_frame_by_slug(db, data.avatar_frame)
        if not frame:
            raise HTTPException(
                status_code=422,
                detail="Указанная рамка не найдена"
            )
        if not user_can_equip_frame(db, current_user.id, data.avatar_frame):
            raise HTTPException(
                status_code=403,
                detail="У вас нет доступа к этой рамке"
            )

    # Validate chat_background against DB
    if data.chat_background is not None:
        bg = get_background_by_slug(db, data.chat_background)
        if not bg:
            raise HTTPException(
                status_code=422,
                detail="Указанная подложка не найдена"
            )
        if not user_can_equip_background(db, current_user.id, data.chat_background):
            raise HTTPException(
                status_code=403,
                detail="У вас нет доступа к этой подложке"
            )

    # Validate status_text
    if data.status_text is not None and len(data.status_text) > 100:
        raise HTTPException(
            status_code=422,
            detail="Статус слишком длинный. Максимум 100 символов"
        )

    # Validate profile_bg_position
    if data.profile_bg_position is not None:
        if not BG_POSITION_REGEX.match(data.profile_bg_position):
            raise HTTPException(
                status_code=422,
                detail="Некорректный формат позиции фона. Ожидается формат '50% 50%' (два процента от 0 до 100)"
            )
        parts = data.profile_bg_position.replace('%', '').split()
        if not all(0 <= int(p) <= 100 for p in parts):
            raise HTTPException(
                status_code=422,
                detail="Значения позиции фона должны быть от 0% до 100%"
            )

    # Validate and sanitize profile_style_settings if provided
    if data.profile_style_settings is not None:
        data.profile_style_settings = _validate_profile_style_settings(data.profile_style_settings)

    # Update only provided fields
    user = db.query(models.User).filter(models.User.id == current_user.id).first()

    update_fields = data.dict(exclude_unset=True)
    if "site_background_url" in update_fields:
        update_fields["site_background_url"] = _normalize_site_background_url(
            update_fields["site_background_url"]
        )
    for field_name, value in update_fields.items():
        if field_name == 'status_text' and value is not None:
            value = bleach.clean(value, tags=[], strip=True)
        # Serialize profile_style_settings dict to JSON string for TEXT column
        if field_name == 'profile_style_settings' and value is not None:
            value = json.dumps(value, ensure_ascii=False)
        setattr(user, field_name, value)

    db.commit()
    db.refresh(user)

    # Parse profile_style_settings JSON string back to dict for response
    style_settings = None
    if user.profile_style_settings:
        try:
            style_settings = json.loads(user.profile_style_settings)
        except (json.JSONDecodeError, TypeError):
            style_settings = None

    return schemas.ProfileSettingsResponse(
        profile_bg_color=user.profile_bg_color,
        nickname_color=user.nickname_color,
        avatar_frame=user.avatar_frame,
        avatar_effect_color=user.avatar_effect_color,
        status_text=user.status_text,
        profile_bg_position=user.profile_bg_position,
        post_color=user.post_color,
        profile_style_settings=style_settings,
        chat_background=user.chat_background,
        site_background_url=user.site_background_url,
    )


# ==================== PRIVACY SETTINGS ====================

@router.get("/me/privacy", response_model=schemas.PrivacySettingsResponse)
def get_my_privacy_settings(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Все настройки приватности текущего пользователя."""
    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    return _privacy_settings_response(user)


@router.put("/me/privacy", response_model=schemas.PrivacySettingsResponse)
def update_my_privacy_settings(
    data: schemas.PrivacySettingsUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Частичное обновление настроек приватности (передаются только меняемые поля)."""
    update_fields = data.dict(exclude_unset=True)

    for field_name, value in update_fields.items():
        if field_name == "show_online":
            if value is None:
                raise HTTPException(status_code=422, detail=PRIVACY_INVALID_VALUE_DETAIL)
            continue
        allowed = (
            FRIEND_REQUEST_PRIVACY_VALUES if field_name == "friend_request_privacy"
            else AUDIENCE_VALUES
        )
        if value not in allowed:
            raise HTTPException(status_code=422, detail=PRIVACY_INVALID_VALUE_DETAIL)

    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    for field_name, value in update_fields.items():
        setattr(user, field_name, value)
    db.commit()
    db.refresh(user)
    return _privacy_settings_response(user)


# ==================== POST EDITOR COLOURS (FEAT-254) ====================

EDITOR_SAVED_COLORS_MAX = 24
# Raw input cap, checked before any parsing so a huge list is refused cheaply.
EDITOR_COLORS_RAW_INPUT_MAX = EDITOR_SAVED_COLORS_MAX * 2
EDITOR_COLOR_INPUT_MAX_LEN = 7  # "#rrggbb"
_HEX_COLOR_RE = re.compile(r"^#?(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
EDITOR_COLOR_INVALID_DETAIL = "Некорректный цвет: нужен HEX-код вида #RRGGBB"
EDITOR_COLORS_TOO_MANY_DETAIL = (
    f"В наборе может быть не больше {EDITOR_SAVED_COLORS_MAX} цветов"
)


def _normalize_hex_color(value: str) -> Optional[str]:
    """`#RGB`, `RGB`, `#RRGGBB`, `RRGGBB` (any case) -> `#rrggbb`; None if invalid."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) > EDITOR_COLOR_INPUT_MAX_LEN or not _HEX_COLOR_RE.fullmatch(value):
        return None
    digits = value.lstrip("#").lower()
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    return f"#{digits}"


def _load_saved_colors(raw: Optional[str]) -> List[str]:
    """Stored JSON -> clean list; anything malformed is dropped, never raised."""
    if not raw:
        return []
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return []
    if not isinstance(data, list):
        return []
    result: List[str] = []
    for item in data:
        color = _normalize_hex_color(item) if isinstance(item, str) else None
        if color and color not in result:
            result.append(color)
    return result[:EDITOR_SAVED_COLORS_MAX]


def _editor_colors_response(user: models.User) -> schemas.EditorColorsResponse:
    return schemas.EditorColorsResponse(
        saved_colors=_load_saved_colors(user.editor_saved_colors),
        last_color=_normalize_hex_color(user.editor_last_color) if user.editor_last_color else None,
    )


@router.get("/me/editor-colors", response_model=schemas.EditorColorsResponse)
def get_my_editor_colors(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Свой набор цветов редактора постов и последний использованный цвет."""
    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    return _editor_colors_response(user)


@router.put("/me/editor-colors", response_model=schemas.EditorColorsResponse)
def update_my_editor_colors(
    data: schemas.EditorColorsUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Частичное обновление: `saved_colors` заменяет набор целиком, `last_color` — последний цвет."""
    update_fields = data.dict(exclude_unset=True)
    new_saved: Optional[List[str]] = None
    new_last: Optional[str] = None

    if "saved_colors" in update_fields:
        raw_list = update_fields["saved_colors"]
        if raw_list is None:
            raise HTTPException(status_code=422, detail=EDITOR_COLOR_INVALID_DETAIL)
        if len(raw_list) > EDITOR_COLORS_RAW_INPUT_MAX:
            raise HTTPException(status_code=422, detail=EDITOR_COLORS_TOO_MANY_DETAIL)
        new_saved = []
        for item in raw_list:
            color = _normalize_hex_color(item)
            if color is None:
                raise HTTPException(status_code=422, detail=EDITOR_COLOR_INVALID_DETAIL)
            if color not in new_saved:
                new_saved.append(color)
        if len(new_saved) > EDITOR_SAVED_COLORS_MAX:
            raise HTTPException(status_code=422, detail=EDITOR_COLORS_TOO_MANY_DETAIL)

    if "last_color" in update_fields and update_fields["last_color"] is not None:
        new_last = _normalize_hex_color(update_fields["last_color"])
        if new_last is None:
            raise HTTPException(status_code=422, detail=EDITOR_COLOR_INVALID_DETAIL)

    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    if new_saved is not None:
        user.editor_saved_colors = json.dumps(new_saved)
    if "last_color" in update_fields:
        user.editor_last_color = new_last
    db.commit()
    db.refresh(user)
    return _editor_colors_response(user)


@router.put("/me/username", response_model=schemas.UsernameUpdateResponse)
def update_username(
    data: schemas.UsernameUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Сменить никнейм пользователя."""
    username = data.username.strip()

    if not username:
        raise HTTPException(status_code=400, detail="Никнейм не может быть пустым")

    if len(username) > 32:
        raise HTTPException(status_code=400, detail="Никнейм слишком длинный. Максимум 32 символа")

    if not USERNAME_REGEX.match(username):
        raise HTTPException(status_code=400, detail="Никнейм содержит недопустимые символы")

    # Uniqueness check
    existing = get_user_by_username(db, username=username)
    if existing and existing.id != current_user.id:
        raise HTTPException(status_code=400, detail="Этот никнейм уже занят")

    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    user.username = username

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Этот никнейм уже занят")

    db.refresh(user)

    return schemas.UsernameUpdateResponse(
        id=user.id,
        username=user.username,
        message="Никнейм успешно изменён",
    )


# ==================== CHARACTER RELATIONS ====================

@router.put("/{user_id}/update_character")
async def update_user_character(user_id: int, character_data: dict, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    if user_id != current_user.id:
        if not is_admin_or_moderator(db, current_user):
            raise HTTPException(status_code=403, detail="Вы можете менять только своего активного персонажа")
    character_id = character_data.get("current_character")
    if character_id is None:
        raise HTTPException(status_code=400, detail="current_character обязателен")

    character_relation = db.query(models.UserCharacter).filter(
        models.UserCharacter.user_id == user_id,
        models.UserCharacter.character_id == character_id
    ).first()

    if not character_relation:
        raise HTTPException(status_code=400, detail="У пользователя нет доступа к этому персонажу")

    db_user = db.query(models.User).filter(models.User.id == user_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    db_user.current_character = character_id
    db.commit()
    return {
        "message": f"Пользователь с ID {user_id} успешно обновлен",
        "current_character": db_user.current_character
    }


@router.post("/user_characters/")
async def create_user_character_relation(user_character: schemas.UserCharacterCreate, db: Session = Depends(get_db)):
    db_relation = models.UserCharacter(user_id=user_character.user_id, character_id=user_character.character_id)
    db.add(db_relation)
    db.commit()
    return {"message": "Связь между пользователем и персонажем создана"}


@router.delete("/user_characters/{user_id}/{character_id}")
def delete_user_character_relation(
    user_id: int,
    character_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_permission(db, current_user, "users:manage")

    relation = db.query(models.UserCharacter).filter(
        models.UserCharacter.user_id == user_id,
        models.UserCharacter.character_id == character_id,
    ).first()

    if not relation:
        raise HTTPException(status_code=404, detail="User-character relation not found")

    db.delete(relation)
    db.commit()
    return {"detail": "User-character relation deleted"}


@router.post("/{user_id}/clear_current_character")
def clear_current_character(
    user_id: int,
    body: schemas.ClearCurrentCharacterRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_permission(db, current_user, "users:manage")

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.current_character == body.character_id:
        user.current_character = None
        db.commit()

    return {"detail": "Current character cleared"}


# ==================== USER LISTS & STATS ====================

ONLINE_THRESHOLD_MINUTES = 5


@router.get("/stats", response_model=schemas.UserStatsResponse)
def get_user_stats(db: Session = Depends(get_db)):
    """Public endpoint: total registered users and currently online users."""
    total_users = db.query(func.count(models.User.id)).scalar()
    try:
        threshold = datetime.utcnow() - timedelta(minutes=ONLINE_THRESHOLD_MINUTES)
        online_users = db.query(func.count(models.User.id)).filter(
            models.User.last_active_at >= threshold,
            models.User.show_online == True,  # noqa: E712 — users hiding their online status are not counted
        ).scalar()
    except Exception:
        db.rollback()
        online_users = 0
    return schemas.UserStatsResponse(total_users=total_users, online_users=online_users)


@router.get("/online", response_model=schemas.UserListResponse)
def get_online_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Public endpoint: paginated list of online users (active in last 5 min)."""
    try:
        threshold = datetime.utcnow() - timedelta(minutes=ONLINE_THRESHOLD_MINUTES)
        base_query = db.query(models.User).filter(
            models.User.last_active_at >= threshold,
            models.User.show_online == True,  # noqa: E712 — hidden-online users are not listed
        )
        total = base_query.count()
        users = (
            base_query
            .order_by(models.User.last_active_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
    except Exception:
        db.rollback()
        total = 0
        users = []
    return schemas.UserListResponse(
        items=[schemas.UserPublicItem.from_orm(u) for u in users],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/all", response_model=schemas.UserListResponse)
def get_all_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    current_user: Optional[models.User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Public endpoint: paginated list of all registered users."""
    total = db.query(models.User).count()
    users = (
        db.query(models.User)
        .order_by(models.User.registered_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    items = []
    for u in users:
        item = schemas.UserPublicItem.from_orm(u)
        item.last_active_at = _visible_last_active_at(u, current_user)
        items.append(item)
    return schemas.UserListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get("/admins", response_model=List[schemas.UserPublicRead])
def get_admin_users(db: Session = Depends(get_db)):
    """Список админов. FEAT-171 §5 #2: раньше отвечал `UserRead` и отдавал
    анонимному вызывающему e-mail **всех** администраторов сразу. Единственный
    потребитель — consumer notification-service, которому нужен только `id`."""
    # Query by role_id (admin role_id=4) with fallback to legacy role string
    admin_role = db.query(models.Role).filter(models.Role.name == "admin").first()
    if admin_role:
        admins = db.query(models.User).filter(models.User.role_id == admin_role.id).all()
    else:
        # Fallback if roles table not yet populated
        admins = db.query(models.User).filter(models.User.role == "admin").all()
    return admins


# ==================== STAFF («Администрация», FEAT-264) ====================

# Roles at or above this level are staff (editor=20, moderator=50, admin=100).
STAFF_MIN_ROLE_LEVEL = 20
# Safety cap for the public list; the real team is a handful of people.
STAFF_LIST_LIMIT = 200
STAFF_DUTIES_MAX_LENGTH = 200
STAFF_ORDER_MIN = 0
STAFF_ORDER_MAX = 9999


@router.get("/staff", response_model=List[schemas.StaffMemberPublic])
def get_staff(db: Session = Depends(get_db)):
    """Публичный список администрации: админы, модераторы и редакторы, кроме скрытых.

    Без авторизации. Только публичные поля — без почты и разрешений. Порядок: по уровню
    роли (сверху админы), затем по `staff_order`, затем по нику.
    """
    rows = (
        db.query(models.User, models.Role)
        .join(models.Role, models.User.role_id == models.Role.id)
        .filter(models.Role.level >= STAFF_MIN_ROLE_LEVEL)
        .filter(models.User.staff_hidden.is_(False))
        .order_by(models.Role.level.desc(), models.User.staff_order.asc(), models.User.username.asc())
        .limit(STAFF_LIST_LIMIT)
        .all()
    )
    return [
        schemas.StaffMemberPublic(
            user_id=user.id,
            username=user.username,
            avatar=user.avatar,
            role=role.name,
            role_display_name=user.role_display_name,
            role_level=role.level,
            staff_duties=user.staff_duties,
            staff_order=user.staff_order or 0,
        )
        for user, role in rows
    ]


@router.put("/admin/staff/{user_id}", response_model=schemas.StaffProfileResponse)
def update_staff_profile(
    user_id: int,
    data: schemas.StaffProfileUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Изменить карточку сотрудника на странице «Администрация». Только для администраторов."""
    require_admin(db, current_user)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    role = db.query(models.Role).filter(models.Role.id == user.role_id).first() if user.role_id else None
    if not role or role.level < STAFF_MIN_ROLE_LEVEL:
        raise HTTPException(
            status_code=400,
            detail="Пользователь не входит в администрацию: сначала назначьте ему роль редактора или выше",
        )

    fields = data.dict(exclude_unset=True)
    if "staff_duties" in fields:
        duties = (fields["staff_duties"] or "").strip()
        if len(duties) > STAFF_DUTIES_MAX_LENGTH:
            raise HTTPException(
                status_code=422,
                detail=f"Строка «За что отвечает» не должна превышать {STAFF_DUTIES_MAX_LENGTH} символов",
            )
        user.staff_duties = duties or None
    if "staff_order" in fields:
        order = fields["staff_order"]
        if order is None or not (STAFF_ORDER_MIN <= order <= STAFF_ORDER_MAX):
            raise HTTPException(
                status_code=422,
                detail=f"Порядок должен быть целым числом от {STAFF_ORDER_MIN} до {STAFF_ORDER_MAX}",
            )
        user.staff_order = order
    if "staff_hidden" in fields:
        if fields["staff_hidden"] is None:
            raise HTTPException(status_code=422, detail="Поле «Скрыть со страницы» должно быть да или нет")
        user.staff_hidden = fields["staff_hidden"]

    db.commit()
    db.refresh(user)
    return schemas.StaffProfileResponse(
        user_id=user.id,
        username=user.username,
        staff_duties=user.staff_duties,
        staff_order=user.staff_order or 0,
        staff_hidden=bool(user.staff_hidden),
    )


# ==================== RBAC MANAGEMENT ====================

@router.get("/roles", response_model=List[schemas.RoleResponse])
def list_roles(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Список всех ролей. Только для администраторов."""
    require_admin(db, current_user)
    roles = db.query(models.Role).order_by(models.Role.level.asc()).all()
    return roles


@router.put("/{user_id}/role", response_model=schemas.UserRoleResponse)
def assign_user_role(
    user_id: int,
    body: schemas.RoleAssignRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Назначить роль пользователю. Только для администраторов."""
    require_admin(db, current_user)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    new_role = db.query(models.Role).filter(models.Role.id == body.role_id).first()
    if not new_role:
        raise HTTPException(status_code=404, detail="Роль не найдена")

    # Last admin protection
    if user.role_id:
        current_role = db.query(models.Role).filter(models.Role.id == user.role_id).first()
        if current_role and current_role.name == "admin" and new_role.name != "admin":
            admin_role = db.query(models.Role).filter(models.Role.name == "admin").first()
            if admin_role:
                admin_count = db.query(models.User).filter(
                    models.User.role_id == admin_role.id
                ).count()
                if admin_count <= 1:
                    raise HTTPException(
                        status_code=409,
                        detail="Нельзя снять роль администратора с последнего админа"
                    )

    # Update role
    user.role_id = new_role.id
    user.role = new_role.name  # Sync legacy string column
    user.role_display_name = body.display_name if body.display_name is not None else body.role_display_name

    db.commit()
    db.refresh(user)

    permissions = get_effective_permissions(db, user)

    return schemas.UserRoleResponse(
        id=user.id,
        username=user.username,
        role=new_role.name,
        role_display_name=user.role_display_name,
        permissions=permissions,
    )


@router.get("/permissions", response_model=schemas.PermissionsGroupedResponse)
def list_permissions(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Список всех разрешений, сгруппированных по модулю. Только для администраторов."""
    require_admin(db, current_user)

    all_perms = db.query(models.Permission).order_by(
        models.Permission.module, models.Permission.action
    ).all()

    modules: dict = {}
    for perm in all_perms:
        if perm.module not in modules:
            modules[perm.module] = []
        modules[perm.module].append(schemas.PermissionItem(
            id=perm.id,
            module=perm.module,
            action=perm.action,
            description=perm.description,
        ))

    return schemas.PermissionsGroupedResponse(modules=modules)


@router.put("/{user_id}/permissions", response_model=schemas.UserPermissionsResponse)
def set_user_permission_overrides(
    user_id: int,
    body: schemas.PermissionOverridesRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Установить индивидуальные разрешения пользователю. Только для администраторов."""
    require_admin(db, current_user)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    # Cannot set overrides for admin-role users
    if is_admin(db, user):
        raise HTTPException(
            status_code=400,
            detail="Невозможно изменить разрешения администратора"
        )

    # Validate all permission strings and collect Permission objects
    grant_perms = []
    for perm_str in body.grants:
        if ":" not in perm_str:
            raise HTTPException(
                status_code=422,
                detail=f"Некорректный формат разрешения: '{perm_str}'. Ожидается 'модуль:действие'"
            )
        module, action = perm_str.split(":", 1)
        perm = db.query(models.Permission).filter(
            models.Permission.module == module,
            models.Permission.action == action,
        ).first()
        if not perm:
            raise HTTPException(
                status_code=422,
                detail=f"Разрешение '{perm_str}' не найдено"
            )
        grant_perms.append(perm)

    revoke_perms = []
    for perm_str in body.revokes:
        if ":" not in perm_str:
            raise HTTPException(
                status_code=422,
                detail=f"Некорректный формат разрешения: '{perm_str}'. Ожидается 'модуль:действие'"
            )
        module, action = perm_str.split(":", 1)
        perm = db.query(models.Permission).filter(
            models.Permission.module == module,
            models.Permission.action == action,
        ).first()
        if not perm:
            raise HTTPException(
                status_code=422,
                detail=f"Разрешение '{perm_str}' не найдено"
            )
        revoke_perms.append(perm)

    # Clear existing overrides
    db.query(models.UserPermission).filter(
        models.UserPermission.user_id == user_id
    ).delete()

    # Insert new overrides
    for perm in grant_perms:
        db.add(models.UserPermission(
            user_id=user_id,
            permission_id=perm.id,
            granted=True,
        ))

    for perm in revoke_perms:
        db.add(models.UserPermission(
            user_id=user_id,
            permission_id=perm.id,
            granted=False,
        ))

    db.commit()

    # Build response
    effective = get_effective_permissions(db, user)

    # Get role name
    role_name = user.role or "user"
    if user.role_id:
        role_obj = db.query(models.Role).filter(models.Role.id == user.role_id).first()
        if role_obj:
            role_name = role_obj.name

    return schemas.UserPermissionsResponse(
        id=user.id,
        username=user.username,
        role=role_name,
        permissions=effective,
        overrides={
            "grants": [f"{p.module}:{p.action}" for p in grant_perms],
            "revokes": [f"{p.module}:{p.action}" for p in revoke_perms],
        },
    )


@router.get("/{user_id}/effective-permissions", response_model=schemas.EffectivePermissionsResponse)
def get_user_effective_permissions(
    user_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить эффективные разрешения пользователя. Только для администраторов."""
    require_admin(db, current_user)

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    # Get role info
    role_name = user.role or "user"
    if user.role_id:
        role_obj = db.query(models.Role).filter(models.Role.id == user.role_id).first()
        if role_obj:
            role_name = role_obj.name

    # Get role permissions
    role_perms = []
    if user.role_id:
        rows = (
            db.query(models.Permission)
            .join(models.RolePermission, models.RolePermission.permission_id == models.Permission.id)
            .filter(models.RolePermission.role_id == user.role_id)
            .all()
        )
        role_perms = [f"{p.module}:{p.action}" for p in rows]

    # Get overrides
    user_overrides = (
        db.query(models.UserPermission, models.Permission)
        .join(models.Permission, models.Permission.id == models.UserPermission.permission_id)
        .filter(models.UserPermission.user_id == user.id)
        .all()
    )

    grants = []
    revokes = []
    for override, perm in user_overrides:
        perm_str = f"{perm.module}:{perm.action}"
        if override.granted:
            grants.append(perm_str)
        else:
            revokes.append(perm_str)

    # Effective permissions
    effective = get_effective_permissions(db, user)

    return schemas.EffectivePermissionsResponse(
        user_id=user.id,
        username=user.username,
        role=role_name,
        role_display_name=user.role_display_name,
        role_permissions=sorted(role_perms),
        overrides={
            "grants": sorted(grants),
            "revokes": sorted(revokes),
        },
        effective_permissions=effective,
    )


# ==================== ADMIN USER LIST ====================

@router.get("/admin/list", response_model=schemas.AdminUserListResponse)
def admin_list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    search: Optional[str] = Query(None),
    role_id: Optional[int] = Query(None),
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Список пользователей с ролями и разрешениями для админ-панели."""
    require_admin(db, current_user)

    query = db.query(models.User)

    # Search by username or email
    if search:
        search_pattern = f"%{search}%"
        query = query.filter(
            (models.User.username.ilike(search_pattern)) |
            (models.User.email.ilike(search_pattern))
        )

    # Filter by role_id
    if role_id is not None:
        query = query.filter(models.User.role_id == role_id)

    total = query.count()

    users = (
        query.order_by(models.User.id.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    items = []
    for user in users:
        # Get role name from roles table, fallback to legacy string
        role_name = user.role or "user"
        if user.role_id:
            role_obj = db.query(models.Role).filter(models.Role.id == user.role_id).first()
            if role_obj:
                role_name = role_obj.name

        permissions = get_effective_permissions(db, user)

        items.append(schemas.AdminUserItem(
            id=user.id,
            username=user.username,
            email=user.email,
            avatar=user.avatar,
            role=role_name,
            role_id=user.role_id,
            role_display_name=user.role_display_name,
            registered_at=user.registered_at,
            last_active_at=user.last_active_at,
            permissions=permissions,
            staff_duties=user.staff_duties,
            staff_order=user.staff_order or 0,
            staff_hidden=bool(user.staff_hidden),
        ))

    return schemas.AdminUserListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )


# ==================== ROLE PERMISSIONS ====================

@router.get("/roles/{role_id}/permissions", response_model=schemas.RolePermissionsResponse)
def get_role_permissions(
    role_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить разрешения для конкретной роли. Только для администраторов."""
    require_admin(db, current_user)

    role = db.query(models.Role).filter(models.Role.id == role_id).first()
    if not role:
        raise HTTPException(status_code=404, detail="Роль не найдена")

    role_perms = (
        db.query(models.Permission)
        .join(models.RolePermission, models.RolePermission.permission_id == models.Permission.id)
        .filter(models.RolePermission.role_id == role_id)
        .order_by(models.Permission.module, models.Permission.action)
        .all()
    )

    return schemas.RolePermissionsResponse(
        role_id=role.id,
        role_name=role.name,
        permissions=[f"{p.module}:{p.action}" for p in role_perms],
    )


@router.put("/roles/{role_id}/permissions", response_model=schemas.RolePermissionsResponse)
def set_role_permissions(
    role_id: int,
    body: schemas.RolePermissionsRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Установить разрешения для роли. Только для администраторов."""
    require_admin(db, current_user)

    role = db.query(models.Role).filter(models.Role.id == role_id).first()
    if not role:
        raise HTTPException(status_code=404, detail="Роль не найдена")

    # Cannot modify admin role permissions
    if role.name == "admin":
        raise HTTPException(
            status_code=400,
            detail="Невозможно изменить разрешения администратора — администратор всегда имеет все права",
        )

    # Validate all permission strings and collect Permission objects
    perm_objects = []
    for perm_str in body.permissions:
        if ":" not in perm_str:
            raise HTTPException(
                status_code=422,
                detail=f"Некорректный формат разрешения: '{perm_str}'. Ожидается 'модуль:действие'",
            )
        module, action = perm_str.split(":", 1)
        perm = db.query(models.Permission).filter(
            models.Permission.module == module,
            models.Permission.action == action,
        ).first()
        if not perm:
            raise HTTPException(
                status_code=422,
                detail=f"Разрешение '{perm_str}' не найдено",
            )
        perm_objects.append(perm)

    # Replace all existing role_permissions for this role
    db.query(models.RolePermission).filter(
        models.RolePermission.role_id == role_id
    ).delete()

    for perm in perm_objects:
        db.add(models.RolePermission(
            role_id=role_id,
            permission_id=perm.id,
        ))

    db.commit()

    return schemas.RolePermissionsResponse(
        role_id=role.id,
        role_name=role.name,
        permissions=[f"{p.module}:{p.action}" for p in perm_objects],
    )


# ==================== WALL POSTS ====================

@router.post("/{user_id}/wall/posts", response_model=schemas.PostResponse)
def create_wall_post(
    user_id: int,
    post_data: schemas.PostCreate,
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Создать пост на стене пользователя."""
    wall_owner = db.query(models.User).filter(models.User.id == user_id).first()
    if not wall_owner:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    # Privacy: the owner may always post on their own wall.
    if current_user.id != wall_owner.id:
        if _has_block_between(db, wall_owner.id, current_user.id):
            raise HTTPException(status_code=403, detail=WALL_POST_BLOCKED_DETAIL)
        if not _audience_allows(db, wall_owner, current_user, wall_owner.wall_post_privacy):
            raise HTTPException(status_code=403, detail=WALL_POST_RESTRICTED_DETAIL)

    if not post_data.content or not post_data.content.strip():
        raise HTTPException(status_code=400, detail="Содержимое поста не может быть пустым")

    clean_content = sanitize_html(post_data.content.strip())
    if not clean_content or not clean_content.replace("<p></p>", "").strip():
        raise HTTPException(status_code=400, detail="Содержимое поста не может быть пустым")

    new_post = models.UserPost(
        author_id=current_user.id,
        wall_owner_id=user_id,
        content=clean_content,
    )
    db.add(new_post)
    db.commit()
    db.refresh(new_post)

    # Tell the wall owner someone else wrote on their wall (not for own posts).
    if current_user.id != wall_owner.id:
        background_tasks.add_task(
            send_social_notification,
            wall_owner.id,
            f"Новая запись на вашей стене от {current_user.username}",
            "wall_post",
            {
                "author_id": current_user.id,
                "author_username": current_user.username,
                "post_id": new_post.id,
            },
        )

    return schemas.PostResponse(
        id=new_post.id,
        author_id=new_post.author_id,
        author_username=current_user.username,
        author_avatar=current_user.avatar,
        wall_owner_id=new_post.wall_owner_id,
        content=new_post.content,
        created_at=new_post.created_at,
    )


@router.get("/{user_id}/wall/posts", response_model=List[schemas.PostResponse])
def get_wall_posts(
    user_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: Optional[models.User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Получить посты на стене пользователя с пагинацией."""
    wall_owner = db.query(models.User).filter(models.User.id == user_id).first()
    if not wall_owner:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    if not _audience_allows(db, wall_owner, current_user, wall_owner.wall_view_privacy):
        raise HTTPException(status_code=403, detail=WALL_HIDDEN_DETAIL)

    posts = (
        db.query(models.UserPost, models.User)
        .join(models.User, models.User.id == models.UserPost.author_id)
        .filter(models.UserPost.wall_owner_id == user_id)
        .order_by(models.UserPost.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )

    result = []
    for post, author in posts:
        result.append(schemas.PostResponse(
            id=post.id,
            author_id=post.author_id,
            author_username=author.username,
            author_avatar=author.avatar,
            wall_owner_id=post.wall_owner_id,
            content=post.content,
            created_at=post.created_at,
        ))
    return result


@router.put("/wall/posts/{post_id}", response_model=schemas.PostResponse)
def update_wall_post(
    post_id: int,
    post_data: schemas.PostCreate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Редактировать пост. Может только автор поста."""
    post = db.query(models.UserPost).filter(models.UserPost.id == post_id).first()
    if not post:
        raise HTTPException(status_code=404, detail="Пост не найден")

    if post.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Редактировать пост может только автор")

    clean_content = sanitize_html(post_data.content.strip())
    if not clean_content or not clean_content.replace("<p></p>", "").strip():
        raise HTTPException(status_code=400, detail="Содержимое поста не может быть пустым")

    post.content = clean_content
    db.commit()
    db.refresh(post)

    author = db.query(models.User).filter(models.User.id == post.author_id).first()
    return schemas.PostResponse(
        id=post.id,
        author_id=post.author_id,
        author_username=author.username if author else "Неизвестный",
        author_avatar=author.avatar if author else None,
        wall_owner_id=post.wall_owner_id,
        content=post.content,
        created_at=post.created_at,
    )


@router.delete("/wall/posts/{post_id}")
def delete_wall_post(
    post_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Удалить пост. Может удалить автор поста или владелец стены."""
    post = db.query(models.UserPost).filter(models.UserPost.id == post_id).first()
    if not post:
        raise HTTPException(status_code=404, detail="Пост не найден")

    if post.author_id != current_user.id and post.wall_owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Нет прав для удаления этого поста")

    db.delete(post)
    db.commit()
    return {"detail": "Пост удалён"}


# ==================== FRIENDS ====================

@router.post("/friends/request", response_model=schemas.FriendshipResponse)
def send_friend_request(
    body: schemas.FriendshipRequest,
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Отправить запрос на дружбу."""
    if body.friend_id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя добавить самого себя в друзья")

    friend = db.query(models.User).filter(models.User.id == body.friend_id).first()
    if not friend:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    if _has_block_between(db, current_user.id, friend.id):
        raise HTTPException(status_code=403, detail=FRIEND_REQUEST_BLOCKED_DETAIL)
    if (friend.friend_request_privacy or AUDIENCE_ALL) == AUDIENCE_NOBODY:
        raise HTTPException(status_code=403, detail=FRIEND_REQUEST_DISABLED_DETAIL)

    existing = db.query(models.Friendship).filter(
        (
            (models.Friendship.user_id == current_user.id) &
            (models.Friendship.friend_id == body.friend_id)
        ) | (
            (models.Friendship.user_id == body.friend_id) &
            (models.Friendship.friend_id == current_user.id)
        )
    ).first()

    if existing:
        if existing.status == "accepted":
            raise HTTPException(status_code=400, detail="Вы уже друзья")
        else:
            raise HTTPException(status_code=400, detail="Запрос на дружбу уже существует")

    friendship = models.Friendship(
        user_id=current_user.id,
        friend_id=body.friend_id,
        status="pending",
    )
    db.add(friendship)
    db.commit()
    db.refresh(friendship)

    background_tasks.add_task(
        send_social_notification,
        friend.id,
        f"{current_user.username} хочет добавить вас в друзья",
        "friend_request",
        {
            "from_user_id": current_user.id,
            "from_username": current_user.username,
            "friendship_id": friendship.id,
        },
    )
    return friendship


@router.put("/friends/request/{friendship_id}/accept", response_model=schemas.FriendshipResponse)
def accept_friend_request(
    friendship_id: int,
    background_tasks: BackgroundTasks,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Принять запрос на дружбу."""
    friendship = db.query(models.Friendship).filter(models.Friendship.id == friendship_id).first()
    if not friendship:
        raise HTTPException(status_code=404, detail="Запрос на дружбу не найден")

    if friendship.friend_id != current_user.id:
        raise HTTPException(status_code=403, detail="Только получатель может принять запрос на дружбу")

    if friendship.status == "accepted":
        raise HTTPException(status_code=400, detail="Запрос уже принят")

    friendship.status = "accepted"
    db.commit()
    db.refresh(friendship)

    # Notify the original requester that the request was accepted.
    background_tasks.add_task(
        send_social_notification,
        friendship.user_id,
        f"{current_user.username} теперь у вас в друзьях",
        "friend_accepted",
        {"user_id": current_user.id, "username": current_user.username},
    )
    return friendship


@router.delete("/friends/request/{friendship_id}")
def reject_friend_request(
    friendship_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Отклонить/отменить запрос на дружбу."""
    friendship = db.query(models.Friendship).filter(models.Friendship.id == friendship_id).first()
    if not friendship:
        raise HTTPException(status_code=404, detail="Запрос на дружбу не найден")

    if friendship.user_id != current_user.id and friendship.friend_id != current_user.id:
        raise HTTPException(status_code=403, detail="Нет прав для отмены этого запроса")

    db.delete(friendship)
    db.commit()
    return {"detail": "Запрос на дружбу отклонён"}


@router.get("/friends/requests/incoming", response_model=List[schemas.FriendRequestResponse])
def get_incoming_friend_requests(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить входящие запросы на дружбу."""
    requests = (
        db.query(models.Friendship, models.User)
        .join(models.User, models.User.id == models.Friendship.user_id)
        .filter(
            models.Friendship.friend_id == current_user.id,
            models.Friendship.status == "pending",
        )
        .order_by(models.Friendship.created_at.desc())
        .all()
    )

    result = []
    for friendship, sender in requests:
        result.append(schemas.FriendRequestResponse(
            id=friendship.id,
            user=schemas.FriendResponse(
                id=sender.id,
                username=sender.username,
                avatar=sender.avatar,
            ),
            created_at=friendship.created_at,
        ))
    return result


@router.get("/friends/requests/outgoing", response_model=List[schemas.FriendRequestResponse])
def get_outgoing_friend_requests(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить исходящие запросы на дружбу."""
    requests = (
        db.query(models.Friendship, models.User)
        .join(models.User, models.User.id == models.Friendship.friend_id)
        .filter(
            models.Friendship.user_id == current_user.id,
            models.Friendship.status == "pending",
        )
        .order_by(models.Friendship.created_at.desc())
        .all()
    )

    result = []
    for friendship, target in requests:
        result.append(schemas.FriendRequestResponse(
            id=friendship.id,
            user=schemas.FriendResponse(
                id=target.id,
                username=target.username,
                avatar=target.avatar,
            ),
            created_at=friendship.created_at,
        ))
    return result


@router.get("/{user_id}/friends", response_model=List[schemas.FriendResponse])
def get_user_friends(
    user_id: int,
    current_user: Optional[models.User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Получить список друзей пользователя."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    if not _audience_allows(db, user, current_user, user.friends_list_privacy):
        raise HTTPException(status_code=403, detail=FRIENDS_HIDDEN_DETAIL)

    friends_as_sender = (
        db.query(models.User)
        .join(models.Friendship, models.Friendship.friend_id == models.User.id)
        .filter(
            models.Friendship.user_id == user_id,
            models.Friendship.status == "accepted",
        )
        .all()
    )

    friends_as_receiver = (
        db.query(models.User)
        .join(models.Friendship, models.Friendship.user_id == models.User.id)
        .filter(
            models.Friendship.friend_id == user_id,
            models.Friendship.status == "accepted",
        )
        .all()
    )

    all_friends = {u.id: u for u in friends_as_sender + friends_as_receiver}
    return [
        schemas.FriendResponse(
            id=u.id,
            username=u.username,
            avatar=u.avatar,
            last_active_at=_visible_last_active_at(u, current_user),
        )
        for u in all_friends.values()
    ]


@router.delete("/friends/{friend_id}")
def remove_friend(
    friend_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Удалить друга."""
    friendship = db.query(models.Friendship).filter(
        models.Friendship.status == "accepted",
        (
            (models.Friendship.user_id == current_user.id) &
            (models.Friendship.friend_id == friend_id)
        ) | (
            (models.Friendship.user_id == friend_id) &
            (models.Friendship.friend_id == current_user.id)
        )
    ).first()

    if not friendship:
        raise HTTPException(status_code=404, detail="Дружба не найдена")

    db.delete(friendship)
    db.commit()
    return {"detail": "Друг удалён"}


# ==================== USER CHARACTERS ====================

@router.get("/{user_id}/characters", response_model=schemas.UserCharactersResponse)
async def get_user_characters(
    user_id: int,
    db: Session = Depends(get_db),
):
    """Получить список персонажей пользователя."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    relations = db.query(models.UserCharacter).filter(
        models.UserCharacter.user_id == user_id
    ).all()

    character_ids = [r.character_id for r in relations]

    characters = []
    if character_ids:
        # Fetch character info and post stats in parallel
        # FEAT-212: public list -> masked (a caravan escort must not be revealed).
        char_tasks = [_fetch_character_short(cid, masked=True) for cid in character_ids]
        post_stats_task = _fetch_character_post_stats(character_ids)
        char_results, post_stats = await asyncio.gather(
            asyncio.gather(*char_tasks),
            post_stats_task,
        )
        for char_data in char_results:
            if char_data:
                cid_str = str(char_data["id"])
                stats = post_stats.get(cid_str, {})
                characters.append(schemas.UserCharacterItem(
                    id=char_data["id"],
                    name=char_data["name"],
                    avatar=char_data.get("avatar"),
                    level=char_data.get("level"),
                    rp_posts_count=stats.get("count", 0),
                    last_rp_post_date=stats.get("last_date"),
                    id_race=char_data.get("id_race"),
                    id_class=char_data.get("id_class"),
                    id_subrace=char_data.get("id_subrace"),
                    race_name=char_data.get("race_name"),
                    class_name=char_data.get("class_name"),
                    subrace_name=char_data.get("subrace_name"),
                ))

    return schemas.UserCharactersResponse(characters=characters)


# ==================== USER PROFILE ====================

@router.get(
    "/{user_id}/profile",
    response_model=None,
    responses={
        200: {
            "description": (
                "Владелец профиля и админ/модератор получают UserProfileResponse "
                "(в character есть currency_balance); любой другой зритель — "
                "UserProfileStrangerResponse без этого ключа."
            )
        }
    },
)
async def get_user_profile(
    user_id: int,
    current_user: Optional[models.User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Получить полный профиль пользователя.

    FEAT-171 §3.4 U1: золото персонажа — приватное. Чужому зрителю ключ
    `character.currency_balance` не отдаётся вовсе (его нет в JSON, а не null);
    `/users/me` по-прежнему отдаёт баланс для счётчика в шапке.
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    viewer_permissions = _viewer_permissions(db, user, current_user)

    # Post stats — they reveal wall activity, so only for viewers allowed to see the wall
    post_stats = None
    if viewer_permissions.can_view_wall:
        total_posts = db.query(func.count(models.UserPost.id)).filter(
            models.UserPost.wall_owner_id == user_id
        ).scalar()

        last_post_date = db.query(func.max(models.UserPost.created_at)).filter(
            models.UserPost.wall_owner_id == user_id
        ).scalar()

        post_stats = schemas.PostStatsResponse(
            total_posts=total_posts or 0,
            last_post_date=last_post_date,
        )

    # Character info
    character_data = None
    if user.current_character:
        # FEAT-212: strangers get the masked card (escort location frozen, lock hidden).
        is_own_profile = bool(current_user and current_user.id == user_id)
        character_data = await _fetch_character_short(user.current_character, masked=not is_own_profile)

    # Friendship status
    is_friend = None
    friendship_status = None
    friendship_id = None

    if current_user and current_user.id != user_id:
        friendship = db.query(models.Friendship).filter(
            (
                (models.Friendship.user_id == current_user.id) &
                (models.Friendship.friend_id == user_id)
            ) | (
                (models.Friendship.user_id == user_id) &
                (models.Friendship.friend_id == current_user.id)
            )
        ).first()

        if friendship:
            friendship_id = friendship.id
            if friendship.status == "accepted":
                is_friend = True
                friendship_status = "accepted"
            elif friendship.user_id == current_user.id:
                is_friend = False
                friendship_status = "pending_sent"
            else:
                is_friend = False
                friendship_status = "pending_received"
        else:
            is_friend = False
            friendship_status = "none"

    # Parse profile_style_settings JSON string back to dict
    style_settings = None
    if user.profile_style_settings:
        try:
            style_settings = json.loads(user.profile_style_settings)
        except (json.JSONDecodeError, TypeError):
            style_settings = None

    # FEAT-171 §5 #4: страховка на случай, если `_fetch_character_short`
    # однажды начнёт возвращать модель вместо dict — Pydantic v1 пропустил бы
    # экземпляр подкласса `CharacterShort` вместе с `currency_balance` даже в
    # ответ чужому зрителю.
    if isinstance(character_data, BaseModel):
        character_data = character_data.dict()

    # Золото видит только сам владелец профиля и админ/модератор с правом
    # `characters:read` — FEAT-171 §5 #5: та же формула, что и в
    # `visibility.can_view_private` четырёх сервисов фичи. Роли самой по себе
    # мало: у модератора право может быть отозвано.
    may_see_gold = current_user is not None and (
        current_user.id == user_id
        or _is_privileged_viewer(db, current_user, CHARACTER_PRIVATE_PERMISSION)
    )
    response_cls = (
        schemas.UserProfileResponse if may_see_gold
        else schemas.UserProfileStrangerResponse
    )

    return response_cls(
        id=user.id,
        username=user.username,
        avatar=user.avatar,
        registered_at=user.registered_at,
        character=character_data,
        post_stats=post_stats,
        is_friend=is_friend,
        friendship_status=friendship_status,
        friendship_id=friendship_id,
        profile_bg_color=user.profile_bg_color,
        profile_bg_image=user.profile_bg_image,
        nickname_color=user.nickname_color,
        avatar_frame=user.avatar_frame,
        avatar_effect_color=user.avatar_effect_color,
        status_text=user.status_text,
        profile_bg_position=user.profile_bg_position,
        post_color=user.post_color,
        profile_style_settings=style_settings,
        chat_background=user.chat_background,
        last_active_at=_visible_last_active_at(user, current_user),
        activity_points=user.activity_points or 0,
        viewer_permissions=viewer_permissions,
    )


# ==================== ACTIVITY POINTS ====================

class ActivityIncrementRequest(BaseModel):
    # FEAT-169 §3.1: раньше значение не валидировалось — отрицательное число
    # списывало очки активности. Pydantic v1 синтаксис.
    points: int = Field(1, ge=1, le=100)

class ActivityIncrementResponse(BaseModel):
    activity_points: int

@router.post("/internal/{user_id}/activity/increment", response_model=ActivityIncrementResponse)
def increment_activity_points(
    user_id: int,
    body: ActivityIncrementRequest,
    db: Session = Depends(get_db),
    _: None = Depends(verify_internal_token),
):
    """Increment activity points for a user.

    FEAT-169 §3.2: маршрут переехал с `/users/{uid}/activity/increment` под
    закрытый префикс `/users/internal/` (nginx отдаёт 403 снаружи) и требует
    заголовок X-Internal-Token. Единственный вызывающий —
    notification-service после отправки сообщения в чат.
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    new_value = (user.activity_points or 0) + body.points
    user.activity_points = new_value
    db.commit()

    return ActivityIncrementResponse(activity_points=new_value)


# ==================== DIAMONDS (internal) ====================


class DiamondOperationRequest(BaseModel):
    amount: int
    reason: str


class DiamondResponse(BaseModel):
    user_id: int
    diamonds: int


@router.get(
    "/internal/{user_id}/diamonds",
    response_model=DiamondResponse,
    dependencies=[Depends(verify_internal_token)],
)
def get_user_diamonds(
    user_id: int,
    db: Session = Depends(get_db),
):
    """Получить баланс алмазов пользователя. Внутренний эндпоинт (service-to-service).

    FEAT-170: требует заголовок X-Internal-Token (nginx остаётся вторым слоем).
    Вызывающих в репозитории нет — маршрут закрыт, но не удалён (§3.9).
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return DiamondResponse(user_id=user.id, diamonds=user.diamonds or 0)


@router.post(
    "/internal/{user_id}/diamonds/add",
    response_model=DiamondResponse,
    dependencies=[Depends(verify_internal_token)],
)
def add_user_diamonds(
    user_id: int,
    body: DiamondOperationRequest,
    db: Session = Depends(get_db),
):
    """Начислить алмазы пользователю. Внутренний эндпоинт (service-to-service).

    FEAT-170: премиальная валюта, начисление не ограничено сверху — маршрут
    требует заголовок X-Internal-Token. Единственный вызывающий —
    battle-pass-service (`crud.py` `_deliver_diamonds`).
    """
    if body.amount <= 0:
        raise HTTPException(status_code=400, detail="Сумма должна быть положительной")

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    user.diamonds = (user.diamonds or 0) + body.amount
    db.commit()
    db.refresh(user)

    return DiamondResponse(user_id=user.id, diamonds=user.diamonds)


@router.post(
    "/internal/{user_id}/diamonds/spend",
    response_model=DiamondResponse,
    dependencies=[Depends(verify_internal_token)],
)
def spend_user_diamonds(
    user_id: int,
    body: DiamondOperationRequest,
    db: Session = Depends(get_db),
):
    """Списать алмазы у пользователя. Внутренний эндпоинт (service-to-service).

    FEAT-170: требует заголовок X-Internal-Token. Вызывающих в репозитории нет —
    маршрут закрыт, но не удалён (§3.9).
    """
    if body.amount <= 0:
        raise HTTPException(status_code=400, detail="Сумма должна быть положительной")

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    current_diamonds = user.diamonds or 0
    if current_diamonds < body.amount:
        raise HTTPException(status_code=400, detail="Недостаточно алмазов")

    user.diamonds = current_diamonds - body.amount
    db.commit()
    db.refresh(user)

    return DiamondResponse(user_id=user.id, diamonds=user.diamonds)


# ==================== DONATE COINS (internal, FEAT-265) ====================

DONATE_COINS_MAX_CREDIT = 1_000_000


class DonateCoinCreditRequest(BaseModel):
    amount: int
    reason: str = Field(..., min_length=1, max_length=64)
    idempotency_key: str = Field(..., min_length=1, max_length=128)


class DonateCoinResponse(BaseModel):
    user_id: int
    donate_coins: int
    duplicate: bool = False


@router.post(
    "/internal/{user_id}/donate-coins/credit",
    response_model=DonateCoinResponse,
    dependencies=[Depends(verify_internal_token)],
)
def credit_user_donate_coins(
    user_id: int,
    body: DonateCoinCreditRequest,
    db: Session = Depends(get_db),
):
    """Начислить донат-монеты аккаунту. Внутренний эндпоинт (service-to-service).

    FEAT-265: exactly-once — a repeat with the same `idempotency_key` adds nothing and answers
    `duplicate=true`; the same key for another user → 409. Caller: battle-pass-service (Карты Таро).
    """
    if body.amount <= 0 or body.amount > DONATE_COINS_MAX_CREDIT:
        raise HTTPException(status_code=400, detail=f"Сумма должна быть от 1 до {DONATE_COINS_MAX_CREDIT}")

    def _existing():
        return db.query(models.DonateCoinLedger).filter(
            models.DonateCoinLedger.idempotency_key == body.idempotency_key).first()

    def _duplicate(row):
        if row.user_id != user_id:
            raise HTTPException(status_code=409, detail="Ключ операции уже использован для другого аккаунта")
        user_row = db.query(models.User).filter(models.User.id == user_id).first()
        return DonateCoinResponse(user_id=user_id, donate_coins=(user_row.donate_coins or 0) if user_row else 0,
                                  duplicate=True)

    existing = _existing()
    if existing:
        return _duplicate(existing)

    user = db.query(models.User).filter(models.User.id == user_id).with_for_update().first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    db.add(models.DonateCoinLedger(
        user_id=user_id, amount=body.amount, reason=body.reason, idempotency_key=body.idempotency_key,
    ))
    user.donate_coins = (user.donate_coins or 0) + body.amount
    try:
        db.commit()
    except IntegrityError:
        # Lost a race with the same key between the check above and the insert.
        db.rollback()
        existing = _existing()
        if existing:
            return _duplicate(existing)
        raise
    db.refresh(user)
    return DonateCoinResponse(user_id=user.id, donate_coins=user.donate_coins)


# ==================== BLOCKING ====================

@router.post("/blocks/{blocked_user_id}", response_model=schemas.UserBlockResponse, status_code=201)
def block_user(
    blocked_user_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Заблокировать пользователя."""
    if blocked_user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя заблокировать самого себя")

    # Check that target user exists
    target = db.query(models.User).filter(models.User.id == blocked_user_id).first()
    if not target:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    # Check for duplicate
    existing = db.query(models.UserBlock).filter(
        models.UserBlock.user_id == current_user.id,
        models.UserBlock.blocked_user_id == blocked_user_id,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail="Пользователь уже заблокирован")

    block = models.UserBlock(
        user_id=current_user.id,
        blocked_user_id=blocked_user_id,
    )
    db.add(block)
    db.commit()
    db.refresh(block)
    return block


@router.delete("/blocks/{blocked_user_id}")
def unblock_user(
    blocked_user_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Разблокировать пользователя."""
    block = db.query(models.UserBlock).filter(
        models.UserBlock.user_id == current_user.id,
        models.UserBlock.blocked_user_id == blocked_user_id,
    ).first()
    if not block:
        raise HTTPException(status_code=404, detail="Блокировка не найдена")

    db.delete(block)
    db.commit()
    return {"detail": "Пользователь разблокирован"}


@router.get("/blocks", response_model=schemas.UserBlockListResponse)
def list_blocks(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Список заблокированных пользователей."""
    blocks = (
        db.query(models.UserBlock, models.User)
        .join(models.User, models.User.id == models.UserBlock.blocked_user_id)
        .filter(models.UserBlock.user_id == current_user.id)
        .order_by(models.UserBlock.created_at.desc())
        .all()
    )
    items = [
        schemas.UserBlockListItem(
            id=block.id,
            user_id=block.user_id,
            blocked_user_id=block.blocked_user_id,
            blocked_username=user.username,
            created_at=block.created_at,
        )
        for block, user in blocks
    ]
    return schemas.UserBlockListResponse(items=items)


@router.get("/blocks/check/{other_user_id}", response_model=schemas.BlockCheckResponse)
def check_block(
    other_user_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Проверить блокировку между текущим пользователем и другим (в обе стороны)."""
    blocked_by_me = db.query(models.UserBlock).filter(
        models.UserBlock.user_id == current_user.id,
        models.UserBlock.blocked_user_id == other_user_id,
    ).first() is not None

    blocked_by_them = db.query(models.UserBlock).filter(
        models.UserBlock.user_id == other_user_id,
        models.UserBlock.blocked_user_id == current_user.id,
    ).first() is not None

    return schemas.BlockCheckResponse(
        is_blocked=blocked_by_me or blocked_by_them,
        blocked_by_me=blocked_by_me,
        blocked_by_them=blocked_by_them,
    )


# ==================== MESSAGE PRIVACY ====================

@router.put("/me/message-privacy", response_model=schemas.MessagePrivacyResponse)
def update_message_privacy(
    data: schemas.MessagePrivacyUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Обновить настройку приватности сообщений."""
    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    user.message_privacy = data.message_privacy
    db.commit()
    db.refresh(user)
    return schemas.MessagePrivacyResponse(message_privacy=user.message_privacy)


@router.get("/friends/check/{friend_id}", response_model=schemas.FriendCheckResponse)
def check_friendship(
    friend_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Быстрая проверка — являются ли два пользователя друзьями."""
    friendship = db.query(models.Friendship).filter(
        models.Friendship.status == "accepted",
        (
            (models.Friendship.user_id == current_user.id) &
            (models.Friendship.friend_id == friend_id)
        ) | (
            (models.Friendship.user_id == friend_id) &
            (models.Friendship.friend_id == current_user.id)
        )
    ).first()
    return schemas.FriendCheckResponse(is_friend=friendship is not None)


@router.get("/{user_id}/presence-visibility", response_model=schemas.PresenceVisibilityResponse)
def get_user_presence_visibility(
    user_id: int,
    db: Session = Depends(get_db),
):
    """Показывает ли пользователь свой онлайн-статус. Используется notification-service."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return schemas.PresenceVisibilityResponse(show_online=user.show_online is not False)


@router.get("/{user_id}/message-privacy", response_model=schemas.MessagePrivacyResponse)
def get_user_message_privacy(
    user_id: int,
    db: Session = Depends(get_db),
):
    """Получить настройку приватности сообщений пользователя. Используется notification-service."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    return schemas.MessagePrivacyResponse(message_privacy=user.message_privacy or "all")


# ==================== COSMETICS — PUBLIC CATALOG ====================

@router.get("/cosmetics/frames", response_model=schemas.CosmeticFrameListResponse)
def list_cosmetic_frames(
    db: Session = Depends(get_db),
):
    """Получить каталог всех рамок (публичный)."""
    frames = get_all_frames(db)
    return schemas.CosmeticFrameListResponse(
        items=[schemas.CosmeticFrameResponse.from_orm(f) for f in frames]
    )


@router.get("/cosmetics/backgrounds", response_model=schemas.CosmeticBackgroundListResponse)
def list_cosmetic_backgrounds(
    db: Session = Depends(get_db),
):
    """Получить каталог всех подложек."""
    backgrounds = get_all_backgrounds(db)
    return schemas.CosmeticBackgroundListResponse(
        items=[schemas.CosmeticBackgroundResponse.from_orm(bg) for bg in backgrounds]
    )


# ==================== COSMETICS — USER COLLECTION ====================

@router.get("/cosmetics/my/frames", response_model=schemas.UserFramesResponse)
def get_my_frames(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить разблокированные рамки текущего пользователя."""
    items = get_user_unlocked_frames(db, current_user.id)
    return schemas.UserFramesResponse(
        items=[schemas.UserCosmeticFrameItem(**item) for item in items],
        active_slug=current_user.avatar_frame,
    )


@router.get("/cosmetics/my/backgrounds", response_model=schemas.UserBackgroundsResponse)
def get_my_backgrounds(
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Получить разблокированные подложки текущего пользователя."""
    items = get_user_unlocked_backgrounds(db, current_user.id)
    return schemas.UserBackgroundsResponse(
        items=[schemas.UserCosmeticBackgroundItem(**item) for item in items],
        active_slug=current_user.chat_background,
    )


@router.put("/cosmetics/my/frame", response_model=schemas.EquipFrameResponse)
def equip_frame(
    data: schemas.EquipFrameRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Экипировать или снять рамку."""
    if data.slug is None:
        # Unequip
        user = db.query(models.User).filter(models.User.id == current_user.id).first()
        user.avatar_frame = None
        db.commit()
        return schemas.EquipFrameResponse(active_frame=None)

    # Validate slug exists
    frame = get_frame_by_slug(db, data.slug)
    if not frame:
        raise HTTPException(status_code=404, detail="Рамка не найдена")

    # Validate ownership
    if not user_can_equip_frame(db, current_user.id, data.slug):
        raise HTTPException(status_code=403, detail="У вас нет доступа к этой рамке")

    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    user.avatar_frame = data.slug
    db.commit()
    return schemas.EquipFrameResponse(active_frame=data.slug)


@router.put("/cosmetics/my/background", response_model=schemas.EquipBackgroundResponse)
def equip_background(
    data: schemas.EquipBackgroundRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Экипировать или снять подложку."""
    if data.slug is None:
        user = db.query(models.User).filter(models.User.id == current_user.id).first()
        user.chat_background = None
        db.commit()
        return schemas.EquipBackgroundResponse(active_background=None)

    bg = get_background_by_slug(db, data.slug)
    if not bg:
        raise HTTPException(status_code=404, detail="Подложка не найдена")

    if not user_can_equip_background(db, current_user.id, data.slug):
        raise HTTPException(status_code=403, detail="У вас нет доступа к этой подложке")

    user = db.query(models.User).filter(models.User.id == current_user.id).first()
    user.chat_background = data.slug
    db.commit()
    return schemas.EquipBackgroundResponse(active_background=data.slug)


# ==================== COSMETICS — ADMIN CRUD ====================

@router.post("/admin/cosmetics/frames", response_model=schemas.CosmeticFrameResponse, status_code=201)
def admin_create_frame(
    data: schemas.CosmeticFrameCreate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Создать новую рамку. Требуется разрешение cosmetics:create."""
    require_permission(db, current_user, "cosmetics:create")

    # Check slug uniqueness
    existing = get_frame_by_slug(db, data.slug)
    if existing:
        raise HTTPException(status_code=409, detail="Рамка с таким slug уже существует")

    frame = create_frame(db, data.dict())
    return schemas.CosmeticFrameResponse.from_orm(frame)


@router.put("/admin/cosmetics/frames/{frame_id}", response_model=schemas.CosmeticFrameResponse)
def admin_update_frame(
    frame_id: int,
    data: schemas.CosmeticFrameUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Обновить рамку. Требуется разрешение cosmetics:update."""
    require_permission(db, current_user, "cosmetics:update")

    frame = get_frame_by_id(db, frame_id)
    if not frame:
        raise HTTPException(status_code=404, detail="Рамка не найдена")

    # Check slug uniqueness if changing
    update_data = data.dict(exclude_unset=True)
    if "slug" in update_data and update_data["slug"] != frame.slug:
        existing = get_frame_by_slug(db, update_data["slug"])
        if existing:
            raise HTTPException(status_code=409, detail="Рамка с таким slug уже существует")

    frame = update_frame(db, frame, update_data)
    return schemas.CosmeticFrameResponse.from_orm(frame)


@router.delete("/admin/cosmetics/frames/{frame_id}")
def admin_delete_frame(
    frame_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Удалить рамку. Требуется разрешение cosmetics:delete."""
    require_permission(db, current_user, "cosmetics:delete")

    frame = get_frame_by_id(db, frame_id)
    if not frame:
        raise HTTPException(status_code=404, detail="Рамка не найдена")

    delete_frame(db, frame)
    return {"deleted": True}


@router.post("/admin/cosmetics/backgrounds", response_model=schemas.CosmeticBackgroundResponse, status_code=201)
def admin_create_background(
    data: schemas.CosmeticBackgroundCreate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Создать новую подложку. Требуется разрешение cosmetics:create."""
    require_permission(db, current_user, "cosmetics:create")

    existing = get_background_by_slug(db, data.slug)
    if existing:
        raise HTTPException(status_code=409, detail="Подложка с таким slug уже существует")

    bg = create_background(db, data.dict())
    return schemas.CosmeticBackgroundResponse.from_orm(bg)


@router.put("/admin/cosmetics/backgrounds/{bg_id}", response_model=schemas.CosmeticBackgroundResponse)
def admin_update_background(
    bg_id: int,
    data: schemas.CosmeticBackgroundUpdate,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Обновить подложку. Требуется разрешение cosmetics:update."""
    require_permission(db, current_user, "cosmetics:update")

    bg = get_background_by_id(db, bg_id)
    if not bg:
        raise HTTPException(status_code=404, detail="Подложка не найдена")

    update_data = data.dict(exclude_unset=True)
    if "slug" in update_data and update_data["slug"] != bg.slug:
        existing = get_background_by_slug(db, update_data["slug"])
        if existing:
            raise HTTPException(status_code=409, detail="Подложка с таким slug уже существует")

    bg = update_background(db, bg, update_data)
    return schemas.CosmeticBackgroundResponse.from_orm(bg)


@router.delete("/admin/cosmetics/backgrounds/{bg_id}")
def admin_delete_background(
    bg_id: int,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Удалить подложку. Требуется разрешение cosmetics:delete."""
    require_permission(db, current_user, "cosmetics:delete")

    bg = get_background_by_id(db, bg_id)
    if not bg:
        raise HTTPException(status_code=404, detail="Подложка не найдена")

    delete_background(db, bg)
    return {"deleted": True}


@router.post("/admin/cosmetics/grant", response_model=schemas.CosmeticGrantResponse)
def admin_grant_cosmetic(
    data: schemas.CosmeticGrantRequest,
    current_user: models.User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Выдать косметику пользователю. Требуется разрешение cosmetics:create."""
    require_permission(db, current_user, "cosmetics:create")

    # Check user exists
    target_user = db.query(models.User).filter(models.User.id == data.user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    unlocked, reason = grant_cosmetic_to_user(db, data.user_id, data.cosmetic_type, data.cosmetic_slug, source="admin")
    return schemas.CosmeticGrantResponse(granted=True)


# ==================== COSMETICS — INTERNAL (service-to-service) ====================

@router.post(
    "/internal/{user_id}/cosmetics/unlock",
    response_model=schemas.CosmeticUnlockResponse,
    dependencies=[Depends(verify_internal_token)],
)
def internal_unlock_cosmetic(
    user_id: int,
    data: schemas.CosmeticUnlockRequest,
    db: Session = Depends(get_db),
):
    """Разблокировать косметику для пользователя. Внутренний эндпоинт (service-to-service).

    FEAT-170: покупаемые предметы (рамки, фоны чата) — маршрут требует заголовок
    X-Internal-Token. Единственный вызывающий — battle-pass-service
    (`crud.py` `_deliver_cosmetic`).
    """
    # Check user exists
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    unlocked, reason = grant_cosmetic_to_user(db, user_id, data.cosmetic_type, data.cosmetic_slug, source=data.source)
    return schemas.CosmeticUnlockResponse(unlocked=unlocked, reason=reason)


# ==================== GET USER BY ID (catch-all, must be last) ====================

@router.get(
    "/{user_id}",
    response_model=None,
    responses={
        200: {
            "description": (
                "Сам пользователь и админ/модератор с правом users:read получают "
                "UserRead (с e-mail); любой другой зритель — UserPublicRead без него."
            )
        }
    },
)
def get_user_by_id(
    user_id: int,
    current_user: Optional[models.User] = Depends(get_optional_user),
    db: Session = Depends(get_db),
):
    """Карточка пользователя по id.

    FEAT-171 §5 #2: маршрут не имел никакой авторизации и отдавал анонимному
    вызывающему `email` реального человека. E-mail — персональные данные, он
    остаётся только владельцу учётки и админу/модератору с правом
    `users:read`. Все межсервисные вызывающие (character-service
    `main.py`, locations-service `crud.py`) читают отсюда только `username`,
    поэтому внутренний двойник не нужен.
    """
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="Пользователь не найден")

    may_see_email = current_user is not None and (
        current_user.id == user_id
        or _is_privileged_viewer(db, current_user, USER_PRIVATE_PERMISSION)
    )
    schema = schemas.UserRead if may_see_email else schemas.UserPublicRead
    return schema.from_orm(user)


app.include_router(router)
