import re

from pydantic import BaseModel, root_validator, validator, constr, conint, conlist, StrictInt
from typing import List, Optional, Any, Dict
from enum import Enum
from datetime import datetime

# -----------------------------------------------------------------------------
# 1. Перечисления (Enum)
# -----------------------------------------------------------------------------

class ItemType(str, Enum):
    head = "head"
    body = "body"
    cloak = "cloak"
    belt = "belt"
    ring = "ring"
    necklace = "necklace"
    weapon = "weapon"
    consumable = "consumable"
    resource = "resource"
    scroll = "scroll"
    misc = "misc"
    bracelet = "bracelet"
    recipe = "recipe"
    gem = "gem"
    rune = "rune"
    gathering_tool = "gathering_tool"
    furniture = "furniture"


# Armor class only means something for these slots (cloak/belt have none)
ARMOR_SUBCLASS_TYPES = ("head", "body")
WEAPON_SUBCLASS_TYPES = ("weapon",)

# FEAT-164: rarity cap. Mythical/divine/demonic exist ONLY on equipment; every
# other item type (incl. any future non-equipment type) is capped at legendary.
# These are sets — no ordering between rarities is implied.
EQUIPMENT_ITEM_TYPES = frozenset({"head", "body", "cloak", "belt", "ring", "necklace", "bracelet", "weapon"})
EQUIPMENT_ONLY_RARITIES = frozenset({"mythical", "divine", "demonic"})
EQUIPMENT_ONLY_RARITY_ERROR = (
    "Мифическая, божественная и демоническая редкость доступны только для снаряжения"
)
FOOD_ITEM_TYPE = "consumable"
# FEAT-274: a negative instant recovery (harmful food / drink) is for food only.
RECOVERY_FIELDS = ("health_recovery", "mana_recovery", "energy_recovery", "stamina_recovery")
NEGATIVE_RECOVERY_NOT_FOOD_ERROR = "Отрицательное восстановление бывает только у еды и напитков"
# FEAT-199: only a head item can be a mask (it takes the helmet slot)
MASK_ITEM_TYPE = "head"


def _enum_value(value):
    return value.value if isinstance(value, Enum) else value


# FEAT-180: house furniture — the room it stands in and sane input bounds
# (the admin sets the numbers; there is no cap on the sum in a room).
FURNITURE_ROOM_TYPES = ("hall", "bedroom", "storage", "workshop")
FURNITURE_MAX_SLEEP_BONUS = 10.0
FURNITURE_MAX_STORAGE_STACKS = 1000
FURNITURE_MAX_PCT = 100.0
# FEAT-180 stage 6a: seeds — the house room they grow in and input bounds.
SEED_ROOM_TYPES = ("garden", "greenhouse", "apiary")
SEED_FIELDS = ("seed_result_item_id", "seed_result_quantity", "seed_grow_hours", "seed_room_type",
               "seed_herbalism_xp")
SEED_MAX_QUANTITY = 100
SEED_MAX_GROW_HOURS = 720
SEED_MAX_XP = 10000


def is_rarity_allowed_for_type(item_type, item_rarity) -> bool:
    """False when an equipment-only rarity is used on a non-equipment type."""
    return not (
        _enum_value(item_rarity) in EQUIPMENT_ONLY_RARITIES
        and _enum_value(item_type) not in EQUIPMENT_ITEM_TYPES
    )


class ResourceSubcategory(str, Enum):
    """FEAT-165: resource subcategory (only for item_type='resource')."""
    # raw materials
    ore = "ore"
    herb = "herb"
    wood = "wood"
    ingredient = "ingredient"
    trophy = "trophy"
    # refined products
    ingot = "ingot"
    magic_dust = "magic_dust"
    essence = "essence"
    reagent = "reagent"
    material = "material"
    # profession consumables
    whetstone = "whetstone"
    repair_kit = "repair_kit"


class WhetstoneGroup(str, Enum):
    """FEAT-165: which gear a sharpening stone fits."""
    weapon_armor = "weapon_armor"
    cloak_belt = "cloak_belt"
    jewelry = "jewelry"


WHETSTONE_LEVELS = (1, 2, 3)
# Items that may have socket_count > 0 (belt has no sockets since FEAT-165)
SOCKETABLE_ITEM_TYPES = frozenset({"weapon", "head", "body", "cloak", "ring", "necklace", "bracelet"})

# FEAT-165 conversions / refining bounds
CONVERSION_QTY_MIN = 1
CONVERSION_QTY_MAX = 100
REFINE_MAX_QUANTITY = 9999


class ArmorSubclass(str, Enum):
    cloth = "cloth"
    light_armor = "light_armor"
    medium_armor = "medium_armor"
    heavy_armor = "heavy_armor"


class WeaponSubclass(str, Enum):
    """Weapon kind. Each kind belongs to one category; see WEAPON_KIND_CATEGORY."""
    sword = "sword"
    hatchet = "hatchet"
    mace = "mace"
    sabre = "sabre"
    dagger = "dagger"
    espada = "espada"
    tanto = "tanto"
    war_pick = "war_pick"
    bastard_sword = "bastard_sword"
    axe = "axe"
    katana = "katana"
    broadsword = "broadsword"
    rapier = "rapier"
    war_hammer = "war_hammer"
    zweihander = "zweihander"
    maul = "maul"
    battle_axe = "battle_axe"
    scythe = "scythe"
    nodachi = "nodachi"
    halberd = "halberd"
    glaive = "glaive"
    pike = "pike"
    spear = "spear"
    naginata = "naginata"
    bow = "bow"
    pistol = "pistol"
    musket = "musket"
    buckler = "buckler"
    targe = "targe"
    tower_shield = "tower_shield"
    lute = "lute"
    knuckledusters = "knuckledusters"
    staff = "staff"
    grimoire = "grimoire"
    amulet = "amulet"
    rod = "rod"
    magic_weapon = "magic_weapon"
    catalyst = "catalyst"
    wand = "wand"


# Category of each weapon kind (for class equipment restrictions)
WEAPON_KIND_CATEGORY = {
    "sword": "one_handed", "hatchet": "one_handed", "mace": "one_handed", "sabre": "one_handed", "dagger": "one_handed", "rapier": "one_handed", "tanto": "one_handed", "war_pick": "one_handed",
    "bastard_sword": "one_and_half", "axe": "one_and_half", "katana": "one_and_half", "broadsword": "one_and_half", "espada": "one_and_half", "war_hammer": "one_and_half",
    "zweihander": "two_handed", "maul": "two_handed", "battle_axe": "two_handed", "scythe": "two_handed", "nodachi": "two_handed",
    "halberd": "polearm", "glaive": "polearm", "pike": "polearm", "spear": "polearm", "naginata": "polearm",
    "bow": "ranged", "pistol": "ranged", "musket": "ranged",
    "buckler": "shield", "targe": "shield", "tower_shield": "shield",
    "lute": "other", "knuckledusters": "other",
    "staff": "magic", "grimoire": "magic", "amulet": "magic", "rod": "magic", "magic_weapon": "magic", "catalyst": "magic", "wand": "magic",
}


class ToolCategory(str, Enum):
    pickaxe = "pickaxe"
    sickle = "sickle"
    axe = "axe"


# Equipment-stat modifier fields that gathering_tool items must NOT set.
GATHERING_TOOL_FORBIDDEN_STAT_FIELDS = (
    "strength_modifier",
    "agility_modifier",
    "intelligence_modifier",
    "endurance_modifier",
    "health_modifier",
    "energy_modifier",
    "mana_modifier",
    "stamina_modifier",
    "charisma_modifier",
    "luck_modifier",
    "stealth_modifier",
    "pvp_damage_bonus",
    "damage_modifier",
    "dodge_modifier",
    "res_effects_modifier",
    "res_physical_modifier",
    "res_catting_modifier",
    "res_crushing_modifier",
    "res_piercing_modifier",
    "res_magic_modifier",
    "res_fire_modifier",
    "res_ice_modifier",
    "res_watering_modifier",
    "res_electricity_modifier",
    "res_wind_modifier",
    "res_sainting_modifier",
    "res_damning_modifier",
    "critical_hit_chance_modifier",
    "critical_damage_modifier",
    "health_recovery",
    "energy_recovery",
    "mana_recovery",
    "stamina_recovery",
    "vul_effects_modifier",
    "vul_physical_modifier",
    "vul_catting_modifier",
    "vul_crushing_modifier",
    "vul_piercing_modifier",
    "vul_magic_modifier",
    "vul_fire_modifier",
    "vul_ice_modifier",
    "vul_watering_modifier",
    "vul_electricity_modifier",
    "vul_sainting_modifier",
    "vul_wind_modifier",
    "vul_damning_modifier",
)


class ItemRarity(str, Enum):
    common = "common"
    rare = "rare"
    epic = "epic"
    legendary = "legendary"
    mythical = "mythical"
    divine = "divine"
    demonic = "demonic"

# -----------------------------------------------------------------------------
# FEAT-168: боевые эффекты расходников
# -----------------------------------------------------------------------------

# Whitelisted vocabulary. Kept in sync with the skills admin
# (frontend/src/components/AdminSkillsPage/skillConstants.ts) so items and
# skills can never describe an effect the battle engine does not understand.
EFFECT_TARGET_SIDES = frozenset({"self", "enemy", "ally", "all_allies"})
DAMAGE_TARGET_SIDES = frozenset({"self", "enemy", "ally", "all_allies"})
DAMAGE_WEAPON_SLOTS = frozenset({"main_weapon", "additional_weapons", "no_weapon"})
DAMAGE_TYPES = frozenset({
    "all", "physical", "catting", "crushing", "piercing", "magic", "fire",
    "ice", "watering", "electricity", "wind", "sainting", "damning",
})
# Exactly the shapes battle-service implements in `resolve_aoe_targets`
# (`battle-service/app/main.py`): single = one target, splash = both neighbours
# in the enemy lineup, cleave = the next one, all = every enemy, random_n =
# `aoe_max_targets - 1` random extras. Anything else would save and then
# silently degrade to single-target, so it is rejected here.
AOE_SHAPES = frozenset({"single", "splash", "cleave", "all", "random_n"})

# How a consumable behaves in battle. NULL is the same as "instant".
CONSUMABLE_ACTIONS = frozenset({"instant", "weapon_coating", "cleanse"})

# Only these item types may carry a battle effect payload.
BATTLE_EFFECT_ITEM_TYPES = frozenset({"consumable", "scroll"})

# --- XP buff types (FEAT-168 #6) -------------------------------------------
# One item may carry several of these at once (`item_xp_buffs`), so an admin can
# build e.g. «книга: +25 % к опыту за задания и +10 % к опыту профессии».
#
# `xp_bonus` keeps its historic meaning (profession XP) — `active_buffs` rows and
# item definitions written before FEAT-168 must not break, so it is NOT renamed.
XP_BUFF_PROFESSION = "xp_bonus"
XP_BUFF_GATHERING = "gathering_xp_bonus"
# Umbrella: every character-XP source at once.
XP_BUFF_CHARACTER_ALL = "character_xp_bonus"
# Granular character-XP sources.
XP_BUFF_CHARACTER_BATTLE = "character_xp_battle_bonus"
XP_BUFF_CHARACTER_POST = "character_xp_post_bonus"
XP_BUFF_CHARACTER_QUEST = "character_xp_quest_bonus"
XP_BUFF_CHARACTER_TITLE = "character_xp_title_bonus"
XP_BUFF_CHARACTER_PASS = "character_xp_pass_bonus"

