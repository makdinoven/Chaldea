import { useEffect, useMemo } from 'react';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  fetchAttributes,
  fetchEquipment,
  selectAttributes,
  selectEquipment,
} from '../../redux/slices/profileSlice';
import { computeDamageValues } from '../ProfilePage/StatsTab/damage';
import type { DamageContext } from '../../utils/skillDamage';

/**
 * The character's damage per weapon slot, for showing a skill's hit as what
 * they would deal now (FEAT-270). Reads the profile's attributes and equipment;
 * with `load`, fetches them first (the skill tree page has not loaded the
 * profile). Null until both have arrived.
 */
const useCharacterDamage = (
  characterId: number | null,
  classId: number | null | undefined,
  load: boolean,
): DamageContext | null => {
  const dispatch = useAppDispatch();
  const attributes = useAppSelector(selectAttributes);
  const equipment = useAppSelector(selectEquipment);

  useEffect(() => {
    if (!load || characterId === null) return;
    // Failures are shown by the profile slice's own error state; the hit then reads «…».
    void dispatch(fetchAttributes(characterId));
    void dispatch(fetchEquipment(characterId));
  }, [load, characterId, dispatch]);

  return useMemo(
    () => (attributes ? { values: computeDamageValues(attributes, classId, equipment), equipment } : null),
    [attributes, classId, equipment],
  );
};

export default useCharacterDamage;
