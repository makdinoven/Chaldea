// FEAT-262: the region- and city-map data derivation, shared by the world page and the home page maps.
// Moved verbatim out of WorldPage.tsx (its useMemo chains); pure functions of the region details.
import type { RegionDetailsData } from '../../../redux/slices/worldMapSlice';
import type { MapItem } from './RegionInteractiveMap';

export interface RegionMapData {
  /** every district id that lives inside a city map (recursively) */
  cityMapAllIds: Set<number>;
  mapItems: MapItem[];
  neighborEdges: RegionDetailsData['neighbor_edges'];
  arrowEdges: NonNullable<RegionDetailsData['arrow_edges']>;
  districts: {
    id: number;
    x: number | null;
    y: number | null;
    locations: { id: number; name: string; map_x: number | null; map_y: number | null }[];
  }[];
  /**
   * FEAT-262: location id -> the city district marker that stands for it on the region map (the location
   * lives inside that city's map, so the region map can only show «Вы здесь» on the city marker).
   */
  cityMarkerByLocation: Map<number, number>;
}

/** district id -> its parent district id, and location id -> the district it belongs to */
const districtIndex = (regionDetails: RegionDetailsData) => {
  const parentOf = new Map<number, number | null>();
  const districtOfLocation = new Map<number, number>();
  for (const d of regionDetails.districts) {
    parentOf.set(d.id, d.parent_district_id ?? null);
    for (const loc of d.locations) districtOfLocation.set(loc.id, d.id);
  }
  for (const item of regionDetails.map_items ?? []) {
    if (item.type === 'location' && item.district_id && !districtOfLocation.has(item.id)) {
      districtOfLocation.set(item.id, item.district_id);
    }
  }
  return { parentOf, districtOfLocation };
};

