from typing import Optional, List
from pydantic import BaseModel, EmailStr, StrictBool, StrictInt, StrictStr, validator
from datetime import datetime

# Базовая схема пользователя
class UserBase(BaseModel):
    email: EmailStr
    username: str
    role: Optional[str] = 'user'

    @validator('username')
    def validate_username(cls, v):
        if len(v) < 2:
            raise ValueError('Никнейм должен содержать минимум 2 символа')
        if len(v) > 30:
            raise ValueError('Никнейм не должен превышать 30 символов')
        return v

PASSWORD_MIN_LENGTH = 6
PASSWORD_MAX_LENGTH = 128


def password_rule_error(v: str) -> Optional[str]:
    """Russian error message if the password breaks the registration rule, else None.

    Shared by registration (pydantic validator) and the password change
    endpoint (which reports it as a 400 with this message).
    """
    if len(v) < PASSWORD_MIN_LENGTH:
        return 'Пароль должен содержать минимум 6 символов'
    if len(v) > PASSWORD_MAX_LENGTH:
        return 'Пароль слишком длинный'
    return None


# Схема для создания пользователя (регистрация)
class UserCreate(UserBase):
    password: str  # Пароль пользователя

    @validator('password')
    def validate_password(cls, v):
        error = password_rule_error(v)
        if error:
            raise ValueError(error)
        return v

# Схема для входа пользователя (логин)
class Login(BaseModel):
    identifier: str
    password: str

# Схема запроса обновления токенов (refresh)
class RefreshRequest(BaseModel):
    refresh_token: str

# Схема ответа с парой токенов (используется в /users/refresh)
class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


# ── Account security: sessions, password and email change ──

class LogoutRequest(BaseModel):
    refresh_token: str


class SessionItem(BaseModel):
    id: str
    created_at: datetime
    last_used_at: datetime
    user_agent: Optional[str] = None
    current: bool


class SessionListResponse(BaseModel):
    sessions: List[SessionItem]


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str


class EmailChangeRequest(BaseModel):
    new_email: EmailStr
    password: str

class UserCharacterCreate(BaseModel):
    user_id: int
    character_id: int

class UserPublicRead(BaseModel):
    """Карточка пользователя без персональных данных (FEAT-171 §5 #2).

    `GET /users/{id}` и `GET /users/admins` отдавали анонимному вызывающему
    `email` реального человека. Публичная схема — база, приватная (`UserRead`)
    лишь добавляет к ней поля: новое поле, добавленное в приватную схему,
    не может «просочиться» в публичную по наследству.
    """

    id: int
    username: str
    role: str
    avatar: str | None
    registered_at: datetime | None

    class Config:
        orm_mode = True


class UserRead(UserPublicRead):
    """Та же карточка плюс e-mail. Только владелец и админ/модератор."""

    email: str

class LocationShort(BaseModel):
    id: int
    name: str
    image_url: Optional[str] = ""

class CharacterShortPublic(BaseModel):
    """Карточка персонажа без золота (FEAT-171 §3.4 U1).

    Полная `CharacterShort` наследуется отсюда и лишь добавляет
    `currency_balance`, так что второго списка полей не существует.
    """

    id: int
    name: str
    avatar: str
    level: Optional[int] = None
    current_location: Optional[LocationShort] = None
    id_class: Optional[int] = None
    id_race: Optional[int] = None
    id_subrace: Optional[int] = None
    race_name: Optional[str] = None
    class_name: Optional[str] = None
    subrace_name: Optional[str] = None


class CharacterShort(CharacterShortPublic):
    currency_balance: Optional[int] = None
    # FEAT-175: activity lock of the owner's current character (dungeon run /
    # knocked out) — {"locked", "reason", "until", "dungeon_session_id"}.
    activity_lock: Optional[dict] = None
    # FEAT-180 stage 7: {house_id, house_name, room_id, room_name} while inside a house (/me only).
    current_house: Optional[dict] = None

class ClearCurrentCharacterRequest(BaseModel):
    character_id: int

