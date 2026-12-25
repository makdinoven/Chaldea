from datetime import datetime
from typing import Dict, List, Optional
from pydantic import BaseModel, validator


# ---------- Reward ----------

class RewardOut(BaseModel):
    id: int
    reward_type: str
    reward_value: int
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    cosmetic_slug: Optional[str] = None

    class Config:
        orm_mode = True


# ---------- Level ----------

class LevelOut(BaseModel):
    level_number: int
    required_xp: int
    free_rewards: List[RewardOut] = []
    premium_rewards: List[RewardOut] = []

    class Config:
        orm_mode = True


# ---------- Season ----------

class SeasonCurrentOut(BaseModel):
    id: int
    name: str
    segment_name: str
    year: int
    start_date: datetime
    end_date: datetime
    grace_end_date: datetime
    is_active: bool
    status: str  # "active", "grace", "ended"
    days_remaining: int
    current_week: int
    total_weeks: int
    levels: List[LevelOut] = []

    class Config:
        orm_mode = True


# ---------- User Progress ----------

class ClaimedRewardOut(BaseModel):
    level_number: int
    track: str
    claimed_at: datetime
    character_id: int

    class Config:
        orm_mode = True


class UserProgressOut(BaseModel):
    season_id: int
    current_level: int
    current_xp: int
    xp_to_next_level: Optional[int] = None
    is_premium: bool
    claimed_rewards: List[ClaimedRewardOut] = []

    class Config:
        orm_mode = True


# ---------- Missions ----------

class MissionOut(BaseModel):
    id: int
    week_number: int
    mission_type: str
    description: str
    target_count: int
    current_count: int = 0
    is_completed: bool = False
    completed_at: Optional[datetime] = None
    xp_reward: int

    class Config:
        orm_mode = True


class MissionsResponse(BaseModel):
    season_id: int
    current_week: int
    missions: List[MissionOut] = []

    class Config:
        orm_mode = True


# ---------- Mission Complete ----------

class MissionCompleteOut(BaseModel):
    ok: bool = True
    xp_awarded: int
    new_total_xp: int
    new_level: int
    leveled_up: bool

    class Config:
        orm_mode = True


# ---------- Reward Claim ----------

class RewardClaimRequest(BaseModel):
    level_number: int
    track: str  # "free" or "premium"


class RewardClaimOut(BaseModel):
    ok: bool = True
    reward_type: str
    reward_value: int
    delivered_to_character_id: int
    delivered_to_character_name: str

    class Config:
        orm_mode = True


# ---------- Track Event (internal) ----------

class TrackEventRequest(BaseModel):
    user_id: int
    event_type: str  # "location_visit"
    character_id: int
    metadata: Optional[dict] = None


# ==========================================================================
# Admin schemas
# ==========================================================================

# ---------- Season Admin ----------

class SeasonCreate(BaseModel):
    name: str
    segment_name: str
    year: int
    start_date: datetime
    end_date: datetime

    @validator("end_date")
    def end_after_start(cls, v, values):
        if "start_date" in values and v <= values["start_date"]:
            raise ValueError("end_date должна быть позже start_date")
        return v


class SeasonUpdate(BaseModel):
    name: Optional[str] = None
    segment_name: Optional[str] = None
    year: Optional[int] = None
    start_date: Optional[datetime] = None
    end_date: Optional[datetime] = None
    is_active: Optional[bool] = None


class SeasonAdminOut(BaseModel):
    id: int
    name: str
    segment_name: str
    year: int
    start_date: datetime
    end_date: datetime
    grace_end_date: datetime
    is_active: bool
    created_at: datetime

    class Config:
        orm_mode = True


class SeasonListOut(BaseModel):
    items: List[SeasonAdminOut] = []
    total: int


# ---------- Level + Reward Admin ----------

