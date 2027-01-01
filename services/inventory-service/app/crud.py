from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime, timedelta
import json
import logging
import math
import random

from sqlalchemy.orm import Session, joinedload
from sqlalchemy import text, and_, or_, func
from sqlalchemy.exc import IntegrityError
import activity_lock
import account_links  # FEAT-239
import copies  # FEAT-277
import econ_ledger
import house_workshop
import models
import schemas
from econ_ledger import AccountRef, DuplicateOperation, EconomyError, InsufficientFunds, Leg, format_currency
from rabbitmq_publisher import publish_auction_notification

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# XP reward defaults by recipe rarity
# ---------------------------------------------------------------------------

NPC_EQUIPMENT_SLOTS = [
    'head', 'body', 'cloak', 'belt', 'ring', 'necklace', 'bracelet',
    'main_weapon', 'additional_weapons',
]

# FEAT-167: weapon damage is NOT folded into character_attributes.damage.
# It is accounted per hand (see compute_item_damage / effective_damage).
WEAPON_SLOTS = ('main_weapon', 'additional_weapons')


RARITY_XP_MAP = {
    "common": 10,
    "rare": 25,
    "epic": 50,
    "legendary": 100,
    "mythical": 200,
    "divine": 500,
    "demonic": 500,
}


# ---------------------------------------------------------------------------
# Sharpening constants
# ---------------------------------------------------------------------------

MAX_ENHANCEMENT_POINTS = 15
MAX_STAT_SHARPEN = 5
WHETSTONE_CHANCE = {1: 0.25, 2: 0.50, 3: 0.75}

# FEAT-165: a stone fits one group of gear (items.whetstone_group)
SHARPEN_GROUP_TYPES = {
    "weapon_armor": frozenset({"weapon", "body", "head"}),        # blacksmith stones
    "cloak_belt": frozenset({"cloak", "belt"}),                   # enchanter stones
    "jewelry": frozenset({"ring", "necklace", "bracelet"}),       # jeweler stones
}
SHARPENABLE_TYPES = frozenset().union(*SHARPEN_GROUP_TYPES.values())


def sharpen_group_for_type(item_type) -> Optional[str]:
    """Stone group that fits this item type, or None if it cannot be sharpened."""
    item_type = getattr(item_type, "value", item_type)
    for group, types in SHARPEN_GROUP_TYPES.items():
        if item_type in types:
            return group
    return None

# ---------------------------------------------------------------------------
# Gem socket constants
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Durability constants
# ---------------------------------------------------------------------------

DURABILITY_SLOT_TYPES = {'head', 'body', 'cloak', 'main_weapon', 'additional_weapons'}

JEWELRY_TYPES = frozenset({'ring', 'necklace', 'bracelet'})
# FEAT-165: belts have no sockets any more; runes already in belts can still be extracted
RUNE_INSERT_TYPES = frozenset({'head', 'body', 'cloak', 'weapon'})
RUNE_EXTRACT_TYPES = RUNE_INSERT_TYPES | {'belt'}
SOCKETABLE_TYPES = JEWELRY_TYPES | RUNE_INSERT_TYPES
# % chance gem/rune survives extraction, by profession rank (FEAT-276: rank 4 «Грандмастер»).
# Ranks above the table use its top row, see gem_preservation_pct().
GEM_PRESERVATION_CHANCES = {1: 10, 2: 40, 3: 70, 4: 90}


def gem_preservation_pct(rank: int) -> int:
    """Preservation chance at this rank; ranks above the table use its top row."""
    eligible = [r for r in GEM_PRESERVATION_CHANCES if r <= (rank or 0)]
    return GEM_PRESERVATION_CHANCES[max(eligible)] if eligible else GEM_PRESERVATION_CHANCES[1]
# FEAT-165: who may EXTRACT (insertion is open to anyone holding the gem/rune)
SOCKET_EXTRACTOR_BY_INSERTABLE = {'gem': 'jeweler', 'rune': 'enchanter'}


def insertable_type_for_item(item_type) -> Optional[str]:
    """'gem' for jewelry, 'rune' for rune-socket gear (incl. legacy belts), else None."""
    item_type = getattr(item_type, "value", item_type)
    if item_type in JEWELRY_TYPES:
        return 'gem'
    if item_type in RUNE_EXTRACT_TYPES:
        return 'rune'
    return None


# ---------------------------------------------------------------------------
# Refining constants (FEAT-165)
# ---------------------------------------------------------------------------

RAW_SUBCATEGORIES = ("ore", "herb", "wood", "ingredient", "trophy")
PRODUCT_SUBCATEGORIES = ("ingot", "magic_dust", "essence", "reagent", "material")
TOOL_SUBCATEGORIES = ("whetstone", "repair_kit")

RESOURCE_SUBCATEGORY_LABELS = {
    "ore": "Руда", "herb": "Травы", "wood": "Древесина",
    "ingredient": "Ингредиенты", "trophy": "Трофеи",
    "ingot": "Слитки", "magic_dust": "Магическая пыль", "essence": "Эссенции",
    "reagent": "Алхимические реагенты", "material": "Материалы",
    "whetstone": "Камни заточки", "repair_kit": "Ремкомплекты",
}

# profession slug -> (accepted source subcategory, required result subcategory)
REFINING_RULES = {
    "blacksmith": ("ore", "ingot"),
    "jeweler": ("ore", "magic_dust"),
    "alchemist": ("reagent", "essence"),
    "cook": ("ingredient", "reagent"),
    "scholar": ("trophy", "material"),  # «Мистик»
}
# Chance that one refining step gives double result, by profession rank.
# Ranks above the table use the highest listed rank.
REFINE_DOUBLE_CHANCE_BY_RANK = {1: 0.05, 2: 0.10, 3: 0.20, 4: 0.25}  # FEAT-276: 4 = «Грандмастер»
# Profession XP per refining step, by result item rarity
REFINE_XP_BY_RARITY = {"common": 5, "rare": 12, "epic": 25, "legendary": 50}
CONVERSION_QTY_MIN = schemas.CONVERSION_QTY_MIN
CONVERSION_QTY_MAX = schemas.CONVERSION_QTY_MAX
REFINE_MAX_QUANTITY = schemas.REFINE_MAX_QUANTITY
MAX_CONVERSIONS_PER_ITEM = len(REFINING_RULES)
# Subcategories some profession accepts as refining input (not only raw ones: the
# alchemist refines reagents, a cook's product)
REFINING_SOURCE_SUBCATEGORIES = tuple(sorted({src for src, _ in REFINING_RULES.values()}))

MAIN_STAT_FIELDS = [
    'strength_modifier', 'agility_modifier', 'intelligence_modifier', 'endurance_modifier',
    'health_modifier', 'energy_modifier', 'mana_modifier', 'stamina_modifier',
    'charisma_modifier', 'luck_modifier', 'damage_modifier', 'dodge_modifier',
    'stealth_modifier',  # FEAT-201: sharpenable / socketable like the others
]

FLOAT_STAT_FIELDS = [
    'res_physical_modifier', 'res_catting_modifier', 'res_crushing_modifier',
    'res_piercing_modifier', 'res_magic_modifier', 'res_fire_modifier',
    'res_ice_modifier', 'res_watering_modifier', 'res_electricity_modifier',
    'res_wind_modifier', 'res_sainting_modifier', 'res_damning_modifier',
    'res_effects_modifier', 'critical_hit_chance_modifier', 'critical_damage_modifier',
]

ALL_SHARPENABLE_FIELDS = MAIN_STAT_FIELDS + FLOAT_STAT_FIELDS

STAT_DISPLAY_NAMES = {
    'strength_modifier': 'Сила', 'agility_modifier': 'Ловкость',
    'intelligence_modifier': 'Интеллект', 'endurance_modifier': 'Выносливость',
    'health_modifier': 'Здоровье', 'energy_modifier': 'Энергия',
    'mana_modifier': 'Мана', 'stamina_modifier': 'Выносливость (стамина)',
    'charisma_modifier': 'Харизма', 'luck_modifier': 'Удача',
    'stealth_modifier': 'Скрытность',
    'damage_modifier': 'Урон', 'dodge_modifier': 'Уклонение',
    'res_physical_modifier': 'Сопр. физическому', 'res_catting_modifier': 'Сопр. режущему',
    'res_crushing_modifier': 'Сопр. дробящему', 'res_piercing_modifier': 'Сопр. колющему',
    'res_magic_modifier': 'Сопр. магическому', 'res_fire_modifier': 'Сопр. огненному',
    'res_ice_modifier': 'Сопр. ледяному', 'res_watering_modifier': 'Сопр. водяному',
    'res_electricity_modifier': 'Сопр. электрическому', 'res_wind_modifier': 'Сопр. воздушному',
    'res_sainting_modifier': 'Сопр. святому', 'res_damning_modifier': 'Сопр. тёмному',
    'res_effects_modifier': 'Сопр. эффектам',
    'critical_hit_chance_modifier': 'Шанс крита', 'critical_damage_modifier': 'Крит. урон',
}


def get_enhancement_bonuses(row) -> dict:
    """Parse enhancement_bonuses JSON from inventory/equipment row."""
    if row.enhancement_bonuses:
        return json.loads(row.enhancement_bonuses)
    return {}


def set_enhancement_bonuses(row, bonuses: dict):
    """Serialize enhancement_bonuses to JSON on inventory/equipment row."""
    row.enhancement_bonuses = json.dumps(bonuses) if bonuses else None


# ---------------------------------------------------------------------------
# Vulnerability stat fields (for gem modifier extraction)
# ---------------------------------------------------------------------------

VUL_STAT_FIELDS = [
    'vul_effects_modifier', 'vul_physical_modifier', 'vul_catting_modifier',
    'vul_crushing_modifier', 'vul_piercing_modifier', 'vul_magic_modifier',
    'vul_fire_modifier', 'vul_ice_modifier', 'vul_watering_modifier',
    'vul_electricity_modifier', 'vul_sainting_modifier', 'vul_wind_modifier',
    'vul_damning_modifier',
]

RECOVERY_FIELDS = [
    'health_recovery', 'energy_recovery', 'mana_recovery', 'stamina_recovery',
]

ALL_MODIFIER_FIELDS = MAIN_STAT_FIELDS + FLOAT_STAT_FIELDS + VUL_STAT_FIELDS


# ---------------------------------------------------------------------------
# Gem socket helpers
# ---------------------------------------------------------------------------

def get_socketed_gems(row) -> list:
    """Parse socketed_gems JSON from inventory/equipment row. Returns list like [42, None, 15]."""
    if row.socketed_gems:
        return json.loads(row.socketed_gems)
    return []


def set_socketed_gems(row, gems: list):
    """Serialize socketed_gems to JSON on inventory/equipment row."""
    row.socketed_gems = json.dumps(gems) if gems else None


def load_gem_items(db: Session, gem_ids: list) -> list:
    """Load Items objects for non-null gem IDs. Returns list of Items (with duplicates for same gem type)."""
    valid_ids = [gid for gid in gem_ids if gid is not None]
    if not valid_ids:
        return []
    # Load unique gem items
    unique_ids = set(valid_ids)
    gem_map = {g.id: g for g in db.query(models.Items).filter(models.Items.id.in_(unique_ids)).all()}
    # Return one entry per socket (duplicates if same gem type in multiple slots)
    return [gem_map[gid] for gid in valid_ids if gid in gem_map]


def get_gem_modifiers_dict(gem_item: models.Items) -> dict:
    """Extract non-zero modifiers from a gem item as a display dict."""
    mods = {}
    for field in ALL_MODIFIER_FIELDS:
        val = getattr(gem_item, field, 0) or 0
        if val:
            display_name = STAT_DISPLAY_NAMES.get(field, field)
            mods[display_name] = val
    return mods


# Получить инвентарь по ID персонажа
def get_inventory_by_character_id(db: Session, character_id: int):
    return db.query(models.CharacterInventory).filter(models.CharacterInventory.character_id == character_id).first()


# Функция для создания инвентаря персонажа
def create_character_inventory(db: Session, inventory_data: schemas.CharacterInventoryBase):
    """
    Создает запись CharacterInventory и сохраняет ее в базе данных.
    """
    db_inventory = models.CharacterInventory(
        character_id=inventory_data.character_id,
        item_id=inventory_data.item_id,
        quantity=inventory_data.quantity
    )
    db.add(db_inventory)
    db.commit()
    db.refresh(db_inventory)
    return db_inventory


def create_default_equipment_slots(db: Session, character_id: int):
    """
    Создает стандартные слоты экипировки для персонажа.
    Все слоты, кроме fast_slot_X, включены (is_enabled=True).
    Все fast_slot_X по умолчанию отключены (is_enabled=False).
    """
    slot_types = [
        'head', 'body', 'cloak', 'belt', 'ring', 'necklace', 'bracelet',
        'main_weapon', 'additional_weapons',
        'fast_slot_1', 'fast_slot_2', 'fast_slot_3', 'fast_slot_4',
        'fast_slot_5', 'fast_slot_6', 'fast_slot_7', 'fast_slot_8',
        'fast_slot_9', 'fast_slot_10'
    ]

    equipment_slots = []

    for slot_type in slot_types:
        if slot_type.startswith("fast_slot_"):
            # Если это быстрый слот, делаем is_enabled = False
            new_slot = models.EquipmentSlot(
                character_id=character_id,
                slot_type=slot_type,
                item_id=None,
                is_enabled=False
            )
        else:
            # Все остальные слоты включаем
            new_slot = models.EquipmentSlot(
                character_id=character_id,
                slot_type=slot_type,
                item_id=None,
                is_enabled=True
            )

        db.add(new_slot)
        equipment_slots.append(new_slot)

    db.commit()
    return equipment_slots


def create_npc_equipment_slots(db: Session, character_id: int):
    """
    Создаёт 10 слотов экипировки для NPC (без быстрых слотов).
    Если слоты уже существуют — ничего не делает.
    """
    existing = db.query(models.EquipmentSlot).filter(
        models.EquipmentSlot.character_id == character_id
    ).first()
    if existing:
        return

    for slot_type in NPC_EQUIPMENT_SLOTS:
        new_slot = models.EquipmentSlot(
            character_id=character_id,
            slot_type=slot_type,
            item_id=None,
            is_enabled=True,
        )
        db.add(new_slot)
    db.flush()


def admin_equip_npc_item(db: Session, character_id: int, slot_type: str, item_id: int):
    """
    Экипирует предмет из каталога на NPC (admin-only, без инвентаря).
    Возвращает обновлённый слот.
    """
    from fastapi import HTTPException

    # 1) Валидация slot_type
    if slot_type not in NPC_EQUIPMENT_SLOTS:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимый тип слота для NPC: {slot_type}",
        )

    # 2) Проверяем предмет
    db_item = db.query(models.Items).filter(models.Items.id == item_id).first()
    if not db_item:
        raise HTTPException(status_code=404, detail="Предмет не найден")

    # 3) Проверяем совместимость
    if not is_item_compatible_with_slot(db_item.item_type, slot_type):
        raise HTTPException(
            status_code=400,
            detail=f"Предмет типа '{db_item.item_type}' не совместим со слотом '{slot_type}'",
        )

    # 4) Ленивое создание слотов экипировки
    create_npc_equipment_slots(db, character_id)

    # 5) Находим нужный слот
    slot = db.query(models.EquipmentSlot).filter_by(
        character_id=character_id,
        slot_type=slot_type,
    ).first()
    if not slot:
        raise HTTPException(status_code=404, detail="Слот экипировки не найден")

    # 6) Если слот занят — формируем отрицательные модификаторы для старого предмета
    old_mods = {}
    if slot.item_id:
        old_item = db.query(models.Items).filter(models.Items.id == slot.item_id).first()
        if old_item:
            old_mods = build_modifiers_dict(old_item, negative=True, slot_type=slot_type)

    # FEAT-277: a catalogue item on an NPC is a new copy — counted, never refused (admin action)
    if slot.item_id != db_item.id:
        copies.reserve_copies(db, db_item.id, 1, force=True)

    # 7) Обновляем слот
    slot.item_id = db_item.id
    slot.enhancement_points_spent = 0
    slot.enhancement_bonuses = None
    slot.socketed_gems = None
    slot.current_durability = None
    db.add(slot)
    db.flush()

    # 8) Формируем положительные модификаторы для нового предмета
    new_mods = build_modifiers_dict(db_item, negative=False, slot_type=slot_type)

    return slot, old_mods, new_mods


def admin_unequip_npc_item(db: Session, character_id: int, slot_type: str):
    """
    Снимает предмет со слота NPC (admin-only).
    Возвращает обновлённый слот и отрицательные модификаторы.
    """
    from fastapi import HTTPException

    # 1) Валидация slot_type
    if slot_type not in NPC_EQUIPMENT_SLOTS:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимый тип слота для NPC: {slot_type}",
        )

    # 2) Находим слот
    slot = db.query(models.EquipmentSlot).filter_by(
        character_id=character_id,
        slot_type=slot_type,
    ).first()
    if not slot:
        raise HTTPException(status_code=404, detail="Слоты экипировки не найдены для этого персонажа")

    # 3) Проверяем, что слот не пуст
    if not slot.item_id:
        raise HTTPException(status_code=400, detail="Слот уже пуст")

    # 4) Формируем отрицательные модификаторы
    old_item = db.query(models.Items).filter(models.Items.id == slot.item_id).first()
    minus_mods = {}
    if old_item:
        minus_mods = build_modifiers_dict(old_item, negative=True, slot_type=slot_type)

    # 5) Очищаем слот
    slot.item_id = None
    slot.enhancement_points_spent = 0
    slot.enhancement_bonuses = None
    slot.socketed_gems = None
    slot.current_durability = None
    db.add(slot)
    db.flush()

    return slot, minus_mods


def get_inventory_items(db: Session, character_id: int):
    return db.query(models.CharacterInventory).filter(models.CharacterInventory.character_id == character_id).all()

def get_equipment_slots(db: Session, character_id: int):
    return db.query(models.EquipmentSlot).filter(models.EquipmentSlot.character_id == character_id).all()


EQUIPMENT_SLOT_FIELDS = (
    'id', 'character_id', 'slot_type', 'item_id', 'is_enabled',
    'enhancement_points_spent', 'enhancement_bonuses', 'socketed_gems',
    'current_durability',
)


def get_equipment_slots_with_damage(db: Session, character_id: int) -> list:
    """Equipment slots as plain dicts enriched with `effective_damage` (FEAT-167 §3.2.1).

    `effective_damage` is 0.0 for an empty slot, a non-weapon slot and a broken
    weapon; for a weapon it is `compute_item_damage` over the slot's own
    sharpening / gems / durability.
    """
    slots = get_equipment_slots(db, character_id)
    result = []
    for slot in slots:
        data = {field: getattr(slot, field) for field in EQUIPMENT_SLOT_FIELDS}
        data['item'] = slot.item
        effective_damage = 0.0
        if slot.slot_type in WEAPON_SLOTS and slot.item_id and slot.item is not None:
            gem_ids = get_socketed_gems(slot)
            gem_items = load_gem_items(db, gem_ids) if gem_ids else []
            effective_damage = compute_item_damage(
                slot.item,
                enhancement_bonuses=get_enhancement_bonuses(slot),
                gem_items=gem_items,
                current_durability=slot.current_durability,
                max_durability=slot.item.max_durability,
            )
        data['effective_damage'] = effective_damage
        result.append(data)
    return result

# FEAT-171 §3.4 I2p: the belt lives in the same `equipment_slots` table, so the
# public equipment view must never load those rows at all.
FAST_SLOT_LIKE_PATTERN = 'fast_slot_%'