class MeResponse(BaseModel):
    # базовые поля пользователя
    id: int
    email: EmailStr
    username: str
    avatar: Optional[str] = None
    balance: Optional[int] = 0
    diamonds: int = 0
    donate_coins: int = 0  # FEAT-265: future premium currency (account level)
    role: Optional[str] = "user"

    # RBAC fields
    role_display_name: Optional[str] = None
    permissions: List[str] = []

    # новые поля
    current_character_id: Optional[int] = None
    character: Optional[CharacterShort] = None

    # Account-level personal site background (null when unset)
    site_background_url: Optional[str] = None


class PostCreate(BaseModel):
    content: str


class PostResponse(BaseModel):
    id: int
    author_id: int
    author_username: str
    author_avatar: Optional[str] = None
    wall_owner_id: int
    content: str
    created_at: datetime

    class Config:
        orm_mode = True


class PostStatsResponse(BaseModel):
    total_posts: int
    last_post_date: Optional[datetime] = None


class FriendshipRequest(BaseModel):
    friend_id: int


class FriendshipResponse(BaseModel):
    id: int
    user_id: int
    friend_id: int
    status: str
    created_at: datetime

    class Config:
        orm_mode = True


class FriendResponse(BaseModel):
    id: int
    username: str
    avatar: Optional[str] = None
    last_active_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class FriendRequestResponse(BaseModel):
    id: int
    user: FriendResponse
    created_at: datetime


class ViewerPermissions(BaseModel):
    """What the current (optional) viewer may do on a profile — privacy settings."""

    can_view_wall: bool
    can_post_wall: bool
    can_view_friends: bool
    can_send_friend_request: bool


class UserProfileStrangerResponse(BaseModel):
    """Профиль пользователя без золота персонажа (FEAT-171 §3.4 U1).

    Отдаётся всем, кроме самого владельца профиля и админа/модератора с
    правом `characters:read`: ключа `currency_balance` внутри `character`
    в таком ответе просто нет.

    FEAT-171 §5 #4: публичная схема — база, приватная её расширяет. Раньше
    наследование шло наоборот, и любое новое приватное поле автоматически
    попадало бы в ответ чужому зрителю.
    """

    id: int
    username: str
    avatar: Optional[str] = None
    registered_at: Optional[datetime] = None
    character: Optional[CharacterShortPublic] = None
    # null when the wall is hidden from this viewer (wall_view_privacy)
    post_stats: Optional[PostStatsResponse] = None
    is_friend: Optional[bool] = None
    friendship_status: Optional[str] = None
    friendship_id: Optional[int] = None
    profile_bg_color: Optional[str] = None
    profile_bg_image: Optional[str] = None
    nickname_color: Optional[str] = None
    avatar_frame: Optional[str] = None
    avatar_effect_color: Optional[str] = None
    status_text: Optional[str] = None
    profile_bg_position: Optional[str] = None
    post_color: Optional[str] = None
    profile_style_settings: Optional[dict] = None
    chat_background: Optional[str] = None
    last_active_at: Optional[datetime] = None
    activity_points: int = 0
    # Always filled by GET /users/{id}/profile; Optional only so the schema
    # can still be built standalone.
    viewer_permissions: Optional[ViewerPermissions] = None


class UserProfileResponse(UserProfileStrangerResponse):
    """Тот же профиль, но карточка персонажа с золотом.

    Отдаётся владельцу профиля и админу/модератору с правом
    `characters:read`.
    """

    character: Optional[CharacterShort] = None


class UserStatsResponse(BaseModel):
    total_users: int
    online_users: int


class UserPublicItem(BaseModel):
    id: int
    username: str
    avatar: Optional[str] = None
    registered_at: Optional[datetime] = None
    last_active_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class UserListResponse(BaseModel):
    items: List[UserPublicItem]
    total: int
    page: int
    page_size: int


class ProfileSettingsUpdate(BaseModel):
    profile_bg_color: Optional[str] = None
    nickname_color: Optional[str] = None
    avatar_frame: Optional[str] = None
    avatar_effect_color: Optional[str] = None
    status_text: Optional[str] = None
    profile_bg_position: Optional[str] = None
    post_color: Optional[str] = None
    profile_style_settings: Optional[dict] = None
    chat_background: Optional[str] = None
    # "" or null clears it; otherwise an http(s) URL, max 512 chars
    site_background_url: Optional[str] = None