class RewardIn(BaseModel):
    reward_type: str
    reward_value: int
    item_id: Optional[int] = None
    cosmetic_slug: Optional[str] = None

    @validator("reward_type")
    def valid_reward_type(cls, v):
        allowed = {"gold", "xp", "item", "diamonds", "frame", "chat_background"}
        if v not in allowed:
            raise ValueError(f"reward_type должен быть одним из: {', '.join(sorted(allowed))}")
        return v

    @validator("reward_value")
    def positive_value(cls, v):
        if v <= 0:
            raise ValueError("reward_value должен быть положительным")
        return v

    @validator("cosmetic_slug", always=True)
    def cosmetic_slug_required_for_cosmetics(cls, v, values):
        reward_type = values.get("reward_type")
        if reward_type in ("frame", "chat_background") and not v:
            raise ValueError("cosmetic_slug обязателен для типов frame и chat_background")
        return v


class LevelWithRewardsIn(BaseModel):
    level_number: int
    required_xp: int
    free_rewards: List[RewardIn] = []
    premium_rewards: List[RewardIn] = []

    @validator("level_number")
    def valid_level(cls, v):
        if v < 1 or v > 30:
            raise ValueError("level_number должен быть от 1 до 30")
        return v

    @validator("required_xp")
    def positive_xp(cls, v):
        if v <= 0:
            raise ValueError("required_xp должен быть положительным")
        return v


class LevelsBulkUpsert(BaseModel):
    levels: List[LevelWithRewardsIn]


class RewardAdminOut(BaseModel):
    id: int
    track: str
    reward_type: str
    reward_value: int
    item_id: Optional[int] = None
    cosmetic_slug: Optional[str] = None

    class Config:
        orm_mode = True


class LevelAdminOut(BaseModel):
    id: int
    level_number: int
    required_xp: int
    rewards: List[RewardAdminOut] = []

    class Config:
        orm_mode = True


# ---------- Mission Admin ----------

class MissionIn(BaseModel):
    week_number: int
    mission_type: str
    description: str
    target_count: int
    xp_reward: int

    @validator("week_number")
    def positive_week(cls, v):
        if v < 1:
            raise ValueError("week_number должен быть >= 1")
        return v

    @validator("mission_type")
    def valid_mission_type(cls, v):
        allowed = {
            "kill_mobs", "write_posts", "level_up", "visit_locations",
            "earn_gold", "spend_gold", "quest_complete", "dungeon_run",
            "resource_gather",
        }
        if v not in allowed:
            raise ValueError(f"mission_type должен быть одним из: {', '.join(sorted(allowed))}")
        return v

    @validator("target_count")
    def positive_target(cls, v):
        if v <= 0:
            raise ValueError("target_count должен быть положительным")
        return v

    @validator("xp_reward")
    def positive_xp_reward(cls, v):
        if v <= 0:
            raise ValueError("xp_reward должен быть положительным")
        return v


class MissionsBulkUpsert(BaseModel):
    missions: List[MissionIn]


class MissionAdminOut(BaseModel):
    id: int
    week_number: int
    mission_type: str
    description: str
    target_count: int
    xp_reward: int

    class Config:
        orm_mode = True


class MissionsGroupedOut(BaseModel):
    weeks: Dict[str, List[MissionAdminOut]] = {}


# ---------- FEAT-265: daily activities (roulette + login calendar) ----------

import re as _re  # noqa: E402

from pydantic import root_validator  # noqa: E402

from activities import (  # noqa: E402
    CALENDAR_DEFAULT_MILESTONES, CALENDAR_IMAGE_MARK, CALENDAR_MAX_MARKS, CALENDAR_SLOTS, KIND_ITEM,
    THEME_FLAVOR_MAX, THEME_TITLE_MAX, MAX_ITEM_QUANTITY, TAROT_IMAGE_MARK, TAROT_MAX_AMOUNT,
    TAROT_MAX_REWARDS, TAROT_MAX_WEIGHT, TAROT_REWARD_KINDS,
)

MONTH_KEY_RE = _re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")


class ActivityReward(BaseModel):
    kind: str
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    item_type: Optional[str] = None
    quantity: int = 0
    marks: int = 0