def get_public_equipment_slots(db: Session, character_id: int) -> list:
    """Public view of worn equipment (FEAT-171 §3.4 I2p).

    Returns `[{slot_type, item: PublicItemCard | None}]` — nothing else.

    The belt (`fast_slot_1..10`) is excluded **in the query**, not filtered out
    afterwards: FEAT-169 closed `GET /inventory/characters/{id}/fast_slots` and
    a post-filter here would be one refactor away from reopening it.
    """
    slots = (
        db.query(models.EquipmentSlot)
        .options(joinedload(models.EquipmentSlot.item))
        .filter(
            models.EquipmentSlot.character_id == character_id,
            models.EquipmentSlot.slot_type.notlike(FAST_SLOT_LIKE_PATTERN),
        )
        .all()
    )
    return [
        schemas.PublicEquipmentSlot(
            slot_type=slot.slot_type,
            # D5/D6: the single public projection of an item, never a second field list.
            item=schemas.public_item_card(slot.item) if slot.item is not None else None,
        )
        for slot in slots
    ]


def is_item_compatible_with_slot(item_type: str, slot_type: str) -> bool:
    """
    Проверяет, совместим ли тип предмета с типом слота.
    """
    slot_to_item_mapping = {
        'head': ['head'],
        'body': ['body'],
        'cloak': ['cloak'],
        'belt': ['belt'],
        'ring': ['ring'],
        'necklace': ['necklace'],
        'bracelet': ['bracelet'],
        # Weapons fit either hand; class rules decide which hands are allowed
        'main_weapon': ['weapon'],
        'additional_weapons': ['weapon'],
        'fast_slot_1': ['consumable'],
        'fast_slot_2': ['consumable'],
        'fast_slot_3': ['consumable'],
        'fast_slot_4': ['consumable'],
    }
    return item_type in slot_to_item_mapping.get(slot_type, [])

def find_equipment_slot_for_item(db: Session, character_id: int, item_obj: models.Items):
    fixed = {
        'head': 'head', 'body': 'body', 'cloak': 'cloak', 'belt': 'belt',
        'ring': 'ring', 'necklace': 'necklace', 'bracelet': 'bracelet',
    }
    if item_obj.item_type == 'weapon':
        # Hand choice needs the character's rules; see main._pick_weapon_slot
        return db.query(models.EquipmentSlot).filter_by(
            character_id=character_id, slot_type='main_weapon'
        ).with_for_update().first()
    if item_obj.item_type in fixed:
        return db.query(models.EquipmentSlot).filter_by(
            character_id=character_id,
            slot_type=fixed[item_obj.item_type]
        ).with_for_update().first()

    # для consumable/scroll/misc
    fast_slots = [f"fast_slot_{i}" for i in range(1, 11)]

    # 1) пробуем активные
    slot = (
        db.query(models.EquipmentSlot)
          .filter(
              models.EquipmentSlot.character_id == character_id,
              models.EquipmentSlot.slot_type.in_(fast_slots),
              models.EquipmentSlot.is_enabled == True,
              models.EquipmentSlot.item_id.is_(None),
          )
          .order_by(models.EquipmentSlot.slot_type)
          .with_for_update()
          .first()
    )
    if slot:
        return slot

    # 2) если нет активных — берём _первый_ свободный и включаем его
    slot = (
        db.query(models.EquipmentSlot)
          .filter(
              models.EquipmentSlot.character_id == character_id,
              models.EquipmentSlot.slot_type.in_(fast_slots),
              models.EquipmentSlot.item_id.is_(None),
          )
          .order_by(models.EquipmentSlot.slot_type)
          .with_for_update()
          .first()
    )
    if slot:
        slot.is_enabled = True
        db.add(slot)
        db.flush()
        return slot

    return None


def return_item_to_inventory(db: Session, character_id: int, item_obj: models.Items):
    """
    Возвращаем 1 шт. предмета в инвентарь.
    Если max_stack_size>1, стакаем в существующий слот, иначе создаём новую запись.
    """
    if item_obj.max_stack_size > 1:
        # Ищем подходящий слот в инвентаре
        inv_slot = db.query(models.CharacterInventory).filter(
            models.CharacterInventory.character_id == character_id,
            models.CharacterInventory.item_id == item_obj.id,
            models.CharacterInventory.quantity < item_obj.max_stack_size,
            _identified_filter(),  # FEAT-272: never into an unidentified stack
        ).order_by(models.CharacterInventory.quantity.desc()).first()
        if inv_slot:
            inv_slot.quantity += 1
            db.add(inv_slot)
            db.flush()
            return

    # Если предмет нестекаемый или все стеки заполнены — создаём новый
    new_inv = models.CharacterInventory(
        character_id=character_id,
        item_id=item_obj.id,
        quantity=1
    )
    db.add(new_inv)
    db.flush()

def compute_item_damage(item_obj: models.Items, enhancement_bonuses: dict = None,
                        gem_items: list = None, current_durability: int = None,
                        max_durability: int = 0) -> float:
    """Effective damage of one concrete item instance (FEAT-167 §3.1.1).

    = items.damage_modifier + 1 x sharpening count on `damage_modifier`
      + sum of socketed gems' damage_modifier
    = 0.0 when the item is broken (max_durability > 0 and current_durability <= 0).

    THE single source of the number: `build_modifiers_dict` takes its "damage"
    value from here, and the `effective_damage` field of
    `GET /inventory/{cid}/equipment` is computed from here too, so the attribute
    path and the displayed/battle value can never drift apart.
    """
    if max_durability > 0 and current_durability is not None and current_durability <= 0:
        return 0.0

    total = float(item_obj.damage_modifier or 0)

    if enhancement_bonuses:
        # damage_modifier is a main stat: +1 per sharpening point
        total += float(enhancement_bonuses.get('damage_modifier', 0) or 0) * 1

    if gem_items:
        for gem in gem_items:
            total += float(getattr(gem, 'damage_modifier', 0) or 0)

    return total


def build_modifiers_dict(item_obj: models.Items, negative: bool = False, enhancement_bonuses: dict = None, gem_items: list = None, current_durability: int = None, max_durability: int = 0, slot_type: str = None) -> dict:
    """
    Формируем словарь модификаторов (ключ -> величина),
    основываясь на полях *_modifier у объекта Items.
    Если negative=True, то все значения умножаем на -1.
    enhancement_bonuses: dict of {stat_field: sharpened_count} — per-stat sharpening counts.
    gem_items: list of Items objects for gems in sockets — their modifiers are added to the total.
    current_durability: current durability of the item instance (None = full).
    max_durability: max durability from item template (0 = no durability system).
    slot_type: the equipment slot this item sits in (None for a bag item / display).
        For weapon slots (`main_weapon`, `additional_weapons`) the "damage" key is
        dropped — weapon damage is accounted per hand via `compute_item_damage`
        and must never enter `character_attributes.damage` (FEAT-167 §3.1.2).
    """

    # If item has durability system and is broken, return empty dict (no modifiers)
    if max_durability > 0 and current_durability is not None and current_durability <= 0:
        return {}

    mods = {}

    if item_obj.strength_modifier:
        mods["strength"] = item_obj.strength_modifier
    if item_obj.agility_modifier:
        mods["agility"] = item_obj.agility_modifier
    if item_obj.intelligence_modifier:
        mods["intelligence"] = item_obj.intelligence_modifier
    if item_obj.endurance_modifier:
        mods["endurance"] = item_obj.endurance_modifier
    if item_obj.health_modifier:
        mods["health"] = item_obj.health_modifier
    if item_obj.energy_modifier:
        mods["energy"] = item_obj.energy_modifier
    if item_obj.mana_modifier:
        mods["mana"] = item_obj.mana_modifier
    if item_obj.stamina_modifier:
        mods["stamina"] = item_obj.stamina_modifier
    if item_obj.charisma_modifier:
        mods["charisma"] = item_obj.charisma_modifier
    if item_obj.luck_modifier:
        mods["luck"] = item_obj.luck_modifier
    if item_obj.stealth_modifier:
        mods["stealth"] = item_obj.stealth_modifier
    if item_obj.damage_modifier:
        mods["damage"] = item_obj.damage_modifier
    if item_obj.dodge_modifier:
        mods["dodge"] = item_obj.dodge_modifier

    # Сопротивления:
    if item_obj.res_effects_modifier:
        mods["res_effects"] = item_obj.res_effects_modifier
    if item_obj.res_physical_modifier:
        mods["res_physical"] = item_obj.res_physical_modifier
    if item_obj.res_catting_modifier:
        mods["res_catting"] = item_obj.res_catting_modifier
    if item_obj.res_crushing_modifier:
        mods["res_crushing"] = item_obj.res_crushing_modifier
    if item_obj.res_piercing_modifier:
        mods["res_piercing"] = item_obj.res_piercing_modifier
    if item_obj.res_magic_modifier:
        mods["res_magic"] = item_obj.res_magic_modifier
    if item_obj.res_fire_modifier:
        mods["res_fire"] = item_obj.res_fire_modifier
    if item_obj.res_ice_modifier:
        mods["res_ice"] = item_obj.res_ice_modifier
    if item_obj.res_watering_modifier:
        mods["res_watering"] = item_obj.res_watering_modifier
    if item_obj.res_electricity_modifier:
        mods["res_electricity"] = item_obj.res_electricity_modifier
    if item_obj.res_wind_modifier:
        mods["res_wind"] = item_obj.res_wind_modifier
    if item_obj.res_sainting_modifier:
        mods["res_sainting"] = item_obj.res_sainting_modifier
    if item_obj.res_damning_modifier:
        mods["res_damning"] = item_obj.res_damning_modifier

    if item_obj.critical_hit_chance_modifier:
        mods["critical_hit_chance"] = item_obj.critical_hit_chance_modifier
    if item_obj.critical_damage_modifier:
        mods["critical_damage"] = item_obj.critical_damage_modifier

    if item_obj.vul_effects_modifier:
        mods["vul_effects"] = item_obj.vul_effects_modifier
    if item_obj.vul_physical_modifier:
        mods["vul_physical"] = item_obj.vul_physical_modifier
    if item_obj.vul_catting_modifier:
        mods["vul_catting"] = item_obj.vul_catting_modifier
    if item_obj.vul_crushing_modifier:
        mods["vul_crushing"] = item_obj.vul_crushing_modifier
    if item_obj.vul_piercing_modifier:
        mods["vul_piercing"] = item_obj.vul_piercing_modifier
    if item_obj.vul_magic_modifier:
        mods["vul_magic"] = item_obj.vul_magic_modifier
    if item_obj.vul_fire_modifier:
        mods["vul_fire"] = item_obj.vul_fire_modifier
    if item_obj.vul_ice_modifier:
        mods["vul_ice"] = item_obj.vul_ice_modifier
    if item_obj.vul_watering_modifier:
        mods["vul_watering"] = item_obj.vul_watering_modifier
    if item_obj.vul_electricity_modifier:
        mods["vul_electricity"] = item_obj.vul_electricity_modifier
    if item_obj.vul_sainting_modifier:
        mods["vul_sainting"] = item_obj.vul_sainting_modifier
    if item_obj.vul_wind_modifier:
        mods["vul_wind"] = item_obj.vul_wind_modifier
    if item_obj.vul_damning_modifier:
        mods["vul_damning"] = item_obj.vul_damning_modifier

    # FEAT-277: «Урон по игрокам», % — a flat key of character_attributes (battle applies it vs players only).
    # Not sharpenable, not from gems: only the item's own value.
    if getattr(item_obj, "pvp_damage_bonus", None):
        mods["pvp_damage_bonus"] = item_obj.pvp_damage_bonus

    # Add enhancement bonuses from sharpening
    # Per-stat increment overrides
    SHARPEN_INCREMENT = {
        'critical_hit_chance_modifier': 0.5,   # +0.5% per point
        'critical_damage_modifier': 1.0,       # +1% per point
    }
    if enhancement_bonuses:
        for field, count in enhancement_bonuses.items():
            key = field.replace('_modifier', '')
            if field in SHARPEN_INCREMENT:
                increment = round(count * SHARPEN_INCREMENT[field], 2)
            elif field in MAIN_STAT_FIELDS:
                increment = count * 1  # +1 per sharpening for main stats
            elif field in FLOAT_STAT_FIELDS:
                increment = round(count * 0.1, 2)  # +0.1 per sharpening for resistances
            else:
                continue
            mods[key] = mods.get(key, 0) + increment

    # Add gem bonuses from socketed gems
    if gem_items:
        for gem in gem_items:
            for field in ALL_MODIFIER_FIELDS:
                val = getattr(gem, field, 0) or 0
                if val:
                    key = field.replace('_modifier', '')
                    mods[key] = mods.get(key, 0) + val

    # FEAT-167: the "damage" key is authoritative only through compute_item_damage.
    # For weapon slots it is dropped entirely (the hand owns that number); for
    # everything else it is re-taken from the single source, so the arithmetic of
    # the attribute path and of `effective_damage` cannot drift.
    if slot_type in WEAPON_SLOTS:
        mods.pop("damage", None)
    else:
        item_damage = compute_item_damage(
            item_obj, enhancement_bonuses=enhancement_bonuses, gem_items=gem_items,
            current_durability=current_durability, max_durability=max_durability,
        )
        if item_damage:
            mods["damage"] = item_damage
        else:
            mods.pop("damage", None)

    if negative:
        mods = {k: -v for k, v in mods.items()}

    # ПРИМЕЧАНИЕ: поля типа health_recovery / mana_recovery - это "расход" (consume)
    # Мы их используем только при "use_item", а не при "apply_modifiers" для экипировки.
    # Соответственно, здесь не добавляем их.
    return mods

def delete_all_inventory_for_character(db: Session, character_id: int) -> dict:
    """
    Bulk delete all equipment_slots and character_inventory rows for a character.
    Returns counts of deleted rows.
    """
    slots_deleted = (
        db.query(models.EquipmentSlot)
        .filter(models.EquipmentSlot.character_id == character_id)
        .delete(synchronize_session="fetch")
    )
    items_deleted = (
        db.query(models.CharacterInventory)
        .filter(models.CharacterInventory.character_id == character_id)
        .delete(synchronize_session="fetch")
    )
    db.commit()
    return {"items_deleted": items_deleted, "slots_deleted": slots_deleted}


# Fast slots come only from gear: a character without a belt (or other item with
# `fast_slot_bonus`) has none. The belt row in `equipment_slots` holds 10 of them.
BASE_FAST_SLOTS = 0
MAX_FAST_SLOTS = 10


def fast_slot_number(slot_type: str) -> int:
    """`fast_slot_7` -> 7 (sorting by the string would put fast_slot_10 second)."""
    return int(slot_type.rsplit("_", 1)[1])


def recalc_fast_slots(db: Session, character_id: int):
    # FEAT-178: in a dungeon run the bag is closed — what falls off a lost belt goes into
    # the camp backpack while it fits (a consumable); anything else still goes to the bag.
    import backpack  # backpack imports crud
    from fastapi import HTTPException
    in_run = backpack.in_dungeon(db, character_id)

    # 1) Смотрим, какие предметы надеты
    eq_slots = db.query(models.EquipmentSlot).filter(
        models.EquipmentSlot.character_id == character_id,
        models.EquipmentSlot.item_id.isnot(None)
    ).all()

    # 2) Суммируем бонусы
    total_bonus = 0
    for s in eq_slots:
        # Находим item_id => item => item.fast_slot_bonus
        item_obj = db.query(models.Items).filter(models.Items.id == s.item_id).first()
        if item_obj and item_obj.fast_slot_bonus:
            total_bonus += item_obj.fast_slot_bonus

    available_fast_slots = BASE_FAST_SLOTS + total_bonus
    available_fast_slots = max(0, min(MAX_FAST_SLOTS, available_fast_slots))

    # 3) Получаем все fast_slot_* (1..10)
    fast_slots = db.query(models.EquipmentSlot).filter(
        models.EquipmentSlot.character_id == character_id,
        models.EquipmentSlot.slot_type.in_([f"fast_slot_{i}" for i in range(1, 11)])
    ).all()
    fast_slots.sort(key=lambda slot: fast_slot_number(slot.slot_type))

    # Сортировка: fast_slot_1, fast_slot_2, ...
    # Активируем первые N, остальные деактивируем
    count_enabled = 0
    for slot in fast_slots:
        count_enabled += 1
        if count_enabled <= available_fast_slots:
            # Включаем
            slot.is_enabled = True
        else:
            # Выключаем
            slot.is_enabled = False
            # если там что-то лежит -> снимаем
            if slot.item_id is not None:
                old_item = db.query(models.Items).filter(models.Items.id == slot.item_id).first()
                packed = False
                if in_run:
                    try:
                        backpack.add(db, character_id, old_item, 1)
                        packed = True
                    except HTTPException:
                        pass  # no backpack, no room, not a consumable: the bag keeps it
                if not packed:
                    # возвращаем в инвентарь
                    return_item_to_inventory(db, character_id, old_item)
                slot.item_id = None
        db.add(slot)

    db.commit()


# ---------------------------------------------------------------------------
# Trade CRUD
# ---------------------------------------------------------------------------

def get_character_location(db: Session, character_id: int) -> Optional[int]:
    """Get character's current_location from shared DB."""
    row = db.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return row[0] if row else None


