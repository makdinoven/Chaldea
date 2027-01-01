// FEAT-279: regions with their countries, for the item «Край происхождения» select and the
// cook's country → region groups of the recipe menu. Public locations-service lookups,
// loaded once per page session (a failed load is retried on the next mount).
import { useEffect, useState } from 'react';
import { fetchCountryOptions, fetchRegionLookup } from '../api/adminGeo';
import type { GeoOption, RegionLookupOption } from '../api/adminGeo';

export interface RegionDirectory {
  regions: RegionLookupOption[];
  countries: GeoOption[];
  regionById: Map<number, RegionLookupOption>;
  countryById: Map<number, GeoOption>;
}

let cached: Promise<RegionDirectory> | null = null;

const loadDirectory = (): Promise<RegionDirectory> => {
  if (!cached) {
    cached = Promise.all([fetchRegionLookup(), fetchCountryOptions()])
      .then(([regions, countries]) => ({
        regions,
        countries,
        regionById: new Map(regions.map((r) => [r.id, r])),
        countryById: new Map(countries.map((c) => [c.id, c])),
      }))
      .catch((e) => {
        cached = null;
        throw e;
      });
  }
  return cached;
};

const useRegionDirectory = (enabled = true) => {
  const [directory, setDirectory] = useState<RegionDirectory | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    loadDirectory()
      .then((d) => alive && setDirectory(d))
      .catch(() => alive && setError('Не удалось загрузить список краёв'));
    return () => {
      alive = false;
    };
  }, [enabled]);

  return { directory, error };
};

export default useRegionDirectory;
