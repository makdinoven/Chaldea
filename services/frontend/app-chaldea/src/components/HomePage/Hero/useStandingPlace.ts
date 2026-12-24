import { useCallback, useEffect, useState } from 'react';
import { apiErrorMessage } from '../../../api/errors';
import { fetchStandingPlace, type StandingPlace } from '../../../api/homeRegionMap';
import { useAppSelector } from '../../../redux/store';
import type { StandingInfo } from './RegionMapPanel';

/**
 * FEAT-262: where the character stands — its region and the city it is inside. A few light reads
 * (location + its district chain), needed up front only to know whether to offer «Карта города».
 */
const useStandingPlace = (): StandingInfo => {
  const houseId = useAppSelector((state) => state.user.character?.current_house?.house_id ?? null);
  const locationId = useAppSelector((state) => state.user.character?.current_location?.id ?? null);
  const [place, setPlace] = useState<StandingPlace | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    setError(null);
    fetchStandingPlace(houseId, locationId)
      .then((p) => {
        if (alive) setPlace(p);
      })
      .catch((err) => {
        if (alive) setError(apiErrorMessage(err, 'Не удалось определить, где сейчас персонаж'));
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [houseId, locationId, attempt]);

  const reload = useCallback(() => setAttempt((n) => n + 1), []);
  return { loading, error, place, reload };
};

export default useStandingPlace;
