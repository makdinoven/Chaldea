import QuestConditionListEditor, { cleanCondition, conditionListProblem, conditionsFromRead } from './QuestConditionListEditor';
import { FAIL_KINDS } from './QuestStagesEditor';
import {
  FAIL_CONDITION_HINTS,
  FAIL_CONDITION_KIND_LABELS,
  FAIL_CONDITIONS_MAX,
  QUEST_TIME_LIMIT_MAX_MINUTES,
  type DialogueCondition,
} from '../../types/quests';

/*
  FEAT-221 §3.1–3.2: «Время и провал» of a quest.
  - time limit (whole quest, from the moment it is taken; empty = no limit) in minutes / hours / days;
  - after a failure: retake after a cooldown (empty / 0 = right away) OR «провал окончательный» (never again) —
    the two exclude each other;
  - fail conditions of the whole quest (any-of). Stage-only conditions live on the stage cards.
*/

export type DurationUnit = 'min' | 'hour' | 'day';

const UNIT_MINUTES: Record<DurationUnit, number> = { min: 1, hour: 60, day: 1440 };

const UNITS: { value: DurationUnit; label: string }[] = [
  { value: 'min', label: 'минут' },
  { value: 'hour', label: 'часов' },
  { value: 'day', label: 'дней' },
];

/** A duration as typed: digits + unit; '' = not set */
export interface DurationForm {
  value: string;
  unit: DurationUnit;
}

export interface QuestTimeFailForm {
  time_limit: DurationForm;
  retry_cooldown: DurationForm;
  fail_is_final: boolean;
  fail_conditions: DialogueCondition[];
}

/** Minutes from the server → the largest whole unit (null / 0 → empty). */
export const durationFromMinutes = (minutes: number | null | undefined): DurationForm => {
  if (!minutes || minutes < 0) return { value: '', unit: 'hour' };
  if (minutes % UNIT_MINUTES.day === 0) return { value: String(minutes / UNIT_MINUTES.day), unit: 'day' };
  if (minutes % UNIT_MINUTES.hour === 0) return { value: String(minutes / UNIT_MINUTES.hour), unit: 'hour' };
  return { value: String(minutes), unit: 'min' };
};

/** null = empty */
export const durationMinutes = (d: DurationForm): number | null =>
  d.value.trim() === '' ? null : Number(d.value) * UNIT_MINUTES[d.unit];

export const EMPTY_TIME_FAIL: QuestTimeFailForm = {
  time_limit: { value: '', unit: 'hour' },
  retry_cooldown: { value: '', unit: 'hour' },
  fail_is_final: false,
  fail_conditions: [],
};

export const timeFailFromRead = (q: {
  time_limit_minutes?: number | null;
  retry_cooldown_minutes?: number | null;
  fail_is_final?: boolean | null;
  fail_conditions?: DialogueCondition[] | null;
}): QuestTimeFailForm => ({
  time_limit: durationFromMinutes(q.time_limit_minutes),
  retry_cooldown: durationFromMinutes(q.retry_cooldown_minutes),
  fail_is_final: !!q.fail_is_final,
  fail_conditions: conditionsFromRead(q.fail_conditions),
});

/** «2 ч», «30 мин», «3 дн» — for list badges. */
export const formatMinutesShort = (minutes: number): string => {
  const d = durationFromMinutes(minutes);
  return `${d.value} ${d.unit === 'day' ? 'дн' : d.unit === 'hour' ? 'ч' : 'мин'}`;
};

const MAX_TEXT = '30 дней';

/** Why the section cannot be saved yet (Russian), or null. */
export const timeFailProblem = (f: QuestTimeFailForm): string | null => {
  const limit = durationMinutes(f.time_limit);
  if (limit !== null && (!Number.isInteger(limit) || limit < 1)) return 'Лимит времени — целое число больше 0 (или пусто)';
  if (limit !== null && limit > QUEST_TIME_LIMIT_MAX_MINUTES) return `Лимит времени — не больше ${MAX_TEXT}`;
  const cooldown = durationMinutes(f.retry_cooldown);
  if (cooldown !== null && (!Number.isInteger(cooldown) || cooldown < 0)) return 'Откат после провала — целое число (или пусто)';
  if (cooldown !== null && cooldown > QUEST_TIME_LIMIT_MAX_MINUTES) return `Откат после провала — не больше ${MAX_TEXT}`;
  if (f.fail_is_final && (cooldown ?? 0) > 0) return 'Выберите: откат или окончательный провал';
  return conditionListProblem(f.fail_conditions, FAIL_CONDITIONS_MAX, 'Условие провала', FAIL_KINDS);
};

/** The quest fields of the save payload (null clears; call after `timeFailProblem` returned null). */
export const timeFailPayload = (f: QuestTimeFailForm) => {
  const cooldown = f.fail_is_final ? null : durationMinutes(f.retry_cooldown);
  return {
    time_limit_minutes: durationMinutes(f.time_limit),
    retry_cooldown_minutes: cooldown ? cooldown : null,
    fail_is_final: f.fail_is_final,
    fail_conditions: f.fail_conditions.length ? f.fail_conditions.map(cleanCondition) : null,
  };
};

/** 422 messages of the last save */
export interface TimeFailErrors {
  time_limit: string | null;
  retry_cooldown: string | null;
  fail_conditions: Record<number, string>;
  /** about the list as a whole (no index) */
  fail_conditions_general: string | null;
}