# Granular source → umbrella type that also applies to it.
XP_BUFF_PARENTS = {
    XP_BUFF_CHARACTER_BATTLE: XP_BUFF_CHARACTER_ALL,
    XP_BUFF_CHARACTER_POST: XP_BUFF_CHARACTER_ALL,
    XP_BUFF_CHARACTER_QUEST: XP_BUFF_CHARACTER_ALL,
    XP_BUFF_CHARACTER_TITLE: XP_BUFF_CHARACTER_ALL,
    XP_BUFF_CHARACTER_PASS: XP_BUFF_CHARACTER_ALL,
}

# Buff types allowed on an item (`items.buff_type` and `item_xp_buffs.buff_type`).
# Until FEAT-168 `items.buff_type` was an unvalidated free string; every row
# written before it uses "xp_bonus".
ALLOWED_BUFF_TYPES = frozenset({
    XP_BUFF_PROFESSION,
    XP_BUFF_GATHERING,
    XP_BUFF_CHARACTER_ALL,
    XP_BUFF_CHARACTER_BATTLE,
    XP_BUFF_CHARACTER_POST,
    XP_BUFF_CHARACTER_QUEST,
    XP_BUFF_CHARACTER_TITLE,
    XP_BUFF_CHARACTER_PASS,
})

# Guard rails for the admin form: a book may not be stronger than +1000 % and
# may not last longer than a week.
MAX_XP_BUFF_ROWS = len(ALLOWED_BUFF_TYPES)
MAX_XP_BUFF_VALUE = 10.0
MAX_XP_BUFF_DURATION_MINUTES = 7 * 24 * 60

MAX_ITEM_EFFECT_ROWS = 20
MAX_ITEM_DAMAGE_ROWS = 10
MAX_EFFECT_MAGNITUDE = 10000.0
MAX_COATING_TURNS = 50
MAX_COATING_BONUS_DAMAGE = 10000.0

# Effect names / attribute keys reach the battle engine as-is, so they may only
# contain plain identifier characters (latin, digits, _ - : and space).
_EFFECT_TOKEN_RE = re.compile(r"^[A-Za-z0-9_:\- ]+$")


def _check_effect_token(value: Optional[str], field_label: str, max_len: int) -> Optional[str]:
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    if len(value) > max_len:
        raise ValueError(f"{field_label}: не длиннее {max_len} символов")
    if not _EFFECT_TOKEN_RE.match(value):
        raise ValueError(f"{field_label}: допустимы только латинские буквы, цифры, _ - : и пробел")
    return value


class ItemXpBuffIn(BaseModel):
    """FEAT-168 #6: одна строка ускорения опыта у предмета (книги, свитки)."""
    buff_type: str
    # Доля: 0.25 = +25 %
    value: float
    duration_minutes: int = 60

    @validator("buff_type")
    def _v_buff_type(cls, v):
        if v not in ALLOWED_BUFF_TYPES:
            raise ValueError("Недопустимый тип опыта")
        return v

    @validator("value")
    def _v_value(cls, v):
        if not 0 < v <= MAX_XP_BUFF_VALUE:
            raise ValueError(
                f"Прибавка к опыту должна быть больше 0 и не больше {int(MAX_XP_BUFF_VALUE * 100)} %"
            )
        return v

    @validator("duration_minutes")
    def _v_duration(cls, v):
        if not 1 <= v <= MAX_XP_BUFF_DURATION_MINUTES:
            raise ValueError(
                f"Длительность баффа опыта должна быть от 1 до {MAX_XP_BUFF_DURATION_MINUTES} минут"
            )
        return v


# NOTE (FEAT-168, review #1 issue 2): the *Out schemas below deliberately do NOT
# inherit from their *In counterparts. Inheriting would re-run the request
# validators on the way out, so one bad row already in the database (a legacy
# free-string `buff_type`, a `value` of 0, a shape written before a whitelist
# existed) would turn a plain read into a 500. Reading stored data must never
# fail: validation belongs on the write path only.

class ItemXpBuffOut(BaseModel):
    """Ответная форма строки ускорения опыта — без валидации.

    Отдаёт то, что лежит в базе, каким бы оно ни было: чтение не должно падать
    из-за строки, записанной до появления белого списка.
    """
    id: int
    buff_type: str
    value: float
    duration_minutes: int

    class Config:
        orm_mode = True


class ItemEffectIn(BaseModel):
    """Одна строка эффекта предмета (зеркало skill_perk_effects)."""
    target_side: str = "self"
    effect_name: str
    description: Optional[str] = None
    chance: int = 100
    duration: int = 1
    magnitude: float = 0.0
    # Effect-specific second value (e.g. Burn: dodge reduction, percentage points).
    secondary_magnitude: Optional[float] = None
    attribute_key: Optional[str] = None

    @validator("target_side")
    def _v_target_side(cls, v):
        if v not in EFFECT_TARGET_SIDES:
            raise ValueError("Недопустимая цель эффекта")
        return v

    @validator("effect_name")
    def _v_effect_name(cls, v):
        name = _check_effect_token(v, "Название эффекта", 50)
        if not name:
            raise ValueError("Название эффекта обязательно")
        return name

    @validator("attribute_key")
    def _v_attribute_key(cls, v):
        return _check_effect_token(v, "Ключ характеристики", 50)

    @validator("chance")
    def _v_chance(cls, v):
        if not 0 <= v <= 100:
            raise ValueError("Шанс эффекта должен быть от 0 до 100")
        return v

    @validator("duration")
    def _v_duration(cls, v):
        if not 0 <= v <= 100:
            raise ValueError("Длительность эффекта должна быть от 0 до 100 ходов")
        return v

    @validator("magnitude")
    def _v_magnitude(cls, v):
        if not -MAX_EFFECT_MAGNITUDE <= v <= MAX_EFFECT_MAGNITUDE:
            raise ValueError(
                f"Сила эффекта должна быть от -{int(MAX_EFFECT_MAGNITUDE)} до {int(MAX_EFFECT_MAGNITUDE)}"
            )
        return v

    @validator("secondary_magnitude")
    def _v_secondary_magnitude(cls, v):
        if v is None:
            return v
        if not -MAX_EFFECT_MAGNITUDE <= v <= MAX_EFFECT_MAGNITUDE:
            raise ValueError(
                f"Второе значение эффекта должно быть от -{int(MAX_EFFECT_MAGNITUDE)} до {int(MAX_EFFECT_MAGNITUDE)}"
            )
        return v


class ItemEffectOut(BaseModel):
    """Ответная форма строки эффекта — без валидации (см. заметку выше)."""
    id: int
    target_side: str
    effect_name: str
    description: Optional[str] = None
    chance: int
    duration: int
    magnitude: float
    secondary_magnitude: Optional[float] = None
    attribute_key: Optional[str] = None

    class Config:
        orm_mode = True


class ItemDamageIn(BaseModel):
    """Одна строка урона предмета (зеркало skill_perk_damage)."""
    damage_type: str
    amount: float = 0.0
    description: Optional[str] = None
    weapon_slot: str = "no_weapon"
    target_side: str = "enemy"
    # Хранится и валидируется, но боевой движок его НЕ бросает: у строк урона
    # предмета шанс игнорируется ровно так же, как у атакующих строк навыка
    # (battle-service `_make_action_core`). Поле оставлено ради единой формы
    # строки с skill_perk_damage; админка его намеренно не показывает.
    chance: int = 100
    aoe_shape: str = "single"
    aoe_falloff: int = 50
    aoe_max_targets: int = 3

    @validator("damage_type")
    def _v_damage_type(cls, v):
        if v not in DAMAGE_TYPES:
            raise ValueError("Недопустимый тип урона")
        return v

    @validator("weapon_slot")
    def _v_weapon_slot(cls, v):
        if v not in DAMAGE_WEAPON_SLOTS:
            raise ValueError("Недопустимый слот оружия")
        return v

    @validator("target_side")
    def _v_target_side(cls, v):
        if v not in DAMAGE_TARGET_SIDES:
            raise ValueError("Недопустимая цель урона")
        return v

    @validator("aoe_shape")
    def _v_aoe_shape(cls, v):
        if v not in AOE_SHAPES:
            raise ValueError("Недопустимая форма области урона")
        return v

    @validator("chance")
    def _v_chance(cls, v):
        if not 0 <= v <= 100:
            raise ValueError("Шанс урона должен быть от 0 до 100")
        return v

    @validator("amount")
    def _v_amount(cls, v):
        if not -MAX_EFFECT_MAGNITUDE <= v <= MAX_EFFECT_MAGNITUDE:
            raise ValueError(
                f"Урон должен быть от -{int(MAX_EFFECT_MAGNITUDE)} до {int(MAX_EFFECT_MAGNITUDE)}"
            )
        return v

    @validator("aoe_falloff")
    def _v_aoe_falloff(cls, v):
        if not 0 <= v <= 100:
            raise ValueError("Затухание области должно быть от 0 до 100")
        return v

    @validator("aoe_max_targets")
    def _v_aoe_max_targets(cls, v):
        if not 1 <= v <= 10:
            raise ValueError("Число целей области должно быть от 1 до 10")
        return v


class ItemDamageOut(BaseModel):
    """Ответная форма строки урона — без валидации (см. заметку выше)."""
    id: int
    damage_type: str
    amount: float
    description: Optional[str] = None
    weapon_slot: str
    target_side: str
    chance: int
    aoe_shape: str
    aoe_falloff: int
    aoe_max_targets: int

    class Config:
        orm_mode = True


# -----------------------------------------------------------------------------
# 2. Схемы для предметов (Items)
# -----------------------------------------------------------------------------

