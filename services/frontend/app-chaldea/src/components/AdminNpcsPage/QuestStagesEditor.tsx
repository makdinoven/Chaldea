import { useState, type ReactNode } from 'react';
import { RewardItemRows } from './QuestRewardOptionsEditor';
import { TitleSelect } from '../Admin/FactionsPage/adminShared';
import QuestConditionListEditor, {
  cleanCondition,
  conditionListProblem,
  conditionsFromRead,
} from './QuestConditionListEditor';
import NpcFateEditor, { fatesFromRead, fatesPayload, type NpcFateForm } from './NpcFateEditor';
import EndingWantedEditor, {
  emptyEndingWanted,
  endingWantedFromRead,
  endingWantedPayload,
  type EndingWantedForm,
  type EndingWantedPayload,
} from './EndingWantedEditor';
import {
  ENDING_FAME_MAX,
  ENDING_REPUTATION_LIMIT,
  ENDING_SHADOW_MAX,
  FAIL_CONDITION_HINTS,
  FAIL_CONDITION_KIND_LABELS,
  FAIL_CONDITIONS_MAX,
  QUEST_REWARD_OPTION_AMOUNT_MAX,
  QUEST_REWARD_OPTION_ITEMS_MAX,
  QUEST_REWARD_OPTION_QUANTITY_MAX,
  QUEST_STAGE_ENDING_TITLE_MAX,
  QUEST_STAGE_TITLE_MAX,
  QUEST_STAGES_MAX,
  type DialogueCondition,
  type QuestStage,
  type QuestStageWrite,
} from '../../types/quests';

/** FEAT-221: kinds allowed in quest / stage fail conditions */
export const FAIL_KINDS = FAIL_CONDITION_KIND_LABELS.map((k) => k.value);

/*
  FEAT-220 §3.1: «Этапы» of a quest. A stage is one of:
  - обычный — has objectives; when they are done the quest moves on (to the chosen next stage or the next by order);
  - развилка — no objectives; waits for a dialogue choice (an option with «Перевести задание на этап»);
  - концовка — the quest becomes turn-in-able there; may add a bonus to the reward.
  Stages are referenced inside the form by a local `uid` (ids exist only for saved stages);
  the payload uses indices of the `stages` array.
*/

export interface StageForm {
  /** local key: `s<id>` for a saved stage, `n<seq>` for a new one */
  uid: string;
  id: number | null;
  title: string;
  description: string;
  is_ending: boolean;
  /** uid of the explicit next stage; null = the next one by order */
  next_uid: string | null;
  ending_title: string;
  /** typed text, '' = 0 */
  reward_currency: string;
  reward_exp: string;
  reward_items: { item_id: number; quantity: number }[];
  /** FEAT-221: the quest fails if any of these holds while the holder is on this stage */
  fail_conditions: DialogueCondition[];
  /** FEAT-227: ending only — typed text; '' = the quest's value (replaces it, does not add) */
  reward_reputation: string;
  reward_fame: string;
  /** FEAT-228: ending only — «тень» of this ending; '' = the quest's value, 0 = none for this ending */
  reward_shadow: string;
  /** FEAT-233: ending only — a title for this ending, IN ADDITION to the quest's title (null = none) */
  reward_title_id: number | null;
  /** FEAT-252: ending only — «судьба жителя» of this ending */
  npc_fates: NpcFateForm[];
  /** FEAT-271: ending only — «розыск за концовку» */
  wanted: EndingWantedForm;
}

export type StageKind = 'normal' | 'fork' | 'ending';

let newStageSeq = 0;

export const savedStageUid = (id: number): string => `s${id}`;

export const newStage = (title = ''): StageForm => {
  newStageSeq += 1;
  return {
    uid: `n${newStageSeq}`,
    id: null,
    title,
    description: '',
    is_ending: false,
    next_uid: null,
    ending_title: '',
    reward_currency: '',
    reward_exp: '',
    reward_items: [],
    fail_conditions: [],
    reward_reputation: '',
    reward_fame: '',
    reward_shadow: '',
    reward_title_id: null,
    npc_fates: [],
    wanted: emptyEndingWanted(),
  };
};

