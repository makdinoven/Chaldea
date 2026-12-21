// FEAT-257: the decision waiting in the composer («Решение: <имя>») — one at a time.
// Picked in the dialogue window or under an AI reply, applied by the server together with the post.
import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import { fetchNpcTalkState } from '../../../api/npcAi';
import type { PendingQuestChoice } from '../../../types/npcAi';

const CHOICE_GONE_TEXT = 'Вариант больше недоступен — уберите фишку или выберите заново';

const sameChoice = (a: PendingQuestChoice, b: PendingQuestChoice): boolean =>
  a.npcId === b.npcId && a.optionKey === b.optionKey;

export interface PendingQuestChoiceState {
  choice: PendingQuestChoice | null;
  /** Why the server would refuse the decision (from the last check); null = nothing known against it. */
  problem: string | null;
  checking: boolean;
  /** Put a decision into the composer; it replaces the previous one. */
  pick: (next: PendingQuestChoice) => void;
  remove: () => void;
  /** The post with this decision is published — a newer pick is kept. */
  settle: (published: PendingQuestChoice) => void;
  /** Ask the server whether the decision is still offered (after a refused post, «Проверить снова»). */
  recheck: () => Promise<void>;
}

const usePendingQuestChoice = (
  characterId: number | null,
  locationId: string | undefined,
): PendingQuestChoiceState => {
  const [choice, setChoice] = useState<PendingQuestChoice | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const choiceRef = useRef<PendingQuestChoice | null>(choice);
  choiceRef.current = choice;

  const pick = useCallback((next: PendingQuestChoice) => {
    const prev = choiceRef.current;
    if (prev && !sameChoice(prev, next)) {
      toast(`Решение заменено: в одном посте может быть только одно (${next.npcName})`, { icon: '⚖️' });
    }
    setChoice(next);
    setProblem(null);
  }, []);

  const remove = useCallback(() => {
    setChoice(null);
    setProblem(null);
  }, []);

  const settle = useCallback(
    (published: PendingQuestChoice) => {
      if (choiceRef.current && sameChoice(choiceRef.current, published)) remove();
    },
    [remove],
  );

  const recheck = useCallback(async () => {
    const current = choiceRef.current;
    if (!current || characterId === null) return;
    setChecking(true);
    try {
      const state = await fetchNpcTalkState(current.npcId, characterId);
      if (!choiceRef.current || !sameChoice(choiceRef.current, current)) return;
      const offered = state.choices.some((c) => c.option_key === current.optionKey);
      setProblem(offered ? null : state.choices_blocked_reason ?? CHOICE_GONE_TEXT);
    } catch (err) {
      toast.error(`Не удалось проверить решение: ${apiErrorMessage(err, 'ошибка сервера')}`);
    } finally {
      setChecking(false);
    }
  }, [characterId]);

  // A decision belongs to one character standing next to one NPC: elsewhere it is taken off, out loud.
  const scope = `${characterId}:${locationId}`;
  const scopeRef = useRef(scope);
  useEffect(() => {
    if (scopeRef.current === scope) return;
    scopeRef.current = scope;
    if (!choiceRef.current) return;
    toast(`Решение (${choiceRef.current.npcName}) снято: оно принимается только рядом с жителем`, { icon: '⚖️' });
    remove();
  }, [scope, remove]);

  return { choice, problem, checking, pick, remove, settle, recheck };
};

export default usePendingQuestChoice;