class ItemBase(BaseModel):
    """
    Базовая схема для предмета, содержит все основные поля.
    """
    name: str
    image: Optional[str] = None
    item_level: int
    item_type: ItemType
    item_rarity: ItemRarity

    # Разрешаем None, если в базе данных price может быть NULL
    price: Optional[int] = None

    max_stack_size: int
    is_unique: bool
    description: Optional[str] = None

    socket_count: int = 0
    # Сколько дополнительных быстрых слотов даёт надетый предмет (база — 4, потолок — 10;
    # см. crud.recalc_fast_slots). Колонка и расчёт существовали давно, а в схеме поля не
    # было: админка отправляла «Бонус быстрых слотов», Pydantic его молча отбрасывал, и ни
    # один пояс не мог дать ни одного слота.
    fast_slot_bonus: int = 0
    whetstone_level: Optional[int] = None
    identify_level: Optional[int] = None
    # FEAT-165
    resource_subcategory: Optional[ResourceSubcategory] = None
    whetstone_group: Optional[WhetstoneGroup] = None

    # Buff fields (for consumable buff items like XP books)
    buff_type: Optional[str] = None
    buff_value: Optional[float] = None
    buff_duration_minutes: Optional[int] = None

    # FEAT-164: food gives "Сытость" (24h) when eaten via /eat-food
    is_food: bool = False
    # FEAT-272: a drink — food (is_food) that fills its own satiety slot next to food
    is_drink: bool = False
    # FEAT-178: a cloak worn as a camp backpack (capacity by rarity)
    is_backpack: bool = False
    # FEAT-199: a head item worn as a mask (hides the face during crimes)
    is_mask: bool = False

    # FEAT-180: furniture for a house room; only the bonus of its room type applies
    furniture_room_type: Optional[str] = None
    furniture_sleep_bonus: float = 0.0
    furniture_storage_stacks: int = 0
    furniture_xp_bonus_pct: float = 0.0
    furniture_refine_bonus_pct: float = 0.0

    # FEAT-180 stage 6a: a seed (resource) — all five set, or none
    seed_result_item_id: Optional[int] = None
    seed_result_quantity: Optional[int] = None
    seed_grow_hours: Optional[int] = None
    seed_room_type: Optional[str] = None
    seed_herbalism_xp: Optional[int] = None

    # FEAT-180 stage 6b: an elite trophy (resource / trophy) for a house trophy hall,
    # and a home teleport scroll (scroll) to a house's return circle
    is_elite_trophy: bool = False
    is_home_teleport: bool = False

    # FEAT-168: battle behaviour of a consumable (NULL == "instant")
    consumable_action: Optional[str] = None
    coating_turns: Optional[int] = None
    coating_bonus_damage: Optional[float] = None

    max_durability: int = 0
    repair_power: Optional[int] = None

    primary_damage_type: Optional[str] = None
    armor_subclass: Optional[ArmorSubclass] = None
    weapon_subclass: Optional[WeaponSubclass] = None

    # Gathering tool fields (only meaningful when item_type='gathering_tool')
    tool_category: Optional[ToolCategory] = None
    gather_double_chance_bonus: Optional[float] = None
    gather_speed_bonus_pct: Optional[float] = None
    gather_stamina_bonus_pct: Optional[float] = None


    # Модификаторы характеристик
    strength_modifier: Optional[int] = None
    agility_modifier: Optional[int] = None
    intelligence_modifier: Optional[int] = None
    endurance_modifier: Optional[int] = None
    health_modifier: Optional[int] = None
    energy_modifier: Optional[int] = None
    mana_modifier: Optional[int] = None
    stamina_modifier: Optional[int] = None
    charisma_modifier: Optional[int] = None
    luck_modifier: Optional[int] = None
    stealth_modifier: Optional[int] = None
    damage_modifier: Optional[int] = None
    dodge_modifier: Optional[int] = None
    res_effects_modifier: Optional[float] = None
    res_physical_modifier: Optional[float] = None
    res_catting_modifier: Optional[float] = None
    res_crushing_modifier: Optional[float] = None
    res_piercing_modifier: Optional[float] = None
    res_magic_modifier: Optional[float] = None
    res_fire_modifier: Optional[float] = None
    res_ice_modifier: Optional[float] = None
    res_watering_modifier: Optional[float] = None
    res_electricity_modifier: Optional[float] = None
    res_wind_modifier: Optional[float] = None
    res_sainting_modifier: Optional[float] = None
    res_damning_modifier: Optional[float] = None
    critical_hit_chance_modifier: Optional[float] = None
    critical_damage_modifier: Optional[float] = None
    health_recovery: Optional[int] = None
    energy_recovery: Optional[int] = None
    mana_recovery: Optional[int] = None
    stamina_recovery: Optional[int] = None

    vul_effects_modifier: Optional[float] = None
    vul_physical_modifier: Optional[float] = None
    vul_catting_modifier: Optional[float] = None
    vul_crushing_modifier: Optional[float] = None
    vul_piercing_modifier: Optional[float] = None
    vul_magic_modifier: Optional[float] = None
    vul_fire_modifier: Optional[float] = None
    vul_ice_modifier: Optional[float] = None
    vul_watering_modifier: Optional[float] = None
    vul_electricity_modifier: Optional[float] = None
    vul_sainting_modifier: Optional[float] = None
    vul_wind_modifier: Optional[float] = None
    vul_damning_modifier: Optional[float] = None

    # FEAT-277: «Урон по игрокам», % (only against player characters, battle-service)
    pvp_damage_bonus: Optional[float] = None
    # FEAT-277: «Тираж» — NULL = unlimited. A partial PUT that omits the key keeps it; explicit null clears it.
    max_copies: Optional[int] = None
    # FEAT-279: «Край происхождения» — `Regions.id` (locations-service); NULL = not regional.
    # A partial PUT that omits the key keeps it; explicit null clears it.
    origin_region_id: Optional[int] = None
    # FEAT-278: «Сундук с выбором» (misc only) — its variants are `ItemCreate.choice_options`
    is_choice_chest: bool = False


# FEAT-277
MAX_COPIES_LIMIT = 100000
PVP_DAMAGE_BONUS_MAX = 100.0
MSG_MAX_COPIES_RANGE = f"Тираж — целое число от 1 до {MAX_COPIES_LIMIT} (пусто — без ограничений)"
MSG_PVP_BONUS_RANGE = f"«Урон по игрокам» — от 0 до {PVP_DAMAGE_BONUS_MAX:g} %"
# FEAT-279
MSG_ORIGIN_REGION_INVALID = "Край происхождения — идентификатор края (пусто — без края)"


# FEAT-278: «Сундук с выбором»
CHOICE_CHEST_ITEM_TYPE = "misc"
CHOICE_CHEST_MIN_OPTIONS = 2
CHOICE_CHEST_MAX_OPTIONS = 20
CHOICE_OPTION_MAX_QUANTITY = 100
MSG_CHEST_TYPE = "Сундуком с выбором может быть только предмет типа «Разное»"
MSG_CHEST_NO_LIMIT = "У сундука с выбором не может быть тиража"
MSG_CHEST_OPTIONS_COUNT = (f"В сундуке с выбором должно быть от {CHOICE_CHEST_MIN_OPTIONS} "
                           f"до {CHOICE_CHEST_MAX_OPTIONS} вариантов")
MSG_CHEST_OPTION_DUPLICATE = "Один предмет можно положить в сундук только один раз"
MSG_CHEST_OPTION_QUANTITY = f"Количество варианта — от 1 до {CHOICE_OPTION_MAX_QUANTITY}"
MSG_CHEST_OPTIONS_NOT_CHEST = "Варианты задаются только у сундука с выбором"


class ChoiceOptionIn(BaseModel):
    item_id: int
    quantity: int = 1

    @validator("item_id")
    def _check_item_id(cls, value):
        if value <= 0:
            raise ValueError("Укажите предмет варианта")
        return value

    @validator("quantity")
    def _check_quantity(cls, value):
        if not 1 <= value <= CHOICE_OPTION_MAX_QUANTITY:
            raise ValueError(MSG_CHEST_OPTION_QUANTITY)
        return value


class ChoiceOptionOut(BaseModel):
    """A variant in the item editor: the stored row + what the editor shows of the item."""
    item_id: int
    quantity: int
    sort_order: int = 0
    name: Optional[str] = None
    image: Optional[str] = None
    item_type: Optional[str] = None
    item_rarity: Optional[str] = None
    max_copies: Optional[int] = None


# FEAT-225 (was FEAT-223 `read_text`): item read pages («Прочитать», a book).
# Stored in `items.read_pages` JSON as [{"title": str | None, "text": str}].
READ_PAGES_MAX = 50
READ_PAGE_TEXT_MAX = 3000
READ_PAGE_TITLE_MAX = 120
MSG_READ_PAGES_TOO_MANY = f"Не больше {READ_PAGES_MAX} страниц"


class ReadPageIn(BaseModel):
    """One page of an item's read text. `text` defaults to "" so a page that
    has only a title gets the Russian «нет текста» error, not a pydantic one."""
    title: Optional[str] = None
    text: str = ""


class ReadPageOut(BaseModel):
    title: Optional[str] = None
    text: str


def _page_field(page, key):
    if isinstance(page, dict):
        return page.get(key)
    return getattr(page, key, None)


def check_read_pages_count(value):
    """Pre-check before parsing every page: a 10 000-entry list is refused cheaply."""
    if isinstance(value, (list, tuple)) and len(value) > READ_PAGES_MAX:
        raise ValueError(MSG_READ_PAGES_TOO_MANY)
    return value


def normalize_read_pages(value) -> Optional[List[dict]]:
    """FEAT-225 D2: None → None; per page strip title (blank → None) and text;
    a page with neither title nor text is dropped; a title without text →
    ValueError «Страница N: нет текста»; limits → Russian ValueError with the
    1-based page number; nothing left → None.

    Pages are stored verbatim otherwise (plain text, the client never renders HTML).
    """
    if value is None:
        return None
    if len(value) > READ_PAGES_MAX:
        raise ValueError(MSG_READ_PAGES_TOO_MANY)
    pages: List[dict] = []
    for number, page in enumerate(value, start=1):
        title = (_page_field(page, "title") or "").strip() or None
        text = (_page_field(page, "text") or "").strip()
        if not text:
            if title is None:
                continue
            raise ValueError(f"Страница {number}: нет текста")
        if title is not None and len(title) > READ_PAGE_TITLE_MAX:
            raise ValueError(f"Страница {number}: заголовок длиннее {READ_PAGE_TITLE_MAX} символов")
        if len(text) > READ_PAGE_TEXT_MAX:
            raise ValueError(f"Страница {number}: текст длиннее {READ_PAGE_TEXT_MAX} символов")
        pages.append({"title": title, "text": text})
    return pages or None


# FEAT-229: stolen goods are editable in the item editor. A stolen item is sold only to a fence
# (locations-service), which buys it by its goods group — the 12 economy groups of character-service
# (`econ_core.GOODS_GROUPS`, table `econ_goods_groups`), mirrored here.
STOLEN_GOODS_GROUPS = (
    "food", "ore_metal", "wood", "herbs", "hides_textiles", "magic",
    "weapons", "armor", "jewelry", "potions", "tools", "household",
)
MSG_STOLEN_NEEDS_GROUP = "Краденому предмету нужна группа товаров — по ней его покупает скупщик"
MSG_BALE_GROUP_UNKNOWN = "Неизвестная группа товаров"


def stolen_marks_problem(is_stolen, bale_group) -> Optional[str]:
    """The stored pair after a save: a stolen item needs a known goods group (pure)."""
    if not is_stolen:
        return None
    if not bale_group:
        return MSG_STOLEN_NEEDS_GROUP
    if bale_group not in STOLEN_GOODS_GROUPS:
        return MSG_BALE_GROUP_UNKNOWN
    return None


