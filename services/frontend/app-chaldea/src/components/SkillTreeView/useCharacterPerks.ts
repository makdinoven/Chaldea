import { useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import type { CharacterPerk, PerksResponse } from '../../types/perks';

/**
 * The player's perks, for the celestial sphere on the table (FEAT-269): the
 * same list the profile shows. Null until loaded, and if it could not be.
 */
const useCharacterPerks = (characterId: number | null, enabled: boolean) => {
  const [perks, setPerks] = useState<CharacterPerk[] | null>(null);
  useEffect(() => {
    if (!enabled || !characterId) {
      setPerks(null);
      return;
    }
    let cancelled = false;
    axios
      .get<PerksResponse>(`/attributes/${characterId}/perks`)
      .then((res) => {
        if (!cancelled) setPerks(res.data.perks);
      })
      .catch(() => {
        if (!cancelled) toast.error('Не удалось загрузить перки для небесной сферы');
      });
    return () => {
      cancelled = true;
    };
  }, [characterId, enabled]);
  return perks;
};

export default useCharacterPerks;
