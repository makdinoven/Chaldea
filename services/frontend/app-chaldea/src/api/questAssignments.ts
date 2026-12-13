import axios from 'axios';
import { BASE_URL } from './api';
import type { QuestAcceptResponse, QuestOffer, QuestOffersView } from '../types/quests';

/**
 * FEAT-224 personal quests from a GM — locations-service. Auth header comes from axiosSetup. The player sees only
 * the signature «Летописец», never the moderator.
 */
const LOCATIONS = `${BASE_URL}/locations`;

/* ── Player: offers ── */

/** Open GM offers of the character, newest first (private — owner / staff) */
export const fetchQuestOffers = async (characterId: number): Promise<QuestOffer[]> => {
  const res = await axios.get<QuestOffersView>(`${LOCATIONS}/quests/offers`, {
    params: { character_id: characterId },
  });
  return Array.isArray(res.data?.offers) ? res.data.offers : [];
};

/**
 * «Принять» — the normal accept (busy checks, party leader, requirements unless the GM ignored them).
 * 404 «Предложение не найдено», 409 «Задание больше недоступно»; accept errors as usual.
 */
export const acceptQuestOffer = async (assignmentId: number, characterId: number): Promise<QuestAcceptResponse> =>
  (await axios.post<QuestAcceptResponse>(`${LOCATIONS}/quests/offers/${assignmentId}/accept`, {
    character_id: characterId,
  })).data;

/** «Отказаться» / «Убрать» (an unavailable offer). 404 «Предложение не найдено» */
export const declineQuestOffer = async (assignmentId: number, characterId: number): Promise<{ detail: string }> =>
  (await axios.post<{ detail: string }>(`${LOCATIONS}/quests/offers/${assignmentId}/decline`, {
    character_id: characterId,
  })).data;
