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