export const NO_TIME_FAIL_ERRORS: TimeFailErrors = {
  time_limit: null,
  retry_cooldown: null,
  fail_conditions: {},
  fail_conditions_general: null,
};

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const DIGITS_RE = /^\d*$/;
const OPT = 'bg-site-dark text-white';

const DurationInput = ({
  value,
  onChange,
  placeholder,
  disabled = false,
}: {
  value: DurationForm;
  onChange: (d: DurationForm) => void;
  placeholder: string;
  disabled?: boolean;
}) => (
  <div className="flex items-end gap-2 min-w-0">
    <input
      inputMode="numeric"
      value={value.value}
      disabled={disabled}
      onChange={(e) => DIGITS_RE.test(e.target.value) && onChange({ ...value, value: e.target.value })}
      placeholder={placeholder}
      className="input-underline !text-sm w-28 min-w-0 disabled:opacity-40"
    />
    <select
      value={value.unit}
      disabled={disabled}
      onChange={(e) => onChange({ ...value, unit: e.target.value as DurationUnit })}
      className="input-underline !text-sm w-28 disabled:opacity-40"
    >
      {UNITS.map((u) => (
        <option key={u.value} value={u.value} className={OPT}>{u.label}</option>
      ))}
    </select>
  </div>
);

interface QuestTimeFailSectionProps {
  value: QuestTimeFailForm;
  onChange: (patch: Partial<QuestTimeFailForm>) => void;
  errors: TimeFailErrors;
}

const QuestTimeFailSection = ({ value, onChange, errors }: QuestTimeFailSectionProps) => {
  const limit = durationMinutes(value.time_limit);
  const cooldown = durationMinutes(value.retry_cooldown);
  const penalised = limit !== null || (cooldown ?? 0) > 0 || value.fail_is_final || value.fail_conditions.length > 0;
  return (
    <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <span className={LABEL}>Время и провал</span>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 sm:gap-5">
        {/* Time limit */}
        <div className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Лимит времени</span>
          <DurationInput
            value={value.time_limit}
            onChange={(time_limit) => onChange({ time_limit })}
            placeholder="без лимита"
          />
          <span className="text-white/40 text-xs leading-snug">
            На всё задание, с момента взятия (до {MAX_TEXT}); часы идут и когда игрок не в игре. Пусто — без лимита.
            Изменение действует только для новых взятий.
          </span>
          {errors.time_limit && <span className="text-site-red text-xs">{errors.time_limit}</span>}
        </div>

        {/* Retake: cooldown or never */}
        <div className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Взять снова после провала через</span>
          <DurationInput
            value={value.retry_cooldown}
            onChange={(retry_cooldown) => onChange({ retry_cooldown })}
            placeholder="сразу"
            disabled={value.fail_is_final}
          />
          <label className="flex items-center gap-2 cursor-pointer select-none mt-1">
            <input
              type="checkbox"
              checked={value.fail_is_final}
              onChange={(e) =>
                onChange(
                  e.target.checked
                    ? { fail_is_final: true, retry_cooldown: { ...value.retry_cooldown, value: '' } }
                    : { fail_is_final: false },
                )
              }
              className="w-4 h-4 accent-gold"
            />
            <span className={`text-sm ${value.fail_is_final ? 'text-site-red' : 'text-white/80'}`}>Провал окончательный</span>
          </label>
          <span className="text-white/40 text-xs leading-snug">
            {value.fail_is_final
              ? 'Проваленное задание закрыто для персонажа навсегда.'
              : 'Пусто — взять снова можно сразу. Либо отметьте «Провал окончательный» — тогда откат не нужен.'}
          </span>
          {errors.retry_cooldown && <span className="text-site-red text-xs">{errors.retry_cooldown}</span>}
        </div>
      </div>

      {/* Quest-level fail conditions */}
      <div className="flex flex-col gap-2">
        <span className={LABEL}>
          Условия провала ({value.fail_conditions.length}/{FAIL_CONDITIONS_MAX})
        </span>
        <span className="text-white/40 text-xs leading-snug">
          Задание проваливается, как только выполнено любое из условий. Игрок видит их в журнале («Провал, если: …»).
          Условия только для одного этапа задаются в карточке этапа.
        </span>
        <QuestConditionListEditor
          conditions={value.fail_conditions}
          onChange={(fail_conditions) => onChange({ fail_conditions })}
          kinds={FAIL_CONDITION_KIND_LABELS}
          defaultKind="npc_dead"
          max={FAIL_CONDITIONS_MAX}
          regionDefaultHint="По умолчанию — край квестодателя"
          hints={FAIL_CONDITION_HINTS}
          errors={errors.fail_conditions}
          addLabel="+ Добавить условие провала"
        />
        {errors.fail_conditions_general && <span className="text-site-red text-xs">{errors.fail_conditions_general}</span>}
      </div>

      {penalised && (
        <span className="text-gold/80 text-xs leading-snug">
          Отказ игрока от такого задания считается провалом (с откатом или окончательно) — таймер не сбросить отказом.
          Провал можно задать и ответом в диалоге: действие «Провалить задание».
        </span>
      )}
    </div>
  );
};

export default QuestTimeFailSection;
