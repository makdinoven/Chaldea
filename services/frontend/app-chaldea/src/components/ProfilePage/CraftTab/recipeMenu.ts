// FEAT-279 — pure logic of the recipe menu: quality tiers, the base-item key
// that puts the qualities of one item into one row, categories and sorting.
//
// How a row is formed (the heuristic, see also features/FEAT-279-recipe-menu.md):
// every quality of an item is its own recipe and its own result item, named
//   common    «Зелье здоровья (малое)»      / «Свиная рулька с кислой капустой»
//   rare      «Зелье здоровья тонкой работы (малое)» / «… (особая)»
//   epic      «… мастерской работы …»               / «… (праздничная)»
//   legendary «… безупречной работы …»              / food: a unique name.
// The base key is the result name with the quality words removed:
// «тонкой/мастерской/безупречной работы» anywhere and a trailing
// «(особ…)/(праздничн…)». Legendary (and some rare/epic) food with its own
// name has nothing to strip and no data link to a base dish (the content plan
// made them separate dishes), so it gets a row of its own. Two recipes that
// land in the same row and the same quality never overwrite each other: the
// second one opens another row.
import type { Recipe } from '../../../types/professions';
import { ARMOR_SUBCLASS_LABELS, WEAPON_KIND_CATEGORY, WEAPON_SUBCLASS_GROUPS } from '../../../constants/items';

/* ── Quality tiers (columns) ── */

export type QualityTier = 0 | 1 | 2 | 3;

export const QUALITY_TIERS: readonly QualityTier[] = [0, 1, 2, 3];

/** Column headers, left to right */
export const QUALITY_LABELS: Record<QualityTier, string> = {
  0: 'Обычное',
  1: 'Тонкой работы',
  2: 'Мастерской работы',
  3: 'Безупречной работы',
};

/** Short chip labels for the quality filter */
export const QUALITY_SHORT_LABELS: Record<QualityTier, string> = {
  0: 'Обычное',
  1: 'Тонкой',
  2: 'Мастерской',
  3: 'Безупречной',
};

/** Column headers on phones, where a column is ~55px wide */
export const QUALITY_ABBR: Record<QualityTier, string> = {
  0: 'Обыч.',
  1: 'Тонк.',
  2: 'Маст.',
  3: 'Безуп.',
};

/** The rarity that gives each column its colour */
export const QUALITY_RARITY: Record<QualityTier, string> = {
  0: 'common',
  1: 'rare',
  2: 'epic',
  3: 'legendary',
};

// Legendary, mythical, divine and demonic are one quality level (owner's rule).
const RARITY_TIER: Record<string, QualityTier> = {
  common: 0,
  rare: 1,
  epic: 2,
  legendary: 3,
  mythical: 3,
  divine: 3,
  demonic: 3,
};

export const recipeRarity = (recipe: Recipe): string =>
  recipe.result_item?.item_rarity || recipe.rarity || 'common';

export const qualityTier = (recipe: Recipe): QualityTier => RARITY_TIER[recipeRarity(recipe)] ?? 0;

/* ── Base-item key ── */

const QUALITY_WORDS_RE = /\s+(?:тонкой|мастерской|безупречной)\s+работы/gu;
const FOOD_QUALITY_RE = /\s*\((?:особ|праздничн)[а-яё]*\)\s*$/u;

const resultName = (recipe: Recipe): string => recipe.result_item?.name || recipe.name || '';

/** «Зелье здоровья тонкой работы (малое)» → «Зелье здоровья (малое)» */
export const baseItemName = (name: string): string =>
  name.replace(QUALITY_WORDS_RE, '').replace(FOOD_QUALITY_RE, '').replace(/\s+/g, ' ').trim();

const normalize = (s: string): string => s.toLowerCase().replace(/ё/g, 'е');

/* ── Craftable count ── */

/** How many times the recipe can be crafted right now (0 when it cannot be crafted at all) */
export const craftableCount = (recipe: Recipe): number => {
  if (!recipe.can_craft) return 0;
  const ingredients = recipe.ingredients ?? [];
  if (ingredients.length === 0) return 1;
  return Math.max(
    0,
    Math.min(...ingredients.map((i) => (i.quantity > 0 ? Math.floor(i.available / i.quantity) : Infinity))),
  );
};

