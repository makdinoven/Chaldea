import axios from 'axios';
import { BASE_URL } from './api';
import type { WorldClosedBy, WorldQuestStatus } from '../types/quests';

/**
 * FEAT-227 — «Мир» admin page: world quests (locations-service), unique mobs (character-service) and the world
 * chronicle (locations-service). Auth header comes from axiosSetup.
 * Reads: `get_admin_user`; resets: `quests:progress` (world quests) / `mobs:manage` (unique mobs).
 */
const LOCATIONS = `${BASE_URL}/locations`;

/** The «Мир» page route: admin / moderator with any of these permissions (tile = the same check) */
export const WORLD_PAGE_MIN_ROLE = 'moderator';
export const WORLD_PAGE_PERMISSIONS = ['quests:progress', 'mobs:manage'];

/** Page size of the world quests / chronicle lists (server default 20, max 100) */
export const WORLD_PAGE_SIZE = 20;
const CHARACTERS = `${BASE_URL}/characters`;

/* ── World quests ── */

export type WorldQuestFilter = 'open' | 'closed' | 'all';

export interface WorldQuestRow {
  quest_id: number;
  title: string;
  status: WorldQuestStatus;
  closed_at: string | null;
  closed_by: WorldClosedBy | string | null;
  winner: { character_id: number; name: string | null } | null;
  /** names of the winning party run (empty for a solo winner) */
  party_member_names: string[];
  ending: { stage_id: number; title: string | null } | null;
  /** characters holding the quest right now (the race participants) */
  active_holders: number;
}

export interface WorldQuestPage {
  items: WorldQuestRow[];
  total: number;
}

export const fetchWorldQuests = async (status: WorldQuestFilter, page: number): Promise<WorldQuestPage> => {
  const { data } = await axios.get<WorldQuestPage>(`${LOCATIONS}/admin/world/quests`, {
    params: { status, page, page_size: WORLD_PAGE_SIZE },
  });
  return { items: Array.isArray(data?.items) ? data.items : [], total: data?.total ?? 0 };
};

/** → state `open`; 404 not a world quest, 409 already open */
export const resetWorldQuest = async (questId: number): Promise<void> => {
  await axios.post(`${LOCATIONS}/admin/world/quests/${questId}/reset`);
};

/* ── Unique mobs ── */

export type UniqueMobFilter = 'alive' | 'dead' | 'all';

/** alive = placed somewhere; dead = killed and not revived; absent = alive but not placed anywhere */
export type UniqueMobStatus = 'alive' | 'dead' | 'absent';

export interface PlaceRef {
  id: number;
  name: string | null;
}

export interface UniqueMobRow {
  template_id: number;
  name: string;
  tier: 'normal' | 'elite' | 'boss' | string;
  avatar: string | null;
  status: UniqueMobStatus;
  alive_at_location: PlaceRef | null;
  killed_at: string | null;
  killers: PlaceRef[];
  battle_id: number | null;
  death_location: PlaceRef | null;
}

export const fetchUniqueMobs = async (status: UniqueMobFilter): Promise<UniqueMobRow[]> => {
  const { data } = await axios.get<UniqueMobRow[]>(`${CHARACTERS}/admin/unique-mobs`, { params: { status } });
  return Array.isArray(data) ? data : [];
};

/** Revive: the mob may be placed again (it is NOT placed automatically); 404 not unique, 409 «Моб жив» */
export const resetUniqueMob = async (templateId: number): Promise<void> => {
  await axios.post(`${CHARACTERS}/admin/unique-mobs/${templateId}/reset`);
};

/* ── Chronicle ── */

export type WorldEventType = 'world_quest_closed' | 'world_quest_reset' | 'unique_mob_killed' | 'unique_mob_reset';

export const WORLD_EVENT_LABELS: Record<WorldEventType, string> = {
  world_quest_closed: 'Мировое событие свершилось',
  world_quest_reset: 'Мировое событие сброшено',
  unique_mob_killed: 'Уникальный моб повержен',
  unique_mob_reset: 'Уникальный моб воскрешён',
};

export interface WorldEventRow {
  id: number;
  event_type: WorldEventType | string;
  created_at: string | null;
  quest_title: string | null;
  mob_name: string | null;
  character_name: string | null;
  participant_names: string[] | null;
  ending_title: string | null;
  closed_by: WorldClosedBy | string | null;
  location_name: string | null;
}

export interface WorldEventPage {
  items: WorldEventRow[];
  total: number;
}

export const fetchWorldEvents = async (type: WorldEventType | '', page: number): Promise<WorldEventPage> => {
  const { data } = await axios.get<WorldEventPage>(`${LOCATIONS}/admin/world/events`, {
    params: { ...(type ? { type } : {}), page, page_size: WORLD_PAGE_SIZE },
  });
  return { items: Array.isArray(data?.items) ? data.items : [], total: data?.total ?? 0 };
};