class TarotRewardIn(BaseModel):
    kind: str
    item_id: Optional[int] = None
    amount: int

    @root_validator(skip_on_failure=True)
    def check_reward(cls, values):
        kind = values.get("kind")
        if kind not in TAROT_REWARD_KINDS:
            raise ValueError("Неизвестный тип награды")
        cap = TAROT_MAX_AMOUNT[kind]
        amount = values.get("amount")
        if amount is None or amount < 1 or amount > cap:
            raise ValueError(f"Количество должно быть от 1 до {cap}")
        if kind == KIND_ITEM:
            if not values.get("item_id") or values["item_id"] < 1:
                raise ValueError("Выберите предмет")
        else:
            values["item_id"] = None
        return values


def _check_tarot_image(v: Optional[str]) -> Optional[str]:
    if v is None or v == "":
        return None
    if len(v) > 512 or not (v.startswith("https://") or v.startswith("http://")) or TAROT_IMAGE_MARK not in v:
        raise ValueError("Изображение должно быть загружено через админку")
    return v


class TarotCardIn(BaseModel):
    name: str
    weight: int
    image_url: Optional[str] = None
    rewards: List[TarotRewardIn] = []

    @validator("name")
    def check_name(cls, v):
        v = (v or "").strip()
        if not v or len(v) > 64:
            raise ValueError("Название — от 1 до 64 символов")
        return v

    @validator("weight")
    def check_weight(cls, v):
        if v < 0 or v > TAROT_MAX_WEIGHT:
            raise ValueError(f"Вес — от 0 до {TAROT_MAX_WEIGHT}")
        return v

    @validator("image_url")
    def check_image(cls, v):
        return _check_tarot_image(v)

    @validator("rewards")
    def check_rewards(cls, v):
        if len(v) > TAROT_MAX_REWARDS:
            raise ValueError(f"Не больше {TAROT_MAX_REWARDS} наград на карту")
        return v


class TarotBackIn(BaseModel):
    image_url: Optional[str] = None

    @validator("image_url")
    def check_image(cls, v):
        return _check_tarot_image(v)


class TarotPickIn(BaseModel):
    position: int


class TarotRewardOut(BaseModel):
    kind: str
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    item_type: Optional[str] = None
    amount: int


class TarotPickedOut(BaseModel):
    position: int
    card_id: int
    numeral: str
    name: Optional[str] = None
    image_url: Optional[str] = None
    rewards: List[TarotRewardOut] = []
    character_id: Optional[int] = None
    character_name: Optional[str] = None
    pending: bool = False


class TarotStatusOut(BaseModel):
    configured: bool
    positions: int
    back_image_url: Optional[str] = None
    can_pick: bool
    reason: Optional[str] = None
    picked: Optional[TarotPickedOut] = None
    day_key: str
    character_id: Optional[int] = None
    character_name: Optional[str] = None
    next_reset_at: str
    seconds_until_reset: int


class TarotPickOut(BaseModel):
    card: TarotPickedOut
    retried: bool = False
    next_reset_at: str
    seconds_until_reset: int


class TarotCardAdminOut(BaseModel):
    id: int
    numeral: str
    name: str
    weight: int
    image_url: Optional[str] = None
    rewards: List[TarotRewardOut] = []


class TarotAdminOut(BaseModel):
    back_image_url: Optional[str] = None
    hand_size: int
    eligible_count: int
    cards: List[TarotCardAdminOut] = []


class CalendarSlotOut(BaseModel):
    slot: int
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    item_type: Optional[str] = None
    quantity: int = 0
    marks: int = 0
    is_milestone: bool = False
    state: Optional[str] = None  # claimed | pending | available | upcoming (player view only)


class CalendarThemeOut(BaseModel):
    title: Optional[str] = None
    flavor: Optional[str] = None
    image_url: Optional[str] = None


