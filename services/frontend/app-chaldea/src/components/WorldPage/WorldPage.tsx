import { useEffect, useMemo, useState } from 'react';
import { useParams, useNavigate, useSearchParams, Link } from 'react-router-dom';
import { motion } from 'motion/react';
import toast from 'react-hot-toast';
import axios from 'axios';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  fetchFloatingStructures,
  selectFloatingStructures,
} from '../../redux/slices/floatingStructuresSlice';
import {
  selectAreas,
  selectHierarchyTree,
  selectClickableZones,
  selectAreaDetails,
  selectCountryDetails,
  selectRegionDetails,
  selectWorldMapLoading,
  selectDetailsLoading,
  selectWorldMapError,
  clearError,
} from '../../redux/slices/worldMapSlice';
import {
  fetchAreas,
  fetchAreaDetails,
  fetchClickableZones,
  fetchHierarchyTree,
  fetchCountryDetails,
  fetchRegionDetails,
} from '../../redux/actions/worldMapActions';
import type { ClickableZone } from '../../redux/actions/worldMapActions';
import HierarchyTree from './HierarchyTree/HierarchyTree';
import GameTimeWidget from './GameTimeWidget';
import WorldEvents from './Events/WorldEvents';
import WorldViewSwitch, { WORLD_EVENTS_TAB, type WorldView } from './Events/WorldViewSwitch';
import InteractiveMap from './InteractiveMap/InteractiveMap';
import RegionInteractiveMap from './RegionInteractiveMap/RegionInteractiveMap';
import ScaledMap from './RegionInteractiveMap/ScaledMap';
import RegionEconomyCard from './RegionEconomyCard';
import RegionReputationLine from './RegionReputationLine';
import type { HouseMarker, MapItem } from './RegionInteractiveMap/RegionInteractiveMap';
import {
  buildCityMapItems,
  buildRegionMapData,
  cityMapMarkerDistrictId,
  type RegionMapData,
} from './RegionInteractiveMap/regionMapData';
import { plotsInRegion } from '../../api/houses';
import { apiErrorMessage } from '../../api/errors';
import { hasRecommendedLevel } from '../../utils/recommendedLevel';
import ModalShell from '../CommonComponents/ModalShell/ModalShell';

type ViewLevel = 'world' | 'area' | 'country' | 'region';

/* Type alias (not interface): type literals get an implicit index signature,
   which useParams' `Record<string, string | undefined>` constraint requires. */
type RouteParams = {
  areaId?: string;
  countryId?: string;
  regionId?: string;
};

// Stable empties while the region details are not loaded (keep memo deps of consumers steady)
const EMPTY_MAP_ITEMS: MapItem[] = [];
const EMPTY_NEIGHBOR_EDGES: RegionMapData['neighborEdges'] = [];
const EMPTY_ARROW_EDGES: RegionMapData['arrowEdges'] = [];
const EMPTY_DISTRICTS: RegionMapData['districts'] = [];

