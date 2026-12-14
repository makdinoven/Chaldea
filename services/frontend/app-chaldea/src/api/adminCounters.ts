import axios from 'axios';
import { BASE_URL_DEFAULT } from './api';

/**
 * FEAT-232 — the counters on the admin panel tiles. Each is a lightweight COUNT endpoint;
 * the auth header comes from axiosSetup. Tickets and «Квесты краёв» live in ticketSlice / regionQuests.
 */

/** character-service, `characters:approve`: pending character requests (creation and claims) */
export const fetchPendingRequestsCount = async (): Promise<number> => {
  const { data } = await axios.get<{ pending: number }>(`${BASE_URL_DEFAULT}/characters/moderation-requests/count`);
  return data?.pending ?? 0;
};

export interface ModerationCount {
  deletion_requests: number;
  reports: number;
  gate_requests: number;
  total: number;
}

/** locations-service, `moderation:read`: pending items of the three post-moderation queues */
export const fetchModerationCount = async (): Promise<ModerationCount> => {
  const { data } = await axios.get<ModerationCount>(`${BASE_URL_DEFAULT}/locations/admin/moderation/count`);
  return data;
};

/** battle-service, `battles:manage`: pending requests to join a battle (`total` of a one-row page) */
export const fetchPendingBattleJoinCount = async (): Promise<number> => {
  const { data } = await axios.get<{ total: number }>(`${BASE_URL_DEFAULT}/battles/admin/join-requests`, {
    params: { status: 'pending', per_page: 1 },
  });
  return data?.total ?? 0;
};
