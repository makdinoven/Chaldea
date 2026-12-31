// Russian label maps for skill stat display.
// Used by PerkCard / SkillUpgradeModal / the books to render damage_type /
// effect_name / target_side in human-readable Russian instead of raw API codes.
// Effect names themselves come from battleEffects' describeEffect, the one
// place every surface — battle, items, skills — names an effect.

import { describeEffect, FLAT_STAT_KEYS } from '../pages/BattlePage/battleEffects';
import { DAMAGE_TYPE_LABELS } from '../../constants/items';

// Canonical values: see AdminSkillsPage/skillConstants.ts DAMAGE_TYPES; their Russian
// names are the shared constants/items.ts DAMAGE_TYPE_NAMES (FEAT-273).
const DAMAGE_TYPE_RU: Record<string, string> = {
  all: 'Все типы',
  ...DAMAGE_TYPE_LABELS,
  // legacy aliases (kept for tolerance with old data)
  slashing: DAMAGE_TYPE_LABELS.catting,
  blunt: DAMAGE_TYPE_LABELS.crushing,
  cold: DAMAGE_TYPE_LABELS.ice,
  frost: DAMAGE_TYPE_LABELS.ice,
  lightning: DAMAGE_TYPE_LABELS.electricity,
  electric: DAMAGE_TYPE_LABELS.electricity,
  shock: DAMAGE_TYPE_LABELS.electricity,
  holy: DAMAGE_TYPE_LABELS.sainting,
  light: DAMAGE_TYPE_LABELS.sainting,
  dark: DAMAGE_TYPE_LABELS.damning,
  shadow: DAMAGE_TYPE_LABELS.damning,
  poison: 'Яд',
  acid: 'Кислота',
  arcane: DAMAGE_TYPE_LABELS.magic,
  nature: 'Природа',
  earth: 'Земля',
  water: DAMAGE_TYPE_LABELS.watering,
  air: DAMAGE_TYPE_LABELS.wind,
  necrotic: 'Некротика',
  psychic: 'Разум',
  true: 'Чистый',
};

// Mobile-friendly target labels for the resolved card.
const TARGET_SIDE_CARD_RU: Record<string, string> = {
  self: 'На себя',
  enemy: 'На врага',
  enemies: 'На всех врагов',
  ally: 'На союзника',
  allies: 'На всех союзников',
  all_allies: 'На всю команду',
  all_enemies: 'На всех врагов',
  all: 'На всех',
};

// Skill type (canonical attack/defense/support).
const SKILL_TYPE_RU: Record<string, string> = {
  attack: 'Атакующий',
  defense: 'Защитный',
  support: 'Поддержки',
};


const TARGET_SIDE_RU: Record<string, string> = {
  self: 'себя',
  enemy: 'враг',
  enemies: 'все враги',
  ally: 'союзник',
  allies: 'все союзники',
  all: 'все цели',
  any: 'любая цель',
  none: '—',
};



const lookup = (map: Record<string, string>, key: string | null | undefined): string | null => {
  if (!key) return null;
  return map[key.toLowerCase().trim()] ?? null;
};

export const ruDamageType = (key: string | null | undefined): string => {
  if (!key) return '';
  return lookup(DAMAGE_TYPE_RU, key) ?? key;
};

export const ruTargetSide = (key: string | null | undefined): string => {
  if (!key) return '';
  return lookup(TARGET_SIDE_RU, key) ?? key;
};

/**
 * FEAT-256: a perk's damage rows are a flat bonus to the skill's main hit (the
 * server adds them to the first enemy-targeted base row), never a separate hit.
 * Returns "+N к урону навыка", or null when the perk adds nothing — or when the
 * skill has no damage of its own (the bonus then does not apply).
 */
export const perkDamageBonusText = (
  rows: { amount: number | string }[],
  skillHasDamage = true,
): string | null => {
  if (!skillHasDamage) return null;
  const total = rows.reduce((sum, r) => sum + (Number(r.amount) || 0), 0);
  if (!total) return null;
  return `${total > 0 ? '+' : '−'}${Math.abs(total)} к урону навыка`;
};

/** An effect_name (+ attribute_key) in Russian, as the battle names it. */
export const ruEffectName = (
  name: string | null | undefined,
  attributeKey?: string | null
): string => {
  if (!name) return '';
  return describeEffect({ name: name.trim(), attribute: attributeKey ?? undefined }).label;
};

// --- New exports for the player skill info card (FEAT-125) ---

export const ruTargetSideCard = (key: string | null | undefined): string => {
  if (!key) return '';
  return TARGET_SIDE_CARD_RU[key.toLowerCase().trim()] ?? key;
};

export const ruSkillType = (key: string | null | undefined): string => {
  if (!key) return '';
  return SKILL_TYPE_RU[key.toLowerCase().trim()] ?? key;
};

export type EffectCategory = 'buff' | 'resist' | 'stat' | 'complex';

export interface ParsedEffect {
  category: EffectCategory;
  friendlyName: string;
  /** If true, magnitude is rendered as percent; otherwise flat number. */
  isPercent: boolean;
}

