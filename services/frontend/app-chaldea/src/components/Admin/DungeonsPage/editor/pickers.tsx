import { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import useDebounce from '../../../../hooks/useDebounce';
import { searchLocations } from '../../../../api/startingPoints';
import {
  lookupAssignCharacters,
  searchAssignCharacters,
  type AssignCharacterOption,
} from '../../../../api/questAssignmentsAdmin';

/*
  Pickers for the dungeon admin: an item, a mob or a location is found by its
  name or its id and shown by name — no more typing bare ids.
*/

export interface Option {
  id: number;
  label: string;
  /** A second line: level and tier, the location's region… */
  sub?: string;
}

export type Kind =
  | 'item'
  | 'mob'
  | 'location'
  | 'npc'
  | 'quest'
  | 'district'
  | 'skill'
  | 'region'
  | 'dungeon'
  | 'character';

const TIER_LABELS: Record<string, string> = { normal: 'обычный', elite: 'элитный', boss: 'босс' };
const SEARCH_LIMIT = 20;
const BULK_MAX = 100;

// Names already looked up, for every picker on the page.
const known: Record<Kind, Map<number, Option>> = {
  item: new Map(), mob: new Map(), location: new Map(), npc: new Map(), quest: new Map(), district: new Map(),
  skill: new Map(), region: new Map(), dungeon: new Map(), character: new Map(),
};
const remember = (kind: Kind, options: Option[]) => options.forEach((o) => known[kind].set(o.id, o));

interface ItemCard {
  id: number;
  name: string;
  item_type?: string;
  item_rarity?: string;
  rarity?: string;
}
interface MobRow {
  id: number;
  name: string;
  level: number;
  tier: string;
}

const itemOption = (i: ItemCard): Option => ({ id: i.id, label: i.name, sub: `#${i.id}` });
const mobOption = (m: MobRow): Option => ({
  id: m.id,
  label: m.name,
  sub: `#${m.id} · ур. ${m.level} · ${TIER_LABELS[m.tier] ?? m.tier}`,
});

interface NpcRow {
  id: number;
  name: string;
  level: number;
  npc_role?: string | null;
}
interface QuestRow {
  id: number;
  title: string;
  npc_id: number | null;
  source_type?: string;
}

const npcOption = (n: NpcRow): Option => ({
  id: n.id,
  label: n.name,
  sub: [`#${n.id}`, `ур. ${n.level}`, n.npc_role].filter(Boolean).join(' · '),
});
interface SkillRow {
  id: number;
  name: string;
  skill_type?: string;
  is_mob_skill?: boolean;
}
// FEAT-218: skills for the dialogue action «Обучение навыку».
const skillOption = (sk: SkillRow): Option => ({
  id: sk.id,
  label: sk.name,
  sub: [`#${sk.id}`, sk.skill_type, sk.is_mob_skill ? 'навык моба' : null].filter(Boolean).join(' · '),
});
const questOption = (q: QuestRow): Option => ({
  id: q.id,
  label: q.title,
  // FEAT-222..224: board / item / place / personal quests have no giver NPC
  sub: q.npc_id ? `#${q.id} · НПС #${q.npc_id}` : `#${q.id}${q.source_type === 'personal' ? ' · персональное' : ''}`,
});

// The admin quest list has no search: it is loaded once and filtered here.
let questCache: Promise<Option[]> | null = null;
const allQuests = (): Promise<Option[]> => {
  if (!questCache) {
    questCache = axios
      .get<QuestRow[]>('/locations/admin/quests')
      .then(({ data }) => (Array.isArray(data) ? data : []).map(questOption))
      .catch((e) => {
        questCache = null;
        throw e;
      });
  }
  return questCache;
};

interface DistrictRow {
  id: number;
  name: string;
}
const districtOption = (d: DistrictRow): Option => ({ id: d.id, label: d.name, sub: `#${d.id}` });

// FEAT-204: the district lookup has no search either: loaded once, filtered here.
let districtCache: Promise<Option[]> | null = null;
const allDistricts = (): Promise<Option[]> => {
  if (!districtCache) {
    districtCache = axios
      .get<DistrictRow[]>('/locations/districts/lookup')
      .then(({ data }) => (Array.isArray(data) ? data : []).map(districtOption))
      .catch((e) => {
        districtCache = null;
        throw e;
      });
  }
  return districtCache;
};

// FEAT-219: regions (quest objective filters) — the lookup has no search: loaded once, filtered here.
let regionCache: Promise<Option[]> | null = null;
const allRegions = (): Promise<Option[]> => {
  if (!regionCache) {
    regionCache = axios
      .get<DistrictRow[]>('/locations/regions/lookup')
      .then(({ data }) => (Array.isArray(data) ? data : []).map(districtOption))
      .catch((e) => {
        regionCache = null;
        throw e;
      });
  }
  return regionCache;
};

interface DungeonRow {
  id: number;
  name: string;
  location_id?: number;
  is_active?: boolean;
}
const dungeonOption = (d: DungeonRow): Option => ({
  id: d.id,
  label: d.name,
  sub: [`#${d.id}`, d.location_id ? `локация #${d.location_id}` : null, d.is_active === false ? 'выключено' : null]
    .filter(Boolean)
    .join(' · '),
});
// FEAT-219: dungeons (quest objective «Пройти подземелье») — the admin list is small: loaded once.
let dungeonCache: Promise<Option[]> | null = null;
const allDungeons = (): Promise<Option[]> => {
  if (!dungeonCache) {
    dungeonCache = axios
      .get<DungeonRow[]>('/dungeons/admin/dungeons')
      .then(({ data }) => (Array.isArray(data) ? data : []).map(dungeonOption))
      .catch((e) => {
        dungeonCache = null;
        throw e;
      });
  }
  return dungeonCache;
};

// FEAT-224: player characters for a GM assignment (`quests:assign` search of locations-service).
const characterOption = (c: AssignCharacterOption): Option => ({
  id: c.id,
  label: c.name || `#${c.id}`,
  sub: [`#${c.id}`, c.level != null ? `ур. ${c.level}` : null, c.location_name].filter(Boolean).join(' · '),
});

const filterCached = async (all: Promise<Option[]>, q: string): Promise<Option[]> => {
  const needle = q.trim().toLowerCase();
  return (await all).filter((o) => String(o.id) === needle || o.label.toLowerCase().includes(needle)).slice(0, SEARCH_LIMIT);
};

const isId = (q: string) => /^\d+$/.test(q.trim());

const search: Record<Kind, (q: string) => Promise<Option[]>> = {
  item: async (q) => {
    const byName = axios
      .get('/inventory/items', { params: { q, page: 1, page_size: SEARCH_LIMIT } })
      .then(({ data }) => ((Array.isArray(data) ? data : data.items ?? []) as ItemCard[]).map(itemOption));
    const byId = isId(q)
      ? axios.get<ItemCard>(`/inventory/items/${q.trim()}`).then(({ data }) => [itemOption(data)]).catch(() => [])
      : Promise.resolve([] as Option[]);
    const [ids, names] = await Promise.all([byId, byName]);
    return [...ids, ...names.filter((o) => !ids.some((i) => i.id === o.id))];
  },
  mob: async (q) => {
    const byName = axios
      .get('/characters/admin/mob-templates', { params: { q, page: 1, page_size: SEARCH_LIMIT } })
      .then(({ data }) => ((data.items ?? []) as MobRow[]).map(mobOption));
    const byId = isId(q)
      ? axios.get<MobRow>(`/characters/admin/mob-templates/${q.trim()}`).then(({ data }) => [mobOption(data)]).catch(() => [])
      : Promise.resolve([] as Option[]);
    const [ids, names] = await Promise.all([byId, byName]);
    return [...ids, ...names.filter((o) => !ids.some((i) => i.id === o.id))];
  },
  location: async (q) =>
    (await searchLocations(q, SEARCH_LIMIT)).map((l) => ({
      id: l.id,
      label: l.name,
      sub: [`#${l.id}`, l.district_name, l.region_name, l.country_name].filter(Boolean).join(' · '),
    })),
  npc: async (q) => {
    const byName = axios
      .get('/characters/admin/npcs', { params: { q, page: 1, page_size: SEARCH_LIMIT } })
      .then(({ data }) => ((data.items ?? []) as NpcRow[]).map(npcOption));
    const byId = isId(q)
      ? axios.get<NpcRow>(`/characters/admin/npcs/${q.trim()}`).then(({ data }) => [npcOption(data)]).catch(() => [])
      : Promise.resolve([] as Option[]);
    const [ids, names] = await Promise.all([byId, byName]);
    return [...ids, ...names.filter((o) => !ids.some((i) => i.id === o.id))];
  },
  quest: async (q) => {
    questCache = null; // a search always sees quests created since the page opened
    const needle = q.trim().toLowerCase();
    return (await allQuests())
      .filter((o) => String(o.id) === needle || o.label.toLowerCase().includes(needle))
      .slice(0, SEARCH_LIMIT);
  },
  skill: async (q) => {
    const byName = axios
      .get<SkillRow[]>('/skills/admin/skills/', { params: { q, mob: false } })
      .then(({ data }) => (Array.isArray(data) ? data : []).slice(0, SEARCH_LIMIT).map(skillOption));
    const byId = isId(q)
      ? axios.get<SkillRow>(`/skills/admin/skills/${q.trim()}`).then(({ data }) => [skillOption(data)]).catch(() => [])
      : Promise.resolve([] as Option[]);
    const [ids, names] = await Promise.all([byId, byName]);
    return [...ids, ...names.filter((o) => !ids.some((i) => i.id === o.id))];
  },
  district: async (q) => {
    const needle = q.trim().toLowerCase();
    return (await allDistricts())
      .filter((o) => String(o.id) === needle || o.label.toLowerCase().includes(needle))
      .slice(0, SEARCH_LIMIT);
  },
  region: (q) => filterCached(allRegions(), q),
  dungeon: (q) => filterCached(allDungeons(), q),
  character: async (q) => (await searchAssignCharacters(q.trim())).map(characterOption),
};

/** Names for ids picked earlier (saved configs come with ids only). */
const lookup: Record<Kind, (ids: number[]) => Promise<Option[]>> = {
  item: async (ids) => {
    const out: Option[] = [];
    for (let i = 0; i < ids.length; i += BULK_MAX) {
      const { data } = await axios.get<ItemCard[]>('/inventory/items/bulk', {
        params: { ids: ids.slice(i, i + BULK_MAX).join(',') },
      });
      out.push(...data.map(itemOption));
    }
    return out;
  },
  mob: async (ids) =>
    (await Promise.all(
      ids.map((id) => axios.get<MobRow>(`/characters/admin/mob-templates/${id}`).then(({ data }) => mobOption(data)).catch(() => null)),
    )).filter((o): o is Option => o !== null),
  location: async (ids) =>
    (await Promise.all(ids.map((id) => search.location(String(id)).catch(() => [] as Option[])))).flat()
      .filter((o) => ids.includes(o.id)),
  npc: async (ids) =>
    (await Promise.all(
      ids.map((id) => axios.get<NpcRow>(`/characters/admin/npcs/${id}`).then(({ data }) => npcOption(data)).catch(() => null)),
    )).filter((o): o is Option => o !== null),
  quest: async (ids) => (await allQuests()).filter((o) => ids.includes(o.id)),
  district: async (ids) => (await allDistricts()).filter((o) => ids.includes(o.id)),
  region: async (ids) => (await allRegions()).filter((o) => ids.includes(o.id)),
  dungeon: async (ids) => (await allDungeons()).filter((o) => ids.includes(o.id)),
  character: async (ids) => {
    const out: Option[] = [];
    for (let i = 0; i < ids.length; i += BULK_MAX) {
      out.push(...(await lookupAssignCharacters(ids.slice(i, i + BULK_MAX))).map(characterOption));
    }
    return out;
  },
  skill: async (ids) =>
    (await Promise.all(
      ids.map((id) => axios.get<SkillRow>(`/skills/admin/skills/${id}`).then(({ data }) => skillOption(data)).catch(() => null)),
    )).filter((o): o is Option => o !== null),
};

/** The names of these ids; unknown ones read "#id" until (or unless) they are found. */
const useNames = (kind: Kind, ids: number[]): ((id: number) => Option) => {
  const [, setTick] = useState(0);
  const key = ids.join(',');
  useEffect(() => {
    const missing = [...new Set(ids)].filter((id) => id > 0 && !known[kind].has(id));
    if (!missing.length) return;
    let alive = true;
    lookup[kind](missing)
      .then((found) => {
        remember(kind, found);
        // An id nobody has: remembered as such, so it is not asked for again.
        missing.filter((id) => !known[kind].has(id)).forEach((id) =>
          known[kind].set(id, { id, label: `#${id}`, sub: 'не найден' }));
        if (alive) setTick((t) => t + 1);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind, key]);
  return (id: number) => known[kind].get(id) ?? { id, label: `#${id}` };
};

const PLACEHOLDERS: Record<Kind, string> = {
  item: 'Предмет: название или id',
  mob: 'Моб: название или id',
  location: 'Локация: название или id',
  npc: 'НПС: имя или id',
  quest: 'Квест: название или id',
  district: 'Район: название или id',
  skill: 'Навык: название или id',
  region: 'Регион: название или id',
  dungeon: 'Подземелье: название или id',
  character: 'Персонаж: имя или id',
};

/** A search box with a list of what it found; picking one hands its id over. */
export const SearchBox = ({
  kind,
  onPick,
  autoFocus,
  exclude,
}: {
  kind: Kind;
  onPick: (o: Option) => void;
  autoFocus?: boolean;
  /** Ids that must not be offered (e.g. the quest being edited) */
  exclude?: number[];
}) => {
  const [query, setQuery] = useState('');
  const debounced = useDebounce(query, 300) as string;
  const [results, setResults] = useState<Option[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const q = debounced.trim();
    if (!q) {
      setResults([]);
      return;
    }
    let alive = true;
    setLoading(true);
    setError(null);
    search[kind](q)
      .then((found) => {
        if (!alive) return;
        remember(kind, found);
        setResults(exclude?.length ? found.filter((o) => !exclude.includes(o.id)) : found);
      })
      .catch(() => alive && setError('Не удалось выполнить поиск'))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [debounced, kind]);

  useEffect(() => {
    const away = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, []);

  return (
    <div ref={box} className="relative w-full min-w-0">
      <input
        className="input-underline !text-sm w-full"
        placeholder={PLACEHOLDERS[kind]}
        value={query}
        autoFocus={autoFocus}
        onFocus={() => setOpen(true)}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
      />
      {open && query.trim() && (
        <div className="dropdown-menu absolute left-0 top-full mt-1 z-50 min-w-full w-max max-w-[min(18rem,80vw)] max-h-60 overflow-y-auto gold-scrollbar">
          {loading && <div className="px-3 py-2 text-xs text-white/50">Поиск...</div>}
          {error && <div className="px-3 py-2 text-xs text-site-red">{error}</div>}
          {!loading && !error && results.length === 0 && debounced.trim() === query.trim() && (
            <div className="px-3 py-2 text-xs text-white/50">Ничего не найдено</div>
          )}
          {!loading &&
            results.map((o) => (
              <button
                key={o.id}
                type="button"
                className="dropdown-item w-full text-left flex flex-col !py-1.5"
                onClick={() => {
                  onPick(o);
                  setQuery('');
                  setResults([]);
                  setOpen(false);
                }}
              >
                <span className="text-sm text-white truncate">{o.label}</span>
                {o.sub && <span className="text-[10px] text-white/45 truncate">{o.sub}</span>}
              </button>
            ))}
        </div>
      )}
    </div>
  );
};

const Chip = ({ option, onRemove }: { option: Option; onRemove: () => void }) => (
  <span className="inline-flex items-center gap-1 max-w-full rounded-full bg-white/10 pl-2.5 pr-1 py-0.5 text-xs text-white">
    <span className="truncate" title={option.sub ? `${option.label} — ${option.sub}` : option.label}>
      {option.label}
    </span>
    {option.label !== `#${option.id}` && <span className="text-white/40 shrink-0">#{option.id}</span>}
    <button
      type="button"
      onClick={onRemove}
      className="shrink-0 w-4 h-4 leading-none rounded-full text-white/60 hover:text-site-red"
      aria-label="Убрать"
    >
      ×
    </button>
  </span>
);

/** One thing (an item, a mob, a location), or none. */
export const EntityPicker = ({
  kind,
  value,
  onChange,
}: {
  kind: Kind;
  value: number | null | undefined;
  onChange: (id: number | null) => void;
}) => {
  const name = useNames(kind, value ? [value] : []);
  if (value) {
    const o = name(value);
    return (
      <div className="flex flex-col gap-0.5 min-w-0">
        <div>
          <Chip option={o} onRemove={() => onChange(null)} />
        </div>
        {o.sub && o.sub !== `#${o.id}` && <span className="text-[10px] text-white/40 truncate">{o.sub}</span>}
      </div>
    );
  }
  return <SearchBox kind={kind} onPick={(o) => onChange(o.id)} />;
};

/** A list of ids picked by name. `repeats`: the same mob may stand twice in a pack. */
export const EntityListPicker = ({
  kind,
  ids,
  onChange,
  repeats = false,
  exclude,
}: {
  kind: Kind;
  ids: number[];
  onChange: (ids: number[]) => void;
  repeats?: boolean;
  /** Ids that must not be offered in the search */
  exclude?: number[];
}) => {
  const name = useNames(kind, ids);
  return (
    <div className="flex flex-col gap-1.5 min-w-0">
      {ids.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {ids.map((id, idx) => (
            <Chip key={`${id}-${idx}`} option={name(id)} onRemove={() => onChange(ids.filter((_, i) => i !== idx))} />
          ))}
        </div>
      )}
      <SearchBox
        kind={kind}
        exclude={exclude}
        onPick={(o) => {
          if (!repeats && ids.includes(o.id)) return;
          onChange([...ids, o.id]);
        }}
      />
    </div>
  );
};