/* ── Categories ── */

export interface RecipeCategory {
  key: string;
  label: string;
}

const WEAPON_CATEGORIES: RecipeCategory[] = WEAPON_SUBCLASS_GROUPS.map((g) => ({
  key: `weapon_${g.key}`,
  label: g.label,
}));

const ARMOR_CATEGORIES: RecipeCategory[] = Object.entries(ARMOR_SUBCLASS_LABELS).map(([key, label]) => ({
  key: `body_${key}`,
  label: `Доспехи: ${label.toLowerCase()}`,
}));

/** Every category in display order; the menu shows only the non-empty ones */
export const CATEGORY_ORDER: readonly RecipeCategory[] = [
  { key: 'potion_hp', label: 'Зелья здоровья' },
  { key: 'potion_mana', label: 'Зелья маны' },
  { key: 'potion_energy', label: 'Зелья энергии' },
  { key: 'potion_stamina', label: 'Зелья выносливости' },
  { key: 'potion_mixed', label: 'Смешанные зелья' },
  { key: 'buff', label: 'Баффы' },
  { key: 'tonic', label: 'Тоники' },
  { key: 'poison', label: 'Яды' },
  { key: 'cleanse', label: 'Противоядия' },
  { key: 'flask', label: 'Склянки' },
  { key: 'food', label: 'Блюда' },
  { key: 'drink', label: 'Напитки' },
  ...WEAPON_CATEGORIES,
  { key: 'weapon', label: 'Оружие' },
  { key: 'head', label: 'Шлемы' },
  ...ARMOR_CATEGORIES,
  { key: 'body', label: 'Доспехи' },
  { key: 'cloak', label: 'Плащи' },
  { key: 'belt', label: 'Пояса' },
  { key: 'ring', label: 'Кольца' },
  { key: 'necklace', label: 'Ожерелья' },
  { key: 'bracelet', label: 'Браслеты' },
  { key: 'whetstone', label: 'Камни заточки' },
  { key: 'repair_kit', label: 'Ремкомплекты' },
  { key: 'essence', label: 'Эссенции' },
  { key: 'gem', label: 'Самоцветы' },
  { key: 'rune', label: 'Руны' },
  { key: 'scroll', label: 'Свитки' },
  { key: 'gathering_tool', label: 'Инструменты' },
  { key: 'furniture', label: 'Мебель' },
  { key: 'resource', label: 'Переработка' },
  { key: 'other', label: 'Прочее' },
];

const CATEGORY_INDEX: Record<string, number> = Object.fromEntries(CATEGORY_ORDER.map((c, i) => [c.key, i]));

export const categoryLabel = (key: string): string =>
  CATEGORY_ORDER[CATEGORY_INDEX[key]]?.label ?? 'Прочее';

const SIMPLE_TYPE_CATEGORY = new Set([
  'head', 'cloak', 'belt', 'ring', 'necklace', 'bracelet', 'gem', 'rune', 'scroll', 'gathering_tool', 'furniture',
]);

// Fallback drink words, used only while the response has no `is_drink` flag.
// Matched against the normalized name (lower case, «ё» → «е»), from a word start;
// the short words also need a word end («вино», not «виноград»).
const DRINK_WORD_RE =
  /(?:^|[\s«„"(-])(?:(?:пиво|вино|вина|эль|ром|сок|чай|вода|воды)(?=[\s,.»"“)]|$)|портер|сидр|сакэ|водк|квас|настойк|грог|глинтвейн|ликер|медовух|взвар|виски|лимонад|отвар|напиток|браг|соджу|шнапс|сливовиц|кальвадос|херес|простокваш|горячий шоколад|мед в роге|квита|сырец|огонек)/u;
const COOK_PROFESSION = 'повар';

