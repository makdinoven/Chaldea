import { useState, useRef, useEffect, useMemo, useCallback } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import { useParams } from 'react-router-dom';
import { Edit3 } from 'react-feather';
import toast from 'react-hot-toast';
import WysiwygEditor from '../../CommonComponents/WysiwygEditor/WysiwygEditor';
import SpellCheckPanel from '../../CommonComponents/SpellCheckPanel/SpellCheckPanel';
import { useSpellCheck } from '../../../hooks/useSpellCheck';
import { usePostDraft } from '../../../hooks/usePostDraft';
import { htmlToSpellText, replaceWordInHtml } from '../../../api/spellcheck';
import { useAppSelector } from '../../../redux/store';
import { NpcInLocation } from './types';
import type { PostQuestOption } from './types';
import ConfirmDialog from './ConfirmDialog';
import DraftsPanel from './DraftsPanel';
import {
  MIN_POST_LENGTH,
  GATE_COST,
  GATE_LABEL,
  GATE_STYLE,
  GATE_ORDER,
  stripHtmlTags,
  isContentEmpty,
  requiredSymbolsForPost,
  TARGETLESS_GATES,
  TARGETLESS_CHIP_ID,
  toWireGate,
} from './gateConstants';
// FEAT-159 (T5a): the gate cost table, labels, styles and `stripHtmlTags` moved
// to `gateConstants.ts` so `PostEditModal` shares one counter with this form.
// Re-exported here because they were part of this module's public surface.
export type { GateOption, GateOptions, PostGate } from './gateConstants';
import type { GateOptions, PostGate } from './gateConstants';

interface PostCreateFormProps {
  onSubmit: (content: string, gates?: PostGate[], questObjectiveIds?: number[]) => Promise<void>;
  onSubmitAsNpc?: (npcId: number, content: string) => Promise<void>;
  disabled?: boolean;
  isStaff?: boolean;
  npcs?: NpcInLocation[];
  // Available gate targets on this location, keyed by action_type.
  gateOptions?: GateOptions;
  /** Location name for the collapsed placeholder / «пишет из …» line (FEAT-152). */
  locationName?: string;
  /** FEAT-237: rp_post quest objectives this post may claim (one chip each). */
  questOptions?: PostQuestOption[];
  /** FEAT-237: the options failed to load — shown inline in the «Задания» section. */
  questOptionsError?: string | null;
  onRetryQuestOptions?: () => void;
}

/** FEAT-237: is the action a quest chip requires available on this location at all? */
const questIntentBlocker = (opt: PostQuestOption, gateOptions: GateOptions): string | null => {
  const intent = opt.intent;
  if (!intent) return null;
  const label = GATE_LABEL[intent] ?? intent;
  const targets = gateOptions[intent] ?? [];
  if (!(GATE_ORDER as readonly string[]).includes(intent) || targets.length === 0) {
    return `Действие «${label}» сейчас недоступно на этой локации`;
  }
  if (TARGETLESS_GATES.has(intent) || opt.intent_target_id === null) return null;
  return targets.some((t) => t.id === opt.intent_target_id) ? null : 'Цель действия сейчас не на локации';
};

/** FEAT-237: the selected gates lack the action a selected quest chip requires (mirrors the server's 400). */
const questIntentUnmet = (opt: PostQuestOption, selectedGates: Record<string, number[]>): string | null => {
  const intent = opt.intent;
  if (!intent) return null;
  const sel = selectedGates[intent] ?? [];
  const ok = TARGETLESS_GATES.has(intent) || opt.intent_target_id === null
    ? sel.length > 0
    : sel.includes(opt.intent_target_id);
  if (ok) return null;
  const label = GATE_LABEL[intent] ?? intent;
  const target =
    !TARGETLESS_GATES.has(intent) && opt.intent_target_id !== null
      ? ` с целью «${opt.intent_target_name ?? `#${opt.intent_target_id}`}»`
      : '';
  return `Для задания «${opt.quest_title}» отметьте в посте действие «${label}»${target}`;
};

/** FEAT-237: «нужно действие: Нападение на мобов → Волк». */
const questIntentHint = (opt: PostQuestOption): string | null => {
  if (!opt.intent) return null;
  const label = GATE_LABEL[opt.intent] ?? opt.intent;
  const target =
    !TARGETLESS_GATES.has(opt.intent) && opt.intent_target_id !== null
      ? ` → ${opt.intent_target_name ?? `#${opt.intent_target_id}`}`
      : '';
  return `нужно действие: ${label}${target}`;
};