export const buildRegionMapData = (regionDetails: RegionDetailsData): RegionMapData => {
  // Set of all district IDs that belong inside a city map (recursively).
  const cityMapRootIds = new Set(
    regionDetails.districts.filter((d) => d.map_image_url).map((d) => d.id),
  );
  const cityMapAllIds = new Set(cityMapRootIds);
  const collectDescendants = (parentId: number) => {
    for (const d of regionDetails.districts) {
      if (d.parent_district_id === parentId && !cityMapAllIds.has(d.id)) {
        cityMapAllIds.add(d.id);
        collectDescendants(d.id);
      }
    }
  };
  for (const rootId of cityMapRootIds) collectDescendants(rootId);

  // Unified map items from backend map_items, or the client-side fallback
  const buildItems = (): MapItem[] => {
    // Use backend map_items if available, but filter out items that belong to districts with city maps
    if (regionDetails.map_items && regionDetails.map_items.length > 0) {
      return regionDetails.map_items.filter((item) => {
        if (item.type === 'location' && item.district_id && cityMapAllIds.has(item.district_id)) {
          return false;
        }
        if (item.type === 'district' && item.parent_district_id && cityMapAllIds.has(item.parent_district_id)) {
          return false;
        }
        return true;
      });
    }
    // Fallback: build client-side from districts + locations
    // Uses shared cityMapAllIds memo to filter out city-map districts
    const items: MapItem[] = [];

    for (const district of regionDetails.districts) {
      // Skip sub-districts that belong inside a city map
      if (district.parent_district_id && cityMapAllIds.has(district.parent_district_id)) {
        continue;
      }

      // Add district as map item if it has coordinates
      if (district.x != null && district.y != null) {
        items.push({
          id: district.id,
          name: district.name,
          type: 'district',
          map_icon_url: district.map_icon_url ?? null,
          map_x: district.x,
          map_y: district.y,
          marker_type: null,
          image_url: district.image_url ?? null,
        });
      }

      // Skip locations if this district is a city-map district
      if (cityMapAllIds.has(district.id)) {
        continue;
      }

      // Add locations
      for (const loc of district.locations) {
        if (loc.map_x != null && loc.map_y != null) {
          items.push({
            id: loc.id,
            name: loc.name,
            type: 'location',
            map_icon_url: loc.map_icon_url,
            map_x: loc.map_x,
            map_y: loc.map_y,
            marker_type: loc.marker_type,
            image_url: loc.image_url,
          });
        }
      }
    }

    return items;
  };
  const mapItems = buildItems();

  // Location / district IDs visible on the region map (for edge filtering / remapping)
  const regionLocationIds = new Set(mapItems.filter((item) => item.type === 'location').map((item) => item.id));
  const regionDistrictIds = new Set(mapItems.filter((item) => item.type === 'district').map((item) => item.id));

  // City-map-internal location IDs -> their parent district ID (paths draw to the district marker instead)
  const cityLocToDistrict = new Map<number, number>();
  for (const d of regionDetails.districts) {
    if (cityMapAllIds.has(d.id)) {
      for (const loc of d.locations) {
        cityLocToDistrict.set(loc.id, d.id);
      }
    }
  }

  // Remap city-map-internal endpoints to their parent district, keep edges whose both ends are visible
  const edges = regionDetails.neighbor_edges ?? [];
  const neighborEdges: typeof edges = [];
  const seen = new Set<string>();
  for (const e of edges) {
    const fromId = cityLocToDistrict.get(e.from_id) ?? e.from_id;
    const toId = cityLocToDistrict.get(e.to_id) ?? e.to_id;
    if (fromId === toId) continue; // skip self-loops
    if (!regionLocationIds.has(fromId) && !regionDistrictIds.has(fromId)) continue;
    if (!regionLocationIds.has(toId) && !regionDistrictIds.has(toId)) continue;
    const key = `${Math.min(fromId, toId)}-${Math.max(fromId, toId)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    neighborEdges.push({ ...e, from_id: fromId, to_id: toId });
  }

  // Districts: exclude city-map sub-districts, strip locations from city-map root districts
  const districts = regionDetails.districts
    .filter((d) => !(d.parent_district_id && cityMapAllIds.has(d.parent_district_id)))
    .map((d) => ({
      id: d.id,
      x: d.x,
      y: d.y,
      locations: cityMapAllIds.has(d.id)
        ? [] // City-map root district: don't pass its locations to region map
        : d.locations.map((l) => ({
            id: l.id,
            name: l.name,
            map_x: l.map_x,
            map_y: l.map_y,
          })),
    }));

  // FEAT-262: a location inside a city map -> the topmost city district (the one drawn on the region map)
  const { parentOf, districtOfLocation } = districtIndex(regionDetails);
  const cityMarkerByLocation = new Map<number, number>();
  for (const [locId, districtId] of districtOfLocation) {
    if (!cityMapAllIds.has(districtId)) continue;
    let root = districtId;
    for (let parent = parentOf.get(root); parent != null && cityMapAllIds.has(parent); parent = parentOf.get(root)) {
      root = parent;
    }
    cityMarkerByLocation.set(locId, root);
  }

  return {
    cityMapAllIds,
    mapItems,
    neighborEdges,
    arrowEdges: regionDetails.arrow_edges ?? [],
    districts,
    cityMarkerByLocation,
  };
};

/** City map items: locations of this district + its sub-districts (moved verbatim from WorldPage.tsx) */
export const buildCityMapItems = (regionDetails: RegionDetailsData, cityMapDistrictId: number): MapItem[] => {
  const items: MapItem[] = [];

  // Add locations belonging to this district (from map_items)
  if (regionDetails.map_items) {
    for (const item of regionDetails.map_items) {
      if (item.type === 'location' && item.district_id === cityMapDistrictId) {
        items.push(item);
      }
      // Sub-districts of this district
      if (item.type === 'district' && item.parent_district_id === cityMapDistrictId) {
        items.push(item);
      }
    }
  }

  // Fallback: also check districts array for locations
  if (items.length === 0) {
    const district = regionDetails.districts.find((d) => d.id === cityMapDistrictId);
    if (district) {
      for (const loc of district.locations) {
        items.push({
          id: loc.id,
          name: loc.name,
          type: 'location',
          map_icon_url: loc.map_icon_url,
          map_x: loc.map_x,
          map_y: loc.map_y,
          marker_type: loc.marker_type,
          image_url: loc.image_url,
        });
      }
      // Sub-districts
      for (const subD of regionDetails.districts) {
        if (subD.parent_district_id === cityMapDistrictId) {
          items.push({
            id: subD.id,
            name: subD.name,
            type: 'district',
            map_icon_url: subD.map_icon_url,
            map_x: subD.x,
            map_y: subD.y,
            marker_type: subD.marker_type ?? null,
            image_url: subD.image_url,
          });
        }
      }
    }
  }

  return items;
};

/**
 * FEAT-262: on the map of city `cityMapDistrictId`, the sub-district marker that stands for a location living
 * deeper inside it (null when the location sits right on this city map, or is not in this city at all).
 */
export const cityMapMarkerDistrictId = (
  regionDetails: RegionDetailsData,
  cityMapDistrictId: number,
  locationId: number | null,
): number | null => {
  if (locationId == null) return null;
  const { parentOf, districtOfLocation } = districtIndex(regionDetails);
  let d = districtOfLocation.get(locationId) ?? null;
  if (d == null || d === cityMapDistrictId) return null;
  while (d != null) {
    const parent = parentOf.get(d) ?? null;
    if (parent === cityMapDistrictId) return d;
    d = parent;
  }
  return null;
};