const consumableCategory = (recipe: Recipe): string => {
  const item = recipe.result_item;
  const name = normalize(resultName(recipe));

  if (item.is_drink) return 'drink';
  if (item.is_food) return 'food';
  if (item.consumable_action === 'weapon_coating') return 'poison';
  if (item.consumable_action === 'cleanse') return 'cleanse';

  const hasFlags = item.is_food !== undefined || item.health_recovery !== undefined;
  if (hasFlags) {
    const restores = [
      ['potion_hp', item.health_recovery],
      ['potion_mana', item.mana_recovery],
      ['potion_energy', item.energy_recovery],
      ['potion_stamina', item.stamina_recovery],
    ].filter(([, v]) => Number(v) > 0);
    if (restores.length > 1) return 'potion_mixed';
    if (restores.length === 1) return restores[0][0] as string;
  } else {
    // No hints in the response: the alchemy names are regular, food is told
    // from drink by words (cook recipes only).
    if (normalize(recipe.profession_name || '') === COOK_PROFESSION) {
      return DRINK_WORD_RE.test(name) ? 'drink' : 'food';
    }
    if (name.startsWith('зелье здоровья')) return 'potion_hp';
    if (name.startsWith('зелье маны')) return 'potion_mana';
    if (name.startsWith('зелье энергии')) return 'potion_energy';
    if (name.startsWith('зелье выносливости')) return 'potion_stamina';
    if (name.startsWith('зелье') || name.startsWith('эликсир')) return 'potion_mixed';
    // `\b` is ASCII-only in JS, so word edges are spelled out
    if (/(?:^|\s)яд(?:\s|$)|вытяжк/u.test(name)) return 'poison';
    if (/^(противояди|нюхательная соль)|очищающ/u.test(name)) return 'cleanse';
  }
  if (name.startsWith('тоник')) return 'tonic';
  if (name.startsWith('склянк')) return 'flask';
  return 'buff';
};

const resourceCategory = (recipe: Recipe): string => {
  const sub = recipe.result_item.resource_subcategory;
  const name = normalize(resultName(recipe));
  if (sub === 'whetstone' || (sub === undefined && name.includes('камень заточки'))) return 'whetstone';
  if (sub === 'repair_kit' || (sub === undefined && /ремкомплект|ремонтн/u.test(name))) return 'repair_kit';
  if (sub === 'essence' || (sub === undefined && name.startsWith('эссенци'))) return 'essence';
  return 'resource';
};

export const recipeCategory = (recipe: Recipe): string => {
  const item = recipe.result_item;
  const type = item?.item_type;
  if (!type) return 'other';
  if (type === 'consumable') return consumableCategory(recipe);
  if (type === 'resource') return resourceCategory(recipe);
  if (type === 'weapon') {
    const cat = item.weapon_subclass ? WEAPON_KIND_CATEGORY[item.weapon_subclass] : undefined;
    return cat ? `weapon_${cat}` : 'weapon';
  }
  if (type === 'body') {
    return item.armor_subclass && ARMOR_SUBCLASS_LABELS[item.armor_subclass] ? `body_${item.armor_subclass}` : 'body';
  }
  if (SIMPLE_TYPE_CATEGORY.has(type)) return type;
  return 'other';
};

/* ── Strength (row order) ── */

// The size word in «(малое)», «(крепкий)», «(средняя)» — by its stem.
const SIZE_STEMS: readonly [string, number][] = [
  ['мал', 1], ['прост', 1], ['сред', 2], ['крепк', 3], ['силь', 4], ['больш', 5], ['велик', 6], ['отборн', 6],
];

export const sizeRank = (baseName: string): number => {
  const m = normalize(baseName).match(/\(([^)]+)\)\s*$/u);
  if (!m) return 0;
  const found = SIZE_STEMS.find(([stem]) => m[1].trim().startsWith(stem));
  return found ? found[1] : 0;
};

/* ── Rows ── */

export interface RecipeRow {
  key: string;
  baseName: string;
  category: string;
  cells: (Recipe | null)[];
  /** Lowest item level in the row (Infinity when the response has no levels) */
  level: number;
  size: number;
  /** Highest quality present */
  topTier: QualityTier;
}