/** The admin read (ordered) → form rows. */
export const stagesFromRead = (stages: QuestStage[]): StageForm[] =>
  stages.map((s) => ({
    uid: savedStageUid(s.id),
    id: s.id,
    title: s.title || '',
    description: s.description || '',
    is_ending: !!s.is_ending,
    next_uid: s.next_stage_id != null ? savedStageUid(s.next_stage_id) : null,
    ending_title: s.ending_title || '',
    reward_currency: s.reward_currency ? String(s.reward_currency) : '',
    reward_exp: s.reward_exp ? String(s.reward_exp) : '',
    reward_items: (s.reward_items || []).map((ri) => ({ item_id: ri.item_id, quantity: ri.quantity || 1 })),
    fail_conditions: conditionsFromRead(s.fail_conditions),
    reward_reputation: s.reward_reputation == null ? '' : String(s.reward_reputation),
    reward_fame: s.reward_fame == null ? '' : String(s.reward_fame),
    reward_shadow: s.reward_shadow == null ? '' : String(s.reward_shadow),
    reward_title_id: s.reward_title_id ?? null,
    npc_fates: fatesFromRead(s.npc_fates), // FEAT-252
    wanted: endingWantedFromRead(s), // FEAT-271
  }));

export const stageKind = (stage: StageForm, objectiveCount: number): StageKind =>
  stage.is_ending ? 'ending' : objectiveCount > 0 ? 'normal' : 'fork';

/** «Этап 2 «Находка»» — used in error texts and selects. */
export const stageLabel = (stages: StageForm[], index: number): string => {
  const title = stages[index]?.title.trim();
  return title ? `Этап ${index + 1} «${title}»` : `Этап ${index + 1}`;
};

const amount = (text: string): number => (text.trim() === '' ? 0 : Number(text));
/** FEAT-227: '' → null (the quest value) */
const optionalAmount = (text: string): number | null => (text.trim() === '' || text.trim() === '-' ? null : Number(text));

/**
 * Validates what the client can see and builds `stages` for the save payload.
 * Returns a Russian error text or the list (payload order = form order, sort_order = index).
 * The graph rules (cycles, «последний этап должен быть концовкой» …) are checked by the server — its 422 points at the stage.
 */
