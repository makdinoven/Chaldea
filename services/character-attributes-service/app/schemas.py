from typing import Optional, Dict, List, Any
from pydantic import BaseModel, Field
from datetime import datetime

# Базовая схема для характеристик персонажа
class CharacterAttributesBase(BaseModel):
    strength: Optional[int] = Field(10, ge=0, description="Сила")
    agility: Optional[int] = Field(10, ge=0, description="Ловкость")
    intelligence: Optional[int] = Field(10, ge=0, description="Интеллект")
    endurance: Optional[int] = Field(100, ge=0, description="Живучесть")
    health: Optional[int] = Field(10, ge=0, description="Прокачка здоровья")
    mana: Optional[int] = Field(7, ge=0, description="Прокачка маны")
    energy: Optional[int] = Field(5, ge=0, description="Прокачка энергии")
    stamina: Optional[int] = Field(10, ge=0, description="Прокачка выносливости")
    charisma: Optional[int] = Field(1, ge=0, description="Харизма")
    luck: Optional[int] = Field(1, ge=0, description="Удача")
    # FEAT-201: default 0 (NOT 1 like charisma/luck) — no free point.
    stealth: Optional[int] = Field(0, ge=0, description="Скрытность")
    damage: Optional[int] = Field(0, ge=0, description = "Базовый урон персонажа")

    class Config:
        schema_extra = {
            "example": {
                "strength": 3,
                "health": 5
            }
        }

# Схема для создания характеристик персонажа
class CharacterAttributesCreate(CharacterAttributesBase):
    character_id: int
    # FEAT-196: used only for the per-level resource growth (not stored on the
    # attributes row). Omitted -> read from `characters`, else no bonus.
    level: Optional[int] = None
    id_class: Optional[int] = None

    class Config:
        schema_extra = {
            "example": {
                "character_id": 1,
                "strength": 3,
                "health": 5
            }
        }

# Схема для отображения характеристик персонажа
class CharacterAttributesResponse(CharacterAttributesBase):
    id: int
    character_id: int
    current_health: Optional[int] = 100
    max_health: Optional[int] = 100
    current_mana: Optional[int] = 75
    max_mana: Optional[int] = 75
    current_energy: Optional[int] = 50
    max_energy: Optional[int] = 50
    current_stamina: Optional[int] = 100
    max_stamina: Optional[int] = 100
    passive_experience: Optional[int] = 0
    active_experience: Optional[int] = 0
    dodge: Optional[float] = 5.0
    critical_hit_chance: Optional[float] = 20.0
    critical_damage: Optional[float] = 125.0
    damage: Optional[int] = 0

    res_effects: Optional[float] = 0.0
    res_physical: Optional[float] = 0.0
    res_catting: Optional[float] = 0.0
    res_crushing: Optional[float] = 0.0
    res_piercing: Optional[float] = 0.0
    res_magic: Optional[float] = 0.0
    res_fire: Optional[float] = 0.0
    res_ice: Optional[float] = 0.0
    res_watering: Optional[float] = 0.0
    res_electricity: Optional[float] = 0.0
    res_sainting: Optional[float] = 0.0
    res_wind: Optional[float] = 0.0
    res_damning: Optional[float] = 0.0

    vul_effects: Optional[float] = 0.0
    vul_physical: Optional[float] = 0.0
    vul_catting: Optional[float] = 0.0
    vul_crushing: Optional[float] = 0.0
    vul_piercing: Optional[float] = 0.0
    vul_magic: Optional[float] = 0.0
    vul_fire: Optional[float] = 0.0
    vul_ice: Optional[float] = 0.0
    vul_watering: Optional[float] = 0.0
    vul_electricity: Optional[float] = 0.0
    vul_sainting: Optional[float] = 0.0
    vul_wind: Optional[float] = 0.0
    vul_damning: Optional[float] = 0.0

    # FEAT-277: «Урон по игрокам», % — battle-service reads it from GET /attributes/internal/{id}
    pvp_damage_bonus: Optional[float] = 0.0

    class Config:
        orm_mode = True