class ProfileSettingsResponse(BaseModel):
    profile_bg_color: Optional[str] = None
    nickname_color: Optional[str] = None
    avatar_frame: Optional[str] = None
    avatar_effect_color: Optional[str] = None
    status_text: Optional[str] = None
    profile_bg_position: Optional[str] = None
    post_color: Optional[str] = None
    profile_style_settings: Optional[dict] = None
    chat_background: Optional[str] = None
    site_background_url: Optional[str] = None


class UsernameUpdate(BaseModel):
    username: str


class UsernameUpdateResponse(BaseModel):
    id: int
    username: str
    message: str


class UserCharacterItem(BaseModel):
    id: int
    name: str
    avatar: Optional[str] = None
    level: Optional[int] = None
    rp_posts_count: int = 0
    last_rp_post_date: Optional[datetime] = None
    id_race: Optional[int] = None
    id_class: Optional[int] = None
    id_subrace: Optional[int] = None
    race_name: Optional[str] = None
    class_name: Optional[str] = None
    subrace_name: Optional[str] = None


class UserCharactersResponse(BaseModel):
    characters: List[UserCharacterItem]


# ==================== RBAC Schemas ====================

class RoleResponse(BaseModel):
    id: int
    name: str
    level: int
    description: Optional[str] = None

    class Config:
        orm_mode = True


class PermissionItem(BaseModel):
    id: int
    module: str
    action: str
    description: Optional[str] = None

    class Config:
        orm_mode = True


class PermissionsGroupedResponse(BaseModel):
    """Permissions grouped by module."""
    modules: dict  # {"module_name": [PermissionItem, ...]}


class RoleAssignRequest(BaseModel):
    role_id: int
    display_name: Optional[str] = None
    # The admin UI sends the title as `role_display_name` (same name as on the user); accept both.
    role_display_name: Optional[str] = None


class UserRoleResponse(BaseModel):
    id: int
    username: str
    role: str
    role_display_name: Optional[str] = None
    permissions: List[str] = []


class PermissionOverridesRequest(BaseModel):
    """Permission overrides: grants add permissions, revokes remove them."""
    grants: List[str] = []   # ["module:action", ...]
    revokes: List[str] = []  # ["module:action", ...]


class UserPermissionsResponse(BaseModel):
    id: int
    username: str
    role: str
    permissions: List[str] = []
    overrides: dict = {}  # {"grants": [...], "revokes": [...]}


class EffectivePermissionsResponse(BaseModel):
    user_id: int
    username: str
    role: str
    role_display_name: Optional[str] = None
    role_permissions: List[str] = []
    overrides: dict = {}
    effective_permissions: List[str] = []


class AdminUserItem(BaseModel):
    id: int
    username: str
    email: str
    avatar: Optional[str] = None
    role: Optional[str] = "user"
    role_id: Optional[int] = None
    role_display_name: Optional[str] = None
    registered_at: Optional[datetime] = None
    last_active_at: Optional[datetime] = None
    permissions: List[str] = []
    # FEAT-264: staff profile, edited on the admin users page
    staff_duties: Optional[str] = None
    staff_order: int = 0
    staff_hidden: bool = False

    class Config:
        orm_mode = True


class AdminUserListResponse(BaseModel):
    items: List[AdminUserItem]
    total: int
    page: int
    page_size: int


class RolePermissionsRequest(BaseModel):
    permissions: List[str]


class RolePermissionsResponse(BaseModel):
    role_id: int
    role_name: str
    permissions: List[str]


# ==================== BLOCKING & PRIVACY ====================

class UserBlockResponse(BaseModel):
    id: int
    user_id: int
    blocked_user_id: int
    created_at: datetime

    class Config:
        orm_mode = True


class UserBlockListItem(BaseModel):
    id: int
    user_id: int
    blocked_user_id: int
    blocked_username: str
    created_at: datetime


class UserBlockListResponse(BaseModel):
    items: List[UserBlockListItem]


class BlockCheckResponse(BaseModel):
    is_blocked: bool
    blocked_by_me: bool
    blocked_by_them: bool