class CalendarThemeIn(BaseModel):
    """All optional; everything empty removes the month's theme."""
    title: Optional[str] = None
    flavor: Optional[str] = None
    image_url: Optional[str] = None

    @validator("title", "flavor", pre=True)
    def strip_text(cls, v):
        if v is None:
            return None
        v = str(v).strip()
        return v or None

    @validator("title")
    def check_title(cls, v):
        if v is not None and len(v) > THEME_TITLE_MAX:
            raise ValueError(f"Название месяца — не больше {THEME_TITLE_MAX} символов")
        return v

    @validator("flavor")
    def check_flavor(cls, v):
        if v is not None and len(v) > THEME_FLAVOR_MAX:
            raise ValueError(f"Подпись — не больше {THEME_FLAVOR_MAX} символов")
        return v

    @validator("image_url")
    def check_image(cls, v):
        if v is None or v == "":
            return None
        if len(v) > 512 or not v.startswith(("https://", "http://")) or CALENDAR_IMAGE_MARK not in v:
            raise ValueError("Изображение должно быть загружено через админку")
        return v


class CalendarThemePutOut(BaseModel):
    month_key: str
    theme: Optional[CalendarThemeOut] = None


class DailyHintsOut(BaseModel):
    calendar_available: bool
    tarot_available: bool
    battle_pass_claimable: bool


class CalendarStatusOut(BaseModel):
    month_key: str
    day_key: str
    configured: bool
    theme: Optional[CalendarThemeOut] = None
    total_slots: int
    slots: List[CalendarSlotOut] = []
    claimed_count: int
    next_slot: Optional[int] = None
    can_claim: bool
    reason: Optional[str] = None
    claimed_today: bool
    days_left_in_month: int
    character_id: Optional[int] = None
    character_name: Optional[str] = None
    next_reset_at: str
    seconds_until_reset: int


class CalendarClaimOut(BaseModel):
    slot: int
    month_key: str
    reward: ActivityReward
    claimed_count: int
    character_id: int
    character_name: Optional[str] = None
    next_reset_at: str
    seconds_until_reset: int


class CalendarSlotIn(BaseModel):
    slot: int
    item_id: Optional[int] = None
    quantity: int = 0
    marks: int = 0
    # Omitted -> the default milestones (5/10/15/20).
    is_milestone: Optional[bool] = None

    @root_validator(skip_on_failure=True)
    def check_slot(cls, values):
        slot = values.get("slot")
        if slot is None or slot < 1 or slot > CALENDAR_SLOTS:
            raise ValueError(f"Номер слота должен быть от 1 до {CALENDAR_SLOTS}")
        if values.get("is_milestone") is None:
            values["is_milestone"] = slot in CALENDAR_DEFAULT_MILESTONES
        item_id = values.get("item_id")
        marks = values.get("marks") or 0
        if marks < 0 or marks > CALENDAR_MAX_MARKS:
            raise ValueError(f"Слот {slot}: марок может быть от 0 до {CALENDAR_MAX_MARKS}")
        if item_id:
            qty = values.get("quantity")
            if qty is None or qty < 1 or qty > MAX_ITEM_QUANTITY:
                raise ValueError(f"Слот {slot}: количество предметов должно быть от 1 до {MAX_ITEM_QUANTITY}")
        else:
            values["item_id"] = None
            values["quantity"] = 0
            if marks < 1:
                raise ValueError(f"Слот {slot}: укажите предмет и/или марки")
        values["marks"] = marks
        return values


class CalendarPutIn(BaseModel):
    slots: List[CalendarSlotIn]

    @validator("slots")
    def check_all_slots(cls, v):
        numbers = sorted(s.slot for s in v)
        if numbers != list(range(1, CALENDAR_SLOTS + 1)):
            raise ValueError(f"Нужно заполнить все {CALENDAR_SLOTS} слотов, каждый по одному разу")
        return sorted(v, key=lambda s: s.slot)


class CalendarAdminOut(BaseModel):
    month_key: str
    previous_month_key: str
    slots: List[CalendarSlotOut] = []
    theme: Optional[CalendarThemeOut] = None


def validate_month_key(month_key: str) -> str:
    if not MONTH_KEY_RE.match(month_key or ""):
        raise ValueError("Месяц должен быть в формате ГГГГ-ММ")
    return month_key


# ---------- FEAT-263: seasonal site themes ----------

