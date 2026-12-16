/**
 * FEAT-237: pure helpers for the quest chips of the post composer.
 *
 * Shared by `PostActionsPicker` (rendering: disabled chips, hints) and
 * `PostCreateForm` (auto-select of the required action, the client-side twin of
 * the server's «отметьте в посте действие» 400). No React here.
 */
import type { PostQuestOption } from '../types';
import { GATE_LABEL, GATE_ORDER, TARGETLESS_GATES, type GateOptions } from '../gateConstants';

/** Is the action a quest chip requires available on this location at all? `null` = yes. */
export const questIntentBlocker = (opt: PostQuestOption, gateOptions: GateOptions): string | null => {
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

/** The selected gates lack the action a selected quest chip requires (mirrors the server's 400). */
export const questIntentUnmet = (
  opt: PostQuestOption,
  selectedGates: Record<string, number[]>,
): string | null => {
  const intent = opt.intent;
  if (!intent) return null;
  const sel = selectedGates[intent] ?? [];
  const ok =
    TARGETLESS_GATES.has(intent) || opt.intent_target_id === null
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

/** «нужно действие: Нападение на мобов → Волк». */
export const questIntentHint = (opt: PostQuestOption): string | null => {
  if (!opt.intent) return null;
  const label = GATE_LABEL[opt.intent] ?? opt.intent;
  const target =
    !TARGETLESS_GATES.has(opt.intent) && opt.intent_target_id !== null
      ? ` → ${opt.intent_target_name ?? `#${opt.intent_target_id}`}`
      : '';
  return `нужно действие: ${label}${target}`;
};

/** FEAT-237 stage 1b: counter objectives — a selected chip gives +1 post … */
export const POST_COUNT_QUEST_TYPES: ReadonlySet<string> = new Set(['write_posts', 'write_post_in_location']);
/** … or its share of the characters above the other minimums. */
export const CHAR_COUNT_QUEST_TYPES: ReadonlySet<string> = new Set(['write_chars', 'write_chars_in_location']);

/** Progress of a chip: «Написать постов: 2/5», «Символов: 1200/5000», «1/3» (rp_post), or nothing. */
export const questChipProgress = (opt: PostQuestOption): string | null => {
  if (POST_COUNT_QUEST_TYPES.has(opt.objective_type)) {
    return `Написать постов: ${opt.current_count}/${opt.target_count}`;
  }
  if (CHAR_COUNT_QUEST_TYPES.has(opt.objective_type)) {
    return `Символов: ${opt.current_count}/${opt.target_count}`;
  }
  return opt.target_count > 1 ? `${opt.current_count}/${opt.target_count}` : null;
};

/** What a counter chip credits (the 300 it reserves is already in «— N симв.»). */
export const questCounterHint = (opt: PostQuestOption): string | null => {
  if (POST_COUNT_QUEST_TYPES.has(opt.objective_type)) return 'пост засчитается как +1';
  if (CHAR_COUNT_QUEST_TYPES.has(opt.objective_type)) {
    return 'засчитаются символы сверх минимумов действий и заданий (поровну между такими заданиями)';
  }
  return null;
};
