import type { GeoOption } from '../../../api/adminGeo';
import type { NpcKnowledgeLayer, NpcKnowledgeTopic } from '../../../types/npcKnowledge';
import { EntityPicker } from '../DungeonsPage/editor/pickers';

/*
  FEAT-261 — the «о чём» of a knowledge card for its layer: nothing for the world, a country
  select, a region search (by name or id), a craft / organisation select from the directory.
  `value` 0 / null = not chosen.
*/

interface NpcKnowledgeTargetPickerProps {
  layer: NpcKnowledgeLayer;
  value: number | null;
  onChange: (id: number | null) => void;
  countries: GeoOption[];
  topics: NpcKnowledgeTopic[];
  /** Filter mode: an empty option reads «Все», not «Выберите» */
  allowAll?: boolean;
}

const NpcKnowledgeTargetPicker = ({
  layer,
  value,
  onChange,
  countries,
  topics,
  allowAll = false,
}: NpcKnowledgeTargetPickerProps) => {
  if (layer === 'world') {
    return <span className="text-white/40 text-sm">Знают все жители</span>;
  }

  if (layer === 'region') {
    return (
      <div className="w-full sm:max-w-[360px] min-w-0">
        <EntityPicker kind="region" value={value} onChange={onChange} />
      </div>
    );
  }

  const options =
    layer === 'country'
      ? countries.map((c) => ({ id: c.id, name: c.name }))
      : topics.filter((t) => t.kind === layer).map((t) => ({ id: t.id, name: t.name }));

  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      className="input-underline !text-sm w-full sm:max-w-[360px]"
    >
      <option value="" className="bg-site-dark text-white">
        {allowAll ? 'Все' : layer === 'country' ? 'Выберите страну' : 'Выберите из справочника'}
      </option>
      {options.map((o) => (
        <option key={o.id} value={o.id} className="bg-site-dark text-white">
          {o.name}
        </option>
      ))}
    </select>
  );
};

export default NpcKnowledgeTargetPicker;