# Схема запроса на прокачку статов
class StatsUpgradeRequest(BaseModel):
    strength: Optional[int] = Field(0, ge=0)
    agility: Optional[int] = Field(0, ge=0)
    intelligence: Optional[int] = Field(0, ge=0)
    endurance: Optional[int] = Field(0, ge=0)
    health: Optional[int] = Field(0, ge=0)
    energy: Optional[int] = Field(0, ge=0)
    mana: Optional[int] = Field(0, ge=0)
    stamina: Optional[int] = Field(0, ge=0)
    charisma: Optional[int] = Field(0, ge=0)
    luck: Optional[int] = Field(0, ge=0)
    stealth: Optional[int] = Field(0, ge=0)  # FEAT-201

    class Config:
        orm_mode = True

# Схема ответа на прокачку статов
class AttributesResponse(BaseModel):
    message: str
    stat_points_remaining: int
    updated_attributes: Dict[str, Optional[float]]

# Схема ответа на запрос passive_experience
class PassiveExperienceResponse(BaseModel):
    passive_experience: int

class UpdateActiveExperienceRequest(BaseModel):
    amount: int  # Положительное число означает "добавить", отрицательное — "снять".

class UpdatePassiveExperienceRequest(BaseModel):
    amount: int  # Положительное число означает "добавить", отрицательное — "снять".


class GrantActiveXpRequest(BaseModel):
    delta: int  # Положительное число — выдать, отрицательное — снять. Итог клампается до 0.


class GrantActiveXpResponse(BaseModel):
    character_id: int
    active_experience: int


# --- Stamina refund (FEAT-128) ---

class RefundStaminaRequest(BaseModel):
    amount: int = Field(..., ge=1, description="Сколько единиц выносливости вернуть (>=1)")


class RefundStaminaResponse(BaseModel):
    character_id: int
    current_stamina: int
    max_stamina: int
    refunded: int


# FEAT-196: POST /attributes/internal/{id}/sync-level
class SyncLevelResponse(BaseModel):
    character_id: int
    level: Optional[int] = None
    id_class: Optional[int] = None
    max_health: int
    max_mana: int
    max_energy: int
    max_stamina: int


# Схема для админского обновления атрибутов (все поля Optional — partial update)
class AdminAttributeUpdate(BaseModel):
    # Resources
    health: Optional[int] = None
    max_health: Optional[int] = None
    current_health: Optional[int] = None
    mana: Optional[int] = None
    max_mana: Optional[int] = None
    current_mana: Optional[int] = None
    energy: Optional[int] = None
    max_energy: Optional[int] = None
    current_energy: Optional[int] = None
    stamina: Optional[int] = None
    max_stamina: Optional[int] = None
    current_stamina: Optional[int] = None
    # Base stats
    strength: Optional[int] = None
    agility: Optional[int] = None
    intelligence: Optional[int] = None
    endurance: Optional[int] = None
    charisma: Optional[int] = None
    luck: Optional[int] = None
    stealth: Optional[int] = None
    # Combat
    damage: Optional[int] = None
    dodge: Optional[float] = None
    critical_hit_chance: Optional[float] = None
    critical_damage: Optional[float] = None
    # Experience
    passive_experience: Optional[int] = None
    active_experience: Optional[int] = None
    # Resistances
    res_effects: Optional[float] = None
    res_physical: Optional[float] = None
    res_catting: Optional[float] = None
    res_crushing: Optional[float] = None
    res_piercing: Optional[float] = None
    res_magic: Optional[float] = None
    res_fire: Optional[float] = None
    res_ice: Optional[float] = None
    res_watering: Optional[float] = None
    res_electricity: Optional[float] = None
    res_sainting: Optional[float] = None
    res_wind: Optional[float] = None
    res_damning: Optional[float] = None
    # Vulnerabilities
    vul_effects: Optional[float] = None
    vul_physical: Optional[float] = None
    vul_catting: Optional[float] = None
    vul_crushing: Optional[float] = None
    vul_piercing: Optional[float] = None
    vul_magic: Optional[float] = None
    vul_fire: Optional[float] = None
    vul_ice: Optional[float] = None
    vul_watering: Optional[float] = None
    vul_electricity: Optional[float] = None
    vul_sainting: Optional[float] = None
    vul_wind: Optional[float] = None
    vul_damning: Optional[float] = None
    # FEAT-277
    pvp_damage_bonus: Optional[float] = None


# --- Perk Schemas ---