const WorldPage = () => {
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const params = useParams<RouteParams>();

  const areas = useAppSelector(selectAreas);
  const hierarchyTree = useAppSelector(selectHierarchyTree);
  // The navigation tree slides in over the map, so the map can have the page's width.
  const [navOpen, setNavOpen] = useState(false);
  const clickableZones = useAppSelector(selectClickableZones);
  const areaDetails = useAppSelector(selectAreaDetails);
  const countryDetails = useAppSelector(selectCountryDetails);
  const regionDetails = useAppSelector(selectRegionDetails);
  const loading = useAppSelector(selectWorldMapLoading);
  const detailsLoading = useAppSelector(selectDetailsLoading);
  const error = useAppSelector(selectWorldMapError);

  // Get current user character info for auto-focus
  const userCharacter = useAppSelector((state) => state.user.character);
  const currentLocationId = userCharacter?.current_location?.id ?? null;

  // Map transition animation state
  const [mapTransition, setMapTransition] = useState<'idle' | 'zoom-out' | 'fade-in'>('idle');
  const [pendingNavigation, setPendingNavigation] = useState<string | null>(null);

  // District modal state
  const [selectedDistrictId, setSelectedDistrictId] = useState<number | null>(null);

  // City map view state: when a district has map_image_url, show its map instead of modal
  // Initialized from ?district= query param so browser back navigates correctly
  const districtParam = searchParams.get('district');
  const [cityMapDistrictId, setCityMapDistrictId] = useState<number | null>(
    districtParam ? Number(districtParam) : null,
  );

  // Determine view level from route params
  const viewLevel: ViewLevel = useMemo(() => {
    if (params.regionId) return 'region';
    if (params.countryId) return 'country';
    if (params.areaId) return 'area';
    return 'world';
  }, [params.areaId, params.countryId, params.regionId]);

  const entityId = useMemo(() => {
    if (params.regionId) return Number(params.regionId);
    if (params.countryId) return Number(params.countryId);
    if (params.areaId) return Number(params.areaId);
    return null;
  }, [params.areaId, params.countryId, params.regionId]);

  // FEAT-180: house plots placed on the region map
  const [houseMarkers, setHouseMarkers] = useState<HouseMarker[]>([]);
  useEffect(() => {
    setHouseMarkers([]);
    if (viewLevel !== 'region' || entityId == null) return undefined;
    let cancelled = false;
    plotsInRegion(entityId)
      .then((plots) => {
        if (cancelled) return;
        setHouseMarkers(plots
          .filter((p) => p.map_x != null && p.map_y != null)
          .map((p) => ({
            id: p.id,
            name: p.house?.name ?? p.name,
            map_x: p.map_x as number,
            map_y: p.map_y as number,
            location_id: p.location_id,
            owned: p.house !== null,
            salePrice: p.house?.sale_price ?? null,
            frozen: p.house?.status === 'frozen',
          })));
      })
      .catch((e) => {
        if (!cancelled) toast.error(apiErrorMessage(e, 'Не удалось загрузить дома региона'));
      });
    return () => {
      cancelled = true;
    };
  }, [viewLevel, entityId]);

  // Show error toast
  useEffect(() => {
    if (error) {
      toast.error(error);
      dispatch(clearError());
    }
  }, [error, dispatch]);

  // Fetch hierarchy tree on mount
  useEffect(() => {
    dispatch(fetchHierarchyTree());
  }, [dispatch]);

  // Floating structures (Citadel etc.) — fetched per-area in the data-fetching effect below
  const floatingStructures = useAppSelector(selectFloatingStructures);

  // Citadel mode: when ?citadel=<id> is set, switch into the Citadel's internal district view.
  // We resolve the structure -> internal_district_id -> region_id (via district details endpoint),
  // then dispatch fetchRegionDetails and set cityMapDistrictId. Back button clears ?citadel
  // and returns to the world view (not the region view).
  const citadelParam = searchParams.get('citadel');
  const citadelId = citadelParam ? Number(citadelParam) : null;

  // FEAT-262: the top-level world view (/world, /world/area/:id) switches between the map and «События мира»;
  // the events view is addressable as /world?tab=events. Deeper views (country, region, city) are map-only.
  const showViewSwitch = (viewLevel === 'world' || viewLevel === 'area') && citadelId == null;
  const worldView: WorldView =
    showViewSwitch && searchParams.get('tab') === WORLD_EVENTS_TAB ? 'events' : 'map';
  const handleWorldViewChange = (next: WorldView) => {
    if (next === worldView) return;
    // the map is /world (which forwards to the area map as before); events stay on /world so the URL is shareable
    navigate(next === 'events' ? `/world?tab=${WORLD_EVENTS_TAB}` : '/world');
  };

  useEffect(() => {
    if (citadelId == null) return;
    const structure = floatingStructures.find((s) => s.id === citadelId);
    if (!structure) {
      // Wait until floating structures are loaded
      if (floatingStructures.length === 0) return;
      toast.error('Плавающая структура не найдена');
      return;
    }
    if (structure.internal_district_id == null) {
      toast.error('У структуры не задана внутренняя карта');
      return;
    }
    let cancelled = false;
    (async () => {
      try {
        const { data } = await axios.get(
          `/locations/districts/${structure.internal_district_id}/details`,
        );
        if (cancelled) return;
        const regionId: number | null = data?.region_id ?? data?.region?.id ?? null;
        if (regionId == null) {
          toast.error('Не удалось определить регион внутренней карты Цитадели');
          return;
        }
        await dispatch(fetchRegionDetails(regionId));
        if (cancelled) return;
        setCityMapDistrictId(structure.internal_district_id ?? null);
      } catch {
        if (!cancelled) {
          toast.error('Не удалось загрузить внутреннюю карту Цитадели');
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [citadelId, floatingStructures, dispatch]);

  // Sync cityMapDistrictId from URL query param (handles browser back/forward).
  // In Citadel mode (?citadel=<id>) the district id is resolved by a dedicated effect below;
  // skip the reset here so it isn't clobbered.
  useEffect(() => {
    if (searchParams.get('citadel')) return;
    const paramValue = districtParam ? Number(districtParam) : null;
    setCityMapDistrictId(paramValue);
  }, [districtParam, searchParams]);

  // Reset district modal when changing route (but not city map — that's driven by query param)
  useEffect(() => {
    setSelectedDistrictId(null);
  }, [viewLevel, entityId]);

  // Fetch data based on view level
  useEffect(() => {
    switch (viewLevel) {
      case 'world':
        dispatch(fetchAreas());
        break;
      case 'area':
        if (entityId) {
          dispatch(fetchAreaDetails(entityId));
          dispatch(fetchClickableZones({ parentType: 'area', parentId: entityId }));
          dispatch(fetchFloatingStructures(entityId));
        }
        break;
      case 'country':
        if (entityId) {
          dispatch(fetchCountryDetails(entityId));
          dispatch(fetchClickableZones({ parentType: 'country', parentId: entityId }));
        }
        break;
      case 'region':
        if (entityId) {
          dispatch(fetchRegionDetails(entityId));
        }
        break;
    }
  }, [dispatch, viewLevel, entityId]);

  // Fetch clickable zones for world level (using first area)
  useEffect(() => {
    if (viewLevel === 'world' && areas.length > 0) {
      dispatch(fetchClickableZones({ parentType: 'area', parentId: areas[0].id }));
    }
  }, [dispatch, viewLevel, areas]);

  // Auto-focus on character's area/country when on world level.
  // Skip in Citadel mode (?citadel=<id>) — otherwise navigate() drops the query string
  // and the user is bounced from the Citadel internal map back to the area view.
  useEffect(() => {
    if (citadelId != null) return;
    // FEAT-262: /world?tab=events shows the events — no forwarding to the area map
    if (worldView === 'events') return;
    if (viewLevel === 'world' && areas.length >= 1 && !params.areaId) {
      navigate(`/world/area/${areas[0].id}`, { replace: true });
    }
  }, [viewLevel, areas, navigate, params.areaId, citadelId, worldView]);

  // Animated navigation: zoom-out → navigate → fade-in
  const animatedNavigate = (path: string) => {
    setMapTransition('zoom-out');
    setPendingNavigation(path);
    setTimeout(() => {
      navigate(path);
      setMapTransition('fade-in');
      setTimeout(() => setMapTransition('idle'), 400);
    }, 350);
  };

  // Trigger fade-in when view changes (e.g. via breadcrumbs or back button)
  useEffect(() => {
    if (!pendingNavigation) {
      setMapTransition('fade-in');
      const t = setTimeout(() => setMapTransition('idle'), 400);
      return () => clearTimeout(t);
    }
    setPendingNavigation(null);
  }, [viewLevel, entityId]);

  // Handle zone click - navigate to target
  const handleZoneClick = (zone: ClickableZone) => {
    if (zone.target_type === 'country') {
      animatedNavigate(`/world/country/${zone.target_id}`);
    } else if (zone.target_type === 'region') {
      animatedNavigate(`/world/region/${zone.target_id}`);
    } else if (zone.target_type === 'area') {
      animatedNavigate(`/world/area/${zone.target_id}`);
    }
  };

  // Handle location click from region view
  const handleLocationClick = (locationId: number) => {
    animatedNavigate(`/location/${locationId}`);
  };

  // Handle arrow click from region map — navigate to target region
  const handleArrowClick = (targetRegionId: number) => {
    animatedNavigate(`/world/region/${targetRegionId}`);
  };

  // Handle district click from region map
  const handleDistrictClick = (districtId: number) => {
    const district = regionDetails?.districts.find((d) => d.id === districtId);
    const mapItem = regionDetails?.map_items?.find((i) => i.type === 'district' && i.id === districtId);
    const hasMapImage = district?.map_image_url || mapItem?.map_image_url;
    if (hasMapImage) {
      // Animate transition to city map — persist in URL query param
      setMapTransition('zoom-out');
      setTimeout(() => {
        setSearchParams({ district: String(districtId) }, { replace: false });
        setMapTransition('fade-in');
        setTimeout(() => setMapTransition('idle'), 400);
      }, 350);
    } else {
      setSelectedDistrictId(districtId);
    }
  };

  // Handle back from city map to region map — remove query param
  const handleCityMapBack = () => {
    setSearchParams({}, { replace: false });
  };

  // Handle district click inside city map (sub-districts open modal)
  const handleCityMapDistrictClick = (districtId: number) => {
    setSelectedDistrictId(districtId);
  };

  // City map district data (declared before breadcrumbs so it can be used there)
  const cityMapDistrict = useMemo(() => {
    if (cityMapDistrictId == null || !regionDetails) return null;
    return regionDetails.districts.find((d) => d.id === cityMapDistrictId) ?? null;
  }, [cityMapDistrictId, regionDetails]);

  // Build breadcrumb
  const breadcrumbs = useMemo(() => {
    const items: { label: string; path: string }[] = [
      { label: 'Мир', path: '/world' },
    ];

    if (viewLevel === 'area' && areaDetails) {
      items.push({ label: areaDetails.name, path: `/world/area/${areaDetails.id}` });
    }

    if (viewLevel === 'country' && countryDetails) {
      // Try to find the area for this country from the hierarchy tree
      const parentArea = hierarchyTree.find((node) =>
        node.type === 'area' && node.children.some((c) => c.id === countryDetails.id && c.type === 'country'),
      );
      if (parentArea) {
        items.push({ label: parentArea.name, path: `/world/area/${parentArea.id}` });
      }
      items.push({ label: countryDetails.name, path: `/world/country/${countryDetails.id}` });
    }

    if (viewLevel === 'region' && regionDetails) {
      // Find parent path from hierarchy tree
      for (const area of hierarchyTree) {
        if (area.type !== 'area') continue;
        for (const country of area.children) {
          const regionNode = country.children.find((r) => r.type === 'region' && r.id === regionDetails.id);
          if (regionNode) {
            items.push({ label: area.name, path: `/world/area/${area.id}` });
            items.push({ label: country.name, path: `/world/country/${country.id}` });
            break;
          }
        }
      }
      // Also check root-level countries (no area)
      for (const node of hierarchyTree) {
        if (node.type === 'country') {
          const regionNode = node.children.find((r) => r.type === 'region' && r.id === regionDetails.id);
          if (regionNode) {
            items.push({ label: node.name, path: `/world/country/${node.id}` });
            break;
          }
        }
      }
      items.push({ label: regionDetails.name, path: `/world/region/${regionDetails.id}` });

      // Add city map breadcrumb if viewing a district map
      if (cityMapDistrict) {
        items.push({ label: cityMapDistrict.name, path: '#' });
      }
    }

    return items;
  }, [viewLevel, areaDetails, countryDetails, regionDetails, hierarchyTree, cityMapDistrict]);

  // Determine map image and title for current view
  const mapImageUrl = useMemo(() => {
    switch (viewLevel) {
      case 'world':
        return areas.length > 0 ? areas[0]?.map_image_url : null;
      case 'area':
        return areaDetails?.map_image_url ?? null;
      case 'country':
        return countryDetails?.map_image_url ?? null;
      case 'region':
        return regionDetails?.map_image_url ?? null;
      default:
        return null;
    }
  }, [viewLevel, areas, areaDetails, countryDetails, regionDetails]);

  const mapTitle = useMemo(() => {
    switch (viewLevel) {
      case 'world':
        return 'Игровой мир';
      case 'area':
        return areaDetails?.name ?? 'Область';
      case 'country':
        return countryDetails?.name ?? 'Страна';
      case 'region':
        return regionDetails?.name ?? 'Регион';
      default:
        return 'Карта';
    }
  }, [viewLevel, areaDetails, countryDetails, regionDetails]);

  // FEAT-262: the derivation lives in regionMapData.ts (shared with the home page map)
  const regionMapData = useMemo(
    () => (regionDetails ? buildRegionMapData(regionDetails) : null),
    [regionDetails],
  );
  const regionMapItems: MapItem[] = regionMapData?.mapItems ?? EMPTY_MAP_ITEMS;
  const regionNeighborEdges = regionMapData?.neighborEdges ?? EMPTY_NEIGHBOR_EDGES;
  const regionArrowEdges = regionMapData?.arrowEdges ?? EMPTY_ARROW_EDGES;
  const regionDistricts = regionMapData?.districts ?? EMPTY_DISTRICTS;

  // City map image URL
  const cityMapImageUrl = useMemo(() => {
    if (!cityMapDistrict) return null;
    return cityMapDistrict.map_image_url ?? null;
  }, [cityMapDistrict]);

  // City map items: locations belonging to this district + sub-districts (shared with the home page, FEAT-262)
  const cityMapItems: MapItem[] = useMemo(
    () => (cityMapDistrictId != null && regionDetails ? buildCityMapItems(regionDetails, cityMapDistrictId) : EMPTY_MAP_ITEMS),
    [cityMapDistrictId, regionDetails],
  );

  // FEAT-262: «Вы здесь» on a district marker when the character's location lives inside it
  const regionCurrentDistrictId =
    currentLocationId != null ? regionMapData?.cityMarkerByLocation.get(currentLocationId) ?? null : null;
  const cityCurrentDistrictId = useMemo(
    () =>
      cityMapDistrictId != null && regionDetails
        ? cityMapMarkerDistrictId(regionDetails, cityMapDistrictId, currentLocationId)
        : null,
    [cityMapDistrictId, regionDetails, currentLocationId],
  );

  // Flatten all locations from all districts for the list view
  const allRegionLocations = useMemo(() => {
    if (!regionDetails) return [];
    return regionDetails.districts.flatMap((d) => d.locations);
  }, [regionDetails]);

  // Get selected district data for modal
  const selectedDistrict = useMemo(() => {
    if (selectedDistrictId == null || !regionDetails) return null;
    return regionDetails.districts.find((d) => d.id === selectedDistrictId) ?? null;
  }, [selectedDistrictId, regionDetails]);

  // Sub-districts of the selected district, sorted by sort_order
  const selectedDistrictChildren = useMemo(() => {
    if (selectedDistrictId == null || !regionDetails) return [];
    return [...regionDetails.districts]
      .filter((d) => d.parent_district_id === selectedDistrictId)
      .sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
  }, [selectedDistrictId, regionDetails]);

  // For region view, render location list instead of polygon map
  const renderRegionContent = () => {
    if (!regionDetails) return null;

    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.3, ease: 'easeOut' }}
        className="flex-1 min-w-0"
      >
        <h2 className="gold-text text-2xl font-medium uppercase mb-2 text-center">
          {regionDetails.name}
        </h2>

        {regionDetails.recommended_level && (
          <p className="text-white/60 text-sm text-center mb-4">
            Рекомендуемый уровень: {regionDetails.recommended_level}
          </p>
        )}

        {userCharacter?.id && (
          <RegionReputationLine characterId={userCharacter.id} regionId={regionDetails.id} />
        )}
        <RegionEconomyCard regionId={regionDetails.id} />

        <div className="space-y-4">
          {regionDetails.districts.map((district) => (
            <div key={district.id} className="gray-bg p-4">
              <h3 className="gold-text text-lg font-medium uppercase mb-3">
                {district.name}
              </h3>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {district.locations.map((location) => (
                  <button
                    key={location.id}
                    onClick={() => handleLocationClick(location.id)}
                    className={`
                      flex items-center gap-3 p-3 rounded-card
                      transition-all duration-200 ease-site cursor-pointer
                      ${location.id === currentLocationId
                        ? 'bg-white/[0.12] gold-outline'
                        : 'bg-white/[0.05] hover:bg-white/[0.1]'}
                    `}
                  >
                    {/* Location image or placeholder */}
                    <div className="w-10 h-10 rounded-full overflow-hidden shrink-0 bg-site-dark">
                      {location.image_url ? (
                        <img
                          src={location.image_url}
                          alt={location.name}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <div className="w-full h-full flex items-center justify-center text-white/20 text-xs">
                          {MARKER_ICONS[location.marker_type] ?? '\u{1F4CD}'}
                        </div>
                      )}
                    </div>

                    <div className="min-w-0 text-left">
                      <p className="text-white text-sm font-medium truncate">
                        {location.name}
                      </p>
                      <div className="flex items-center gap-1">
                        <p className="text-white/40 text-xs">
                          {MARKER_LABELS[location.marker_type] ?? 'Локация'}
                        </p>
                        {renderBadgeTag(location.marker_type, location.recommended_level)}
                      </div>
                    </div>

                    {location.id === currentLocationId && (
                      <span className="ml-auto text-gold text-xs font-medium shrink-0">
                        Вы здесь
                      </span>
                    )}
                  </button>
                ))}
              </div>
            </div>
          ))}

          {regionDetails.districts.length === 0 && (
            <div className="text-center py-8">
              <p className="text-white/40 text-sm">В этом регионе пока нет зон</p>
            </div>
          )}
        </div>
      </motion.div>
    );
  };

  return (
    <div className="py-4">
      {/* Above the map: the navigation, where we are, and the season */}
      <div className="flex items-center gap-x-4 gap-y-2 mb-4 flex-wrap">
      <button
        onClick={() => setNavOpen(true)}
        className="flex items-center gap-2 shrink-0 px-3.5 py-2 rounded-card bg-site-bg border border-white/10
                   text-white/70 hover:text-white hover:border-gold-dark/60 text-sm transition-all duration-200 ease-site"
        aria-label="Открыть навигацию"
      >
        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 6h16M4 12h16M4 18h16" />
        </svg>
        Навигация
      </button>
      <nav className="flex items-center gap-2 flex-wrap text-sm min-w-0 flex-1">
        {breadcrumbs.map((crumb, index) => (
          <span key={crumb.path} className="flex items-center gap-2">
            {index > 0 && <span className="text-white/30">{'\u203A'}</span>}
            {index === breadcrumbs.length - 1 ? (
              <span className="text-gold">{crumb.label}</span>
            ) : (
              <Link
                to={crumb.path}
                className="site-link text-white/70 hover:text-site-blue transition-colors duration-200 ease-site"
              >
                {crumb.label}
              </Link>
            )}
          </span>
        ))}
      </nav>
      <div className="shrink-0 max-w-full px-3.5 py-2 rounded-card bg-site-bg border border-white/10">
        <GameTimeWidget inline />
      </div>
      </div>

      {showViewSwitch && (
        <div className="mb-4 flex justify-center">
          <WorldViewSwitch value={worldView} onChange={handleWorldViewChange} />
        </div>
      )}

      <HierarchyTree currentLocationId={currentLocationId} open={navOpen} onClose={() => setNavOpen(false)} />

      {worldView === 'events' ? (
        <WorldEvents />
      ) : (
      /* The map, the page's whole width */
      <div>

        {/* Map area with transition animation */}
        <div
          className="flex-1 min-w-0 transition-all ease-site"
          style={{
            transitionDuration: mapTransition === 'idle' ? '0ms' : '350ms',
            opacity: mapTransition === 'zoom-out' ? 0 : 1,
            transform:
              mapTransition === 'zoom-out'
                ? 'scale(1.15)'
                : mapTransition === 'fade-in'
                  ? 'scale(1)'
                  : 'scale(1)',
            filter: mapTransition === 'zoom-out' ? 'blur(4px)' : 'blur(0px)',
          }}
        >
        {(detailsLoading || loading) && !areaDetails && !countryDetails && !regionDetails ? (
          <div className="flex-1 flex items-center justify-center min-h-[400px]">
            <div className="flex flex-col items-center gap-3">
              <div className="w-8 h-8 border-2 border-gold/30 border-t-gold rounded-full animate-spin" />
              <p className="text-white/50 text-sm">Загрузка карты...</p>
            </div>
          </div>
        ) : (viewLevel === 'region' || (citadelId != null && cityMapDistrictId != null)) ? (
          cityMapDistrictId && cityMapImageUrl && cityMapDistrict ? (
            /* City map view for district */
            <div className="flex-1 min-w-0">
              <div className="flex items-center gap-3 mb-3">
                <button
                  onClick={handleCityMapBack}
                  className="text-white/50 hover:text-white text-sm bg-transparent border-none cursor-pointer transition-colors shrink-0 flex items-center gap-1"
                >
                  <span>&#9664;</span>
                  <span className="text-xs">{citadelId != null ? 'Назад к миру' : 'Назад к региону'}</span>
                </button>
              </div>
              <h2 className="gold-text text-2xl font-medium uppercase mb-2 text-center">
                {cityMapDistrict.name}
              </h2>
              <ScaledMap>
              <RegionInteractiveMap
                mapImageUrl={cityMapImageUrl}
                mapItems={cityMapItems}
                neighborEdges={[]}
                currentLocationId={currentLocationId}
                currentDistrictId={cityCurrentDistrictId}
                onLocationClick={handleLocationClick}
                onDistrictClick={handleCityMapDistrictClick}
                isCityMap
              />
              </ScaledMap>
            </div>
          ) : regionDetails?.map_image_url ? (
            <div className="flex-1 min-w-0">
              <h2 className="gold-text text-2xl font-medium uppercase mb-2 text-center">
                {regionDetails.name}
              </h2>
              {hasRecommendedLevel(regionDetails.recommended_level) && (
                <p className="text-white/60 text-sm text-center mb-4">
                  Рекомендуемый уровень: {regionDetails.recommended_level}
                </p>
              )}
              {userCharacter?.id && (
                <RegionReputationLine characterId={userCharacter.id} regionId={regionDetails.id} />
              )}
              <RegionEconomyCard regionId={regionDetails.id} />
              <ScaledMap>
              <RegionInteractiveMap
                mapImageUrl={regionDetails.map_image_url}
                mapItems={regionMapItems}
                neighborEdges={regionNeighborEdges}
                arrowEdges={regionArrowEdges}
                districts={regionDistricts}
                currentLocationId={currentLocationId}
                currentDistrictId={regionCurrentDistrictId}
                onLocationClick={handleLocationClick}
                onDistrictClick={handleDistrictClick}
                onArrowClick={handleArrowClick}
                houseMarkers={houseMarkers}
                onHouseClick={(house) => navigate(`/location/${house.location_id}`)}
              />
              </ScaledMap>
            </div>
          ) : (
            renderRegionContent()
          )
        ) : (
          <InteractiveMap
            mapImageUrl={mapImageUrl}
            clickableZones={clickableZones}
            onZoneClick={handleZoneClick}
            title={mapTitle}
            countries={
              viewLevel === 'area'
                ? areaDetails?.countries?.map((c) => ({ id: c.id, emblem_url: c.emblem_url }))
                : viewLevel === 'world' && areaDetails?.countries
                  ? areaDetails.countries.map((c) => ({ id: c.id, emblem_url: c.emblem_url }))
                  : undefined
            }
            showFloatingStructures={viewLevel === 'area' && citadelId == null && cityMapDistrictId == null}
          />
        )}
        </div>
      </div>
      )}

      {/* District contents modal — its list scrolls inside it, however long */}
      <ModalShell
        open={selectedDistrict != null}
        onClose={() => setSelectedDistrictId(null)}
        title={selectedDistrict?.name}
        headerStart={
          selectedDistrict?.parent_district_id != null ? (
            <button
              onClick={() => setSelectedDistrictId(selectedDistrict.parent_district_id!)}
              className="text-white/50 hover:text-white text-sm bg-transparent border-none cursor-pointer transition-colors shrink-0"
              title="Назад"
              aria-label="Назад"
            >
              &#9664;
            </button>
          ) : null
        }
      >
        {selectedDistrict && (
          <>

            {/* Unified list: sub-zones + locations mixed, sorted by sort_order */}
            {(() => {
              const sortedLocations = [...selectedDistrict.locations].map((loc) => ({
                ...loc,
                _kind: 'location' as const,
              }));
              const sortedSubZones = selectedDistrictChildren.map((z) => ({
                ...z,
                _kind: 'zone' as const,
              }));
              const allItems = [...sortedLocations, ...sortedSubZones].sort(
                (a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0),
              );

              if (allItems.length === 0) {
                return <p className="text-white/40 text-sm">В этой зоне пока нет элементов</p>;
              }

              return (
                <div className="space-y-2">
                  {allItems.map((item) =>
                    item._kind === 'zone' ? (
                      <button
                        key={`zone-${item.id}`}
                        onClick={() => setSelectedDistrictId(item.id)}
                        className="w-full flex items-center gap-3 p-3 rounded-card transition-all duration-200 ease-site cursor-pointer text-left bg-amber-600/10 hover:bg-amber-600/20"
                      >
                        <div className="w-9 h-9 rounded overflow-hidden shrink-0 border border-amber-400/40 bg-amber-600/30 flex items-center justify-center">
                          {item.map_icon_url ? (
                            <img src={item.map_icon_url} alt={item.name} className="w-full h-full object-cover" />
                          ) : (
                            <span className="text-amber-300/70 text-xs">&#9670;</span>
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="text-amber-200 text-sm font-medium truncate">{item.name}</p>
                          <div className="flex items-center gap-1">
                            <p className="text-white/40 text-xs">
                              {item.locations.length} {item.locations.length === 1 ? 'локация' : 'локаций'}
                            </p>
                            {renderBadgeTag(item.marker_type, item.recommended_level)}
                          </div>
                        </div>
                        <span className="ml-auto text-white/30 text-sm shrink-0">&#9654;</span>
                      </button>
                    ) : (
                      <button
                        key={`loc-${item.id}`}
                        onClick={() => {
                          setSelectedDistrictId(null);
                          handleLocationClick(item.id);
                        }}
                        className={`
                          w-full flex items-center gap-3 p-3 rounded-card
                          transition-all duration-200 ease-site cursor-pointer text-left
                          ${item.id === currentLocationId
                            ? 'bg-white/[0.12] gold-outline'
                            : 'bg-white/[0.05] hover:bg-white/[0.1]'}
                        `}
                      >
                        <div className="w-9 h-9 rounded-full overflow-hidden shrink-0 bg-site-dark">
                          {item.image_url ? (
                            <img src={item.image_url} alt={item.name} className="w-full h-full object-cover" />
                          ) : (
                            <div className="w-full h-full flex items-center justify-center text-white/20 text-xs">
                              {MARKER_ICONS[item.marker_type] ?? '\u{1F4CD}'}
                            </div>
                          )}
                        </div>
                        <div className="min-w-0">
                          <p className="text-white text-sm font-medium truncate">{item.name}</p>
                          <div className="flex items-center gap-1">
                            <p className="text-white/40 text-xs">
                              {MARKER_LABELS[item.marker_type] ?? 'Локация'}
                            </p>
                            {renderBadgeTag(item.marker_type, item.recommended_level)}
                          </div>
                        </div>
                        {item.id === currentLocationId && (
                          <span className="ml-auto text-gold text-xs font-medium shrink-0">
                            Вы здесь
                          </span>
                        )}
                      </button>
                    ),
                  )}
                </div>
              );
            })()}

            {/* Sub-districts (nested zones) */}
            {regionDetails && (() => {
              // Find districts that could be sub-districts
              // Since the DB doesn't have parent_id on districts, we just show this district's contents
              // Sub-districts would need a parent_id field; for now this section is reserved
              return null;
            })()}
          </>
        )}
      </ModalShell>
    </div>
  );
};

const MARKER_ICONS: Record<string, string> = {
  safe: '\u{1F3E0}',
  dangerous: '\u{2694}\uFE0F',
  dungeon: '\u{1F3F0}',
  farm: '\u{1F479}',
};

const MARKER_LABELS: Record<string, string> = {
  safe: 'Безопасная',
  dangerous: 'Опасная',
  dungeon: 'Подземелье',
  farm: 'Фарм',
};

const MARKER_BADGE_COLORS: Record<string, string> = {
  safe: 'text-green-400',
  dangerous: 'text-red-400',
  dungeon: 'text-purple-400',
  farm: 'text-orange-400',
};

const renderBadgeTag = (markerType?: string | null, recommendedLevel?: number | null) => {
  const icon = MARKER_ICONS[markerType ?? ''] ?? '';
  const label = MARKER_LABELS[markerType ?? ''] ?? '';
  const color = MARKER_BADGE_COLORS[markerType ?? ''] ?? 'text-white/50';
  const showLevel = (markerType === 'dangerous' || markerType === 'farm') && recommendedLevel;
  const levelStr = showLevel ? `\u0423\u0440.${recommendedLevel}` : '';
  const parts = [icon, label, levelStr ? `\u{00B7} ${levelStr}` : ''].filter(Boolean).join(' ');
  if (!parts) return null;
  return (
    <span className={`text-[10px] bg-black/20 px-1.5 py-0.5 rounded whitespace-nowrap ${color}`}>
      {parts}
    </span>
  );
};

export default WorldPage;
