import axios from 'axios';
import { BASE_URL } from './api';

/**
 * FEAT-224 — GM assignments of quests (admin side, locations-service, `quests:assign`). Auth header comes from
 * axiosSetup. The player side (offers: list / accept / decline) lives in `questAssignments.ts`.
 */
const LOCATIONS = `${BASE_URL}/locations`;

/** Server caps (locations-service `schemas.QUEST_ASSIGN_*`) */
export const QUEST_ASSIGN_MAX_CHARACTERS = 50;
export const QUEST_ASSIGN_MESSAGE_MAX = 500;
export const QUEST_ASSIGNMENTS_PAGE_SIZE = 20;

export type QuestAssignMode = 'offer' | 'direct';

export type QuestAssignmentStatus = 'offered' | 'accepted' | 'declined' | 'revoked' | 'failed_to_assign';

export const QUEST_ASSIGNMENT_STATUS_LABELS: Record<QuestAssignmentStatus, string> = {
  offered: 'Предложено',
  accepted: 'Принято',
  declined: 'Отказался',
  revoked: 'Отозвано',
  failed_to_assign: 'Не выдано',
};

export const QUEST_ASSIGN_MODE_LABELS: Record<QuestAssignMode, string> = {
  offer: 'Предложить',
  direct: 'Сразу в журнал',
};

export interface QuestAssignRequest {
  character_ids: number[];
  mode: QuestAssignMode;
  ignore_requirements: boolean;
  message: string | null;
}

/** One picked character: `delivered_to` = the party leader when a party quest was redirected */
export interface QuestAssignResult {
  character_id: number;
  character_name: string | null;
  status: 'offered' | 'assigned' | 'failed';
  reason: string | null;
  assignment_id: number | null;
  delivered_to: { character_id: number; name: string | null } | null;
}

export interface QuestAssignResponse {
  quest_id: number;
  results: QuestAssignResult[];
}

export interface QuestAssignmentUser {
  user_id: number;
  username: string | null;
}

/** Admin audit row. `character_name` null = the character was deleted; `quest_id` null = the quest was deleted */
export interface QuestAssignment {
  id: number;
  quest_id: number | null;
  quest_title: string;
  character_id: number;
  character_name: string | null;
  requested_character_id: number | null;
  requested_character_name: string | null;
  mode: QuestAssignMode | string;
  ignore_requirements: boolean;
  message: string | null;
  status: QuestAssignmentStatus | string;
  fail_reason: string | null;
  assigned_by: QuestAssignmentUser;
  revoked_by: QuestAssignmentUser | null;
  created_at: string | null;
  responded_at: string | null;
  revoked_at: string | null;
  character_quest_id: number | null;
}

export interface QuestAssignmentPage {
  items: QuestAssignment[];
  total: number;
  page: number;
  page_size: number;
}

export interface AssignCharacterOption {
  id: number;
  name: string | null;
  level: number | null;
  avatar: string | null;
  location_name: string | null;
  user_id: number | null;
}

export interface QuestAssignmentsFilter {
  quest_id?: number | null;
  character_id?: number | null;
  status?: QuestAssignmentStatus | null;
  page?: number;
  page_size?: number;
}

/** Give the quest to 1..50 characters; per-character results (404 unknown quest, 400 switched off) */
export const assignQuest = async (questId: number, body: QuestAssignRequest): Promise<QuestAssignResponse> =>
  (await axios.post<QuestAssignResponse>(`${LOCATIONS}/admin/quests/${questId}/assign`, body)).data;

/** The assignment journal, newest first */
export const fetchQuestAssignments = async (filter: QuestAssignmentsFilter = {}): Promise<QuestAssignmentPage> => {
  const params: Record<string, string | number> = {
    page: filter.page ?? 1,
    page_size: filter.page_size ?? QUEST_ASSIGNMENTS_PAGE_SIZE,
  };
  if (filter.quest_id) params.quest_id = filter.quest_id;
  if (filter.character_id) params.character_id = filter.character_id;
  if (filter.status) params.status = filter.status;
  return (await axios.get<QuestAssignmentPage>(`${LOCATIONS}/admin/quest-assignments`, { params })).data;
};

/** Revoke an open offer (409 when it is no longer `offered`) */
export const revokeQuestAssignment = async (assignmentId: number): Promise<QuestAssignment> =>
  (await axios.post<QuestAssignment>(`${LOCATIONS}/admin/quest-assignments/${assignmentId}/revoke`)).data;

/** Player characters by id or part of the name (≤20) */
export const searchAssignCharacters = async (q: string): Promise<AssignCharacterOption[]> => {
  const res = await axios.get<AssignCharacterOption[]>(`${LOCATIONS}/admin/quest-assign/characters`, { params: { q } });
  return Array.isArray(res.data) ? res.data : [];
};

/** Names of picked ids (≤100 per call) */
export const lookupAssignCharacters = async (ids: number[]): Promise<AssignCharacterOption[]> => {
  if (!ids.length) return [];
  const res = await axios.get<AssignCharacterOption[]>(`${LOCATIONS}/admin/quest-assign/characters`, {
    params: { ids: ids.join(',') },
  });
  return Array.isArray(res.data) ? res.data : [];
};