class ItemCreate(ItemBase):
    """
    Схема для создания/обновления предмета.
    Включает валидацию специфичных для gathering_tool полей.
    """
    # Recipe item -> the recipe it teaches. Existence is checked in the endpoint.
    blueprint_recipe_id: Optional[int] = None

    # FEAT-168: nested battle effect rows. Replace-all semantics on update.
    effects: List[ItemEffectIn] = []
    damage_entries: List[ItemDamageIn] = []
    # FEAT-168 #6: nested XP acceleration rows. Replace-all semantics on update.
    xp_buffs: List[ItemXpBuffIn] = []
    # FEAT-225: pages read from the item (admin-only body, see ItemAdminRead).
    # Partial PUT keeps the stored pages when the key is not sent; explicit
    # null / [] clears them.
    read_pages: Optional[List[ReadPageIn]] = None
    # FEAT-229: «Краденое» + the goods group the fence buys it by. Omitted (or null) = unchanged on a
    # partial PUT; a non-stolen item drops its group. The pair is checked on the stored state.
    is_stolen: Optional[bool] = None
    bale_group: Optional[str] = None
    # FEAT-278: the variants of a «Сундук с выбором». Replace-all; a PUT that omits the key keeps the stored list
    # (the chest flag is checked against it in the endpoint). Existence / limits are checked in choice_chest.py.
    choice_options: Optional[List[ChoiceOptionIn]] = None

    @root_validator
    def _validate_choice_chest(cls, values):
        """FEAT-278: a chest is a misc item without a limit; variants belong to a chest only, each item once."""
        item_type = _enum_value(values.get("item_type"))
        options = values.get("choice_options")
        if not values.get("is_choice_chest"):
            if options:
                raise ValueError(MSG_CHEST_OPTIONS_NOT_CHEST)
            return values
        if item_type is not None and item_type != CHOICE_CHEST_ITEM_TYPE:
            raise ValueError(MSG_CHEST_TYPE)
        if values.get("max_copies") is not None:
            raise ValueError(MSG_CHEST_NO_LIMIT)
        if options is not None:
            if not CHOICE_CHEST_MIN_OPTIONS <= len(options) <= CHOICE_CHEST_MAX_OPTIONS:
                raise ValueError(MSG_CHEST_OPTIONS_COUNT)
            ids = [row.item_id for row in options]
            if len(set(ids)) != len(ids):
                raise ValueError(MSG_CHEST_OPTION_DUPLICATE)
        return values

    @validator("bale_group", pre=True)
    def _check_bale_group(cls, value):
        if value is None:
            return None
        value = str(value).strip()
        if not value:
            return None
        if value not in STOLEN_GOODS_GROUPS:
            raise ValueError(MSG_BALE_GROUP_UNKNOWN)
        return value

    @validator("max_copies")
    def _check_max_copies(cls, value):
        if value is not None and not (1 <= value <= MAX_COPIES_LIMIT):
            raise ValueError(MSG_MAX_COPIES_RANGE)
        return value

    @validator("origin_region_id")
    def _check_origin_region_id(cls, value):
        if value is not None and value <= 0:
            raise ValueError(MSG_ORIGIN_REGION_INVALID)
        return value

    @validator("pvp_damage_bonus")
    def _check_pvp_damage_bonus(cls, value):
        if value is not None and not (0 <= value <= PVP_DAMAGE_BONUS_MAX):
            raise ValueError(MSG_PVP_BONUS_RANGE)
        return value

    @validator("read_pages", pre=True)
    def _check_read_pages_count(cls, value):
        return check_read_pages_count(value)

    @validator("read_pages")
    def _normalize_read_pages(cls, value):
        return normalize_read_pages(value)

    @root_validator
    def _validate_xp_buffs(cls, values):
        """FEAT-168 #6: список ускорений опыта у предмета."""
        rows = values.get("xp_buffs") or []
        if not rows:
            return values

        if len(rows) > MAX_XP_BUFF_ROWS:
            raise ValueError(f"Не больше {MAX_XP_BUFF_ROWS} строк опыта у предмета")

        seen = set()
        for row in rows:
            if row.buff_type in seen:
                raise ValueError("Один тип опыта можно указать у предмета только один раз")
            seen.add(row.buff_type)

        if values.get("is_food"):
            raise ValueError("Еда не может ускорять опыт")

        # An XP book is consumed like any other consumable/scroll.
        item_type = _enum_value(values.get("item_type"))
        if item_type not in BATTLE_EFFECT_ITEM_TYPES:
            raise ValueError("Ускорение опыта доступно только для расходников и свитков")

        # Exactly one source of truth: the rows replace the legacy single-buff
        # columns, which the endpoint clears on save.
        return values

    @root_validator
    def _validate_battle_effects(cls, values):
        """FEAT-168: effect payload, coating settings and the buff_type whitelist."""
        item_type = _enum_value(values.get("item_type"))
        effects = values.get("effects") or []
        damage_entries = values.get("damage_entries") or []
        action = values.get("consumable_action")
        coating_turns = values.get("coating_turns")
        coating_bonus = values.get("coating_bonus_damage")

        if len(effects) > MAX_ITEM_EFFECT_ROWS:
            raise ValueError(f"Не больше {MAX_ITEM_EFFECT_ROWS} эффектов у предмета")
        if len(damage_entries) > MAX_ITEM_DAMAGE_ROWS:
            raise ValueError(f"Не больше {MAX_ITEM_DAMAGE_ROWS} строк урона у предмета")

        if action is not None:
            if action not in CONSUMABLE_ACTIONS:
                raise ValueError("Недопустимый тип применения расходника")
            if action == "instant":
                # Stored as NULL — "instant" is the absence of a special action.
                values["consumable_action"] = action = None

        has_battle_payload = bool(effects or damage_entries) or action is not None or \
            coating_turns is not None or coating_bonus is not None
        if has_battle_payload:
            if item_type not in BATTLE_EFFECT_ITEM_TYPES:
                raise ValueError("Боевые эффекты доступны только для расходников и свитков")
            if values.get("is_food"):
                raise ValueError("Еда не может иметь боевых эффектов")

        if action == "weapon_coating":
            if coating_turns is None or not 1 <= coating_turns <= MAX_COATING_TURNS:
                raise ValueError(f"Длительность яда должна быть от 1 до {MAX_COATING_TURNS} ходов")
            if coating_bonus is None or not 0 <= coating_bonus <= MAX_COATING_BONUS_DAMAGE:
                raise ValueError(
                    f"Прибавка урона от яда должна быть от 0 до {int(MAX_COATING_BONUS_DAMAGE)}"
                )
        elif coating_turns is not None or coating_bonus is not None:
            raise ValueError("Параметры яда указываются только для предмета «яд на оружие»")

        buff_type = values.get("buff_type")
        if buff_type and buff_type not in ALLOWED_BUFF_TYPES:
            raise ValueError("Недопустимый тип баффа")
        return values

    @root_validator
    def _validate_type_bound_fields(cls, values):
        item_type = values.get("item_type")
        item_type = item_type.value if isinstance(item_type, Enum) else item_type

        if values.get("armor_subclass") is not None and item_type not in ARMOR_SUBCLASS_TYPES:
            raise ValueError("Класс брони можно указать только для головы и тела")
        if values.get("weapon_subclass") is not None and item_type not in WEAPON_SUBCLASS_TYPES:
            raise ValueError("Подкласс оружия можно указать только для оружия")
        if values.get("blueprint_recipe_id") is not None and item_type != "recipe":
            raise ValueError("Рецепт можно привязать только к предмету-рецепту")
        if (values.get("socket_count") or 0) > 0 and item_type not in SOCKETABLE_ITEM_TYPES:
            raise ValueError("Слоты доступны только для оружия, брони, шлема, плаща и украшений")
        return values

    @root_validator
    def _validate_resource_subcategory(cls, values):
        """FEAT-165: subcategory, sharpening stone and repair kit fields."""
        item_type = _enum_value(values.get("item_type"))
        if item_type is None:
            return values  # field-level validation already failed
        subcategory = _enum_value(values.get("resource_subcategory"))
        whetstone_level = values.get("whetstone_level")
        whetstone_group = values.get("whetstone_group")
        repair_power = values.get("repair_power")
        has_level = whetstone_level not in (None, 0)
        has_power = repair_power not in (None, 0)

        if subcategory is not None and item_type != "resource":
            raise ValueError("Подкатегорию можно указать только для ресурса")

        if subcategory == ResourceSubcategory.whetstone.value:
            if not has_level or whetstone_group is None:
                raise ValueError("Для камня заточки укажите уровень и группу")
            if whetstone_level not in WHETSTONE_LEVELS:
                raise ValueError("Уровень камня заточки должен быть 1, 2 или 3")
        elif has_level or whetstone_group is not None:
            raise ValueError(
                "Уровень и группу камня заточки можно указать только для камня заточки"
            )

        if subcategory == ResourceSubcategory.repair_kit.value:
            if repair_power is None or repair_power <= 0:
                raise ValueError("Для ремкомплекта укажите силу ремонта больше 0")
        elif has_power and item_type == "resource":
            raise ValueError("Сила ремонта указывается только для ремкомплекта")
        return values

    @root_validator
    def _validate_furniture(cls, values):
        item_type = _enum_value(values.get("item_type"))
        if item_type is None:
            return values
        room = values.get("furniture_room_type")
        bonuses = {
            "furniture_sleep_bonus": ("bedroom", FURNITURE_MAX_SLEEP_BONUS),
            "furniture_storage_stacks": ("storage", FURNITURE_MAX_STORAGE_STACKS),
            "furniture_xp_bonus_pct": ("workshop", FURNITURE_MAX_PCT),
            "furniture_refine_bonus_pct": ("workshop", FURNITURE_MAX_PCT),
        }
        if item_type != "furniture":
            if room or any(values.get(f) for f in bonuses):
                raise ValueError("Комната и бонусы мебели задаются только для мебели")
            return values
        if room not in FURNITURE_ROOM_TYPES:
            raise ValueError("Укажите, для какой комнаты эта мебель")
        for field, (bonus_room, top) in bonuses.items():
            value = values.get(field) or 0
            if value < 0 or value > top:
                raise ValueError(f"Бонус мебели должен быть от 0 до {top}")
            if value and room != bonus_room:
                raise ValueError("Этот бонус не действует в комнате такого типа")
        return values

    @root_validator
    def _validate_seed(cls, values):
        """FEAT-180 stage 6a: a seed has all its fields or none; only a resource is a seed."""
        item_type = _enum_value(values.get("item_type"))
        if item_type is None:
            return values
        given = [f for f in SEED_FIELDS if values.get(f) is not None]
        if not given:
            return values
        if item_type != "resource":
            raise ValueError("Семенами может быть только ресурс")
        if len(given) != len(SEED_FIELDS):
            raise ValueError("Для семян укажите всё: что вырастет, сколько, за сколько часов, где и опыт травничества")
        if values["seed_room_type"] not in SEED_ROOM_TYPES:
            raise ValueError("Семена сажают в огороде, оранжерее или на пасеке")
        if not 1 <= values["seed_result_quantity"] <= SEED_MAX_QUANTITY:
            raise ValueError(f"Урожай семян — от 1 до {SEED_MAX_QUANTITY}")
        if not 1 <= values["seed_grow_hours"] <= SEED_MAX_GROW_HOURS:
            raise ValueError(f"Семена растут от 1 до {SEED_MAX_GROW_HOURS} часов")
        if not 0 <= values["seed_herbalism_xp"] <= SEED_MAX_XP:
            raise ValueError(f"Опыт травничества за урожай — от 0 до {SEED_MAX_XP}")
        return values

    @root_validator
    def _validate_house_flags(cls, values):
        """FEAT-180 stage 6b: only a trophy is elite, only a scroll carries home."""
        item_type = _enum_value(values.get("item_type"))
        if item_type is None:
            return values
        if values.get("is_elite_trophy") and (
                item_type != "resource"
                or _enum_value(values.get("resource_subcategory")) != ResourceSubcategory.trophy.value):
            raise ValueError("Элитным может быть только трофей (ресурс с подкатегорией «Трофеи»)")
        if values.get("is_home_teleport") and item_type != "scroll":
            raise ValueError("Свитком возвращения домой может быть только свиток")
        return values

    @root_validator
    def _validate_food_and_rarity(cls, values):
        item_type = _enum_value(values.get("item_type"))
        item_rarity = _enum_value(values.get("item_rarity"))
        if item_type is None or item_rarity is None:
            return values  # field-level validation already failed

        if values.get("is_backpack") and item_type != "cloak":
            raise ValueError("Походным рюкзаком может быть только плащ")
        if values.get("is_mask") and item_type != MASK_ITEM_TYPE:
            raise ValueError("Скрывать личность может только головной убор")
        if values.get("is_food"):
            if item_type != FOOD_ITEM_TYPE:
                raise ValueError("Едой может быть только расходуемый предмет")
            if values.get("buff_type"):
                raise ValueError("Еда не может быть баффовым предметом")
        if values.get("is_drink") and not values.get("is_food"):
            raise ValueError("Напитком может быть только еда: отметьте «Еда»")
        # FEAT-274: only food / drinks hurt on consumption; elsewhere a minus would do nothing.
        if not values.get("is_food") and any((values.get(key) or 0) < 0 for key in RECOVERY_FIELDS):
            raise ValueError(NEGATIVE_RECOVERY_NOT_FOOD_ERROR)

        if not is_rarity_allowed_for_type(item_type, item_rarity):
            raise ValueError(EQUIPMENT_ONLY_RARITY_ERROR)
        return values

    @root_validator
    def _validate_gathering_tool_fields(cls, values):
        item_type = values.get("item_type")
        tool_category = values.get("tool_category")
        bonus_fields = (
            "gather_double_chance_bonus",
            "gather_speed_bonus_pct",
            "gather_stamina_bonus_pct",
        )

        is_tool = item_type == ItemType.gathering_tool or item_type == "gathering_tool"

        if is_tool:
            # tool_category required and must be in enum (Pydantic already validates enum membership)
            if tool_category is None:
                raise ValueError("Категория инструмента обязательна для предмета типа 'gathering_tool'")

            # max_durability >= 1 required
            max_durability = values.get("max_durability")
            if max_durability is None or max_durability < 1:
                raise ValueError("Прочность инструмента сбора должна быть не меньше 1")

            # Each of the 3 bonus fields must be within 0..50 if provided
            for field in bonus_fields:
                val = values.get(field)
                if val is None:
                    continue
                if val < 0 or val > 50:
                    raise ValueError(
                        f"Бонус '{field}' должен быть в диапазоне от 0 до 50"
                    )

            # All equipment-stat modifiers must be null/zero
            for field in GATHERING_TOOL_FORBIDDEN_STAT_FIELDS:
                v = values.get(field)
                if v is not None and v != 0:
                    raise ValueError(
                        "Инструмент сбора не может иметь модификаторы экипировки"
                    )
        else:
            # Non-tool items must NOT set tool_category or any bonus fields
            if tool_category is not None:
                raise ValueError(
                    "Поле 'tool_category' допустимо только для предметов типа 'gathering_tool'"
                )
            for field in bonus_fields:
                v = values.get(field)
                if v is not None and v != 0:
                    raise ValueError(
                        f"Поле '{field}' допустимо только для предметов типа 'gathering_tool'"
                    )

        return values