export const buildStagesPayload = (
  stages: StageForm[],
  objectiveCount: (uid: string) => number,
): string | QuestStageWrite[] => {
  if (stages.length === 0) return 'Добавьте хотя бы один этап или выключите этапы';
  if (stages.length > QUEST_STAGES_MAX) return `Этапов — не больше ${QUEST_STAGES_MAX}`;
  if (!stages.some((s) => s.is_ending)) return 'Хотя бы один этап должен быть концовкой';
  const indexOf = new Map(stages.map((s, i) => [s.uid, i]));
  const out: QuestStageWrite[] = [];
  for (let i = 0; i < stages.length; i += 1) {
    const s = stages[i];
    const where = `Этап ${i + 1}`;
    if (!s.title.trim()) return `${where}: укажите название`;
    const kind = stageKind(s, objectiveCount(s.uid));
    const nextIndex = kind === 'normal' && s.next_uid ? (indexOf.get(s.next_uid) ?? null) : null;
    if (nextIndex === i) return `${where}: этап не может вести сам в себя`;
    let gold = 0;
    let exp = 0;
    let items: { item_id: number; quantity: number }[] = [];
    let reputation: number | null = null;
    let fame: number | null = null;
    let shadow: number | null = null;
    let fates: QuestStageWrite['npc_fates'] = null;
    let wanted: EndingWantedPayload = { wanted_region_id: null, wanted_country_id: null, wanted_points: null };
    if (s.is_ending) {
      // FEAT-271: «розыск за концовку»
      const wantedOrError = endingWantedPayload(s.wanted, where);
      if (typeof wantedOrError === 'string') return wantedOrError;
      wanted = wantedOrError;
      // FEAT-252: «судьба жителя» of this ending
      const fateList = fatesPayload(s.npc_fates, where);
      if (typeof fateList === 'string') return fateList;
      fates = fateList.length ? fateList : null;
      reputation = optionalAmount(s.reward_reputation);
      fame = optionalAmount(s.reward_fame);
      if (reputation !== null && (!Number.isInteger(reputation) || Math.abs(reputation) > ENDING_REPUTATION_LIMIT)) {
        return `${where}: репутация концовки — целое число от −${ENDING_REPUTATION_LIMIT} до ${ENDING_REPUTATION_LIMIT}`;
      }
      if (fame !== null && (!Number.isInteger(fame) || fame < 0 || fame > ENDING_FAME_MAX)) {
        return `${where}: слава концовки — целое число от 0 до ${ENDING_FAME_MAX}`;
      }
      shadow = optionalAmount(s.reward_shadow);
      if (shadow !== null && (!Number.isInteger(shadow) || shadow < 0 || shadow > ENDING_SHADOW_MAX)) {
        return `${where}: тень концовки — целое число от 0 до ${ENDING_SHADOW_MAX}`;
      }
      gold = amount(s.reward_currency);
      exp = amount(s.reward_exp);
      for (const v of [gold, exp]) {
        if (!Number.isInteger(v) || v < 0 || v > QUEST_REWARD_OPTION_AMOUNT_MAX) {
          return `${where}: деньги и опыт концовки — целые числа от 0 до ${QUEST_REWARD_OPTION_AMOUNT_MAX.toLocaleString('ru-RU')}`;
        }
      }
      if (s.reward_items.length > QUEST_REWARD_OPTION_ITEMS_MAX) {
        return `${where}: предметов концовки — не больше ${QUEST_REWARD_OPTION_ITEMS_MAX}`;
      }
      if (s.reward_items.some((ri) => ri.quantity < 1 || ri.quantity > QUEST_REWARD_OPTION_QUANTITY_MAX)) {
        return `${where}: количество предмета — от 1 до ${QUEST_REWARD_OPTION_QUANTITY_MAX}`;
      }
      items = s.reward_items;
    }
    const failProblem = conditionListProblem(s.fail_conditions, FAIL_CONDITIONS_MAX, 'условие провала', FAIL_KINDS);
    if (failProblem) return `${where}: ${failProblem}`;
    out.push({
      ...(s.id ? { id: s.id } : {}),
      title: s.title.trim(),
      description: s.description.trim() || null,
      sort_order: i,
      is_ending: s.is_ending,
      next_stage_index: nextIndex,
      ending_title: s.is_ending ? s.ending_title.trim() || null : null,
      reward_currency: gold,
      reward_exp: exp,
      reward_items: items,
      fail_conditions: s.fail_conditions.length ? s.fail_conditions.map(cleanCondition) : null,
      reward_reputation: reputation,
      reward_fame: fame,
      reward_shadow: shadow,
      reward_title_id: s.is_ending ? s.reward_title_id : null, // FEAT-233
      npc_fates: fates, // FEAT-252
      ...wanted, // FEAT-271
    });
  }
  return out;
};

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const DIGITS_RE = /^\d*$/;
const SIGNED_DIGITS_RE = /^-?\d*$/;

const KIND_BADGE: Record<StageKind, { label: string; cls: string }> = {
  normal: { label: 'Этап', cls: 'bg-site-blue/20 text-site-blue' },
  fork: { label: 'Развилка', cls: 'bg-gold/20 text-gold' },
  ending: { label: 'Концовка', cls: 'bg-stat-energy/20 text-stat-energy' },
};

const ArrowIcon = ({ up }: { up: boolean }) => (
  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
    <path strokeLinecap="round" strokeLinejoin="round" d={up ? 'M5 15l7-7 7 7' : 'M19 9l-7 7-7-7'} />
  </svg>
);

interface QuestStagesEditorProps {
  stages: StageForm[];
  onChange: (stages: StageForm[]) => void;
  /** how many objectives are assigned to the stage (0 → a fork) */
  objectiveCount: (uid: string) => number;
  /** the objective rows of the stage + its «add objective» button */
  renderObjectives: (uid: string) => ReactNode;
  /** removes the stage and its objectives (the editor has already asked for confirmation) */
  onRemoveStage: (uid: string) => void;
  /** 422 of the last save: payload index → message */
  stageErrors: Record<number, string>;
  /** 422 about the stages as a whole (no index) */
  generalError: string | null;
  /** currency name in the genitive plural («марок») */
  currencyLabel: string;
  /** FEAT-221: 422 of the last save about a stage fail condition: stage index → condition index → message */
  failConditionErrors?: Record<number, Record<number, string>>;
  /** FEAT-252: the quest is a world quest (the fate editor warns otherwise) */
  isWorld?: boolean;
}

