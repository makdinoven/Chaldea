// FEAT-257: `talk-state` of the NPCs whose AI replies are on the page — the decisions that wait for the
// character and the quest each NPC offers now. One request per NPC, repeated when `version` grows.
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiErrorMessage } from '../../../api/errors';
import { fetchNpcTalkState } from '../../../api/npcAi';
import type { NpcTalkState } from '../../../types/npcAi';

export interface NpcTalkEntry {
  /** The last answer; kept while it is being refreshed. */
  state: NpcTalkState | null;
  loading: boolean;
  error: string | null;
}

/** Quest pushes come in bursts — one re-read per burst. */
const REFRESH_DEBOUNCE_MS = 400;

const useNpcTalkStates = (
  npcIds: number[],
  characterId: number | null,
  version: number,
): { states: Record<number, NpcTalkEntry>; retry: (npcId: number) => void } => {
  const [states, setStates] = useState<Record<number, NpcTalkEntry>>({});
  /** Only the newest request of an NPC may write its answer. */
  const requestRef = useRef<Record<number, number>>({});
  const loadedRef = useRef<Set<number>>(new Set());

  const load = useCallback(
    (npcId: number) => {
      if (characterId === null) return;
      loadedRef.current.add(npcId);
      const request = (requestRef.current[npcId] ?? 0) + 1;
      requestRef.current[npcId] = request;
      const isStale = () => requestRef.current[npcId] !== request;
      setStates((prev) => ({ ...prev, [npcId]: { state: prev[npcId]?.state ?? null, loading: true, error: null } }));
      fetchNpcTalkState(npcId, characterId)
        .then((state) => {
          if (!isStale()) setStates((prev) => ({ ...prev, [npcId]: { state, loading: false, error: null } }));
        })
        .catch((err: unknown) => {
          if (isStale()) return;
          const error = apiErrorMessage(err, 'ошибка сервера');
          setStates((prev) => ({ ...prev, [npcId]: { state: null, loading: false, error } }));
        });
    },
    [characterId],
  );

  // another character: answers on their way belong to the previous one
  useEffect(() => {
    Object.keys(requestRef.current).forEach((id) => {
      requestRef.current[Number(id)] += 1;
    });
    loadedRef.current = new Set();
    setStates({});
  }, [characterId]);

  const key = npcIds.join(',');
  const idsRef = useRef<number[]>(npcIds);
  idsRef.current = npcIds;
  useEffect(() => {
    idsRef.current.filter((id) => !loadedRef.current.has(id)).forEach(load);
  }, [key, load]);

  const seenVersionRef = useRef(version);
  useEffect(() => {
    if (seenVersionRef.current === version) return;
    const timer = window.setTimeout(() => {
      seenVersionRef.current = version;
      idsRef.current.forEach(load);
    }, REFRESH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [version, load]);

  return { states, retry: load };
};

export default useNpcTalkStates;
