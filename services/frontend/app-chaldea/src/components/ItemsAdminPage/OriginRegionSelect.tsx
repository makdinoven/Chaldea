// FEAT-279: «Край происхождения» of an item — regions grouped by country; empty = not regional.
import { useMemo } from 'react';
import useRegionDirectory from '../../hooks/useRegionDirectory';

interface OriginRegionSelectProps {
  value: number | null;
  onChange: (regionId: number | null) => void;
  optionClass: string;
}

const NO_COUNTRY = 'Без страны';

const OriginRegionSelect = ({ value, onChange, optionClass }: OriginRegionSelectProps) => {
  const { directory, error } = useRegionDirectory();

  const groups = useMemo(() => {
    if (!directory) return [];
    const byCountry = new Map<string, { id: number; name: string }[]>();
    for (const region of directory.regions) {
      const country =
        (region.country_id !== null && directory.countryById.get(region.country_id)?.name) || NO_COUNTRY;
      byCountry.set(country, [...(byCountry.get(country) ?? []), region]);
    }
    return [...byCountry.entries()]
      .sort(([a], [b]) => a.localeCompare(b, 'ru'))
      .map(([country, regions]) => ({
        country,
        regions: [...regions].sort((a, b) => a.name.localeCompare(b.name, 'ru')),
      }));
  }, [directory]);

  const unknown = value !== null && directory !== null && !directory.regionById.has(value);

  return (
    <div className="flex flex-col gap-1 min-w-0">
      <select
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        disabled={!directory && !error}
        className="input-underline bg-transparent min-w-0"
      >
        <option value="" className={optionClass}>— не региональный —</option>
        {unknown && (
          <option value={value ?? ''} className={optionClass}>
            Край #{value} (не найден)
          </option>
        )}
        {groups.map((g) => (
          <optgroup key={g.country} label={g.country} className={optionClass}>
            {g.regions.map((r) => (
              <option key={r.id} value={r.id} className={optionClass}>
                {r.name}
              </option>
            ))}
          </optgroup>
        ))}
      </select>
      {error && <span className="text-site-red text-xs">{error}</span>}
    </div>
  );
};

export default OriginRegionSelect;