class MessagePrivacyUpdate(BaseModel):
    message_privacy: str

    @validator("message_privacy")
    def validate_message_privacy(cls, v):
        allowed = {"all", "friends", "nobody"}
        if v not in allowed:
            raise ValueError(f"Допустимые значения: {', '.join(sorted(allowed))}")
        return v


class MessagePrivacyResponse(BaseModel):
    message_privacy: str


class PrivacySettingsUpdate(BaseModel):
    """Partial update of privacy settings (send only the fields to change).

    Values are checked in the handler so that a bad value yields a single
    Russian `detail` string instead of Pydantic's error list.
    """

    message_privacy: Optional[str] = None
    wall_view_privacy: Optional[str] = None
    wall_post_privacy: Optional[str] = None
    friends_list_privacy: Optional[str] = None
    friend_request_privacy: Optional[str] = None
    show_online: Optional[StrictBool] = None


class PrivacySettingsResponse(BaseModel):
    message_privacy: str
    wall_view_privacy: str
    wall_post_privacy: str
    friends_list_privacy: str
    friend_request_privacy: str
    show_online: bool


class EditorColorsUpdate(BaseModel):
    """Partial update of the post editor colours (FEAT-254).

    Strings are strict (no int -> str coercion) and checked in the handler so a
    bad value yields one Russian `detail` string. `last_color: null` clears it.
    """

    saved_colors: Optional[List[StrictStr]] = None
    last_color: Optional[StrictStr] = None


class EditorColorsResponse(BaseModel):
    saved_colors: List[str]
    last_color: Optional[str] = None


# ==================== STAFF («Администрация», FEAT-264) ====================

class StaffMemberPublic(BaseModel):
    """One card of the public «Администрация» page.

    Public on purpose: no email, permissions, activity or any other private field.
    Add a field here only if it is fine for an anonymous visitor to see it.
    """

    user_id: int
    username: str
    avatar: Optional[str] = None
    role: str
    role_display_name: Optional[str] = None
    role_level: int
    staff_duties: Optional[str] = None
    staff_order: int = 0


class StaffProfileUpdate(BaseModel):
    """Partial update of a staff member's page entry (admin only).

    Strict types so a bad value is rejected instead of coerced; ranges and
    length are checked in the handler to give one Russian `detail` string.
    `staff_duties: null` or blank clears the line.
    """

    staff_duties: Optional[StrictStr] = None
    staff_order: Optional[StrictInt] = None
    staff_hidden: Optional[StrictBool] = None


class StaffProfileResponse(BaseModel):
    user_id: int
    username: str
    staff_duties: Optional[str] = None
    staff_order: int
    staff_hidden: bool


class PresenceVisibilityResponse(BaseModel):
    show_online: bool


class FriendCheckResponse(BaseModel):
    is_friend: bool


# ==================== COSMETICS ====================

class CosmeticFrameResponse(BaseModel):
    id: int
    name: str
    slug: str
    type: str
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str
    is_default: bool
    is_seasonal: bool

    class Config:
        orm_mode = True


class CosmeticBackgroundResponse(BaseModel):
    id: int
    name: str
    slug: str
    type: str
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str
    is_default: bool

    class Config:
        orm_mode = True


class CosmeticFrameListResponse(BaseModel):
    items: List[CosmeticFrameResponse]


class CosmeticBackgroundListResponse(BaseModel):
    items: List[CosmeticBackgroundResponse]


class UserCosmeticFrameItem(BaseModel):
    id: int
    name: str
    slug: str
    type: str
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str
    is_default: bool
    source: str
    unlocked_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class UserCosmeticBackgroundItem(BaseModel):
    id: int
    name: str
    slug: str
    type: str
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str
    is_default: bool
    source: str
    unlocked_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class UserFramesResponse(BaseModel):
    items: List[UserCosmeticFrameItem]
    active_slug: Optional[str] = None


class UserBackgroundsResponse(BaseModel):
    items: List[UserCosmeticBackgroundItem]
    active_slug: Optional[str] = None


class EquipFrameRequest(BaseModel):
    slug: Optional[str] = None


class EquipBackgroundRequest(BaseModel):
    slug: Optional[str] = None


class EquipFrameResponse(BaseModel):
    active_frame: Optional[str] = None


