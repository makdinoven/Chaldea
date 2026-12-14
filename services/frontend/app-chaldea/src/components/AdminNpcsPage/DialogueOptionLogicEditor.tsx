import { useEffect, useState } from 'react';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import QuestConditionListEditor, {
  CONDITION_LABEL as LABEL,
  ConditionField as Field,
  FromStagesPicker,
  StageSelect,
  cleanCondition,
  conditionListProblem,
  conditionsFromRead,
} from './QuestConditionListEditor';
import {
  DIALOGUE_CONDITION_KIND_LABELS,
  DIALOGUE_CONDITIONS_MAX,
  DIALOGUE_EFFECT_FAIL_TEXT_MAX,
  DIALOGUE_EFFECT_FROM_MAX,
  WORLD_CONDITION_HINTS,
  type DialogueCondition,
  type DialogueQuestEffect,
} from '../../types/quests';

export { invalidateQuestStagesCache } from './QuestConditionListEditor';

/*
  FEAT-220 §3.3–3.4: «Условия и действие» of a dialogue option.
  - conditions: all of them must hold (each may be negated with «НЕ»); unmet → the option is hidden
    or shown locked with «Нужно: …» (`show_locked`);
  - action with a quest: «Перевести на этап» — choosing the option moves the character's quest to a stage
    (optionally only from some stages); FEAT-221 «Провалить задание» — the quest fails with a text.
  The server re-checks everything on choose.
*/

export type QuestEffectType = DialogueQuestEffect['type'];

/** The quest action while it is being edited (ids may still be missing). */
export interface QuestEffectDraft {
  type: QuestEffectType;
  quest_id: number | null;
  /** quest_set_stage only */
  to_stage_id: number | null;
  from_stage_ids: number[];
  /** quest_fail only; '' = the server default «Провалено в разговоре с «NPC»» */
  fail_text: string;
}

export interface OptionLogic {
  conditions: DialogueCondition[];
  show_locked: boolean;
  quest_effect: QuestEffectDraft | null;
}

export const EMPTY_OPTION_LOGIC: OptionLogic = { conditions: [], show_locked: false, quest_effect: null };

const EMPTY_EFFECT: QuestEffectDraft = { type: 'quest_set_stage', quest_id: null, to_stage_id: null, from_stage_ids: [], fail_text: '' };

const DIALOGUE_KINDS = DIALOGUE_CONDITION_KIND_LABELS.map((k) => k.value);

/** An option of the admin tree read → the logic part of the form. */
export const optionLogicFromRead = (opt: {
  conditions?: DialogueCondition[] | null;
  show_locked?: boolean | null;
  quest_effect?: DialogueQuestEffect | null;
}): OptionLogic => {
  const e = opt.quest_effect;
  return {
    conditions: conditionsFromRead(opt.conditions),
    show_locked: !!opt.show_locked,
    quest_effect: e
      ? {
          type: e.type === 'quest_fail' ? 'quest_fail' : 'quest_set_stage',
          quest_id: e.quest_id ?? null,
          to_stage_id: e.type === 'quest_set_stage' ? (e.to_stage_id ?? null) : null,
          from_stage_ids: Array.isArray(e.from_stage_ids) ? e.from_stage_ids : [],
          fail_text: e.type === 'quest_fail' ? (e.fail_text ?? '') : '',
        }
      : null,
  };
};

/** Why the option's logic cannot be saved yet (Russian), or null. */
export const optionLogicProblem = (logic: OptionLogic): string | null => {
  const condProblem = conditionListProblem(logic.conditions, DIALOGUE_CONDITIONS_MAX, 'условие', DIALOGUE_KINDS);
  if (condProblem) return condProblem;
  const e = logic.quest_effect;
  if (e) {
    const what = e.type === 'quest_fail' ? 'провал' : 'ветка';
    if (!e.quest_id) return `${what}: выберите задание`;
    if (e.from_stage_ids.length > DIALOGUE_EFFECT_FROM_MAX) return `${what}: не больше ${DIALOGUE_EFFECT_FROM_MAX} этапов «с»`;
    if (e.type === 'quest_fail') {
      if (e.fail_text.trim().length > DIALOGUE_EFFECT_FAIL_TEXT_MAX) {
        return `провал: текст — не длиннее ${DIALOGUE_EFFECT_FAIL_TEXT_MAX} символов`;
      }
    } else {
      if (!e.to_stage_id) return 'ветка: выберите этап, на который переводит ответ';
      if (e.from_stage_ids.includes(e.to_stage_id)) return 'ветка: этап назначения не может быть среди этапов «с»';
    }
  }
  return null;
};

