/**
 * Item catalogue dictionaries shared by the admin item pages and player UI.
 * Mirrors the backend `items` ENUMs (inventory-service models.py / schemas.py).
 */

export const ITEM_TYPES = [
  'head', 'body', 'cloak', 'belt', 'ring', 'necklace', 'bracelet',
  'weapon', 'consumable', 'resource',
  'scroll', 'misc', 'recipe', 'gem', 'rune', 'gathering_tool', 'furniture',
] as const;

export type ItemType = (typeof ITEM_TYPES)[number];

export const ITEM_TYPE_LABELS: Record<string, string> = {
  head: 'Шлем',
  body: 'Броня',
  cloak: 'Плащ',
  belt: 'Пояс',
  ring: 'Кольцо',
  necklace: 'Ожерелье',
  bracelet: 'Браслет',
  weapon: 'Оружие',
  consumable: 'Расходуемое',
  resource: 'Ресурс',
  scroll: 'Свиток',
  misc: 'Разное',
  recipe: 'Рецепт',
  gem: 'Камень',
  rune: 'Руна',
  gathering_tool: 'Инструмент сбора',
  furniture: 'Мебель',
};

/* ── Categories (admin item catalogue) ── */

export type ItemCategoryKey = 'equipment' | 'jewelry' | 'consumables' | 'craft' | 'tools' | 'furniture' | 'misc';

export interface ItemCategory {
  key: ItemCategoryKey;
  label: string;
  types: readonly ItemType[];
}

export const ITEM_CATEGORIES: readonly ItemCategory[] = [
  { key: 'equipment', label: 'Экипировка', types: ['head', 'body', 'cloak', 'belt', 'weapon'] },
  { key: 'jewelry', label: 'Украшения', types: ['ring', 'necklace', 'bracelet'] },
  { key: 'consumables', label: 'Расходуемое', types: ['consumable', 'scroll'] },
  { key: 'craft', label: 'Крафт', types: ['resource', 'recipe', 'gem', 'rune'] },
  { key: 'tools', label: 'Инструменты сбора', types: ['gathering_tool'] },
  { key: 'furniture', label: 'Мебель', types: ['furniture'] },
  { key: 'misc', label: 'Разное', types: ['misc'] },
];

export const categoryOfType = (itemType: string): ItemCategory | undefined =>
  ITEM_CATEGORIES.find((c) => (c.types as readonly string[]).includes(itemType));

/* ── Rarity ── */

export const ITEM_RARITIES = [
  'common', 'rare', 'epic', 'mythical', 'legendary', 'divine', 'demonic',
] as const;

export const RARITY_LABELS: Record<string, string> = {
  common: 'Обычный',
  rare: 'Редкий',
  epic: 'Эпический',
  mythical: 'Мифический',
  legendary: 'Легендарный',
  divine: 'Божественный',
  demonic: 'Демонический',
};

/** Wearable equipment types (backend EQUIPMENT_ITEM_TYPES) */
export const WEARABLE_ITEM_TYPES: readonly string[] = [
  'head', 'body', 'cloak', 'belt', 'ring', 'necklace', 'bracelet', 'weapon',
];

/**
 * Rarities that exist only on wearable equipment and never come from crafting
 * (backend EQUIPMENT_ONLY_RARITIES). A set, not an ordering.
 */
export const EQUIPMENT_ONLY_RARITIES: readonly string[] = ['mythical', 'divine', 'demonic'];

export const isWearableType = (itemType: string | null | undefined): boolean =>
  Boolean(itemType) && WEARABLE_ITEM_TYPES.includes(itemType as string);

export const isEquipmentOnlyRarity = (rarity: string | null | undefined): boolean =>
  Boolean(rarity) && EQUIPMENT_ONLY_RARITIES.includes(rarity as string);

/** Types that have no quality of their own: rarity is never shown for them (FEAT-164) */
export const RARITYLESS_ITEM_TYPES: readonly string[] = ['recipe'];

export const itemHasRarity = (itemType: string | null | undefined): boolean =>
  !itemType || !RARITYLESS_ITEM_TYPES.includes(itemType);

/** The rarity to display for an item, or null when its type has no quality */
export const shownRarity = (
  itemType: string | null | undefined,
  rarity: string | null | undefined,
): string | null => (rarity && itemHasRarity(itemType) ? rarity : null);

export const RARITY_ORDER: Record<string, number> = Object.fromEntries(
  ITEM_RARITIES.map((r, i) => [r, i]),
);

export const RARITY_TEXT_COLORS: Record<string, string> = {
  common: 'text-rarity-common',
  rare: 'text-rarity-rare',
  epic: 'text-rarity-epic',
  mythical: 'text-rarity-mythical',
  legendary: 'text-rarity-legendary',
  divine: 'text-[#FFD700]',
  demonic: 'text-[#B22222]',
};

/* ── Armor class / weapon subclass ── */

/** Armor class only applies to these types (cloak and belt have none) */
export const ARMOR_SUBCLASS_TYPES: readonly string[] = ['head', 'body'];
export const WEAPON_SUBCLASS_TYPES: readonly string[] = ['weapon'];

export const ARMOR_SUBCLASS_LABELS: Record<string, string> = {
  cloth: 'Ткань',
  light_armor: 'Лёгкая броня',
  medium_armor: 'Средняя броня',
  heavy_armor: 'Тяжёлая броня',
};

