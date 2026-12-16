import { useEffect, useMemo, useState } from 'react';
import WysiwygEditor from '../../CommonComponents/WysiwygEditor/WysiwygEditor';
import ConfirmDialog from './ConfirmDialog';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import { Post } from './types';
import type { PostQuestOption } from './types';
import { serverDateMs } from '../../../utils/serverDate';
import PostActionsPicker, { type LockedGate } from './PostActionsPicker/PostActionsPicker';
import { CHAR_COUNT_QUEST_TYPES } from './PostActionsPicker/questChips';
import {
  GATE_ORDER,
  GATE_LABEL,
  MIN_POST_LENGTH,
  SKILL_GATE_COST,
  stripHtmlTags,
  requiredSymbolsForPost,
  TARGETLESS_GATES,
  toWireGate,
  type GateOptions,
  type PostGate,
} from './gateConstants';

export interface PostEditModalProps {
  /** The post being edited — supplies the initial text and its locked gates. */
  post: Post;
  /**
   * Targets available on this location, keyed by `action_type` — the menu for
   * **new** intents only. Existing gates are never edited through it.
   */
  gateOptions?: GateOptions;
  /**
   * Whether this player may file a gate request at all: the server demands the
   * post's character still be standing in the post's location
   * (403 «Чтобы добавить намерение, нужно находиться в этой локации»). When
   * `false` the picker is replaced by that explanation instead of offering a
   * choice that is guaranteed to fail.
   */
  canAddGates?: boolean;
  /**
   * Persists the new text and any newly requested gates. **Must reject with an
   * `Error` whose `message` is a ready-to-show Russian string** — that message
   * is rendered inline and the editor keeps the player's text. Resolving means
   * the server returned 200.
   */
  onSave: (
    postId: number,
    content: string,
    gates: PostGate[],
    questObjectiveIds?: number[],
  ) => Promise<void>;
  /**
   * FEAT-243: quest chips this post may still add (`post-quest-options?post_id=`) — loaded by the page
   * only for the author's own post. `undefined` = adding chips is not offered at all.
   */
  questOptions?: PostQuestOption[];
  questOptionsError?: string | null;
  onRetryQuestOptions?: () => void;
  /** Closes the modal. Called only on an explicit user action or after a 200. */
  onClose: () => void;
}

/** FEAT-243: a forgotten quest chip can be added this long after PUBLICATION (server: POST_QUEST_CHIP_ADD_WINDOW_HOURS). */
const QUEST_CHIP_ADD_WINDOW_MS = 60 * 60 * 1000;
/** How often the open modal re-checks that window (so the chips lock without a reload). */
const QUEST_WINDOW_TICK_MS = 15 * 1000;

const questWindowOpen = (createdAt: string): boolean => {
  const ts = serverDateMs(createdAt);
  return ts > 0 && Date.now() - ts < QUEST_CHIP_ADD_WINDOW_MS;
};

/**
 * Post editor for FEAT-159 (Phase A text editing + Phase B gate requests).
 *
 * **Deliberately NOT an `editMode` prop on `PostCreateForm`.** That form is
 * wired end-to-end into the FEAT-156 draft system (`usePostDraft`, autosave,
 * the drafts tab). Running an edit session through it would autosave the edited
 * text over the location's *live* draft and destroy whatever the player had
 * been writing — precisely the text-destruction bug FEAT-156 exists to prevent.
 * There is therefore **no draft wiring here at all**, by design.
 *
 * The second invariant is the same one, stated for failures: **no code path
 * that is not a confirmed success may unmount the editor.** Every rejection
 * (400 / 403 / 404 / 409 / 5xx / network) renders the server's Russian `detail`
 * in the inline error area with the text untouched. A feature whose whole
 * purpose is recovering from a mistake must not invent a new way to lose text.
 *
 * Gates come in three kinds here and they are visually different on purpose:
 *
 * - **already declared** (`post.gates`) — locked, ticked, non-interactive. A
 *   declared intent can be neither changed nor removed (section 3.6); the chip
 *   must not read as "disabled, maybe clickable later";
 * - **awaiting moderation** (`post.pending_gates`) — an earlier edit already
 *   filed a request. Also locked, marked «на рассмотрении», and it blocks a
 *   second request (the server answers 409);
 * - **newly ticked** — selectable, and explicitly labelled as taking effect
 *   only after an administrator approves it. The player must understand that
 *   *before* saving, not from a surprise afterwards.
 *
 * All three cost symbols, and the counter charges for all three together —
 * the client mirror of the merged budget the server recomputes in
 * `crud.edit_post`.
 */