/** «Черновик сохранён · 14:30» — time only, the draft is always recent. */
const formatSavedAt = (epochMs: number): string =>
  new Date(epochMs).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });

/** Tabs of the expanded editor (FEAT-156, section 3.6). */
type EditorTab = 'post' | 'drafts';

const PostCreateForm = ({
  onSubmit,
  onSubmitAsNpc,
  disabled,
  isStaff,
  npcs = [],
  gateOptions = {},
  locationName,
  questOptions = [],
  questOptionsError = null,
  onRetryQuestOptions,
}: PostCreateFormProps) => {
  const [content, setContent] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [isEditorOpen, setIsEditorOpen] = useState(false);
  const [editorKey, setEditorKey] = useState(0);
  const [npcMode, setNpcMode] = useState(false);
  const [selectedNpcId, setSelectedNpcId] = useState<number | null>(null);
  // FEAT-145 v2: multiple intent gates — action_type → chosen target ids.
  const [selectedGates, setSelectedGates] = useState<Record<string, number[]>>({});
  // FEAT-237: quest objectives this post claims (strict — unselected ones do not advance).
  const [selectedQuestIds, setSelectedQuestIds] = useState<number[]>([]);
  // FEAT-156: «Отмена» must not silently destroy a written post.
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  // FEAT-156 (T13): «Пост» / «Черновики» switch and the draft-related dialogs.
  const [activeTab, setActiveTab] = useState<EditorTab>('post');
  /** Text chosen in «Черновики» that is waiting for an overwrite confirmation. */
  const [pendingInsert, setPendingInsert] = useState<string | null>(null);
  /** An insert is freeing the live draft slot — blocks a second, racing insert. */
  const insertBusyRef = useRef(false);
  const formRef = useRef<HTMLDivElement>(null);
  const spellCheck = useSpellCheck();

  const character = useAppSelector((state) => state.user.character);

  // ── FEAT-156: server-backed draft autosave ────────────────────────────────
  // The form is always rendered inside the `location/:locationId` route, so the
  // id is read from the URL rather than added as a prop — LocationPage is owned
  // by another task and needs no change for this.
  const { locationId: locationIdParam } = useParams<{ locationId: string }>();
  const parsedLocationId = Number(locationIdParam);
  const locationId = Number.isFinite(parsedLocationId) && parsedLocationId > 0 ? parsedLocationId : null;
  const characterId = character?.id ?? null;

  // NPC posts are deliberately outside the draft model (section 3.2): the row
  // belongs to an `npc_id`, not to a player character. The hook is still called
  // unconditionally — `enabled: false` disables it without breaking hook order.
  const draftsEnabled = !npcMode && locationId !== null && characterId !== null;
  const {
    initialContent: draftInitialContent,
    loading: draftLoading,
    saveState: draftSaveState,
    lastSavedAt: draftLastSavedAt,
    error: draftError,
    scheduleSave,
    clearDraft,
    archiveDraft,
    forgetLocalDraft,
    markSent,
    retry: retryDraftSave,
  } = usePostDraft(characterId, locationId, !npcMode);

  /** Read inside effects without making them depend on every keystroke. */
  const contentRef = useRef(content);
  contentRef.current = content;

  /** Restore is seeded once per (character, location) pair. */
  const seededPairRef = useRef<string | null>(null);
  /** Section 3.5: exactly one toast per session, no storm on repeated failures. */
  const saveErrorToastedRef = useRef(false);

  /** Single funnel for content changes: state, then the debounced autosave. */
  const handleContentChange = useCallback(
    (html: string) => {
      setContent(html);
      if (!npcMode) scheduleSave(html);
    },
    [npcMode, scheduleSave],
  );

  /** Content replacement that also has to remount TipTap (insert / spellcheck). */
  const replaceContent = useCallback(
    (html: string) => {
      setContent(html);
      setEditorKey((k) => k + 1);
      if (!npcMode) scheduleSave(html);
    },
    [npcMode, scheduleSave],
  );

  // Seed the editor from the restored draft once the load settles. Only when
  // the field is still empty — a draft must never overwrite live typing.
  useEffect(() => {
    if (npcMode || draftLoading || characterId === null || locationId === null) return;
    const pairKey = `${characterId}:${locationId}`;
    if (seededPairRef.current === pairKey) return;
    seededPairRef.current = pairKey;
    if (!draftInitialContent || !isContentEmpty(contentRef.current)) return;
    setContent(draftInitialContent);
    setEditorKey((k) => k + 1);
    // Open the editor so the author can see the text really is back.
    setIsEditorOpen(true);
  }, [npcMode, draftLoading, draftInitialContent, characterId, locationId]);

  useEffect(() => {
    if (draftSaveState !== 'error' || saveErrorToastedRef.current) return;
    saveErrorToastedRef.current = true;
    toast.error(
      'Черновик не сохраняется на сервере. Текст пока хранится в этом браузере — не закрывайте вкладку, не отправив пост.',
    );
  }, [draftSaveState]);

  const charCount = useMemo(() => stripHtmlTags(content).length, [content]);
  const activeGates: PostGate[] = GATE_ORDER
    .filter((t) => (selectedGates[t]?.length ?? 0) > 0)
    .map((t) => toWireGate(t, selectedGates[t]));
  // Only chips still offered count — a refetch may have dropped an objective.
  const selectedQuests = questOptions.filter((o) => selectedQuestIds.includes(o.objective_id));
  const requiredSymbols = requiredSymbolsForPost(
    activeGates,
    selectedQuests.map((o) => o.min_chars),
  );
  const meetsMinLength = charCount >= requiredSymbols;
  const xpPreview = charCount >= MIN_POST_LENGTH ? Math.round(charCount / 100) : 0;
  const progressPct = Math.min(100, Math.round((charCount / requiredSymbols) * 100));

  const toggleGateTarget = (actionType: string, id: number) => {
    setSelectedGates((prev) => {
      const cur = prev[actionType] ?? [];
      const next = cur.includes(id) ? cur.filter((t) => t !== id) : [...cur, id];
      return { ...prev, [actionType]: next };
    });
  };

  // FEAT-237: drop selections whose objective is no longer offered (stage changed, expired, completed).
  useEffect(() => {
    setSelectedQuestIds((prev) => {
      const next = prev.filter((id) => questOptions.some((o) => o.objective_id === id));
      return next.length === prev.length ? prev : next;
    });
  }, [questOptions]);

  /**
   * FEAT-237: toggle a quest chip. Selecting a chip whose objective requires an
   * action auto-selects that action's target when it is unambiguous; deselecting
   * never removes a gate (the author may still want the action itself).
   */
  const toggleQuest = (opt: PostQuestOption) => {
    const on = selectedQuestIds.includes(opt.objective_id);
    if (on) {
      setSelectedQuestIds((prev) => prev.filter((id) => id !== opt.objective_id));
      return;
    }
    if (questIntentBlocker(opt, gateOptions)) return;
    setSelectedQuestIds((prev) => [...prev, opt.objective_id]);
    const intent = opt.intent;
    if (!intent) return;
    const targets = gateOptions[intent] ?? [];
    let autoId: number | null = null;
    if (TARGETLESS_GATES.has(intent)) autoId = TARGETLESS_CHIP_ID;
    else if (opt.intent_target_id !== null) autoId = opt.intent_target_id;
    else if (targets.length === 1) autoId = targets[0].id;
    if (autoId === null) return;
    const id = autoId;
    setSelectedGates((prev) => {
      const cur = prev[intent] ?? [];
      return cur.includes(id) ? prev : { ...prev, [intent]: [...cur, id] };
    });
  };

  useEffect(() => {
    if (!isEditorOpen) return;
    const handleClickOutside = (e: MouseEvent) => {
      if (formRef.current && !formRef.current.contains(e.target as Node)) {
        if (isContentEmpty(content)) {
          setIsEditorOpen(false);
          setNpcMode(false);
          setSelectedNpcId(null);
          setActiveTab('post');
        }
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [isEditorOpen, content]);

  const handleSubmit = async () => {
    if (isContentEmpty(content) || submitting) return;

    if (npcMode) {
      if (!selectedNpcId || !onSubmitAsNpc) return;
      setSubmitting(true);
      try {
        await onSubmitAsNpc(selectedNpcId, content);
        // Reset only after a genuine success — see the catch below.
        setContent('');
        setEditorKey((k) => k + 1);
        setIsEditorOpen(false);
        setNpcMode(false);
        setSelectedNpcId(null);
      } catch {
        // The parent already showed the error toast. Keep the text and keep the
        // editor open so the author can see it is still there and retry.
      } finally {
        setSubmitting(false);
      }
      return;
    }

    const unmetIntent = selectedQuests.map((o) => questIntentUnmet(o, selectedGates)).find(Boolean);
    if (unmetIntent) {
      toast.error(unmetIntent);
      return;
    }

    if (!meetsMinLength) {
      toast.error(
        `Для выбранных действий${selectedQuests.length > 0 ? ' и заданий' : ''} нужно минимум ${requiredSymbols} символов (сейчас: ${charCount})`,
      );
      return;
    }

    setSubmitting(true);
    try {
      await onSubmit(content, activeGates, selectedQuests.map((o) => o.objective_id));
      // Reset only after a genuine success — see the catch below.
      // The server archives the live draft inside `move_and_post`; `markSent`
      // only drops the local mirror and the pending autosave.
      markSent();
      setContent('');
      setEditorKey((k) => k + 1);
      setIsEditorOpen(false);
      setSelectedGates({});
      setSelectedQuestIds([]);
      setActiveTab('post');
    } catch {
      // The parent already showed the error toast. Keep the text and keep the
      // editor open so the author can see it is still there and retry.
    } finally {
      setSubmitting(false);
    }
  };

  const handleSpellCheck = async () => {
    // FEAT-157 (T4): the speller gets the text from the same walker that later
    // resolves the correction back into the HTML — and, crucially, WITHOUT a
    // trim(). Trimming here while `replaceWordInHtml` counted over the untrimmed
    // HTML shifted every offset and duplicated the first corrected word.
    const plainText = htmlToSpellText(content).text;
    if (!plainText.trim()) return;
    // The hook no longer rethrows (the panel keeps the message); `runCheck`
    // hands the message back so the toast can fire too.
    const failure = await spellCheck.runCheck(plainText);
    if (failure) toast.error(failure);
  };

  const handleApplySuggestion = (errorIndex: number, suggestion: string) => {
    const error = spellCheck.errors[errorIndex];
    if (!error) return;
    const updated = replaceWordInHtml(content, error.pos, error.len, suggestion);
    if (updated === content && suggestion !== error.word) {
      // The range could not be resolved — the post is left untouched on purpose
      // rather than corrupted. Surface it instead of failing silently.
      const message =
        'Не удалось применить исправление: текст изменился. Запустите проверку правописания заново.';
      spellCheck.setError(message);
      toast.error(message);
      return;
    }
    replaceContent(updated);
    // Every remaining error after this word moves by the length difference.
    spellCheck.applyFix(errorIndex, suggestion.length);
  };

  const resetForm = () => {
    setConfirmCancelOpen(false);
    setIsEditorOpen(false);
    setContent('');
    setEditorKey((k) => k + 1);
    setNpcMode(false);
    setSelectedNpcId(null);
    setSelectedGates({});
    setSelectedQuestIds([]);
    setActiveTab('post');
    spellCheck.reset();
    // «Очистить поле» retires the text instead of destroying it (3.13): the
    // live slot is freed, so the next post here starts a fresh row, while the
    // text stays retrievable from the «Черновики» tab. `scheduleSave('')` must
    // NOT be used — a trailing debounced empty upsert would hard-delete the row
    // we just retired. `archiveDraft` cancels the timers, drops the local
    // mirror and reports its own failure through `draftError` — it never rejects.
    if (!npcMode) void archiveDraft();
  };

  /**
   * «Очистить черновик» — D5 on the server plus the local mirror and the field.
   * Lives in the «Черновики» tab since T23; the input area keeps exactly one
   * clearing action («Очистить поле»), which is reversible.
   */
  const handleClearDraft = useCallback(async () => {
    setContent('');
    setEditorKey((k) => k + 1);
    spellCheck.reset();
    // `clearDraft` reports its own failure through `error` — it never rejects.
    await clearDraft();
  }, [clearDraft, spellCheck]);

  /**
   * The panel hard-deleted (D6) the row that *is* this location's live draft.
   * The server copy is gone; drop the local mirror and the field too, or the
   * restore-on-mount would hand the deleted text straight back on the next
   * visit — the mirror image of the bug this feature exists to fix.
   */
  const handleCurrentDraftDeleted = useCallback(() => {
    setContent('');
    setEditorKey((k) => k + 1);
    spellCheck.reset();
    forgetLocalDraft();
  }, [forgetLocalDraft, spellCheck]);

  /**
   * Put a text from «Черновики» into the editor.
   *
   * The text already in the field **must survive this**, which is exactly what
   * the confirm dialog promises. It cannot survive by autosave alone: there is
   * at most one live row per (character, location) — `uq_post_drafts_active` —
   * and `upsert_draft` updates it in place, so the inserted text would simply
   * overwrite the current one in the very same row.
   *
   * So the live slot is freed **first** (`archiveDraft`: `active = NULL`, the
   * row stays in the history as «Черновик») and only then is the new text put
   * in. The await matters: `archiveDraft` cancels the pending timers and bumps
   * `saveSeqRef` before its request, and `replaceContent`'s autosave is
   * scheduled only after the slot is confirmed free, so the two cannot race and
   * the following save necessarily starts a *new* row.
   *
   * If the archive fails while there is text worth keeping, the insert is
   * abandoned: overwriting a row we failed to preserve is the loss this whole
   * feature exists to prevent, and `archiveDraft` has already rolled its local
   * state back, so the player is exactly where they were.
   */
  const insertDraftContent = useCallback(
    async (next: string) => {
      if (insertBusyRef.current) return;
      insertBusyRef.current = true;
      try {
        const hasTextToKeep = !isContentEmpty(contentRef.current);
        if (draftsEnabled) {
          const slotFreed = await archiveDraft();
          if (!slotFreed && hasTextToKeep) {
            toast.error(
              'Не удалось убрать текущий текст в черновики — вставка отменена, чтобы его не потерять. Попробуйте ещё раз.',
            );
            return;
          }
        }
        replaceContent(next);
        setActiveTab('post');
      } finally {
        insertBusyRef.current = false;
      }
    },
    [archiveDraft, draftsEnabled, replaceContent],
  );

  /** «Вставить» from the «Черновики» tab. */
  const handleInsertDraft = (draftContent: string) => {
    if (!isContentEmpty(content)) {
      setPendingInsert(draftContent);
      return;
    }
    void insertDraftContent(draftContent);
  };

  const confirmInsertDraft = () => {
    const next = pendingInsert;
    setPendingInsert(null);
    if (next === null) return;
    void insertDraftContent(next);
  };

  // «Очистить поле» empties the field and remounts the editor — ask first when
  // there is something in it, even though the text now survives in «Черновики».
  const handleCancelClick = () => {
    if (isContentEmpty(content)) {
      resetForm();
      return;
    }
    setConfirmCancelOpen(true);
  };

  const selectedNpc = npcs.find((n) => n.id === selectedNpcId);

  const isSubmitDisabled = npcMode
    ? submitting || isContentEmpty(content) || !selectedNpcId
    : submitting || isContentEmpty(content) || !meetsMinLength;

  // Author shown in the expanded header — the NPC in staff NPC-mode,
  // otherwise the player's character.
  const authorName = npcMode && selectedNpc ? selectedNpc.name : character?.name ?? null;
  const authorAvatar = npcMode && selectedNpc ? selectedNpc.avatar : character?.avatar ?? null;

  const renderAvatar = (sizeCls: string) => (
    <div className={`gold-outline relative ${sizeCls} rounded-full overflow-hidden bg-black/40 shrink-0`}>
      {authorAvatar ? (
        <img src={authorAvatar} alt={authorName ?? ''} className="w-full h-full object-cover" />
      ) : (
        <div className="w-full h-full flex items-center justify-center text-white/20">
          <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1}>
            <path strokeLinecap="round" strokeLinejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
          </svg>
        </div>
      )}
    </div>
  );

  // No overflow-hidden on the card — the editor's toolbar dropdowns must be
  // able to extend past the card edge.
  return (
    <div
      ref={formRef}
      className="bg-site-bg backdrop-blur-sm rounded-card border border-gold-dark/20 shadow-card"
    >
      <AnimatePresence mode="wait">
        {!isEditorOpen ? (
          /* Collapsed state — avatar + placeholder + «Написать пост» (mock) */
          <motion.button
            key="toggle-placeholder"
            type="button"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
            onClick={() => !disabled && setIsEditorOpen(true)}
            className={`w-full flex items-center gap-3 sm:gap-3.5 px-4 py-3.5 sm:px-5 sm:py-4 rounded-card text-left transition-colors duration-200 ease-site ${
              disabled
                ? 'opacity-60 cursor-not-allowed'
                : 'hover:bg-white/[0.03] cursor-pointer'
            }`}
          >
            {renderAvatar('w-10 h-10 sm:w-11 sm:h-11')}
            <span className="flex-1 min-w-0 truncate text-white/40 text-sm">
              {character?.name && locationName
                ? `Опишите действия ${character.name} в «${locationName}»…`
                : 'Написать пост…'}
            </span>
            <span className="hidden sm:inline-flex items-center gap-2 btn-blue !py-2 !px-4 !text-xs pointer-events-none shrink-0">
              <Edit3 size={14} />
              Написать пост
            </span>
            <Edit3 size={16} className="sm:hidden text-white/40 shrink-0" />
          </motion.button>
        ) : (
          /* Expanded editor */
          <motion.div
            key="editor-form"
            initial={{ opacity: 0, y: -10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            transition={{ duration: 0.2, ease: 'easeOut' }}
            className="p-4 sm:p-5 flex flex-col gap-4"
          >
            {/* Author header: avatar + name + «пишет из …» */}
            <div className="flex items-center gap-3">
              {renderAvatar('w-10 h-10')}
              <div className="flex flex-col gap-0.5 min-w-0">
                <span className="text-white text-sm font-medium truncate">
                  {authorName ?? 'Ваш персонаж'}
                </span>
                {locationName && (
                  <span className="text-site-blue text-[11px] flex items-center gap-1 truncate">
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-[11px] h-[11px] shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M21 10c0 7-9 13-9 13s-9-6-9-13a9 9 0 0118 0z" />
                      <circle cx="12" cy="10" r="3" />
                    </svg>
                    пишет из «{locationName}»
                  </span>
                )}
              </div>
            </div>

            {/* NPC mode toggle for staff */}
            {isStaff && npcs.length > 0 && (
              <div className="flex flex-col gap-2 p-3 rounded-card bg-white/[0.02] border border-white/[0.06]">
                <label className="flex items-center gap-2 cursor-pointer text-sm text-white/70">
                  <input
                    type="checkbox"
                    checked={npcMode}
                    onChange={(e) => {
                      setNpcMode(e.target.checked);
                      if (!e.target.checked) setSelectedNpcId(null);
                    }}
                    className="accent-gold w-4 h-4"
                  />
                  Написать от НПС
                </label>

                {npcMode && (
                  <select
                    value={selectedNpcId ?? ''}
                    onChange={(e) => setSelectedNpcId(e.target.value ? Number(e.target.value) : null)}
                    className="bg-black/60 border border-white/20 text-white text-sm rounded-[10px] px-3 py-2
                               focus:border-gold focus:outline-none transition-colors"
                  >
                    <option value="">Выберите НПС...</option>
                    {npcs.map((npc) => (
                      <option key={npc.id} value={npc.id}>
                        {npc.name} {npc.npc_role ? `(${npc.npc_role})` : ''} — ур. {npc.level}
                      </option>
                    ))}
                  </select>
                )}
              </div>
            )}

            {/* FEAT-237 (stage 1): «Задания» — a post advances only the rp_post
                objectives whose chips are selected; each adds its minimum. */}
            {!npcMode && (questOptions.length > 0 || questOptionsError) && (
              <div className="flex flex-col gap-2.5 p-3.5 rounded-card bg-white/[0.02] border border-white/[0.06]">
                <span className="text-xs font-medium text-white/70">
                  Задания{' '}
                  <span className="text-white/40 font-normal">
                    — пост засчитается только в отмеченные, их минимумы складываются
                  </span>
                </span>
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
                {questOptions.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {questOptions.map((opt) => {
                      const on = selectedQuestIds.includes(opt.objective_id);
                      const blocker = on ? null : questIntentBlocker(opt, gateOptions);
                      const unmet = on ? questIntentUnmet(opt, selectedGates) : null;
                      const hint = blocker ?? questIntentHint(opt);
                      return (
                        <button
                          key={opt.objective_id}
                          type="button"
                          onClick={() => toggleQuest(opt)}
                          disabled={blocker !== null}
                          title={opt.description ?? undefined}
                          aria-pressed={on}
                          className={`chip-outline rounded-card px-3 py-1.5 min-h-[32px] max-w-full text-left flex flex-col gap-0.5 disabled:opacity-40 disabled:cursor-not-allowed ${
                            on ? 'chip-outline-active' : ''
                          }`}
                        >
                          <span className="text-[11.5px] font-medium break-words">
                            📜 {opt.quest_title} — {opt.min_chars} симв.
                            {opt.target_count > 1 && (
                              <span className="opacity-70"> · {opt.current_count}/{opt.target_count}</span>
                            )}
                            {opt.party && <span className="opacity-70"> · отряд</span>}
                          </span>
                          {hint && (
                            <span className={`text-[10.5px] break-words ${blocker || unmet ? 'text-site-red' : 'opacity-60'}`}>
                              {hint}
                            </span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {/* FEAT-145 v2: declare intent gates — pick targets per action. Each
                selected target adds to the required post length. */}
            {!npcMode && GATE_ORDER.some((t) => (gateOptions[t]?.length ?? 0) > 0) && (
              <div className="flex flex-col gap-2.5 p-3.5 rounded-card bg-white/[0.02] border border-white/[0.06]">
                <span className="text-xs font-medium text-white/70">
                  Заявить действие в посту{' '}
                  <span className="text-white/40 font-normal">— по желанию, увеличивает минимум символов</span>
                </span>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
                  {GATE_ORDER.map((at) => {
                    const opts = gateOptions[at] ?? [];
                    if (opts.length === 0) return null;
                    const sel = selectedGates[at] ?? [];
                    return (
                      <div key={at} className="flex flex-col gap-2 p-2.5 rounded-[10px] bg-white/[0.02] border border-white/[0.05]">
                        <span className="text-[11.5px] text-white/80 flex items-center gap-1.5 flex-wrap">
                          {GATE_STYLE[at].icon} {GATE_LABEL[at]}{' '}
                          <span className="text-white/35">
                            · {GATE_COST[at]} {TARGETLESS_GATES.has(at) ? 'симв.' : 'симв./цель'}
                          </span>
                        </span>
                        <div className="flex flex-wrap gap-1.5">
                          {opts.map((o) => {
                            const on = sel.includes(o.id);
                            return (
                              <button
                                key={o.id}
                                type="button"
                                onClick={() => toggleGateTarget(at, o.id)}
                                className={`text-[11.5px] px-3 py-1 rounded-full border transition-all duration-200 ease-site ${
                                  on
                                    ? GATE_STYLE[at].activeCls
                                    : 'border-white/[0.16] text-white/60 hover:bg-white/5 hover:text-white/80'
                                }`}
                              >
                                {o.name}
                              </button>
                            );
                          })}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {/* FEAT-156: «Пост» / «Черновики» switch (section 3.6) */}
            {!npcMode && characterId !== null && (
              <div className="flex flex-wrap items-center gap-2">
                {(['post', 'drafts'] as const).map((tab) => (
                  <button
                    key={tab}
                    type="button"
                    onClick={() => setActiveTab(tab)}
                    className={`chip-outline rounded-full px-4 py-1.5 text-xs font-medium ${
                      activeTab === tab ? 'chip-outline-active' : ''
                    }`}
                  >
                    {tab === 'post' ? 'Пост' : 'Черновики'}
                  </button>
                ))}
              </div>
            )}

            {/* Draft load / save / clear failure — independent of `saveState`. */}
            {draftError && (
              <div className="rounded-card border border-site-red/60 bg-site-red/10 px-3 py-2 text-site-red text-xs break-words">
                {draftError}
              </div>
            )}

            {/* The «Пост» tab is hidden, never unmounted: remounting TipTap while
                the author browses drafts would throw away its undo history. */}
            <div className={`flex flex-col gap-4 ${activeTab === 'drafts' ? 'hidden' : ''}`}>
            <WysiwygEditor
              key={editorKey}
              content={content}
              onChange={handleContentChange}
              enableArchiveLinks
            />

            {/* Spell-check panel */}
            <SpellCheckPanel
              errors={spellCheck.errors}
              loading={spellCheck.loading}
              checked={spellCheck.checked}
              error={spellCheck.error}
              onApplySuggestion={handleApplySuggestion}
              onDismissError={spellCheck.dismissError}
            />

            {/* Character counter + XP preview + progress bar (only in non-NPC mode) */}
            {!npcMode && (
              <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs sm:text-[12.5px]">
                <span className={`font-medium ${meetsMinLength ? 'text-stat-energy' : 'text-site-red'}`}>
                  {charCount} / {requiredSymbols} символов
                </span>
                <span className="text-white/50">
                  {meetsMinLength
                    ? `≈ ${xpPreview} XP за пост`
                    : `Минимум ${requiredSymbols} символов`}
                </span>
                <div className="flex-1 min-w-[120px] h-[5px] rounded-full bg-white/10 overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all duration-200 ${
                      meetsMinLength ? 'bg-stat-energy' : 'bg-site-red/80'
                    }`}
                    style={{ width: `${progressPct}%` }}
                  />
                </div>

                {/* FEAT-156: autosave status. Purely informational — it never
                    disables the editor or the submit button. */}
                {draftsEnabled && (
                  <span className="flex flex-wrap items-center gap-2 min-w-0 basis-full sm:basis-auto">
                    {draftSaveState === 'saving' && (
                      <span className="text-white/40">Сохраняем черновик…</span>
                    )}
                    {draftSaveState === 'saved' && (
                      <span className="text-white/40">
                        Черновик сохранён
                        {draftLastSavedAt !== null ? ` · ${formatSavedAt(draftLastSavedAt)}` : ''}
                      </span>
                    )}
                    {draftSaveState === 'error' && (
                      <>
                        <span className="text-site-red">Черновик не сохранён</span>
                        <button
                          type="button"
                          onClick={retryDraftSave}
                          className="text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
                        >
                          Повторить
                        </button>
                      </>
                    )}
                  </span>
                )}
              </div>
            )}

            {/* Actions: spell-check left, cancel / submit right (mock) */}
            <div className="flex flex-col sm:flex-row sm:items-center gap-2.5 sm:gap-3">
              {/* Min length hint on mobile when submit is blocked */}
              {!npcMode && !meetsMinLength && charCount > 0 && (
                <span className="text-xs text-site-red sm:hidden">
                  Ещё {requiredSymbols - charCount} символов до минимума
                </span>
              )}
              <button
                type="button"
                className="flex items-center justify-center gap-2 px-4 py-2 rounded-[10px] border border-white/[0.15] text-white/70 text-xs font-medium
                           hover:border-site-blue hover:text-site-blue transition-colors duration-200 ease-site
                           disabled:opacity-30 disabled:cursor-not-allowed"
                onClick={handleSpellCheck}
                disabled={isContentEmpty(content) || spellCheck.loading}
              >
                <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M9 11l3 3L22 4" />
                  <path strokeLinecap="round" strokeLinejoin="round" d="M21 12v7a2 2 0 01-2 2H5a2 2 0 01-2-2V5a2 2 0 012-2h11" />
                </svg>
                {spellCheck.loading ? 'Проверяю...' : 'Проверить правописание'}
              </button>
              <div className="flex flex-wrap justify-end gap-2.5 sm:ml-auto">
                <button
                  type="button"
                  className="px-5 py-2 rounded-[10px] border border-white/[0.15] text-white/70 text-xs font-medium
                             hover:border-site-red hover:text-site-red transition-colors duration-200 ease-site"
                  onClick={handleCancelClick}
                >
                  Очистить поле
                </button>
                <button
                  className="btn-blue !py-2 !px-6 !text-sm inline-flex items-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
                  onClick={handleSubmit}
                  disabled={isSubmitDisabled}
                  title={!npcMode && !meetsMinLength ? `Минимум ${MIN_POST_LENGTH} символов` : undefined}
                >
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <line x1="22" y1="2" x2="11" y2="13" strokeLinecap="round" strokeLinejoin="round" />
                    <polygon points="22 2 15 22 11 13 2 9 22 2" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  {submitting ? 'Отправка...' : npcMode ? 'Опубликовать от НПС' : 'Опубликовать'}
                </button>
              </div>
            </div>
            </div>

            {/* FEAT-156: the «Черновики» tab body */}
            {activeTab === 'drafts' && characterId !== null && (
              <DraftsPanel
                characterId={characterId}
                currentLocationId={locationId}
                onInsert={handleInsertDraft}
                onClose={() => setActiveTab('post')}
                onClearCurrentDraft={draftsEnabled ? handleClearDraft : undefined}
                canClearCurrentDraft={!isContentEmpty(content) || draftLastSavedAt !== null}
                onCurrentDraftDeleted={handleCurrentDraftDeleted}
              />
            )}
          </motion.div>
        )}
      </AnimatePresence>

      {confirmCancelOpen && (
        <ConfirmDialog
          title="Очистить поле?"
          message="Текст останется в черновиках — его можно вернуть из вкладки «Черновики»."
          confirmLabel="Очистить поле"
          cancelLabel="Продолжить писать"
          onConfirm={resetForm}
          onCancel={() => setConfirmCancelOpen(false)}
        />
      )}

      {pendingInsert !== null && (
        <ConfirmDialog
          title="Заменить текст в поле ввода?"
          message="Текущий текст останется в черновиках."
          confirmLabel="Заменить"
          cancelLabel="Отмена"
          onConfirm={confirmInsertDraft}
          onCancel={() => setPendingInsert(null)}
        />
      )}
    </div>
  );
};

export default PostCreateForm;
