import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { ChevronDown, X } from 'react-feather';
import type {
  PostDeliveryOption,
  PostQuestOption,
  PostSkillOption,
  PostSkillTarget,
  PostSkillUse,
  QuestMark,
  SkillMark,
} from '../types';
import {
  DEFAULT_GATE_COST,
  FALLBACK_GATE_STYLE,
  GATE_COST,
  GATE_LABEL,
  GATE_ORDER,
  GATE_SEARCH_THRESHOLD,
  GATE_STYLE,
  POST_SKILLS_MAX,
  SKILL_GATE_COST,
  TARGETLESS_CHIP_LABEL,
  TARGETLESS_GATES,
  type GateOptions,
} from '../gateConstants';
import {
  questChipProgress,
  questCounterHint,
  questIntentBlocker,
  questIntentHint,
  questIntentUnmet,
} from './questChips';
import { deliveryBagText, deliveryBlocker, deliveryName, deliveryUnmet } from './deliveryChips';
import { skillChipLabel, skillCostText, skillEffectHint, targetsForSkill } from './skillChips';
import type { NpcCapabilitiesResponse } from '../../../../types/npcAi';
import {
  NPC_PURPOSE_CHAT,
  QUEST_CHOICE_SYMBOL_COST,
  type PendingQuestChoice,
} from '../../../../types/npcAi';
import { LETTER_OPEN_SYMBOL_COST, type QuestLetterSummary } from '../../../../types/questLeads';

/** FEAT-246: the capabilities of one addressed NPC, as the composer loaded them. */
export type NpcPurposeState =
  | { status: 'loading' }
  | { status: 'ok'; caps: NpcCapabilitiesResponse }
  | { status: 'error'; error: string };

/** FEAT-246: the gate whose targets get a «Цель обращения» select. */
const NPC_DIALOGUE_GATE = 'npc_dialogue';

/** A gate the edited post already owns (or has requested) — shown, never removable. */
export interface LockedGate {
  action_type: string;
  /** Number of targets, as `post.gates` / `post.pending_gates` carry it. */
  count: number;
  /** `true` = filed through moderation and not yet ruled on. */
  pending?: boolean;
}

export interface PostActionsPickerProps {
  /** Targets available on this location, keyed by `action_type`. */
  gateOptions: GateOptions;
  /** Gate types offered in the panel; default = every `GATE_ORDER` type with targets here. */
  pickableTypes?: readonly string[];
  selectedGates: Record<string, number[]>;
  onToggleGate: (actionType: string, targetId: number) => void;
  /** Omitted → no «Задания» section (FEAT-243: the edit modal passes them within the add window). */
  questOptions?: PostQuestOption[];
  selectedQuestIds?: number[];
  onToggleQuest?: (opt: PostQuestOption) => void;
  questOptionsError?: string | null;
  onRetryQuestOptions?: () => void;
  /**
   * FEAT-243, edit mode: why an unselected quest chip cannot be added (`null` = it can). Replaces the
   * composer's check against the location's targets / the newly ticked gates — an edited post's chips
   * are checked against the intents the post already holds.
   */
  questBlocker?: (opt: PostQuestOption) => string | null;
  /** FEAT-243, edit mode: heading hint of the «Задания» section (default: the composer's). */
  questSectionNote?: string;
  /** FEAT-259, create mode only: items the character may hand to NPCs here («Передать жителю»). */
  deliveries?: PostDeliveryOption[];
  selectedDeliveryIds?: number[];
  onToggleDelivery?: (opt: PostDeliveryOption) => void;
  /** The panel was opened — the parent may re-read what it offers. */
  onPanelOpen?: () => void;
  /** Edit mode: gates the post already owns / has requested — read-only chips. */
  lockedGates?: LockedGate[];
  /** Edit mode: quest objectives chosen at publication — read-only chips (decision В1). */
  lockedQuestMarks?: QuestMark[];
  /** FEAT-238, create mode only. Omitted (edit mode) → no «Навыки» section. */
  skillOptions?: PostSkillOption[];
  /** FEAT-238: possible targets of peaceful skills on this location (self first). */
  skillTargets?: PostSkillTarget[];
  selectedSkills?: PostSkillUse[];
  onToggleSkill?: (opt: PostSkillOption) => void;
  onSetSkillTarget?: (skillId: number, targetId: number | null) => void;
  skillOptionsError?: string | null;
  onRetrySkillOptions?: () => void;
  /** FEAT-238: why the selected skills together cannot be paid (shown in red). */
  skillSumHint?: string | null;
  /** FEAT-238, edit mode: skills used at publication — read-only chips. */
  lockedSkillMarks?: SkillMark[];
  /** FEAT-249 stage 3: the character's sealed letters — «Вскрыть письмо» (one per post). */
  sealedLetters?: QuestLetterSummary[];
  selectedLetterId?: number | null;
  onSelectLetter?: (questId: number | null) => void;
  /** FEAT-257: the decision this post carries (picked in a conversation, not here). */
  questChoice?: PendingQuestChoice | null;
  /** FEAT-257: why this decision cannot be published now — the chip turns red. */
  questChoiceBlocker?: string | null;
  onRemoveQuestChoice?: () => void;
  /** Ask the server again whether the decision is available; absent = nothing to ask. */
  onRecheckQuestChoice?: () => void;
  questChoiceChecking?: boolean;
  /**
   * FEAT-246, create mode only: capabilities of each selected «Диалог с НПС» target.
   * Omitted → no «Цель обращения» select (edit mode: the purpose cannot change after publication).
   */
  npcPurposeStates?: Record<number, NpcPurposeState>;
  /** FEAT-246: the chosen purpose per NPC id (absent = «Просто поговорить»). */
  npcPurposes?: Record<number, string>;
  onSetNpcPurpose?: (npcId: number, purpose: string) => void;
  onRetryNpcPurpose?: (npcId: number) => void;
  /** Total minimum the server will demand — shown in the summary line. */
  requiredSymbols: number;
  /** Blocks every toggle (e.g. while saving). */
  disabled?: boolean;
  /** Notice at the top of the expanded panel (edit mode: «не сработает сразу…»). */
  panelNote?: ReactNode;
  /** Under every selected gate type in the panel (edit mode: «после одобрения…»). */
  selectedGateNote?: string;
  /** Shown under the summary line, e.g. why nothing can be added. */
  footerNote?: ReactNode;
  /** Gate types that are listed but cannot be picked: type → hint. */
  disabledTypes?: Record<string, string>;
}

