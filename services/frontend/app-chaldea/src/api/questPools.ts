import axios from 'axios';
import { BASE_URL } from './api';
import type { QuestPoolSourceKind, QuestPoolView, QuestPoolWrite } from '../types/quests';

/**
 * FEAT-230 quest pools (locations-service): a board / an NPC shows N of its M daily (weekly) quests, the same subset
 * for everyone, rotating at 03:00 МСК (weekly: Monday 03:00 МСК). Admin only (`get_admin_user`, like the quest admin).
 */
const POOLS = `${BASE_URL}/locations/admin/quest-pools`;

/** The pool of a source + the preview «сегодня / завтра» */
export const fetchQuestPool = async (kind: QuestPoolSourceKind, sourceId: number): Promise<QuestPoolView> =>
  (await axios.get<QuestPoolView>(`${POOLS}/${kind}/${sourceId}`)).data;

/** Set N (null / 0 = no pool); answers the refreshed preview */
export const saveQuestPool = async (
  kind: QuestPoolSourceKind,
  sourceId: number,
  body: QuestPoolWrite,
): Promise<QuestPoolView> => (await axios.put<QuestPoolView>(`${POOLS}/${kind}/${sourceId}`, body)).data;
