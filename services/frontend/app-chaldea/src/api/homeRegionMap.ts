// FEAT-262 — the home hero's «Карта края» / «Карта города» tabs and «Ты сейчас в» card: where the character
// stands (region, city) and the map data.
// Only existing locations-service reads are used (location / district details, region details).
import axios from 'axios';
import { BASE_URL } from './api';
import { getHouse } from './houses';
import type { RegionDetailsData } from '../redux/slices/worldMapSlice';

interface LocationRegionRef {
  region_id?: number | null;
  district_id?: number | null;
  image_url?: string | null;
}

interface DistrictRegionRef {
  region_id?: number | null;
  parent_district_id?: number | null;
  map_image_url?: string | null;
}

/** The location a house room belongs to (the house's plot location) */
export const fetchHouseLocationId = async (houseId: number): Promise<number | null> => {
  const house = await getHouse(houseId);
  return typeof house?.location_id === 'number' ? house.location_id : null;
};

/** Districts nest only a few levels deep; the walk up stops here whatever the data says */
const MAX_DISTRICT_DEPTH = 8;

export interface StandingPlace {
  /** the location the character stands in (for a house room — the house's own location) */
  locationId: number;
  regionId: number | null;
  /** the topmost district with its own city map that contains the location, if any */
  cityDistrictId: number | null;
}

/**
 * Where the character stands, as the home maps need it: location → its region (the location's own
 * `region_id`, or its district's) and the city it is inside (the topmost ancestor district with a city map).
 * null = the character stands nowhere (no location).
 */
export const fetchStandingPlace = async (houseId: number | null, locationId: number | null): Promise<StandingPlace | null> => {
  const at = houseId ? await fetchHouseLocationId(houseId) : locationId;
  if (!at) return null;
  const { data } = await axios.get<LocationRegionRef>(`${BASE_URL}/locations/${at}/details`);
  let regionId = data?.region_id ?? null;
  let cityDistrictId: number | null = null;
  let districtId = data?.district_id ?? null;
  for (let depth = 0; districtId && depth < MAX_DISTRICT_DEPTH; depth++) {
    const district = (await axios.get<DistrictRegionRef>(`${BASE_URL}/locations/districts/${districtId}/details`)).data;
    regionId = regionId ?? district?.region_id ?? null;
    if (district?.map_image_url) cityDistrictId = districtId;
    districtId = district?.parent_district_id ?? null;
  }
  return { locationId: at, regionId, cityDistrictId };
};

/** FEAT-262: the picture of a location for the hero's «Ты сейчас в» card (null = no picture) */
export const fetchLocationImage = async (locationId: number): Promise<string | null> => {
  const { data } = await axios.get<LocationRegionRef>(`${BASE_URL}/locations/${locationId}/details`);
  return data?.image_url || null;
};

/** The same payload the world page's region map reads (`fetchRegionDetails`), without touching its slice */
export const fetchRegionMapDetails = async (regionId: number): Promise<RegionDetailsData> =>
  (await axios.get<RegionDetailsData>(`${BASE_URL}/locations/regions/${regionId}/details`)).data;