const gateStyle = (at: string) => GATE_STYLE[at] ?? FALLBACK_GATE_STYLE;
const gateLabel = (at: string) => GATE_LABEL[at] ?? at;
const gateCost = (at: string) => GATE_COST[at] ?? DEFAULT_GATE_COST;

const CHIP_BASE =
  'inline-flex items-center gap-1 max-w-full min-h-[32px] pl-2.5 text-[11.5px] font-medium rounded-full border break-words';

/**
 * FEAT-237 (stage 2): compact «Действия в посту» block of the post composer and
 * of the post edit modal.
 *
 * Collapsed by default to one line — the chosen actions and quest chips as
 * removable chips plus the total minimum. «+ Добавить действие» opens a panel:
 * the «Задания» chips first, then one accordion row per gate type with its
 * targets inside (a search field when a type has many targets).
 *
 * The picker owns only presentation state (open / accordion / search); the
 * selection lives in the parent, which also computes `requiredSymbols` and
 * builds the wire payload — so the request body is exactly what it was.
 */
const PostActionsPicker = ({
  gateOptions,
  pickableTypes,
  selectedGates,
  onToggleGate,
  questOptions,
  selectedQuestIds = [],
  onToggleQuest,
  questOptionsError = null,
  onRetryQuestOptions,
  questBlocker,
  questSectionNote,
  deliveries = [],
  selectedDeliveryIds = [],
  onToggleDelivery,
  onPanelOpen,
  lockedGates = [],
  lockedQuestMarks = [],
  skillOptions,
  skillTargets = [],
  selectedSkills = [],
  onToggleSkill,
  onSetSkillTarget,
  skillOptionsError = null,
  onRetrySkillOptions,
  skillSumHint = null,
  lockedSkillMarks = [],
  sealedLetters = [],
  selectedLetterId = null,
  onSelectLetter,
  questChoice = null,
  questChoiceBlocker = null,
  onRemoveQuestChoice,
  onRecheckQuestChoice,
  questChoiceChecking = false,
  npcPurposeStates,
  npcPurposes = {},
  onSetNpcPurpose,
  onRetryNpcPurpose,
  requiredSymbols,
  disabled = false,
  panelNote,
  selectedGateNote,
  footerNote,
  disabledTypes = {},
}: PostActionsPickerProps) => {
  const [open, setOpen] = useState(false);
  const [openTypes, setOpenTypes] = useState<string[]>([]);
  const [search, setSearch] = useState<Record<string, string>>({});
  const rootRef = useRef<HTMLDivElement>(null);

  const types = useMemo(
    () =>
      (pickableTypes ?? GATE_ORDER).filter((at) => (gateOptions[at]?.length ?? 0) > 0),
    [pickableTypes, gateOptions],
  );
  const questMode = onToggleQuest !== undefined;
  const quests = questOptions ?? [];
  const hasQuestSection = questMode && (quests.length > 0 || questOptionsError !== null);
  const skillMode = onToggleSkill !== undefined;
  const skills = skillOptions ?? [];
  const hasSkillSection = skillMode && skills.length > 0;
  const letterMode = onSelectLetter !== undefined;
  const hasLetterSection = letterMode && sealedLetters.length > 0;
  const hasDeliverySection = onToggleDelivery !== undefined && deliveries.length > 0;
  const canPick = types.length > 0 || hasQuestSection || hasDeliverySection || hasSkillSection || hasLetterSection;

  // A lone gate type needs no extra click to reach its targets.
  useEffect(() => {
    if (open && types.length === 1) setOpenTypes((prev) => (prev.length === 0 ? [types[0]] : prev));
  }, [open, types]);

  // «Готово» or a click anywhere outside closes the panel; the selection stays in the parent.
  // `click`, not `mousedown`: collapsing on mousedown shifts the layout under the
  // pointer, so the mouseup lands elsewhere and a click on «Опубликовать» below
  // the panel is swallowed. A target already detached (a removed chip's ✕) is
  // not an outside click.
  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      const target = e.target as Node | null;
      if (!target || !target.isConnected) return;
      if (rootRef.current && !rootRef.current.contains(target)) setOpen(false);
    };
    document.addEventListener('click', onClick);
    return () => document.removeEventListener('click', onClick);
  }, [open]);

  const targetName = (at: string, id: number) => {
    if (TARGETLESS_GATES.has(at)) return TARGETLESS_CHIP_LABEL[at] ?? gateLabel(at);
    return (
      gateOptions[at]?.find((o) => o.id === id)?.name ??
      (at === NPC_DIALOGUE_GATE ? deliveries.find((d) => d.npc_id === id)?.npc_name : undefined) ??
      `#${id}`
    );
  };

  /** FEAT-246: «Торговля» etc. for a selected NPC target; null for «Просто поговорить» / unknown. */
  const purposeLabel = (npcId: number): string | null => {
    const key = npcPurposes[npcId];
    const state = npcPurposeStates?.[npcId];
    if (!key || key === NPC_PURPOSE_CHAT || state?.status !== 'ok') return null;
    return state.caps.purposes.find((p) => p.key === key)?.label ?? null;
  };

  /** FEAT-246: «Цель обращения» select (+ «отвечает сам») under each selected NPC target. */
  const renderNpcPurposes = (selectedIds: number[]) => {
    if (!npcPurposeStates || selectedIds.length === 0) return null;
    return (
      <div className="flex flex-col gap-2 pt-1 min-w-0">
        {selectedIds.map((npcId) => {
          const name = targetName(NPC_DIALOGUE_GATE, npcId);
          const state = npcPurposeStates[npcId];
          const selectId = `post-npc-purpose-${npcId}`;
          return (
            <div key={npcId} className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-1.5 min-w-0">
              <label htmlFor={selectId} className="text-[11px] text-white/60 break-words">
                Цель обращения — {name}
              </label>
              {(!state || state.status === 'loading') && (
                <span className="text-[11px] text-white/40">загружаем…</span>
              )}
              {state?.status === 'error' && (
                <span className="flex flex-wrap items-center gap-2 text-[11px] text-site-red break-words">
                  <span>Не удалось загрузить цели обращения: {state.error}</span>
                  {onRetryNpcPurpose && (
                    <button
                      type="button"
                      onClick={() => onRetryNpcPurpose(npcId)}
                      className="text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
                    >
                      Повторить
                    </button>
                  )}
                </span>
              )}
              {state?.status === 'ok' && (
                <>
                  <select
                    id={selectId}
                    value={npcPurposes[npcId] ?? NPC_PURPOSE_CHAT}
                    disabled={disabled || state.caps.purposes.length <= 1}
                    onChange={(e) => onSetNpcPurpose?.(npcId, e.target.value)}
                    className="w-full sm:w-auto sm:min-w-[200px] bg-black/60 border border-white/20 text-white text-xs rounded-[10px] px-3 min-h-[32px] focus:border-gold focus:outline-none transition-colors duration-200 ease-site disabled:opacity-60"
                  >
                    {state.caps.purposes.length === 0 && <option value={NPC_PURPOSE_CHAT}>Просто поговорить</option>}
                    {state.caps.purposes.map((p) => (
                      <option key={p.key} value={p.key}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                  {state.caps.ai_replies && (
                    <span
                      className="text-[10.5px] text-site-blue/80 break-words"
                      title="Житель ответит на пост сам, своими словами (ответ сгенерирован ИИ)"
                    >
                      ✦ отвечает сам
                    </span>
                  )}
                </>
              )}
            </div>
          );
        })}
      </div>
    );
  };

  const selectedGateChips = (pickableTypes ?? GATE_ORDER).flatMap((at) =>
    (selectedGates[at] ?? []).map((id) => ({ at, id })),
  );
  const selectedQuests = quests.filter((o) => selectedQuestIds.includes(o.objective_id));
  const selectedDeliveries = deliveries.filter((d) => selectedDeliveryIds.includes(d.progress_id));
  /** FEAT-259: why a hand-over cannot go with this post; a selected one must also address its NPC. */
  const deliveryProblem = (d: PostDeliveryOption, on: boolean): string | null =>
    deliveryBlocker(d, selectedDeliveries, questChoice?.questId ?? null) ??
    (on ? deliveryUnmet(d, selectedGates) : null);
  const deliveryProblems = selectedDeliveries.flatMap((d) => {
    const problem = deliveryProblem(d, true);
    return problem ? [{ id: d.progress_id, text: `Передать: ${deliveryName(d)}. ${problem}` }] : [];
  });
  const selectedSkillChips = selectedSkills
    .map((u) => ({ use: u, opt: skills.find((o) => o.skill_id === u.skill_id) }))
    .filter((x): x is { use: PostSkillUse; opt: PostSkillOption } => x.opt !== undefined);
  const selectedLetter = sealedLetters.find((l) => l.quest_id === selectedLetterId) ?? null;
  const nothingChosen =
    questChoice === null &&
    selectedLetter === null &&
    selectedGateChips.length === 0 &&
    selectedQuests.length === 0 &&
    selectedDeliveries.length === 0 &&
    selectedSkillChips.length === 0 &&
    lockedGates.length === 0 &&
    lockedQuestMarks.length === 0 &&
    lockedSkillMarks.length === 0;

  const toggleType = (at: string) =>
    setOpenTypes((prev) => (prev.includes(at) ? prev.filter((t) => t !== at) : [...prev, at]));

  const removeBtn = (label: string, onClick: () => void) => (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      aria-label={`Убрать: ${label}`}
      title="Убрать"
      className="w-8 h-8 -my-1.5 shrink-0 inline-flex items-center justify-center rounded-full opacity-70 hover:opacity-100 hover:bg-white/10 transition-opacity duration-200 ease-site disabled:opacity-30 disabled:cursor-not-allowed"
    >
      <X size={12} />
    </button>
  );

  return (
    <div
      ref={rootRef}
      className="flex flex-col gap-2.5 p-3 sm:p-3.5 rounded-card bg-white/[0.02] border border-white/[0.06] min-w-0"
    >
      {/* Summary line — always visible. */}
      <div className="flex flex-wrap items-center gap-1.5 text-xs min-w-0">
        <span className="text-white/70 font-medium">Действия в посту:</span>
        {nothingChosen && <span className="text-white/45">нет</span>}

        {lockedQuestMarks.map((m) => (
          <span
            key={`lq-${m.objective_id}`}
            title="Задание выбрано при публикации — изменить нельзя"
            className={`${CHIP_BASE} pr-2.5 chip-outline chip-outline-active cursor-default`}
          >
            <span aria-hidden="true">🔒</span>📜 {m.quest_title}
          </span>
        ))}
        {lockedGates.map((g) =>
          g.pending ? (
            <span
              key={`pg-${g.action_type}`}
              title="Заявка на это намерение ждёт решения администратора"
              className={`${CHIP_BASE} pr-2.5 border-dashed border-gold/40 bg-gold/[0.06] text-gold/90 cursor-default`}
            >
              <span aria-hidden="true">⏳</span>
              {gateStyle(g.action_type).icon} {gateLabel(g.action_type)}
              {g.count > 1 ? ` ×${g.count}` : ''}
              <span className="text-white/45 font-normal">· на рассмотрении</span>
            </span>
          ) : (
            <span
              key={`lg-${g.action_type}`}
              title="Уже объявленное намерение нельзя изменить или снять"
              className={`${CHIP_BASE} pr-2.5 cursor-default ${gateStyle(g.action_type).activeCls}`}
            >
              <span aria-hidden="true">🔒</span>
              {gateStyle(g.action_type).icon} {gateLabel(g.action_type)}
              {g.count > 1 ? ` ×${g.count}` : ''}
            </span>
          ),
        )}

        {lockedSkillMarks.map((m) => (
          <span
            key={`ls-${m.skill_id}`}
            title="Навык применён при публикации — изменить нельзя"
            className={`${CHIP_BASE} pr-2.5 chip-outline chip-outline-active cursor-default`}
          >
            <span aria-hidden="true">🔒</span>✨ {m.name}
            {m.target_name ? ` → ${m.target_name}` : ''}
          </span>
        ))}

        {questChoice && (
          <span
            className={`${CHIP_BASE} pr-0.5 ${
              questChoiceBlocker
                ? 'border-site-red/60 bg-site-red/10 text-site-red'
                : 'chip-outline chip-outline-active'
            }`}
          >
            ⚖ Решение: {questChoice.npcName}
            {onRemoveQuestChoice && removeBtn(`решение — ${questChoice.npcName}`, onRemoveQuestChoice)}
          </span>
        )}
        {selectedQuests.map((o) => (
          <span key={`q-${o.objective_id}`} className={`${CHIP_BASE} pr-0.5 chip-outline chip-outline-active`}>
            📜 {o.quest_title}
            {onToggleQuest && removeBtn(o.quest_title, () => onToggleQuest(o))}
          </span>
        ))}
        {selectedDeliveries.map((d) => (
          <span
            key={`d-${d.progress_id}`}
            className={`${CHIP_BASE} pr-0.5 ${
              deliveryProblem(d, true)
                ? 'border-site-red/60 bg-site-red/10 text-site-red'
                : 'chip-outline chip-outline-active'
            }`}
          >
            <span className="min-w-0 break-words">🎁 Передать: {deliveryName(d)}</span>
            {onToggleDelivery && removeBtn(`передача — ${deliveryName(d)}`, () => onToggleDelivery(d))}
          </span>
        ))}
        {selectedSkillChips.map(({ use, opt }) => {
          const label = skillChipLabel(opt, use.target_character_id, skillTargets);
          return (
            <span key={`s-${use.skill_id}`} className={`${CHIP_BASE} pr-0.5 chip-outline chip-outline-active`}>
              ✨ {label}
              {onToggleSkill && removeBtn(label, () => onToggleSkill(opt))}
            </span>
          );
        })}
        {selectedLetter && (
          <span className={`${CHIP_BASE} pr-0.5 chip-outline chip-outline-active`}>
            ✉ Вскрыть письмо — {selectedLetter.seal_name}
            {onSelectLetter && removeBtn(`письмо от ${selectedLetter.seal_name}`, () => onSelectLetter(null))}
          </span>
        )}
        {selectedGateChips.map(({ at, id }) => {
          const name = targetName(at, id);
          const purpose = at === NPC_DIALOGUE_GATE ? purposeLabel(id) : null;
          return (
            <span key={`g-${at}-${id}`} className={`${CHIP_BASE} pr-0.5 ${gateStyle(at).activeCls}`}>
              {gateStyle(at).icon} {name}
              {purpose && <span className="opacity-75">· {purpose}</span>}
              {removeBtn(`${gateLabel(at)} — ${name}`, () => onToggleGate(at, id))}
            </span>
          );
        })}

        <span className="text-white/45">· минимум {requiredSymbols} симв.</span>

        {canPick && (
          <button
            type="button"
            onClick={() => {
              if (!open) onPanelOpen?.();
              setOpen(!open);
            }}
            aria-expanded={open}
            disabled={disabled}
            className="chip-outline rounded-full px-3.5 min-h-[32px] text-xs font-medium ml-auto disabled:opacity-40 disabled:cursor-not-allowed"
          >
            {open ? 'Свернуть' : '+ Добавить действие'}
          </button>
        )}
      </div>

      {/* FEAT-257: the exact words — on the author's own screen only. */}
      {questChoice && (
        <div
          className={`flex flex-col gap-1 pl-3 border-l-2 text-xs min-w-0 ${
            questChoiceBlocker ? 'border-site-red/60' : 'border-gold/50'
          }`}
        >
          <span className="text-white/85 break-words">«{questChoice.text}»</span>
          <span className="text-[11px] text-white/45 break-words">
            Задание «{questChoice.questTitle}» · {QUEST_CHOICE_SYMBOL_COST} симв. Этот текст видите только вы; решение
            вступит в силу вместе с постом.
          </span>
          {questChoiceBlocker && (
            <span role="alert" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-site-red break-words">
              <span className="min-w-0 break-words">{questChoiceBlocker}</span>
              {onRecheckQuestChoice && (
                <button
                  type="button"
                  onClick={onRecheckQuestChoice}
                  disabled={disabled || questChoiceChecking}
                  className="min-h-[32px] text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2 disabled:opacity-50"
                >
                  {questChoiceChecking ? 'Проверяем…' : 'Проверить снова'}
                </button>
              )}
            </span>
          )}
        </div>
      )}

      {deliveryProblems.map((p) => (
        <span key={p.id} role="alert" className="text-xs text-site-red break-words">
          {p.text}
        </span>
      ))}

      {questOptionsError && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-site-red break-words">
          <span>Не удалось загрузить задания: {questOptionsError}</span>
          {onRetryQuestOptions && (
            <button
              type="button"
              onClick={onRetryQuestOptions}
              className="text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
            >
              Повторить
            </button>
          )}
        </div>
      )}

      {skillOptionsError && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-site-red break-words">
          <span>Не удалось загрузить навыки: {skillOptionsError}</span>
          {onRetrySkillOptions && (
            <button
              type="button"
              onClick={onRetrySkillOptions}
              className="text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
            >
              Повторить
            </button>
          )}
        </div>
      )}

      {skillSumHint && <span className="text-xs text-site-red break-words">{skillSumHint}</span>}

      {footerNote}

      {open && canPick && (
        <div className="flex flex-col gap-3 pt-2.5 border-t border-white/[0.06] min-w-0">
          {panelNote}

          {/* «Задания» first — a post advances only the chips selected here. */}
          {questMode && quests.length > 0 && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-[11.5px] font-medium text-white/70 break-words">
                Задания{' '}
                <span className="text-white/40 font-normal">
                  — {questSectionNote ?? 'пост засчитается только в отмеченные, их минимумы складываются'}
                </span>
              </span>
              <div className="flex flex-wrap gap-2">
                {quests.map((opt) => {
                  const on = selectedQuestIds.includes(opt.objective_id);
                  const blocker = on
                    ? null
                    : questBlocker
                      ? questBlocker(opt)
                      : questIntentBlocker(opt, gateOptions);
                  const unmet = on && !questBlocker ? questIntentUnmet(opt, selectedGates) : null;
                  const hint = blocker ?? questIntentHint(opt) ?? questCounterHint(opt);
                  const progress = questChipProgress(opt);
                  return (
                    <button
                      key={opt.objective_id}
                      type="button"
                      onClick={() => onToggleQuest?.(opt)}
                      disabled={disabled || blocker !== null}
                      title={opt.description ?? undefined}
                      aria-pressed={on}
                      className={`chip-outline rounded-card px-3 py-1.5 min-h-[32px] max-w-full text-left flex flex-col gap-0.5 disabled:opacity-40 disabled:cursor-not-allowed ${
                        on ? 'chip-outline-active' : ''
                      }`}
                    >
                      <span className="text-[11.5px] font-medium break-words">
                        {on ? '✓ ' : ''}📜 {opt.quest_title} — {opt.min_chars} симв.
                        {progress && <span className="opacity-70"> · {progress}</span>}
                        {opt.party && <span className="opacity-70"> · отряд</span>}
                      </span>
                      {hint && (
                        <span
                          className={`text-[10.5px] break-words ${blocker || unmet ? 'text-site-red' : 'opacity-60'}`}
                        >
                          {hint}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* FEAT-259: «Передать жителю» — the item leaves the bag right after the post is saved. */}
          {hasDeliverySection && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-[11.5px] font-medium text-white/70 break-words">
                Передать жителю{' '}
                <span className="text-white/40 font-normal">
                  — вместе с постом; «Диалог с НПС» ({gateCost(NPC_DIALOGUE_GATE)} симв.) отметится сам, сверх него ничего не нужно
                </span>
              </span>
              <div className="flex flex-col gap-2 min-w-0">
                {deliveries.map((d) => {
                  const on = selectedDeliveryIds.includes(d.progress_id);
                  const problem = deliveryProblem(d, on);
                  return (
                    <div key={d.progress_id} className="flex flex-col items-start gap-1 min-w-0">
                      <button
                        type="button"
                        onClick={() => onToggleDelivery?.(d)}
                        disabled={disabled || (!on && problem !== null)}
                        aria-pressed={on}
                        aria-describedby={`post-delivery-${d.progress_id}`}
                        className={`chip-outline rounded-card px-3 py-1.5 min-h-[44px] max-w-full text-left flex items-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed ${
                          on ? 'chip-outline-active' : ''
                        }`}
                      >
                        {d.item_image ? (
                          <img src={d.item_image} alt="" className="w-7 h-7 rounded-full object-cover shrink-0" />
                        ) : (
                          <span aria-hidden="true" className="w-7 h-7 shrink-0 inline-flex items-center justify-center">
                            🎁
                          </span>
                        )}
                        <span className="min-w-0 text-[11.5px] font-medium break-words">
                          {on ? '✓ ' : ''}Передать: {deliveryName(d)}
                        </span>
                      </button>
                      <span
                        id={`post-delivery-${d.progress_id}`}
                        className="flex flex-col gap-0.5 max-w-full pl-1 text-[11px] break-words"
                      >
                        <span className="text-white/50">
                          Задание «{d.quest_title}» · {deliveryBagText(d)}
                        </span>
                        {problem && <span className="text-site-red">{problem}</span>}
                      </span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* FEAT-238: «Навыки» — RP marks; a target only for heal / restore effects. */}
          {hasSkillSection && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-[11.5px] font-medium text-white/70 break-words">
                Навыки{' '}
                <span className="text-white/40 font-normal">
                  — {SKILL_GATE_COST} симв. за навык; мана и энергия тратятся при публикации
                </span>
              </span>
              <div className="flex flex-wrap gap-2 min-w-0">
                {skills.map((opt) => {
                  const use = selectedSkills.find((u) => u.skill_id === opt.skill_id);
                  const on = use !== undefined;
                  const full = !on && selectedSkills.length >= POST_SKILLS_MAX;
                  const blocked = !on && (opt.unavailable_reason !== null || full);
                  const hint = !on && full ? `не больше ${POST_SKILLS_MAX} навыков в посте` : opt.unavailable_reason;
                  const effect = skillEffectHint(opt);
                  const targets = targetsForSkill(opt, skillTargets);
                  const selectId = `post-skill-target-${opt.skill_id}`;
                  return (
                    <div key={opt.skill_id} className="flex flex-col gap-1.5 w-full sm:w-auto sm:max-w-[320px] min-w-0">
                      <button
                        type="button"
                        onClick={() => onToggleSkill?.(opt)}
                        disabled={disabled || blocked}
                        aria-pressed={on}
                        title={opt.perk_names.length > 0 ? `Перки: ${opt.perk_names.join(', ')}` : undefined}
                        className={`chip-outline rounded-card px-3 py-1.5 min-h-[32px] w-full text-left flex items-start gap-2 disabled:opacity-40 disabled:cursor-not-allowed ${
                          on ? 'chip-outline-active' : ''
                        }`}
                      >
                        {opt.skill_image ? (
                          <img
                            src={opt.skill_image}
                            alt=""
                            className="w-6 h-6 rounded-[6px] object-cover shrink-0 mt-0.5"
                          />
                        ) : (
                          <span aria-hidden="true" className="w-6 h-6 shrink-0 inline-flex items-center justify-center">
                            ✨
                          </span>
                        )}
                        <span className="flex flex-col gap-0.5 min-w-0">
                          <span className="text-[11.5px] font-medium break-words">
                            {on ? '✓ ' : ''}
                            {opt.name} · ур. {opt.level} — {SKILL_GATE_COST} симв.
                          </span>
                          <span className="text-[10.5px] opacity-60 break-words">
                            {skillCostText(opt)}
                            {opt.cooldown > 0 ? ` · перезарядка ${opt.cooldown}` : ''}
                          </span>
                          {hint && <span className="text-[10.5px] text-site-red break-words">{hint}</span>}
                          {!hint && effect && <span className="text-[10.5px] opacity-60 break-words">{effect}</span>}
                        </span>
                      </button>
                      {on && targets.length > 0 && onSetSkillTarget && (
                        <select
                          id={selectId}
                          aria-label={`Цель навыка «${opt.name}»`}
                          value={use?.target_character_id ?? ''}
                          disabled={disabled}
                          onChange={(e) =>
                            onSetSkillTarget(opt.skill_id, e.target.value ? Number(e.target.value) : null)
                          }
                          className="w-full bg-black/60 border border-white/20 text-white text-xs rounded-[10px] px-3 min-h-[32px] focus:border-gold focus:outline-none transition-colors duration-200 ease-site disabled:opacity-40"
                        >
                          <option value="">Без цели — только отыгрыш</option>
                          {targets.map((t) => (
                            <option key={t.character_id} value={t.character_id} disabled={t.disabled_reason !== null}>
                              {t.is_self ? 'На себя' : t.name}
                              {t.disabled_reason ? ` — ${t.disabled_reason}` : ''}
                            </option>
                          ))}
                        </select>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* FEAT-249 stage 3: «Письма» — open one sealed letter in this post (its text stays private). */}
          {hasLetterSection && (
            <div className="flex flex-col gap-2 min-w-0">
              <span className="text-[11.5px] font-medium text-white/70 break-words">
                Письма{' '}
                <span className="text-white/40 font-normal">
                  — {LETTER_OPEN_SYMBOL_COST} симв.; одно письмо за пост, текст увидите только вы
                </span>
              </span>
              <div className="flex flex-wrap gap-2 min-w-0">
                {sealedLetters.map((l) => {
                  const on = l.quest_id === selectedLetterId;
                  return (
                    <button
                      key={l.quest_id}
                      type="button"
                      aria-pressed={on}
                      onClick={() => onSelectLetter?.(on ? null : l.quest_id)}
                      disabled={disabled}
                      className={`chip-outline rounded-card px-3 py-1.5 min-h-[32px] max-w-full text-left text-[11.5px] font-medium break-words disabled:opacity-40 disabled:cursor-not-allowed ${
                        on ? 'chip-outline-active' : ''
                      }`}
                    >
                      {on ? '✓ ' : ''}✉ Вскрыть письмо — печать «{l.seal_name}» — {LETTER_OPEN_SYMBOL_COST} симв.
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          {/* One collapsed accordion row per gate type; targets inside. */}
          {types.length > 0 && (
            <div className="flex flex-col gap-1.5 min-w-0">
              {((questMode && quests.length > 0) || hasDeliverySection || hasSkillSection || hasLetterSection) && (
                <span className="text-[11.5px] font-medium text-white/70">
                  Действия{' '}
                  <span className="text-white/40 font-normal">— по желанию, увеличивают минимум символов</span>
                </span>
              )}
              {types.map((at) => {
                const opts = gateOptions[at] ?? [];
                const sel = selectedGates[at] ?? [];
                const expanded = openTypes.includes(at);
                const blockedHint = disabledTypes[at];
                const query = (search[at] ?? '').trim().toLowerCase();
                const shown = query ? opts.filter((o) => o.name.toLowerCase().includes(query)) : opts;
                const bodyId = `post-actions-${at}`;
                return (
                  <div key={at} className="rounded-[10px] bg-white/[0.02] border border-white/[0.05] min-w-0">
                    <button
                      type="button"
                      onClick={() => toggleType(at)}
                      disabled={blockedHint !== undefined}
                      aria-expanded={expanded}
                      aria-controls={bodyId}
                      title={blockedHint}
                      className="w-full min-h-[40px] flex items-center gap-2 px-3 py-2 text-left text-[11.5px] rounded-[10px] hover:bg-white/[0.03] transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed"
                    >
                      <span className="flex-1 min-w-0 flex flex-wrap items-center gap-x-1.5 gap-y-0.5">
                        <span className="text-white/85">
                          {gateStyle(at).icon} {gateLabel(at)}
                        </span>
                        <span className="text-white/35">
                          · {gateCost(at)} {TARGETLESS_GATES.has(at) ? 'симв.' : 'симв./цель'}
                        </span>
                        {sel.length > 0 && <span className="text-gold">· выбрано {sel.length}</span>}
                        {blockedHint && <span className="text-white/45">· {blockedHint}</span>}
                      </span>
                      <ChevronDown
                        size={14}
                        className={`shrink-0 text-white/50 transition-transform duration-200 ${expanded ? 'rotate-180' : ''}`}
                      />
                    </button>

                    {expanded && !blockedHint && (
                      <div id={bodyId} className="flex flex-col gap-2 px-3 pb-3 min-w-0">
                        {opts.length > GATE_SEARCH_THRESHOLD && (
                          <input
                            type="search"
                            value={search[at] ?? ''}
                            onChange={(e) => setSearch((prev) => ({ ...prev, [at]: e.target.value }))}
                            placeholder="Поиск цели…"
                            aria-label={`Поиск: ${gateLabel(at)}`}
                            className="input-underline w-full !text-xs"
                          />
                        )}
                        <div className="flex flex-wrap gap-1.5">
                          {shown.map((o) => {
                            const on = sel.includes(o.id);
                            return (
                              <button
                                key={o.id}
                                type="button"
                                aria-pressed={on}
                                onClick={() => onToggleGate(at, o.id)}
                                disabled={disabled || (Boolean(o.disabledHint) && !on)}
                                title={o.disabledHint}
                                className={`text-[11.5px] px-3 min-h-[32px] max-w-full rounded-full border break-words transition-all duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed ${
                                  on
                                    ? gateStyle(at).activeCls
                                    : 'border-white/[0.16] text-white/60 hover:bg-white/5 hover:text-white/80'
                                }`}
                              >
                                {on ? '✓ ' : ''}
                                {o.name}
                                {o.disabledHint && <span className="ml-1 text-white/45">· {o.disabledHint}</span>}
                              </button>
                            );
                          })}
                          {shown.length === 0 && (
                            <span className="text-white/40 text-[11px]">Ничего не найдено</span>
                          )}
                        </div>
                        {at === NPC_DIALOGUE_GATE && renderNpcPurposes(sel)}
                        {sel.length > 0 && selectedGateNote && (
                          <span className="text-gold/70 text-[10.5px] break-words">{selectedGateNote}</span>
                        )}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}

          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="btn-blue !py-1.5 !px-5 !text-xs min-h-[32px]"
            >
              Готово
            </button>
          </div>
        </div>
      )}
    </div>
  );
};

export default PostActionsPicker;
