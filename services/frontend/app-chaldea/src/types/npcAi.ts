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
  /** FEAT-250: the newest movement-feed row (older servers omit it) */
  last_movement_id?: number | null;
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

/* ── FEAT-257: decisions through a post, single offer ── */

/** Symbols a decision adds to the post (locations-service QUEST_CHOICE_SYMBOL_COST) */
export const QUEST_CHOICE_SYMBOL_COST = 300;

/** Wire shape of `quest_choice` in a new post. */
export interface QuestChoiceIn {
  npc_id: number;
  quest_id: number;
  option_key: string;
}

/** The decision waiting in the composer («Решение: <имя>»). */
export interface PendingQuestChoice {
  npcId: number;
  npcName: string;
  questId: number;
  questTitle: string;
  optionKey: string;
  /** The exact words of the answer — shown to the author only. */
  text: string;
}

/** `choice_mark` of a post: public, never the text of the option. */
export interface ChoiceMark {
  npc_id: number;
  npc_name: string | null;
}

/** `choice_gift` of the create response: what the NPC handed over with the decision. */
export interface ChoiceGift {
  message: string;
  /** Not delivered yet — the server retries by itself. */
  pending: boolean;
}

/** `talk_progress` of the create response: a «Поговорить» objective this post completed. */
export interface TalkProgress {
  npc_id: number;
  npc_name: string | null;
  quest_id: number;
  quest_title: string;
  ai_replies: boolean;
}

/** An answer that moves a quest and may be chosen now. */
export interface TalkStateChoice {
  option_key: string;
  quest_id: number;
  quest_title: string;
  text: string;
}

/** What this NPC offers: `single` = only the quest he named in his reply. */
export interface TalkStateOffer {
  mode: 'open' | 'single';
  quest_id: number | null;
  quest_title: string | null;
  /** His reply is still being written. */
  pending: boolean;
  hint: string | null;
}

/** `GET /locations/npcs/{npc_id}/talk-state?character_id=` (owner only) */
export interface NpcTalkState {
  npc_id: number;
  npc_name: string | null;
  choices: TalkStateChoice[];
  /** Why no decision can be posted right now (the NPC is elsewhere, prison…). */
  choices_blocked_reason: string | null;
  /** Absent until the backend part of the single offer is there. */
  offer?: TalkStateOffer | null;
}

/** One row of `GET /locations/posts/quest-choices` (owner only) */
export interface PostQuestChoiceText {
  post_id: number;
  quest_title: string;
  text: string;
}

/* ── Admin (section 3.4-E) ── */

/** FEAT-247: which provider keys are set on the server (booleans only). */
export interface NpcAiKeys {
  anthropic: boolean;
  openrouter: boolean;
}

export interface NpcAiSettings {
  enabled: boolean;
  /** Decimal on the server — serialised as a number (a string is tolerated). */
  monthly_limit_usd: number | string;
  model: string;
  models: string[];
  /** The key of the SAVED model is set. */
  api_key_configured: boolean;
  /** FEAT-247 — optional: an older backend does not send it. */
  keys?: NpcAiKeys;
  /** UTC `YYYY-MM`. */
  month: string;
  spent_usd: number | string;
  calls: number;
  fuse_tripped: boolean;
  /* FEAT-247: editable style (effective values) — optional for an older backend. */
  style_text?: string;
  style_is_default?: boolean;
  default_style_text?: string;
  /** `''` = default (fragments of player posts). */
  reply_examples?: string;
  examples_is_default?: boolean;
}

export interface NpcAiSettingsUpdate {
  enabled?: boolean;
  monthly_limit_usd?: number;
  model?: string;
  /** FEAT-247: empty = default. */
  style_text?: string;
  reply_examples?: string;
  reset_style?: boolean;
  reset_examples?: boolean;
}

/** FEAT-247: server limits of the style texts (chars, trimmed). */
export const NPC_AI_STYLE_TEXT_MAX = 6000;
export const NPC_AI_REPLY_EXAMPLES_MAX = 12000;

/** FEAT-247: an id with «/» goes through OpenRouter (own key), the rest through Anthropic. */
export const isOpenRouterModel = (model: string): boolean => model.includes('/');

/** FEAT-247: labels of the model select (an unknown id is shown as is). */
export const NPC_AI_MODEL_LABELS: Record<string, string> = {
  'claude-haiku-5-5': 'Haiku 5.5 — дёшево',
  'claude-sonnet-5-5': 'Sonnet 5.5 — лучше, дороже',
  'deepseek/deepseek-v4.1-flash': 'DeepSeek V4.1 Flash — дёшево, через OpenRouter',
};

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

/** FEAT-252: a durable line of the NPC's AI memory about a character (the AI rewrite never touches it) */
export interface NpcAiPinnedFact {
  id: number;
  character_id: number;
  character_name: string | null;
  npc_id: number;
  fact: string;
  /** 'quest' = pinned by a quest fate, 'admin' = added by hand, 'choice' = a decision taken in a post (FEAT-257) */
  source: 'quest' | 'admin' | 'choice';
  quest_id: number | null;
  quest_title: string | null;
  created_by_user_id: number | null;
  created_at: string | null;
  /** FEAT-261: the line is about another resident (an acquaintance), not a player character */
  counterpart_is_npc?: boolean;
  /** FEAT-261: that resident has a line about this one too */
  mutual?: boolean;
  /** FEAT-261: where the acquaintance usually is */
  counterpart_location?: string | null;
  /** FEAT-261: the acquaintance died (kept — the resident remembers the dead) */
  counterpart_dead?: boolean;
}

/** FEAT-261 — body of POST /admin/npc-ai/pinned. `mutual` only for a resident counterpart. */
export interface NpcAiPinnedFactCreate {
  npc_id: number;
  character_id: number;
  fact: string;
  mutual?: boolean;
  /** What the counterpart knows about this resident (required with `mutual`) */
  mutual_fact?: string | null;
}
