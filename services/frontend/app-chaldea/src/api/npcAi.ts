import axios from 'axios';
import { BASE_URL } from './api';
import type {
  LastPostIdResponse,
  NpcAiMemory,
  NpcAiPinnedFact,
  NpcAiRepliesPage,
  NpcAiRepliesQuery,
  NpcAiReplyEventData,
  NpcAiSettings,
  NpcAiSettingsUpdate,
  NpcCapabilitiesResponse,
  NpcTalkState,
  PostQuestChoiceText,
} from '../types/npcAi';
import type { LocationLastIds } from '../types/locationMovements';

/**
 * FEAT-246 API (locations-service). Auth header comes from axiosSetup.
 *
 * Player: capabilities of an NPC for a character (the purpose select of the
 * composer, the NPC window buttons) and the cheap «last post id» of a location
 * (the feed poll). Admin: settings / spend, replies log, memories.
 */
const LOCATIONS = `${BASE_URL}/locations`;
const ADMIN = `${LOCATIONS}/admin/npc-ai`;

/* ── Player ── */

/** What this NPC offers this character (read-only; `chat` first). */
export const fetchNpcCapabilities = async (
  npcId: number,
  characterId: number,
): Promise<NpcCapabilitiesResponse> =>
  (
    await axios.get<NpcCapabilitiesResponse>(`${LOCATIONS}/npcs/${npcId}/capabilities`, {
      params: { character_id: characterId },
    })
  ).data;

/**
 * Page-lifetime cache per (npc, character), as section 3.4-C asks: the
 * composer and the NPC window ask lazily and share one request. A failed
 * request is dropped from the cache so «Повторить» really asks again.
 */
const capabilitiesCache = new Map<string, Promise<NpcCapabilitiesResponse>>();

export const getNpcCapabilitiesCached = (
  npcId: number,
  characterId: number,
): Promise<NpcCapabilitiesResponse> => {
  const key = `${npcId}:${characterId}`;
  const cached = capabilitiesCache.get(key);
  if (cached) return cached;
  const request = fetchNpcCapabilities(npcId, characterId).catch((err: unknown) => {
    capabilitiesCache.delete(key);
    throw err;
  });
  capabilitiesCache.set(key, request);
  return request;
};

/** Forget cached capabilities (all, or one NPC) — e.g. after the location changed. */
export const clearNpcCapabilitiesCache = (npcId?: number): void => {
  if (npcId === undefined) {
    capabilitiesCache.clear();
    return;
  }
  for (const key of Array.from(capabilitiesCache.keys())) {
    if (key.startsWith(`${npcId}:`)) capabilitiesCache.delete(key);
  }
};

/** FEAT-257: decisions this character may post to the NPC now, and the quest he offers (owner only). */
export const fetchNpcTalkState = async (npcId: number, characterId: number): Promise<NpcTalkState> => {
  const { data } = await axios.get<NpcTalkState>(`${LOCATIONS}/npcs/${npcId}/talk-state`, {
    params: { character_id: characterId },
  });
  return { ...data, choices: Array.isArray(data?.choices) ? data.choices : [] };
};

/** Server limit of `post_ids` in one request. */
export const POST_CHOICES_MAX_IDS = 100;

/** FEAT-257: the exact words of the character's own decisions, by post (owner only). */
export const fetchPostQuestChoices = async (
  characterId: number,
  postIds: number[],
): Promise<PostQuestChoiceText[]> => {
  const { data } = await axios.get<PostQuestChoiceText[]>(`${LOCATIONS}/posts/quest-choices`, {
    params: { character_id: characterId, post_ids: postIds.join(',') },
  });
  return Array.isArray(data) ? data : [];
};

/** Id of the newest post on the location (`null` = no posts) — the feed poll compares it. */
/** FEAT-250: the newest post and the newest movement-feed row of a location (one cheap poll). */
export const fetchLocationLastIds = async (locationId: number | string): Promise<LocationLastIds> => {
  const { data } = await axios.get<LastPostIdResponse>(`${LOCATIONS}/${locationId}/posts/last-id`);
  return {
    lastPostId: typeof data?.last_post_id === 'number' ? data.last_post_id : null,
    lastMovementId: typeof data?.last_movement_id === 'number' ? data.last_movement_id : null,
  };
};

