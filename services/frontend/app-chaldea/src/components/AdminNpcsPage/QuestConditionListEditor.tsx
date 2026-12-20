import { useEffect, useState, type ReactNode } from 'react';
import axios from 'axios';
import { BASE_URL } from '../../api/api';
import { apiErrorMessage } from '../../api/errors';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { useReputationTiers } from '../Admin/ReputationPage/useReputationRefs';
import { useFameTierOptions } from '../Admin/ReputationPage/useShadowRefs';
import { TitleSelect } from '../Admin/FactionsPage/adminShared';
import { NPC_CLASSES, NPC_SEXES } from '../../constants/npc';
import {
  CHARACTER_CLASS_IDS_MAX,
  CHARACTER_CONDITION_HINTS,
  CHARACTER_RACE_IDS_MAX,
  CHARACTER_SUBRACE_IDS_MAX,
  DIALOGUE_CONDITION_LEVEL_MAX,
  DIALOGUE_CONDITION_QUANTITY_MAX,
  type CharacterSex,
  type DialogueCondition,
  type QuestConditionKind,
  type QuestStage,
} from '../../types/quests';

/*
  Shared list editor of condition records `{kind, …params, not}`:
  - FEAT-220 dialogue options («Условия показа», all-of);
  - FEAT-221 quest / stage fail conditions («Условия провала», any-of) — `kinds` limits what can be picked.
  The server normalises and re-checks every record (unknown keys dropped, references must exist).
*/

const QUEST_KINDS = new Set<QuestConditionKind>([
  'quest_completed',
  'quest_active',
  'quest_stage',
  'quest_ending',
  // FEAT-227: world events name a (world) quest / its ending
  'world_quest_closed',
  'world_quest_ending',
]);
const STAGE_KINDS = new Set<QuestConditionKind>(['quest_stage', 'quest_ending', 'world_quest_ending']);
/** kinds whose stage must be an ending */
const ENDING_KINDS = new Set<QuestConditionKind>(['quest_ending', 'world_quest_ending']);

/** Why a condition cannot be saved yet (Russian), or null. */
export const conditionProblem = (c: DialogueCondition): string | null => {
  if (QUEST_KINDS.has(c.kind) && !c.quest_id) return 'выберите задание';
  if (STAGE_KINDS.has(c.kind) && !c.stage_id) return ENDING_KINDS.has(c.kind) ? 'выберите концовку' : 'выберите этап';
  if (c.kind === 'min_level' && (!c.level || c.level < 1 || c.level > DIALOGUE_CONDITION_LEVEL_MAX)) {
    return `уровень — от 1 до ${DIALOGUE_CONDITION_LEVEL_MAX}`;
  }
  if ((c.kind === 'reputation_tier' || c.kind === 'fame_tier') && !c.tier) return 'выберите ступень';
  if (c.kind === 'has_item') {
    if (!c.item_id) return 'выберите предмет';
    const q = c.quantity ?? 1;
    if (q < 1 || q > DIALOGUE_CONDITION_QUANTITY_MAX) return `количество — от 1 до ${DIALOGUE_CONDITION_QUANTITY_MAX}`;
  }
  if (c.kind === 'npc_dead' && !c.npc_id) return 'выберите НПС';
  if (c.kind === 'unique_mob_dead' && !c.mob_template_id) return 'выберите моба';
  // FEAT-251
  if (c.kind === 'char_sex' && !c.sex) return 'выберите пол';
  if (c.kind === 'char_class') {
    const n = c.class_ids?.length ?? 0;
    if (n === 0) return 'выберите хотя бы один класс';
    if (n > CHARACTER_CLASS_IDS_MAX) return `не больше ${CHARACTER_CLASS_IDS_MAX} классов`;
  }
  if (c.kind === 'char_race') {
    const races = c.race_ids?.length ?? 0;
    const subraces = c.subrace_ids?.length ?? 0;
    if (races + subraces === 0) return 'выберите расу или подрасу';
    if (races > CHARACTER_RACE_IDS_MAX) return `не больше ${CHARACTER_RACE_IDS_MAX} рас`;
    if (subraces > CHARACTER_SUBRACE_IDS_MAX) return `не больше ${CHARACTER_SUBRACE_IDS_MAX} подрас`;
  }
  if (c.kind === 'has_title' && !c.title_id) return 'выберите титул';
  return null;
};

