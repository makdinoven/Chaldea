import axios from 'axios';
import { BASE_URL } from './api';
import type { NpcFateCounts, NpcFateEvent, NpcFateFilter, NpcFatePage } from '../types/quests';

/**
 * FEAT-252 — «Судьбы жителей» (locations-service): the confirmation queue of quest-ending fates.
 * Viewing needs `quests:monitor`, «Применить» / «Отклонить» / «Снять повторяемые…» need `npcs:update`.
 */
const BASE = `${BASE_URL}/locations/admin/npc-fates`;

export const NPC_FATE_DECIDE_PERMISSION = 'npcs:update';

export const NPC_FATE_FILTER_LABELS: Record<NpcFateFilter, string> = {
  pending: 'Ждут подтверждения',
  failed: 'Ошибки и в работе',
  done: 'Применённые и отклонённые',
  all: 'Все',
};

export const NPC_FATE_STATUS_LABELS: Record<string, string> = {
  pending: 'Ждёт подтверждения',
  queued: 'В очереди',
  applying: 'Применяется',
  applied: 'Применена',
  rejected: 'Отклонена',
  failed: 'Не применилась',
};

export const fetchNpcFates = async (status: NpcFateFilter, page = 1, pageSize = 20): Promise<NpcFatePage> => {
  const res = await axios.get<NpcFatePage>(BASE, { params: { status, page, page_size: pageSize } });
  return res.data;
};

export const fetchNpcFateCounts = async (): Promise<NpcFateCounts> => {
  const res = await axios.get<NpcFateCounts>(`${BASE}/count`);
  return res.data;
};

export const approveNpcFate = async (id: number): Promise<NpcFateEvent> => {
  const res = await axios.post<NpcFateEvent>(`${BASE}/${id}/approve`);
  return res.data;
};

export const rejectNpcFate = async (id: number, note: string): Promise<NpcFateEvent> => {
  const res = await axios.post<NpcFateEvent>(`${BASE}/${id}/reject`, { note: note.trim() || null });
  return res.data;
};

/** «Снять повторяемые задания и деревья» — returns how many were switched off */
export const deactivateNpcContent = async (npcId: number): Promise<{ quests: number; trees: number }> => {
  const res = await axios.post<{ quests: number; trees: number }>(
    `${BASE_URL}/locations/admin/npcs/${npcId}/deactivate-content`,
  );
  return res.data;
};
