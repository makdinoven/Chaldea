// Perk wording shared by the profile's perk modal and the celestial sphere's inked note (FEAT-269).
import type { CharacterPerk } from '../../../../types/perks';
import { formatCurrency } from '../../../../utils/currency';

export const CATEGORY_LABELS: Record<string, string> = {
  combat: 'Боевой',
  trade: 'Торговый',
  exploration: 'Исследование',
  progression: 'Прогрессия',
  usage: 'Использование',
};

export const RARITY_LABELS: Record<string, string> = {
  common: 'Обычный',
  rare: 'Редкий',
  legendary: 'Легендарный',
};

export const BONUS_KEY_LABELS: Record<string, string> = {
  health: 'здоровью',
  max_health: 'макс. здоровью',
  mana: 'мане',
  max_mana: 'макс. мане',
  energy: 'энергии',
  max_energy: 'макс. энергии',
  stamina: 'выносливости',
  max_stamina: 'макс. выносливости',
  strength: 'силе',
  agility: 'ловкости',
  intelligence: 'интеллекту',
  endurance: 'живучести',
  charisma: 'харизме',
  luck: 'удаче',
  stealth: 'скрытности',
  damage: 'урону',
  armor: 'броне',
  dodge: 'уклонению',
  critical_hit_chance: 'шансу крита',
  critical_hit_multiplier: 'множителю крита',
  hit_chance: 'точности',
  res_physical: 'сопр. физическому',
  res_fire: 'сопр. огню',
  res_ice: 'сопр. льду',
  res_electricity: 'сопр. электричеству',
  res_wind: 'сопр. ветру',
  res_holy: 'сопр. святости',
  res_dark: 'сопр. тьме',
  res_water: 'сопр. воде',
  res_cutting: 'сопр. режущему',
  res_crushing: 'сопр. дробящему',
  res_piercing: 'сопр. колющему',
  res_magic: 'сопр. магии',
  // the names the attributes service really uses
  res_watering: 'сопр. воде',
  res_catting: 'сопр. режущему',
  res_sainting: 'сопр. святости',
  res_damning: 'сопр. тьме',
  res_effects: 'сопр. эффектам',
};

export const CONDITION_DESCRIPTIONS: Record<string, (value: number) => string> = {
  // Кумулятивная статистика — боевая
  pve_kills: (v) => `Убить ${v} мобов`,
  pvp_wins: (v) => `Выиграть ${v} PvP-боёв`,
  pvp_losses: (v) => `Проиграть ${v} PvP-боёв`,
  total_battles: (v) => `Провести ${v} боёв`,
  total_damage_dealt: (v) => `Нанести ${v} урона`,
  total_damage_received: (v) => `Получить ${v} урона`,
  max_damage_single_battle: (v) => `Нанести ${v} урона за один бой`,
  max_win_streak: (v) => `Выиграть ${v} боёв подряд`,
  current_win_streak: (v) => `Текущая серия побед: ${v}`,
  total_rounds_survived: (v) => `Пережить ${v} раундов`,
  // Кумулятивная статистика — экономика
  total_gold_earned: (v) => `Заработать ${formatCurrency(v)}`,
  total_gold_spent: (v) => `Потратить ${formatCurrency(v)}`,
  items_bought: (v) => `Купить ${v} предметов`,
  items_sold: (v) => `Продать ${v} предметов`,
  // Кумулятивная статистика — исследование
  locations_visited: (v) => `Посетить ${v} локаций`,
  total_transitions: (v) => `Совершить ${v} переходов`,
  // Кумулятивная статистика — навыки
  skills_used: (v) => `Прокачать ${v} навыков`,
  items_equipped: (v) => `Экипировать ${v} предметов`,
  // Кумулятивная статистика — социальные / квесты
  total_posts: (v) => `Написать ${v} постов`,
  quests_completed: (v) => `Завершить ${v} квестов`,
  // Основные характеристики
  strength: (v) => `Сила ${v}+`,
  agility: (v) => `Ловкость ${v}+`,
  intelligence: (v) => `Интеллект ${v}+`,
  endurance: (v) => `Живучесть ${v}+`,
  charisma: (v) => `Харизма ${v}+`,
  luck: (v) => `Удача ${v}+`,
  stealth: (v) => `Скрытность ${v}+`,
  // Ресурсы
  health: (v) => `Здоровье ${v}+`,
  mana: (v) => `Мана ${v}+`,
  energy: (v) => `Энергия ${v}+`,
  stamina: (v) => `Выносливость ${v}+`,
  // Боевые характеристики
  damage: (v) => `Урон ${v}+`,
  dodge: (v) => `Уклонение ${v}%+`,
  critical_hit_chance: (v) => `Шанс крита ${v}%+`,
  critical_damage: (v) => `Крит. урон ${v}+`,
  // Сопротивления
  res_effects: (v) => `Сопр. эффектам ${v}%+`,
  res_physical: (v) => `Сопр. физическому ${v}%+`,
  res_catting: (v) => `Сопр. режущему ${v}%+`,
  res_crushing: (v) => `Сопр. дробящему ${v}%+`,
  res_piercing: (v) => `Сопр. колющему ${v}%+`,
  res_magic: (v) => `Сопр. магии ${v}%+`,
  res_fire: (v) => `Сопр. огню ${v}%+`,
  res_ice: (v) => `Сопр. льду ${v}%+`,
  res_watering: (v) => `Сопр. воде ${v}%+`,
  res_electricity: (v) => `Сопр. электричеству ${v}%+`,
  res_sainting: (v) => `Сопр. святому ${v}%+`,
  res_wind: (v) => `Сопр. ветру ${v}%+`,
  res_damning: (v) => `Сопр. тьме ${v}%+`,
  // Уровень персонажа
  character_level: (v) => `Достичь ${v} уровня`,
  // Специальные типы
  admin_grant: () => 'Выдаётся администратором',
  // Новые типы условий
  perk_count: (v) => `Открыть ${v} перков`,
  gold_balance: (v) => `Иметь ${formatCurrency(v)}`,
  has_perk: () => 'Открыть определённый перк',
};