/**
 * Why the list cannot be saved yet: «<prefix> 2: выберите задание», or null.
 * `allowed` — kinds of the context (an unknown kind is an error, not silently dropped).
 */
export const conditionListProblem = (
  list: DialogueCondition[],
  max: number,
  prefix: string,
  allowed?: readonly QuestConditionKind[],
): string | null => {
  if (list.length > max) return `не больше ${max} условий`;
  for (let k = 0; k < list.length; k += 1) {
    if (allowed && !allowed.includes(list[k].kind)) return `${prefix} ${k + 1}: этот вид условия здесь недоступен`;
    const problem = conditionProblem(list[k]);
    if (problem) return `${prefix} ${k + 1}: ${problem}`;
  }
  return null;
};

/** Only the keys of the kind (the server drops the rest anyway). */
export const cleanCondition = (c: DialogueCondition): DialogueCondition => {
  const out: DialogueCondition = { kind: c.kind, not: !!c.not };
  if (QUEST_KINDS.has(c.kind)) out.quest_id = c.quest_id;
  if (STAGE_KINDS.has(c.kind)) out.stage_id = c.stage_id;
  if (c.kind === 'min_level') out.level = c.level;
  if (c.kind === 'reputation_tier' || c.kind === 'fame_tier') out.tier = c.tier;
  if (c.kind === 'reputation_tier' && c.region_id) out.region_id = c.region_id;
  if (c.kind === 'has_item') {
    out.item_id = c.item_id;
    out.quantity = c.quantity ?? 1;
  }
  if (c.kind === 'npc_dead') out.npc_id = c.npc_id;
  if (c.kind === 'unique_mob_dead') out.mob_template_id = c.mob_template_id;
  // FEAT-251
  if (c.kind === 'char_sex') out.sex = c.sex;
  if (c.kind === 'char_class') out.class_ids = [...(c.class_ids ?? [])];
  if (c.kind === 'char_race') {
    out.race_ids = [...(c.race_ids ?? [])];
    out.subrace_ids = [...(c.subrace_ids ?? [])];
  }
  if (c.kind === 'has_title') out.title_id = c.title_id;
  return out;
};

/** A read list (may be null / contain nulls) → form rows with an explicit `not`. */
export const conditionsFromRead = (list: DialogueCondition[] | null | undefined): DialogueCondition[] =>
  Array.isArray(list) ? list.filter((c) => c && typeof c === 'object').map((c) => ({ ...c, not: !!c.not })) : [];

/* ── Stages of a quest (admin quest read), cached while the editor is open ── */

const stagesCache = new Map<number, Promise<QuestStage[]>>();

/** Forget the cached stages (call when a tree / quest is opened — the quests may have been edited meanwhile). */
export const invalidateQuestStagesCache = () => stagesCache.clear();

const loadStages = (questId: number): Promise<QuestStage[]> => {
  let p = stagesCache.get(questId);
  if (!p) {
    p = axios
      .get<{ stages?: QuestStage[] }>(`${BASE_URL}/locations/admin/quests/${questId}`)
      .then((res) => (Array.isArray(res.data?.stages) ? res.data.stages : []));
    p.catch(() => stagesCache.delete(questId));
    stagesCache.set(questId, p);
  }
  return p;
};

const useQuestStages = (questId: number | null | undefined) => {
  const [stages, setStages] = useState<QuestStage[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setStages(null);
    setError(null);
    if (!questId) return;
    let alive = true;
    loadStages(questId)
      .then((list) => alive && setStages(list))
      .catch((e) => alive && setError(apiErrorMessage(e, 'Не удалось загрузить этапы задания')));
    return () => {
      alive = false;
    };
  }, [questId]);
  return { stages, error };
};

/* ── FEAT-251: classes and races (public character-service lists), loaded once per page ── */

interface ClassOption {
  id: number;
  name: string;
}

