// FEAT-249 stage 3 — the quest's lead content in the quest editor: «Намёк» (rumours and letters),
// «Письмо-зазывалка» with its trigger, «После сдачи даёт зацепки». Only quests given by a resident or a board,
// standard, with the source not hidden, can send a letter or be hinted (the server checks the same on save).
import { EntityListPicker, EntityPicker } from '../Admin/DungeonsPage/editor/pickers';

export const LEAD_HINT_MAX = 300;
export const LEAD_LETTER_MAX = 4000;
export const AFTER_LEADS_MAX = 10;
const LEAD_LEVEL_MAX = 1000;

export type LeadTriggerKind = '' | 'enter_region' | 'reach_level' | 'complete_quest';

export interface LeadTriggerWire {
  kind: Exclude<LeadTriggerKind, ''>;
  region_id?: number | null;
  level?: number | null;
  quest_id?: number | null;
}

export interface LeadContentForm {
  lead_hint: string;
  lead_letter: string;
  trigger_kind: LeadTriggerKind;
  trigger_region_id: number | null;
  trigger_level: string;
  trigger_quest_id: number | null;
  after_lead_quest_ids: number[];
}

export const EMPTY_LEAD_CONTENT: LeadContentForm = {
  lead_hint: '',
  lead_letter: '',
  trigger_kind: '',
  trigger_region_id: null,
  trigger_level: '',
  trigger_quest_id: null,
  after_lead_quest_ids: [],
};

interface LeadContentRead {
  lead_hint?: string | null;
  lead_letter?: string | null;
  lead_letter_trigger?: LeadTriggerWire | null;
  after_lead_quest_ids?: number[] | null;
}

export const leadContentFromRead = (q: LeadContentRead): LeadContentForm => {
  const t = q.lead_letter_trigger ?? null;
  return {
    lead_hint: q.lead_hint ?? '',
    lead_letter: q.lead_letter ?? '',
    trigger_kind: t?.kind ?? '',
    trigger_region_id: t?.kind === 'enter_region' ? t.region_id ?? null : null,
    // reach_level: the level itself; enter_region: the optional «с уровня» (FEAT-255)
    trigger_level:
      (t?.kind === 'reach_level' || t?.kind === 'enter_region') && t.level != null ? String(t.level) : '',
    trigger_quest_id: t?.kind === 'complete_quest' ? t.quest_id ?? null : null,
    after_lead_quest_ids: Array.isArray(q.after_lead_quest_ids) ? q.after_lead_quest_ids : [],
  };
};

/** The trigger in words (FEAT-255: «при входе в край с N уровня»); '' when no trigger is chosen */
export const describeLeadTrigger = (f: LeadContentForm): string => {
  const level = f.trigger_level.trim();
  switch (f.trigger_kind) {
    case 'enter_region':
      return level
        ? `Письмо придёт при входе в выбранный край с ${level} уровня — когда персонаж будет в крае и наберёт уровень, в любом порядке`
        : 'Письмо придёт при входе в выбранный край, на любом уровне';
    case 'reach_level':
      return level ? `Письмо придёт по достижении ${level} уровня, где бы персонаж ни был` : '';
    case 'complete_quest':
      return 'Письмо придёт после сдачи выбранного задания';
    default:
      return '';
  }
};

/** Can this quest send a letter / be an after-quest hint at all */
export const leadContentAllowed = (sourceType: string, questType: string, hideSourceHint: boolean): boolean =>
  (sourceType === 'npc' || sourceType === 'board') && questType === 'standard' && !hideSourceHint;