/**
 * Format a human-readable condition description from condition data.
 * Handles both simple stat-key lookups and complex condition types
 * (quest with sub-types, has_perk, skill_level, etc.).
 */
export const formatConditionText = (
  statKey: string,
  value: number,
  condition?: { type?: string; stat?: string; label?: string },
): string => {
  const condType = condition?.type;
  const condStat = condition?.stat;

  // Quest conditions — route by stat sub-type
  if (condType === 'quest') {
    if (condStat === 'completed_count') return `Завершить ${value} квестов`;
    if (condStat === 'quest_id') {
      const label = condition?.label;
      return label ? `Завершить квест «${label}»` : 'Завершить определённый квест';
    }
    return `Квестовое условие`;
  }

  // has_perk — value is the perk ID
  if (condType === 'has_perk') {
    const label = condition?.label;
    return label ? `Открыть перк «${label}»` : 'Открыть определённый перк';
  }

  // gold_balance
  if (condType === 'gold_balance') return `Иметь ${formatCurrency(value)}`;

  // perk_count
  if (condType === 'perk_count') return `Открыть ${value} перков`;

  // Standard lookup by stat key
  const formatter = CONDITION_DESCRIPTIONS[statKey];
  return formatter ? formatter(value) : `${statKey} ≥ ${value}`;
};

export const formatBonusValue = (key: string, value: number): string => {
  const label = BONUS_KEY_LABELS[key] ?? key;
  const sign = value >= 0 ? '+' : '';
  return `${sign}${value} к ${label}`;
};

/** One condition as the note writes it: hidden text for a rare perk still shows how far along it is. */
export interface PerkConditionLine {
  text: string | null;
  current: number;
  required: number;
  met: boolean;
}

/** What may be told about a perk, by its rarity and whether it is open (the same rules as the profile's modal). */
export interface PerkDescription {
  title: string;
  rarity: string;
  category: string;
  /** Null when the rarity hides it. */
  description: string | null;
  /** Empty when the perk is legendary and still shut. */
  conditions: PerkConditionLine[];
  bonuses: string[];
  /** A word on why nothing more is shown, for a shut rare or legendary perk. */
  veil: string | null;
  unlocked: boolean;
  custom: boolean;
  unlockedAt: string | null;
}

export const describePerk = (perk: CharacterPerk): PerkDescription => {
  const legendaryLocked = perk.rarity === 'legendary' && !perk.is_unlocked;
  const rareLocked = perk.rarity === 'rare' && !perk.is_unlocked;
  const conditions = legendaryLocked
    ? []
    : perk.conditions.map((condition) => {
        const statKey = condition.stat ?? condition.type;
        const entry = perk.progress?.[statKey];
        const current = entry?.current ?? 0;
        const required = entry?.required ?? condition.value;
        return {
          text: rareLocked
            ? null
            : formatConditionText(statKey, condition.value, {
                ...condition,
                label: (entry as Record<string, unknown> | undefined)?.label as string | undefined,
              }),
          current,
          required,
          met: current >= required,
        };
      });
  const hidden = legendaryLocked || rareLocked;
  const bonuses = hidden
    ? []
    : [
        ...Object.entries(perk.bonuses?.flat ?? {})
          .filter(([, v]) => v !== 0)
          .map(([k, v]) => formatBonusValue(k, v)),
        ...Object.entries(perk.bonuses?.percent ?? {})
          .filter(([, v]) => v !== 0)
          .map(([k, v]) => `${v >= 0 ? '+' : ''}${v}% к ${BONUS_KEY_LABELS[k] ?? k}`),
      ];
  return {
    title: legendaryLocked ? '???' : perk.name,
    rarity: RARITY_LABELS[perk.rarity] ?? perk.rarity,
    category: CATEGORY_LABELS[perk.category] ?? perk.category,
    description: hidden ? null : perk.description || null,
    conditions,
    bonuses,
    veil: legendaryLocked
      ? 'Легендарный перк. Его свойства скрыты до разблокировки.'
      : rareLocked
        ? 'Редкий перк: условие и награда скрыты.'
        : null,
    unlocked: perk.is_unlocked,
    custom: perk.is_custom,
    unlockedAt: perk.unlocked_at,
  };
};