interface RaceOption {
  id_race: number;
  name: string;
  subraces: { id_subrace: number; name: string }[];
}

let classesPromise: Promise<ClassOption[]> | null = null;
let racesPromise: Promise<RaceOption[]> | null = null;

const loadClasses = (): Promise<ClassOption[]> => {
  if (!classesPromise) {
    classesPromise = axios
      .get<{ id_class: number; name: string }[]>(`${BASE_URL}/characters/classes`)
      .then((res) => (Array.isArray(res.data) ? res.data.map((c) => ({ id: c.id_class, name: c.name })) : []));
    classesPromise.catch(() => {
      classesPromise = null;
    });
  }
  return classesPromise;
};

const loadRaces = (): Promise<RaceOption[]> => {
  if (!racesPromise) {
    racesPromise = axios
      .get<RaceOption[]>(`${BASE_URL}/characters/races`)
      .then((res) =>
        Array.isArray(res.data)
          ? res.data.map((r) => ({
              id_race: r.id_race,
              name: r.name,
              subraces: Array.isArray(r.subraces) ? r.subraces.map((s) => ({ id_subrace: s.id_subrace, name: s.name })) : [],
            }))
          : [],
      );
    racesPromise.catch(() => {
      racesPromise = null;
    });
  }
  return racesPromise;
};

const useLoaded = <T,>(loader: () => Promise<T>, fallbackError: string) => {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loader()
      .then((list) => alive && setData(list))
      .catch((e) => alive && setError(apiErrorMessage(e, fallbackError)));
    return () => {
      alive = false;
    };
  }, [loader, fallbackError]);
  return { data, error };
};

const toggleId = (ids: number[] | undefined, id: number): number[] => {
  const list = ids ?? [];
  return list.includes(id) ? list.filter((v) => v !== id) : [...list, id].sort((a, b) => a - b);
};

const Chip = ({ active, onClick, children, title }: { active: boolean; onClick: () => void; children: ReactNode; title?: string }) => (
  <button
    type="button"
    onClick={onClick}
    title={title}
    aria-pressed={active}
    className={`px-2.5 py-1 rounded-full border text-xs transition-colors max-w-full break-words text-left ${
      active ? 'border-gold/70 text-gold bg-gold/10' : 'border-white/15 text-white/60 hover:text-white hover:border-white/40'
    }`}
  >
    {children}
  </button>
);

const ClassChips = ({ values, onChange }: { values: number[] | undefined; onChange: (ids: number[]) => void }) => {
  const { data, error } = useLoaded(loadClasses, 'Не удалось загрузить список классов');
  // the fallback list keeps the editor usable; the error stays visible
  const list: ClassOption[] = data ?? (error ? NPC_CLASSES.map((c) => ({ id: c.value, name: c.label })) : []);
  const unknown = (values ?? []).filter((id) => data && !data.some((c) => c.id === id));
  return (
    <div className="flex flex-col gap-1.5">
      {!data && !error && <span className="text-white/40 text-xs">Загрузка классов...</span>}
      <div className="flex flex-wrap gap-1.5">
        {list.map((c) => (
          <Chip key={c.id} active={(values ?? []).includes(c.id)} onClick={() => onChange(toggleId(values, c.id))}>
            {c.name}
          </Chip>
        ))}
        {unknown.map((id) => (
          <Chip key={`x${id}`} active onClick={() => onChange(toggleId(values, id))} title="Убрать">
            Класс #{id} (не найден) ✕
          </Chip>
        ))}
      </div>
      {error && <span className="text-site-red text-xs">{error}</span>}
    </div>
  );
};