class PerkCondition(BaseModel):
    type: str  # 'cumulative_stat', 'character_level', 'attribute', 'quest', 'perk_count', 'has_perk', 'gold_balance', 'admin_grant'
    stat: Optional[str] = None
    operator: str = ">="  # '>=', '<=', '==', '>', '<'
    value: Any = None


class PerkBonuses(BaseModel):
    flat: Dict[str, Any] = Field(default_factory=dict)  # {"health": 10, "damage": 3}
    percent: Dict[str, Any] = Field(default_factory=dict)  # {"strength": 5}
    contextual: Dict[str, Any] = Field(default_factory=dict)  # {"damage_vs_pve": 5}
    passive: Dict[str, Any] = Field(default_factory=dict)  # {"regen_hp_per_turn": 2}


class PerkCreate(BaseModel):
    name: str
    description: Optional[str] = None
    category: str  # 'combat', 'trade', 'exploration', 'progression', 'usage'
    rarity: str = "common"  # 'common', 'rare', 'legendary'
    icon: Optional[str] = None
    conditions: List[PerkCondition]
    bonuses: PerkBonuses
    sort_order: int = 0


class PerkUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    category: Optional[str] = None
    rarity: Optional[str] = None
    icon: Optional[str] = None
    conditions: Optional[List[PerkCondition]] = None
    bonuses: Optional[PerkBonuses] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class PerkResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    category: str
    rarity: str
    icon: Optional[str] = None
    conditions: List[Any]
    bonuses: Dict[str, Any]
    sort_order: int
    is_active: bool
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    class Config:
        orm_mode = True


class PerkConditionProgress(BaseModel):
    current: Any
    required: Any


class CharacterPerkResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    category: str
    rarity: str
    icon: Optional[str] = None
    conditions: List[Any]
    bonuses: Dict[str, Any]
    is_unlocked: bool
    unlocked_at: Optional[datetime] = None
    is_custom: bool = False
    progress: Dict[str, PerkConditionProgress] = Field(default_factory=dict)

    class Config:
        orm_mode = True


class CumulativeStatsResponse(BaseModel):
    character_id: int
    total_damage_dealt: int = 0
    total_damage_received: int = 0
    pve_kills: int = 0
    pve_points: int = 0
    pvp_wins: int = 0
    pvp_losses: int = 0
    total_battles: int = 0
    max_damage_single_battle: int = 0
    max_win_streak: int = 0
    current_win_streak: int = 0
    total_rounds_survived: int = 0
    low_hp_wins: int = 0
    total_gold_earned: int = 0
    total_gold_spent: int = 0
    items_bought: int = 0
    items_sold: int = 0
    locations_visited: int = 0
    total_transitions: int = 0
    skills_used: int = 0
    items_equipped: int = 0
    total_posts: int = 0
    quests_completed: int = 0

    class Config:
        orm_mode = True


class CumulativeStatsIncrement(BaseModel):
    character_id: int
    increments: Dict[str, int] = Field(default_factory=dict)
    set_max: Optional[Dict[str, int]] = Field(default_factory=dict)
    resets: Optional[Dict[str, int]] = Field(default_factory=dict)

# ---------------------------------------------------------------------------
# FEAT-164: passive regen in rest + satiety
# ---------------------------------------------------------------------------
from pydantic import validator, conlist  # noqa: E402
from constants import (  # noqa: E402
    SATIETY_DURATION_HOURS, SATIETY_MAX_DURATION_HOURS, SATIETY_MIN_DURATION_HOURS,
    SATIETY_KIND_FOOD, SATIETY_KINDS,
)


class SatietyInfo(BaseModel):
    # FEAT-272: which slot — 'food' or 'drink'
    kind: str = SATIETY_KIND_FOOD
    item_id: Optional[int] = None
    source_item_name: Optional[str] = None
    rarity: str
    regen_bonus_percent: int
    modifiers: Dict[str, float] = {}
    started_at: datetime
    expires_at: datetime
    remaining_seconds: int


class RestStatusResponse(BaseModel):
    character_id: int
    is_resting: bool
    busy_reason: Optional[str] = None
    base_regen_percent_per_hour: float
    regen_percent_per_hour: float
    # The food slot (the name is kept for old clients); FEAT-272: the drink slot apart.
    # regen_percent_per_hour includes both bonuses: base x (1 + food + drink).
    satiety: Optional[SatietyInfo] = None
    drink: Optional[SatietyInfo] = None
    # FEAT-180: asleep in a house bedroom since (naive UTC); the rate above includes the sleep multiplier.
    asleep_since: Optional[datetime] = None
    # FEAT-180 stage 6b: a shrine's regen blessing (fraction) and its end; included in the rate above.
    shrine_regen_bonus: float = 0.0
    shrine_regen_until: Optional[datetime] = None


