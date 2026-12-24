import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Castle, Compass, Map as MapIcon } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import { fetchRegionMapDetails, type StandingPlace } from '../../../api/homeRegionMap';
import type { RegionDetailsData } from '../../../redux/slices/worldMapSlice';
import RegionInteractiveMap from '../../WorldPage/RegionInteractiveMap/RegionInteractiveMap';
import { buildCityMapItems, buildRegionMapData, cityMapMarkerDistrictId } from '../../WorldPage/RegionInteractiveMap/regionMapData';
import ScaledMap from '../../WorldPage/RegionInteractiveMap/ScaledMap';

type PanelState =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'ready'; region: RegionDetailsData };

export type HomeMapMode = 'region' | 'city';

/** What the hero knows about where the character stands (see useStandingPlace) */
export interface StandingInfo {
  loading: boolean;
  error: string | null;
  place: StandingPlace | null;
  reload: () => void;
}

interface RegionMapPanelProps {
  mode: HomeMapMode;
  standing: StandingInfo;
}

/**
 * FEAT-262: «Карта края» — the interactive map of the region the character stands in (same map as
 * /world/region/:id); «Карта города» — the city map of the city they are inside (same as ?district=:id).
 */
const RegionMapPanel = ({ mode, standing }: RegionMapPanelProps) => {
  const navigate = useNavigate();
  const regionId = standing.place?.regionId ?? null;
  const cityId = standing.place?.cityDistrictId ?? null;
  const standsAt = standing.place?.locationId ?? null;
  const [state, setState] = useState<PanelState>({ kind: 'loading' });

  const load = useCallback(async () => {
    if (!regionId) return;
    setState({ kind: 'loading' });
    try {
      setState({ kind: 'ready', region: await fetchRegionMapDetails(regionId) });
    } catch (err) {
      setState({ kind: 'error', message: apiErrorMessage(err, 'Не удалось загрузить карту края') });
    }
  }, [regionId]);

  useEffect(() => {
    void load();
  }, [load]);

  const region = state.kind === 'ready' ? state.region : null;
  const mapData = useMemo(() => (region && mode === 'region' ? buildRegionMapData(region) : null), [region, mode]);
  const city = useMemo(
    () => (region && mode === 'city' && cityId ? region.districts.find((d) => d.id === cityId) ?? null : null),
    [region, mode, cityId],
  );
  const cityItems = useMemo(() => (region && city ? buildCityMapItems(region, city.id) : []), [region, city]);
  // «Вы здесь» on a district marker when the location itself is not drawn on this map
  const markerDistrictId = useMemo(() => {
    if (!region || standsAt == null) return null;
    if (mode === 'region') return mapData?.cityMarkerByLocation.get(standsAt) ?? null;
    return city ? cityMapMarkerDistrictId(region, city.id, standsAt) : null;
  }, [region, mode, mapData, city, standsAt]);

  // Clicks behave as on the world page: a location opens, a city district opens its city map there
  const handleDistrictClick = (districtId: number) => {
    if (!region) return;
    const district = region.districts.find((d) => d.id === districtId);
    const item = region.map_items?.find((i) => i.type === 'district' && i.id === districtId);
    const hasCityMap = Boolean(district?.map_image_url || item?.map_image_url);
    navigate(hasCityMap ? `/world/region/${region.id}?district=${districtId}` : `/world/region/${region.id}`);
  };

  const retry = () => (standing.error ? standing.reload() : void load());
  const errorMessage = standing.error ?? (state.kind === 'error' ? state.message : null);

  if (errorMessage) {
    return (
      <div className="flex flex-col items-start gap-2 rounded-card border border-site-red/20 bg-black/30 px-4 py-3">
        <p className="text-sm text-site-red">{errorMessage}</p>
        <button type="button" onClick={retry} className="text-xs text-white/70 transition-colors duration-200 ease-site hover:text-site-blue">
          Повторить
        </button>
      </div>
    );
  }

  if (!standing.loading && !regionId) {
    return (
      <div className="flex flex-col items-center gap-2 rounded-card border border-dashed border-white/10 bg-black/20 px-4 py-8 text-center">
        <Compass size={24} strokeWidth={1.2} className="text-gold/60" />
        <p className="font-serif text-lg italic text-white/75">Персонаж сейчас вне края.</p>
        <Link to="/world" className="site-link text-sm !text-site-blue hover:!text-gold-light">
          Открыть карту мира →
        </Link>
      </div>
    );
  }

  if (standing.loading || state.kind === 'loading' || !region) {
    return <div className="aspect-[16/10] w-full animate-pulse rounded-card bg-white/[0.05]" aria-label="Загрузка карты" />;
  }

  if (mode === 'city') {
    if (!city?.map_image_url) {
      return (
        <div className="flex flex-col items-center gap-2 rounded-card border border-dashed border-white/10 bg-black/20 px-4 py-8 text-center">
          <Castle size={24} strokeWidth={1.2} className="text-gold/60" />
          <p className="font-serif text-lg italic text-white/75">Персонаж сейчас не в городе.</p>
        </div>
      );
    }
    return (
      <div className="flex min-w-0 flex-col gap-3">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
          <span className="flex min-w-0 items-center gap-2">
            <Castle size={14} className="shrink-0 text-gold" strokeWidth={1.6} />
            <span className="gold-text truncate text-sm font-medium uppercase tracking-[0.12em]">{city.name}</span>
          </span>
          <Link
            to={`/world/region/${region.id}?district=${city.id}`}
            className="text-xs text-white/60 transition-colors duration-200 ease-site hover:text-site-blue"
          >
            Открыть на карте мира →
          </Link>
        </div>
        <div>
          <ScaledMap>
            <RegionInteractiveMap
              mapImageUrl={city.map_image_url}
              mapItems={cityItems}
              neighborEdges={[]}
              currentLocationId={standsAt}
              currentDistrictId={markerDistrictId}
              onLocationClick={(id) => navigate(`/location/${id}`)}
              // a sub-district opens its card on the world page's city map, as there
              onDistrictClick={() => navigate(`/world/region/${region.id}?district=${city.id}`)}
              isCityMap
            />
          </ScaledMap>
        </div>
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
        <span className="flex min-w-0 items-center gap-2">
          <MapIcon size={14} className="shrink-0 text-gold" strokeWidth={1.6} />
          <span className="gold-text truncate text-sm font-medium uppercase tracking-[0.12em]">{region.name}</span>
        </span>
        <Link
          to={`/world/region/${region.id}`}
          className="text-xs text-white/60 transition-colors duration-200 ease-site hover:text-site-blue"
        >
          Открыть на карте мира →
        </Link>
      </div>
      {region.map_image_url && mapData ? (
        // the whole map (picture + markers) is scaled as one picture to the column width
        <div>
          <ScaledMap>
            <RegionInteractiveMap
              mapImageUrl={region.map_image_url}
              mapItems={mapData.mapItems}
              neighborEdges={mapData.neighborEdges}
              arrowEdges={mapData.arrowEdges}
              districts={mapData.districts}
              currentLocationId={standsAt}
              currentDistrictId={markerDistrictId}
              onLocationClick={(id) => navigate(`/location/${id}`)}
              onDistrictClick={handleDistrictClick}
              onArrowClick={(targetRegionId) => navigate(`/world/region/${targetRegionId}`)}
            />
          </ScaledMap>
        </div>
      ) : (
        <p className="rounded-card border border-dashed border-white/10 bg-black/20 px-4 py-6 text-center text-sm text-white/55">
          У этого края пока нет карты.
        </p>
      )}
    </div>
  );
};

export default RegionMapPanel;
