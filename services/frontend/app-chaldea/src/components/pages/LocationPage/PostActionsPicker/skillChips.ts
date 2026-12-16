import type { PostSkillOption, PostSkillTarget, PostSkillUse, SkillResourceAmount } from '../types';

/**
 * FEAT-238: pure helpers of the «Навыки» section of the post composer and of
 * the skill card on a post. No React here — easy to reason about and reuse.
 */

/** Russian plural of «пост» for n. */
export const postsWord = (n: number): string => {
  const a = Math.abs(n);
  if (a % 10 === 1 && a % 100 !== 11) return 'пост';
  if (a % 10 >= 2 && a % 10 <= 4 && !(a % 100 >= 12 && a % 100 <= 14)) return 'поста';
  return 'постов';
};

/** «ещё 2 поста». */
export const cooldownLeftText = (n: number): string => `ещё ${n} ${postsWord(n)}`;

/** Resource name in the genitive — «+45 HP», «+10 маны». */
export const RESOURCE_LABEL: Record<string, string> = {
  hp: 'HP',
  mana: 'маны',
  energy: 'энергии',
  stamina: 'выносливости',
};

export const resourceLabel = (resource: string): string => RESOURCE_LABEL[resource] ?? resource;

/** «+45 HP, +10 маны». */
export const amountsText = (rows: SkillResourceAmount[]): string =>
  rows.map((r) => `+${r.amount} ${resourceLabel(r.resource)}`).join(', ');

/** «30 маны · 5 энергии» — or «без затрат». */
export const skillCostText = (opt: Pick<PostSkillOption, 'cost_mana' | 'cost_energy'>): string => {
  const parts: string[] = [];
  if (opt.cost_mana > 0) parts.push(`${opt.cost_mana} маны`);
  if (opt.cost_energy > 0) parts.push(`${opt.cost_energy} энергии`);
  return parts.length > 0 ? parts.join(' · ') : 'без затрат';
};

/** What the skill does when aimed (shown under a chip that can take a target). */
export const skillEffectHint = (opt: PostSkillOption): string | null => {
  const parts: string[] = [];
  if (opt.peaceful.target.length > 0) parts.push(`цели: ${amountsText(opt.peaceful.target)}`);
  if (opt.peaceful.self.length > 0) parts.push(`себе: ${amountsText(opt.peaceful.self)}`);
  return parts.length > 0 ? `С целью — ${parts.join('; ')}` : null;
};

/** Targets offered for a skill: «self» skills — only the caster; «any» — everyone on the location. */
export const targetsForSkill = (opt: PostSkillOption, targets: PostSkillTarget[]): PostSkillTarget[] => {
  if (opt.targeting === 'none') return [];
  if (opt.targeting === 'self') return targets.filter((t) => t.is_self);
  return targets;
};

/** Summed mana / energy of the selected skills. */
export const selectedSkillCosts = (
  uses: PostSkillUse[],
  options: PostSkillOption[],
): { mana: number; energy: number } =>
  uses.reduce(
    (acc, u) => {
      const opt = options.find((o) => o.skill_id === u.skill_id);
      if (!opt) return acc;
      return { mana: acc.mana + opt.cost_mana, energy: acc.energy + opt.cost_energy };
    },
    { mana: 0, energy: 0 },
  );

/**
 * Client-side check of the SUM of the selected skills (the server is
 * authoritative and re-checks): «не хватает маны на все выбранные навыки».
 */
export const skillSumBlocker = (
  uses: PostSkillUse[],
  options: PostSkillOption[],
  currentMana: number | null,
  currentEnergy: number | null,
): string | null => {
  if (uses.length === 0 || currentMana === null || currentEnergy === null) return null;
  const { mana, energy } = selectedSkillCosts(uses, options);
  if (mana > currentMana) return 'Не хватает маны на все выбранные навыки';
  if (energy > currentEnergy) return 'Не хватает энергии на все выбранные навыки';
  return null;
};

/** «Исцеляющий свет → Ариэль» for the summary chip. */
export const skillChipLabel = (
  opt: Pick<PostSkillOption, 'name'>,
  targetId: number | null,
  targets: PostSkillTarget[],
): string => {
  if (targetId === null) return opt.name;
  const t = targets.find((x) => x.character_id === targetId);
  if (!t) return opt.name;
  return `${opt.name} → ${t.is_self ? 'на себя' : t.name}`;
};
