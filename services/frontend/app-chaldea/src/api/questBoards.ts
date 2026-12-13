import axios from 'axios';
import { BASE_URL } from './api';
import type {
  BoardQuestsView,
  LocationBoardsView,
  QuestAcceptResponse,
  QuestBoardAdmin,
  QuestBoardDeleteResult,
  QuestBoardWrite,
  QuestSourceType,
  TurnInOffer,
} from '../types/quests';

/**
 * FEAT-222 quest boards API (locations-service). Auth header comes from axiosSetup.
 *
 * Admin RBAC (no new permissions): board list needs `locations:read`, create / edit / delete `locations:update`;
 * the quests of a board are edited through the existing quest admin routes (`get_admin_user`).
 */
const ADMIN = `${BASE_URL}/locations/admin`;
const LOCATIONS = `${BASE_URL}/locations`;

/* ── Player ── */

/** Switched-on boards of the location for this character (+ whether the «Изучить доску» post is open) */
export const fetchLocationBoards = async (locationId: number, characterId: number): Promise<LocationBoardsView> =>
  (await axios.get<LocationBoardsView>(`${LOCATIONS}/${locationId}/boards`, {
    params: { character_id: characterId },
  })).data;

/** One board with its notes (`quests` = [] without the post or on a locked board) */
export const fetchBoardQuests = async (boardId: number, characterId: number): Promise<BoardQuestsView> =>
  (await axios.get<BoardQuestsView>(`${LOCATIONS}/boards/${boardId}/quests`, {
    params: { character_id: characterId },
  })).data;

/** The character's active quests turned in at this board (ready or what is missing) */
export const fetchBoardTurnIns = async (boardId: number, characterId: number): Promise<TurnInOffer[]> => {
  const res = await axios.get<TurnInOffer[]>(`${LOCATIONS}/boards/${boardId}/turn-ins`, {
    params: { character_id: characterId },
  });
  return Array.isArray(res.data) ? res.data : [];
};

/**
 * Take a board quest at this board (a party quest: the caller is the party leader). The server checks the place:
 * 409 wrong board / NPC quest, 403 not here / no «Изучить доску» post / «Нужно: …», 404 board gone.
 */
export const acceptBoardQuest = async (
  questId: number,
  characterId: number,
  boardId: number,
): Promise<QuestAcceptResponse> =>
  (await axios.post<QuestAcceptResponse>(`${LOCATIONS}/quests/${questId}/accept`, {
    character_id: characterId,
    board_id: boardId,
  })).data;

/* ── Admin ── */

/** Every board of the location (switched-off ones included) with quest counts */
export const fetchAdminBoards = async (locationId: number): Promise<QuestBoardAdmin[]> => {
  const res = await axios.get<QuestBoardAdmin[]>(`${ADMIN}/locations/${locationId}/boards`);
  return Array.isArray(res.data) ? res.data : [];
};

export const createBoard = async (locationId: number, body: QuestBoardWrite): Promise<QuestBoardAdmin> =>
  (await axios.post<QuestBoardAdmin>(`${ADMIN}/locations/${locationId}/boards`, body)).data;

/** Partial update: absent = unchanged, explicit null / [] clears */
export const updateBoard = async (boardId: number, body: QuestBoardWrite): Promise<QuestBoardAdmin> =>
  (await axios.put<QuestBoardAdmin>(`${ADMIN}/boards/${boardId}`, body)).data;

/** Its quests stay «без источника» (`board_id` NULL); taken ones are turned in from the journal */
export const deleteBoard = async (boardId: number): Promise<QuestBoardDeleteResult> =>
  (await axios.delete<QuestBoardDeleteResult>(`${ADMIN}/boards/${boardId}`)).data;

/**
 * `GET /admin/quests?source=none` item: quests without a source — board quests whose board was deleted,
 * (FEAT-223) item quests without any linked item, place quests whose location was deleted
 */
export interface OrphanQuestItem {
  id: number;
  title: string;
  quest_type: string;
  is_active: boolean;
  customer_text: string | null;
  source_type?: QuestSourceType;
}

export const fetchOrphanQuests = async (): Promise<OrphanQuestItem[]> => {
  const res = await axios.get<OrphanQuestItem[]>(`${ADMIN}/quests`, { params: { source: 'none' } });
  return Array.isArray(res.data) ? res.data : [];
};

/** Hang a quest on a board (also moves an NPC / item / place quest: the server re-validates the merged state) */
export const moveQuestToBoard = async (questId: number, boardId: number): Promise<void> => {
  await axios.put(`${ADMIN}/quests/${questId}`, { source_type: 'board', board_id: boardId });
};
