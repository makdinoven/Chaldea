/**
 * A skill's damage as the character would deal it now, not the bare number
 * written on the skill (FEAT-270).
 *
 * The battle engine (`battle-service/app/battle_engine.py::compute_damage_with_rolls`)
 * hits with `base + entry.amount`, where `base` is the character's damage for
 * the entry's weapon slot — eff(class main attribute) + the `damage` attribute
 * + that slot's weapon. The slot values come from `computeDamageValues`, the
 * one shared helper, so the books, the profile and the battle log agree.
 * Buffs, crits and the target's resists are left out: they depend on the fight.
 */
import type { DamageValues, DamageSlotLike } from '../components/ProfilePage/StatsTab/damage';
import { DAMAGE_TYPE_NAMES } from '../constants/items';
import { ruDamageType } from '../components/SkillTreeView/skillLabels';

export interface DamageContext {
  values: DamageValues;
  /** Equipped slots: an "all"-type hit takes its type from the weapon in its slot. */
  equipment: readonly (DamageSlotLike & { item?: { primary_damage_type?: string | null } | null })[];
}

export interface EntryLike {
  damage_type: string;
  amount: number | string;
  weapon_slot?: string | null;
}

const toNumber = (v: number | string | null | undefined): number => {
  const n = typeof v === 'number' ? v : Number.parseFloat(String(v ?? 0));
  return Number.isFinite(n) ? n : 0;
};

/** The character's damage for one damage entry of a skill, and its resolved type. */
export const entryDamageNow = (entry: EntryLike, ctx: DamageContext): { amount: number; type: string } => {
  // The engine's default slot is the main hand; "no_weapon" hits with attributes alone.
  const slot = entry.weapon_slot ?? 'main_weapon';
  const base =
    slot === 'no_weapon' ? ctx.values.unarmed : slot === 'additional_weapons' ? ctx.values.additional : ctx.values.main;
  const amount = Math.max(0, Math.round(base + toNumber(entry.amount)));
  let type = entry.damage_type;
  if (type === 'all') {
    const weapon = slot === 'no_weapon' ? null : ctx.equipment.find((s) => s.slot_type === slot);
    type = weapon?.item?.primary_damage_type || 'physical';
  }
  return { amount, type };
};

/** An "all"-type hit read outside a character: it takes the type of the weapon in its slot. */
export const WEAPON_DAMAGE_TYPE_TEXT = 'как у оружия';

/** «34 режущего»: an amount and its damage type, one wording for every skill card (FEAT-273). */
export const damageAmountText = (amount: number, type: string): string => {
  if (type === 'all') return `${amount} ${WEAPON_DAMAGE_TYPE_TEXT}`;
  const of = DAMAGE_TYPE_NAMES[type]?.of ?? ruDamageType(type).toLowerCase();
  return `${amount} ${of}`;
};

/**
 * One damage row of a skill as its card shows it (FEAT-273). With the character's
 * damage — what they would deal now, in the resolved type (an "all" row takes the
 * weapon's type): «34 режущего». Without it — the skill's own bonus on top of the
 * attribute + weapon base: «+5 режущего», «+5 как у оружия», or the bare type.
 */
export const skillHitText = (entry: EntryLike, ctx: DamageContext | null): string => {
  if (ctx) {
    const now = entryDamageNow(entry, ctx);
    return damageAmountText(now.amount, now.type);
  }
  const bonus = Math.round(toNumber(entry.amount) * 100) / 100;
  if (bonus === 0) {
    return entry.damage_type === 'all'
      ? `урон ${WEAPON_DAMAGE_TYPE_TEXT}`
      : `${(DAMAGE_TYPE_NAMES[entry.damage_type]?.label ?? ruDamageType(entry.damage_type)).toLowerCase()} урон`;
  }
  return `${bonus > 0 ? '+' : ''}${damageAmountText(bonus, entry.damage_type)}`;
};