def get_character_level(db: Session, character_id: int) -> int:
    """Character level from the shared DB (owned by character-service); 1 if unknown."""
    row = db.execute(
        text("SELECT level FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else 1


def get_character_name(db: Session, character_id: int) -> str:
    """Get character name from shared DB."""
    row = db.execute(
        text("SELECT name FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return row[0] if row else "Неизвестный"


def get_character_user_id(db: Session, character_id: int) -> Optional[int]:
    """Get user_id who owns the character."""
    row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return row[0] if row else None


def get_character_gold(db: Session, character_id: int) -> int:
    """Get character currency_balance from shared DB."""
    row = db.execute(
        text("SELECT currency_balance FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return int(row[0]) if row and row[0] is not None else 0


# ---------------------------------------------------------------------------
# FEAT-181: world economy ledger (econ_ledger is a byte-identical copy of
# character-service's; see docs/services/character-service.md «Economy ledger»).
# Every gold change goes through econ_ledger.post_operation in the caller's
# transaction — nothing here writes characters.currency_balance directly.
# ---------------------------------------------------------------------------

ECON_SOURCE_SERVICE = "inventory-service"


def money_text(db: Session, amount: int) -> str:
    """Short currency text for messages, e.g. «150 зол.», with the configured forms."""
    return format_currency(amount, econ_ledger.get_currency_forms(db), short=True)


def currency_genitive(db: Session) -> str:
    """Genitive currency word for «Недостаточно …» style messages."""
    return econ_ledger.get_currency_forms(db).genitive


def not_enough_money_message(db: Session) -> str:
    return f"Недостаточно {currency_genitive(db)}"


def is_character_in_battle(db: Session, character_id: int) -> bool:
    """Check if character is in an active battle via shared DB."""
    row = db.execute(
        text(
            "SELECT 1 FROM battle_participants bp "
            "JOIN battles b ON bp.battle_id = b.id "
            "WHERE bp.character_id = :cid AND b.status IN ('pending', 'in_progress') "
            "AND bp.dropped_out_at IS NULL "
            "LIMIT 1"
        ),
        {"cid": character_id}
    ).fetchone()
    return row is not None


def is_character_gathering(db: Session, character_id: int) -> bool:
    """Check if character has an active (non-overdue) gathering session via shared DB.

    A session whose `complete_at` is already in the past is "finished but not yet finalized" —
    it is treated as NOT active for blocking purposes; the locations-service lazy-finalize
    path will close it on the next read.
    """
    row = db.execute(
        text(
            "SELECT 1 FROM gathering_sessions "
            "WHERE character_id = :cid AND status = 'active' AND complete_at > NOW() "
            "LIMIT 1"
        ),
        {"cid": character_id}
    ).fetchone()
    return row is not None


def get_active_trade_between(
    db: Session, char_a: int, char_b: int
) -> Optional[models.TradeOffer]:
    """Find an existing active (non-terminal) trade between two characters."""
    return db.query(models.TradeOffer).filter(
        models.TradeOffer.status.in_(['pending', 'negotiating']),
        or_(
            and_(
                models.TradeOffer.initiator_character_id == char_a,
                models.TradeOffer.target_character_id == char_b,
            ),
            and_(
                models.TradeOffer.initiator_character_id == char_b,
                models.TradeOffer.target_character_id == char_a,
            ),
        )
    ).first()


def create_trade_offer(
    db: Session, initiator_id: int, target_id: int, location_id: int
) -> models.TradeOffer:
    trade = models.TradeOffer(
        initiator_character_id=initiator_id,
        target_character_id=target_id,
        location_id=location_id,
        status='pending',
    )
    db.add(trade)
    db.commit()
    db.refresh(trade)
    return trade


def get_trade_offer(db: Session, trade_id: int, for_update: bool = False) -> Optional[models.TradeOffer]:
    """Trade offer by id. for_update=True locks the row (SELECT ... FOR UPDATE) and
    refreshes the ORM copy, so concurrent confirms are serialised (FEAT-181)."""
    query = db.query(models.TradeOffer).filter(models.TradeOffer.id == trade_id)
    if for_update:
        query = query.with_for_update().populate_existing()
    return query.first()


def update_trade_items(
    db: Session,
    trade: models.TradeOffer,
    character_id: int,
    items: List[schemas.TradeItemEntry],
    gold: int,
) -> models.TradeOffer:
    """Replace all items for one side and update gold. Resets both confirmed flags."""
    # Remove existing items for this character in this trade
    db.query(models.TradeOfferItem).filter(
        models.TradeOfferItem.trade_offer_id == trade.id,
        models.TradeOfferItem.character_id == character_id,
    ).delete(synchronize_session="fetch")

    # Add new items
    for entry in items:
        item_row = models.TradeOfferItem(
            trade_offer_id=trade.id,
            character_id=character_id,
            item_id=entry.item_id,
            quantity=entry.quantity,
        )
        db.add(item_row)

    # Update gold for the correct side
    if character_id == trade.initiator_character_id:
        trade.initiator_gold = gold
    else:
        trade.target_gold = gold

    # Reset confirmations
    trade.initiator_confirmed = False
    trade.target_confirmed = False

    # Move to negotiating if still pending
    if trade.status == 'pending':
        trade.status = 'negotiating'

    db.commit()
    db.refresh(trade)
    return trade


def confirm_trade(db: Session, trade: models.TradeOffer, character_id: int) -> bool:
    """Set confirmed flag for one side. Returns True if both sides now confirmed."""
    if character_id == trade.initiator_character_id:
        trade.initiator_confirmed = True
    else:
        trade.target_confirmed = True
    db.flush()
    return trade.initiator_confirmed and trade.target_confirmed


def execute_trade(db: Session, trade: models.TradeOffer) -> None:
    """
    Execute trade atomically: transfer items and gold between characters.
    Assumes caller manages the transaction (no commit here, caller commits) and
    has locked the trade row (get_trade_offer(..., for_update=True)).

    FEAT-181: the status is claimed with a conditional UPDATE first, so a trade
    executes at most once even under concurrent confirms; both characters are
    locked before the balance check; the gold moves as ONE ledger operation
    `trade` (initiator -> target, target -> initiator) with conditional debits.
    """
    initiator_id = trade.initiator_character_id
    target_id = trade.target_character_id

    # 0. Status check-and-set: only one confirm may execute the trade.
    claimed = db.execute(
        text(
            "UPDATE trade_offers SET status = 'completed' "
            "WHERE id = :tid AND status IN ('pending', 'negotiating')"
        ),
        {"tid": trade.id},
    )
    if claimed.rowcount == 0:
        raise ValueError("Этот обмен уже завершён или отменён")

    # 1. Lock both characters (ascending id) and verify gold balances
    balances = econ_ledger.lock_characters(db, [initiator_id, target_id])
    if trade.initiator_gold > 0 and balances.get(initiator_id, 0) < trade.initiator_gold:
        raise ValueError(f"У инициатора недостаточно {currency_genitive(db)} для обмена")
    if trade.target_gold > 0 and balances.get(target_id, 0) < trade.target_gold:
        raise ValueError(f"У второго участника недостаточно {currency_genitive(db)} для обмена")

    # 2. Verify items
    trade_items = db.query(models.TradeOfferItem).filter(
        models.TradeOfferItem.trade_offer_id == trade.id
    ).all()

    for ti in trade_items:
        total_qty = db.execute(
            text(
                "SELECT COALESCE(SUM(quantity), 0) FROM character_inventory "
                "WHERE character_id = :cid AND item_id = :iid "
                "AND (is_identified IS NULL OR is_identified = 1)"  # FEAT-272
            ),
            {"cid": ti.character_id, "iid": ti.item_id}
        ).scalar()
        if total_qty < ti.quantity:
            char_name = get_character_name(db, ti.character_id)
            item_obj = db.query(models.Items).get(ti.item_id)
            item_name = item_obj.name if item_obj else f"#{ti.item_id}"
            raise ValueError(
                f"У {char_name} недостаточно предмета \"{item_name}\" "
                f"(нужно {ti.quantity}, есть {total_qty})"
            )

    # 3. Transfer items
    for ti in trade_items:
        # Determine sender and receiver
        if ti.character_id == initiator_id:
            receiver_id = target_id
        else:
            receiver_id = initiator_id

        # Remove from sender
        _remove_items_from_inventory(db, ti.character_id, ti.item_id, ti.quantity)
        # Add to receiver
        _add_items_to_inventory(db, receiver_id, ti.item_id, ti.quantity)

    # 4. Transfer gold: one ledger operation, player <-> player directly
    initiator_ref = AccountRef.character(initiator_id)
    target_ref = AccountRef.character(target_id)
    try:
        econ_ledger.post_operation(
            db,
            op_type="trade",
            legs=[
                Leg(initiator_ref, target_ref, int(trade.initiator_gold or 0)),
                Leg(target_ref, initiator_ref, int(trade.target_gold or 0)),
            ],
            source_service=ECON_SOURCE_SERVICE,
            location_id=trade.location_id,
            metadata={"trade_id": trade.id},
            idempotency_key=f"trade:{trade.id}",
        )
    except InsufficientFunds as exc:
        who = "инициатора" if exc.account == initiator_ref else "второго участника"
        raise ValueError(f"У {who} недостаточно {currency_genitive(db)} для обмена")
    except DuplicateOperation:
        raise ValueError("Этот обмен уже завершён или отменён")

    # 5. Keep the ORM object in line with the claimed status
    trade.status = 'completed'


def _remove_items_from_inventory(
    db: Session, character_id: int, item_id: int, quantity: int
) -> None:
    """Remove quantity of item from character inventory, respecting stacks.

    FEAT-272: identified rows only — a trade moves plain items by item_id, so an
    unidentified piece would arrive identified; it cannot be traded.
    """
    remaining = quantity
    slots = db.query(models.CharacterInventory).filter(
        models.CharacterInventory.character_id == character_id,
        models.CharacterInventory.item_id == item_id,
        _identified_filter(),
    ).order_by(models.CharacterInventory.quantity.asc()).all()

    for slot in slots:
        if remaining <= 0:
            break
        if slot.quantity <= remaining:
            remaining -= slot.quantity
            db.delete(slot)
        else:
            slot.quantity -= remaining
            remaining = 0
    db.flush()


def _add_items_to_inventory(
    db: Session, character_id: int, item_id: int, quantity: int
) -> None:
    """Add quantity of item to character inventory, respecting stacks."""
    item_obj = db.query(models.Items).get(item_id)
    if not item_obj:
        return
    max_stack = item_obj.max_stack_size
    remaining = quantity

    # Fill existing stacks first (FEAT-272: identified ones only); locked and re-read fresh (lost update)
    existing = lock_open_stacks(db, character_id, item_id, max_stack, _identified_filter())

    for slot in existing:
        if remaining <= 0:
            break
        space = max_stack - slot.quantity
        to_add = min(space, remaining)
        slot.quantity += to_add
        remaining -= to_add

    # Create new stacks
    while remaining > 0:
        to_add = min(remaining, max_stack)
        new_slot = models.CharacterInventory(
            character_id=character_id,
            item_id=item_id,
            quantity=to_add,
        )
        db.add(new_slot)
        remaining -= to_add

    db.flush()


def build_trade_state(db: Session, trade: models.TradeOffer) -> dict:
    """Build the full trade state response dict."""
    initiator_name = get_character_name(db, trade.initiator_character_id)
    target_name = get_character_name(db, trade.target_character_id)

    initiator_items = _get_trade_side_items(db, trade.id, trade.initiator_character_id)
    target_items = _get_trade_side_items(db, trade.id, trade.target_character_id)

    return {
        "trade_id": trade.id,
        "status": trade.status,
        "initiator": {
            "character_id": trade.initiator_character_id,
            "character_name": initiator_name,
            "items": initiator_items,
            "gold": trade.initiator_gold,
            "confirmed": trade.initiator_confirmed,
        },
        "target": {
            "character_id": trade.target_character_id,
            "character_name": target_name,
            "items": target_items,
            "gold": trade.target_gold,
            "confirmed": trade.target_confirmed,
        },
    }


def _get_trade_side_items(
    db: Session, trade_offer_id: int, character_id: int
) -> List[dict]:
    """Get item details for one side of a trade."""
    trade_items = db.query(models.TradeOfferItem).filter(
        models.TradeOfferItem.trade_offer_id == trade_offer_id,
        models.TradeOfferItem.character_id == character_id,
    ).all()

    result = []
    for ti in trade_items:
        item_obj = db.query(models.Items).get(ti.item_id)
        result.append({
            "item_id": ti.item_id,
            "item_name": item_obj.name if item_obj else "Неизвестный предмет",
            "item_image": item_obj.image if item_obj else None,
            "quantity": ti.quantity,
        })
    return result


def get_pending_trades_for_character(
    db: Session, character_id: int
) -> List[models.TradeOffer]:
    """Get all active (pending/negotiating) trades involving a character."""
    return db.query(models.TradeOffer).filter(
        models.TradeOffer.status.in_(['pending', 'negotiating']),
        or_(
            models.TradeOffer.initiator_character_id == character_id,
            models.TradeOffer.target_character_id == character_id,
        )
    ).order_by(models.TradeOffer.created_at.desc()).all()


def verify_item_ownership(
    db: Session, character_id: int, items: List[schemas.TradeItemEntry]
) -> Optional[str]:
    """
    Verify character owns all items in sufficient quantity.
    Returns error message string or None if all OK.
    """
    for entry in items:
        total_qty = db.execute(
            text(
                "SELECT COALESCE(SUM(quantity), 0) FROM character_inventory "
                "WHERE character_id = :cid AND item_id = :iid "
                "AND (is_identified IS NULL OR is_identified = 1)"  # FEAT-272
            ),
            {"cid": character_id, "iid": entry.item_id}
        ).scalar()
        if total_qty < entry.quantity:
            item_obj = db.query(models.Items).get(entry.item_id)
            item_name = item_obj.name if item_obj else f"#{entry.item_id}"
            return (
                f"Недостаточно предмета \"{item_name}\" "
                f"(нужно {entry.quantity}, есть {total_qty})"
            )
    return None


# ---------------------------------------------------------------------------
# Profession CRUD
# ---------------------------------------------------------------------------

def get_active_professions(db: Session) -> List[models.Profession]:
    """Get all active professions with their ranks (for public listing)."""
    return (
        db.query(models.Profession)
        .filter(models.Profession.is_active == True)
        .options(joinedload(models.Profession.ranks))
        .order_by(models.Profession.sort_order.asc())
        .all()
    )


def get_all_professions(db: Session) -> List[models.Profession]:
    """Get all professions including inactive (admin view)."""
    return (
        db.query(models.Profession)
        .options(joinedload(models.Profession.ranks))
        .order_by(models.Profession.sort_order.asc())
        .all()
    )


def get_profession_by_id(db: Session, profession_id: int) -> Optional[models.Profession]:
    return (
        db.query(models.Profession)
        .options(joinedload(models.Profession.ranks))
        .filter(models.Profession.id == profession_id)
        .first()
    )


def create_profession(db: Session, data: schemas.ProfessionCreate) -> models.Profession:
    profession = models.Profession(**data.dict())
    db.add(profession)
    db.commit()
    db.refresh(profession)
    return profession


def update_profession(db: Session, profession: models.Profession, data: schemas.ProfessionUpdate) -> models.Profession:
    for field, value in data.dict(exclude_unset=True).items():
        if value is not None:
            setattr(profession, field, value)
    profession.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(profession)
    return profession


def delete_profession(db: Session, profession: models.Profession) -> None:
    db.delete(profession)
    db.commit()


# Profession Ranks

def get_rank_by_id(db: Session, rank_id: int) -> Optional[models.ProfessionRank]:
    return db.query(models.ProfessionRank).filter(models.ProfessionRank.id == rank_id).first()


def create_profession_rank(db: Session, profession_id: int, data: schemas.ProfessionRankCreate) -> models.ProfessionRank:
    rank = models.ProfessionRank(profession_id=profession_id, **data.dict())
    db.add(rank)
    db.commit()
    db.refresh(rank)
    return rank


def update_profession_rank(db: Session, rank: models.ProfessionRank, data: schemas.ProfessionRankUpdate) -> models.ProfessionRank:
    for field, value in data.dict(exclude_unset=True).items():
        if value is not None:
            setattr(rank, field, value)
    db.commit()
    db.refresh(rank)
    return rank


def delete_profession_rank(db: Session, rank: models.ProfessionRank) -> None:
    db.delete(rank)
    db.commit()


# Character Profession

def get_character_profession(db: Session, character_id: int) -> Optional[models.CharacterProfession]:
    return (
        db.query(models.CharacterProfession)
        .options(joinedload(models.CharacterProfession.profession).joinedload(models.Profession.ranks))
        .filter(models.CharacterProfession.character_id == character_id)
        .first()
    )


def sync_auto_learned_recipes(db: Session, cp: models.CharacterProfession) -> List[dict]:
    """Learn every active base recipe the character's profession and rank allow.

    Base recipe = `auto_learn_rank IS NOT NULL AND auto_learn_rank <= current_rank`.
    Idempotent; no commit (the caller commits). Returns the newly learned
    recipes as [{"id", "name"}].
    """
    recipes = (
        db.query(models.Recipe)
        .filter(
            models.Recipe.profession_id == cp.profession_id,
            models.Recipe.auto_learn_rank.isnot(None),
            models.Recipe.auto_learn_rank <= cp.current_rank,
            models.Recipe.is_active == True,
        )
        .order_by(models.Recipe.id.asc())
        .all()
    )
    if not recipes:
        return []

    known_ids = {
        row[0] for row in db.query(models.CharacterRecipe.recipe_id)
        .filter(models.CharacterRecipe.character_id == cp.character_id)
        .all()
    }
    learned = []
    for recipe in recipes:
        if recipe.id in known_ids:
            continue
        db.add(models.CharacterRecipe(
            character_id=cp.character_id,
            recipe_id=recipe.id,
            learned_at=datetime.utcnow(),
        ))
        learned.append({"id": recipe.id, "name": recipe.name})
    if learned:
        db.flush()
    return learned


def sync_auto_learned_recipes_and_commit(db: Session, cp: models.CharacterProfession) -> None:
    """Lazy sync for read endpoints: commit, and survive a concurrent double insert."""
    try:
        sync_auto_learned_recipes(db, cp)
        db.commit()
    except IntegrityError:
        # Another request learned the same recipe at the same time — it is learned either way
        db.rollback()
        logger.info("Auto-learn race for character %s ignored", cp.character_id)


def award_profession_xp(db: Session, cp: models.CharacterProfession, base_xp: int) -> dict:
    """Add profession XP (with the XP buff), rank up as far as the XP allows and
    learn the base recipes of the reached rank. No commit (the caller commits).
    """
    xp_earned = int(base_xp * get_xp_multiplier(db, cp.character_id))
    cp.experience += xp_earned

    rank_up = False
    new_rank_name = None
    ranks = {r.rank_number: r for r in cp.profession.ranks}
    while True:
        next_rank = ranks.get(cp.current_rank + 1)
        if next_rank is None or cp.experience < next_rank.required_experience:
            break
        cp.current_rank = next_rank.rank_number
        rank_up = True
        new_rank_name = next_rank.name

    auto_learned = sync_auto_learned_recipes(db, cp)
    return {
        "xp_earned": xp_earned,
        "new_total_xp": cp.experience,
        "rank_up": rank_up,
        "new_rank_name": new_rank_name,
        "auto_learned_recipes": auto_learned,
    }


def choose_profession(db: Session, character_id: int, profession_id: int) -> Tuple[models.CharacterProfession, List[dict]]:
    """
    Create character_professions row and learn the base recipes of rank 1.
    Returns (character_profession, auto_learned_recipes as [{"id", "name"}]).
    """
    cp = models.CharacterProfession(
        character_id=character_id,
        profession_id=profession_id,
        current_rank=1,
        experience=0,
        chosen_at=datetime.utcnow(),
    )
    db.add(cp)
    db.flush()

    auto_learned = sync_auto_learned_recipes(db, cp)

    db.commit()
    db.refresh(cp)
    return cp, auto_learned


def change_profession(db: Session, cp: models.CharacterProfession, new_profession_id: int) -> Tuple[models.CharacterProfession, List[dict]]:
    """
    Change character's profession. Reset rank/XP, keep learned recipes.
    Learn the base recipes of rank 1 of the new profession.
    """
    cp.profession_id = new_profession_id
    cp.current_rank = 1
    cp.experience = 0
    cp.chosen_at = datetime.utcnow()
    db.flush()

    auto_learned = sync_auto_learned_recipes(db, cp)

    db.commit()
    db.refresh(cp)
    return cp, auto_learned


def set_character_rank(db: Session, cp: models.CharacterProfession, rank_number: int) -> models.CharacterProfession:
    """Admin: manually set character's profession rank. Learn base recipes up to it."""
    cp.current_rank = rank_number
    db.flush()

    sync_auto_learned_recipes(db, cp)

    db.commit()
    db.refresh(cp)
    return cp


# ---------------------------------------------------------------------------
# Recipe CRUD
# ---------------------------------------------------------------------------

def get_recipe_by_id(db: Session, recipe_id: int) -> Optional[models.Recipe]:
    return (
        db.query(models.Recipe)
        .options(
            joinedload(models.Recipe.ingredients).joinedload(models.RecipeIngredient.item),
            joinedload(models.Recipe.result_item),
            joinedload(models.Recipe.profession),
        )
        .filter(models.Recipe.id == recipe_id)
        .first()
    )


def get_recipes_admin(
    db: Session,
    page: int = 1,
    per_page: int = 20,
    search: Optional[str] = None,
    profession_id: Optional[int] = None,
    rarity: Optional[str] = None,
) -> Tuple[List[models.Recipe], int]:
    """Admin paginated recipe list with filters."""
    # Count without joinedload
    count_query = db.query(func.count(models.Recipe.id))
    if search:
        count_query = count_query.filter(models.Recipe.name.ilike(f"%{search}%"))
    if profession_id is not None:
        count_query = count_query.filter(models.Recipe.profession_id == profession_id)
    if rarity:
        count_query = count_query.filter(models.Recipe.rarity == rarity)
    total = count_query.scalar()

    query = db.query(models.Recipe).options(
        joinedload(models.Recipe.ingredients).joinedload(models.RecipeIngredient.item),
        joinedload(models.Recipe.result_item),
        joinedload(models.Recipe.profession),
    )

    if search:
        query = query.filter(models.Recipe.name.ilike(f"%{search}%"))
    if profession_id is not None:
        query = query.filter(models.Recipe.profession_id == profession_id)
    if rarity:
        query = query.filter(models.Recipe.rarity == rarity)

    items = (
        query.order_by(models.Recipe.id.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    return items, total


# FEAT-164: recipes have no quality of their own. recipes.rarity is derived
# from the result item (kept so RARITY_XP_MAP / filters keep working), and the
# auto-created recipe item (item_type='recipe') is rarity-neutral: stored as
# 'common' because items.item_rarity is NOT NULL; the UI hides its rarity.
RECIPE_ITEM_RARITY = "common"


def _result_item_rarity(db: Session, result_item_id: int) -> str:
    item = db.query(models.Items).filter(models.Items.id == result_item_id).first()
    if item is None:
        raise ValueError(f"Result item {result_item_id} not found")
    rarity = item.item_rarity
    return rarity.value if hasattr(rarity, "value") else rarity


# FEAT-276: nullable Recipe columns — an explicit null in PUT clears them. The
# other fields are NOT NULL, so a null there is ignored as before.
RECIPE_NULLABLE_FIELDS = frozenset({"description", "icon", "xp_reward", "auto_learn_rank"})


def _new_recipe_item(recipe: models.Recipe, price: Optional[int] = None) -> models.Items:
    """The «Рецепт: {name}» item a player studies to learn an item-learned recipe."""
    return models.Items(
        name=f"Рецепт: {recipe.name}",
        item_type="recipe",
        item_rarity=RECIPE_ITEM_RARITY,
        item_level=0,
        max_stack_size=99,
        is_unique=False,
        description=recipe.description or f"Рецепт для изучения: {recipe.name}",
        blueprint_recipe_id=recipe.id,
        image=recipe.icon,
        price=price,
    )


def create_recipe(db: Session, data: schemas.RecipeCreate) -> models.Recipe:
    recipe = models.Recipe(
        name=data.name,
        description=data.description,
        profession_id=data.profession_id,
        required_rank=data.required_rank,
        result_item_id=data.result_item_id,
        result_quantity=data.result_quantity,
        rarity=_result_item_rarity(db, data.result_item_id),  # payload rarity ignored
        icon=data.icon,
        auto_learn_rank=data.auto_learn_rank,
        xp_reward=data.xp_reward,
    )
    db.add(recipe)
    db.flush()

    for ing in data.ingredients:
        ingredient = models.RecipeIngredient(
            recipe_id=recipe.id,
            item_id=ing.item_id,
            quantity=ing.quantity,
        )
        db.add(ingredient)

    # Auto-create recipe item if not auto-learn (FEAT-276: optional price)
    if not data.auto_learn_rank:
        db.add(_new_recipe_item(recipe, price=data.recipe_item_price))

    db.commit()
    db.refresh(recipe)
    return recipe


def update_recipe(db: Session, recipe: models.Recipe, data: schemas.RecipeUpdate) -> models.Recipe:
    update_data = data.dict(exclude_unset=True)
    ingredients_data = update_data.pop("ingredients", None)
    update_data.pop("rarity", None)  # FEAT-164: derived from the result item, payload ignored
    # FEAT-276: the price belongs to the recipe item, not to the recipe row
    price_sent = "recipe_item_price" in update_data
    recipe_item_price = update_data.pop("recipe_item_price", None)

    for field, value in update_data.items():
        if value is None and field not in RECIPE_NULLABLE_FIELDS:
            continue
        setattr(recipe, field, value)
    recipe.rarity = _result_item_rarity(db, recipe.result_item_id)
    recipe.updated_at = datetime.utcnow()

    if ingredients_data is not None:
        # Replace all ingredients
        db.query(models.RecipeIngredient).filter(
            models.RecipeIngredient.recipe_id == recipe.id
        ).delete(synchronize_session="fetch")
        for ing in ingredients_data:
            ingredient = models.RecipeIngredient(
                recipe_id=recipe.id,
                item_id=ing["item_id"],
                quantity=ing["quantity"],
            )
            db.add(ingredient)

    # Sync corresponding recipe item (if exists) with the recipe's final state
    recipe_item = (
        db.query(models.Items)
        .filter(models.Items.blueprint_recipe_id == recipe.id, models.Items.item_type == "recipe")
        .first()
    )

    if recipe.auto_learn_rank:
        # Base recipe (learned by rank): no recipe item
        if recipe_item:
            db.delete(recipe_item)
    elif not recipe_item:
        # Item-learned recipe without its item (e.g. a base recipe turned back): create it
        db.add(_new_recipe_item(recipe, price=recipe_item_price))
    else:
        recipe_item.name = f"Рецепт: {recipe.name}"
        recipe_item.item_rarity = RECIPE_ITEM_RARITY
        recipe_item.description = recipe.description or f"Рецепт для изучения: {recipe.name}"
        recipe_item.image = recipe.icon
        if price_sent:
            recipe_item.price = recipe_item_price

    db.commit()
    db.refresh(recipe)
    return recipe


def delete_recipe(db: Session, recipe: models.Recipe) -> None:
    # Delete corresponding recipe item (if exists)
    recipe_item = (
        db.query(models.Items)
        .filter(models.Items.blueprint_recipe_id == recipe.id, models.Items.item_type == "recipe")
        .first()
    )
    if recipe_item:
        # Remove from all inventories first
        db.query(models.CharacterInventory).filter(
            models.CharacterInventory.item_id == recipe_item.id
        ).delete(synchronize_session="fetch")
        db.delete(recipe_item)

    db.delete(recipe)
    db.commit()


# ---------------------------------------------------------------------------
# Crafting logic
# ---------------------------------------------------------------------------

def get_available_recipes_for_character(
    db: Session, character_id: int, profession_id: Optional[int] = None
) -> List[dict]:
    """
    Learned recipes of a character (single-use blueprints were removed in FEAT-165).
    Returns list of dicts ready for RecipeOut schema.
    """
    cp = get_character_profession(db, character_id)
    char_profession_id = cp.profession_id if cp else None
    char_rank = cp.current_rank if cp else 0

    # Filter by profession: use explicit param or default to character's current profession
    filter_profession_id = profession_id if profession_id is not None else char_profession_id

    query = (
        db.query(models.Recipe)
        .join(models.CharacterRecipe, models.CharacterRecipe.recipe_id == models.Recipe.id)
        .options(
            joinedload(models.Recipe.ingredients).joinedload(models.RecipeIngredient.item),
            joinedload(models.Recipe.result_item),
            joinedload(models.Recipe.profession),
        )
        .filter(
            models.CharacterRecipe.character_id == character_id,
            models.Recipe.is_active == True,
        )
    )
    if filter_profession_id is not None:
        query = query.filter(models.Recipe.profession_id == filter_profession_id)

    recipes = query.order_by(models.Recipe.id.asc()).all()
    return [
        _build_recipe_out(db, recipe, character_id, char_profession_id, char_rank)
        for recipe in recipes
    ]


# FEAT-279: result-item fields the recipe menu sorts and groups by (level, category, cook's region).
RECIPE_RESULT_MENU_FIELDS = (
    "item_level",
    "is_food",
    "is_drink",
    "consumable_action",
    "weapon_subclass",
    "armor_subclass",
    "resource_subcategory",
    "health_recovery",
    "mana_recovery",
    "energy_recovery",
    "stamina_recovery",
    "origin_region_id",
)


def _build_recipe_out(
    db: Session,
    recipe: models.Recipe,
    character_id: int,
    char_profession_id: Optional[int],
    char_rank: int,
    source: str = "learned",
) -> dict:
    """Build a recipe dict for public listing."""
    ingredients = []
    all_materials_available = True

    for ing in recipe.ingredients:
        available_qty = db.execute(
            text(
                "SELECT COALESCE(SUM(quantity), 0) FROM character_inventory "
                "WHERE character_id = :cid AND item_id = :iid"
            ),
            {"cid": character_id, "iid": ing.item_id}
        ).scalar()

        if available_qty < ing.quantity:
            all_materials_available = False

        ingredients.append({
            "item_id": ing.item_id,
            "item_name": ing.item.name if ing.item else "???",
            "item_image": ing.item.image if ing.item else None,
            "quantity": ing.quantity,
            "available": int(available_qty),
        })

    # can_craft: correct profession, sufficient rank, all materials present
    profession_matches = char_profession_id == recipe.profession_id
    rank_sufficient = char_rank >= recipe.required_rank
    can_craft = profession_matches and rank_sufficient and all_materials_available

    result_item = recipe.result_item
    result_item_out = {
        "id": result_item.id,
        "name": result_item.name,
        "image": result_item.image,
        "item_type": result_item.item_type,
        "item_rarity": result_item.item_rarity,
        **{field: getattr(result_item, field) for field in RECIPE_RESULT_MENU_FIELDS},
    } if result_item else {
        "id": 0, "name": "???", "image": None, "item_type": "misc", "item_rarity": "common",
        **{field: None for field in RECIPE_RESULT_MENU_FIELDS},
    }

    return {
        "id": recipe.id,
        "name": recipe.name,
        "description": recipe.description,
        "profession_id": recipe.profession_id,
        "profession_name": recipe.profession.name if recipe.profession else "",
        "required_rank": recipe.required_rank,
        "result_item": result_item_out,
        "result_quantity": recipe.result_quantity,
        "rarity": recipe.rarity,
        "icon": recipe.icon,
        "xp_reward": recipe.xp_reward,
        "ingredients": ingredients,
        "can_craft": can_craft,
        "source": source,
    }


def _consume_from_stacks(db: Session, slots: List[models.CharacterInventory], quantity: int) -> None:
    """Take `quantity` from already locked stacks (smallest first). Caller checked the total."""
    remaining = quantity
    for slot in slots:
        if remaining <= 0:
            break
        if slot.quantity <= remaining:
            remaining -= slot.quantity
            db.delete(slot)
        else:
            slot.quantity -= remaining
            remaining = 0


def execute_craft(
    db: Session,
    character_id: int,
    recipe: models.Recipe,
    cp: Optional[models.CharacterProfession] = None,
) -> dict:
    """
    Execute crafting within a DB transaction.
    Consumes materials, creates the result item, awards profession XP.
    Uses SELECT ... FOR UPDATE on inventory rows for race condition prevention.
    """
    consumed_materials = []

    # 1. Consume materials
    for ing in recipe.ingredients:
        slots = (
            db.query(models.CharacterInventory)
            .filter(
                models.CharacterInventory.character_id == character_id,
                models.CharacterInventory.item_id == ing.item_id,
            )
            .order_by(models.CharacterInventory.quantity.asc())
            .with_for_update()
            .all()
        )

        total_available = sum(s.quantity for s in slots)
        if total_available < ing.quantity:
            raise ValueError(
                f"Недостаточно материала \"{ing.item.name if ing.item else ing.item_id}\" "
                f"(нужно {ing.quantity}, есть {total_available})"
            )

        _consume_from_stacks(db, slots, ing.quantity)

        consumed_materials.append({
            "item_id": ing.item_id,
            "name": ing.item.name if ing.item else str(ing.item_id),
            "quantity": ing.quantity,
        })

    # 2. Create result item in inventory
    result_item = db.query(models.Items).filter(models.Items.id == recipe.result_item_id).first()
    if result_item is None:
        # _add_items_to_inventory would silently do nothing
        raise ValueError("Результат рецепта не найден")
    # FEAT-277: a recipe result is never limited (item editor + recipe editor refuse it); a legacy row that is
    # limited is still gated — crafting never creates copies past the limit.
    try:
        copies.reserve_copies(db, recipe.result_item_id, recipe.result_quantity)
    except copies.CopiesExhausted:
        raise ValueError(copies.MSG_COPIES_EXHAUSTED)
    _add_items_to_inventory(db, character_id, recipe.result_item_id, recipe.result_quantity)

    db.flush()

    # 3. Award XP, rank-up and base recipes
    xp = {
        "xp_earned": 0,
        "new_total_xp": 0,
        "rank_up": False,
        "new_rank_name": None,
        "auto_learned_recipes": [],
    }
    if cp is not None:
        base_xp = recipe.xp_reward if recipe.xp_reward is not None else RARITY_XP_MAP.get(recipe.rarity, 10)
        # FEAT-180: a house workshop of the profession adds to the experience.
        workshop = house_workshop.workshop_for(db, cp)
        base_xp = int(round(base_xp * (1 + workshop["xp"])))
        xp = award_profession_xp(db, cp, base_xp)
        xp["workshop_level"] = workshop["level"]

    return {
        "success": True,
        "crafted_item": {
            "item_id": recipe.result_item_id,
            "name": result_item.name,
            "image": result_item.image,
            "quantity": recipe.result_quantity,
        },
        "consumed_materials": consumed_materials,
        **xp,
    }


def learn_recipe_for_character(db: Session, character_id: int, recipe_id: int) -> models.CharacterRecipe:
    """Learn a recipe permanently for a character."""
    cr = models.CharacterRecipe(
        character_id=character_id,
        recipe_id=recipe_id,
        learned_at=datetime.utcnow(),
    )
    db.add(cr)
    db.commit()
    db.refresh(cr)
    return cr


def get_recipe_item(db: Session, recipe_id: int) -> Optional[models.Items]:
    """Get the recipe-type item linked to a given recipe."""
    return (
        db.query(models.Items)
        .filter(models.Items.blueprint_recipe_id == recipe_id, models.Items.item_type == "recipe")
        .first()
    )


# ---------------------------------------------------------------------------
# Identification system
# ---------------------------------------------------------------------------

RARITY_IDENTIFY_LEVEL = {
    'common': 1, 'rare': 1,
    'epic': 2, 'mythical': 2,
    'legendary': 3, 'divine': 3, 'demonic': 3,
}

# FEAT-272: loot (mob kills, dungeon chests / search / fights) of these rarities
# arrives unidentified — only gear: it is what an identify scroll is for, and an
# unidentified piece cannot be worn, sharpened, socketed or sold to a merchant.
# Common loot, and anything from quests, shops, crafting, admins or trades,
# arrives identified.
UNIDENTIFIED_LOOT_RARITIES = frozenset({'rare', 'epic', 'legendary', 'mythical', 'divine', 'demonic'})
UNIDENTIFIED_LOOT_ITEM_TYPES = frozenset({
    'head', 'body', 'cloak', 'belt', 'ring', 'necklace', 'bracelet', 'weapon',
})


def loot_arrives_unidentified(item_obj: models.Items) -> bool:
    """True when this item, dropped as loot, must come unidentified (FEAT-272)."""
    return (
        _enum_str(item_obj.item_type) in UNIDENTIFIED_LOOT_ITEM_TYPES
        and _enum_str(item_obj.item_rarity) in UNIDENTIFIED_LOOT_RARITIES
    )


def _enum_str(value) -> Optional[str]:
    return getattr(value, "value", value)


def find_identification_scroll(
    db: Session,
    character_id: int,
    required_level: int,
) -> Optional[models.CharacterInventory]:
    """Find the cheapest matching identification scroll in character inventory.

    A scroll matches if its identify_level >= required_level.
    Returns the inventory row (with quantity >= 1) or None.
    Prefers the lowest identify_level that still satisfies the requirement.
    """
    return (
        db.query(models.CharacterInventory)
        .join(models.Items, models.CharacterInventory.item_id == models.Items.id)
        .filter(
            models.CharacterInventory.character_id == character_id,
            models.CharacterInventory.quantity >= 1,
            models.Items.item_type == 'scroll',
            models.Items.identify_level.isnot(None),
            models.Items.identify_level >= required_level,
        )
        .order_by(models.Items.identify_level.asc())
        .first()
    )


# ---------------------------------------------------------------------------
# Time buff helpers
# ---------------------------------------------------------------------------

def get_active_buff(db: Session, character_id: int, buff_type: str) -> Optional[models.ActiveBuff]:
    """Returns active buff if not expired, deletes if expired."""
    buff = db.query(models.ActiveBuff).filter(
        models.ActiveBuff.character_id == character_id,
        models.ActiveBuff.buff_type == buff_type,
    ).first()
    if buff is None:
        return None
    if buff.expires_at <= datetime.utcnow():
        db.delete(buff)
        db.flush()
        return None
    return buff


def apply_buff(
    db: Session,
    character_id: int,
    buff_type: str,
    value: float,
    duration_minutes: int,
    source_name: str,
) -> models.ActiveBuff:
    """Upsert: replace existing buff of the same type or create new."""
    existing = db.query(models.ActiveBuff).filter(
        models.ActiveBuff.character_id == character_id,
        models.ActiveBuff.buff_type == buff_type,
    ).first()

    expires_at = datetime.utcnow() + timedelta(minutes=duration_minutes)

    if existing:
        existing.value = value
        existing.expires_at = expires_at
        existing.source_item_name = source_name
        existing.created_at = datetime.utcnow()
        db.flush()
        return existing
    else:
        buff = models.ActiveBuff(
            character_id=character_id,
            buff_type=buff_type,
            value=value,
            expires_at=expires_at,
            source_item_name=source_name,
        )
        db.add(buff)
        db.flush()
        return buff


def get_active_buffs(db: Session, character_id: int) -> List[models.ActiveBuff]:
    """Returns all active (non-expired) buffs, cleaning up expired ones."""
    now = datetime.utcnow()
    # Delete expired
    db.query(models.ActiveBuff).filter(
        models.ActiveBuff.character_id == character_id,
        models.ActiveBuff.expires_at <= now,
    ).delete(synchronize_session=False)
    db.flush()

    return db.query(models.ActiveBuff).filter(
        models.ActiveBuff.character_id == character_id,
        models.ActiveBuff.expires_at > now,
    ).all()


def get_xp_multiplier(db: Session, character_id: int, buff_type: str = "xp_bonus") -> float:
    """Returns the XP multiplier for this XP source: 1.0 + Σ matching buff values.

    FEAT-168: `buff_type` defaults to "xp_bonus" (profession XP) so every call
    site written before this feature keeps its exact behaviour.

    FEAT-168 #6: a character-XP source also picks up the umbrella buff
    "character_xp_bonus" ("ко всему опыту персонажа"), and the two add up:
    a +25 % quest book together with a +10 % all-character-XP book gives ×1.35.
    """
    total = 0.0
    for candidate in _xp_buff_chain(buff_type):
        buff = get_active_buff(db, character_id, candidate)
        if buff:
            total += buff.value
    # FEAT-180 stage 6b: house blessings and trophies, once per source (not per chain step).
    total += house_workshop.house_xp_bonus(db, character_id, buff_type)
    return 1.0 + total


def _xp_buff_chain(buff_type: str) -> List[str]:
    """The buff types that contribute to one XP source (specific first)."""
    chain = [buff_type]
    parent = schemas.XP_BUFF_PARENTS.get(buff_type)
    if parent:
        chain.append(parent)
    return chain


def get_xp_multipliers(db: Session, character_id: int, buff_types) -> Dict[str, float]:
    """FEAT-168 #6: batch variant — one multiplier per requested XP source."""
    return {bt: get_xp_multiplier(db, character_id, bt) for bt in buff_types}


# ---------------------------------------------------------------------------
# Refining (FEAT-165)
# ---------------------------------------------------------------------------

class RefineNotFoundError(ValueError):
    """Maps to 404 in the endpoint (other ValueErrors map to 400)."""


def _value(v):
    return getattr(v, "value", v)


def subcategory_label(subcategory: Optional[str]) -> str:
    return RESOURCE_SUBCATEGORY_LABELS.get(_value(subcategory), "Прочее")


def refine_double_chance(rank: int) -> float:
    """Doubling chance for a refining step at this rank (ranks above the table use its top)."""
    eligible = [r for r in REFINE_DOUBLE_CHANCE_BY_RANK if r <= rank]
    return REFINE_DOUBLE_CHANCE_BY_RANK[max(eligible)] if eligible else 0.0


def refine_xp_per_batch(result_rarity) -> int:
    rarity = _value(result_rarity)
    if rarity not in REFINE_XP_BY_RARITY:
        # Resources are capped at legendary (FEAT-164); a legacy higher rarity counts as the top
        logger.warning("Refine XP: unexpected result rarity %r, using the top value", rarity)
        return max(REFINE_XP_BY_RARITY.values())
    return REFINE_XP_BY_RARITY[rarity]


def conversion_item_out(item: models.Items) -> dict:
    return {
        "id": item.id,
        "name": item.name,
        "image": item.image,
        "item_rarity": _value(item.item_rarity),
    }


def get_refining_rules(db: Session) -> List[dict]:
    """REFINING_RULES joined to active professions by slug (missing ones are skipped)."""
    professions = (
        db.query(models.Profession)
        .filter(
            models.Profession.slug.in_(list(REFINING_RULES.keys())),
            models.Profession.is_active == True,
        )
        .order_by(models.Profession.sort_order.asc(), models.Profession.id.asc())
        .all()
    )
    return [
        {
            "profession_id": p.id,
            "profession_slug": p.slug,
            "profession_name": p.name,
            "source_subcategory": REFINING_RULES[p.slug][0],
            "result_subcategory": REFINING_RULES[p.slug][1],
        }
        for p in professions
    ]


def _identified_filter():
    return or_(
        models.CharacterInventory.is_identified == True,
        models.CharacterInventory.is_identified.is_(None),
    )


def lock_open_stacks(db: Session, character_id: int, item_id: int, max_stack: int, state_filter) -> list:
    """The character's unfilled stacks of `item_id` (matching `state_filter`), locked and re-read fresh, by id.

    A plain read of them and a write of «old + n» from Python loses an addition when two grants of the same item
    to the same character run at once (MySQL REPEATABLE READ: both see the old quantity). So: a plain probe finds
    the candidate ids, then they are read again `FOR UPDATE` by primary key (record locks only — no gap locks, so
    two grants that both end up inserting a new row do not deadlock) with `populate_existing` (the locking read
    returns the latest committed row, not the session's cached one) and re-filtered by the fresh quantity.
    A stack created meanwhile by the other grant is simply not used (a new row is added instead — nothing lost)."""
    Row = models.CharacterInventory
    # The session has autoflush off: write the caller's pending changes first, or `populate_existing` would
    # discard an unflushed change to one of these rows (e.g. a stack the caller just took from).
    db.flush()
    ids = [r[0] for r in db.query(Row.id).filter(
        Row.character_id == int(character_id),
        Row.item_id == int(item_id),
        Row.quantity < max_stack,
        state_filter,
    ).all()]
    if not ids:
        return []
    rows = (
        db.query(Row)
        .filter(Row.id.in_(ids), Row.character_id == int(character_id), Row.item_id == int(item_id),
                state_filter)
        .order_by(Row.id.asc())
        .with_for_update()
        .populate_existing()
        .all()
    )
    return [r for r in rows if (r.quantity or 0) < max_stack]


def get_refine_info(db: Session, character_id: int) -> dict:
    empty = {
        "can_refine": False,
        "profession_slug": None,
        "source_subcategory": None,
        "result_subcategory": None,
        "double_chance_pct": None,
        "sources": [],
    }
    cp = get_character_profession(db, character_id)
    if cp is None or cp.profession is None:
        return empty
    slug = cp.profession.slug
    rule = REFINING_RULES.get(slug)
    if rule is None:
        return {**empty, "profession_slug": slug}
    source_sub, result_sub = rule

    owned_rows = (
        db.query(
            models.CharacterInventory.item_id,
            func.sum(models.CharacterInventory.quantity),
        )
        .join(models.Items, models.Items.id == models.CharacterInventory.item_id)
        .join(
            models.ItemConversion,
            and_(
                models.ItemConversion.source_item_id == models.CharacterInventory.item_id,
                models.ItemConversion.profession_id == cp.profession_id,
            ),
        )
        .filter(
            models.CharacterInventory.character_id == character_id,
            _identified_filter(),
            models.Items.item_type == "resource",
            models.Items.resource_subcategory == source_sub,
        )
        .group_by(models.CharacterInventory.item_id)
        .all()
    )
    owned = {item_id: int(qty or 0) for item_id, qty in owned_rows}

    sources = []
    if owned:
        conversions = (
            db.query(models.ItemConversion)
            .options(
                joinedload(models.ItemConversion.source_item),
                joinedload(models.ItemConversion.result_item),
            )
            .filter(
                models.ItemConversion.profession_id == cp.profession_id,
                models.ItemConversion.source_item_id.in_(list(owned.keys())),
            )
            .all()
        )
        for conv in sorted(conversions, key=lambda c: c.source_item.name):
            owned_qty = owned.get(conv.source_item_id, 0)
            if owned_qty <= 0 or conv.result_item is None:
                continue
            src = conv.source_item
            sources.append({
                "source_item_id": src.id,
                "name": src.name,
                "image": src.image,
                "item_rarity": _value(src.item_rarity),
                "owned_quantity": owned_qty,
                "source_quantity": conv.source_quantity,
                "max_batches": owned_qty // conv.source_quantity,
                "result_item": conversion_item_out(conv.result_item),
                "result_quantity": conv.result_quantity,
                "xp_per_batch": refine_xp_per_batch(conv.result_item.item_rarity),
            })

    return {
        "can_refine": True,
        "profession_slug": slug,
        "source_subcategory": source_sub,
        "result_subcategory": result_sub,
        "double_chance_pct": int(round(refine_double_chance(cp.current_rank) * 100)),
        "sources": sources,
    }


def refine_items(db: Session, character_id: int, source_item_id: int, quantity: int) -> dict:
    """Refine `quantity` of one raw item. No commit (the caller commits).

    Raises RefineNotFoundError (404) / ValueError (400) before any write.
    """
    cp = get_character_profession(db, character_id)
    if cp is None or cp.profession is None:
        raise ValueError("У персонажа нет профессии")
    rule = REFINING_RULES.get(cp.profession.slug)
    if rule is None:
        raise ValueError("Ваша профессия не перерабатывает сырьё")
    source_sub, _result_sub = rule

    source_item = db.query(models.Items).filter(models.Items.id == source_item_id).first()
    if source_item is None:
        raise RefineNotFoundError("Предмет не найден")
    if _value(source_item.item_type) != "resource" or _value(source_item.resource_subcategory) != source_sub:
        raise ValueError("Этот предмет нельзя переработать")

    conversion = (
        db.query(models.ItemConversion)
        .filter(
            models.ItemConversion.source_item_id == source_item_id,
            models.ItemConversion.profession_id == cp.profession_id,
        )
        .first()
    )
    if conversion is None:
        raise ValueError("Для этого сырья не настроен результат переработки")
    result_item = db.query(models.Items).filter(models.Items.id == conversion.result_item_id).first()
    if result_item is None:
        # never call _add_items_to_inventory with a missing item: it silently does nothing
        raise ValueError("Результат переработки не найден")

    stacks = (
        db.query(models.CharacterInventory)
        .filter(
            models.CharacterInventory.character_id == character_id,
            models.CharacterInventory.item_id == source_item_id,
            _identified_filter(),
        )
        .order_by(models.CharacterInventory.quantity.asc())
        .with_for_update()
        .all()
    )
    owned = sum(s.quantity for s in stacks)
    if quantity > owned:
        raise ValueError("Недостаточно сырья")

    batches = quantity // conversion.source_quantity
    if batches <= 0:
        raise ValueError(f"Нужно минимум {conversion.source_quantity} шт. для переработки")
    consumed = batches * conversion.source_quantity
    _consume_from_stacks(db, stacks, consumed)
    db.flush()

    # FEAT-180: a house workshop of the profession raises the double chance and the experience.
    workshop = house_workshop.workshop_for(db, cp)
    chance = refine_double_chance(cp.current_rank) + workshop["refine"]
    doubled_batches = sum(1 for _ in range(batches) if random.random() < chance)
    total = conversion.result_quantity * (batches + doubled_batches)
    # FEAT-277: refining output respects a limit like any other new copy
    try:
        copies.reserve_copies(db, result_item.id, total)
    except copies.CopiesExhausted:
        raise ValueError(copies.MSG_COPIES_EXHAUSTED)
    _add_items_to_inventory(db, character_id, result_item.id, total)

    xp = award_profession_xp(db, cp, int(round(
        refine_xp_per_batch(result_item.item_rarity) * batches * (1 + workshop["xp"]))))
    xp["workshop_level"] = workshop["level"]

    return {
        "success": True,
        "source_item_id": source_item_id,
        "consumed_quantity": consumed,
        "leftover_quantity": quantity - consumed,
        "batches": batches,
        "doubled_batches": doubled_batches,
        "result_item": conversion_item_out(result_item),
        "result_quantity": total,
        **xp,
    }


# ---------------------------------------------------------------------------
# Refining config — admin (FEAT-165)
# ---------------------------------------------------------------------------

def build_item_conversions_response(db: Session, source_item_id: int) -> dict:
    conversions = (
        db.query(models.ItemConversion)
        .options(
            joinedload(models.ItemConversion.result_item),
            joinedload(models.ItemConversion.profession),
        )
        .filter(models.ItemConversion.source_item_id == source_item_id)
        .order_by(models.ItemConversion.profession_id.asc())
        .all()
    )
    return {
        "source_item_id": source_item_id,
        "conversions": [
            {
                "id": c.id,
                "profession_id": c.profession_id,
                "profession_name": c.profession.name if c.profession else "",
                "source_quantity": c.source_quantity,
                "result_item": conversion_item_out(c.result_item),
                "result_quantity": c.result_quantity,
            }
            for c in conversions
            if c.result_item is not None
        ],
    }


def replace_item_conversions(
    db: Session, source_item: models.Items, entries: List[schemas.ItemConversionIn]
) -> None:
    """Validate and replace the whole refining config of a raw item. Commits.

    Raises RefineNotFoundError (404) / ValueError (400) before any write.
    """
    if len(entries) > MAX_CONVERSIONS_PER_ITEM:
        raise ValueError(f"Можно указать не больше {MAX_CONVERSIONS_PER_ITEM} настроек переработки")

    source_type = _value(source_item.item_type)
    source_sub = _value(source_item.resource_subcategory)
    if entries and (source_type != "resource" or source_sub not in REFINING_SOURCE_SUBCATEGORIES):
        accepted = ", ".join(subcategory_label(x).lower() for x in REFINING_SOURCE_SUBCATEGORIES)
        raise ValueError(f"Перерабатывать можно только ресурсы с подкатегорией: {accepted}")

    seen = set()
    new_rows = []
    for entry in entries:
        if entry.profession_id in seen:
            raise ValueError("Профессия указана несколько раз")
        seen.add(entry.profession_id)

        profession = db.query(models.Profession).filter(models.Profession.id == entry.profession_id).first()
        if profession is None:
            raise RefineNotFoundError("Профессия не найдена")
        rule = REFINING_RULES.get(profession.slug)
        if rule is None:
            raise ValueError(f"Профессия {profession.name} не перерабатывает сырьё")
        rule_source, rule_result = rule
        if source_sub != rule_source:
            raise ValueError(f"{profession.name} не перерабатывает эту подкатегорию")

        if entry.result_item_id == source_item.id:
            raise ValueError("Сырьё не может перерабатываться само в себя")
        result_item = db.query(models.Items).filter(models.Items.id == entry.result_item_id).first()
        if result_item is None:
            raise RefineNotFoundError("Предмет-результат не найден")
        if (
            _value(result_item.item_type) != "resource"
            or _value(result_item.resource_subcategory) != rule_result
        ):
            raise ValueError(
                f"Результат для профессии {profession.name} должен иметь подкатегорию "
                f"«{subcategory_label(rule_result)}»"
            )
        new_rows.append(models.ItemConversion(
            source_item_id=source_item.id,
            profession_id=profession.id,
            source_quantity=entry.source_quantity,
            result_item_id=result_item.id,
            result_quantity=entry.result_quantity,
        ))

    db.query(models.ItemConversion).filter(
        models.ItemConversion.source_item_id == source_item.id
    ).delete(synchronize_session=False)
    db.flush()
    for row in new_rows:
        db.add(row)
    db.commit()


# ---------------------------------------------------------------------------
# FEAT-168: item battle effect rows
# ---------------------------------------------------------------------------

# Fields of the nested payloads that are not columns of the item itself.
ITEM_NESTED_EFFECT_FIELDS = ("effects", "damage_entries", "xp_buffs", "choice_options")  # FEAT-278: choice_options


def replace_item_effects(db: Session, db_item: models.Items, effects) -> None:
    """Replace-all write of `item_effects` for one item. No commit."""
    db.query(models.ItemEffect).filter(
        models.ItemEffect.item_id == db_item.id
    ).delete(synchronize_session=False)
    for row in effects or []:
        db.add(models.ItemEffect(item_id=db_item.id, **row.dict()))
    db.flush()


def replace_item_damage_entries(db: Session, db_item: models.Items, damage_entries) -> None:
    """Replace-all write of `item_damage_entries` for one item. No commit."""
    db.query(models.ItemDamageEntry).filter(
        models.ItemDamageEntry.item_id == db_item.id
    ).delete(synchronize_session=False)
    for row in damage_entries or []:
        db.add(models.ItemDamageEntry(item_id=db_item.id, **row.dict()))
    db.flush()


def replace_item_xp_buffs(db: Session, db_item: models.Items, xp_buffs) -> None:
    """FEAT-168 #6: replace-all write of `item_xp_buffs` for one item. No commit.

    Whenever the admin submits the list — including an **empty** one — the legacy
    single-buff columns are cleared, so there is exactly one source of truth for
    the item. Clearing only on a non-empty list would let `get_item_xp_buffs`
    resurrect the old triple after the admin deleted the last row (review #1 §5).
    """
    db.query(models.ItemXpBuff).filter(
        models.ItemXpBuff.item_id == db_item.id
    ).delete(synchronize_session=False)
    for row in xp_buffs or []:
        db.add(models.ItemXpBuff(item_id=db_item.id, **row.dict()))
    db_item.buff_type = None
    db_item.buff_value = None
    db_item.buff_duration_minutes = None
    db.flush()


def get_item_xp_buffs(db: Session, item: models.Items) -> List[Dict[str, Any]]:
    """Effective XP buffs of an item, as plain dicts.

    `item_xp_buffs` rows win. An item that has none but still carries the legacy
    `buff_type/buff_value/buff_duration_minutes` triple (written before
    FEAT-168 #6, or by an older client) yields exactly one row — so nothing that
    worked before this feature stops working.
    """
    rows = db.query(models.ItemXpBuff).filter(
        models.ItemXpBuff.item_id == item.id
    ).order_by(models.ItemXpBuff.id.asc()).all()
    if rows:
        return [
            {
                "buff_type": r.buff_type,
                "value": r.value,
                "duration_minutes": r.duration_minutes,
            }
            for r in rows
        ]

    if item.buff_type and item.buff_value is not None and item.buff_duration_minutes is not None:
        return [{
            "buff_type": item.buff_type,
            "value": item.buff_value,
            "duration_minutes": item.buff_duration_minutes,
        }]
    return []


def delete_stale_conversions(db: Session, item: models.Items) -> int:
    """Drop refining config that no longer matches the item's type/subcategory.

    Covers both sides: the item as raw source (its subcategory must still be the
    one its profession accepts) and as result (it must still be the product that
    profession yields). No commit. Returns the number of deleted rows.
    """
    item_type = _value(item.item_type)
    item_sub = _value(item.resource_subcategory)
    rows = (
        db.query(models.ItemConversion)
        .options(joinedload(models.ItemConversion.profession))
        .filter(or_(
            models.ItemConversion.source_item_id == item.id,
            models.ItemConversion.result_item_id == item.id,
        ))
        .all()
    )
    deleted = 0
    for row in rows:
        rule = REFINING_RULES.get(row.profession.slug) if row.profession else None
        expected = None
        if rule is not None:
            expected = rule[0] if row.source_item_id == item.id else rule[1]
        if rule is None or item_type != "resource" or item_sub != expected:
            db.delete(row)
            deleted += 1
    if deleted:
        db.flush()
        logger.info("Item %s: %d refining config row(s) removed after an edit", item.id, deleted)
    return deleted


# ---------------------------------------------------------------------------
# Auction constants
# ---------------------------------------------------------------------------

AUCTION_DURATION_HOURS = 24
AUCTION_MAX_LISTINGS = 5
AUCTION_COMMISSION_PERCENT = 5  # commission of a sale, goes to the region treasury (FEAT-181)
AUCTION_COMMISSION_RATE = AUCTION_COMMISSION_PERCENT / 100  # kept for readers of the old constant


def auction_commission_split(price: int) -> Tuple[int, int]:
    """(seller_gold, commission) for a sale price: seller gets floor(price * 95 %).

    Integer arithmetic, so no float rounding; commission = price - seller_gold.
    """
    seller_gold = int(price) * (100 - AUCTION_COMMISSION_PERCENT) // 100
    return seller_gold, int(price) - seller_gold


def _auction_commission_account(listing: models.AuctionListing) -> AccountRef:
    """Treasury of the region where the listing was put up; legacy listings -> world treasury."""
    return AccountRef.region(int(listing.region_id)) if listing.region_id else AccountRef.world()


def _post_auction_settlement(db: Session, listing: models.AuctionListing, op_type: str,
                             extra_legs: List[Leg], price: int, metadata: dict) -> Tuple[int, int]:
    """Post a sale of `listing` at `price`: `extra_legs` (buyout payment / refund) +
    escrow -> auction storage (seller's share) + escrow -> region/world treasury (commission,
    taxed in favour of the country by the ledger). Returns (seller_gold, commission).
    The caller holds the listing lock and commits."""
    seller_gold, commission = auction_commission_split(price)
    legs = list(extra_legs) + [
        Leg(AccountRef.escrow(), AccountRef.storage(), seller_gold),
        Leg(AccountRef.escrow(), _auction_commission_account(listing), commission, "commission"),
    ]
    econ_ledger.post_operation(
        db,
        op_type=op_type,
        legs=legs,
        source_service=ECON_SOURCE_SERVICE,
        location_id=listing.location_id,
        region_id=listing.region_id,
        metadata={**metadata, "listing_id": listing.id, "item_id": listing.item_id,
                  "price": price, "seller_gold": seller_gold, "commission": commission},
        idempotency_key=f"{op_type}:listing:{listing.id}",
    )
    return seller_gold, commission


# ---------------------------------------------------------------------------
# Auction helper: NPC auctioneer check
# ---------------------------------------------------------------------------

def check_auctioneer_at_character_location(db: Session, character_id: int):
    """
    Check if there's an auctioneer NPC at the character's current location.

    Returns a dict {"id": npc_id, "name": npc_name} if found, or None.
    """
    row = db.execute(text("""
        SELECT npc.id, npc.name, npc.current_location_id FROM characters AS npc
        JOIN characters AS pc ON pc.current_location_id = npc.current_location_id
        WHERE pc.id = :character_id
          AND npc.is_npc = 1
          AND npc.npc_role = 'auctioneer'
          AND npc.npc_status = 'alive'
        LIMIT 1
    """), {"character_id": character_id}).fetchone()
    if row:
        return {"id": row[0], "name": row[1], "location_id": row[2]}
    return None


# ---------------------------------------------------------------------------
# Auction helper: build listing response dict
# ---------------------------------------------------------------------------

def _build_listing_response(db: Session, listing: models.AuctionListing) -> dict:
    """Build an AuctionListingResponse-compatible dict from a listing ORM object."""
    now = datetime.utcnow()
    remaining = max(0, int((listing.expires_at - now).total_seconds())) if listing.status == 'active' else 0

    seller_name = get_character_name(db, listing.seller_character_id)
    bidder_name = get_character_name(db, listing.current_bidder_id) if listing.current_bidder_id else None

    bid_count = db.query(func.count(models.AuctionBid.id)).filter(
        models.AuctionBid.listing_id == listing.id
    ).scalar() or 0

    item_obj = listing.item
    if not item_obj:
        item_obj = db.query(models.Items).get(listing.item_id)

    enhancement_data = None
    if listing.enhancement_data:
        try:
            enhancement_data = json.loads(listing.enhancement_data)
        except (json.JSONDecodeError, TypeError):
            enhancement_data = None

    item_info = None
    if item_obj:
        item_info = {
            "id": item_obj.id,
            "name": item_obj.name,
            "image": item_obj.image,
            "full_image": item_obj.full_image,
            "item_type": item_obj.item_type,
            "item_rarity": item_obj.item_rarity,
            "item_level": item_obj.item_level,
            "weapon_subclass": item_obj.weapon_subclass,
            "armor_subclass": item_obj.armor_subclass,
            "primary_damage_type": item_obj.primary_damage_type,  # FEAT-273
            "recipe_result_image": item_obj.recipe_result_image,  # FEAT-280
            "recipe_result_name": item_obj.recipe_result_name,
        }

    return {
        "id": listing.id,
        "seller_character_id": listing.seller_character_id,
        "seller_name": seller_name,
        "item": item_info,
        "quantity": listing.quantity,
        "enhancement_data": enhancement_data,
        "start_price": listing.start_price,
        "buyout_price": listing.buyout_price,
        "current_bid": listing.current_bid,
        "current_bidder_id": listing.current_bidder_id,
        "current_bidder_name": bidder_name,
        "status": listing.status,
        "created_at": listing.created_at.isoformat() if listing.created_at else "",
        "expires_at": listing.expires_at.isoformat() if listing.expires_at else "",
        "time_remaining_seconds": remaining,
        "bid_count": bid_count,
    }


# ---------------------------------------------------------------------------
# Auction helper: get user_id for a character (for notifications)
# ---------------------------------------------------------------------------

def _get_user_id_for_character(db: Session, character_id: int) -> Optional[int]:
    """Get user_id who owns the character."""
    row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    return row[0] if row else None


# ---------------------------------------------------------------------------
# Auction: Lazy expiration
# ---------------------------------------------------------------------------

def expire_stale_listings(db: Session) -> int:
    """
    Mark expired listings and move items/gold to storage.
    Returns count of expired listings processed.
    """
    now = datetime.utcnow()

    expired_listings = db.query(models.AuctionListing).filter(
        models.AuctionListing.status == 'active',
        models.AuctionListing.expires_at <= now,
    ).with_for_update().all()

    if not expired_listings:
        return 0

    for listing in expired_listings:
        item_obj = db.query(models.Items).get(listing.item_id)
        item_name = item_obj.name if item_obj else "Неизвестный предмет"

        if listing.current_bidder_id:
            # Listing sold to highest bidder
            listing.status = 'sold'
            listing.completed_at = now

            # Mark active bid as 'won'
            db.query(models.AuctionBid).filter(
                models.AuctionBid.listing_id == listing.id,
                models.AuctionBid.status == 'active',
            ).update({"status": "won"}, synchronize_session="fetch")

            # Create storage entry for buyer (item)
            buyer_storage = models.AuctionStorage(
                character_id=listing.current_bidder_id,
                item_id=listing.item_id,
                quantity=listing.quantity,
                enhancement_data=listing.enhancement_data,
                gold_amount=0,
                source='purchase',
                listing_id=listing.id,
            )
            db.add(buyer_storage)

            # FEAT-181: the winning bid leaves the escrow: seller's share -> auction
            # storage, commission -> region (or world) treasury, one operation.
            sale_gold, commission = _post_auction_settlement(
                db, listing, "auction_settlement", [], listing.current_bid,
                {"buyer_character_id": listing.current_bidder_id},
            )

            # Create storage entry for seller (gold)
            seller_storage = models.AuctionStorage(
                character_id=listing.seller_character_id,
                item_id=None,
                quantity=0,
                enhancement_data=None,
                gold_amount=sale_gold,
                source='sale_proceeds',
                listing_id=listing.id,
            )
            db.add(seller_storage)

            # Notify seller
            seller_user_id = _get_user_id_for_character(db, listing.seller_character_id)
            if seller_user_id:
                sold_message = (
                    f"Ваш предмет {item_name} продан за {money_text(db, listing.current_bid)}! "
                    f"После комиссии {AUCTION_COMMISSION_PERCENT}% вы получите {money_text(db, sale_gold)}."
                )
                try:
                    publish_auction_notification(
                        target_user_id=seller_user_id,
                        message=sold_message,
                        ws_type="auction_sold",
                        ws_data={
                            "listing_id": listing.id,
                            "item_name": item_name,
                            "sold_price": listing.current_bid,
                            "commission": commission,
                            "net_gold": sale_gold,
                            "buyer_name": get_character_name(db, listing.current_bidder_id),
                            "message": sold_message,
                        },
                    )
                except Exception as e:
                    logger.warning(f"Failed to notify seller for listing {listing.id}: {e}")

            # Notify buyer
            buyer_user_id = _get_user_id_for_character(db, listing.current_bidder_id)
            if buyer_user_id:
                won_message = (
                    f"Вы выиграли аукцион! {item_name} за {money_text(db, listing.current_bid)}. "
                    f"Заберите предмет у НПС-Аукциониста."
                )
                try:
                    publish_auction_notification(
                        target_user_id=buyer_user_id,
                        message=won_message,
                        ws_type="auction_won",
                        ws_data={
                            "listing_id": listing.id,
                            "item_name": item_name,
                            "winning_bid": listing.current_bid,
                            "message": won_message,
                        },
                    )
                except Exception as e:
                    logger.warning(f"Failed to notify buyer for listing {listing.id}: {e}")
        else:
            # No bids — return item to seller
            listing.status = 'expired'
            listing.completed_at = now

            seller_storage = models.AuctionStorage(
                character_id=listing.seller_character_id,
                item_id=listing.item_id,
                quantity=listing.quantity,
                enhancement_data=listing.enhancement_data,
                gold_amount=0,
                source='expired',
                listing_id=listing.id,
            )
            db.add(seller_storage)

            # Notify seller
            seller_user_id = _get_user_id_for_character(db, listing.seller_character_id)
            if seller_user_id:
                try:
                    publish_auction_notification(
                        target_user_id=seller_user_id,
                        message=f"Лот истёк: {item_name} не продан. Предмет перемещён на склад аукциона.",
                        ws_type="auction_expired",
                        ws_data={
                            "listing_id": listing.id,
                            "item_name": item_name,
                            "message": f"Лот истёк: {item_name} не продан. Предмет перемещён на склад аукциона.",
                        },
                    )
                except Exception as e:
                    logger.warning(f"Failed to notify seller for expired listing {listing.id}: {e}")

    db.commit()
    return len(expired_listings)


# ---------------------------------------------------------------------------
# Auction: Deposit item to auction storage
# ---------------------------------------------------------------------------

def deposit_to_auction_storage(
    db: Session,
    data: schemas.AuctionDepositRequest,
    user_id: int,
) -> dict:
    """
    Deposit an item from character inventory to auction storage.
    Requires NPC auctioneer at location. No pricing — just moves the item.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")
    # FEAT-198: a jailed / guard-stopped / dungeon / unconscious character cannot trade at the auction
    activity_lock.check_not_activity_locked(db, data.character_id)

    # 2. Check battle status
    if is_character_in_battle(db, data.character_id):
        raise HTTPException(status_code=400, detail="Действие заблокировано во время боя")

    # 3. Check NPC auctioneer at location
    auctioneer = check_auctioneer_at_character_location(db, data.character_id)
    if not auctioneer:
        raise HTTPException(status_code=403, detail="Для сдачи предметов нужен НПС-Аукционист")

    # 4. Find the inventory row
    inv_row = db.query(models.CharacterInventory).filter(
        models.CharacterInventory.id == data.inventory_item_id,
        models.CharacterInventory.character_id == data.character_id,
    ).first()
    if not inv_row:
        raise HTTPException(status_code=400, detail="Предмет не найден в инвентаре")

    # 5. Validate quantity
    item_obj = db.query(models.Items).get(inv_row.item_id)
    if not item_obj:
        raise HTTPException(status_code=400, detail="Предмет не найден")
    # FEAT-211: stolen caravan bales are sold only to a fence
    if item_obj.is_stolen:
        raise HTTPException(status_code=400, detail="Краденое нельзя выставить на аукцион")
    if data.quantity < 1:
        raise HTTPException(status_code=400, detail="Количество должно быть не менее 1")
    if data.quantity > inv_row.quantity:
        raise HTTPException(status_code=400, detail="Недостаточно предметов в инвентаре")

    # 6. Check item is not equipped
    equipped = db.query(models.EquipmentSlot).filter(
        models.EquipmentSlot.character_id == data.character_id,
        models.EquipmentSlot.item_id == inv_row.item_id,
        models.EquipmentSlot.item_id.isnot(None),
    ).first()
    if equipped:
        raise HTTPException(status_code=400, detail="Нельзя сдать экипированный предмет")

    # 7. Snapshot enhancement data from the inventory row
    enhancement_data = None
    has_enhancements = (
        (inv_row.enhancement_points_spent and inv_row.enhancement_points_spent > 0)
        or inv_row.enhancement_bonuses
        or inv_row.socketed_gems
        or (inv_row.current_durability is not None)
        or (inv_row.is_identified is not None and not inv_row.is_identified)
    )
    if has_enhancements:
        try:
            enhancement_data = json.dumps({
                "enhancement_points_spent": inv_row.enhancement_points_spent or 0,
                "enhancement_bonuses": json.loads(inv_row.enhancement_bonuses) if inv_row.enhancement_bonuses else None,
                "socketed_gems": json.loads(inv_row.socketed_gems) if inv_row.socketed_gems else None,
                "current_durability": inv_row.current_durability,
                "is_identified": inv_row.is_identified if inv_row.is_identified is not None else True,
            })
        except (json.JSONDecodeError, TypeError):
            enhancement_data = None

    # 8. Remove item from inventory
    if inv_row.quantity <= data.quantity:
        db.delete(inv_row)
    else:
        inv_row.quantity -= data.quantity
    db.flush()

    # 9. Create auction storage entry
    storage_entry = models.AuctionStorage(
        character_id=data.character_id,
        item_id=item_obj.id,
        quantity=data.quantity,
        enhancement_data=enhancement_data,
        gold_amount=0,
        source='deposit',
        listing_id=None,
        created_at=datetime.utcnow(),
    )
    db.add(storage_entry)
    db.commit()
    db.refresh(storage_entry)

    return {
        "storage_id": storage_entry.id,
        "item_name": item_obj.name,
        "quantity": data.quantity,
        "message": "Предмет помещён на склад аукциона",
    }


# ---------------------------------------------------------------------------
# Auction: Create listing (from storage)
# ---------------------------------------------------------------------------

def create_auction_listing(
    db: Session,
    data: schemas.AuctionCreateListingRequest,
    user_id: int,
) -> dict:
    """
    Create a new auction listing from an auction storage entry.
    Validates ownership, listing limit, prices.
    Reads item data from storage, deletes the storage entry, creates listing.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")
    # FEAT-198: a jailed / guard-stopped / dungeon / unconscious character cannot trade at the auction
    activity_lock.check_not_activity_locked(db, data.character_id)

    # 2. Check battle status
    if is_character_in_battle(db, data.character_id):
        raise HTTPException(status_code=400, detail="Действие заблокировано во время боя")

    # 3. Check listing limit (max 5)
    active_count = db.query(func.count(models.AuctionListing.id)).filter(
        models.AuctionListing.seller_character_id == data.character_id,
        models.AuctionListing.status == 'active',
    ).scalar() or 0
    if active_count >= AUCTION_MAX_LISTINGS:
        raise HTTPException(status_code=400, detail="Достигнут лимит в 5 лотов")

    # 4. Validate prices
    if data.start_price <= 0:
        raise HTTPException(status_code=400, detail="Начальная цена должна быть больше 0")
    if data.buyout_price is not None and data.buyout_price <= data.start_price:
        raise HTTPException(status_code=400, detail="Цена выкупа должна быть больше начальной цены")

    # 5. Find the storage entry
    storage_entry = db.query(models.AuctionStorage).filter(
        models.AuctionStorage.id == data.storage_id,
        models.AuctionStorage.character_id == data.character_id,
    ).first()
    if not storage_entry:
        raise HTTPException(status_code=400, detail="Запись не найдена на складе аукциона")
    if not storage_entry.item_id:
        raise HTTPException(status_code=400, detail="Эта запись склада не содержит предмета")

    # 6. Get item info
    item_obj = db.query(models.Items).get(storage_entry.item_id)
    if not item_obj:
        raise HTTPException(status_code=400, detail="Предмет не найден")

    quantity = storage_entry.quantity
    enhancement_data = storage_entry.enhancement_data

    # FEAT-181: remember where the listing is put up — its commission goes to this
    # region's treasury. The seller stands at the auctioneer's location.
    location_row = db.execute(
        text("SELECT current_location_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id},
    ).fetchone()
    listing_location_id = int(location_row[0]) if location_row and location_row[0] else None
    listing_region_id, _country_id = econ_ledger.resolve_location(db, listing_location_id)

    # 7. Delete the storage entry
    db.delete(storage_entry)
    db.flush()

    # 8. Create listing
    now = datetime.utcnow()
    listing = models.AuctionListing(
        seller_character_id=data.character_id,
        item_id=item_obj.id,
        quantity=quantity,
        enhancement_data=enhancement_data,
        start_price=data.start_price,
        buyout_price=data.buyout_price,
        current_bid=0,
        current_bidder_id=None,
        status='active',
        created_at=now,
        expires_at=now + timedelta(hours=AUCTION_DURATION_HOURS),
        location_id=listing_location_id,
        region_id=listing_region_id,
    )
    db.add(listing)
    db.commit()
    db.refresh(listing)

    return {
        "listing_id": listing.id,
        "item_name": item_obj.name,
        "quantity": quantity,
        "start_price": data.start_price,
        "buyout_price": data.buyout_price,
        "expires_at": listing.expires_at.isoformat(),
        "active_listing_count": active_count + 1,
        "message": "Предмет выставлен на аукцион",
    }


# ---------------------------------------------------------------------------
# Auction: Place bid
# ---------------------------------------------------------------------------

def place_bid(
    db: Session,
    listing_id: int,
    data: schemas.AuctionBidRequest,
    user_id: int,
) -> dict:
    """
    Place a bid on an auction listing.
    Uses SELECT FOR UPDATE to prevent race conditions.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")
    # FEAT-198: a jailed / guard-stopped / dungeon / unconscious character cannot trade at the auction
    activity_lock.check_not_activity_locked(db, data.character_id)

    # 2. Check battle status
    if is_character_in_battle(db, data.character_id):
        raise HTTPException(status_code=400, detail="Действие заблокировано во время боя")

    # 3. Lock and fetch listing
    listing = db.query(models.AuctionListing).filter(
        models.AuctionListing.id == listing_id,
    ).with_for_update().first()
    if not listing:
        raise HTTPException(status_code=404, detail="Лот не найден")

    # 4. Check listing is active and not expired
    now = datetime.utcnow()
    if listing.status != 'active':
        raise HTTPException(status_code=400, detail="Лот не активен")
    if listing.expires_at <= now:
        raise HTTPException(status_code=400, detail="Лот истёк")

    # 5. Cannot bid on own listing
    if listing.seller_character_id == data.character_id:
        raise HTTPException(status_code=400, detail="Нельзя делать ставку на свой лот")
    # FEAT-239: nor on a lot of another character of the same account
    if account_links.characters_share_account(db, listing.seller_character_id, data.character_id):
        raise HTTPException(status_code=403, detail=account_links.AUCTION_MESSAGE)

    # 6. Amount checks
    if data.amount < listing.start_price:
        raise HTTPException(
            status_code=400,
            detail=f"Ставка должна быть не менее начальной цены ({money_text(db, listing.start_price)})"
        )
    if listing.current_bid > 0 and data.amount <= listing.current_bid:
        raise HTTPException(
            status_code=400,
            detail=f"Ставка должна быть выше текущей ({money_text(db, listing.current_bid)})"
        )
    if listing.buyout_price and data.amount >= listing.buyout_price:
        raise HTTPException(
            status_code=400,
            detail="Ставка не может быть равна или выше цены выкупа. Используйте выкуп."
        )

    # 7. Money (FEAT-181): one `auction_bid` operation — bidder -> escrow, and the
    #    previous winning bid escrow -> previous bidder (refund). Conditional debit.
    old_bidder_id = listing.current_bidder_id
    old_bid_amount = listing.current_bid
    legs = [Leg(AccountRef.character(data.character_id), AccountRef.escrow(), data.amount)]
    if old_bidder_id:
        legs.append(Leg(AccountRef.escrow(), AccountRef.character(old_bidder_id), old_bid_amount, "refund"))
    try:
        econ_ledger.post_operation(
            db,
            op_type="auction_bid",
            legs=legs,
            source_service=ECON_SOURCE_SERVICE,
            location_id=listing.location_id,
            region_id=listing.region_id,
            metadata={"listing_id": listing.id, "item_id": listing.item_id, "bid_amount": data.amount,
                      "refunded_character_id": old_bidder_id,
                      "refunded_amount": old_bid_amount if old_bidder_id else 0},
        )
    except InsufficientFunds:
        detail = not_enough_money_message(db)
        db.rollback()
        raise HTTPException(status_code=400, detail=detail)
    except EconomyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Недопустимая сумма ставки")

    # 8. Previous bidder: mark the bid outbid and notify
    if old_bidder_id:
        db.query(models.AuctionBid).filter(
            models.AuctionBid.listing_id == listing_id,
            models.AuctionBid.status == 'active',
        ).update({"status": "outbid"}, synchronize_session="fetch")

        item_obj = db.query(models.Items).get(listing.item_id)
        item_name = item_obj.name if item_obj else "Неизвестный предмет"
        old_bidder_user_id = _get_user_id_for_character(db, old_bidder_id)
        if old_bidder_user_id:
            outbid_message = (
                f"Вас перебили на аукционе! Лот: {item_name}. "
                f"Новая ставка: {money_text(db, data.amount)}. "
                f"Ваши {money_text(db, old_bid_amount)} возвращены."
            )
            try:
                publish_auction_notification(
                    target_user_id=old_bidder_user_id,
                    message=outbid_message,
                    ws_type="auction_outbid",
                    ws_data={
                        "listing_id": listing.id,
                        "item_name": item_name,
                        "new_bid_amount": data.amount,
                        "refunded_amount": old_bid_amount,
                        "message": outbid_message,
                    },
                )
            except Exception as e:
                logger.warning(f"Failed to notify outbid for listing {listing.id}: {e}")

    # 9. Create bid row
    bid = models.AuctionBid(
        listing_id=listing.id,
        bidder_character_id=data.character_id,
        amount=data.amount,
        status='active',
    )
    db.add(bid)

    # 10. Update listing
    listing.current_bid = data.amount
    listing.current_bidder_id = data.character_id
    db.commit()
    db.refresh(bid)

    # Get new gold balance
    new_balance = get_character_gold(db, data.character_id)

    return {
        "listing_id": listing.id,
        "bid_id": bid.id,
        "amount": data.amount,
        "new_gold_balance": new_balance,
        "message": "Ставка принята",
    }


# ---------------------------------------------------------------------------
# Auction: Execute buyout
# ---------------------------------------------------------------------------

def execute_buyout(
    db: Session,
    listing_id: int,
    data: schemas.AuctionBuyoutRequest,
    user_id: int,
) -> dict:
    """
    Instantly buy out an auction listing at the buyout price.
    Uses SELECT FOR UPDATE to prevent race conditions.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")
    # FEAT-198: a jailed / guard-stopped / dungeon / unconscious character cannot trade at the auction
    activity_lock.check_not_activity_locked(db, data.character_id)

    # 2. Check battle status
    if is_character_in_battle(db, data.character_id):
        raise HTTPException(status_code=400, detail="Действие заблокировано во время боя")

    # 3. Lock and fetch listing
    listing = db.query(models.AuctionListing).filter(
        models.AuctionListing.id == listing_id,
    ).with_for_update().first()
    if not listing:
        raise HTTPException(status_code=404, detail="Лот не найден")

    # 4. Check listing active and not expired
    now = datetime.utcnow()
    if listing.status != 'active':
        raise HTTPException(status_code=400, detail="Лот не активен")
    if listing.expires_at <= now:
        raise HTTPException(status_code=400, detail="Лот истёк")

    # 5. Check buyout price exists
    if not listing.buyout_price:
        raise HTTPException(status_code=400, detail="У этого лота нет цены выкупа")

    # 6. Cannot buy own listing
    if listing.seller_character_id == data.character_id:
        raise HTTPException(status_code=400, detail="Нельзя выкупить свой лот")
    # FEAT-239: nor on a lot of another character of the same account
    if account_links.characters_share_account(db, listing.seller_character_id, data.character_id):
        raise HTTPException(status_code=403, detail=account_links.AUCTION_MESSAGE)

    buyout_price = listing.buyout_price

    # 7. Money (FEAT-181): one `auction_buyout` operation — buyer -> escrow (price),
    #    escrow -> previous bidder (refund), escrow -> auction storage (seller's 95 %),
    #    escrow -> region/world treasury (5 % commission, taxed). Conditional debit.
    old_bidder_id = listing.current_bidder_id
    old_bid_amount = listing.current_bid
    payment_legs = [Leg(AccountRef.character(data.character_id), AccountRef.escrow(), buyout_price)]
    if old_bidder_id:
        payment_legs.append(
            Leg(AccountRef.escrow(), AccountRef.character(old_bidder_id), old_bid_amount, "refund")
        )
    try:
        sale_gold, commission = _post_auction_settlement(
            db, listing, "auction_buyout", payment_legs, buyout_price,
            {"buyer_character_id": data.character_id, "refunded_character_id": old_bidder_id,
             "refunded_amount": old_bid_amount if old_bidder_id else 0},
        )
    except InsufficientFunds:
        detail = not_enough_money_message(db)
        db.rollback()
        raise HTTPException(status_code=400, detail=detail)
    except DuplicateOperation:
        db.rollback()
        raise HTTPException(status_code=400, detail="Лот не активен")
    except EconomyError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Недопустимая сумма выкупа")

    # 8. Previous bidder: mark the bid outbid and notify
    if old_bidder_id:
        db.query(models.AuctionBid).filter(
            models.AuctionBid.listing_id == listing_id,
            models.AuctionBid.status == 'active',
        ).update({"status": "outbid"}, synchronize_session="fetch")

        item_obj = db.query(models.Items).get(listing.item_id)
        item_name = item_obj.name if item_obj else "Неизвестный предмет"
        old_bidder_user_id = _get_user_id_for_character(db, old_bidder_id)
        if old_bidder_user_id:
            outbid_message = (
                f"Лот {item_name} был выкуплен. "
                f"Ваши {money_text(db, old_bid_amount)} возвращены."
            )
            try:
                publish_auction_notification(
                    target_user_id=old_bidder_user_id,
                    message=outbid_message,
                    ws_type="auction_outbid",
                    ws_data={
                        "listing_id": listing.id,
                        "item_name": item_name,
                        "new_bid_amount": buyout_price,
                        "refunded_amount": old_bid_amount,
                        "message": outbid_message,
                    },
                )
            except Exception as e:
                logger.warning(f"Failed to notify outbid for buyout on listing {listing.id}: {e}")

    # 9. Update listing
    listing.status = 'sold'
    listing.current_bid = buyout_price
    listing.current_bidder_id = data.character_id
    listing.completed_at = now

    # 10. Create winning bid row
    bid = models.AuctionBid(
        listing_id=listing.id,
        bidder_character_id=data.character_id,
        amount=buyout_price,
        status='won',
    )
    db.add(bid)

    # 11. Create storage entry for buyer (item)
    buyer_storage = models.AuctionStorage(
        character_id=data.character_id,
        item_id=listing.item_id,
        quantity=listing.quantity,
        enhancement_data=listing.enhancement_data,
        gold_amount=0,
        source='purchase',
        listing_id=listing.id,
    )
    db.add(buyer_storage)

    # 12. Storage for seller (gold; the money itself was posted in step 7)
    seller_storage = models.AuctionStorage(
        character_id=listing.seller_character_id,
        item_id=None,
        quantity=0,
        enhancement_data=None,
        gold_amount=sale_gold,
        source='sale_proceeds',
        listing_id=listing.id,
    )
    db.add(seller_storage)
    db.commit()

    # 13. Notify seller
    item_obj = db.query(models.Items).get(listing.item_id)
    item_name = item_obj.name if item_obj else "Неизвестный предмет"
    seller_user_id = _get_user_id_for_character(db, listing.seller_character_id)
    if seller_user_id:
        sold_message = (
            f"Ваш предмет {item_name} выкуплен за {money_text(db, buyout_price)}! "
            f"После комиссии {AUCTION_COMMISSION_PERCENT}% вы получите {money_text(db, sale_gold)}."
        )
        try:
            publish_auction_notification(
                target_user_id=seller_user_id,
                message=sold_message,
                ws_type="auction_sold",
                ws_data={
                    "listing_id": listing.id,
                    "item_name": item_name,
                    "sold_price": buyout_price,
                    "commission": commission,
                    "net_gold": sale_gold,
                    "buyer_name": get_character_name(db, data.character_id),
                    "message": sold_message,
                },
            )
        except Exception as e:
            logger.warning(f"Failed to notify seller for buyout on listing {listing.id}: {e}")

    new_balance = get_character_gold(db, data.character_id)

    return {
        "listing_id": listing.id,
        "amount": buyout_price,
        "new_gold_balance": new_balance,
        "message": "Предмет выкуплен",
    }


# ---------------------------------------------------------------------------
# Auction: Cancel listing
# ---------------------------------------------------------------------------

def cancel_listing(
    db: Session,
    listing_id: int,
    data: schemas.AuctionCancelRequest,
    user_id: int,
) -> dict:
    """
    Cancel an active auction listing.
    Requires seller to be at a location with an auctioneer NPC.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")

    # 2. Fetch listing
    listing = db.query(models.AuctionListing).filter(
        models.AuctionListing.id == listing_id,
    ).with_for_update().first()
    if not listing:
        raise HTTPException(status_code=404, detail="Лот не найден")

    # 4. Check seller
    if listing.seller_character_id != data.character_id:
        raise HTTPException(status_code=403, detail="Вы можете отменять только свои лоты")

    # 5. Check status
    if listing.status != 'active':
        raise HTTPException(status_code=400, detail="Лот не активен")

    now = datetime.utcnow()

    # 6. Refund current bidder (if any): escrow -> bidder (FEAT-181)
    if listing.current_bidder_id:
        econ_ledger.post_operation(
            db,
            op_type="auction_refund",
            legs=[Leg(AccountRef.escrow(), AccountRef.character(listing.current_bidder_id),
                      listing.current_bid, "refund")],
            source_service=ECON_SOURCE_SERVICE,
            location_id=listing.location_id,
            region_id=listing.region_id,
            metadata={"listing_id": listing.id, "item_id": listing.item_id, "reason": "cancelled_by_seller"},
            idempotency_key=f"auction_refund:cancel:{listing.id}",
        )
        db.query(models.AuctionBid).filter(
            models.AuctionBid.listing_id == listing_id,
            models.AuctionBid.status == 'active',
        ).update({"status": "refunded"}, synchronize_session="fetch")

        # Notify bidder
        item_obj = db.query(models.Items).get(listing.item_id)
        item_name = item_obj.name if item_obj else "Неизвестный предмет"
        bidder_user_id = _get_user_id_for_character(db, listing.current_bidder_id)
        if bidder_user_id:
            cancel_message = (
                f"Лот отменён продавцом: {item_name}. "
                f"Ваши {money_text(db, listing.current_bid)} возвращены."
            )
            try:
                publish_auction_notification(
                    target_user_id=bidder_user_id,
                    message=cancel_message,
                    ws_type="auction_outbid",
                    ws_data={
                        "listing_id": listing.id,
                        "item_name": item_name,
                        "new_bid_amount": 0,
                        "refunded_amount": listing.current_bid,
                        "message": cancel_message,
                    },
                )
            except Exception as e:
                logger.warning(f"Failed to notify bidder for cancel on listing {listing.id}: {e}")

    # 7. Update listing
    listing.status = 'cancelled'
    listing.completed_at = now

    # 8. Create storage entry for seller (item returned)
    seller_storage = models.AuctionStorage(
        character_id=listing.seller_character_id,
        item_id=listing.item_id,
        quantity=listing.quantity,
        enhancement_data=listing.enhancement_data,
        gold_amount=0,
        source='cancelled',
        listing_id=listing.id,
    )
    db.add(seller_storage)
    db.commit()

    return {
        "listing_id": listing.id,
        "message": "Лот отменён, предмет перемещён на склад аукциона",
    }


# ---------------------------------------------------------------------------
# Auction: Get storage
# ---------------------------------------------------------------------------

def get_auction_storage(
    db: Session,
    character_id: int,
    user_id: int,
) -> dict:
    """
    Get auction storage items for a character.
    Viewable from anywhere (no NPC check required).
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")

    # 2. Fetch storage entries
    storage_entries = db.query(models.AuctionStorage).filter(
        models.AuctionStorage.character_id == character_id,
    ).order_by(models.AuctionStorage.created_at.desc()).all()

    items = []
    total_gold = 0
    for entry in storage_entries:
        item_info = None
        if entry.item_id:
            item_obj = db.query(models.Items).get(entry.item_id)
            if item_obj:
                item_info = {
                    "id": item_obj.id,
                    "name": item_obj.name,
                    "image": item_obj.image,
                    "full_image": item_obj.full_image,
                    "item_type": item_obj.item_type,
                    "item_rarity": item_obj.item_rarity,
                    "item_level": item_obj.item_level,
                    "weapon_subclass": item_obj.weapon_subclass,
                    "armor_subclass": item_obj.armor_subclass,
                    "primary_damage_type": item_obj.primary_damage_type,  # FEAT-273
                    "recipe_result_image": item_obj.recipe_result_image,  # FEAT-280
                    "recipe_result_name": item_obj.recipe_result_name,
                }

        enhancement_data = None
        if entry.enhancement_data:
            try:
                enhancement_data = json.loads(entry.enhancement_data)
            except (json.JSONDecodeError, TypeError):
                enhancement_data = None

        total_gold += entry.gold_amount

        items.append({
            "id": entry.id,
            "item": item_info,
            "quantity": entry.quantity,
            "enhancement_data": enhancement_data,
            "gold_amount": entry.gold_amount,
            "source": entry.source,
            "created_at": entry.created_at.isoformat() if entry.created_at else "",
        })

    return {
        "items": items,
        "total_gold": total_gold,
    }


# ---------------------------------------------------------------------------
# Auction: Claim from storage
# ---------------------------------------------------------------------------

def claim_from_storage(
    db: Session,
    data: schemas.AuctionClaimRequest,
    user_id: int,
) -> dict:
    """
    Claim items and/or gold from auction storage.
    Requires character to be at a location with auctioneer NPC.
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": data.character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")
    # FEAT-198: a jailed / guard-stopped / dungeon / unconscious character cannot trade at the auction
    activity_lock.check_not_activity_locked(db, data.character_id)

    # 2. Check NPC auctioneer at location
    auctioneer = check_auctioneer_at_character_location(db, data.character_id)
    if not auctioneer:
        raise HTTPException(status_code=403, detail="Для получения предметов нужен НПС-Аукционист")

    # 3. Fetch and lock storage entries (a concurrent second claim waits, then finds nothing)
    storage_entries = db.query(models.AuctionStorage).filter(
        models.AuctionStorage.id.in_(data.storage_ids),
        models.AuctionStorage.character_id == data.character_id,
    ).order_by(models.AuctionStorage.id).with_for_update().all()
    if not storage_entries:
        raise HTTPException(status_code=404, detail="Предметы на складе не найдены")

    claimed_items = 0
    claimed_gold = 0
    gold_entries = []

    for entry in storage_entries:
        if entry.item_id and entry.quantity > 0:
            # Add item to inventory
            # Check if enhancement_data needs to be restored
            enhancement_snapshot = None
            if entry.enhancement_data:
                try:
                    enhancement_snapshot = json.loads(entry.enhancement_data)
                except (json.JSONDecodeError, TypeError):
                    enhancement_snapshot = None

            if enhancement_snapshot:
                # Create inventory row directly with enhancement data preserved
                inv_row = models.CharacterInventory(
                    character_id=data.character_id,
                    item_id=entry.item_id,
                    quantity=entry.quantity,
                    is_identified=enhancement_snapshot.get("is_identified", True),
                    enhancement_points_spent=enhancement_snapshot.get("enhancement_points_spent", 0),
                    enhancement_bonuses=(
                        json.dumps(enhancement_snapshot["enhancement_bonuses"])
                        if enhancement_snapshot.get("enhancement_bonuses") else None
                    ),
                    socketed_gems=(
                        json.dumps(enhancement_snapshot["socketed_gems"])
                        if enhancement_snapshot.get("socketed_gems") else None
                    ),
                    current_durability=enhancement_snapshot.get("current_durability"),
                )
                db.add(inv_row)
            else:
                # Plain item, use standard add function
                _add_items_to_inventory(db, data.character_id, entry.item_id, entry.quantity)

            claimed_items += 1

        if entry.gold_amount > 0:
            claimed_gold += entry.gold_amount
            gold_entries.append({"storage_id": entry.id, "listing_id": entry.listing_id,
                                 "gold_amount": entry.gold_amount})

        # Delete storage entry
        db.delete(entry)

    # FEAT-181: sale proceeds leave the auction storage account, one operation
    if claimed_gold > 0:
        econ_ledger.post_operation(
            db,
            op_type="auction_claim",
            legs=[Leg(AccountRef.storage(), AccountRef.character(data.character_id), claimed_gold)],
            source_service=ECON_SOURCE_SERVICE,
            location_id=auctioneer.get("location_id"),
            metadata={"entries": gold_entries},
        )

    gold_label = currency_genitive(db)
    db.commit()

    new_balance = get_character_gold(db, data.character_id)

    return {
        "claimed_items": claimed_items,
        "claimed_gold": claimed_gold,
        "new_gold_balance": new_balance,
        "message": f"Получено предметов: {claimed_items}, {gold_label}: {claimed_gold}",
    }


# ---------------------------------------------------------------------------
# Auction: Get my listings
# ---------------------------------------------------------------------------

def get_my_listings(
    db: Session,
    character_id: int,
    user_id: int,
) -> dict:
    """
    Get active and completed listings for a character.
    Returns active listings and last 20 completed (sold/expired/cancelled).
    """
    from fastapi import HTTPException

    # 1. Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")

    # Run lazy expiration first
    expire_stale_listings(db)

    # Active listings
    active_listings = db.query(models.AuctionListing).filter(
        models.AuctionListing.seller_character_id == character_id,
        models.AuctionListing.status == 'active',
    ).order_by(models.AuctionListing.created_at.desc()).all()

    # Completed listings (last 20)
    completed_listings = db.query(models.AuctionListing).filter(
        models.AuctionListing.seller_character_id == character_id,
        models.AuctionListing.status.in_(['sold', 'expired', 'cancelled']),
    ).order_by(models.AuctionListing.completed_at.desc()).limit(20).all()

    return {
        "active": [_build_listing_response(db, l) for l in active_listings],
        "completed": [_build_listing_response(db, l) for l in completed_listings],
    }


# ---------------------------------------------------------------------------
# Auction: Get listings page (browse)
# ---------------------------------------------------------------------------

def get_listings_page(
    db: Session,
    page: int = 1,
    per_page: int = 20,
    item_type: Optional[str] = None,
    rarity: Optional[str] = None,
    sort: str = "time_asc",
    search: Optional[str] = None,
) -> dict:
    """
    Browse auction listings with filtering, sorting, and pagination.
    Runs lazy expiration first.
    """
    # Run lazy expiration
    expire_stale_listings(db)

    # Base query: only active listings
    query = db.query(models.AuctionListing).filter(
        models.AuctionListing.status == 'active',
    )

    # Determine if we need a join with Items table
    needs_join = bool(item_type or rarity or search or sort in ("name_asc", "name_desc"))
    if needs_join:
        query = query.join(models.Items, models.AuctionListing.item_id == models.Items.id)

    if item_type:
        query = query.filter(models.Items.item_type == item_type)

    if rarity:
        query = query.filter(models.Items.item_rarity == rarity)

    if search:
        query = query.filter(models.Items.name.ilike(f"%{search}%"))

    # Total count
    total = query.count()

    # Sorting
    if sort == "price_asc":
        query = query.order_by(models.AuctionListing.current_bid.asc(), models.AuctionListing.start_price.asc())
    elif sort == "price_desc":
        query = query.order_by(models.AuctionListing.current_bid.desc(), models.AuctionListing.start_price.desc())
    elif sort == "time_asc":
        query = query.order_by(models.AuctionListing.expires_at.asc())
    elif sort == "time_desc":
        query = query.order_by(models.AuctionListing.expires_at.desc())
    elif sort == "name_asc":
        query = query.order_by(models.Items.name.asc())
    elif sort == "name_desc":
        query = query.order_by(models.Items.name.desc())
    else:
        query = query.order_by(models.AuctionListing.expires_at.asc())

    # Pagination
    per_page = max(1, min(per_page, 50))
    page = max(1, page)
    offset = (page - 1) * per_page
    listings = query.offset(offset).limit(per_page).all()

    return {
        "listings": [_build_listing_response(db, l) for l in listings],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


# ---------------------------------------------------------------------------
# Auction: Get single listing
# ---------------------------------------------------------------------------

def get_single_listing(db: Session, listing_id: int) -> Optional[dict]:
    """Get a single listing by ID. Returns None if not found."""
    # Run lazy expiration for this listing
    expire_stale_listings(db)

    listing = db.query(models.AuctionListing).filter(
        models.AuctionListing.id == listing_id,
    ).first()
    if not listing:
        return None

    return _build_listing_response(db, listing)


# ---------------------------------------------------------------------------
# Auction: Check auctioneer endpoint
# ---------------------------------------------------------------------------

def check_auctioneer_endpoint(
    db: Session,
    character_id: int,
    user_id: int,
) -> dict:
    """
    Check if there's an auctioneer NPC at the character's location.
    For the check-auctioneer endpoint.
    """
    from fastapi import HTTPException

    # Verify ownership
    char_row = db.execute(
        text("SELECT user_id FROM characters WHERE id = :cid"),
        {"cid": character_id}
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")
    if char_row[0] != user_id:
        raise HTTPException(status_code=403, detail="Вы можете управлять только своими персонажами")

    auctioneer = check_auctioneer_at_character_location(db, character_id)

    return {
        "has_auctioneer": auctioneer is not None,
        "auctioneer_name": auctioneer["name"] if auctioneer else None,
    }


# ---------------------------------------------------------------------------
# Gathering skills (FEAT-128)
# ---------------------------------------------------------------------------

# Default per-character inventory capacity. The codebase has no explicit
# per-character max-slot column today, so we use a conservative default that
# can be overridden later via config/settings if needed.
DEFAULT_INVENTORY_MAX_SLOTS = 50


def get_inventory_max_slots(db: Session, character_id: int) -> int:
    """Return the maximum number of inventory rows (slots) a character can hold.

    Currently a constant default. If a per-character or per-config capacity is
    introduced in the future, this is the single hook to update.
    """
    return DEFAULT_INVENTORY_MAX_SLOTS


def get_inventory_free_slots(db: Session, character_id: int) -> Tuple[int, bool]:
    """Return (free_slot_count, is_full) for the given character.

    A "slot" is a row in character_inventory. Stack space inside an existing
    row does not count as a free slot here — this is a coarse pre-flight
    check used by gather-start to bail out early when the inventory cannot
    accept any new distinct item type.
    """
    used = db.query(models.CharacterInventory).filter(
        models.CharacterInventory.character_id == character_id,
    ).count()
    max_slots = get_inventory_max_slots(db, character_id)
    free = max(0, max_slots - used)
    return free, free == 0


def get_or_create_character_gathering_skills(
    db: Session, character_id: int
) -> List[Tuple[models.GatheringSkill, models.CharacterGatheringSkill]]:
    """Return (skill, progress) pairs for all gathering skills for character.

    Lazy-creates `character_gathering_skills` rows with rank=1, xp=0 if they
    don't exist yet. Designed to be O(1-2) queries (no N+1).
    """
    # 1) Load all skills with their ranks (eager).
    skills = (
        db.query(models.GatheringSkill)
        .options(joinedload(models.GatheringSkill.ranks))
        .order_by(models.GatheringSkill.id.asc())
        .all()
    )

    # 2) Load existing progress rows for this character in one query.
    progress_rows = db.query(models.CharacterGatheringSkill).filter(
        models.CharacterGatheringSkill.character_id == character_id,
    ).all()
    progress_by_skill = {p.skill_id: p for p in progress_rows}

    # 3) For any missing skill, create a default row.
    created = False
    for skill in skills:
        if skill.id not in progress_by_skill:
            new_progress = models.CharacterGatheringSkill(
                character_id=character_id,
                skill_id=skill.id,
                current_rank=1,
                experience=0,
                experience_total=0,
            )
            db.add(new_progress)
            progress_by_skill[skill.id] = new_progress
            created = True

    if created:
        db.commit()
        # Refresh to populate ids/timestamps if needed
        for p in progress_by_skill.values():
            try:
                db.refresh(p)
            except Exception:
                # newly-created rows may not need refresh; defensive
                pass

    return [(skill, progress_by_skill[skill.id]) for skill in skills]


def _rank_by_number(skill: models.GatheringSkill, rank_number: int) -> Optional[models.GatheringSkillRank]:
    """Find the rank row for a given rank_number on a loaded skill (with ranks)."""
    for r in skill.ranks:
        if r.rank_number == rank_number:
            return r
    return None


def build_gathering_skills_response(
    db: Session, character_id: int
) -> dict:
    """Compose the GET /inventory/characters/{cid}/gathering-skills payload."""
    pairs = get_or_create_character_gathering_skills(db, character_id)

    skills_out: List[dict] = []
    for skill, progress in pairs:
        current_rank_row = _rank_by_number(skill, progress.current_rank)
        current_bonuses = {
            "double_chance_bonus": (
                current_rank_row.double_chance_bonus if current_rank_row else 0.0
            ),
            "speed_bonus_pct": (
                current_rank_row.speed_bonus_pct if current_rank_row else 0.0
            ),
            "stamina_bonus_pct": (
                current_rank_row.stamina_bonus_pct if current_rank_row else 0.0
            ),
        }

        next_rank_number = progress.current_rank + 1
        is_max_rank = progress.current_rank >= skill.max_rank
        next_rank_row = None if is_max_rank else _rank_by_number(skill, next_rank_number)

        next_rank_payload = None
        next_bonuses_payload = None
        experience_to_next = None
        if next_rank_row is not None:
            next_rank_payload = {
                "rank_number": next_rank_row.rank_number,
                "required_experience": next_rank_row.required_experience,
                "double_chance_bonus": next_rank_row.double_chance_bonus,
                "speed_bonus_pct": next_rank_row.speed_bonus_pct,
                "stamina_bonus_pct": next_rank_row.stamina_bonus_pct,
            }
            next_bonuses_payload = {
                "double_chance_bonus": next_rank_row.double_chance_bonus,
                "speed_bonus_pct": next_rank_row.speed_bonus_pct,
                "stamina_bonus_pct": next_rank_row.stamina_bonus_pct,
            }
            experience_to_next = max(
                0,
                next_rank_row.required_experience - progress.experience,
            )

        skills_out.append({
            "skill_id": skill.id,
            "slug": skill.slug,
            "name": skill.name,
            "category": skill.category,
            "current_rank": progress.current_rank,
            "experience": progress.experience,
            "experience_total": progress.experience_total,
            "is_max_rank": is_max_rank,
            "current_rank_bonuses": current_bonuses,
            "next_rank": next_rank_payload,
            "next_rank_bonuses": next_bonuses_payload,
            "experience_to_next": experience_to_next,
        })

    return {
        "character_id": character_id,
        "skills": skills_out,
    }


def _add_items_with_capacity(
    db: Session,
    character_id: int,
    item_id: int,
    quantity: int,
) -> int:
    """Add up to `quantity` units of `item_id` to a character's inventory,
    respecting stack sizes AND the character's free-slot budget.

    Returns the number of units actually added (0..quantity).

    Locks behaviour:
      - The caller is expected to already hold a row-lock on the target
        `character_inventory` rows for this character (FOR UPDATE) so that
        the slot count read here is consistent.
      - This function appends new rows OR adds to existing stacks; it never
        creates a new stack if doing so would exceed `max_slots`.

    Note: only same-item rows are explicitly locked; the slot-count itself is
    not strictly serializable, but the locations-service start-time pre-flight
    plus this last-minute capacity check is consistent with how other actions
    in this service handle inventory capacity.
    """
    if quantity <= 0:
        return 0

    item_obj = db.query(models.Items).filter(models.Items.id == item_id).first()
    if not item_obj:
        return 0
    max_stack = max(1, int(item_obj.max_stack_size or 1))

    remaining = quantity
    added = 0

    # 1) Top up existing same-item stacks (locked by caller for this char).
    existing = (
        db.query(models.CharacterInventory)
        .filter(
            models.CharacterInventory.character_id == character_id,
            models.CharacterInventory.item_id == item_id,
            models.CharacterInventory.quantity < max_stack,
        )
        .with_for_update()
        .all()
    )
    for slot in existing:
        if remaining <= 0:
            break
        space = max_stack - int(slot.quantity)
        if space <= 0:
            continue
        to_add = min(space, remaining)
        slot.quantity = int(slot.quantity) + to_add
        remaining -= to_add
        added += to_add

    if remaining <= 0:
        db.flush()
        return added

    # 2) Need new rows — check free-slot budget.
    used_slots = (
        db.query(models.CharacterInventory)
        .filter(models.CharacterInventory.character_id == character_id)
        .count()
    )
    max_slots = get_inventory_max_slots(db, character_id)
    free_slots = max(0, max_slots - used_slots)

    while remaining > 0 and free_slots > 0:
        to_add = min(remaining, max_stack)
        new_slot = models.CharacterInventory(
            character_id=character_id,
            item_id=item_id,
            quantity=to_add,
        )
        db.add(new_slot)
        remaining -= to_add
        added += to_add
        free_slots -= 1

    db.flush()
    return added


def _scale_down(value: int, numerator: int, denominator: int) -> int:
    """Scale `value` by `numerator/denominator` using floor (round half-down).

    Used to prorate XP and tool durability when only a fraction of the requested
    resources actually fit into the inventory.
    """
    if denominator <= 0:
        return 0
    if numerator <= 0:
        return 0
    if numerator >= denominator:
        return value
    # math.floor of (value * num / den) with integer arithmetic:
    return (value * numerator) // denominator


def award_gathering(
    db: Session,
    character_id: int,
    payload: schemas.GatheringAwardRequest,
) -> dict:
    """Apply the side-effects of a successful gather completion atomically.

    Performs (in one DB transaction, with row locks):
      1. SELECT FOR UPDATE on character_inventory rows for this character.
      2. SELECT FOR UPDATE on the tool's character_inventory row (if any).
      3. SELECT FOR UPDATE on the character_gathering_skills row for the
         (character, skill); lazy-creates it with rank=1, xp=0 if missing.
      4. Adds the resource (respecting stacks and free-slot capacity); on
         partial fit, scales `xp_to_add` and `tool_durability_to_consume` by
         actual_added / requested.
      5. Decrements tool durability (capped at 0; sets `tool_broke` if it hits 0).
      6. Adds XP and runs the rank-up loop (cumulative XP, no XP subtraction —
         matching the existing profession `execute_craft` pattern in this service).
      7. Returns the full response payload.

    Any exception inside the body causes a rollback of the whole transaction.
    """
    from fastapi import HTTPException

    # -- Validate `result_item_id` exists in items table (raw SELECT) ---------
    item_row = db.execute(
        text("SELECT id FROM items WHERE id = :iid"),
        {"iid": payload.result_item_id},
    ).fetchone()
    if not item_row:
        raise HTTPException(status_code=422, detail="Предмет не найден")

    # -- Validate character_id exists ----------------------------------------
    char_row = db.execute(
        text("SELECT id FROM characters WHERE id = :cid"),
        {"cid": character_id},
    ).fetchone()
    if not char_row:
        raise HTTPException(status_code=404, detail="Персонаж не найден")

    # -- Lock the character's inventory rows (FOR UPDATE) --------------------
    # Locking the whole inventory keeps the free-slot count consistent across
    # this transaction.
    db.query(models.CharacterInventory).filter(
        models.CharacterInventory.character_id == character_id,
    ).with_for_update().all()

    # -- Resolve the gathering skill (and its ranks) -------------------------
    skill = (
        db.query(models.GatheringSkill)
        .options(joinedload(models.GatheringSkill.ranks))
        .filter(models.GatheringSkill.slug == payload.skill_slug)
        .first()
    )
    if not skill:
        raise HTTPException(status_code=422, detail="Навык добычи не найден")

    # -- Lock (and lazy-create) the per-character progress row ---------------
    progress = (
        db.query(models.CharacterGatheringSkill)
        .filter(
            models.CharacterGatheringSkill.character_id == character_id,
            models.CharacterGatheringSkill.skill_id == skill.id,
        )
        .with_for_update()
        .first()
    )
    if progress is None:
        progress = models.CharacterGatheringSkill(
            character_id=character_id,
            skill_id=skill.id,
            current_rank=1,
            experience=0,
            experience_total=0,
        )
        db.add(progress)
        db.flush()
        # Re-acquire the row under FOR UPDATE for the rest of the transaction.
        progress = (
            db.query(models.CharacterGatheringSkill)
            .filter(models.CharacterGatheringSkill.id == progress.id)
            .with_for_update()
            .first()
        )

    # -- Lock the tool inventory row (if any) --------------------------------
    tool_row: Optional[models.CharacterInventory] = None
    if payload.tool_inventory_item_id is not None:
        tool_row = (
            db.query(models.CharacterInventory)
            .filter(
                models.CharacterInventory.id == payload.tool_inventory_item_id,
                models.CharacterInventory.character_id == character_id,
            )
            .with_for_update()
            .first()
        )
        if tool_row is None:
            raise HTTPException(
                status_code=404,
                detail="Инструмент не найден в инвентаре персонажа",
            )

    # -- Try to add result items to inventory --------------------------------
    requested_qty = int(payload.result_quantity)
    actual_added = 0
    if requested_qty > 0:
        # FEAT-277: a limited result yields only what still fits in the world (0 at the limit)
        allowed_qty = copies.available_copies(db, payload.result_item_id, requested_qty)
        if allowed_qty > 0:
            actual_added = _add_items_with_capacity(
                db, character_id, payload.result_item_id, allowed_qty
            )

    items_added = actual_added > 0
    inventory_full = (requested_qty > 0) and (actual_added < requested_qty)

    # -- Scale XP and durability spend by the partial-add factor -------------
    if requested_qty > 0:
        xp_award = _scale_down(int(payload.xp_to_add), actual_added, requested_qty)
        durability_to_spend = _scale_down(
            int(payload.tool_durability_to_consume), actual_added, requested_qty
        )
    else:
        # Edge case: caller asked to award 0 items (allowed). No XP, no spend.
        xp_award = 0
        durability_to_spend = 0

    # FEAT-168: книга опыта сбора. Множитель применяется после масштабирования
    # по частично влезшему стаку, так же как в award_profession_xp.
    if xp_award > 0:
        xp_award = int(xp_award * get_xp_multiplier(db, character_id, "gathering_xp_bonus"))

    # -- Tool durability decrement -------------------------------------------
    tool_durability_remaining: Optional[int] = None
    tool_broke = False
    if tool_row is not None:
        # current_durability semantics: NULL = full (max), 0 = broken.
        # Resolve the effective starting value.
        item_template = db.query(models.Items).filter(
            models.Items.id == tool_row.item_id
        ).first()
        max_dur = int(item_template.max_durability) if item_template and item_template.max_durability else 0
        current = (
            int(tool_row.current_durability)
            if tool_row.current_durability is not None
            else max_dur
        )
        # Cap by remaining; never below 0.
        spend = min(durability_to_spend, max(0, current))
        new_dur = max(0, current - spend)
        tool_row.current_durability = new_dur
        tool_durability_remaining = new_dur
        tool_broke = new_dur == 0 and spend > 0

    # -- XP and rank-up loop -------------------------------------------------
    pre_rank = int(progress.current_rank)
    if xp_award > 0:
        progress.experience = int(progress.experience) + xp_award
        progress.experience_total = int(progress.experience_total) + xp_award

    # Mirror the cumulative-XP rank-up loop used by execute_craft above.
    # XP is NOT subtracted on rank-up (per spec: cumulative profession XP).
    all_ranks = sorted(skill.ranks, key=lambda r: r.rank_number)
    rank_changed = False
    new_rank_row: Optional[models.GatheringSkillRank] = None
    while progress.current_rank < skill.max_rank:
        next_candidates = [
            r for r in all_ranks if r.rank_number == progress.current_rank + 1
        ]
        if not next_candidates:
            break
        next_rank = next_candidates[0]
        if int(progress.experience) >= int(next_rank.required_experience):
            progress.current_rank = next_rank.rank_number
            new_rank_row = next_rank
            rank_changed = True
        else:
            break

    # If rank changed but new_rank_row got overwritten by additional jumps,
    # re-fetch the *final* rank row so the bonuses reflect the latest rank.
    if rank_changed:
        for r in all_ranks:
            if r.rank_number == progress.current_rank:
                new_rank_row = r
                break

    rank_up = rank_changed and progress.current_rank > pre_rank

    new_rank_bonuses_payload = None
    if rank_up and new_rank_row is not None:
        new_rank_bonuses_payload = {
            "double_chance_bonus": float(new_rank_row.double_chance_bonus or 0.0),
            "speed_bonus_pct": float(new_rank_row.speed_bonus_pct or 0.0),
            "stamina_bonus_pct": float(new_rank_row.stamina_bonus_pct or 0.0),
        }

    # -- Commit the whole transaction ----------------------------------------
    db.commit()

    return {
        "items_added": items_added,
        "actual_quantity_added": actual_added,
        "inventory_full": inventory_full,
        "tool_durability_remaining": tool_durability_remaining,
        "tool_broke": tool_broke,
        "xp_awarded": xp_award,
        "current_rank": int(progress.current_rank),
        "current_experience": int(progress.experience),
        "rank_up": rank_up,
        "new_rank_bonuses": new_rank_bonuses_payload,
    }


# =============================================================================
# FEAT-218 — exactly-once internal grants / takes (`item_operation_receipts`)
# =============================================================================

RECEIPT_KIND_GRANT = "grant"
RECEIPT_KIND_TAKE = "take"


class OperationKeyConflict(Exception):
    """The key was already used for another kind of operation or another character."""


class TakeShortage(Exception):
    """Not enough items in the bag; nothing was taken."""

    def __init__(self, shortages: List[Dict[str, int]], message: str):
        super().__init__(message)
        self.shortages = shortages
        self.message = message


def _get_receipt(db: Session, operation_key: str):
    return db.query(models.ItemOperationReceipt).filter(
        models.ItemOperationReceipt.operation_key == operation_key
    ).first()


def _check_receipt_matches(receipt, kind: str, character_id: int) -> None:
    if receipt.kind != kind or receipt.character_id != character_id:
        logger.warning(
            "operation_key reused: stored kind=%s char=%s, requested kind=%s char=%s",
            receipt.kind, receipt.character_id, kind, character_id,
        )
        raise OperationKeyConflict()


def claim_operation_key(
    db: Session, operation_key: str, kind: str, character_id: int, payload: Any = None,
):
    """Insert the receipt inside the caller's open transaction.

    Returns None when the key is new (receipt added and flushed — the caller
    goes on and commits everything together), or the existing receipt when the
    key was already used (the caller's transaction is rolled back; nothing must
    be changed). A concurrent request with the same key blocks on the primary
    key until the first one commits, then lands here as a replay.
    Raises OperationKeyConflict when the key belongs to another kind/character.
    """
    existing = _get_receipt(db, operation_key)
    if existing is None:
        db.add(models.ItemOperationReceipt(
            operation_key=operation_key,
            kind=kind,
            character_id=character_id,
            payload=payload,
        ))
        try:
            db.flush()
            return None
        except IntegrityError:
            db.rollback()
            existing = _get_receipt(db, operation_key)
            if existing is None:  # pragma: no cover — PK violation without a row
                raise
    else:
        db.rollback()
    _check_receipt_matches(existing, kind, character_id)
    return existing


def _is_plain_stack(row: "models.CharacterInventory", item: "models.Items") -> bool:
    """No sharpening, no gems, full durability, identified."""
    if row.is_identified is False:
        return False
    if row.enhancement_points_spent:
        return False
    if row.enhancement_bonuses and row.enhancement_bonuses.strip() not in ("", "{}", "null"):
        return False
    if row.socketed_gems:
        try:
            gems = json.loads(row.socketed_gems)
        except (TypeError, ValueError):
            return False
        if isinstance(gems, list) and any(g is not None for g in gems):
            return False
    if row.current_durability is not None:
        max_durability = item.max_durability or 0
        if max_durability > 0 and row.current_durability < max_durability:
            return False
    return True


def take_items_from_bag(
    db: Session, character_id: int, operation_key: str, lines: List[Dict[str, int]],
) -> Tuple[List[Dict[str, int]], bool]:
    """All-or-nothing take from `character_inventory` (the bag only).

    `lines` = [{item_id, quantity}] (repeated item ids are summed). Rows are
    locked FOR UPDATE; plain stacks go first, then the rest, smallest stacks
    first within each group. The receipt is written in the same transaction.

    Returns (taken, replayed). A replay returns the originally taken lines and
    changes nothing. Raises TakeShortage (nothing taken, nothing stored) or
    OperationKeyConflict.
    """
    required: Dict[int, int] = {}
    for line in lines:
        required[line["item_id"]] = required.get(line["item_id"], 0) + line["quantity"]
    taken = [{"item_id": item_id, "quantity": qty} for item_id, qty in required.items()]

    existing = claim_operation_key(
        db, operation_key, RECEIPT_KIND_TAKE, character_id, payload={"items": taken},
    )
    if existing is not None:
        return list((existing.payload or {}).get("items") or []), True

    item_ids = list(required.keys())
    rows = db.query(models.CharacterInventory).filter(
        models.CharacterInventory.character_id == character_id,
        models.CharacterInventory.item_id.in_(item_ids),
    ).with_for_update().all()
    items = {
        item.id: item
        for item in db.query(models.Items).filter(models.Items.id.in_(item_ids)).all()
    }

    by_item: Dict[int, List[models.CharacterInventory]] = {item_id: [] for item_id in item_ids}
    for row in rows:
        by_item[row.item_id].append(row)

    shortages = []
    for item_id, need in required.items():
        held = sum(row.quantity or 0 for row in by_item[item_id])
        if held < need:
            shortages.append({"item_id": item_id, "required": need, "held": held})
    if shortages:
        db.rollback()
        parts = []
        for s in shortages:
            item = items.get(s["item_id"])
            name = item.name if item is not None else f"предмет #{s['item_id']}"
            parts.append(f"{name} ({s['held']} из {s['required']})")
        raise TakeShortage(shortages, "Не хватает предметов: " + ", ".join(parts))

    for item_id, need in required.items():
        item = items.get(item_id)
        ordered = sorted(
            by_item[item_id],
            key=lambda r: (
                0 if item is not None and _is_plain_stack(r, item) else 1,
                r.quantity or 0,
                r.id,
            ),
        )
        remaining = need
        for row in ordered:
            if remaining == 0:
                break
            portion = min(row.quantity or 0, remaining)
            if portion <= 0:
                continue
            remaining -= portion
            if row.quantity - portion <= 0:
                db.delete(row)
            else:
                row.quantity -= portion
                db.add(row)

    db.commit()
    return taken, False
