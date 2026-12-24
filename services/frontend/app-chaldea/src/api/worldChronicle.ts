// FEAT-262 — «События Эйдонэи» → «Хроника»:
// GET /locations/world/chronicle — closed world quests and slain unique mobs, newest first (public).
import axios from 'axios';
import { BASE_URL } from './api';

export type WorldChronicleEventType = 'world_quest_closed' | 'unique_mob_killed';

export interface WorldChronicleEntry {
  id: number;
  event_type: WorldChronicleEventType | string;
  created_at: string;
  quest_title: string | null;
  mob_name: string | null;
  character_name: string | null;
  participant_names: string[] | null;
  ending_title: string | null;
  location_id: number | null;
  location_name: string | null;
}

export interface WorldChronicleResponse {
  items: WorldChronicleEntry[];
}

/** The server caps `limit` at 30 */
export const WORLD_CHRONICLE_MAX_LIMIT = 30;

export const fetchWorldChronicle = async (limit: number = WORLD_CHRONICLE_MAX_LIMIT): Promise<WorldChronicleEntry[]> => {
  const res = await axios.get<WorldChronicleResponse>(`${BASE_URL}/locations/world/chronicle`, {
    params: { limit },
  });
  return Array.isArray(res.data?.items) ? res.data.items : [];
};
