import { useEffect, useState } from 'react';
import { fetchCountryOptions, type GeoOption } from '../../api/adminGeo';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { ENDING_WANTED_POINTS_MAX } from '../../types/quests';

/*
  FEAT-271 «Розыск за концовку»: the ending puts the completing character under the law — wanted points in one
  region or in every region of a country (the same law as for killing a resident: levels, decay, guards, jail).
*/

export type WantedScope = '' | 'region' | 'country';

export interface EndingWantedForm {
  scope: WantedScope;
  region_id: number | null;
  country_id: number | null;
  /** typed text */
  points: string;
}

export const emptyEndingWanted = (): EndingWantedForm => ({ scope: '', region_id: null, country_id: null, points: '' });

export const endingWantedFromRead = (s: {
  wanted_region_id?: number | null;
  wanted_country_id?: number | null;
  wanted_points?: number | null;
}): EndingWantedForm => {
  if (s.wanted_points == null) return emptyEndingWanted();
  if (s.wanted_region_id) return { scope: 'region', region_id: s.wanted_region_id, country_id: null, points: String(s.wanted_points) };
  if (s.wanted_country_id) return { scope: 'country', region_id: null, country_id: s.wanted_country_id, points: String(s.wanted_points) };
  return emptyEndingWanted();
};

export interface EndingWantedPayload {
  wanted_region_id: number | null;
  wanted_country_id: number | null;
  wanted_points: number | null;
}

/** Save payload or a Russian error text. */
export const endingWantedPayload = (w: EndingWantedForm, where: string): string | EndingWantedPayload => {
  if (!w.scope) return { wanted_region_id: null, wanted_country_id: null, wanted_points: null };
  const points = w.points.trim() === '' ? NaN : Number(w.points);
  if (!Number.isInteger(points) || points < 1 || points > ENDING_WANTED_POINTS_MAX) {
    return `${where}: очки розыска — целое число от 1 до ${ENDING_WANTED_POINTS_MAX}`;
  }
  if (w.scope === 'region') {
    if (!w.region_id) return `${where}: выберите край розыска`;
    return { wanted_region_id: w.region_id, wanted_country_id: null, wanted_points: points };
  }
  if (!w.country_id) return `${where}: выберите страну розыска`;
  return { wanted_region_id: null, wanted_country_id: w.country_id, wanted_points: points };
};

/** The law levels as seeded (character-service migration 039) — a hint for the points, not a rule. */
const LEVEL_HINTS: { points: number; label: string }[] = [
  { points: 1, label: 'Подозреваемый' },
  { points: 100, label: 'Нарушитель' },
  { points: 300, label: 'Преступник' },
  { points: 600, label: 'Злодей' },
  { points: 900, label: 'Враг края' },
];

const DIGITS_RE = /^\d*$/;
const FIELD = 'input-underline !text-sm w-full';

interface EndingWantedEditorProps {
  value: EndingWantedForm;
  onChange: (value: EndingWantedForm) => void;
}

const EndingWantedEditor = ({ value, onChange }: EndingWantedEditorProps) => {
  const [countries, setCountries] = useState<GeoOption[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const needCountries = value.scope === 'country';

  useEffect(() => {
    if (!needCountries || countries.length) return;
    let alive = true;
    fetchCountryOptions()
      .then((list) => {
        if (!alive) return;
        setCountries(list);
        setLoadError(null);
      })
      .catch(() => {
        if (alive) setLoadError('Не удалось загрузить список стран');
      });
    return () => {
      alive = false;
    };
  }, [needCountries, countries.length]);

  const set = (patch: Partial<EndingWantedForm>) => onChange({ ...value, ...patch });

  return (
    <div className="flex flex-col gap-2 sm:max-w-[620px]">
      <span className="text-white/50 text-xs">Розыск за концовку</span>
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        <label className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">Где разыскивают</span>
          <select
            value={value.scope}
            onChange={(e) => {
              const scope = e.target.value as WantedScope;
              onChange(scope ? { ...value, scope } : emptyEndingWanted());
            }}
            className={FIELD}
          >
            <option value="" className="bg-site-dark text-white">Без розыска</option>
            <option value="region" className="bg-site-dark text-white">В крае</option>
            <option value="country" className="bg-site-dark text-white">По всей стране</option>
          </select>
        </label>
        {value.scope === 'region' && (
          <div className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">Край</span>
            <EntityPicker kind="region" value={value.region_id} onChange={(id) => set({ region_id: id ?? null })} />
          </div>
        )}
        {value.scope === 'country' && (
          <label className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">Страна</span>
            <select
              value={value.country_id ?? ''}
              onChange={(e) => set({ country_id: e.target.value ? Number(e.target.value) : null })}
              className={FIELD}
            >
              <option value="" className="bg-site-dark text-white">— выберите —</option>
              {countries.map((c) => (
                <option key={c.id} value={c.id} className="bg-site-dark text-white">
                  {c.name}
                </option>
              ))}
            </select>
            {loadError && <span className="text-site-red text-xs">{loadError}</span>}
          </label>
        )}
        {value.scope && (
          <label className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">Очки розыска</span>
            <input
              inputMode="numeric"
              value={value.points}
              onChange={(e) => DIGITS_RE.test(e.target.value) && set({ points: e.target.value })}
              placeholder="например, 300"
              className={FIELD}
            />
          </label>
        )}
      </div>
      {value.scope && (
        <span className="text-white/40 text-xs leading-snug">
          Как за убийство жителя: очки прибавляются к розыску в {value.scope === 'country' ? 'каждом крае страны' : 'крае'},
          со временем спадают. Уровни:{' '}
          {LEVEL_HINTS.map((l) => `${l.label} — от ${l.points}`).join(', ')}. Повторная сдача того же задания розыск не
          удваивает.
        </span>
      )}
    </div>
  );
};

export default EndingWantedEditor;