/** FEAT-221: «Условия провала на этом этапе» — folded unless there are conditions or errors. */
const StageFailConditions = ({
  conditions,
  onChange,
  errors,
}: {
  conditions: DialogueCondition[];
  onChange: (list: DialogueCondition[]) => void;
  errors?: Record<number, string>;
}) => {
  const hasErrors = !!errors && Object.keys(errors).length > 0;
  const [open, setOpen] = useState(conditions.length > 0);
  const shown = open || hasErrors;
  return (
    <div className="flex flex-col gap-2">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex items-center gap-1.5 self-start text-xs text-white/60 hover:text-gold transition-colors"
      >
        <svg
          xmlns="http://www.w3.org/2000/svg"
          className={`w-3.5 h-3.5 transition-transform ${shown ? 'rotate-90' : ''}`}
          fill="none"
          viewBox="0 0 24 24"
          stroke="currentColor"
          strokeWidth={2}
        >
          <path strokeLinecap="round" strokeLinejoin="round" d="M9 5l7 7-7 7" />
        </svg>
        Условия провала на этом этапе
        {conditions.length > 0 && <span className="text-site-red/90">({conditions.length})</span>}
      </button>
      {shown && (
        <div className="flex flex-col gap-2 border-l border-site-red/30 pl-3">
          <span className="text-white/40 text-xs leading-snug">
            Действуют, только пока задание на этом этапе. Хватит любого одного условия.
          </span>
          <QuestConditionListEditor
            conditions={conditions}
            onChange={onChange}
            kinds={FAIL_CONDITION_KIND_LABELS}
            defaultKind="npc_dead"
            max={FAIL_CONDITIONS_MAX}
            regionDefaultHint="По умолчанию — край квестодателя"
            hints={FAIL_CONDITION_HINTS}
            errors={errors}
            addLabel="+ Добавить условие провала"
          />
        </div>
      )}
    </div>
  );
};