export const buildRows = (recipes: Recipe[]): RecipeRow[] => {
  const rows: RecipeRow[] = [];
  const open = new Map<string, RecipeRow[]>();

  for (const recipe of recipes) {
    const baseName = baseItemName(resultName(recipe));
    const category = recipeCategory(recipe);
    const groupKey = `${category}|${normalize(baseName)}`;
    const tier = qualityTier(recipe);
    const candidates = open.get(groupKey) ?? [];
    let row = candidates.find((r) => r.cells[tier] === null);
    if (!row) {
      row = {
        key: `${groupKey}#${candidates.length}`,
        baseName,
        category,
        cells: [null, null, null, null],
        level: Infinity,
        size: sizeRank(baseName),
        topTier: tier,
      };
      candidates.push(row);
      open.set(groupKey, candidates);
      rows.push(row);
    }
    row.cells[tier] = recipe;
    const level = recipe.result_item?.item_level;
    if (typeof level === 'number') row.level = Math.min(row.level, level);
    if (tier > row.topTier) row.topTier = tier;
  }
  return rows;
};

export type SortMode = 'strength' | 'name' | 'quality';

const byName = (a: RecipeRow, b: RecipeRow) => a.baseName.localeCompare(b.baseName, 'ru');
const byStrength = (a: RecipeRow, b: RecipeRow) =>
  (a.level === b.level ? 0 : a.level - b.level) || a.size - b.size || byName(a, b);

export const compareRows = (mode: SortMode) => (a: RecipeRow, b: RecipeRow): number => {
  if (mode === 'name') return byName(a, b);
  if (mode === 'quality') return b.topTier - a.topTier || byStrength(a, b);
  return byStrength(a, b);
};

export const compareCategories = (a: string, b: string): number =>
  (CATEGORY_INDEX[a] ?? CATEGORY_ORDER.length) - (CATEGORY_INDEX[b] ?? CATEGORY_ORDER.length);

/* ── Search ── */

export const recipeMatches = (recipe: Recipe, query: string): boolean => {
  const q = normalize(query);
  return (
    normalize(recipe.name || '').includes(q) ||
    normalize(resultName(recipe)).includes(q) ||
    (recipe.ingredients ?? []).some((i) => normalize(i.item_name || '').includes(q))
  );
};

/* ── Cook: country → region groups (FEAT-279, `items.origin_region_id`) ── */

/** Categories whose rows are grouped by the result item's region of origin */
export const REGION_GROUPED_CATEGORIES: ReadonlySet<string> = new Set(['food', 'drink']);

export const COMMON_GROUP_LABEL = 'Общие';

/** The row's region: the first quality that has one (the qualities of one dish share it) */
export const rowOriginRegion = (row: RecipeRow): number | null => {
  for (const cell of row.cells) {
    const region = cell?.result_item?.origin_region_id;
    if (typeof region === 'number') return region;
  }
  return null;
};

export interface RegionGroup {
  key: string;
  /** Empty for the «Общие» group (not regional / unknown region) */
  country: string;
  label: string;
}

export interface RegionLookupLike {
  regionById: Map<number, { name: string; country_id: number | null }>;
  countryById: Map<number, { name: string }>;
}

export const regionGroupOf = (row: RecipeRow, directory: RegionLookupLike): RegionGroup => {
  const regionId = rowOriginRegion(row);
  const region = regionId !== null ? directory.regionById.get(regionId) : undefined;
  if (!region) return { key: 'common', country: '', label: COMMON_GROUP_LABEL };
  const country = (region.country_id !== null && directory.countryById.get(region.country_id)?.name) || 'Без страны';
  return { key: `r${regionId}`, country, label: region.name };
};

/** Regional groups first (by country, then region), «Общие» last */
export const compareRegionGroups = (a: RegionGroup, b: RegionGroup): number => {
  if (!a.country !== !b.country) return a.country ? -1 : 1;
  return a.country.localeCompare(b.country, 'ru') || a.label.localeCompare(b.label, 'ru');
};
