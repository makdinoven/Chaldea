import type { RootState } from '../../../redux/store';

type HomeCharacter = NonNullable<RootState['user']['character']>;

export interface CurrentPlace {
  label: string;
  to: string;
}

/** Where the character stands now: the house room (FEAT-180) wins over the location; null when unknown */
export const currentPlace = (character: HomeCharacter | null): CurrentPlace | null => {
  if (!character) return null;
  const house = character.current_house;
  if (house) {
    return {
      label: `${house.house_name} · ${house.room_name}`,
      to: `/houses/${house.house_id}/room/${house.room_id}`,
    };
  }
  const loc = character.current_location;
  if (loc) return { label: loc.name, to: `/location/${loc.id}` };
  return null;
};

/** The «Раса · Класс» line; the /users/me fields are untyped extras of the character payload */
export const raceClassLine = (character: HomeCharacter): string | null => {
  const parts = [character.race_name, character.subrace_name, character.class_name].filter(
    (p): p is string => typeof p === 'string' && p.trim().length > 0,
  );
  return parts.length ? parts.join(' · ') : null;
};
