import axios from 'axios';
import { BASE_URL } from './api';
import type {
  NpcKnowledgeCard,
  NpcKnowledgeCardIn,
  NpcKnowledgeCardsPage,
  NpcKnowledgeCardsQuery,
  NpcKnowledgePreview,
  NpcKnowledgeTags,
  NpcKnowledgeTopic,
  NpcKnowledgeTopicIn,
  NpcKnowledgeTopicKind,
} from '../types/npcKnowledge';

/**
 * FEAT-261 admin API (locations-service `/locations/admin/npc-knowledge`). Auth header comes from axiosSetup.
 * Read: `npc_knowledge:read`; edits: `npc_knowledge:update`; approve: `npc_knowledge:approve` (Admin only).
 */
const ADMIN = `${BASE_URL}/locations/admin/npc-knowledge`;

/* ── Directory (crafts / organisations) ── */

export const fetchNpcKnowledgeTopics = async (kind?: NpcKnowledgeTopicKind): Promise<NpcKnowledgeTopic[]> => {
  const { data } = await axios.get<NpcKnowledgeTopic[] | { items?: NpcKnowledgeTopic[] }>(`${ADMIN}/topics`, {
    params: kind ? { kind } : undefined,
  });
  return Array.isArray(data) ? data : data.items ?? [];
};

export const createNpcKnowledgeTopic = async (body: NpcKnowledgeTopicIn): Promise<NpcKnowledgeTopic> =>
  (await axios.post<NpcKnowledgeTopic>(`${ADMIN}/topics`, body)).data;

export const updateNpcKnowledgeTopic = async (id: number, body: NpcKnowledgeTopicIn): Promise<NpcKnowledgeTopic> =>
  (await axios.put<NpcKnowledgeTopic>(`${ADMIN}/topics/${id}`, body)).data;

/** 409 while the topic still has cards. */
export const deleteNpcKnowledgeTopic = async (id: number): Promise<void> => {
  await axios.delete(`${ADMIN}/topics/${id}`);
};

/* ── Cards ── */

export const fetchNpcKnowledgeCards = async (query: NpcKnowledgeCardsQuery): Promise<NpcKnowledgeCardsPage> => {
  const { data } = await axios.get<NpcKnowledgeCardsPage | NpcKnowledgeCard[]>(`${ADMIN}/cards`, { params: query });
  if (Array.isArray(data)) return { items: data, total: data.length };
  return { ...data, items: data.items ?? [], total: data.total ?? 0 };
};

export const createNpcKnowledgeCard = async (body: NpcKnowledgeCardIn): Promise<NpcKnowledgeCard> =>
  (await axios.post<NpcKnowledgeCard>(`${ADMIN}/cards`, body)).data;

/** Any change of text or target sends the card back to draft (server side). */
export const updateNpcKnowledgeCard = async (id: number, body: NpcKnowledgeCardIn): Promise<NpcKnowledgeCard> =>
  (await axios.put<NpcKnowledgeCard>(`${ADMIN}/cards/${id}`, body)).data;

export const approveNpcKnowledgeCard = async (id: number, approved: boolean): Promise<NpcKnowledgeCard> =>
  (await axios.put<NpcKnowledgeCard>(`${ADMIN}/cards/${id}/approve`, { approved })).data;

export const deleteNpcKnowledgeCard = async (id: number): Promise<void> => {
  await axios.delete(`${ADMIN}/cards/${id}`);
};

/* ── One NPC ── */

export const fetchNpcKnowledgeTags = async (npcId: number): Promise<NpcKnowledgeTags> => {
  const { data } = await axios.get<Partial<NpcKnowledgeTags>>(`${ADMIN}/npcs/${npcId}/tags`);
  return {
    craft_topic_id: data.craft_topic_id ?? null,
    organization_topic_ids: Array.isArray(data.organization_topic_ids) ? data.organization_topic_ids : [],
  };
};

export const updateNpcKnowledgeTags = async (npcId: number, body: NpcKnowledgeTags): Promise<NpcKnowledgeTags> => {
  const { data } = await axios.put<Partial<NpcKnowledgeTags>>(`${ADMIN}/npcs/${npcId}/tags`, body);
  return {
    craft_topic_id: data.craft_topic_id ?? body.craft_topic_id,
    organization_topic_ids: Array.isArray(data.organization_topic_ids)
      ? data.organization_topic_ids
      : body.organization_topic_ids,
  };
};

export const fetchNpcKnowledgePreview = async (npcId: number, includeDrafts: boolean): Promise<NpcKnowledgePreview> =>
  (
    await axios.get<NpcKnowledgePreview>(`${ADMIN}/npcs/${npcId}/preview`, {
      params: { include_drafts: includeDrafts },
    })
  ).data;
