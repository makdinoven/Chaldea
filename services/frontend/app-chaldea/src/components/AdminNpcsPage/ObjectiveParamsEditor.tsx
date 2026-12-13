import { useEffect, useState, type ReactNode } from 'react';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import { fetchProfessions } from '../../api/professions';
import { apiErrorMessage } from '../../api/errors';
import type { Profession } from '../../types/professions';
import {
  QUEST_GATHER_SKILLS,
  QUEST_POST_INTENTS,
  QUEST_RP_POST_MAX_CHARS,
  QUEST_RP_POST_MIN_CHARS,
  type QuestObjectiveParams,
} from '../../types/quests';

/*
  FEAT-219 §3.4: per-type parameters of a quest objective (`quest_objectives.params`).
  The target itself (location / item / dungeon …) is picked by the objective row;
  this block edits only the extra filters the server matches events against.
*/

/** Kill objectives that may be limited to one location or one region */
export const KILL_OBJECTIVE_TYPES = new Set(['kill_mob', 'kill_mob_any', 'kill_mob_tier', 'defeat_npc', 'defeat_any']);

/** Objective types that have a params block */
export const hasObjectiveParams = (objectiveType: string): boolean =>
  KILL_OBJECTIVE_TYPES.has(objectiveType) ||
  ['rp_post', 'craft_item', 'gather_resource', 'escort_caravan', 'deliver_cargo'].includes(objectiveType);

/** Default params of a freshly chosen objective type */
export const defaultObjectiveParams = (objectiveType: string): QuestObjectiveParams =>
  objectiveType === 'rp_post' ? { min_chars: QUEST_RP_POST_MIN_CHARS } : {};

/** Why the params cannot be saved yet (Russian), or null */
export const objectiveParamsProblem = (objectiveType: string, params: QuestObjectiveParams): string | null => {
  if (KILL_OBJECTIVE_TYPES.has(objectiveType) && params.location_id && params.region_id) {
    return 'укажите либо локацию, либо регион — не оба сразу';
  }
  if (objectiveType === 'rp_post') {
    const chars = params.min_chars;
    if (chars != null && (!Number.isInteger(chars) || chars < QUEST_RP_POST_MIN_CHARS || chars > QUEST_RP_POST_MAX_CHARS)) {
      return `длина поста — от ${QUEST_RP_POST_MIN_CHARS} до ${QUEST_RP_POST_MAX_CHARS.toLocaleString('ru-RU')} символов`;
    }
    if (params.intent_target_id && !params.intent) return 'цель намерения задаётся только вместе с намерением';
  }
  return null;
};

/** Only the keys the server accepts for this type, without empty values (unknown key = 422) */
export const cleanObjectiveParams = (objectiveType: string, params: QuestObjectiveParams): QuestObjectiveParams | null => {
  const allowed: (keyof QuestObjectiveParams)[] = KILL_OBJECTIVE_TYPES.has(objectiveType)
    ? ['location_id', 'region_id']
    : objectiveType === 'rp_post'
      ? ['min_chars', 'intent', 'intent_target_id']
      : objectiveType === 'craft_item'
        ? ['profession_id']
        : objectiveType === 'gather_resource'
          ? ['skill_slug']
          : objectiveType === 'escort_caravan'
            ? ['from_region_id', 'to_region_id']
            : objectiveType === 'deliver_cargo'
              ? ['to_region_id']
              : [];
  const out: QuestObjectiveParams = {};
  allowed.forEach((key) => {
    const value = params[key];
    if (value !== undefined && value !== null && value !== '') (out as Record<string, unknown>)[key] = value;
  });
  if (objectiveType === 'rp_post' && !out.intent) delete out.intent_target_id;
  return Object.keys(out).length ? out : null;
};

// Professions are needed by every «Скрафтить предмет» row: loaded once per page.
let professionsCache: Promise<Profession[]> | null = null;
const loadProfessions = (): Promise<Profession[]> => {
  if (!professionsCache) {
    professionsCache = fetchProfessions().catch((e) => {
      professionsCache = null;
      throw e;
    });
  }
  return professionsCache;
};

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0';
const OPTION = 'bg-site-dark text-white';

type KillScope = 'any' | 'location' | 'region';

interface ObjectiveParamsEditorProps {
  objectiveType: string;
  params: QuestObjectiveParams;
  onChange: (params: QuestObjectiveParams) => void;
}

const Row = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-2 min-w-0">
    <span className={`${LABEL} sm:w-[150px]`}>{label}</span>
    <div className="flex-1 min-w-0 sm:max-w-[320px]">{children}</div>
  </div>
);

const KillScopeEditor = ({ params, onChange }: Omit<ObjectiveParamsEditorProps, 'objectiveType'>) => {
  const fromParams: KillScope = params.location_id ? 'location' : params.region_id ? 'region' : 'any';
  // the scope is kept locally too: picking «в локации» shows the picker before an id exists
  const [scope, setScope] = useState<KillScope>(fromParams);
  useEffect(() => {
    if (fromParams !== 'any') setScope(fromParams);
  }, [fromParams]);

  return (
    <>
      <Row label="Где засчитывать">
        <select
          value={scope}
          onChange={(e) => {
            const next = e.target.value as KillScope;
            setScope(next);
            onChange({ ...params, location_id: undefined, region_id: undefined });
          }}
          className="input-underline !text-sm w-full"
        >
          <option value="any" className={OPTION}>Где угодно</option>
          <option value="location" className={OPTION}>Только в локации</option>
          <option value="region" className={OPTION}>Только в регионе</option>
        </select>
      </Row>
      {scope === 'location' && (
        <Row label="Локация боя">
          <EntityPicker
            kind="location"
            value={params.location_id}
            onChange={(id) => onChange({ ...params, location_id: id ?? undefined, region_id: undefined })}
          />
        </Row>
      )}
      {scope === 'region' && (
        <Row label="Регион боя">
          <EntityPicker
            kind="region"
            value={params.region_id}
            onChange={(id) => onChange({ ...params, region_id: id ?? undefined, location_id: undefined })}
          />
        </Row>
      )}
    </>
  );
};

