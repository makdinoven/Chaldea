import axios from 'axios';
import { BASE_URL } from './api';

/**
 * FEAT-267 — «Консультант» API (locations-service). Auth header comes from axiosSetup.
 * Player: ask / status / own history (login required). Admin: switch + daily limit, spend log.
 */
const LOCATIONS = `${BASE_URL}/locations`;
const PLAYER = `${LOCATIONS}/consultant`;
const ADMIN = `${LOCATIONS}/admin/consultant`;

/** The model call may take a while; the server gives up at 40 s. */
const ASK_TIMEOUT_MS = 60_000;

export const QUESTION_MIN = 3;
export const QUESTION_MAX = 500;

export type ConsultantSourceKind = 'archive' | 'technobook' | 'site' | 'roleplay';

export interface ConsultantSource {
  title: string;
  url: string;
  kind: ConsultantSourceKind | string;
}

export interface ConsultantAnswer {
  answer: string;
  sources: ConsultantSource[];
  remaining_today: number;
  /** false — nothing relevant was found, the question was not spent */
  counted: boolean;
}

export interface ConsultantStatus {
  enabled: boolean;
  daily_limit: number;
  used_today: number;
  remaining_today: number;
  next_reset_at: string;
  seconds_until_reset: number;
}

export interface ConsultantHistoryItem {
  id: number;
  question: string;
  answer: string;
  sources: ConsultantSource[];
  created_at: string | null;
}

export interface ConsultantAdminSettings {
  enabled: boolean;
  daily_limit: number;
  available: boolean;
  model: string;
  api_key_configured: boolean;
  fuse_tripped: boolean;
  questions_today: number;
  failed_today: number;
  cost_today_usd: string;
}

export interface ConsultantAdminSettingsUpdate {
  enabled?: boolean;
  daily_limit?: number;
}

export interface ConsultantAdminQuestion {
  id: number;
  user_id: number;
  question: string;
  status: 'pending' | 'done' | 'no_sources' | 'failed' | string;
  reason: string | null;
  model: string | null;
  input_tokens: number;
  output_tokens: number;
  cost_usd: string;
  created_at: string | null;
}

export const SOURCE_KIND_LABELS: Record<string, string> = {
  archive: 'Архив',
  technobook: 'Технобук',
  site: 'Правила сайта',
  roleplay: 'Правила ролевой',
};

/* ── Player ── */

export const askConsultant = async (question: string): Promise<ConsultantAnswer> =>
  (await axios.post<ConsultantAnswer>(`${PLAYER}/ask`, { question }, { timeout: ASK_TIMEOUT_MS })).data;

export const fetchConsultantStatus = async (): Promise<ConsultantStatus> =>
  (await axios.get<ConsultantStatus>(`${PLAYER}/status`)).data;

export const fetchConsultantHistory = async (limit = 20): Promise<ConsultantHistoryItem[]> =>
  (await axios.get<ConsultantHistoryItem[]>(`${PLAYER}/history`, { params: { limit } })).data;

/* ── Admin ── */

export const fetchConsultantAdminSettings = async (): Promise<ConsultantAdminSettings> =>
  (await axios.get<ConsultantAdminSettings>(`${ADMIN}/settings`)).data;

export const updateConsultantAdminSettings = async (
  payload: ConsultantAdminSettingsUpdate,
): Promise<ConsultantAdminSettings> =>
  (await axios.put<ConsultantAdminSettings>(`${ADMIN}/settings`, payload)).data;

export const fetchConsultantAdminQuestions = async (limit = 30): Promise<ConsultantAdminQuestion[]> =>
  (await axios.get<ConsultantAdminQuestion[]>(`${ADMIN}/questions`, { params: { limit } })).data;