const effectPayload = (e: QuestEffectDraft | null): DialogueQuestEffect | null => {
  if (!e || !e.quest_id) return null;
  const from = e.from_stage_ids.length ? { from_stage_ids: e.from_stage_ids } : {};
  if (e.type === 'quest_fail') {
    const text = e.fail_text.trim();
    return { type: 'quest_fail', quest_id: e.quest_id, ...from, ...(text ? { fail_text: text } : {}) };
  }
  if (!e.to_stage_id) return null;
  return { type: 'quest_set_stage', quest_id: e.quest_id, to_stage_id: e.to_stage_id, ...from };
};

/** The option fields of the save payload (call after `optionLogicProblem` returned null). */
export const optionLogicPayload = (
  logic: OptionLogic,
): { conditions: DialogueCondition[] | null; show_locked: boolean; quest_effect: DialogueQuestEffect | null } => ({
  conditions: logic.conditions.length ? logic.conditions.map(cleanCondition) : null,
  show_locked: logic.conditions.length ? logic.show_locked : false,
  quest_effect: effectPayload(logic.quest_effect),
});

/* ── UI ── */

interface DialogueOptionLogicEditorProps {
  logic: OptionLogic;
  onChange: (logic: OptionLogic) => void;
  /** 422 of the last save about this option */
  error?: string | null;
}

const EFFECT_TYPES: { value: QuestEffectType; label: string }[] = [
  { value: 'quest_set_stage', label: 'Перевести на этап' },
  { value: 'quest_fail', label: 'Провалить задание' },
];