/** The payload part, or a Russian error. Sent every time (null / [] clear). */
export const leadContentPayload = (
  f: LeadContentForm,
  opts: { editingId: number | null; allowed: boolean },
):
  | string
  | {
      lead_hint: string | null;
      lead_letter: string | null;
      lead_letter_trigger: LeadTriggerWire | null;
      after_lead_quest_ids: number[];
    } => {
  const hint = f.lead_hint.trim();
  const letter = f.lead_letter.trim();
  if (hint.length > LEAD_HINT_MAX) return `Намёк — не длиннее ${LEAD_HINT_MAX} символов`;
  if (letter.length > LEAD_LETTER_MAX) return `Письмо-зазывалка — не длиннее ${LEAD_LETTER_MAX} символов`;
  let trigger: LeadTriggerWire | null = null;
  if (f.trigger_kind === 'enter_region') {
    if (!f.trigger_region_id) return 'Выберите край, при входе в который придёт письмо';
    trigger = { kind: 'enter_region', region_id: f.trigger_region_id };
    // FEAT-255: optional «с уровня» — empty = any level
    if (f.trigger_level.trim()) {
      const level = Number(f.trigger_level);
      if (!Number.isInteger(level) || level < 1 || level > LEAD_LEVEL_MAX) {
        return `Уровень письма — целое число от 1 до ${LEAD_LEVEL_MAX}`;
      }
      trigger.level = level;
    }
  } else if (f.trigger_kind === 'reach_level') {
    const level = Number(f.trigger_level);
    if (!f.trigger_level.trim() || !Number.isInteger(level) || level < 1 || level > LEAD_LEVEL_MAX) {
      return `Укажите уровень письма — целое число от 1 до ${LEAD_LEVEL_MAX}`;
    }
    trigger = { kind: 'reach_level', level };
  } else if (f.trigger_kind === 'complete_quest') {
    if (!f.trigger_quest_id) return 'Выберите задание, после сдачи которого придёт письмо';
    if (opts.editingId && f.trigger_quest_id === opts.editingId) {
      return 'Условие письма: нельзя ждать сдачи этого же задания';
    }
    trigger = { kind: 'complete_quest', quest_id: f.trigger_quest_id };
  }
  if (letter && !trigger) return 'Выберите, когда отправить письмо-зазывалку';
  if (trigger && !letter) return 'Укажите текст письма-зазывалки или уберите условие отправки';
  if (letter && !opts.allowed) {
    return 'Письмо-зазывалка — только у стандартного задания жителя или доски, где берут его не скрыто';
  }
  if (opts.editingId && f.after_lead_quest_ids.includes(opts.editingId)) {
    return 'После сдачи: задание не может давать зацепку само на себя';
  }
  if (f.after_lead_quest_ids.length > AFTER_LEADS_MAX) return `После сдачи — не больше ${AFTER_LEADS_MAX} зацепок`;
  return {
    lead_hint: hint || null,
    lead_letter: letter || null,
    lead_letter_trigger: letter ? trigger : null,
    after_lead_quest_ids: f.after_lead_quest_ids,
  };
};

interface QuestLeadContentSectionProps {
  value: LeadContentForm;
  onChange: (next: LeadContentForm) => void;
  editingId: number | null;
  /** False for item / place / repeatable / hidden-source quests: no letter */
  letterAllowed: boolean;
}

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const HINT = 'text-white/40 text-xs leading-snug';
const TEXTAREA =
  'w-full bg-black/40 border border-white/15 rounded-card px-3 py-2 text-white text-sm leading-relaxed focus:border-gold focus:outline-none transition-colors duration-200 ease-site resize-y';