SITE_THEME_SLUGS = ("winter",)  # mirrors site_themes.KNOWN_THEMES
SITE_THEME_NAME_MAX = 64
SITE_THEME_GIFT_MAX_QUANTITY = 99
SITE_THEME_GIFT_MAX_MARKS = 100_000


class SiteThemeActiveOut(BaseModel):
    theme: Optional[str] = None
    starts_at: Optional[str] = None
    ends_at: Optional[str] = None


class SiteThemeIn(BaseModel):
    """Admin form. `starts_at_kyiv` / `ends_at_kyiv` are Kyiv wall-clock times (no offset)."""
    slug: str
    name: str
    enabled: bool = False
    starts_at_kyiv: datetime
    ends_at_kyiv: datetime
    gift_title_id: Optional[int] = None
    gift_item_id: Optional[int] = None
    gift_item_quantity: int = 0
    gift_marks: int = 0

    @validator("slug")
    def check_slug(cls, v):
        if v not in SITE_THEME_SLUGS:
            raise ValueError(f"Неизвестная тема: доступны {', '.join(SITE_THEME_SLUGS)}")
        return v

    @validator("name")
    def check_name(cls, v):
        v = (v or "").strip()
        if not v or len(v) > SITE_THEME_NAME_MAX:
            raise ValueError(f"Название — от 1 до {SITE_THEME_NAME_MAX} символов")
        return v

    @validator("gift_title_id", "gift_item_id")
    def check_ids(cls, v):
        if v is not None and v < 1:
            raise ValueError("Неверный идентификатор")
        return v

    @validator("gift_item_quantity")
    def check_quantity(cls, v, values):
        if v < 0 or v > SITE_THEME_GIFT_MAX_QUANTITY:
            raise ValueError(f"Количество — от 0 до {SITE_THEME_GIFT_MAX_QUANTITY}")
        if values.get("gift_item_id") and v < 1:
            raise ValueError("Укажите количество предмета")
        return v

    @validator("gift_marks")
    def check_marks(cls, v):
        if v < 0 or v > SITE_THEME_GIFT_MAX_MARKS:
            raise ValueError(f"Марки — от 0 до {SITE_THEME_GIFT_MAX_MARKS}")
        return v

    @validator("ends_at_kyiv")
    def check_window(cls, v, values):
        start = values.get("starts_at_kyiv")
        if start is not None and v <= start:
            raise ValueError("Конец темы должен быть позже начала")
        return v


class SiteThemeAdminOut(BaseModel):
    id: int
    slug: str
    name: str
    enabled: bool
    starts_at: str
    ends_at: str
    starts_at_kyiv: str
    ends_at_kyiv: str
    state: str
    gift_title_id: Optional[int] = None
    gift_title_name: Optional[str] = None
    gift_item_id: Optional[int] = None
    gift_item_name: Optional[str] = None
    gift_item_image: Optional[str] = None
    gift_item_quantity: int = 0
    gift_marks: int = 0
    has_gift: bool = False
    claims_granted: int = 0
    claims_pending: int = 0


class SiteThemeSlugOut(BaseModel):
    slug: str
    label: str


class SiteThemeAdminListOut(BaseModel):
    themes: List[SiteThemeAdminOut] = []
    known_slugs: List[SiteThemeSlugOut] = []


class ThemeGiftStatusOut(BaseModel):
    theme: Optional[str] = None
    theme_id: Optional[int] = None
    has_gift: bool = False
    available: bool = False
    claimed: bool = False
    reason: Optional[str] = None
    character_id: Optional[int] = None


class ThemeGiftContentsOut(BaseModel):
    title_id: Optional[int] = None
    title_name: Optional[str] = None
    title_rarity: Optional[str] = None
    item_id: Optional[int] = None
    item_name: Optional[str] = None
    item_image: Optional[str] = None
    item_rarity: Optional[str] = None
    quantity: int = 0
    marks: int = 0


class ThemeGiftClaimOut(BaseModel):
    theme: str
    theme_id: int
    character_id: int
    character_name: Optional[str] = None
    contents: ThemeGiftContentsOut
