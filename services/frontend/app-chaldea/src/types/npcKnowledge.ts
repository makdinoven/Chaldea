/**
 * FEAT-261 — «Знания жителей»: knowledge cards by layer (world / country / region / craft / organisation),
 * the directory of crafts and organisations, an NPC's tags and the preview of what the AI resident will know.
 * Mirrors locations-service `/locations/admin/npc-knowledge` (feature file 3.6).
 */

export type NpcKnowledgeLayer = 'world' | 'country' | 'region' | 'craft' | 'organization';
export type NpcKnowledgeTopicKind = 'craft' | 'organization';

export const NPC_KNOWLEDGE_LAYERS: readonly NpcKnowledgeLayer[] = ['world', 'country', 'region', 'craft', 'organization'];

export const NPC_KNOWLEDGE_LAYER_LABELS: Record<NpcKnowledgeLayer, string> = {
  world: 'Весь мир',
  country: 'Страна',
  region: 'Край',
  craft: 'Ремесло',
  organization: 'Организация',
};

export const NPC_KNOWLEDGE_TOPIC_KIND_LABELS: Record<NpcKnowledgeTopicKind, string> = {
  craft: 'Ремёсла',
  organization: 'Организации',
};

/** Mirrors `NPC_KNOWLEDGE_CARD_MAX` (locations-service schemas.py). */
export const NPC_KNOWLEDGE_CARD_MAX = 800;
export const NPC_KNOWLEDGE_TITLE_MAX = 100;
export const NPC_KNOWLEDGE_TOPIC_NAME_MAX = 100;
/** Mirrors `NPC_ORGANIZATIONS_MAX`. */
export const NPC_ORGANIZATIONS_MAX = 3;
/** Fallback when the cards list does not echo its page size (mirrors `NPC_KNOWLEDGE_PAGE_SIZE`). */
export const NPC_KNOWLEDGE_PAGE_SIZE = 50;

/** Fixed FEAT-260 warning on every editor whose text the resident tells anyone (3.4). */
export const NPC_KNOWLEDGE_SECRET_WARNING =
  'Эту строку житель знает всегда и может сказать любому скитальцу — не пишите сюда тайн заданий, богов и скрытых орденов';

export interface NpcKnowledgeTopic {
  id: number;
  kind: NpcKnowledgeTopicKind;
  name: string;
  sort_order: number;
  /** Usage counts («list with usage counts»): cards of the topic, NPCs tagged with it */
  card_count?: number;
  npc_count?: number;
  created_at?: string | null;
}

export interface NpcKnowledgeTopicIn {
  kind: NpcKnowledgeTopicKind;
  name: string;
  sort_order: number;
}

export interface NpcKnowledgeCard {
  id: number;
  layer: NpcKnowledgeLayer;
  /** 0 for world; Countries.id / Regions.id / topic id */
  target_id: number;
  target_name: string | null;
  /** The country / region / topic is gone — the card is ignored by the AI */
  target_missing: boolean;
  title: string;
  text: string;
  source_note: string | null;
  approved: boolean;
  approved_by_user_id: number | null;
  approved_at: string | null;
  sort_order: number;
  chars: number;
  updated_by_user_id: number | null;
  updated_at: string | null;
  created_at?: string | null;
}

export interface NpcKnowledgeCardIn {
  layer: NpcKnowledgeLayer;
  target_id: number;
  title: string;
  text: string;
  source_note: string | null;
  sort_order: number;
}

export interface NpcKnowledgeCardsQuery {
  layer?: NpcKnowledgeLayer;
  target_id?: number;
  approved?: boolean;
  q?: string;
  page?: number;
}

export interface NpcKnowledgeCardsPage {
  items: NpcKnowledgeCard[];
  total: number;
  page?: number;
  page_size?: number;
}

export interface NpcKnowledgeTags {
  npc_id?: number;
  craft_name?: string | null;
  organization_names?: string[];
  craft_topic_id: number | null;
  organization_topic_ids: number[];
}

export interface NpcKnowledgePreviewCard {
  id: number;
  layer: NpcKnowledgeLayer;
  title: string;
  chars: number;
  approved: boolean;
  included: boolean;
  /** Why it was skipped (budget, draft, WIP region…), null when included */
  reason: string | null;
}

export interface NpcKnowledgePreviewAcquaintance {
  counterpart_id: number;
  name: string;
  lines: string[];
  /** Died (FEAT-252 fate) — the resident remembers them as dead */
  dead: boolean;
  /** Stands at the same location right now */
  nearby: boolean;
  included: boolean;
  reason: string | null;
}

export interface NpcKnowledgePreview {
  npc_id: number;
  header: string | null;
  region_name: string | null;
  country_name: string | null;
  craft_name: string | null;
  organization_names: string[];
  cards: NpcKnowledgePreviewCard[];
  acquaintances: NpcKnowledgePreviewAcquaintance[];
  wip_region: boolean;
  hidden_country: boolean;
  /** Human-readable explanations (why region cards are skipped, no location…) */
  notes: string[];
  secret_quests: { id: number; title: string }[];
  knowledge_chars: number;
  acquaintance_chars: number;
  budget: number;
  acquaintance_budget: number;
  est_tokens: number;
  /** Exactly what goes into the prompt */
  text: string;
}