const RaceChips = ({
  raceIds,
  subraceIds,
  onChange,
}: {
  raceIds: number[] | undefined;
  subraceIds: number[] | undefined;
  onChange: (patch: { race_ids: number[]; subrace_ids: number[] }) => void;
}) => {
  const { data, error } = useLoaded(loadRaces, 'Не удалось загрузить список рас');
  const races = raceIds ?? [];
  const subraces = subraceIds ?? [];
  if (error) {
    return (
      <span className="text-site-red text-xs">
        {error}
        {races.length + subraces.length > 0 && ` (отмечено: рас ${races.length}, подрас ${subraces.length})`}
      </span>
    );
  }
  if (!data) return <span className="text-white/40 text-xs">Загрузка рас...</span>;
  const knownSubraces = new Set(data.flatMap((r) => r.subraces.map((s) => s.id_subrace)));
  const unknownRaces = races.filter((id) => !data.some((r) => r.id_race === id));
  const unknownSubraces = subraces.filter((id) => !knownSubraces.has(id));
  return (
    <div className="flex flex-col gap-2">
      {data.map((r) => {
        const raceOn = races.includes(r.id_race);
        return (
          <div key={r.id_race} className="flex flex-wrap items-center gap-1.5">
            <Chip
              active={raceOn}
              onClick={() => onChange({ race_ids: toggleId(races, r.id_race), subrace_ids: subraces })}
              title="Вся раса (любая подраса)"
            >
              <span className="font-medium">{r.name}</span>
            </Chip>
            {r.subraces.map((s) => (
              <Chip
                key={s.id_subrace}
                active={subraces.includes(s.id_subrace)}
                onClick={() => onChange({ race_ids: races, subrace_ids: toggleId(subraces, s.id_subrace) })}
              >
                {s.name}
              </Chip>
            ))}
          </div>
        );
      })}
      {(unknownRaces.length > 0 || unknownSubraces.length > 0) && (
        <div className="flex flex-wrap gap-1.5">
          {unknownRaces.map((id) => (
            <Chip key={`r${id}`} active onClick={() => onChange({ race_ids: toggleId(races, id), subrace_ids: subraces })} title="Убрать">
              Раса #{id} (не найдена) ✕
            </Chip>
          ))}
          {unknownSubraces.map((id) => (
            <Chip key={`s${id}`} active onClick={() => onChange({ race_ids: races, subrace_ids: toggleId(subraces, id) })} title="Убрать">
              Подраса #{id} (не найдена) ✕
            </Chip>
          ))}
        </div>
      )}
    </div>
  );
};

/* ── UI pieces ── */

export const CONDITION_LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const DIGITS_RE = /^\d*$/;
const OPT = 'bg-site-dark text-white';

export const StageSelect = ({
  questId,
  value,
  onChange,
  endingsOnly = false,
  placeholder,
}: {
  questId: number | null | undefined;
  value: number | null | undefined;
  onChange: (id: number | null) => void;
  endingsOnly?: boolean;
  placeholder: string;
}) => {
  const { stages, error } = useQuestStages(questId);
  if (!questId) return <span className="text-white/40 text-xs">Сначала выберите задание</span>;
  if (error) return <span className="text-site-red text-xs">{error}</span>;
  if (!stages) return <span className="text-white/40 text-xs">Загрузка этапов...</span>;
  const list = stages.map((st, i) => ({ st, i })).filter(({ st }) => !endingsOnly || st.is_ending);
  if (list.length === 0) {
    return (
      <span className="text-gold/90 text-xs">
        {endingsOnly ? 'У задания нет концовок — задайте этапы в редакторе квеста' : 'У задания нет этапов — задайте их в редакторе квеста'}
      </span>
    );
  }
  const known = value == null || stages.some((st) => st.id === value);
  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value ? Number(e.target.value) : null)}
      className="input-underline !text-sm w-full min-w-0"
    >
      <option value="" className={OPT}>{placeholder}</option>
      {list.map(({ st, i }) => (
        <option key={st.id} value={st.id} className={OPT}>
          {i + 1}. {st.title}
          {!endingsOnly && st.is_ending ? ' (концовка)' : ''}
        </option>
      ))}
      {!known && value != null && (
        <option value={value} className={OPT}>
          Этап #{value} (не найден)
        </option>
      )}
    </select>
  );
};

