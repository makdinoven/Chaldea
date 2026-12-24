import axios from "axios";
import type { AiReplyMark } from "../types/npcAi";

export const BASE_URL = import.meta.env.VITE_BASE_URL || "";

export const BASE_URL_DEFAULT = import.meta.env.VITE_BASE_URL_DEFAULT || "";

export const BASE_URL_BATTLES = import.meta.env.VITE_BASE_URL_BATTLES || "";

export const BASE_URL_AUTOBATTLES = import.meta.env.VITE_BASE_URL_AUTOBATTLES || "/autobattle";

/** A recent roleplay post enriched with its location, for the homepage
 * activity widget. Mirrors the backend `LatestPostResponse` schema. */
export interface LatestRoleplayPost {
  post_id: number;
  character_id: number;
  character_photo: string;
  character_title: string;
  character_title_rarity: string | null;
  character_level: number | null;
  character_name: string | null;
  user_id: number | null;
  user_nickname: string | null;
  content: string;
  length: number;
  created_at: string;
  likes_count: number;
  liked_by: number[];
  location_id: number;
  location_name: string;
  /** FEAT-246: set when the post is an NPC's AI-written reply (marked «Сгенерировано ИИ»). */
  ai_reply?: AiReplyMark | null;
}

/** Fetch the latest roleplay posts across all locations (newest first). */
export const getLatestRoleplayPosts = async (
  limit = 5,
): Promise<LatestRoleplayPost[]> => {
  const { data } = await axios.get<LatestRoleplayPost[]>(
    `${BASE_URL}/locations/posts/latest`,
    { params: { limit } },
  );
  return data;
};

/** FEAT-266: which authors the full feed shows — everyone, players only, or residents (NPCs) only. */
export type PostsFeedAuthor = 'all' | 'players' | 'npc';

/** FEAT-266: one page of GET /locations/posts/feed. `next_before_id` is the cursor for the next page. */
export interface PostsFeedPage {
  items: LatestRoleplayPost[];
  has_more: boolean;
  next_before_id: number | null;
}

/** FEAT-266: the full «Живая лента» — posts of the last `days` days (1–7), newest first, cursor-paged. */
export const getPostsFeed = async (params: {
  beforeId?: number | null;
  limit?: number;
  days?: number;
  author?: PostsFeedAuthor;
}): Promise<PostsFeedPage> => {
  const { data } = await axios.get<PostsFeedPage>(`${BASE_URL}/locations/posts/feed`, {
    params: {
      limit: params.limit ?? 20,
      days: params.days ?? 7,
      author: params.author ?? 'all',
      ...(params.beforeId ? { before_id: params.beforeId } : {}),
    },
  });
  return data;
};

/**
 * Режим автобоя конкретного участника. `participant_id` обязателен: до
 * 2026-09-20 сервис держал один режим на всех, и переключение одним игроком
 * меняло поведение у каждого, кто в этот момент воевал на автобое.
 */
export const postAutobattleMode = async (
  participantId: number,
  mode: string,
): Promise<{ ok: boolean; participant_id: number; mode: string }> => {
  const { data } = await axios.post(`${BASE_URL_AUTOBATTLES}/mode`, {
    participant_id: participantId,
    mode,
  });
  return data;
};

/** Оценка хода, сделанного автобоем: поднимает или опускает вес этих навыков. */
export const postAutobattleFeedback = async (
  participantId: number,
  skillIds: number[],
  liked: boolean,
): Promise<{ ok: boolean }> => {
  const { data } = await axios.post(`${BASE_URL_AUTOBATTLES}/feedback`, {
    participant_id: participantId,
    skill_ids: skillIds,
    liked,
  });
  return data;
};

export const postAutobattleSpeed = async (
  participantId: number,
  speed: "fast" | "slow",
): Promise<{ ok: boolean; participant_id: number; speed: string }> => {
  const { data } = await axios.post(`${BASE_URL_AUTOBATTLES}/speed`, {
    participant_id: participantId,
    speed,
  });
  return data;
};