const QuestStagesEditor = ({
  stages,
  onChange,
  objectiveCount,
  renderObjectives,
  onRemoveStage,
  stageErrors,
  generalError,
  currencyLabel,
  failConditionErrors,
  isWorld = false,
}: QuestStagesEditorProps) => {
  const update = (index: number, patch: Partial<StageForm>) =>
    onChange(stages.map((s, i) => (i === index ? { ...s, ...patch } : s)));

  const move = (index: number, delta: -1 | 1) => {
    const to = index + delta;
    if (to < 0 || to >= stages.length) return;
    const next = stages.slice();
    [next[index], next[to]] = [next[to], next[index]];
    onChange(next);
  };

  const remove = (index: number) => {
    const s = stages[index];
    const count = objectiveCount(s.uid);
    const text = count
      ? `Удалить ${stageLabel(stages, index)}? Задачи этапа (${count}) удалятся вместе с ним.`
      : `Удалить ${stageLabel(stages, index)}?`;
    if (!window.confirm(text)) return;
    onRemoveStage(s.uid);
  };

  return (
    <div className="flex flex-col gap-3">
      <span className="text-white/40 text-xs leading-snug">
        Игрок видит только текущий этап и пройденные. Этап с задачами переходит дальше, когда они выполнены; этап без
        задач — развилка, он ждёт выбора игрока в диалоге с НПС (ответ с действием «Перевести на этап»). Сдать
        задание можно только на этапе-концовке.
      </span>
      {generalError && <span className="text-site-red text-xs">{generalError}</span>}

      {stages.map((s, idx) => {
        const count = objectiveCount(s.uid);
        const kind = stageKind(s, count);
        const badge = KIND_BADGE[kind];
        const byOrder = idx + 1 < stages.length ? stageLabel(stages, idx + 1) : null;
        const error = stageErrors[idx];
        return (
          <div
            key={s.uid}
            className={`flex flex-col gap-3 rounded-card border p-3 sm:p-4 ${error ? 'border-site-red/60' : 'border-white/10'}`}
          >
            {/* Header: number, kind, order, delete */}
            <div className="flex items-center gap-2 flex-wrap">
              <span className="gold-text text-sm font-medium shrink-0">Этап {idx + 1}</span>
              <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase ${badge.cls}`}>{badge.label}</span>
              <div className="flex items-center gap-1 ml-auto">
                <button
                  type="button"
                  onClick={() => move(idx, -1)}
                  disabled={idx === 0}
                  className="p-1 text-white/60 hover:text-white transition-colors disabled:opacity-30"
                  title="Выше"
                >
                  <ArrowIcon up />
                </button>
                <button
                  type="button"
                  onClick={() => move(idx, 1)}
                  disabled={idx === stages.length - 1}
                  className="p-1 text-white/60 hover:text-white transition-colors disabled:opacity-30"
                  title="Ниже"
                >
                  <ArrowIcon up={false} />
                </button>
                <button
                  type="button"
                  onClick={() => remove(idx)}
                  className="text-xs text-site-red hover:text-white transition-colors px-1"
                >
                  Удалить
                </button>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <label className="flex flex-col gap-1 min-w-0">
                <span className={LABEL}>Название этапа</span>
                <input
                  value={s.title}
                  maxLength={QUEST_STAGE_TITLE_MAX}
                  onChange={(e) => update(idx, { title: e.target.value })}
                  placeholder="Например: «Находка»"
                  className="input-underline !text-sm w-full"
                />
              </label>
              <label className="flex items-center gap-2 cursor-pointer select-none sm:self-end sm:pb-1">
                <input
                  type="checkbox"
                  checked={s.is_ending}
                  onChange={(e) => update(idx, { is_ending: e.target.checked, next_uid: e.target.checked ? null : s.next_uid })}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">Концовка (здесь задание сдаётся)</span>
              </label>
            </div>

            <label className="flex flex-col gap-1">
              <span className={LABEL}>Описание (видит игрок)</span>
              <textarea
                value={s.description}
                onChange={(e) => update(idx, { description: e.target.value })}
                rows={2}
                className="textarea-bordered text-sm"
                placeholder="Что происходит на этом этапе..."
              />
            </label>

            {/* Where it leads */}
            {kind === 'normal' && (
              <label className="flex flex-col gap-1 min-w-0 sm:max-w-[420px]">
                <span className={LABEL}>Следующий этап</span>
                <select
                  value={s.next_uid ?? ''}
                  onChange={(e) => update(idx, { next_uid: e.target.value || null })}
                  className="input-underline !text-sm w-full"
                >
                  <option value="" className="bg-site-dark text-white">
                    {byOrder ? `По порядку (${byOrder})` : 'По порядку — дальше этапов нет'}
                  </option>
                  {stages.map((other, oi) =>
                    oi === idx ? null : (
                      <option key={other.uid} value={other.uid} className="bg-site-dark text-white">
                        {stageLabel(stages, oi)}
                      </option>
                    ),
                  )}
                </select>
                {!byOrder && !s.next_uid && (
                  <span className="text-site-red text-xs">Последний этап должен быть концовкой — или выберите следующий</span>
                )}
              </label>
            )}
            {kind === 'fork' && (
              <span className="text-gold/90 text-xs leading-snug">
                Развилка — ждёт выбора игрока в диалоге. Добавьте в диалог НПС ответ с действием «Перевести на этап» с этого
                этапа на нужную ветку.
              </span>
            )}

            {/* Ending: title + bonus */}
            {kind === 'ending' && (
              <div className="flex flex-col gap-3 border-l border-stat-energy/30 pl-3">
                <label className="flex flex-col gap-1 min-w-0 sm:max-w-[420px]">
                  <span className={LABEL}>Название концовки</span>
                  <input
                    value={s.ending_title}
                    maxLength={QUEST_STAGE_ENDING_TITLE_MAX}
                    onChange={(e) => update(idx, { ending_title: e.target.value })}
                    placeholder={s.title.trim() ? `по умолчанию: ${s.title.trim()}` : 'Например: «Амулет возвращён старосте»'}
                    className="input-underline !text-sm w-full"
                  />
                  <span className="text-white/40 text-xs">Видна игроку в истории и при сдаче</span>
                </label>
                <span className={LABEL}>Прибавка к награде за эту концовку</span>
                <div className="grid grid-cols-2 gap-3 sm:max-w-[420px]">
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs">Деньги ({currencyLabel})</span>
                    <input
                      inputMode="numeric"
                      value={s.reward_currency}
                      onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_currency: e.target.value })}
                      placeholder="0"
                      className="input-underline !text-sm w-full"
                    />
                  </label>
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs">Опыт</span>
                    <input
                      inputMode="numeric"
                      value={s.reward_exp}
                      onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_exp: e.target.value })}
                      placeholder="0"
                      className="input-underline !text-sm w-full"
                    />
                  </label>
                </div>
                <div className="flex flex-col gap-2">
                  <span className="text-white/50 text-xs">
                    Предметы ({s.reward_items.length}/{QUEST_REWARD_OPTION_ITEMS_MAX})
                  </span>
                  <RewardItemRows items={s.reward_items} onChange={(reward_items) => update(idx, { reward_items })} />
                </div>
                {/* FEAT-233: this ending's own title — added to the quest's title (not replacing it) */}
                <div className="sm:max-w-[320px]">
                  <TitleSelect
                    value={s.reward_title_id}
                    onChange={(id) => update(idx, { reward_title_id: id })}
                    label="Титул за концовку"
                    hint="Выдаётся вместе с титулом задания"
                    labelClassName="text-white/50 text-xs"
                    fieldClassName="input-underline !text-sm w-full"
                  />
                </div>
                {/* FEAT-227: this ending's own reputation / fame — REPLACES the quest's values (FEAT-228: + shadow) */}
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 sm:max-w-[620px]">
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs">Репутация за концовку</span>
                    <input
                      inputMode="numeric"
                      value={s.reward_reputation}
                      onChange={(e) => SIGNED_DIGITS_RE.test(e.target.value) && update(idx, { reward_reputation: e.target.value })}
                      placeholder="как у задания"
                      className="input-underline !text-sm w-full"
                    />
                    <span className="text-white/40 text-xs">
                      ±{ENDING_REPUTATION_LIMIT}, можно минус; пусто — как у задания
                    </span>
                  </label>
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs">Слава за концовку</span>
                    <input
                      inputMode="numeric"
                      value={s.reward_fame}
                      onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_fame: e.target.value })}
                      placeholder="как у задания"
                      className="input-underline !text-sm w-full"
                    />
                    <span className="text-white/40 text-xs">0…{ENDING_FAME_MAX}; пусто — как у задания</span>
                  </label>
                  <label className="flex flex-col gap-1 min-w-0">
                    <span className="text-white/50 text-xs">Тень за концовку</span>
                    <input
                      inputMode="numeric"
                      value={s.reward_shadow}
                      onChange={(e) => DIGITS_RE.test(e.target.value) && update(idx, { reward_shadow: e.target.value })}
                      placeholder="как у задания"
                      className="input-underline !text-sm w-full"
                    />
                    <span className="text-white/40 text-xs">0…{ENDING_SHADOW_MAX}; 0 — без тени; пусто — как у задания</span>
                  </label>
                </div>
                <span className="text-white/40 text-xs leading-snug sm:max-w-[520px]">
                  Заполненное значение заменяет репутацию / славу / тень задания для этой концовки (не прибавляется).
                </span>
                {/* FEAT-271: the law of a region / country is after the character who reached this ending */}
                <EndingWantedEditor value={s.wanted} onChange={(wanted) => update(idx, { wanted })} />
                {/* FEAT-252: what this ending does to NPCs */}
                <NpcFateEditor
                  fates={s.npc_fates}
                  onChange={(npc_fates) => update(idx, { npc_fates })}
                  isWorld={isWorld}
                  title="Судьба жителя при этой концовке"
                  hint="Срабатывает один раз в мире. Судьба этой концовки заменяет судьбу того же жителя из настроек задания."
                />
              </div>
            )}

            {/* FEAT-221: failure while on this stage */}
            <StageFailConditions
              conditions={s.fail_conditions}
              onChange={(fail_conditions) => update(idx, { fail_conditions })}
              errors={failConditionErrors?.[idx]}
            />

            {/* Objectives of the stage */}
            <div className="flex flex-col gap-2">
              <span className={LABEL}>Задачи этапа ({count})</span>
              {renderObjectives(s.uid)}
            </div>

            {error && <span className="text-site-red text-xs">{error}</span>}
          </div>
        );
      })}

      {stages.length < QUEST_STAGES_MAX && (
        <button
          type="button"
          onClick={() => onChange([...stages, newStage()])}
          className="text-sm text-site-blue hover:text-white transition-colors self-start"
        >
          + Добавить этап ({stages.length}/{QUEST_STAGES_MAX})
        </button>
      )}
    </div>
  );
};

export default QuestStagesEditor;