const DialogueOptionLogicEditor = ({ logic, onChange, error }: DialogueOptionLogicEditorProps) => {
  const count = logic.conditions.length;
  const hasEffect = logic.quest_effect !== null;
  const [open, setOpen] = useState(count > 0 || hasEffect);
  useEffect(() => {
    if (error) setOpen(true);
  }, [error]);

  const effect = logic.quest_effect;
  const summary = [
    count ? `условий: ${count}` : null,
    effect ? (effect.type === 'quest_fail' ? 'провал задания' : 'ветка') : null,
  ]
    .filter(Boolean)
    .join(' · ');
  const setEffect = (patch: Partial<QuestEffectDraft>) =>
    effect && onChange({ ...logic, quest_effect: { ...effect, ...patch } });

  return (
    <div className="flex flex-col gap-2 w-full min-w-0">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 self-start text-xs text-white/60 hover:text-gold transition-colors"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          className={`w-3.5 h-3.5 transition-transform ${open ? 'rotate-90' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
        </svg>
        Условия и действие
        {summary && <span className="text-gold/80">({summary})</span>}
      </button>

      {open && (
        <div className="flex flex-col gap-3 border-l border-white/10 pl-3">
          {/* Conditions */}
          <div className="flex flex-col gap-2">
            <span className={LABEL}>
              Условия показа ({count}/{DIALOGUE_CONDITIONS_MAX})
            </span>
            <span className="text-white/40 text-xs leading-snug">
              Ответ доступен, только если выполнены все условия. «НЕ» переворачивает условие. Для «или» сделайте два
              ответа.
            </span>
            <QuestConditionListEditor
              conditions={logic.conditions}
              onChange={(conditions) => onChange({ ...logic, conditions })}
              kinds={DIALOGUE_CONDITION_KIND_LABELS}
              defaultKind="quest_active"
              max={DIALOGUE_CONDITIONS_MAX}
              regionDefaultHint="По умолчанию — край этого НПС"
              hints={WORLD_CONDITION_HINTS}
            />
            {count > 0 && (
              <div className="flex flex-col sm:flex-row gap-1.5 sm:gap-5">
                <span className="text-white/60 text-xs">Если условие не выполнено:</span>
                <label className="flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="radio"
                    checked={!logic.show_locked}
                    onChange={() => onChange({ ...logic, show_locked: false })}
                    className="w-4 h-4 accent-gold"
                  />
                  <span className="text-white/80 text-xs">скрыть ответ</span>
                </label>
                <label className="flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="radio"
                    checked={logic.show_locked}
                    onChange={() => onChange({ ...logic, show_locked: true })}
                    className="w-4 h-4 accent-gold"
                  />
                  <span className="text-white/80 text-xs">показать с замком и «Нужно: …»</span>
                </label>
              </div>
            )}
          </div>

          {/* Quest action: branch or failure */}
          <div className="flex flex-col gap-2">
            <label className="flex items-center gap-2 cursor-pointer select-none">
              <input
                type="checkbox"
                checked={hasEffect}
                onChange={(e) => onChange({ ...logic, quest_effect: e.target.checked ? { ...EMPTY_EFFECT } : null })}
                className="w-4 h-4 accent-gold"
              />
              <span className="text-white/80 text-sm">Действие с заданием</span>
            </label>
            {effect && (
              <div className="flex flex-col gap-3">
                <div className="flex flex-col sm:flex-row gap-1.5 sm:gap-5">
                  {EFFECT_TYPES.map((t) => (
                    <label key={t.value} className="flex items-center gap-2 cursor-pointer select-none">
                      <input
                        type="radio"
                        checked={effect.type === t.value}
                        onChange={() => setEffect({ type: t.value, to_stage_id: null })}
                        className="w-4 h-4 accent-gold"
                      />
                      <span
                        className={`text-sm ${t.value === 'quest_fail' && effect.type === t.value ? 'text-site-red' : 'text-white/80'}`}
                      >
                        {t.label}
                      </span>
                    </label>
                  ))}
                </div>
                <div className="flex flex-wrap gap-3">
                  <Field label="Задание" wide>
                    <EntityPicker
                      kind="quest"
                      value={effect.quest_id}
                      onChange={(id) => setEffect({ quest_id: id, to_stage_id: null, from_stage_ids: [] })}
                    />
                  </Field>
                  {effect.type === 'quest_set_stage' && (
                    <Field label="На этап" wide>
                      <StageSelect
                        questId={effect.quest_id}
                        value={effect.to_stage_id}
                        placeholder="— Этап —"
                        onChange={(id) =>
                          setEffect({ to_stage_id: id, from_stage_ids: effect.from_stage_ids.filter((s) => s !== id) })
                        }
                      />
                    </Field>
                  )}
                </div>
                {effect.quest_id && (
                  <div className="flex flex-col gap-1.5">
                    <span className={LABEL}>Только с этапов (необязательно)</span>
                    <FromStagesPicker
                      questId={effect.quest_id}
                      values={effect.from_stage_ids}
                      exclude={effect.type === 'quest_set_stage' ? effect.to_stage_id : null}
                      onChange={(ids) => setEffect({ from_stage_ids: ids.slice(0, DIALOGUE_EFFECT_FROM_MAX) })}
                      emptyText="У задания нет этапов — ответ действует, пока задание взято"
                    />
                  </div>
                )}
                {effect.type === 'quest_fail' && (
                  <label className="flex flex-col gap-1 min-w-0 w-full sm:max-w-[520px]">
                    <span className={LABEL}>
                      Текст провала ({effect.fail_text.length}/{DIALOGUE_EFFECT_FAIL_TEXT_MAX})
                    </span>
                    <input
                      value={effect.fail_text}
                      maxLength={DIALOGUE_EFFECT_FAIL_TEXT_MAX}
                      onChange={(e) => setEffect({ fail_text: e.target.value })}
                      placeholder="по умолчанию: «Провалено в разговоре с НПС»"
                      className="input-underline !text-sm w-full"
                    />
                  </label>
                )}
                <span className="text-white/40 text-xs leading-snug">
                  {effect.type === 'quest_fail'
                    ? 'Ответ виден, только если у игрока взято это задание и (если отмечены) оно стоит на одном из этапов «с». Выбор ответа проваливает задание (в групповом — у всего отряда); игрок увидит текст провала. Откат или окончательный провал — по настройкам задания.'
                    : 'Ответ виден, только если у игрока взято это задание, оно не на этапе назначения и (если отмечены) стоит на одном из этапов «с». После выбора ответ пропадает — выбор зафиксирован.'}
                </span>
              </div>
            )}
          </div>

          {error && <span className="text-site-red text-xs">{error}</span>}
        </div>
      )}
      {!open && error && <span className="text-site-red text-xs">{error}</span>}
    </div>
  );
};

export default DialogueOptionLogicEditor;
