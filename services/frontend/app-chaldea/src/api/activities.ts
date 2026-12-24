import axios from 'axios';

/* FEAT-265 — «Карты Таро» and the login calendar (battle-pass-service, «Активности»). */

export type ActivityPrizeKind = 'item' | 'marks';

export interface ActivityItemFields {
  item_id: number | null;
  item_name: string | null;
  item_image: string | null;
  item_rarity: string | null;
  item_type: string | null;
}

export interface ActivityReward extends ActivityItemFields {
  kind: ActivityPrizeKind;
  quantity: number;
  marks: number;
}

interface ResetFields {
  next_reset_at: string;
  seconds_until_reset: number;
}

/* ── «Карты Таро» ── */

export type TarotRewardKind = 'item' | 'active_xp' | 'marks' | 'donate_coins';

export interface TarotReward extends ActivityItemFields {
  kind: TarotRewardKind;
  /** Item quantity for `item`, otherwise the amount of XP / marks / donate coins. */
  amount: number;
}

export interface TarotPicked {
  position: number;
  card_id: number;
  numeral: string;
  name: string | null;
  image_url: string | null;
  rewards: TarotReward[];
  character_id: number | null;
  character_name: string | null;
  /** Picked, but the rewards are still being delivered (a retry is allowed). */
  pending: boolean;
}

export interface TarotStatus extends ResetFields {
  configured: boolean;
  /** Number of face-down cards; the faces are never sent before the pick. */
  positions: number;
  back_image_url: string | null;
  can_pick: boolean;
  reason: string | null;
  picked: TarotPicked | null;
  day_key: string;
  character_id: number | null;
  character_name: string | null;
}

export interface TarotPickResult extends ResetFields {
  card: TarotPicked;
  retried: boolean;
}

export type CalendarSlotState = 'claimed' | 'pending' | 'available' | 'upcoming';

export interface CalendarSlot extends ActivityItemFields {
  slot: number;
  quantity: number;
  marks: number;
  /** Drawn bigger on the player page; defaults 5/10/15/20, the admin can toggle any day. */
  is_milestone: boolean;
  state: CalendarSlotState | null;
}

export interface CalendarTheme {
  title: string | null;
  flavor: string | null;
  image_url: string | null;
}

export interface CalendarStatus extends ResetFields {
  month_key: string;
  day_key: string;
  configured: boolean;
  theme: CalendarTheme | null;
  total_slots: number;
  slots: CalendarSlot[];
  claimed_count: number;
  next_slot: number | null;
  can_claim: boolean;
  reason: string | null;
  claimed_today: boolean;
  days_left_in_month: number;
  character_id: number | null;
  character_name: string | null;
}

export interface CalendarClaimResult extends ResetFields {
  slot: number;
  month_key: string;
  reward: ActivityReward;
  claimed_count: number;
  character_id: number;
  character_name: string | null;
}

/* ── Player ── */

export const getTarotStatus = () =>
  axios.get<TarotStatus>('/battle-pass/activities/tarot').then((r) => r.data);

export const pickTarotCard = (position: number) =>
  axios.post<TarotPickResult>('/battle-pass/activities/tarot/pick', { position }).then((r) => r.data);

export const getCalendarStatus = () =>
  axios.get<CalendarStatus>('/battle-pass/activities/calendar').then((r) => r.data);

/** /home hero hints: one call for the three «something waits today» flags. */
export interface DailyHints {
  calendar_available: boolean;
  tarot_available: boolean;
  battle_pass_claimable: boolean;
}

export const getDailyHints = () =>
  axios.get<DailyHints>('/battle-pass/activities/daily-hints').then((r) => r.data);

export const claimCalendar = () =>
  axios.post<CalendarClaimResult>('/battle-pass/activities/calendar/claim').then((r) => r.data);

/* ── Admin ── */

export interface TarotRewardPayload {
  kind: TarotRewardKind;
  item_id?: number | null;
  amount: number;
}