export const FromStagesPicker = ({
  questId,
  values,
  exclude,
  onChange,
  emptyText,
}: {
  questId: number;
  values: number[];
  exclude: number | null;
  onChange: (ids: number[]) => void;
  /** shown when the quest has no stages */
  emptyText?: string;
}) => {
  const { stages, error } = useQuestStages(questId);
  if (error) return <span className="text-site-red text-xs">{error}</span>;
  if (!stages) return <span className="text-white/40 text-xs">Загрузка этапов...</span>;
  if (stages.length === 0 && values.length === 0 && emptyText) {
    return <span className="text-white/40 text-xs">{emptyText}</span>;
  }
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1.5">
      {stages.map((st, i) =>
        st.id === exclude ? null : (
          <label key={st.id} className="flex items-center gap-1.5 cursor-pointer select-none min-w-0">
            <input
              type="checkbox"
              checked={values.includes(st.id)}
              onChange={(e) =>
                onChange(e.target.checked ? [...values, st.id] : values.filter((id) => id !== st.id))
              }
              className="w-4 h-4 accent-gold shrink-0"
            />
            <span className="text-white/80 text-xs break-words">
              {i + 1}. {st.title}
            </span>
          </label>
        ),
      )}
      {values
        .filter((id) => !stages.some((st) => st.id === id))
        .map((id) => (
          <span key={id} className="text-site-red text-xs">
            Этап #{id} не найден —{' '}
            <button type="button" className="underline" onClick={() => onChange(values.filter((v) => v !== id))}>
              убрать
            </button>
          </span>
        ))}
    </div>
  );
};

const ReputationTierField = ({ value, onChange }: { value: string | undefined; onChange: (code: string | undefined) => void }) => {
  const tiers = useReputationTiers();
  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value || undefined)}
      className="input-underline !text-sm w-full min-w-0"
    >
      <option value="" className={OPT}>— Ступень репутации —</option>
      {tiers.map((t) => (
        <option key={t.code} value={t.code} className={OPT}>{t.name}</option>
      ))}
      {value && !tiers.some((t) => t.code === value) && <option value={value} className={OPT}>{value}</option>}
    </select>
  );
};

const FameTierField = ({ value, onChange }: { value: string | undefined; onChange: (code: string | undefined) => void }) => {
  const tiers = useFameTierOptions();
  return (
    <select
      value={value ?? ''}
      onChange={(e) => onChange(e.target.value || undefined)}
      className="input-underline !text-sm w-full min-w-0"
    >
      <option value="" className={OPT}>— Ступень славы —</option>
      {tiers.map((t) => (
        <option key={t.code} value={t.code} className={OPT}>{t.name}</option>
      ))}
      {value && !tiers.some((t) => t.code === value) && <option value={value} className={OPT}>{value}</option>}
    </select>
  );
};

export const ConditionField = ({ label, children, wide = false }: { label: string; children: ReactNode; wide?: boolean }) => (
  <div className={`flex flex-col gap-1 min-w-0 w-full ${wide ? 'sm:w-[260px]' : 'sm:w-[200px]'}`}>
    <span className={CONDITION_LABEL}>{label}</span>
    {children}
  </div>
);

const RemoveIcon = () => (
  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
    <path strokeLinecap="round" strokeLinejoin="round" d="M6 18L18 6M6 6l12 12" />
  </svg>
);

interface ConditionRowProps {
  index: number;
  cond: DialogueCondition;
  kinds: { value: QuestConditionKind; label: string }[];
  onChange: (c: DialogueCondition) => void;
  onRemove: () => void;
  /** reputation_tier without a region: whose region is used */
  regionDefaultHint: string;
  hints?: Partial<Record<QuestConditionKind, string>>;
  error?: string | null;
}