/**
 * Parse an effect_name (+ optional attribute_key) into a display-friendly
 * shape. See CLAUDE.md FEAT-125 — the admin payload builder emits:
 *   "Buff: fire" / "Debuff: fire" (legacy) / "Resist: cold" /
 *   "Vulnerability: holy" (legacy) / "StatModifier" / raw complex effect keys.
 */
export const parseEffectName = (
  effectName: string | null | undefined,
  attributeKey?: string | null
): ParsedEffect => {
  const name = (effectName ?? '').trim();
  const key = (attributeKey ?? '').trim();
  const friendlyName = describeEffect({ name, attribute: key || undefined }).label || 'Эффект';
  const prefix = name.includes(':') ? name.slice(0, name.indexOf(':')).trim().toLowerCase() : '';

  if (prefix === 'buff' || prefix === 'debuff') return { category: 'buff', friendlyName, isPercent: true };
  if (prefix === 'resist' || prefix === 'vulnerability') return { category: 'resist', friendlyName, isPercent: true };
  if (name === 'StatModifier') return { category: 'stat', friendlyName, isPercent: !FLAT_STAT_KEYS.has(key) };
  return { category: 'complex', friendlyName, isPercent: false };
};

/** Russian turn-count pluralization: 1 ход / 2–4 хода / 5+ ходов. */
export const pluralizeTurns = (n: number): string => {
  const abs = Math.abs(n);
  const mod10 = abs % 10;
  const mod100 = abs % 100;
  if (mod10 === 1 && mod100 !== 11) return `${n} ход`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${n} хода`;
  return `${n} ходов`;
};

/** How a value on a skill's page came about: written on the skill, changed by a perk, or added by one. */
export type ValueChange = 'base' | 'changed' | 'added';

interface EffectForLine {
  effect_name: string;
  target_side?: string | null;
  attribute_key?: string | null;
  magnitude: number | null;
  duration: number | null;
}

/**
 * A skill's effects as short lines for its page in a book, with their strength
 * and length. Effects of one kind, length and origin that differ by element
 * share a line, elements of equal strength listed together:
 * "Изменение защиты (1 ход): магия, огонь 2%; физический 3%" — so a perk that
 * touches many elements doesn't run down the page.
 */
export const compactEffectLines = <E extends EffectForLine>(
  effects: E[],
  changeOf: (e: E) => ValueChange = () => 'base',
): { text: string; change: ValueChange }[] => {
  const groups = new Map<
    string,
    { base: string; turns: string; change: ValueChange; byStrength: Map<string, string[]>; plain: string | null }
  >();
  const order: string[] = [];
  for (const e of effects) {
    const change = changeOf(e);
    const like = { name: e.effect_name.trim(), attribute: e.attribute_key ?? undefined, duration: e.duration ?? undefined };
    const described = describeEffect({ ...like, magnitude: e.magnitude ?? undefined });
    // The same names as the skill's card: "Защита", "Усиление урона".
    const label = described.label
      .replace(/^Изменение защиты$/, 'Защита от всего урона')
      .replace(/^Изменение защиты/, 'Защита')
      .replace(/^Изменение урона$/, 'Усиление всего урона')
      .replace(/^Изменение урона/, 'Усиление урона');
    // Whom it lands on, when not the caster: a debuff on the enemy must not read as one's own.
    const side = (e.target_side ?? 'self').toLowerCase();
    const on = side === 'self' ? '' : ON_SIDE[side] ?? ruTargetSide(side).toLowerCase();
    // The same effect with no strength gives its length alone.
    const turns = describeEffect(like).detail;
    // "Защита (огонь)" splits into what it is and which element.
    const m = /^(.*?)\s*\((.+)\)$/.exec(label);
    if (!m) {
      // The strength first, the length after it, as on the card.
      const parts = described.detail.split(', ').filter(Boolean);
      const detail = [...parts.filter((p) => !/ход/.test(p)), ...parts.filter((p) => /ход/.test(p))]
        .join(' · ')
        .replace(/(^|\s)-(\d)/g, '$1−$2');
      const base = on ? `${label} (${on})` : label;
      const key = `plain|${change}|${base}|${detail}`;
      if (!groups.has(key)) {
        groups.set(key, { base, turns: '', change, byStrength: new Map(), plain: detail });
        order.push(key);
      }
      continue;
    }
    const kind = m[2];
    const base = m[1];
    const full = { detail: described.detail.replace(/(^|\s)-(\d)/g, '$1−$2') };
    const where = [on, turns].filter(Boolean).join(', ');
    const strength = full.detail.startsWith(turns) ? full.detail.slice(turns.length).replace(/^,\s*/, '') : full.detail;
    const key = `typed|${change}|${base}|${where}`;
    let group = groups.get(key);
    if (!group) {
      group = { base, turns: where, change, byStrength: new Map(), plain: null };
      groups.set(key, group);
      order.push(key);
    }
    const kinds = group.byStrength.get(strength) ?? [];
    // Elements run on in the middle of a line, so they are not capitalised there.
    kinds.push(kind.toLowerCase());
    group.byStrength.set(strength, kinds);
  }
  return order.map((key) => {
    const g = groups.get(key)!;
    if (g.plain !== null) return { text: `${g.base}${g.plain ? `: ${g.plain}` : ''}`, change: g.change };
    const parts = [...g.byStrength].map(([strength, kinds]) => `${kinds.join(', ')}${strength ? ` ${strength}` : ''}`);
    return { text: `${g.base}${g.turns ? ` (${g.turns})` : ''}: ${parts.join('; ')}`, change: g.change };
  });
};

/** Whom an effect lands on, when not the caster. */
const ON_SIDE: Record<string, string> = {
  enemy: 'на врага',
  ally: 'на союзника',
  all_allies: 'на союзников',
  all_enemies: 'на врагов',
};

/** "Защита от …": the damage type in the genitive. */
const RESIST_FROM: Record<string, string> = {
  all: 'всего урона',
  physical: 'физического урона',
  catting: 'режущего урона',
  crushing: 'дробящего урона',
  piercing: 'колющего урона',
  magic: 'магического урона',
  fire: 'огня',
  ice: 'льда',
  watering: 'воды',
  electricity: 'электричества',
  wind: 'ветра',
  sainting: 'святого урона',
  damning: 'проклятого урона',
};

/** "Усиление …": which damage grows. */
const BOOST_OF: Record<string, string> = {
  ...RESIST_FROM,
  fire: 'урона огнём',
  ice: 'урона льдом',
  watering: 'урона водой',
  electricity: 'урона электричеством',
  wind: 'урона ветром',
};

/** The legacy spellings old data may carry, on to the canonical keys. */
const TYPE_ALIASES: Record<string, string> = {
  slashing: 'catting', blunt: 'crushing', cold: 'ice', frost: 'ice', water: 'watering',
  lightning: 'electricity', electric: 'electricity', shock: 'electricity', air: 'wind',
  holy: 'sainting', light: 'sainting', dark: 'damning', shadow: 'damning', arcane: 'magic',
};

const fmt = (n: number) => String(Math.round(n * 100) / 100).replace('-', '−');

/**
 * A skill's effects as a list of properties for its card in a book, one per
 * line: "Защита от физического урона" — "7% · 1 ход". A resist, a damage boost
 * or a stat change of 0 does nothing and is left out.
 */
export const skillPropertyLines = <E extends EffectForLine>(
  effects: E[],
  changeOf: (e: E) => ValueChange = () => 'base',
): { label: string; value: string; change: ValueChange }[] => {
  const lines: { label: string; value: string; change: ValueChange }[] = [];
  for (const e of effects) {
    const name = e.effect_name.trim();
    const attr = (e.attribute_key ?? '').trim();
    const mag = e.magnitude ?? 0;
    const turns = e.duration ? ` · ${pluralizeTurns(e.duration)}` : '';
    // Whom it lands on, when not the caster: a debuff on the enemy must not read as one's own.
    const side = (e.target_side ?? 'self').toLowerCase();
    const on = side === 'self' ? '' : ` (${ON_SIDE[side] ?? ruTargetSide(side).toLowerCase()})`;
    const typeOf = (prefix: RegExp, attrPrefix: string) => {
      const raw = attr === attrPrefix
        ? 'all'
        : attr.startsWith(`${attrPrefix}_`)
          ? attr.slice(attrPrefix.length + 1)
          : name.replace(prefix, '').toLowerCase();
      return TYPE_ALIASES[raw] ?? raw;
    };
    if (/^(resist|vulnerability)\s*:/i.test(name) || attr.startsWith('percent_resist')) {
      if (!mag) continue;
      const type = typeOf(/^(resist|vulnerability)\s*:\s*/i, 'percent_resist');
      lines.push({ label: `Защита от ${RESIST_FROM[type] ?? ruDamageType(type).toLowerCase()}${on}`, value: `${fmt(mag)}%${turns}`, change: changeOf(e) });
      continue;
    }
    if (/^(buff|debuff)\s*:/i.test(name) || attr.startsWith('percent_damage')) {
      if (!mag) continue;
      const type = typeOf(/^(buff|debuff)\s*:\s*/i, 'percent_damage');
      const sign = mag > 0 ? '+' : '';
      lines.push({ label: `Усиление ${BOOST_OF[type] ?? ruDamageType(type).toLowerCase()}${on}`, value: `${sign}${fmt(mag)}%${turns}`, change: changeOf(e) });
      continue;
    }
    const d = describeEffect({ name, attribute: attr || undefined, magnitude: e.magnitude ?? undefined, duration: e.duration ?? undefined });
    if (name === 'StatModifier' && !mag) continue;
    // Anything else — a stat change, a bleed, a stun — reads as the battle log names it.
    // The length goes last, as on the lines above.
    const parts = d.detail.split(', ').filter(Boolean);
    const value = [...parts.filter((p) => !/ход/.test(p)), ...parts.filter((p) => /ход/.test(p))]
      .join(' · ')
      .replace(/(^|\s)-(\d)/g, '$1−$2');
    lines.push({ label: `${d.label}${on}`, value, change: changeOf(e) });
  }
  return lines;
};