const RpPostEditor = ({ params, onChange }: Omit<ObjectiveParamsEditorProps, 'objectiveType'>) => {
  const [charsText, setCharsText] = useState(params.min_chars == null ? '' : String(params.min_chars));
  useEffect(() => {
    setCharsText(params.min_chars == null ? '' : String(params.min_chars));
  }, [params.min_chars]);

  const intentPicker =
    params.intent === 'npc_dialogue' ? 'npc' : params.intent === 'dungeon' ? 'dungeon' : null;

  return (
    <>
      <Row label="Мин. длина поста">
        <input
          inputMode="numeric"
          value={charsText}
          onChange={(e) => {
            const v = e.target.value;
            if (!/^\d*$/.test(v)) return;
            setCharsText(v);
            onChange({ ...params, min_chars: v === '' ? undefined : Number(v) });
          }}
          placeholder={`по умолчанию: ${QUEST_RP_POST_MIN_CHARS}`}
          className="input-underline !text-sm w-full"
        />
      </Row>
      <Row label="Намерение поста">
        <select
          value={params.intent ?? ''}
          onChange={(e) =>
            onChange({ ...params, intent: e.target.value || undefined, intent_target_id: undefined })
          }
          className="input-underline !text-sm w-full"
        >
          <option value="" className={OPTION}>Любой пост (с намерением или без)</option>
          {QUEST_POST_INTENTS.map((i) => (
            <option key={i.value} value={i.value} className={OPTION}>{i.label}</option>
          ))}
        </select>
      </Row>
      {params.intent && (
        <Row label="Цель намерения">
          {intentPicker ? (
            <EntityPicker
              key={intentPicker}
              kind={intentPicker}
              value={params.intent_target_id}
              onChange={(id) => onChange({ ...params, intent_target_id: id ?? undefined })}
            />
          ) : (
            <input
              inputMode="numeric"
              value={params.intent_target_id ?? ''}
              onChange={(e) => {
                const v = e.target.value;
                if (!/^\d*$/.test(v)) return;
                onChange({ ...params, intent_target_id: v === '' || Number(v) === 0 ? undefined : Number(v) });
              }}
              placeholder="id цели — пусто: любая"
              className="input-underline !text-sm w-full"
            />
          )}
        </Row>
      )}
    </>
  );
};

const CraftProfessionEditor = ({ params, onChange }: Omit<ObjectiveParamsEditorProps, 'objectiveType'>) => {
  const [professions, setProfessions] = useState<Profession[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    loadProfessions()
      .then((list) => alive && setProfessions([...list].sort((a, b) => a.sort_order - b.sort_order)))
      .catch((e) => alive && setError(apiErrorMessage(e, 'Не удалось загрузить профессии')));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <Row label="Профессия">
      {error ? (
        <span className="text-site-red text-xs">{error}</span>
      ) : (
        <select
          value={params.profession_id ?? ''}
          onChange={(e) => onChange({ ...params, profession_id: e.target.value ? Number(e.target.value) : undefined })}
          className="input-underline !text-sm w-full"
        >
          <option value="" className={OPTION}>Любая профессия</option>
          {professions.map((p) => (
            <option key={p.id} value={p.id} className={OPTION}>{p.name}</option>
          ))}
          {params.profession_id && !professions.some((p) => p.id === params.profession_id) && (
            <option value={params.profession_id} className={OPTION}>Профессия #{params.profession_id}</option>
          )}
        </select>
      )}
    </Row>
  );
};

const ObjectiveParamsEditor = ({ objectiveType, params, onChange }: ObjectiveParamsEditorProps) => {
  if (KILL_OBJECTIVE_TYPES.has(objectiveType)) return <KillScopeEditor params={params} onChange={onChange} />;
  if (objectiveType === 'rp_post') return <RpPostEditor params={params} onChange={onChange} />;
  if (objectiveType === 'craft_item') return <CraftProfessionEditor params={params} onChange={onChange} />;
  if (objectiveType === 'gather_resource') {
    return (
      <Row label="Профессия добычи">
        <select
          value={params.skill_slug ?? ''}
          onChange={(e) => onChange({ ...params, skill_slug: e.target.value || undefined })}
          className="input-underline !text-sm w-full"
        >
          <option value="" className={OPTION}>Любая добыча</option>
          {QUEST_GATHER_SKILLS.map((s) => (
            <option key={s.value} value={s.value} className={OPTION}>{s.label}</option>
          ))}
        </select>
      </Row>
    );
  }
  if (objectiveType === 'escort_caravan') {
    return (
      <>
        <Row label="Откуда (регион)">
          <EntityPicker
            kind="region"
            value={params.from_region_id}
            onChange={(id) => onChange({ ...params, from_region_id: id ?? undefined })}
          />
        </Row>
        <Row label="Куда (регион)">
          <EntityPicker
            kind="region"
            value={params.to_region_id}
            onChange={(id) => onChange({ ...params, to_region_id: id ?? undefined })}
          />
        </Row>
      </>
    );
  }
  if (objectiveType === 'deliver_cargo') {
    return (
      <Row label="Куда (регион)">
        <EntityPicker
          kind="region"
          value={params.to_region_id}
          onChange={(id) => onChange({ ...params, to_region_id: id ?? undefined })}
        />
      </Row>
    );
  }
  return null;
};

export default ObjectiveParamsEditor;