class Item(ItemBase):
    """
    Схема для возврата предмета из БД,
    добавляет поле id и включает orm_mode.
    """
    id: int
    name: str
    item_type: str
    blueprint_recipe_id: Optional[int] = None
    # Read-only here: set by photo-service on upload, not accepted in ItemCreate
    full_image: Optional[str] = None
    # FEAT-168: empty lists for every item that has no battle payload
    effects: List[ItemEffectOut] = []
    damage_entries: List[ItemDamageOut] = []
    # FEAT-168 #6: which XP the item accelerates (empty for every other item)
    xp_buffs: List[ItemXpBuffOut] = []
    # FEAT-211: stolen-bale marks (FEAT-229: editable through ItemCreate, see there)
    is_stolen: bool = False
    bale_group: Optional[str] = None
    # FEAT-223/225: only the flag — the pages are a lore spoiler and these
    # bodies are public (`GET /items`, `GET /{character_id}/items`).
    has_read_text: bool = False
    # FEAT-277: cached copies in the world (meaningful only with `max_copies`) — «Тираж: X из N»
    copies_alive: int = 0
    # FEAT-280: a recipe item's result (models._recipe_result_column) — the badge on its generic icon
    recipe_result_image: Optional[str] = None
    recipe_result_name: Optional[str] = None

    class Config:
        orm_mode = True


class ItemAdminRead(Item):
    """Item body for the item editor (`items:read` / `items:create` / `items:update`):
    `Item` + the read pages (FEAT-225; FEAT-223 had a single `read_text`)."""
    read_pages: Optional[List[ReadPageOut]] = None
    # FEAT-278: the variants of a «Сундук с выбором» (choice_chest.attach_admin_options)
    choice_options: List[ChoiceOptionOut] = []


class ItemReadPagesUpdate(BaseModel):
    """`PUT /inventory/admin/items/{id}/read-pages` — null / [] / only blank pages clear."""
    read_pages: Optional[List[ReadPageIn]] = None

    @validator("read_pages", pre=True)
    def _check_count(cls, value):
        return check_read_pages_count(value)

    @validator("read_pages")
    def _normalize(cls, value):
        return normalize_read_pages(value)

    class Config:
        extra = "forbid"


class ItemReadPagesResponse(BaseModel):
    item_id: int
    read_pages: Optional[List[ReadPageOut]] = None
    has_read_text: bool = False

# -----------------------------------------------------------------------------
# 3. Схемы для операций с инвентарём
# -----------------------------------------------------------------------------

class ItemRequest(BaseModel):
    """
    Запрос на добавление предмета в инвентарь:
    item_id + нужное количество (quantity).
    """
    item_id: int
    quantity: int

class InventoryRequest(BaseModel):
    """
    Запрос на создание/обновление инвентаря для персонажа:
    character_id + список ItemRequest.
    """
    character_id: int
    items: List[ItemRequest]

class ItemResponse(BaseModel):
    """
    Ответ об одном конкретном предмете в инвентаре:
    какой item_id, сколько quantity, базовые поля.
    """
    item_id: int
    name: str
    max_stack_size: int
    quantity: int
    description: Optional[str] = None
    weight: float = 0.0

    # Модификаторы
    strength_modifier: Optional[int] = None
    agility_modifier: Optional[int] = None
    intelligence_modifier: Optional[int] = None
    endurance_modifier: Optional[int] = None
    health_modifier: Optional[int] = None
    energy_modifier: Optional[int] = None
    mana_modifier: Optional[int] = None
    stamina_modifier: Optional[int] = None
    charisma_modifier: Optional[int] = None
    luck_modifier: Optional[int] = None
    stealth_modifier: Optional[int] = None
    damage_modifier: Optional[int] = None
    dodge_modifier: Optional[int] = None
    res_effects_modifier: Optional[float] = None
    res_physical_modifier: Optional[float] = None
    res_catting_modifier: Optional[float] = None
    res_crushing_modifier: Optional[float] = None
    res_piercing_modifier: Optional[float] = None
    res_magic_modifier: Optional[float] = None
    res_fire_modifier: Optional[float] = None
    res_ice_modifier: Optional[float] = None
    res_watering_modifier: Optional[float] = None
    res_electricity_modifier: Optional[float] = None
    res_wind_modifier: Optional[float] = None
    res_sainting_modifier: Optional[float] = None
    res_damning_modifier: Optional[float] = None
    critical_hit_chance_modifier: Optional[float] = None
    critical_damage_modifier: Optional[float] = None

    health_recovery: Optional[int] = None
    energy_recovery: Optional[int] = None
    mana_recovery: Optional[int] = None
    stamina_recovery: Optional[int] = None

    vul_effects_modifier: Optional[float] = None
    vul_physical_modifier: Optional[float] = None
    vul_catting_modifier: Optional[float] = None
    vul_crushing_modifier: Optional[float] = None
    vul_piercing_modifier: Optional[float] = None
    vul_magic_modifier: Optional[float] = None
    vul_fire_modifier: Optional[float] = None
    vul_ice_modifier: Optional[float] = None
    vul_watering_modifier: Optional[float] = None
    vul_electricity_modifier: Optional[float] = None
    vul_sainting_modifier: Optional[float] = None
    vul_wind_modifier: Optional[float] = None
    vul_damning_modifier: Optional[float] = None
    pvp_damage_bonus: Optional[float] = None  # FEAT-277

class InventoryResponse(BaseModel):
    """
    Ответ при создании/получении инвентаря персонажа:
    ID персонажа + список предметов.
    """
    character_id: int
    items: List[ItemResponse]

# FEAT-218: caller idempotency key of an internal item grant / take.
OPERATION_KEY_MAX_LENGTH = 128
# Bounds of one take request (quest turn-in / delivery — a handful of lines).
TAKE_MAX_LINES = 50
TAKE_MAX_QUANTITY = 1_000_000


class InventoryItem(BaseModel):
    """
    Схема для добавления предметов в инвентарь (при создании?).

    `operation_key` (FEAT-218) is honoured only by the internal route
    `POST /inventory/internal/characters/{cid}/items`: the grant is recorded in
    `item_operation_receipts`, a repeat with the same key adds nothing. The
    admin route ignores it.
    """
    item_id: int
    quantity: int
    operation_key: Optional[constr(min_length=1, max_length=OPERATION_KEY_MAX_LENGTH)] = None
    # FEAT-272: internal route only (the admin route ignores it) — the item is
    # loot from a mob kill or a dungeon: rare+ gear arrives unidentified.
    as_loot: bool = False
    # FEAT-277 (internal route): this grant creates NEW copies — respect `items.max_copies` (409 `copies_exhausted`
    # at the limit). Off for moves that go through the same route (ground pickup, refunds, dungeon distribution).
    check_copies: bool = False
    # FEAT-277 (admin route only): grant past the limit after the admin saw the warning.
    force: bool = False


class InventoryTakeLine(BaseModel):
    item_id: int
    quantity: conint(ge=1, le=TAKE_MAX_QUANTITY)


class InventoryTakeRequest(BaseModel):
    """FEAT-218: all-or-nothing take of items from the bag (quest turn-in, delivery)."""
    operation_key: constr(min_length=1, max_length=OPERATION_KEY_MAX_LENGTH)
    items: conlist(InventoryTakeLine, min_items=1, max_items=TAKE_MAX_LINES)


class InventoryTakenLine(BaseModel):
    item_id: int
    quantity: int


class InventoryTakeResponse(BaseModel):
    taken: List[InventoryTakenLine]
    # True when the operation_key was already used: nothing was taken this time.
    replayed: bool = False


class InventoryTakeShortage(BaseModel):
    item_id: int
    required: int
    held: int

class CharacterInventoryBase(BaseModel):
    """
    Базовая схема для связки 'персонаж - предмет - количество'.
    """
    character_id: int
    item_id: int
    quantity: int

class CharacterInventory(CharacterInventoryBase):
    """
    Схема, которую можем возвращать из эндпоинтов инвентаря.
    Показывает связь + сам объект Item (через orm_mode).
    """
    id: int
    item: Item
    is_identified: bool = True
    enhancement_points_spent: int = 0
    enhancement_bonuses: Optional[str] = None
    socketed_gems: Optional[str] = None
    current_durability: Optional[int] = None

    class Config:
        orm_mode = True

class CharacterInventoryCreate(BaseModel):
    """
    Пример, если нужно одним запросом создать несколько предметов в инвентаре.
    """
    character_id: int
    items: List[InventoryItem]

# -----------------------------------------------------------------------------
# 4. Схемы для слотов экипировки
# -----------------------------------------------------------------------------

class EquipmentSlotBase(BaseModel):
    """
    Базовая схема для слота экипировки:
    указывает персонажа, тип слота и (опционально) предмет, который в слоте.
    """
    id: Optional[int] = None
    character_id: int
    slot_type: str  # Желательно использовать Enum или валидацию
    item_id: Optional[int] = None
    is_enabled: Optional[bool] = None
    enhancement_points_spent: int = 0
    enhancement_bonuses: Optional[str] = None
    socketed_gems: Optional[str] = None
    current_durability: Optional[int] = None
    # FEAT-167: effective damage of the item in this slot (weapon slots only;
    # 0.0 for an empty slot, a non-weapon slot and a broken weapon).
    effective_damage: float = 0.0

class EquipmentSlotCreate(EquipmentSlotBase):
    """
    Схема создания/обновления слота.
    """
    pass

class EquipmentSlot(EquipmentSlotBase):
    """
    Полноценная схема слота с ID и ссылкой на Item (через orm_mode).
    """

    item: Optional[Item]

    class Config:
        orm_mode = True

# -----------------------------------------------------------------------------
# 5. Прочие схемы
# -----------------------------------------------------------------------------