class SatietyRecovery(BaseModel):
    health_recovery: int = 0
    mana_recovery: int = 0
    energy_recovery: int = 0
    stamina_recovery: int = 0


class SatietyApplyRequest(BaseModel):
    # FEAT-272: 'food' (default, old callers) or 'drink' — separate slots
    kind: str = SATIETY_KIND_FOOD
    item_id: Optional[int] = None
    source_item_name: Optional[str] = Field(None, max_length=200)
    rarity: str
    modifiers: Dict[str, float] = {}
    recovery: SatietyRecovery = SatietyRecovery()
    # FEAT-180 6a: how long the satiety lasts (inventory-service: longer with a house kitchen)
    duration_hours: int = Field(SATIETY_DURATION_HOURS, ge=SATIETY_MIN_DURATION_HOURS,
                                le=SATIETY_MAX_DURATION_HOURS)

    @validator("kind")
    def _known_kind(cls, value):
        if value not in SATIETY_KINDS:
            raise ValueError("Недопустимый вид сытости")
        return value


class SatietyApplyResponse(BaseModel):
    satiety: SatietyInfo
    stats_changed: bool
    # FEAT-274: the real instant change per resource ('health' → -25), floors and caps applied
    recovery_applied: Dict[str, int] = {}


class SettleRegenRequest(BaseModel):
    character_ids: conlist(int, min_items=1, max_items=50)

    @validator("character_ids")
    def _unique_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("character_ids должны быть уникальными")
        return value


class SettleRegenResponse(BaseModel):
    settled: List[int]
    missing: List[int]


# FEAT-214 §3.7: storm damage on a ship deck (internal, character-service → CAS).
STORM_DAMAGE_MAX_ITEMS = 200


class StormDamageItem(BaseModel):
    character_id: int = Field(..., ge=1)
    health_pct: float = Field(0.0, ge=0, le=100)
    stamina_pct: float = Field(0.0, ge=0, le=100)


class StormDamageRequest(BaseModel):
    items: conlist(StormDamageItem, min_items=1, max_items=STORM_DAMAGE_MAX_ITEMS)
    min_health: int = Field(1, ge=1)

    @validator("items")
    def _unique_character_ids(cls, value):
        ids = [item.character_id for item in value]
        if len(set(ids)) != len(ids):
            raise ValueError("character_id в items должны быть уникальными")
        return value


class StormDamageApplied(BaseModel):
    character_id: int
    health_before: int
    health_after: int
    stamina_before: int
    stamina_after: int


class StormDamageResponse(BaseModel):
    applied: List[StormDamageApplied]
    missing: List[int]


# ---------------------------------------------------------------------------
# FEAT-238: skill cast from a post (internal, caller = locations-service)
# ---------------------------------------------------------------------------
SKILL_CAST_RESOURCES = ("hp", "mana", "energy", "stamina")
SKILL_CAST_MAX_RESTORES = 40


class SkillCastRestore(BaseModel):
    character_id: int = Field(..., ge=1)
    resource: str
    amount: int = Field(..., gt=0, le=1000000)

    @validator("resource")
    def _known_resource(cls, value):
        if value not in SKILL_CAST_RESOURCES:
            raise ValueError("Недопустимый ресурс")
        return value


class SkillCastRequest(BaseModel):
    caster_id: int = Field(..., ge=1)
    cost_mana: int = Field(0, ge=0, le=100000)
    cost_energy: int = Field(0, ge=0, le=100000)
    restores: conlist(SkillCastRestore, max_items=SKILL_CAST_MAX_RESTORES) = []


class SkillCastCaster(BaseModel):
    mana_before: int
    mana_after: int
    energy_before: int
    energy_after: int


class SkillCastApplied(BaseModel):
    character_id: int
    resource: str
    requested: int
    applied: int


class SkillCastResponse(BaseModel):
    caster: SkillCastCaster
    applied: List[SkillCastApplied]