export type WeaponCategoryKey =
  | 'one_handed' | 'one_and_half' | 'two_handed' | 'polearm'
  | 'ranged' | 'shield' | 'other' | 'magic';

/**
 * Weapon kinds grouped by category. Each kind belongs to exactly one category
 * (mirrors WEAPON_KIND_CATEGORY in inventory-service schemas.py).
 */
export const WEAPON_SUBCLASS_GROUPS: readonly { key: WeaponCategoryKey; label: string; options: Record<string, string> }[] = [
  {
    key: 'one_handed',
    label: 'Одноручное оружие',
    options: {
      sword: 'Меч', hatchet: 'Топорик', mace: 'Булава', sabre: 'Сабля',
      dagger: 'Кинжал', rapier: 'Рапира', tanto: 'Танто', war_pick: 'Клевец',
    },
  },
  {
    key: 'one_and_half',
    label: 'Полуторное оружие',
    options: {
      bastard_sword: 'Бастард', axe: 'Топор', katana: 'Катана',
      broadsword: 'Палаш', espada: 'Шпага', war_hammer: 'Боевой молот',
    },
  },
  {
    key: 'two_handed',
    label: 'Двуручное оружие',
    options: {
      zweihander: 'Цвайхандер', maul: 'Молот', battle_axe: 'Секира', scythe: 'Коса', nodachi: 'Нодати',
    },
  },
  {
    key: 'polearm',
    label: 'Древковое оружие',
    options: {
      halberd: 'Алебарда', glaive: 'Глефа', pike: 'Пика', spear: 'Копьё', naginata: 'Нагината',
    },
  },
  {
    key: 'ranged',
    label: 'Стрелковое оружие',
    options: { bow: 'Лук', pistol: 'Пистолет', musket: 'Ружьё' },
  },
  {
    key: 'shield',
    label: 'Щиты',
    options: { buckler: 'Баклер', targe: 'Тарч', tower_shield: 'Ростовой щит' },
  },
  {
    key: 'other',
    label: 'Другое',
    options: { lute: 'Лютня', knuckledusters: 'Кастет' },
  },
  {
    key: 'magic',
    label: 'Магическое',
    options: {
      staff: 'Посох', grimoire: 'Гримуар', amulet: 'Амулет', rod: 'Жезл',
      magic_weapon: 'Магическое оружие', catalyst: 'Катализатор', wand: 'Волшебная палочка',
    },
  },
];

export const WEAPON_SUBCLASS_LABELS: Record<string, string> = Object.assign(
  {},
  ...WEAPON_SUBCLASS_GROUPS.map((g) => g.options),
);

export const WEAPON_KIND_CATEGORY: Record<string, WeaponCategoryKey> = Object.fromEntries(
  WEAPON_SUBCLASS_GROUPS.flatMap((g) => Object.keys(g.options).map((kind) => [kind, g.key])),
);

/** Weapons of these categories take both hands: main hand only, off-hand locked */
export const TWO_HANDED_WEAPON_CATEGORIES: readonly WeaponCategoryKey[] = ['two_handed', 'polearm'];

/**
 * FEAT-273: the one Russian naming of the damage types (`items.primary_damage_type`,
 * skill and perk damage rows, resists). `label` — the type itself («Тип урона: Режущий»);
 * `of` — after an amount, «34 режущего» (урона). Every surface — items, skill cards,
 * battle effect lines — reads these, so a type is called the same everywhere.
 */
export const DAMAGE_TYPE_NAMES: Record<string, { label: string; of: string }> = {
  physical: { label: 'Физический', of: 'физического' },
  catting: { label: 'Режущий', of: 'режущего' },
  crushing: { label: 'Дробящий', of: 'дробящего' },
  piercing: { label: 'Колющий', of: 'колющего' },
  magic: { label: 'Магический', of: 'магического' },
  fire: { label: 'Огонь', of: 'огненного' },
  ice: { label: 'Лёд', of: 'ледяного' },
  watering: { label: 'Вода', of: 'водного' },
  electricity: { label: 'Электричество', of: 'электрического' },
  wind: { label: 'Ветер', of: 'воздушного' },
  sainting: { label: 'Святой', of: 'святого' },
  damning: { label: 'Проклятый', of: 'проклятого' },
};

/** Damage type → its Russian name (the admin item form's select, the item cards). */
export const DAMAGE_TYPE_LABELS: Record<string, string> = Object.fromEntries(
  Object.entries(DAMAGE_TYPE_NAMES).map(([key, names]) => [key, names.label]),
);

/** «Режущий» for a weapon's `primary_damage_type`; null for anything that is not a weapon or has no type. */
export const weaponDamageTypeLabel = (item: {
  item_type?: string | null;
  primary_damage_type?: string | null;
}): string | null =>
  item.item_type === 'weapon' && item.primary_damage_type
    ? DAMAGE_TYPE_NAMES[item.primary_damage_type]?.label ?? null
    : null;

/* ── Gathering tools ── */

export const TOOL_CATEGORIES = ['pickaxe', 'sickle', 'axe'] as const;

export const TOOL_CATEGORY_LABELS: Record<string, string> = {
  pickaxe: 'Кирка',
  sickle: 'Серп',
  axe: 'Топор',
};