class EquipItemRequest(BaseModel):
    """
    Схема-запрос на экипировку предмета.
    item_id — ID шаблона предмета (обязательный).
    inventory_item_id — ID конкретного экземпляра в инвентаре (опциональный).
    Если inventory_item_id указан, экипируется именно этот экземпляр (с заточкой, камнями и т.д.).
    """
    item_id: int
    inventory_item_id: Optional[int] = None
    # FEAT-178: put a stack of the camp backpack on the belt (`inventory_item_id` is then ignored)
    backpack_item_id: Optional[int] = None
    # Weapons only: which hand. Omitted = the server picks an allowed hand.
    slot_type: Optional[str] = None

    @validator("slot_type")
    def _hand_slot_only(cls, v):
        if v is not None and v not in ("main_weapon", "additional_weapons"):
            raise ValueError("Рука может быть только main_weapon или additional_weapons")
        return v


# -----------------------------------------------------------------------------
# Class / subclass equipment rules
# -----------------------------------------------------------------------------

class EquipmentRuleIn(BaseModel):
    class_id: int
    subclass_key: Optional[constr(regex=r"^[a-z][a-z_]{1,49}$")] = None
    armor_classes: List[ArmorSubclass] = []
    main_hand: List[str] = []
    off_hand: List[str] = []


class EquipmentRuleOut(BaseModel):
    scope_key: str
    class_id: int
    subclass_key: Optional[str] = None
    armor_classes: List[str]
    main_hand: List[str]
    off_hand: List[str]
    updated_at: Optional[datetime] = None


class CharacterEquipmentRules(BaseModel):
    """None in a list = no restriction for that part."""
    restricted: bool
    class_id: Optional[int] = None
    subclass_key: Optional[str] = None
    armor_classes: Optional[List[str]] = None
    main_hand_kinds: Optional[List[str]] = None
    off_hand_kinds: Optional[List[str]] = None
    two_handed_kinds: List[str]


class RevalidateEquipmentResponse(BaseModel):
    character_id: int
    removed_slots: List[str]


# -----------------------------------------------------------------------------
# Consume item (service-to-service, battle usage)
# -----------------------------------------------------------------------------

class ConsumeItemRequest(BaseModel):
    item_id: int
    # The belt slot the item was used from (battle snapshot). Optional so an
    # older caller still works: then the first belt slot holding the item goes.
    slot_type: Optional[str] = None


class ConsumeItemResponse(BaseModel):
    status: str
    # Copies of this item still on the belt after the use.
    remaining_quantity: int


class FastSlot(BaseModel):
    slot_type: str
    item_id: int
    quantity: int
    name : str
    image : str
    # FEAT-168 — additive: battle-service snapshots these into the Redis battle
    # state at battle start. Consumers written before FEAT-168 ignore them.
    health_recovery: int = 0
    mana_recovery: int = 0
    energy_recovery: int = 0
    stamina_recovery: int = 0
    consumable_action: Optional[str] = None
    coating_turns: Optional[int] = None
    coating_bonus_damage: Optional[float] = None
    effects: List[ItemEffectOut] = []
    damage_entries: List[ItemDamageOut] = []


# -----------------------------------------------------------------------------
# 6. Trade schemas
# -----------------------------------------------------------------------------

class TradeStatus(str, Enum):
    pending = "pending"
    negotiating = "negotiating"
    completed = "completed"
    cancelled = "cancelled"
    expired = "expired"


class TradeProposeRequest(BaseModel):
    initiator_character_id: int
    target_character_id: int


class TradeProposeResponse(BaseModel):
    trade_id: int
    initiator_character_id: int
    target_character_id: int
    status: str


class TradeItemEntry(BaseModel):
    item_id: int
    quantity: int


class TradeUpdateItemsRequest(BaseModel):
    character_id: int
    items: List[TradeItemEntry] = []
    gold: int = 0


class TradeConfirmRequest(BaseModel):
    character_id: int


class TradeConfirmResponse(BaseModel):
    trade_id: int
    status: str
    message: Optional[str] = None


class TradeCancelResponse(BaseModel):
    trade_id: int
    status: str


class TradeItemDetail(BaseModel):
    item_id: int
    item_name: str
    item_image: Optional[str] = None
    quantity: int


class TradeSideState(BaseModel):
    character_id: int
    character_name: str
    items: List[TradeItemDetail] = []
    gold: int = 0
    confirmed: bool = False


class TradeStateResponse(BaseModel):
    trade_id: int
    status: str
    initiator: TradeSideState
    target: TradeSideState


class PendingTradeEntry(BaseModel):
    trade_id: int
    initiator_character_id: int
    initiator_name: str
    target_character_id: int
    target_name: str
    status: str
    created_at: str
    direction: str  # "incoming" or "outgoing"


class PendingTradesResponse(BaseModel):
    incoming: List[PendingTradeEntry] = []
    outgoing: List[PendingTradeEntry] = []


# -----------------------------------------------------------------------------
# 7. Profession schemas
# -----------------------------------------------------------------------------

class ProfessionBase(BaseModel):
    name: str
    slug: str
    description: Optional[str] = None
    icon: Optional[str] = None
    sort_order: int = 0


class ProfessionCreate(ProfessionBase):
    pass


class ProfessionUpdate(BaseModel):
    name: Optional[str] = None
    slug: Optional[str] = None
    description: Optional[str] = None
    icon: Optional[str] = None
    sort_order: Optional[int] = None
    is_active: Optional[bool] = None


class ProfessionRankOut(BaseModel):
    id: int
    rank_number: int
    name: str
    description: Optional[str] = None
    required_experience: int
    icon: Optional[str] = None

    class Config:
        orm_mode = True


class ProfessionOut(ProfessionBase):
    id: int
    is_active: bool
    ranks: List[ProfessionRankOut] = []

    class Config:
        orm_mode = True


class CharacterProfessionOut(BaseModel):
    character_id: int
    profession: ProfessionOut
    current_rank: int
    rank_name: str
    experience: int
    chosen_at: str

    class Config:
        orm_mode = True


class ChooseProfessionRequest(BaseModel):
    profession_id: int


class ChangeProfessionRequest(BaseModel):
    profession_id: int


class ProfessionRankCreate(BaseModel):
    rank_number: int
    name: str
    description: Optional[str] = None
    required_experience: int = 0
    icon: Optional[str] = None


class ProfessionRankUpdate(BaseModel):
    rank_number: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    required_experience: Optional[int] = None
    icon: Optional[str] = None


class AdminSetRankRequest(BaseModel):
    rank_number: int


# -----------------------------------------------------------------------------
# 8. Recipe / Crafting schemas
# -----------------------------------------------------------------------------

class RecipeIngredientOut(BaseModel):
    item_id: int
    item_name: str
    item_image: Optional[str] = None
    quantity: int
    available: int = 0

    class Config:
        orm_mode = True


class RecipeResultItemOut(BaseModel):
    id: int
    name: str
    image: Optional[str] = None
    item_type: str
    item_rarity: str

    class Config:
        orm_mode = True


class RecipeOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    profession_id: int
    profession_name: str
    required_rank: int
    result_item: RecipeResultItemOut
    result_quantity: int
    rarity: str
    icon: Optional[str] = None
    xp_reward: Optional[int] = None
    ingredients: List[RecipeIngredientOut] = []
    can_craft: bool = False
    source: str = "learned"  # always "learned" since FEAT-165 (kept for compatibility)

    class Config:
        orm_mode = True


class RecipeIngredientCreate(BaseModel):
    item_id: int
    quantity: int


class RecipeCreate(BaseModel):
    name: str
    description: Optional[str] = None
    profession_id: int
    required_rank: int = 1
    result_item_id: int
    result_quantity: int = 1
    # FEAT-164: deprecated and ignored — recipe rarity is derived from the result item
    rarity: Optional[str] = None
    icon: Optional[str] = None
    auto_learn_rank: Optional[int] = None
    xp_reward: Optional[int] = None
    ingredients: List[RecipeIngredientCreate] = []
    # FEAT-276: price of the auto-created «Рецепт: …» item (item-learned recipes only)
    recipe_item_price: Optional[conint(ge=0)] = None


class RecipeUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    profession_id: Optional[int] = None
    required_rank: Optional[int] = None
    result_item_id: Optional[int] = None
    result_quantity: Optional[int] = None
    rarity: Optional[str] = None  # FEAT-164: deprecated and ignored (derived from the result item)
    icon: Optional[str] = None
    auto_learn_rank: Optional[int] = None
    is_active: Optional[bool] = None
    xp_reward: Optional[int] = None
    ingredients: Optional[List[RecipeIngredientCreate]] = None
    # FEAT-276: sets the recipe item price; null clears it
    recipe_item_price: Optional[conint(ge=0)] = None


class CraftRequest(BaseModel):
    recipe_id: int


class CraftResult(BaseModel):
    success: bool
    crafted_item: dict
    consumed_materials: list
    xp_earned: int = 0
    new_total_xp: int = 0
    rank_up: bool = False
    new_rank_name: Optional[str] = None
    auto_learned_recipes: list = []


class LearnRecipeRequest(BaseModel):
    recipe_id: int


