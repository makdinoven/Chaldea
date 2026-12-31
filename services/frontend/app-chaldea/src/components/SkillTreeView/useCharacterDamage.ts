import { useEffect, useMemo } from 'react';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  fetchAttributes,
  fetchEquipment,
  selectAttributes,
  selectEquipment,
  selectEquipmentRules,
} from '../../redux/slices/profileSlice';
import type { CharacterAttributes } from '../../redux/slices/profileSlice';
import { computeDamageValues } from '../ProfilePage/StatsTab/damage';
import type { DamageContext } from '../../utils/skillDamage';

/**
 * The viewer's class (its main attribute drives the damage): the equipment rules the
 * profile loads, else the account's current character.
 */
export const useViewerClassId = (): number | null => {
  const equipmentRules = useAppSelector(selectEquipmentRules);
  const userClassId = useAppSelector(
    (s) => (s.user.character as Record<string, unknown> | null)?.id_class,
  ) as number | undefined;
  return equipmentRules?.class_id ?? userClassId ?? null;
};

/**
 * The character's damage per weapon slot, for showing a skill's hit as what
 * they would deal now (FEAT-270). Reads the profile's attributes and equipment;
 * with `load`, fetches them first (the skill tree page has not loaded the
 * profile). Null until both have arrived.
 *
 * FEAT-273: `attributesOverride` — the battle's own snapshot of the participant
 * (what the engine hits with). Then only the equipment is fetched (the weapons'
 * effective damage and type are not in the battle state), once per mount.
 */
const useCharacterDamage = (
  characterId: number | null,
  classId: number | null | undefined,
  load: boolean,
  attributesOverride?: Record<string, number> | null,
): DamageContext | null => {
  const dispatch = useAppDispatch();
  const attributes = useAppSelector(selectAttributes);
  const equipment = useAppSelector(selectEquipment);
  const hasOverride = !!attributesOverride;

  useEffect(() => {
    if (!load || characterId === null) return;
    // Failures are shown by the profile slice's own error state; the hit then reads «…».
    if (!hasOverride) void dispatch(fetchAttributes(characterId));
    void dispatch(fetchEquipment(characterId));
  }, [load, characterId, hasOverride, dispatch]);

  return useMemo(() => {
    const source = attributesOverride
      ? ({ ...(attributes ?? {}), ...attributesOverride } as CharacterAttributes)
      : attributes;
    return source ? { values: computeDamageValues(source, classId, equipment), equipment } : null;
  }, [attributes, attributesOverride, classId, equipment]);
};

export default useCharacterDamage;
