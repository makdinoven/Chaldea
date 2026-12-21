/**
 * FEAT-259: pure helpers for the «Передать» chips of the post composer (texts of the toasts included).
 * The server repeats every check; these only explain the refusal before the post is sent.
 */
import type { HandOverResult, PostDeliveryOption } from '../types';

/** The server's `max_items` of `deliver_progress_ids`. */
export const POST_DELIVERIES_MAX = 5;

/** «Письмо ×3 — Марта». */
export const deliveryName = (d: PostDeliveryOption): string => `${d.item_name} ×${d.required} — ${d.npc_name}`;

/** «в сумке 1 из 3»; an interrupted hand-over is finished without counting the bag again. */
export const deliveryBagText = (d: PostDeliveryOption): string =>
  d.resume ? 'передача уже начата — осталось её завершить' : `в сумке ${d.held} из ${d.required}`;

/**
 * Why this hand-over cannot go with the post (`null` = it can): the server's reason, the same quest's
 * decision in the post, too many chips, the bag shared with the other selected chips.
 */
export const deliveryBlocker = (
  d: PostDeliveryOption,
  selected: PostDeliveryOption[],
  choiceQuestId: number | null,
): string | null => {
  if (d.disabled_reason) return d.disabled_reason;
  if (choiceQuestId !== null && d.quest_id === choiceQuestId) {
    return 'В этом посте вы принимаете решение по этому же заданию. Уберите решение или передайте предмет в разговоре с жителем';
  }
  const others = selected.filter((o) => o.progress_id !== d.progress_id);
  if (others.length >= POST_DELIVERIES_MAX) return `Не больше ${POST_DELIVERIES_MAX} передач в одном посте`;
  if (d.resume) return null;
  const sameItem = others.filter((o) => o.item_id === d.item_id && !o.resume);
  const reserved = sameItem.reduce((sum, o) => sum + o.required, 0);
  if (reserved === 0 || d.held - reserved >= d.required) return null;
  return sameItem.length === 1
    ? 'Предметов хватит только на одну передачу'
    : 'Предметов не хватит на все выбранные передачи';
};

/** The post no longer addresses the recipient (his «Диалог с НПС» target was taken off). */
export const deliveryUnmet = (
  d: PostDeliveryOption,
  selectedGates: Record<string, number[]>,
): string | null =>
  (selectedGates.npc_dialogue ?? []).includes(d.npc_id)
    ? null
    : `Чтобы передать «${d.item_name}», отметьте «Диалог с НПС» — ${d.npc_name}`;

const handedName = (h: HandOverResult): string =>
  `«${h.item_name}» ×${h.quantity}${h.npc_name ? ` — ${h.npc_name}` : ''}`;

const sentence = (text: string): string => (/[.!?…]$/.test(text) ? text : `${text}.`);

export interface HandOverToasts {
  received: string | null;
  already: string | null;
  failed: string | null;
}

/** One toast text per outcome of the hand-overs of a published post. */
export const handOverToasts = (results: HandOverResult[]): HandOverToasts => {
  const by = (status: HandOverResult['status']) => results.filter((h) => h.status === status);
  const received = by('received');
  const already = by('already');
  const failed = by('failed');
  const reasons = Array.from(new Set(failed.map((h) => h.message).filter(Boolean))).map(sentence).join(' ');
  return {
    received: received.length > 0 ? `Передано: ${received.map(handedName).join('; ')}` : null,
    already:
      already.length > 0 ? already.map((h) => `${handedName(h)}: ${sentence(h.message)}`).join(' ') : null,
    failed:
      failed.length > 0
        ? [
            `Пост опубликован, но передача не удалась: ${failed.map(handedName).join('; ')}.`,
            reasons,
            // the server's text may already send the player there
            /разговор/i.test(reasons) ? '' : 'Попробуйте ещё раз: кнопкой «Передать» в разговоре с жителем или новым постом.',
          ]
            .filter(Boolean)
            .join(' ')
        : null,
  };
};