class RecipeAdminOut(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    profession_id: int
    profession_name: str = ""
    required_rank: int
    result_item_id: int
    result_item_name: str = ""
    result_quantity: int
    rarity: str
    icon: Optional[str] = None
    xp_reward: Optional[int] = None
    is_active: bool
    auto_learn_rank: Optional[int] = None
    ingredients: List[RecipeIngredientOut] = []
    recipe_item_id: Optional[int] = None
    recipe_item_name: Optional[str] = None
    recipe_item_price: Optional[int] = None

    class Config:
        orm_mode = True


class RecipeListResponse(BaseModel):
    items: List[RecipeAdminOut] = []
    total: int
    page: int
    per_page: int


# -----------------------------------------------------------------------------
# 9. Sharpening schemas
# -----------------------------------------------------------------------------

class SharpenRequest(BaseModel):
    inventory_item_id: int  # character_inventory.id or equipment_slots.id
    whetstone_item_id: int  # character_inventory.id of the whetstone
    stat_field: str  # which stat to sharpen, e.g. "strength_modifier", "res_fire_modifier"
    source: str = "inventory"  # "inventory" or "equipment"


class SharpenResult(BaseModel):
    success: bool
    item_name: str
    stat_field: str
    stat_display_name: str
    old_value: float
    new_value: float
    points_spent: int
    points_remaining: int
    point_cost: int
    whetstone_consumed: bool


class SharpenStatInfo(BaseModel):
    field: str
    name: str
    base_value: float
    sharpened_count: int
    max: int
    is_existing: bool
    point_cost: int
    can_sharpen: bool


class SharpenWhetstoneInfo(BaseModel):
    inventory_item_id: int
    name: str
    quantity: int
    success_chance: int
    whetstone_group: str


class SharpenInfoResponse(BaseModel):
    item_name: str
    item_type: str
    points_spent: int
    points_remaining: int
    sharpen_group: str
    stats: List[SharpenStatInfo] = []
    whetstones: List[SharpenWhetstoneInfo] = []


# -----------------------------------------------------------------------------
# 12. Gem socket schemas
# -----------------------------------------------------------------------------

class GemSlotInfo(BaseModel):
    slot_index: int
    gem_item_id: Optional[int] = None
    gem_name: Optional[str] = None
    gem_image: Optional[str] = None
    gem_modifiers: dict = {}


class AvailableGemInfo(BaseModel):
    inventory_item_id: int
    item_id: int
    name: str
    image: Optional[str] = None
    quantity: int
    modifiers: dict = {}


class SocketInfoResponse(BaseModel):
    item_name: str
    item_type: str
    socket_count: int
    insertable_type: str  # "gem" (jewelry) or "rune"
    can_insert: bool  # anyone may insert; False for legacy belts
    can_extract: bool  # jeweler -> gems, enchanter -> runes
    extract_preservation_chance: Optional[int] = None
    slots: List[GemSlotInfo] = []
    available_gems: List[AvailableGemInfo] = []


class InsertGemRequest(BaseModel):
    item_row_id: int
    source: str = "inventory"
    slot_index: int
    gem_inventory_id: int


class InsertGemResult(BaseModel):
    success: bool
    item_name: str
    gem_name: str
    slot_index: int


class ExtractGemRequest(BaseModel):
    item_row_id: int
    source: str = "inventory"
    slot_index: int


class ExtractGemResult(BaseModel):
    success: bool
    item_name: str
    gem_name: str
    gem_preserved: bool
    preservation_chance: int
    slot_index: int


# -----------------------------------------------------------------------------
# 13. Refining schemas (FEAT-165)
# -----------------------------------------------------------------------------

class RefiningRuleOut(BaseModel):
    profession_id: int
    profession_slug: str
    profession_name: str
    source_subcategory: str
    result_subcategory: str


class ConversionItemOut(BaseModel):
    id: int
    name: str
    image: Optional[str] = None
    item_rarity: str


class ItemConversionIn(BaseModel):
    profession_id: int
    source_quantity: int
    result_item_id: int
    result_quantity: int

    @validator("profession_id", "result_item_id")
    def _positive_id(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Идентификатор должен быть положительным")
        return v

    @validator("source_quantity", "result_quantity")
    def _quantity_in_bounds(cls, v: int) -> int:
        if not CONVERSION_QTY_MIN <= v <= CONVERSION_QTY_MAX:
            raise ValueError(
                f"Количество должно быть от {CONVERSION_QTY_MIN} до {CONVERSION_QTY_MAX}"
            )
        return v


class ItemConversionsPayload(BaseModel):
    conversions: List[ItemConversionIn] = []


class ItemConversionOut(BaseModel):
    id: int
    profession_id: int
    profession_name: str
    source_quantity: int
    result_item: ConversionItemOut
    result_quantity: int


class ItemConversionsResponse(BaseModel):
    source_item_id: int
    conversions: List[ItemConversionOut] = []


class RefineSourceOut(BaseModel):
    source_item_id: int
    name: str
    image: Optional[str] = None
    item_rarity: str
    owned_quantity: int
    source_quantity: int
    max_batches: int
    result_item: ConversionItemOut
    result_quantity: int
    xp_per_batch: int


class RefineInfoResponse(BaseModel):
    can_refine: bool
    profession_slug: Optional[str] = None
    source_subcategory: Optional[str] = None
    result_subcategory: Optional[str] = None
    double_chance_pct: Optional[int] = None
    sources: List[RefineSourceOut] = []


class RefineRequest(BaseModel):
    source_item_id: int
    quantity: int

    @validator("source_item_id")
    def _positive_source(cls, v: int) -> int:
        if v <= 0:
            raise ValueError("Идентификатор предмета должен быть положительным")
        return v

    @validator("quantity")
    def _quantity_in_bounds(cls, v: int) -> int:
        if not 1 <= v <= REFINE_MAX_QUANTITY:
            raise ValueError(f"Количество должно быть от 1 до {REFINE_MAX_QUANTITY}")
        return v


class RefineResult(BaseModel):
    success: bool
    source_item_id: int
    consumed_quantity: int
    leftover_quantity: int
    batches: int
    doubled_batches: int
    result_item: ConversionItemOut
    result_quantity: int
    xp_earned: int
    new_total_xp: int
    rank_up: bool
    new_rank_name: Optional[str] = None
    auto_learned_recipes: List[dict] = []


# -----------------------------------------------------------------------------
# 14. Identification schemas
# -----------------------------------------------------------------------------

class IdentifyRequest(BaseModel):
    inventory_item_id: int


class IdentifyResult(BaseModel):
    success: bool
    item_name: str
    scroll_used: str
    item_rarity: str


# -----------------------------------------------------------------------------
# 15. Buff schemas
# -----------------------------------------------------------------------------

class ActiveBuffOut(BaseModel):
    id: int
    character_id: int
    buff_type: str
    value: float
    expires_at: str
    source_item_name: Optional[str] = None
    remaining_seconds: int

    class Config:
        orm_mode = True


class ActiveBuffsResponse(BaseModel):
    buffs: List[ActiveBuffOut] = []


class UseBuffItemRequest(BaseModel):
    inventory_item_id: int
    # FEAT-178: `inventory_item_id` is a stack of the camp backpack, not of the bag
    from_backpack: bool = False


class EatFoodRequest(BaseModel):
    """FEAT-164: eat one food item from the inventory."""
    inventory_item_id: int
    # FEAT-178: `inventory_item_id` is a stack of the camp backpack, not of the bag
    from_backpack: bool = False


# ---------- FEAT-178: camp backpack ----------

class BackpackPackRequest(BaseModel):
    inventory_item_id: int
    quantity: int = 1

    @validator("quantity")
    def _positive(cls, v):
        if v < 1:
            raise ValueError("Количество — от 1")
        return v


class BackpackUnpackRequest(BaseModel):
    backpack_item_id: int
    quantity: int = 1

    @validator("quantity")
    def _positive(cls, v):
        if v < 1:
            raise ValueError("Количество — от 1")
        return v


class BackpackUseRequest(BaseModel):
    """Use one item of a packed stack (out of battle)."""
    backpack_item_id: int


class BackpackAddRequest(BaseModel):
    """Internal: put found consumables straight into a member's backpack (dungeon-service)."""
    item_id: int
    quantity: int = 1

    @validator("quantity")
    def _positive(cls, v):
        if v < 1:
            raise ValueError("Количество — от 1")
        return v


class BackpackEntry(BaseModel):
    id: int
    item_id: int
    quantity: int
    name: str
    description: Optional[str] = None
    image_url: Optional[str] = None
    rarity: Optional[str] = None
    max_stack_size: int = 1
    is_food: bool = False
    is_drink: bool = False
    health_recovery: int = 0
    mana_recovery: int = 0
    energy_recovery: int = 0
    stamina_recovery: int = 0


class WornBackpack(BaseModel):
    item_id: int
    name: str
    image_url: Optional[str] = None
    rarity: Optional[str] = None


class BeltSlot(BaseModel):
    """An enabled fast slot, empty or not (the dungeon inventory draws the whole belt)."""
    slot_type: str
    item_id: Optional[int] = None
    name: Optional[str] = None
    image_url: Optional[str] = None


class BackpackResponse(BaseModel):
    backpack: Optional[WornBackpack] = None
    capacity: int = 0
    items: List[BackpackEntry] = []
    belt: List[BeltSlot] = []
    # In a dungeon run the bag is closed and packing is off.
    in_dungeon: bool = False


class SatietyInfo(BaseModel):
    """Mirror of character-attributes-service SatietyInfo (FEAT-164)."""
    kind: str = "food"  # FEAT-272: 'food' | 'drink'
    item_id: Optional[int] = None
    source_item_name: Optional[str] = None
    rarity: str
    regen_bonus_percent: int
    modifiers: Dict[str, float] = {}
    started_at: datetime
    expires_at: datetime
    remaining_seconds: int


class EatFoodResponse(BaseModel):
    success: bool
    message: str
    satiety: SatietyInfo
    # FEAT-180 stage 6a: how long this satiety lasts (24 h, more with a house kitchen)
    satiety_hours: int = 24
    # FEAT-274: the real instant change per resource ('health' → -25 for harmful food)
    recovery_applied: Dict[str, int] = {}


class XpMultiplierResponse(BaseModel):
    """FEAT-168 §3.3.4 — внутренний ответ для character-service."""
    character_id: int
    buff_type: str
    multiplier: float


class XpMultipliersResponse(BaseModel):
    """FEAT-168 #6 — батч-вариант: множители сразу по нескольким источникам."""
    character_id: int
    multipliers: Dict[str, float] = {}


class AppliedBuffOut(BaseModel):
    """FEAT-168 #6: один применённый бафф опыта."""
    buff_type: str
    value: float
    duration_minutes: int


class UseBuffItemResult(BaseModel):
    success: bool
    # Первый (или единственный) применённый бафф — поля оставлены ради
    # обратной совместимости с клиентами, написанными до FEAT-168 #6.
    buff_type: str
    value: float
    duration_minutes: int
    source_item_name: str
    message: str
    # Полный список — предмет может ускорять несколько видов опыта сразу.
    buffs: List[AppliedBuffOut] = []


# -----------------------------------------------------------------------------
# 16. Durability / Repair schemas
# -----------------------------------------------------------------------------

class RepairItemRequest(BaseModel):
    inventory_item_id: int  # CharacterInventory.id or EquipmentSlot.id
    repair_kit_item_id: int  # item_id of repair kit (must be in inventory)
    source: str  # "inventory" or "equipment"


class RepairItemResponse(BaseModel):
    success: bool
    new_durability: int
    max_durability: int
    repair_kit_consumed: bool


class UpdateDurabilityEntry(BaseModel):
    slot_type: str
    new_durability: int


class UpdateDurabilityRequest(BaseModel):
    character_id: int
    entries: List[UpdateDurabilityEntry]


class UpdateDurabilityResponse(BaseModel):
    status: str
    updated: int
    mods_removed_for: List[str] = []


class SocketedItemDetail(BaseModel):
    slot_index: int
    item_id: Optional[int] = None
    name: Optional[str] = None
    image: Optional[str] = None
    item_type: Optional[str] = None
    modifiers: dict = {}

    class Config:
        orm_mode = True

class ItemDetailResponse(BaseModel):
    """Full item card data."""
    item: Item
    current_durability: Optional[int] = None
    max_durability: int = 0
    enhancement_points_spent: int = 0
    enhancement_bonuses: Optional[dict] = None
    socketed_gems: Optional[list] = None
    socketed_items: List[SocketedItemDetail] = []
    is_identified: bool = True
    source: str


# -----------------------------------------------------------------------------
# 17. Auction schemas
# -----------------------------------------------------------------------------

class AuctionListingStatus(str, Enum):
    active = "active"
    sold = "sold"
    expired = "expired"
    cancelled = "cancelled"


class AuctionStorageSource(str, Enum):
    purchase = "purchase"
    expired = "expired"
    cancelled = "cancelled"
    sale_proceeds = "sale_proceeds"
    deposit = "deposit"


# --- Request schemas ---

# Auction price columns are INT; anything above is rejected up front (422) instead of failing in the ledger
AUCTION_MAX_PRICE = 2_147_483_647


def _check_auction_price(v):
    if v is not None and v > AUCTION_MAX_PRICE:
        raise ValueError("Слишком большая сумма")
    return v


class AuctionCreateListingRequest(BaseModel):
    character_id: int
    storage_id: int           # auction_storage.id — item from auction storage
    start_price: int          # minimum bid (> 0)
    buyout_price: Optional[int] = None  # optional instant buy price (> start_price)

    _price_cap = validator("start_price", "buyout_price", allow_reuse=True)(_check_auction_price)


class AuctionBidRequest(BaseModel):
    character_id: int
    amount: int               # bid amount (> current_bid)

    _amount_cap = validator("amount", allow_reuse=True)(_check_auction_price)


class AuctionBuyoutRequest(BaseModel):
    character_id: int


class AuctionCancelRequest(BaseModel):
    character_id: int


class AuctionClaimRequest(BaseModel):
    character_id: int
    storage_ids: List[int]    # auction_storage.id(s) to claim


# --- Response schemas ---

class AuctionItemInfo(BaseModel):
    id: int
    name: str
    image: Optional[str] = None
    full_image: Optional[str] = None
    item_type: str
    item_rarity: str
    item_level: int
    weapon_subclass: Optional[str] = None
    armor_subclass: Optional[str] = None
    # FEAT-273: a weapon's damage type («Тип урона» on the lot card)
    primary_damage_type: Optional[str] = None
    # FEAT-280: icon / name of the item a recipe item teaches to make (NULL for other items)
    recipe_result_image: Optional[str] = None
    recipe_result_name: Optional[str] = None

    class Config:
        orm_mode = True


class AuctionListingResponse(BaseModel):
    id: int
    seller_character_id: int
    seller_name: str
    item: AuctionItemInfo
    quantity: int
    enhancement_data: Optional[dict] = None
    start_price: int
    buyout_price: Optional[int] = None
    current_bid: int
    current_bidder_id: Optional[int] = None
    current_bidder_name: Optional[str] = None
    status: str
    created_at: str
    expires_at: str
    time_remaining_seconds: int
    bid_count: int


class AuctionListingsPageResponse(BaseModel):
    listings: List[AuctionListingResponse]
    total: int
    page: int
    per_page: int


class AuctionBidResponse(BaseModel):
    listing_id: int
    bid_id: int
    amount: int
    new_gold_balance: int
    message: str


class AuctionBuyoutResponse(BaseModel):
    listing_id: int
    amount: int
    new_gold_balance: int
    message: str


class AuctionCreateListingResponse(BaseModel):
    listing_id: int
    item_name: str
    quantity: int
    start_price: int
    buyout_price: Optional[int] = None
    expires_at: str
    active_listing_count: int
    message: str


class AuctionCancelResponse(BaseModel):
    listing_id: int
    message: str


class AuctionStorageItemResponse(BaseModel):
    id: int
    item: Optional[AuctionItemInfo] = None
    quantity: int
    enhancement_data: Optional[dict] = None
    gold_amount: int
    source: str
    created_at: str


class AuctionStorageResponse(BaseModel):
    items: List[AuctionStorageItemResponse]
    total_gold: int


class AuctionClaimResponse(BaseModel):
    claimed_items: int
    claimed_gold: int
    new_gold_balance: int
    message: str


class AuctionMyListingsResponse(BaseModel):
    active: List[AuctionListingResponse]
    completed: List[AuctionListingResponse]


# --- Deposit schemas ---

class AuctionDepositRequest(BaseModel):
    character_id: int
    inventory_item_id: int    # character_inventory.id
    quantity: int = 1


class AuctionDepositResponse(BaseModel):
    storage_id: int
    item_name: str
    quantity: int
    message: str


# -----------------------------------------------------------------------------
# 19. Gathering schemas
# -----------------------------------------------------------------------------


class GatheringRankBonuses(BaseModel):
    double_chance_bonus: float
    speed_bonus_pct: float
    stamina_bonus_pct: float


class GatheringNextRank(BaseModel):
    rank_number: int
    required_experience: int
    double_chance_bonus: float
    speed_bonus_pct: float
    stamina_bonus_pct: float


class GatheringSkillOut(BaseModel):
    skill_id: int
    slug: str
    name: str
    category: str
    current_rank: int
    experience: int
    experience_total: int
    is_max_rank: bool
    current_rank_bonuses: GatheringRankBonuses
    next_rank: Optional[GatheringNextRank] = None
    next_rank_bonuses: Optional[GatheringRankBonuses] = None
    experience_to_next: Optional[int] = None


class CharacterGatheringSkillsResponse(BaseModel):
    character_id: int
    skills: List[GatheringSkillOut] = []


class FreeSlotsCheckResponse(BaseModel):
    free_slot_count: int
    is_full: bool


GATHERING_SKILL_SLUGS = frozenset({"mining", "herbalism", "woodcutting", "foraging"})


class GatheringAwardRequest(BaseModel):
    """Тело запроса internal-эндпоинта /gathering/award.

    Все количества — неотрицательные. Если `tool_inventory_item_id` не задан,
    `tool_durability_to_consume` обязан быть 0; при наличии инструмента —
    > 0.
    """

    skill_slug: str
    result_item_id: int
    result_quantity: int
    xp_to_add: int
    tool_inventory_item_id: Optional[int] = None
    tool_durability_to_consume: int = 0

    @validator("skill_slug")
    def _slug_in_set(cls, v: str) -> str:
        if v not in GATHERING_SKILL_SLUGS:
            raise ValueError("Неизвестный навык добычи")
        return v

    @validator("result_quantity")
    def _quantity_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("result_quantity должен быть >= 0")
        return v

    @validator("xp_to_add")
    def _xp_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("xp_to_add должен быть >= 0")
        return v

    @validator("tool_durability_to_consume")
    def _dur_non_negative(cls, v: int) -> int:
        if v < 0:
            raise ValueError("tool_durability_to_consume должен быть >= 0")
        return v

    @root_validator
    def _tool_durability_consistency(cls, values: dict) -> dict:
        tool_id = values.get("tool_inventory_item_id")
        consume = values.get("tool_durability_to_consume", 0)
        if tool_id is None and consume != 0:
            raise ValueError(
                "tool_durability_to_consume должен быть 0, если инструмент не указан"
            )
        if tool_id is not None and consume <= 0:
            raise ValueError(
                "tool_durability_to_consume должен быть > 0, если указан инструмент"
            )
        return values


class GatheringAwardResponse(BaseModel):
    """Ответ internal-эндпоинта /gathering/award.

    `tool_durability_remaining` равен None, если инструмент не использовался.
    `new_rank_bonuses` присутствует только если в этом вызове произошёл rank-up.
    """

    items_added: bool
    actual_quantity_added: int
    inventory_full: bool
    tool_durability_remaining: Optional[int] = None
    tool_broke: bool
    xp_awarded: int
    current_rank: int
    current_experience: int
    rank_up: bool
    new_rank_bonuses: Optional[GatheringRankBonuses] = None


# -----------------------------------------------------------------------------
# 18. NPC Equipment schemas
# -----------------------------------------------------------------------------

class AdminNpcEquipRequest(BaseModel):
    """Запрос на экипировку предмета NPC (admin-only)."""
    slot_type: str
    item_id: int


# -----------------------------------------------------------------------------
# Bulk item resolve (FEAT-154) — compact card used by the character wizard
# -----------------------------------------------------------------------------

class ItemBulkResponse(BaseModel):
    """
    Компактная карточка предмета для массового резолва по списку id.
    Поля переименованы под контракт фронтенда (§3.1 FEAT-154).
    """
    id: int
    name: str
    description: Optional[str] = None
    image_url: Optional[str] = None
    rarity: Optional[str] = None
    type: Optional[str] = None

    class Config:
        orm_mode = True


# ---------------------------------------------------------------------------
# FEAT-171 §3.3 D6 — THE canonical public item card
# ---------------------------------------------------------------------------
# `ItemBulkResponse` already was exactly the shape the user asked for (Q2:
# название, описание, картинка, редкость — no numbers), so it is promoted to
# the single public document of an item instead of growing a second parallel
# model. Every public path builds it through `public_item_card()` below — a
# second hand-written field list anywhere is a review FAIL (D5).
PublicItemCard = ItemBulkResponse


def public_item_card(row) -> PublicItemCard:
    """Project an `Items` row onto the public card. The ONLY such projection."""
    return PublicItemCard(
        id=row.id,
        name=row.name,
        description=row.description,
        image_url=row.image,
        rarity=row.item_rarity,
        type=row.item_type,
    )


class PublicEquipmentSlot(BaseModel):
    """Публичный слот экипировки (FEAT-171 §3.4 I2p).

    Видно, ЧТО надето, и только это: тип слота и публичная карточка предмета.
    Ни `effective_damage`, ни `enhancement_*`, ни `socketed_gems`, ни
    `current_durability`, ни `is_enabled`, ни `item_id`, ни `character_id`.
    Ряды пояса (`fast_slot_*`) сюда не попадают — они отсекаются на уровне
    запроса в `crud.get_public_equipment_slots` (FEAT-169 не регрессируем).
    """
    slot_type: str
    item: Optional[PublicItemCard] = None

    class Config:
        orm_mode = True


# FEAT-195: sum of what every equipped item gives its wearer (gear-aware rebuild
# of derived stats in character-attributes-service).
MAX_EQUIPMENT_MODIFIERS_BATCH = 500


class EquipmentModifiersRequest(BaseModel):
    character_ids: List[StrictInt]

    @validator("character_ids")
    def _check_character_ids(cls, value):
        if not value:
            raise ValueError("Список персонажей не должен быть пустым")
        if len(value) > MAX_EQUIPMENT_MODIFIERS_BATCH:
            raise ValueError(
                f"Не больше {MAX_EQUIPMENT_MODIFIERS_BATCH} персонажей за запрос"
            )
        if any(cid <= 0 for cid in value):
            raise ValueError("Идентификаторы персонажей должны быть положительными")
        return list(dict.fromkeys(value))  # duplicates ignored, order kept


class EquipmentModifiersResponse(BaseModel):
    # {"<character_id>": {"strength": 15, "res_fire": 4.0}} — empty dict = nothing worn
    modifiers: Dict[str, Dict[str, float]]


# FEAT-210: admin items list (slim rows) and the «Готов» mark toggle.
class ItemAdminListRow(BaseModel):
    id: int
    name: str
    image: Optional[str] = None
    item_type: str
    item_rarity: Optional[str] = None
    item_level: int = 0
    armor_subclass: Optional[str] = None
    weapon_subclass: Optional[str] = None
    resource_subcategory: Optional[str] = None
    admin_ready: bool = False
    admin_ready_at: Optional[datetime] = None
    admin_ready_by: Optional[str] = None
    # FEAT-229: stolen goods marks (list filter / badge)
    is_stolen: bool = False
    bale_group: Optional[str] = None

    class Config:
        orm_mode = True


class ItemReadyUpdate(BaseModel):
    ready: bool

    class Config:
        extra = "forbid"


class ItemReadyResponse(BaseModel):
    id: int
    admin_ready: bool
    admin_ready_at: Optional[datetime] = None
    admin_ready_by: Optional[str] = None

    class Config:
        orm_mode = True


# -----------------------------------------------------------------------------
# FEAT-277: limited copies («Тираж»)
# -----------------------------------------------------------------------------

class ItemCopiesOut(BaseModel):
    """`GET /inventory/admin/items/{id}/copies`, rows of the recount — `copies_in_world` is counted live."""
    item_id: int
    max_copies: Optional[int] = None
    copies_in_world: int
    copies_alive: int


class ItemCopiesRecountRequest(BaseModel):
    """`POST /inventory/admin/items/recount-copies` — one item, or every limited item when omitted."""
    item_id: Optional[int] = None


class ClaimCopiesRequest(BaseModel):
    quantity: conint(ge=1, le=10000) = 1


class ClaimCopiesResponse(BaseModel):
    """`limited: false` — the item has no limit (no hold was written)."""
    item_id: int
    limited: bool
    copies_alive: Optional[int] = None


# -----------------------------------------------------------------------------
# FEAT-278: «Сундук с выбором»
# -----------------------------------------------------------------------------

class ChoiceChestOption(BaseModel):
    """A variant as the player sees it: the full item card + whether the character's class/subclass can wear it
    (`fits_class: false` — still allowed, e.g. to sell it; the level never restricts the choice)."""
    item_id: int
    quantity: int
    fits_class: bool = True
    item: Item


class ChoiceChestView(BaseModel):
    """`GET /inventory/{character_id}/choice-chest/{inventory_item_id}`."""
    inventory_item_id: int
    chest: Item
    options: List[ChoiceChestOption] = []


class ChoiceChestOpenRequest(BaseModel):
    """`POST /inventory/{character_id}/choice-chest/{inventory_item_id}/open` — the picked variant's item id."""
    item_id: int


class ChoiceChestOpenResponse(BaseModel):
    success: bool = True
    message: str
    chest_item_id: int
    item_id: int
    item_name: str
    quantity: int
    fits_class: bool = True