class EquipBackgroundResponse(BaseModel):
    active_background: Optional[str] = None


class CosmeticFrameCreate(BaseModel):
    name: str
    slug: str
    type: str = "css"
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str = "common"
    is_default: bool = False
    is_seasonal: bool = False

    @validator("type")
    def validate_type(cls, v):
        allowed = {"css", "image", "combo"}
        if v not in allowed:
            raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v

    @validator("rarity")
    def validate_rarity(cls, v):
        allowed = {"common", "rare", "epic", "legendary"}
        if v not in allowed:
            raise ValueError(f"Допустимые раритетности: {', '.join(sorted(allowed))}")
        return v

    @validator("css_class", always=True)
    def validate_css_class(cls, v, values):
        frame_type = values.get("type", "css")
        if frame_type in ("css", "combo") and not v:
            raise ValueError("css_class обязателен для типов css и combo")
        return v

    @validator("image_url", always=True)
    def validate_image_url(cls, v, values):
        frame_type = values.get("type", "css")
        if frame_type in ("image", "combo") and not v:
            raise ValueError("image_url обязателен для типов image и combo")
        return v


class CosmeticFrameUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    type: Optional[str] = None
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: Optional[str] = None
    is_default: Optional[bool] = None
    is_seasonal: Optional[bool] = None

    @validator("type")
    def validate_type(cls, v):
        if v is not None:
            allowed = {"css", "image", "combo"}
            if v not in allowed:
                raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v

    @validator("rarity")
    def validate_rarity(cls, v):
        if v is not None:
            allowed = {"common", "rare", "epic", "legendary"}
            if v not in allowed:
                raise ValueError(f"Допустимые раритетности: {', '.join(sorted(allowed))}")
        return v


class CosmeticBackgroundCreate(BaseModel):
    name: str
    slug: str
    type: str = "css"
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: str = "common"
    is_default: bool = False

    @validator("type")
    def validate_type(cls, v):
        allowed = {"css", "image"}
        if v not in allowed:
            raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v

    @validator("rarity")
    def validate_rarity(cls, v):
        allowed = {"common", "rare", "epic", "legendary"}
        if v not in allowed:
            raise ValueError(f"Допустимые раритетности: {', '.join(sorted(allowed))}")
        return v

    @validator("css_class", always=True)
    def validate_css_class(cls, v, values):
        bg_type = values.get("type", "css")
        if bg_type == "css" and not v:
            raise ValueError("css_class обязателен для типа css")
        return v

    @validator("image_url", always=True)
    def validate_image_url(cls, v, values):
        bg_type = values.get("type", "css")
        if bg_type == "image" and not v:
            raise ValueError("image_url обязателен для типа image")
        return v


class CosmeticBackgroundUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    type: Optional[str] = None
    css_class: Optional[str] = None
    image_url: Optional[str] = None
    rarity: Optional[str] = None
    is_default: Optional[bool] = None

    @validator("type")
    def validate_type(cls, v):
        if v is not None:
            allowed = {"css", "image"}
            if v not in allowed:
                raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v

    @validator("rarity")
    def validate_rarity(cls, v):
        if v is not None:
            allowed = {"common", "rare", "epic", "legendary"}
            if v not in allowed:
                raise ValueError(f"Допустимые раритетности: {', '.join(sorted(allowed))}")
        return v


class CosmeticGrantRequest(BaseModel):
    user_id: int
    cosmetic_type: str
    cosmetic_slug: str

    @validator("cosmetic_type")
    def validate_cosmetic_type(cls, v):
        allowed = {"frame", "background"}
        if v not in allowed:
            raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v


class CosmeticGrantResponse(BaseModel):
    granted: bool


class CosmeticUnlockRequest(BaseModel):
    cosmetic_type: str
    cosmetic_slug: str
    source: str = "battlepass"

    @validator("cosmetic_type")
    def validate_cosmetic_type(cls, v):
        allowed = {"frame", "background"}
        if v not in allowed:
            raise ValueError(f"Допустимые типы: {', '.join(sorted(allowed))}")
        return v


class CosmeticUnlockResponse(BaseModel):
    unlocked: bool
    reason: Optional[str] = None