import axios from 'axios';
import { BASE_URL } from './api';
import type {
  ItemReadView,
  LocationDiscoveriesView,
  QuestAcceptResponse,
  ReadableItemsView,
  RiddleAnswerResponse,
} from '../types/quests';

/**
 * FEAT-223 quests from items (notes) and places (discoveries) — locations-service. Auth header comes from
 * axiosSetup. Reading / listing are private to the owner (staff too); taking / passing by need the owner.
 */
const LOCATIONS = `${BASE_URL}/locations`;

/* ── Player: notes ── */

/** Ids of the bag items that open an active quest («Прочитать» = this OR the item's `has_read_text`) */
export const fetchReadableItemIds = async (characterId: number): Promise<number[]> => {
  const res = await axios.get<ReadableItemsView>(`${LOCATIONS}/quests/readable-items`, {
    params: { character_id: characterId },
  });
  return Array.isArray(res.data?.item_ids) ? res.data.item_ids : [];
};

/** Read a bag item: its text + the card of the quest it opens. 404 «Предмет не найден в сумке» */
export const readItem = async (itemId: number, characterId: number): Promise<ItemReadView> =>
  (await axios.get<ItemReadView>(`${LOCATIONS}/quests/items/${itemId}/read`, {
    params: { character_id: characterId },
  })).data;

/**
 * Take the quest a note opens (party quest: the leader). The note leaves the bag when the quest says so; a failed
 * accept gives it back on the server.
 */
export const takeItemQuest = async (itemId: number, characterId: number): Promise<QuestAcceptResponse> =>
  (await axios.post<QuestAcceptResponse>(`${LOCATIONS}/quests/items/${itemId}/take`, {
    character_id: characterId,
  })).data;

/* ── Player: riddles (FEAT-225) ── */

/**
 * Answer a riddle objective of an active journal entry (`characterQuestId` = the entry `id`). 404 «Загадка не
 * найдена», 409 «Загадка уже разгадана» / «Попытки закончились», 429 cooldown (or the nginx limit, no JSON).
 */
export const answerRiddle = async (
  characterQuestId: number,
  objectiveId: number,
  characterId: number,
  answer: string,
): Promise<RiddleAnswerResponse> =>
  (await axios.post<RiddleAnswerResponse>(
    `${LOCATIONS}/quests/${characterQuestId}/objectives/${objectiveId}/answer`,
    { character_id: characterId, answer },
  )).data;

/* ── Player: place discoveries ── */

/** «Вы замечаете…» of a location ([] when the character is elsewhere) */
export const fetchLocationDiscoveries = async (
  locationId: number,
  characterId: number,
): Promise<LocationDiscoveriesView> =>
  (await axios.get<LocationDiscoveriesView>(`${LOCATIONS}/${locationId}/discoveries`, {
    params: { character_id: characterId },
  })).data;

/** Take a discovery standing in its location. 404 «Находка не найдена» */
export const takeDiscovery = async (
  locationId: number,
  questId: number,
  characterId: number,
): Promise<QuestAcceptResponse> =>
  (await axios.post<QuestAcceptResponse>(`${LOCATIONS}/${locationId}/discoveries/${questId}/take`, {
    character_id: characterId,
  })).data;

/** «Пройти мимо» — hidden until the next arrival in the location */
export const dismissDiscovery = async (locationId: number, questId: number, characterId: number): Promise<void> => {
  await axios.post(`${LOCATIONS}/${locationId}/discoveries/${questId}/dismiss`, { character_id: characterId });
};