export const fetchLastPostId = async (locationId: number | string): Promise<number | null> =>
  (await fetchLocationLastIds(locationId)).lastPostId;

/* ── WS `npc_ai_reply` → the open location page ── */

export const NPC_AI_REPLY_EVENT = 'chaldea:npc-ai-reply';

/** Called by useWebSocket when an NPC answered one of the player's posts. */
export const announceNpcAiReply = (data: NpcAiReplyEventData): void => {
  window.dispatchEvent(new CustomEvent<NpcAiReplyEventData>(NPC_AI_REPLY_EVENT, { detail: data }));
};

/** Subscribes to NPC AI replies; returns the unsubscribe function. */
export const onNpcAiReply = (handler: (data: NpcAiReplyEventData) => void): (() => void) => {
  const listener = (e: Event) => handler((e as CustomEvent<NpcAiReplyEventData>).detail ?? {});
  window.addEventListener(NPC_AI_REPLY_EVENT, listener);
  return () => window.removeEventListener(NPC_AI_REPLY_EVENT, listener);
};

/* ── Admin ── */

/** `npcs:read` — settings and this month's spend. */
export const fetchNpcAiSettings = async (): Promise<NpcAiSettings> =>
  (await axios.get<NpcAiSettings>(`${ADMIN}/settings`)).data;

/** Admin only (strict) — master switch, monthly limit, model, style rules / reference replies (FEAT-247). */
export const updateNpcAiSettings = async (body: NpcAiSettingsUpdate): Promise<NpcAiSettings> =>
  (await axios.put<NpcAiSettings>(`${ADMIN}/settings`, body)).data;

/** `npcs:read` — the replies log, newest first. */
export const fetchNpcAiReplies = async (query: NpcAiRepliesQuery = {}): Promise<NpcAiRepliesPage> =>
  (await axios.get<NpcAiRepliesPage>(`${ADMIN}/replies`, { params: query })).data;

/** `npcs:read` — the NPC's memory notes, one per character. */
export const fetchNpcAiMemories = async (npcId: number): Promise<NpcAiMemory[]> =>
  (await axios.get<NpcAiMemory[]>(`${ADMIN}/memories`, { params: { npc_id: npcId } })).data;

/** `npcs:update` — rewrite a note (≤ NPC_AI_MEMORY_MAX_CHARS). */
export const updateNpcAiMemory = async (
  npcId: number,
  characterId: number,
  note: string,
): Promise<NpcAiMemory> =>
  (await axios.put<NpcAiMemory>(`${ADMIN}/memories/${npcId}/${characterId}`, { note })).data;

/** `npcs:update` — erase a note (idempotent). */
export const deleteNpcAiMemory = async (npcId: number, characterId: number): Promise<void> => {
  await axios.delete(`${ADMIN}/memories/${npcId}/${characterId}`);
};

/** FEAT-252: pinned memory lines of an NPC (npcs:read) */
export const fetchNpcAiPinned = async (npcId: number): Promise<NpcAiPinnedFact[]> =>
  (await axios.get<NpcAiPinnedFact[]>(`${ADMIN}/pinned`, { params: { npc_id: npcId } })).data;

/** FEAT-252: pin a line about a player character (npcs:update) */
export const addNpcAiPinned = async (npcId: number, characterId: number, fact: string): Promise<NpcAiPinnedFact> =>
  (await axios.post<NpcAiPinnedFact>(`${ADMIN}/pinned`, { npc_id: npcId, character_id: characterId, fact })).data;

/** FEAT-252: unpin a line (npcs:update) */
export const deleteNpcAiPinned = async (factId: number): Promise<void> => {
  await axios.delete(`${ADMIN}/pinned/${factId}`);
};
