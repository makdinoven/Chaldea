import axios from 'axios';
import { BASE_URL } from './api';
import type { EscortStartResponse } from '../types/quests';

/**
 * FEAT-253 «Сопроводить жителя» — locations-service. Auth header comes from axiosSetup.
 *
 * «Взять с собой»: the NPC of an `escort_npc` objective of the journal entry (`characterQuestId` = the entry `id`)
 * starts following the character; the character must stand with the NPC. 403 not the party leader, 404 «Задача
 * сопровождения не найдена», 409 «Житель уже в пути с другим» / «Житель в другой локации» / «Житель погиб» / …,
 * 502 when the character service is unreachable. The same leader again → 200.
 */
export const startEscort = async (
  characterId: number,
  characterQuestId: number,
  objectiveId: number,
): Promise<EscortStartResponse> =>
  (await axios.post<EscortStartResponse>(`${BASE_URL}/locations/quests/escort/start`, {
    character_id: characterId,
    character_quest_id: characterQuestId,
    objective_id: objectiveId,
  })).data;
