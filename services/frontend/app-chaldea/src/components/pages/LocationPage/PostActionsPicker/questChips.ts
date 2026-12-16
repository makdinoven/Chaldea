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
