import axios from 'axios';
import { BASE_URL } from './api';

/**
 * FEAT-231 — «Квесты краёв» (locations-service): every quest of a region in one table, the «Требует внимания» list
 * and per-quest admin notes. All routes need `quests:monitor`; auth header comes from axiosSetup.
 */
const BASE = `${BASE_URL}/locations/admin/region-quests`;

export const REGION_QUESTS_PERMISSION = 'quests:monitor';

/** `?region=` values besides a region id */
export const REGION_ALL = 'all';
export const REGION_NONE = 'none';

export type RegionQuestGroup = 'world' | 'one_time' | 'routine' | 'courier' | 'inactive';
export type RegionQuestState = 'open' | 'closed' | 'waiting' | 'off' | 'gone';
export type AttentionSeverity = 'red' | 'orange' | 'yellow';
export type AttentionState = 'new' | 'in_progress' | 'accepted';
export type AttentionAction = 'accepted' | 'in_progress' | 'open';

export const GROUP_ORDER: RegionQuestGroup[] = ['world', 'one_time', 'routine', 'courier', 'inactive'];

export const GROUP_LABELS: Record<RegionQuestGroup, string> = {
  world: 'Мировой сюжет',
  one_time: 'Личные разовые',
  routine: 'Рутина',
  courier: 'Курьерские',
  inactive: 'События и сезонные (выключены)',
};

export const STATE_LABELS: Record<RegionQuestState, string> = {
  open: 'Открыт',
  closed: 'Закрыт',
  waiting: 'Ждёт условий',
  off: 'Выключен',
  gone: 'Цель погибла',
};

export const SOURCE_LABELS: Record<string, string> = {
  npc: 'НПС',
  board: 'Доска',
  item: 'Предмет',
  place: 'Место',
  personal: 'Персональное',
};

export const ANCHOR_LABELS: Record<string, string> = {
  source: 'по источнику',
  turn_in: 'по месту сдачи',
  customer: 'по заказчику',
  objective: 'по цели задания',
};

export interface RegionQuestSource {
  kind: string;
  id: number | null;
  name: string | null;
  location_id: number | null;
  location_name: string | null;
}

/** How to open the existing quest editor for this quest (null = no source to open it from) */
export interface RegionQuestEditorRef {
  kind: 'npc' | 'board' | 'item' | 'place' | 'personal' | string;
  id: number | null;
  name: string | null;
  location_id: number | null;
}

export interface RegionQuestWorld {
  closed_at: string | null;
  closed_by: string | null;
  winner_character_id: number | null;
  winner_name: string | null;
  ending_title: string | null;
}

export interface RegionQuestPool {
  rotation: 'daily' | 'weekly' | string;
  in_today: boolean;
  pinned: boolean;
}

export interface RegionQuestRow {
  quest_id: number;
  title: string;
  group: RegionQuestGroup;
  quest_type: string;
  is_world: boolean;
  is_active: boolean;
  state: RegionQuestState;
  source: RegionQuestSource;
  region_id: number | null;
  anchor: string | null;
  holders: number;
  completed: number;
  failed: number;
  last_completed_at: string | null;
  avg_completion_minutes: number | null;
  /** failed / (completed + failed); null before anyone finished */
  fail_rate: number | null;
  world: RegionQuestWorld | null;
  pool: RegionQuestPool | null;
  editor: RegionQuestEditorRef | null;
  admin_note: string | null;
  /** open «Требует внимания» items about this quest (accepted ones excluded) */
  attention_count: number;
}

export interface RegionInfo {
  id: number;
  name: string;
  country_id: number | null;
  country_name: string | null;
}

export interface RegionQuestPage {
  region: RegionInfo | null;
  items: RegionQuestRow[];
  /** per group, before the group filter */
  counts: Partial<Record<RegionQuestGroup, number>>;
}

export interface RegionTreeRegion {
  id: number;
  name: string;
  quest_count: number;
  attention_new: number;
}

export interface RegionTree {
  countries: { id: number; name: string; regions: RegionTreeRegion[] }[];
  no_region: { quest_count: number; attention_new: number };
  attention_new: number;
  attention_in_progress: number;
}

export interface AttentionItem {
  key: string;
  rule: string;
  severity: AttentionSeverity;
  message: string;
  region_id: number | null;
  region_name: string | null;
  quest_id: number | null;
  quest_title: string | null;
  state: AttentionState;
  note: string | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface AttentionPage {
  items: AttentionItem[];
  new: number;
  in_progress: number;
  accepted: number;
}

export interface RegionQuestFilters {
  group?: RegionQuestGroup | '';
  state?: RegionQuestState | '';
  closedWithinDays?: number | null;
  q?: string;
}

export const fetchRegionTree = async (): Promise<RegionTree> => {
  const { data } = await axios.get<RegionTree>(`${BASE}/regions`);
  return {
    countries: Array.isArray(data?.countries) ? data.countries : [],
    no_region: data?.no_region ?? { quest_count: 0, attention_new: 0 },
    attention_new: data?.attention_new ?? 0,
    attention_in_progress: data?.attention_in_progress ?? 0,
  };
};

export const fetchRegionQuests = async (region: string, filters: RegionQuestFilters): Promise<RegionQuestPage> => {
  const params: Record<string, string | number> = { region };
  if (filters.group) params.group = filters.group;
  if (filters.state) params.state = filters.state;
  if (filters.closedWithinDays) params.closed_within_days = filters.closedWithinDays;
  const q = filters.q?.trim();
  if (q) params.q = q;
  const { data } = await axios.get<RegionQuestPage>(BASE, { params });
  return { region: data?.region ?? null, items: Array.isArray(data?.items) ? data.items : [], counts: data?.counts ?? {} };
};

export const fetchAttention = async (region: string): Promise<AttentionPage> => {
  const { data } = await axios.get<AttentionPage>(`${BASE}/attention`, { params: { region } });
  return {
    items: Array.isArray(data?.items) ? data.items : [],
    new: data?.new ?? 0,
    in_progress: data?.in_progress ?? 0,
    accepted: data?.accepted ?? 0,
  };
};

export const fetchAttentionCount = async (): Promise<{ new: number; in_progress: number }> => {
  const { data } = await axios.get<{ new: number; in_progress: number }>(`${BASE}/attention/count`);
  return { new: data?.new ?? 0, in_progress: data?.in_progress ?? 0 };
};

export const saveAttentionMark = async (
  key: string,
  status: AttentionAction,
  note: string | null,
  regionId: number | null,
): Promise<void> => {
  await axios.post(`${BASE}/attention/ack`, { key, status, note: note || null, region_id: regionId });
};

export const saveQuestNote = async (questId: number, note: string): Promise<string | null> => {
  const { data } = await axios.put<{ note: string | null }>(`${BASE}/quests/${questId}/note`, { note });
  return data?.note ?? null;
};
