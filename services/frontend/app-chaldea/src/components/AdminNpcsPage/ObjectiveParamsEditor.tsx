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
  QUEST_TARGETLESS_POST_INTENTS,
  RIDDLE_ANSWERS_MAX,
  RIDDLE_ANSWER_MAX,
  RIDDLE_COOLDOWN_MINUTES_MAX,
  RIDDLE_MAX_ATTEMPTS_MAX,
  RIDDLE_QUESTION_MAX,
  ESCORT_TIME_MAX,
  ESCORT_TIME_MIN,
  type QuestObjectiveParams,
} from '../../types/quests';

/*
  FEAT-219 §3.4: per-type parameters of a quest objective (`quest_objectives.params`).
  The target itself (location / item / dungeon …) is picked by the objective row;
  this block edits only the extra filters the server matches events against.
  FEAT-225: «Ответить на загадку» (`riddle`) — question, accepted answers and attempt limits (admin only;
  the server never sends the answers to players).
*/

/** Kill objectives that may be limited to one location or one region */
export const KILL_OBJECTIVE_TYPES = new Set(['kill_mob', 'kill_mob_any', 'kill_mob_tier', 'defeat_npc', 'defeat_any']);

/** Objective types that have a params block */
export const hasObjectiveParams = (objectiveType: string): boolean =>
  KILL_OBJECTIVE_TYPES.has(objectiveType) ||
  ['rp_post', 'craft_item', 'gather_resource', 'escort_caravan', 'deliver_cargo', 'riddle', 'escort_npc'].includes(
    objectiveType,
  );

/** FEAT-253: a fresh «Сопроводить жителя» gets a day on the road */
const ESCORT_DEFAULT_MINUTES = 24 * 60;

/** Default params of a freshly chosen objective type */
export const defaultObjectiveParams = (objectiveType: string): QuestObjectiveParams =>
  objectiveType === 'rp_post'
    ? { min_chars: QUEST_RP_POST_MIN_CHARS }
    : objectiveType === 'riddle'
      ? { answers: [''] }
      : objectiveType === 'escort_npc'
        ? { time_limit_minutes: ESCORT_DEFAULT_MINUTES, on_success: 'stay' }
        : {};

const isIntIn = (value: number | undefined, min: number, max: number): boolean =>
  value === undefined || (Number.isInteger(value) && value >= min && value <= max);

