// FEAT-257: the exact words of the character's own decisions. The feed carries only «Решение: <имя>»;
// the text comes from an owner-only route and is never requested for somebody else's post.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { apiErrorMessage } from '../../../api/errors';
import { POST_CHOICES_MAX_IDS, fetchPostQuestChoices } from '../../../api/npcAi';
import type { Post } from './types';

export type OwnChoiceText =
  | { status: 'loading' }
  | { status: 'ok'; questTitle: string; text: string }
  | { status: 'error'; error: string };

interface OwnChoiceTexts {
  texts: Record<number, OwnChoiceText>;
  /** Ask again for every text that failed to load. */
  retry: () => void;
}

const useOwnChoiceTexts = (posts: Post[] | undefined, characterId: number | null): OwnChoiceTexts => {
  const [texts, setTexts] = useState<Record<number, OwnChoiceText>>({});
  const requestedRef = useRef<Set<number>>(new Set());
  /** Answers for a previous character are dropped. */
  const generationRef = useRef(0);

  const load = useCallback(
    (ids: number[]) => {
      if (characterId === null) return;
      const generation = generationRef.current;
      for (let i = 0; i < ids.length; i += POST_CHOICES_MAX_IDS) {
        const chunk = ids.slice(i, i + POST_CHOICES_MAX_IDS);
        const fill = (value: OwnChoiceText) => Object.fromEntries(chunk.map((id) => [id, value]));
        chunk.forEach((id) => requestedRef.current.add(id));
        setTexts((prev) => ({ ...prev, ...fill({ status: 'loading' }) }));
        fetchPostQuestChoices(characterId, chunk)
          .then((rows) => {
            if (generationRef.current !== generation) return;
            setTexts((prev) => {
              const next = { ...prev };
              // a post the server knows no text for keeps the public mark only
              chunk.forEach((id) => delete next[id]);
              rows.forEach((r) => {
                next[r.post_id] = { status: 'ok', questTitle: r.quest_title, text: r.text };
              });
              return next;
            });
          })
          .catch((err: unknown) => {
            if (generationRef.current !== generation) return;
            const error = apiErrorMessage(err, 'ошибка сервера');
            setTexts((prev) => ({ ...prev, ...fill({ status: 'error', error }) }));
          });
      }
    },
    [characterId],
  );

  useEffect(() => {
    generationRef.current += 1;
    requestedRef.current = new Set();
    setTexts({});
  }, [characterId]);

  const ownIds = useMemo(
    () =>
      characterId === null
        ? []
        : (posts ?? []).filter((p) => p.choice_mark && p.character_id === characterId).map((p) => p.post_id),
    [posts, characterId],
  );
  useEffect(() => {
    const missing = ownIds.filter((id) => !requestedRef.current.has(id));
    if (missing.length > 0) load(missing);
  }, [ownIds, load]);

  const retry = useCallback(() => {
    const failed = Object.entries(texts)
      .filter(([, t]) => t.status === 'error')
      .map(([id]) => Number(id));
    if (failed.length > 0) load(failed);
  }, [texts, load]);

  return { texts, retry };
};

export default useOwnChoiceTexts;
