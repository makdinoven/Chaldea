import axios from 'axios';
import { BASE_URL } from './api';
import type {
  NpcMarker,
  NpcMarkersResponse,
  QuestLeadReadResponse,
  QuestLeadUnreadResponse,
  QuestLeadUpdateResponse,
  QuestLeadView,
  QuestLeadsResponse,
  QuestLetterSummary,
  QuestLetterView,
  QuestLettersResponse,
} from '../types/questLeads';

/**
 * FEAT-249 quest leads («Зацепки») and NPC markers — locations-service. Auth header comes from axiosSetup.
 * Every route is owner-only (403 for someone else's character).
 */
const LOCATIONS = `${BASE_URL}/locations`;

/** «!» / «?» of the NPCs in the location for this character. 404 «Локация не найдена» */
export const fetchNpcMarkers = async (locationId: number, characterId: number): Promise<NpcMarker[]> => {
  const res = await axios.get<NpcMarkersResponse>(`${LOCATIONS}/${locationId}/npc-markers`, {
    params: { character_id: characterId },
  });
  return Array.isArray(res.data?.markers) ? res.data.markers : [];
};

/** The notebook: region → location → entries, plus the counts of all three views */
export const fetchQuestLeads = async (characterId: number, view: QuestLeadView): Promise<QuestLeadsResponse> =>
  (await axios.get<QuestLeadsResponse>(`${LOCATIONS}/quest-leads`, {
    params: { character_id: characterId, view },
  })).data;

/** Pin / hide / restore a lead. 404 «Зацепка не найдена», 422 «Нечего менять» */
export const updateQuestLead = async (
  questId: number,
  characterId: number,
  change: { pinned?: boolean; hidden?: boolean },
): Promise<QuestLeadUpdateResponse> =>
  (await axios.patch<QuestLeadUpdateResponse>(`${LOCATIONS}/quest-leads/${questId}`, {
    character_id: characterId,
    ...change,
  })).data;

/** The «Зацепки (N)» counter: records changed since the notebook was last read */
export const fetchQuestLeadsUnread = async (characterId: number): Promise<number> => {
  const res = await axios.get<QuestLeadUnreadResponse>(`${LOCATIONS}/quest-leads/unread`, {
    params: { character_id: characterId },
  });
  return typeof res.data?.unread === 'number' ? res.data.unread : 0;
};

/** Everything in the notebook is read (opening the tab / «Отметить всё прочитанным») */
export const markQuestLeadsRead = async (characterId: number): Promise<QuestLeadReadResponse> =>
  (await axios.post<QuestLeadReadResponse>(`${LOCATIONS}/quest-leads/read`, { character_id: characterId })).data;

/** FEAT-249 stage 3: the character's letters (seal, sealed / opened) — the «Вскрыть письмо» picker */
export const fetchQuestLetters = async (characterId: number): Promise<QuestLetterSummary[]> => {
  const res = await axios.get<QuestLettersResponse>(`${LOCATIONS}/quest-letters`, {
    params: { character_id: characterId },
  });
  return Array.isArray(res.data?.letters) ? res.data.letters : [];
};

/** One letter; `text` is null while sealed. 404 «Письмо не найдено» */
export const fetchQuestLetter = async (questId: number, characterId: number): Promise<QuestLetterView> =>
  (await axios.get<QuestLetterView>(`${LOCATIONS}/quest-leads/${questId}/letter`, {
    params: { character_id: characterId },
  })).data;