const ConditionRow = ({ index, cond, kinds, onChange, onRemove, regionDefaultHint, hints, error }: ConditionRowProps) => {
  const set = (patch: Partial<DialogueCondition>) => onChange({ ...cond, ...patch });
  const known = kinds.some((k) => k.value === cond.kind);
  const hint = hints?.[cond.kind] ?? CHARACTER_CONDITION_HINTS[cond.kind];
  return (
    <div className={`flex flex-col gap-2 rounded-card border p-2.5 sm:p-3 ${error ? 'border-site-red/60' : 'border-white/10'}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-white/60 text-xs shrink-0">{index + 1}.</span>
        <label className="flex items-center gap-1.5 cursor-pointer select-none shrink-0" title="Условие наоборот">
          <input
            type="checkbox"
            checked={!!cond.not}
            onChange={(e) => set({ not: e.target.checked })}
            className="w-4 h-4 accent-gold"
          />
          <span className={`text-xs font-medium ${cond.not ? 'text-site-red' : 'text-white/60'}`}>НЕ</span>
        </label>
        <select
          value={cond.kind}
          onChange={(e) => onChange({ kind: e.target.value as QuestConditionKind, not: cond.not })}
          className="input-underline !text-sm flex-1 min-w-0 sm:max-w-[260px]"
        >
          {!known && (
            <option value={cond.kind} className={OPT}>
              {cond.kind} (здесь недоступно — выберите другое)
            </option>
          )}
          {kinds.map((k) => (
            <option key={k.value} value={k.value} className={OPT}>{k.label}</option>
          ))}
        </select>
        <button
          type="button"
          onClick={onRemove}
          className="text-site-red hover:text-white transition-colors p-1 shrink-0 ml-auto"
          title="Убрать условие"
        >
          <RemoveIcon />
        </button>
      </div>

      <div className="flex flex-wrap gap-3">
        {QUEST_KINDS.has(cond.kind) && (
          <ConditionField label="Задание" wide>
            <EntityPicker
              kind="quest"
              value={cond.quest_id}
              onChange={(id) => set({ quest_id: id ?? undefined, stage_id: undefined })}
            />
          </ConditionField>
        )}
        {STAGE_KINDS.has(cond.kind) && (
          <ConditionField label={ENDING_KINDS.has(cond.kind) ? 'Концовка' : 'Этап'} wide>
            <StageSelect
              questId={cond.quest_id}
              value={cond.stage_id}
              endingsOnly={ENDING_KINDS.has(cond.kind)}
              placeholder={ENDING_KINDS.has(cond.kind) ? '— Концовка —' : '— Этап —'}
              onChange={(id) => set({ stage_id: id ?? undefined })}
            />
          </ConditionField>
        )}
        {cond.kind === 'min_level' && (
          <ConditionField label="Уровень">
            <input
              inputMode="numeric"
              value={cond.level ?? ''}
              onChange={(e) => DIGITS_RE.test(e.target.value) && set({ level: e.target.value ? Number(e.target.value) : undefined })}
              placeholder="1"
              className="input-underline !text-sm w-full"
            />
          </ConditionField>
        )}
        {cond.kind === 'reputation_tier' && (
          <>
            <ConditionField label="Ступень">
              <ReputationTierField value={cond.tier} onChange={(tier) => set({ tier })} />
            </ConditionField>
            <ConditionField label="Край (необязательно)" wide>
              <EntityPicker kind="region" value={cond.region_id} onChange={(id) => set({ region_id: id ?? undefined })} />
              {!cond.region_id && <span className="text-white/40 text-xs">{regionDefaultHint}</span>}
            </ConditionField>
          </>
        )}
        {cond.kind === 'fame_tier' && (
          <ConditionField label="Ступень">
            <FameTierField value={cond.tier} onChange={(tier) => set({ tier })} />
          </ConditionField>
        )}
        {cond.kind === 'has_item' && (
          <>
            <ConditionField label="Предмет" wide>
              <EntityPicker kind="item" value={cond.item_id} onChange={(id) => set({ item_id: id ?? undefined })} />
            </ConditionField>
            <ConditionField label="Количество">
              <input
                inputMode="numeric"
                value={cond.quantity ?? ''}
                onChange={(e) =>
                  DIGITS_RE.test(e.target.value) &&
                  set({ quantity: e.target.value ? Math.min(DIALOGUE_CONDITION_QUANTITY_MAX, Number(e.target.value)) : undefined })
                }
                placeholder="1"
                className="input-underline !text-sm w-full"
              />
              <span className="text-white/40 text-xs">Считается только сумка</span>
            </ConditionField>
          </>
        )}
        {cond.kind === 'npc_dead' && (
          <ConditionField label="НПС" wide>
            <EntityPicker kind="npc" value={cond.npc_id} onChange={(id) => set({ npc_id: id ?? undefined })} />
          </ConditionField>
        )}
        {/* FEAT-227: a unique mob template (bosses are unique by default; others by the «Уникальный» flag) */}
        {cond.kind === 'unique_mob_dead' && (
          <ConditionField label="Уникальный моб" wide>
            <EntityPicker
              kind="mob"
              value={cond.mob_template_id}
              onChange={(id) => set({ mob_template_id: id ?? undefined })}
            />
            <span className="text-white/40 text-xs">Обычный (не уникальный) моб сервер не примет</span>
          </ConditionField>
        )}
        {/* FEAT-251: who the character is / a held title */}
        {cond.kind === 'char_sex' && (
          <ConditionField label="Пол">
            <select
              value={cond.sex ?? ''}
              onChange={(e) => set({ sex: (e.target.value || undefined) as CharacterSex | undefined })}
              className="input-underline !text-sm w-full min-w-0"
            >
              <option value="" className={OPT}>— Пол —</option>
              {NPC_SEXES.map((s) => (
                <option key={s.value} value={s.value} className={OPT}>{s.label}</option>
              ))}
            </select>
          </ConditionField>
        )}
        {cond.kind === 'char_class' && (
          <div className="flex flex-col gap-1 min-w-0 w-full">
            <span className={CONDITION_LABEL}>Классы (любой из)</span>
            <ClassChips values={cond.class_ids} onChange={(class_ids) => set({ class_ids })} />
          </div>
        )}
        {cond.kind === 'char_race' && (
          <div className="flex flex-col gap-1 min-w-0 w-full">
            <span className={CONDITION_LABEL}>Расы и подрасы (любая из)</span>
            <RaceChips raceIds={cond.race_ids} subraceIds={cond.subrace_ids} onChange={(patch) => set(patch)} />
          </div>
        )}
        {cond.kind === 'has_title' && (
          <div className="min-w-0 w-full sm:w-[260px]">
            <TitleSelect
              value={cond.title_id ?? null}
              onChange={(id) => set({ title_id: id ?? undefined })}
              label="Титул"
              labelClassName={CONDITION_LABEL}
              fieldClassName="input-underline !text-sm w-full min-w-0"
            />
          </div>
        )}
      </div>
      {hint && <span className="text-white/40 text-xs leading-snug">{hint}</span>}
      {error && <span className="text-site-red text-xs">{error}</span>}
    </div>
  );
};

interface QuestConditionListEditorProps {
  conditions: DialogueCondition[];
  onChange: (conditions: DialogueCondition[]) => void;
  /** kinds that can be picked in this context, in menu order */
  kinds: { value: QuestConditionKind; label: string }[];
  /** kind of a newly added row */
  defaultKind: QuestConditionKind;
  max: number;
  regionDefaultHint: string;
  hints?: Partial<Record<QuestConditionKind, string>>;
  /** 422 of the last save: row index → message */
  errors?: Record<number, string>;
  addLabel?: string;
}

const QuestConditionListEditor = ({
  conditions,
  onChange,
  kinds,
  defaultKind,
  max,
  regionDefaultHint,
  hints,
  errors,
  addLabel = '+ Добавить условие',
}: QuestConditionListEditorProps) => (
  <div className="flex flex-col gap-2">
    {conditions.map((c, k) => (
      <ConditionRow
        key={k}
        index={k}
        cond={c}
        kinds={kinds}
        regionDefaultHint={regionDefaultHint}
        hints={hints}
        error={errors?.[k] ?? null}
        onChange={(next) => onChange(conditions.map((old, i) => (i === k ? next : old)))}
        onRemove={() => onChange(conditions.filter((_, i) => i !== k))}
      />
    ))}
    {conditions.length < max && (
      <button
        type="button"
        onClick={() => onChange([...conditions, { kind: defaultKind, not: false }])}
        className="text-sm text-site-blue hover:text-white transition-colors self-start"
      >
        {addLabel}
      </button>
    )}
  </div>
);

export default QuestConditionListEditor;