const QuestLeadContentSection = ({ value, onChange, editingId, letterAllowed }: QuestLeadContentSectionProps) => {
  const set = (patch: Partial<LeadContentForm>) => onChange({ ...value, ...patch });

  return (
    <div className="flex flex-col gap-4 bg-white/[0.03] rounded-card p-3 sm:p-4 min-w-0">
      <span className={LABEL}>Зацепки: намёк, письмо, подсказки после сдачи</span>

      <label className="flex flex-col gap-1 min-w-0">
        <span className={LABEL}>
          Намёк (для слухов и писем) · {value.lead_hint.trim().length}/{LEAD_HINT_MAX}
        </span>
        <textarea
          value={value.lead_hint}
          maxLength={LEAD_HINT_MAX}
          rows={2}
          onChange={(e) => set({ lead_hint: e.target.value })}
          className={TEXTAREA}
          placeholder="Например: старому смотрителю маяка нужен кто-то, кто не боится ночной воды"
        />
        <span className={HINT}>
          Короткая суть дела без названия задания. Её пересказывают трактирщики и жители, а в записной книжке она
          видна под записью (у запечатанного письма — нет).
        </span>
      </label>

      <div className="flex flex-col gap-2 min-w-0">
        <span className={LABEL}>
          Письмо-зазывалка · {value.lead_letter.trim().length}/{LEAD_LETTER_MAX}
        </span>
        {!letterAllowed && (
          <span className="text-site-red text-xs leading-snug">
            Письмо уходит только от задания жителя или доски, стандартного, где берут его не скрыто.
          </span>
        )}
        <textarea
          value={value.lead_letter}
          maxLength={LEAD_LETTER_MAX}
          rows={5}
          onChange={(e) => set({ lead_letter: e.target.value })}
          className={TEXTAREA}
          placeholder="Текст письма от лица того, кто даёт задание"
        />
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 min-w-0">
          <label className="flex flex-col gap-1 min-w-0">
            <span className={LABEL}>Когда придёт письмо</span>
            <select
              value={value.trigger_kind}
              onChange={(e) => set({ trigger_kind: e.target.value as LeadTriggerKind, trigger_level: '' })}
              className="input-underline w-full"
            >
              <option value="" className="bg-site-dark text-white">Не отправлять</option>
              <option value="enter_region" className="bg-site-dark text-white">Вошёл в край</option>
              <option value="reach_level" className="bg-site-dark text-white">Достиг уровня</option>
              <option value="complete_quest" className="bg-site-dark text-white">Закрыл задание</option>
            </select>
          </label>
          {value.trigger_kind === 'enter_region' && (
            <div className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>Край</span>
              <EntityPicker kind="region" value={value.trigger_region_id} onChange={(id) => set({ trigger_region_id: id })} />
            </div>
          )}
          {value.trigger_kind === 'enter_region' && (
            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>С уровня (необязательно)</span>
              <input
                type="number"
                min={1}
                max={LEAD_LEVEL_MAX}
                value={value.trigger_level}
                onChange={(e) => set({ trigger_level: e.target.value })}
                className="input-underline w-full"
                placeholder="Любой"
              />
            </label>
          )}
          {value.trigger_kind === 'reach_level' && (
            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>Уровень</span>
              <input
                type="number"
                min={1}
                max={LEAD_LEVEL_MAX}
                value={value.trigger_level}
                onChange={(e) => set({ trigger_level: e.target.value })}
                className="input-underline w-full"
              />
            </label>
          )}
          {value.trigger_kind === 'complete_quest' && (
            <div className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>Задание</span>
              <EntityPicker kind="quest" value={value.trigger_quest_id} onChange={(id) => set({ trigger_quest_id: id })} />
            </div>
          )}
        </div>
        {value.trigger_kind && <span className="text-gold/80 text-xs leading-snug">{describeLeadTrigger(value)}</span>}
        <span className={HINT}>
          Письмо приходит один раз, запечатанным: игрок видит только печать («Вам письмо от …»). Чтобы прочесть, он
          пишет пост с действием «Вскрыть письмо». Персонаж, которому задание не подходит по полу, классу или расе,
          письма не получит; если рано по уровню или репутации — получит с пометкой «рано».
        </span>
      </div>

      <div className="flex flex-col gap-1.5 min-w-0">
        <span className={LABEL}>
          После сдачи даёт зацепки ({value.after_lead_quest_ids.length}/{AFTER_LEADS_MAX})
        </span>
        <div className="w-full lg:max-w-[560px]">
          <EntityListPicker
            kind="quest"
            ids={value.after_lead_quest_ids}
            exclude={editingId ? [editingId] : []}
            onChange={(ids) => set({ after_lead_quest_ids: ids.slice(0, AFTER_LEADS_MAX) })}
          />
        </div>
        <span className={HINT}>
          Сдавшему это задание в записную книжку ляжет зацепка на каждое выбранное (только задания жителей и досок,
          стандартные). Неподходящие по полу, классу или расе пропускаются.
        </span>
      </div>
    </div>
  );
};

export default QuestLeadContentSection;
