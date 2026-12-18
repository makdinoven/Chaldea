/**
 * FEAT-246: AI replies of NPCs («житель отвечает сам») — shared types.
 *
 * Mirrors the locations-service contracts of the feature file, section 3.4.
 * Every field the feed carries is optional on the client side: the frontend
 * must keep working against a backend that does not send them yet.
 */

/**
 * Purpose keys of an «npc_dialogue» post (section 3.3). Labels come from the
 * server; the client only maps keys to the windows they open.
 */
export type NpcPurposeKey =
  | 'chat'
  | 'quests'
  | 'trade'
  | 'auction'
  | 'bank'
  | 'mint'
  | 'fence'
  | 'guild'
  | 'caravan'
  | 'captain'
  | 'customs'
  | 'shipyard'
  | 'teleport'
  | 'quartermaster';

/** The default purpose — always offered, first in the list. */
export const NPC_PURPOSE_CHAT = 'chat';

/** Request item: `PostCreate.npc_purposes` / `MovementPostRequest.npc_purposes`. */
export interface NpcPurposeIn {
  npc_id: number;
  purpose: string;
}

/** On the player's source post — shown inside its «Диалог с НПС» chip. */
export interface NpcPurposeMark {
  npc_id: number;
  purpose: string;
  label: string;
  /** Not in the 3.4 contract — used when the backend adds it, else the name is looked up locally. */
  npc_name?: string | null;
}

export interface AiReplyAction {
  key: string;
  label: string;
}

export interface AiReplyOfferedQuest {
  quest_id: number;
  title: string;
}

/** On the NPC reply post (`ai_reply`). */
export interface AiReplyMark {
  source_post_id: number;
  /** The addressed character — only they see the buttons row (owner's decision, 3.0-Q2). */
  character_id: number;
  purpose: string;
  purpose_label: string;
  /** Snapshot at reply time, chosen purpose first; never contains `chat`. */
  actions: AiReplyAction[];
  offered_quest: AiReplyOfferedQuest | null;
}

/** `GET /locations/npcs/{npc_id}/capabilities?character_id=` */
export interface NpcPurposeOption {
  key: string;
  label: string;
}

export interface NpcCapabilitiesResponse {
  npc_id: number;
  /** The NPC answers by itself right now (toggle on, key set, feature enabled, fuse not tripped). */
  ai_replies: boolean;
  /** `chat` first. */
  purposes: NpcPurposeOption[];
  has_dialogue: boolean;
  quartermaster_state: 'open' | 'silent' | null;
}

/** `GET /locations/{location_id}/posts/last-id` */
export interface LastPostIdResponse {
  last_post_id: number | null;
}

/** WS `npc_ai_reply` payload (`ws_data`). */
export interface NpcAiReplyEventData {
  location_id?: number;
  post_id?: number;
  npc_id?: number;
  notification_id?: number;
  message?: string;
  [key: string]: unknown;
}

/* ── Admin (section 3.4-E) ── */

export interface NpcAiSettings {
  enabled: boolean;
  /** Decimal on the server — serialised as a number (a string is tolerated). */
  monthly_limit_usd: number | string;
  model: string;
  models: string[];
  api_key_configured: boolean;
  /** UTC `YYYY-MM`. */
  month: string;
  spent_usd: number | string;
  calls: number;
  fuse_tripped: boolean;
}

export interface NpcAiSettingsUpdate {
  enabled?: boolean;
  monthly_limit_usd?: number;
  model?: string;
}

export type NpcAiReplyStatus = 'pending' | 'done' | 'failed' | 'skipped';

export interface NpcAiReplyLogItem {
  id: number;
  created_at: string;
  npc_id: number;
  npc_name: string | null;
  character_id: number;
  character_name: string | null;
  purpose: string;
  status: NpcAiReplyStatus;
  reason: string | null;
  location_id: number;
  source_post_id: number;
  source_excerpt: string | null;
  reply_post_id: number | null;
  reply_excerpt: string | null;
  cost_usd: number | string;
  model: string | null;
  retried: string | null;
}

export interface NpcAiRepliesPage {
  items: NpcAiReplyLogItem[];
  total: number;
}

export interface NpcAiRepliesQuery {
  npc_id?: number;
  status?: NpcAiReplyStatus;
  page?: number;
  page_size?: number;
}

export interface NpcAiMemory {
  character_id: number;
  character_name: string | null;
  note: string;
  updated_at: string | null;
  /** `null` = written by the AI. */
  updated_by_user_id: number | null;
}

/** Server limit of a memory note (`npc_ai_memories.note`). */
export const NPC_AI_MEMORY_MAX_CHARS = 1500;