/** FEAT-225: the riddle checks of the server (`_riddle_params`), or null */
const riddleParamsProblem = (params: QuestObjectiveParams): string | null => {
  if ((params.question ?? '').trim().length > RIDDLE_QUESTION_MAX) {
    return `вопрос загадки — не длиннее ${RIDDLE_QUESTION_MAX} символов`;
  }
  const answers = (params.answers ?? []).map((a) => a.trim()).filter(Boolean);
  if (!answers.length) return 'укажите хотя бы один правильный ответ';
  if (answers.length > RIDDLE_ANSWERS_MAX) return `не больше ${RIDDLE_ANSWERS_MAX} правильных ответов`;
  if (answers.some((a) => a.length > RIDDLE_ANSWER_MAX)) return `ответ — не длиннее ${RIDDLE_ANSWER_MAX} символов`;
  if (!isIntIn(params.max_attempts, 1, RIDDLE_MAX_ATTEMPTS_MAX)) {
    return `попыток — от 1 до ${RIDDLE_MAX_ATTEMPTS_MAX} (пусто — без ограничения)`;
  }
  if (!isIntIn(params.cooldown_minutes, 1, RIDDLE_COOLDOWN_MINUTES_MAX)) {
    return `откат — от 1 до ${RIDDLE_COOLDOWN_MINUTES_MAX.toLocaleString('ru-RU')} минут (пусто — без отката)`;
  }
  if (params.fail_on_exhaust && params.max_attempts === undefined) {
    return 'провал при исчерпании попыток — только при ограниченном числе попыток';
  }
  return null;
};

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
  if (objectiveType === 'riddle') return riddleParamsProblem(params);
  if (objectiveType === 'escort_npc') {
    const limit = params.time_limit_minutes;
    if (limit === undefined || !isIntIn(limit, ESCORT_TIME_MIN, ESCORT_TIME_MAX)) {
      return `время на сопровождение — от ${ESCORT_TIME_MIN} до ${ESCORT_TIME_MAX.toLocaleString('ru-RU')} минут`;
    }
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
              : objectiveType === 'riddle'
                ? ['question', 'answers', 'max_attempts', 'cooldown_minutes', 'fail_on_exhaust']
                : objectiveType === 'escort_npc'
                  ? ['time_limit_minutes', 'on_success']
                  : [];
  const out: QuestObjectiveParams = {};
  allowed.forEach((key) => {
    const value = params[key];
    if (value !== undefined && value !== null && value !== '') (out as Record<string, unknown>)[key] = value;
  });
  if (objectiveType === 'rp_post' && (!out.intent || QUEST_TARGETLESS_POST_INTENTS.has(out.intent))) delete out.intent_target_id;
  if (objectiveType === 'riddle') {
    // trimmed question / answers, blank answers dropped; the fail flag is stored only when on (and only with a cap)
    const question = (out.question ?? '').trim();
    if (question) out.question = question;
    else delete out.question;
    out.answers = (out.answers ?? []).map((a) => a.trim()).filter(Boolean);
    if (!out.fail_on_exhaust || out.max_attempts === undefined) delete out.fail_on_exhaust;
  }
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
    params.intent === 'npc_dialogue' || params.intent === 'npc_attack'
      ? 'npc'
      : params.intent === 'dungeon'
        ? 'dungeon'
        : null;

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
      {/* FEAT-222: «Изучить доску» has no target (one post opens every board of the location) */}
      {params.intent && !QUEST_TARGETLESS_POST_INTENTS.has(params.intent) && (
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

/** A number field kept as text while typing: '' = absent */
const OptionalIntInput = ({
  value,
  onChange,
  placeholder,
}: {
  value: number | undefined;
  onChange: (value: number | undefined) => void;
  placeholder: string;
}) => {
  const [text, setText] = useState(value == null ? '' : String(value));
  useEffect(() => {
    setText(value == null ? '' : String(value));
  }, [value]);
  return (
    <input
      inputMode="numeric"
      value={text}
      onChange={(e) => {
        const v = e.target.value;
        if (!/^\d*$/.test(v)) return;
        setText(v);
        onChange(v === '' ? undefined : Number(v));
      }}
      placeholder={placeholder}
      className="input-underline !text-sm w-full"
    />
  );
};

const RiddleEditor = ({ params, onChange }: Omit<ObjectiveParamsEditorProps, 'objectiveType'>) => {
  const question = params.question ?? '';
  const answers = params.answers && params.answers.length ? params.answers : [''];
  const setAnswers = (next: string[]) => onChange({ ...params, answers: next });
  const limited = params.max_attempts !== undefined;

  return (
    <div className="flex flex-col gap-3 min-w-0">
      <label className="flex flex-col gap-1.5 min-w-0">
        <span className={LABEL}>
          Вопрос ({question.length}/{RIDDLE_QUESTION_MAX})
        </span>
        <textarea
          value={question}
          maxLength={RIDDLE_QUESTION_MAX}
          onChange={(e) => onChange({ ...params, question: e.target.value || undefined })}
          rows={3}
          placeholder="Что сильнее всего на свете?"
          className="textarea-bordered w-full"
        />
        <span className="text-white/40 text-xs leading-snug">
          Необязательно: без вопроса загадка должна быть в записке, книге или диалоге.
        </span>
      </label>

      <div className="flex flex-col gap-1.5 min-w-0">
        <span className={LABEL}>
          Правильные ответы ({answers.filter((a) => a.trim()).length}/{RIDDLE_ANSWERS_MAX})
        </span>
        {answers.map((answer, i) => (
          <div key={i} className="flex items-center gap-2 min-w-0">
            <input
              value={answer}
              maxLength={RIDDLE_ANSWER_MAX}
              onChange={(e) => setAnswers(answers.map((a, j) => (j === i ? e.target.value : a)))}
              placeholder={i === 0 ? 'Время' : 'Ещё вариант ответа'}
              className="input-underline !text-sm flex-1 min-w-0"
            />
            <button
              type="button"
              onClick={() => setAnswers(answers.filter((_, j) => j !== i))}
              disabled={answers.length <= 1}
              className="shrink-0 h-9 px-3 rounded-card border border-site-red/40 text-site-red text-xs hover:bg-site-red/10 transition-colors duration-200 ease-site disabled:opacity-30 disabled:hover:bg-transparent"
              aria-label={`Удалить ответ ${i + 1}`}
            >
              Удалить
            </button>
          </div>
        ))}
        <button
          type="button"
          onClick={() => setAnswers([...answers, ''])}
          disabled={answers.length >= RIDDLE_ANSWERS_MAX}
          className="btn-line !w-auto self-start !text-xs !py-1.5 !px-4 disabled:opacity-50"
        >
          + Ответ
        </button>
        <span className="text-white/40 text-xs leading-snug">
          Засчитывается любой из ответов. Регистр, ё/е, лишние пробелы и знаки по краям не важны.
        </span>
      </div>

      <Row label="Попыток">
        <OptionalIntInput
          value={params.max_attempts}
          onChange={(v) =>
            onChange({
              ...params,
              max_attempts: v === undefined || v === 0 ? undefined : v,
              fail_on_exhaust: v === undefined || v === 0 ? undefined : params.fail_on_exhaust,
            })
          }
          placeholder="пусто — без ограничения"
        />
      </Row>
      <Row label="Откат между попытками, мин">
        <OptionalIntInput
          value={params.cooldown_minutes}
          onChange={(v) => onChange({ ...params, cooldown_minutes: v === undefined || v === 0 ? undefined : v })}
          placeholder="пусто — без отката"
        />
      </Row>
      <label
        className={`flex items-start gap-2 min-w-0 ${limited ? 'cursor-pointer' : 'opacity-50 cursor-not-allowed'}`}
        title={limited ? undefined : 'Сначала ограничьте число попыток'}
      >
        <input
          type="checkbox"
          checked={limited && Boolean(params.fail_on_exhaust)}
          disabled={!limited}
          onChange={(e) => onChange({ ...params, fail_on_exhaust: e.target.checked || undefined })}
          className="mt-0.5 w-4 h-4 accent-gold shrink-0"
        />
        <span className="text-white text-sm">
          Провал задания при исчерпании попыток
          {!limited && <span className="text-white/40 text-xs"> — только при ограниченном числе попыток</span>}
        </span>
      </label>
    </div>
  );
};

/** FEAT-253: «Сопроводить жителя» — the time on the road (required) and what the NPC does after arriving */
const EscortNpcEditor = ({ params, onChange }: Omit<ObjectiveParamsEditorProps, 'objectiveType'>) => (
  <>
    <Row label="Время на дорогу, мин">
      <input
        type="number"
        min={ESCORT_TIME_MIN}
        max={ESCORT_TIME_MAX}
        value={params.time_limit_minutes ?? ''}
        onChange={(e) =>
          onChange({ ...params, time_limit_minutes: e.target.value === '' ? undefined : Number(e.target.value) })
        }
        className="input-underline !text-sm w-full"
        placeholder={`${ESCORT_TIME_MIN}–${ESCORT_TIME_MAX}`}
      />
    </Row>
    <Row label="После прибытия">
      <select
        value={params.on_success ?? 'stay'}
        onChange={(e) => onChange({ ...params, on_success: e.target.value === 'return' ? 'return' : 'stay' })}
        className="input-underline !text-sm w-full"
      >
        <option value="stay" className={OPTION}>Житель остаётся на месте</option>
        <option value="return" className={OPTION}>Житель возвращается домой</option>
      </select>
    </Row>
  </>
);

const ObjectiveParamsEditor = ({ objectiveType, params, onChange }: ObjectiveParamsEditorProps) => {
  if (objectiveType === 'riddle') return <RiddleEditor params={params} onChange={onChange} />;
  if (objectiveType === 'escort_npc') return <EscortNpcEditor params={params} onChange={onChange} />;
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