export interface TarotCardPayload {
  name: string;
  weight: number;
  image_url: string | null;
  rewards: TarotRewardPayload[];
}

export interface AdminTarotCard {
  id: number;
  numeral: string;
  name: string;
  weight: number;
  image_url: string | null;
  rewards: TarotReward[];
}

export interface AdminTarot {
  back_image_url: string | null;
  hand_size: number;
  eligible_count: number;
  cards: AdminTarotCard[];
}

export interface CalendarSlotPayload {
  slot: number;
  item_id: number | null;
  quantity: number;
  marks: number;
  is_milestone: boolean;
}

export interface AdminCalendar {
  month_key: string;
  previous_month_key: string;
  slots: CalendarSlot[];
  theme: CalendarTheme | null;
}

const ADMIN = '/battle-pass/admin/activities';

export const adminGetTarot = () => axios.get<AdminTarot>(`${ADMIN}/tarot`).then((r) => r.data);

export const adminUpdateTarotCard = (id: number, payload: TarotCardPayload) =>
  axios.put<AdminTarotCard>(`${ADMIN}/tarot/cards/${id}`, payload).then((r) => r.data);

export const adminSetTarotBack = (imageUrl: string | null) =>
  axios.put<{ back_image_url: string | null }>(`${ADMIN}/tarot/back`, { image_url: imageUrl }).then((r) => r.data);

/** Uploads a face (`card_id` 0..21) or the card back to S3 via photo-service; returns the URL to save. */
export const uploadTarotImage = async (file: File, kind: 'face' | 'back', cardId?: number): Promise<string> => {
  const form = new FormData();
  form.append('file', file);
  form.append('kind', kind);
  if (kind === 'face' && cardId !== undefined) form.append('card_id', String(cardId));
  const { data } = await axios.post<{ image_url: string }>('/photo/upload_tarot_image', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return data.image_url;
};

export const adminGetCalendar = (monthKey: string) =>
  axios.get<AdminCalendar>(`${ADMIN}/calendar/${monthKey}`).then((r) => r.data);

export const adminPutCalendar = (monthKey: string, slots: CalendarSlotPayload[]) =>
  axios.put<AdminCalendar>(`${ADMIN}/calendar/${monthKey}`, { slots }).then((r) => r.data);

export const adminPutCalendarTheme = (monthKey: string, theme: CalendarTheme) =>
  axios.put<{ month_key: string; theme: CalendarTheme | null }>(`${ADMIN}/calendar/${monthKey}/theme`, theme)
    .then((r) => r.data);

/** Uploads a month-theme illustration via photo-service (`calendar_images/`); returns the URL to save. */
export const uploadCalendarImage = async (file: File): Promise<string> => {
  const form = new FormData();
  form.append('file', file);
  const { data } = await axios.post<{ image_url: string }>('/photo/upload_calendar_image', form, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return data.image_url;
};

export const adminCopyPreviousCalendar = (monthKey: string) =>
  axios.post<AdminCalendar>(`${ADMIN}/calendar/${monthKey}/copy-previous`).then((r) => r.data);

/* ── Constants mirrored from the backend (activities.py) ── */

export const CALENDAR_SLOTS = 20;
export const CALENDAR_DEFAULT_MILESTONES = [5, 10, 15, 20];
export const THEME_TITLE_MAX = 64;
export const THEME_FLAVOR_MAX = 200;
export const TAROT_HAND = 6;
export const TAROT_MAX_REWARDS = 10;
export const TAROT_MAX_WEIGHT = 1_000_000;
export const TAROT_MAX_AMOUNT: Record<TarotRewardKind, number> = {
  item: 99,
  active_xp: 100_000,
  marks: 100_000,
  donate_coins: 10_000,
};
export const CALENDAR_MAX_MARKS = 1000;
export const MAX_ITEM_QUANTITY = 99;

/** Placeholder name of the future premium-shop currency; the single place to rename it. */
export const DONATE_COINS_LABEL = 'Донат-монеты';
