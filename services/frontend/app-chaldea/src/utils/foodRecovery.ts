/**
 * Instant recovery of a consumable, in words (FEAT-274).
 *
 * A positive value restores the resource ("+50 здоровья"). A negative one is
 * harmful food or drink: eating it takes the resource away at once
 * ("−25 здоровья сразу"; HP never drops below 1 on the server).
 */

export type RecoveryField = 'health_recovery' | 'mana_recovery' | 'energy_recovery' | 'stamina_recovery';

export type RecoverySource = Partial<Record<RecoveryField, number | null>>;

/** Resource names in the genitive: "+50 здоровья", "−10 маны сразу". */
export const RECOVERY_GENITIVE: Record<RecoveryField, string> = {
  health_recovery: 'здоровья',
  mana_recovery: 'маны',
  energy_recovery: 'энергии',
  stamina_recovery: 'выносливости',
};

const RECOVERY_ORDER: RecoveryField[] = ['health_recovery', 'mana_recovery', 'energy_recovery', 'stamina_recovery'];

/** Typographic minus for harmful values. */
const MINUS = '\u2212';

export interface RecoveryPart {
  field: RecoveryField;
  value: number;
  text: string;
  harmful: boolean;
}

export const isRecoveryField = (field: string): field is RecoveryField => field in RECOVERY_GENITIVE;

/** "−25 здоровья сразу" for a harmful value, "+25 здоровья" for a restore. */
export const recoveryText = (field: RecoveryField, value: number): string =>
  value < 0 ? `${MINUS}${Math.abs(value)} ${RECOVERY_GENITIVE[field]} сразу` : `+${value} ${RECOVERY_GENITIVE[field]}`;

/** The non-zero instant recoveries of an item, restores and harm alike. */
export const recoveryParts = (item: RecoverySource): RecoveryPart[] =>
  RECOVERY_ORDER.flatMap((field) => {
    const value = item[field];
    if (typeof value !== 'number' || value === 0) return [];
    return [{ field, value, text: recoveryText(field, value), harmful: value < 0 }];
  });