const PostEditModal = ({
  post,
  gateOptions = {},
  canAddGates = false,
  onSave,
  onClose,
  questOptions,
  questOptionsError = null,
  onRetryQuestOptions,
}: PostEditModalProps) => {
  const [content, setContent] = useState(post.content);
  const [saving, setSaving] = useState(false);
  /** Russian, user-visible. Never cleared by anything but a new attempt. */
  const [error, setError] = useState<string | null>(null);
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false);
  /** Newly requested intents: action_type → chosen target ids. */
  const [selectedGates, setSelectedGates] = useState<Record<string, number[]>>({});
  /** FEAT-243: quest chips added in this edit (objective ids). */
  const [selectedQuestIds, setSelectedQuestIds] = useState<number[]>([]);
  const [questWindow, setQuestWindow] = useState(() => questWindowOpen(post.created_at));
  useEffect(() => {
    if (!questWindow) return undefined;
    const timer = window.setInterval(() => setQuestWindow(questWindowOpen(post.created_at)), QUEST_WINDOW_TICK_MS);
    return () => window.clearInterval(timer);
  }, [questWindow, post.created_at]);
  const questMode = questOptions !== undefined && questWindow;
  // The window closed while chips were ticked — they can no longer be sent.
  useEffect(() => {
    if (!questMode) setSelectedQuestIds([]);
  }, [questMode]);

  const charCount = useMemo(() => stripHtmlTags(content).length, [content]);

  /** `{action_type: count}` → a sorted, displayable list. */
  const toEntries = (map: Record<string, number> | undefined) =>
    Object.entries(map ?? {})
      .filter(([, count]) => (count ?? 0) > 0)
      .sort(
        (a, b) =>
          (GATE_ORDER as readonly string[]).indexOf(a[0]) -
          (GATE_ORDER as readonly string[]).indexOf(b[0]),
      );

  /** Gates the post already owns — locked, ticked, and still paid for. */
  const lockedEntries = useMemo(() => toEntries(post.gates), [post.gates]);
  /** Gates from an earlier edit that a moderator has not ruled on yet. */
  const pendingEntries = useMemo(() => toEntries(post.pending_gates), [post.pending_gates]);
  const hasPendingRequest = pendingEntries.length > 0;

  const newGates: PostGate[] = useMemo(
    () =>
      Object.entries(selectedGates)
        .filter(([, ids]) => ids.length > 0)
        .map(([action_type, targets]) => toWireGate(action_type, targets)),
    [selectedGates],
  );
  const hasNewGates = newGates.length > 0;

  /**
   * The merged gate set the server will charge for: existing rows of **every**
   * status + the gates inside a pending request + the ones being ticked now
   * (`crud.edit_post`, section 3.6). Counts are summed per `action_type`
   * because that is what the server's `merge_gate_lists` union amounts to here
   * — the wire carries only counts for the first two sources, and a target that
   * appeared in two of them is rejected outright (400 «Гейт на эту цель уже
   * есть в посте») rather than merged.
   *
   * The target ids are irrelevant to the cost, so synthetic ones are used: the
   * real ids of a locked gate are not on the wire, and mixing them with the
   * picked ids could collide and silently under-count.
   */
  const mergedGates: PostGate[] = useMemo(() => {
    const totals: Record<string, number> = {};
    const add = (at: string, n: number) => {
      totals[at] = (totals[at] ?? 0) + n;
    };
    lockedEntries.forEach(([at, count]) => add(at, count));
    pendingEntries.forEach(([at, count]) => add(at, count));
    // FEAT-222: a targetless intent is one gate (targets: [] on the wire)
    newGates.forEach((g) => add(g.action_type, TARGETLESS_GATES.has(g.action_type) ? 1 : g.targets.length));
    return Object.entries(totals).map(([action_type, count]) => ({
      action_type,
      targets: Array.from({ length: count }, (_, i) => i),
    }));
  }, [lockedEntries, pendingEntries, newGates]);

  const hasCharsChip = (post.quest_marks ?? []).some((m) => CHAR_COUNT_QUEST_TYPES.has(m.objective_type ?? ''));
  const recordedQuestIds = useMemo(() => (post.quest_marks ?? []).map((m) => m.objective_id), [post.quest_marks]);
  const newQuests = useMemo(
    () => (questOptions ?? []).filter((o) => selectedQuestIds.includes(o.objective_id)),
    [questOptions, selectedQuestIds],
  );
  const hasNewQuests = newQuests.length > 0;

  /**
   * FEAT-243: the publication budget over the whole post (server: `required_symbols_for_post` in
   * `crud.edit_post`) — every gate, every quest chip (recorded + new) and 300 per skill used.
   * FEAT-244: a gate a chip requires is inside that chip's minimum. The held gates' targets are not on
   * the wire (synthetic ids above), so the chips' units are taken as held — the server validated them.
   */
  const requiredSymbols = requiredSymbolsForPost(
    mergedGates,
    [
      ...(post.quest_marks ?? []).map((m) => m.min_chars ?? 0),
      ...newQuests.map((o) => o.min_chars),
      ...(post.skill_marks ?? []).map(() => SKILL_GATE_COST),
    ],
    [...(post.quest_marks ?? []), ...newQuests],
    false,
  );
  const meetsMinLength = charCount >= requiredSymbols;
  const progressPct = Math.min(100, Math.round((charCount / requiredSymbols) * 100));
  const isDirty = content !== post.content;
  const canSubmit = isDirty || hasNewGates || hasNewQuests;

  /** Which action types still have something to pick on this location. */
  const pickableTypes = useMemo(
    () =>
      GATE_ORDER.filter(
        (at) =>
          (gateOptions[at]?.length ?? 0) > 0 &&
          // FEAT-222: a targetless intent the post already holds cannot be added twice
          !(TARGETLESS_GATES.has(at) && ((post.gates?.[at] ?? 0) > 0 || (post.pending_gates?.[at] ?? 0) > 0)),
      ),
    [gateOptions, post.gates, post.pending_gates],
  );
  const showGatePicker = canAddGates && !hasPendingRequest && pickableTypes.length > 0;

  /** Read-only chips of the picker: owned gates, then a pending request. */
  const lockedGates: LockedGate[] = useMemo(
    () => [
      ...lockedEntries.map(([action_type, count]) => ({ action_type, count })),
      ...pendingEntries.map(([action_type, count]) => ({ action_type, count, pending: true })),
    ],
    [lockedEntries, pendingEntries],
  );

  /**
   * FEAT-243: an added chip counts only with the intents the post already HOLDS (a newly requested gate
   * grants nothing until approved). Targets of held gates are not on the wire — the server checks them.
   */
  const questBlocker = (opt: PostQuestOption): string | null => {
    // The post's characters already went to a «символы» chip — the server refuses a second one (no double count).
    if (CHAR_COUNT_QUEST_TYPES.has(opt.objective_type) && hasCharsChip) {
      return 'Символы этого поста уже засчитаны в задание на символы';
    }
    if (!opt.intent) return null;
    // FEAT-244: the server says whether the post holds the exact unit (target included) — its targets are not on
    // the wire, and the budget below takes an allowed chip's gate as inside the chip's minimum.
    if ((post.gates?.[opt.intent] ?? 0) > 0 && opt.intent_held !== false) return null;
    const target = opt.intent_target_name ? ` с целью «${opt.intent_target_name}»` : '';
    return `Нужно действие «${GATE_LABEL[opt.intent] ?? opt.intent}»${target}, объявленное в этом посте`;
  };

  const toggleQuest = (opt: PostQuestOption) => {
    setSelectedQuestIds((prev) =>
      prev.includes(opt.objective_id)
        ? prev.filter((id) => id !== opt.objective_id)
        : questBlocker(opt)
          ? prev
          : [...prev, opt.objective_id],
    );
  };

  const toggleGateTarget = (actionType: string, id: number) => {
    setSelectedGates((prev) => {
      const cur = prev[actionType] ?? [];
      const next = cur.includes(id) ? cur.filter((t) => t !== id) : [...cur, id];
      return { ...prev, [actionType]: next };
    });
  };

  const handleSave = async () => {
    if (saving) return;
    if (!meetsMinLength) {
      setError(
        `Для всех действий${(post.quest_marks?.length ?? 0) > 0 || hasNewQuests ? ' и заданий' : ''} этого поста нужно минимум ${requiredSymbols} символов (сейчас: ${charCount}).`,
      );
      return;
    }
    setSaving(true);
    setError(null);
    try {
      // FEAT-243: the FULL chip set (recorded + new) — only when something is added; old behaviour otherwise.
      await onSave(
        post.post_id,
        content,
        newGates,
        hasNewQuests ? [...recordedQuestIds, ...selectedQuestIds] : undefined,
      );
      // The ONLY path that closes the editor: a confirmed 200.
      onClose();
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : 'Не удалось сохранить изменения. Текст остался в редакторе — попробуйте ещё раз.',
      );
      setSaving(false);
    }
  };

  const requestClose = () => {
    if (saving) return;
    if (isDirty || hasNewGates || hasNewQuests) {
      setConfirmCancelOpen(true);
      return;
    }
    onClose();
  };

  return (
    <>
      {/* The backdrop is intentionally NOT click-to-close: a stray click must
          not throw away an edit in progress. Closing is «Отмена», the X or
          Escape (all of which ask first when there are changes), or a 200.
          While the cancel confirmation is open it owns Escape. */}
      <ModalShell
        open
        onClose={requestClose}
        title="Редактирование поста"
        size="lg"
        closeOnBackdrop={false}
        dismissible={!saving && !confirmCancelOpen}
        bodyClassName="flex flex-col gap-4"
        footer={
          <>
            <button
              type="button"
              className="btn-line w-full sm:w-auto !text-xs !py-2 !px-5 disabled:opacity-30 disabled:cursor-not-allowed"
              onClick={requestClose}
              disabled={saving}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn-blue w-full sm:w-auto !py-2 !px-5 !text-xs disabled:opacity-40 disabled:cursor-not-allowed"
              onClick={handleSave}
              disabled={saving || !meetsMinLength || !canSubmit}
              title={
                !canSubmit
                  ? 'Текст не изменён'
                  : !meetsMinLength
                    ? `Минимум ${Math.max(MIN_POST_LENGTH, requiredSymbols)} символов`
                    : undefined
              }
            >
              {saving
                ? 'Сохраняем…'
                : hasNewGates
                  ? 'Сохранить и отправить заявку'
                  : 'Сохранить'}
            </button>
          </>
        }
      >
        {/* Section-1 rule made visible: editing buys no XP. */}
        <p className="text-white/55 text-[11px] sm:text-xs leading-relaxed break-words">
          Опыт за пост не пересчитывается — он начислен при публикации. Правка не даёт
          дополнительного опыта, сколько бы текста вы ни добавили.
        </p>

        {/* FEAT-237 (stage 2): the shared compact picker in edit mode. Declared
            gates, pending requests and the quest chips chosen at publication are
            read-only chips; NEW gates can be ticked, and they go to moderation —
            the player is told so before saving. FEAT-243: within an hour of
            publication the author may also tick forgotten quest chips — they
            count at once, on save. */}
        <PostActionsPicker
          gateOptions={gateOptions}
          pickableTypes={showGatePicker ? pickableTypes : []}
          selectedGates={selectedGates}
          onToggleGate={toggleGateTarget}
          lockedGates={lockedGates}
          lockedQuestMarks={post.quest_marks ?? []}
          questOptions={questMode ? questOptions : undefined}
          selectedQuestIds={selectedQuestIds}
          onToggleQuest={questMode ? toggleQuest : undefined}
          questOptionsError={questMode ? questOptionsError : null}
          onRetryQuestOptions={onRetryQuestOptions}
          questBlocker={questBlocker}
          questSectionNote="засчитается сразу при сохранении; выбранные ранее снять нельзя"
          lockedSkillMarks={post.skill_marks ?? []}
          requiredSymbols={requiredSymbols}
          disabled={saving}
          selectedGateNote="Появится после одобрения администратором"
          panelNote={
            showGatePicker && (
            <p className="text-gold/80 text-[11px] leading-relaxed break-words">
              Новое намерение <b>не сработает сразу</b>: оно уходит заявкой в модерацию и
              появится после одобрения администратором. До решения механика остаётся
              недоступной.
            </p>
            )
          }
          footerNote={
            <>
              {/* FEAT-243: the add window, said before the player looks for the chips. */}
              {questOptions !== undefined && (
                <span
                  className={`text-[11px] leading-relaxed break-words ${questWindow ? 'text-gold/80' : 'text-white/45'}`}
                >
                  {questWindow
                    ? 'Добавить задание можно в течение часа после публикации.'
                    : 'Час после публикации прошёл — добавить задание к этому посту уже нельзя.'}
                </span>
              )}
              {(lockedEntries.length > 0 ||
                pendingEntries.length > 0 ||
                (post.quest_marks?.length ?? 0) > 0 ||
                (post.skill_marks?.length ?? 0) > 0) && (
                <span className="text-white/35 text-[11px] break-words">
                  Объявленные намерения, задания и навыки нельзя изменить или снять при редактировании;
                  намерения по-прежнему оплачиваются длиной текста.
                </span>
              )}
              {/* Why nothing can be added — never a silently missing control. */}
              {!showGatePicker && hasPendingRequest && (
                <span className="text-white/45 text-[11px] leading-relaxed break-words">
                  По этому посту уже есть заявка на намерение — она на рассмотрении. Добавить ещё
                  одно можно будет после решения администратора.
                </span>
              )}
              {!showGatePicker && !hasPendingRequest && !canAddGates && (
                <span className="text-white/45 text-[11px] leading-relaxed break-words">
                  Добавить забытое намерение можно, только находясь в локации этого поста.
                </span>
              )}
            </>
          }
        />

        <WysiwygEditor content={post.content} onChange={setContent} enableArchiveLinks />

        {/* Counter + progress — the client mirror of the server's rule. */}
        <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs sm:text-[12.5px]">
          <span className={`font-medium ${meetsMinLength ? 'text-stat-energy' : 'text-site-red'}`}>
            {charCount} / {requiredSymbols} символов
          </span>
          {!meetsMinLength && (
            <span className="text-site-red">
              Ещё {requiredSymbols - charCount} символов до минимума
            </span>
          )}
          <div className="flex-1 min-w-[100px] h-[5px] rounded-full bg-white/10 overflow-hidden">
            <div
              className={`h-full rounded-full transition-all duration-200 ${
                meetsMinLength ? 'bg-stat-energy' : 'bg-site-red/80'
              }`}
              style={{ width: `${progressPct}%` }}
            />
          </div>
        </div>

        {/* Inline error area. Rendering here — not as a toast — is the point:
            the message sits next to the text it is about, and the text stays. */}
        {error && (
          <div
            role="alert"
            className="rounded-card border border-site-red/60 bg-site-red/10 px-3 py-2 text-site-red text-xs break-words"
          >
            {error}
            <span className="block text-white/50 mt-1">
              Текст сохранён в редакторе — скопируйте его, если хотите закрыть окно.
            </span>
          </div>
        )}
      </ModalShell>

      {confirmCancelOpen && (
        <ConfirmDialog
          title="Отменить редактирование?"
          message={
            hasNewGates
              ? 'Внесённые правки не будут сохранены, а заявка на новое намерение не будет отправлена.'
              : 'Внесённые правки не будут сохранены, а исходный текст поста останется прежним.'
          }
          confirmLabel="Отменить правки"
          cancelLabel="Продолжить"
          danger
          onConfirm={() => {
            setConfirmCancelOpen(false);
            onClose();
          }}
          onCancel={() => setConfirmCancelOpen(false)}
        />
      )}
    </>
  );
};

export default PostEditModal;
