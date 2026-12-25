import axios from 'axios';

/* FEAT-263 — seasonal site themes (battle-pass-service): the live theme, the theme gift, the admin schedule. */

export type SiteThemeSlug = 'winter';

export interface ActiveSiteTheme {
  theme: SiteThemeSlug | null;
  /** ISO UTC ("…Z"), null without a live theme */
  starts_at: string | null;
  ends_at: string | null;
}

export const getActiveSiteTheme = () =>
  axios.get<ActiveSiteTheme>('/battle-pass/site-theme/active').then((r) => r.data);

/* ── «Зимний свёрток» ── */

export interface ThemeGiftStatus {
  theme: SiteThemeSlug | null;
  theme_id: number | null;
  has_gift: boolean;
  available: boolean;
  claimed: boolean;
  reason: string | null;
  character_id: number | null;
}

export interface ThemeGiftContents {
  title_id: number | null;
  title_name: string | null;
  title_rarity: string | null;
  item_id: number | null;
  item_name: string | null;
  item_image: string | null;
  item_rarity: string | null;
  quantity: number;
  marks: number;
}

export interface ThemeGiftClaimResult {
  theme: SiteThemeSlug;
  theme_id: number;
  character_id: number;
  character_name: string | null;
  contents: ThemeGiftContents;
}

export const getThemeGift = () =>
  axios.get<ThemeGiftStatus>('/battle-pass/activities/gift').then((r) => r.data);

export const claimThemeGift = () =>
  axios.post<ThemeGiftClaimResult>('/battle-pass/activities/gift/claim').then((r) => r.data);

/* ── Admin (themes:manage — Admin only) ── */

export type SiteThemeState = 'off' | 'upcoming' | 'active' | 'ended';

export interface SiteThemeAdmin {
  id: number;
  slug: SiteThemeSlug;
  name: string;
  enabled: boolean;
  starts_at: string;
  ends_at: string;
  /** Kyiv wall-clock time, "YYYY-MM-DDTHH:MM" (the value of a datetime-local input) */
  starts_at_kyiv: string;
  ends_at_kyiv: string;
  state: SiteThemeState;
  gift_title_id: number | null;
  gift_title_name: string | null;
  gift_item_id: number | null;
  gift_item_name: string | null;
  gift_item_image: string | null;
  gift_item_quantity: number;
  gift_marks: number;
  has_gift: boolean;
  claims_granted: number;
  claims_pending: number;
}

export interface SiteThemeAdminList {
  themes: SiteThemeAdmin[];
  known_slugs: { slug: SiteThemeSlug; label: string }[];
}

export interface SiteThemeForm {
  slug: SiteThemeSlug;
  name: string;
  enabled: boolean;
  starts_at_kyiv: string;
  ends_at_kyiv: string;
  gift_title_id: number | null;
  gift_item_id: number | null;
  gift_item_quantity: number;
  gift_marks: number;
}

export const GIFT_MAX_QUANTITY = 99;
export const GIFT_MAX_MARKS = 100_000;
export const THEME_NAME_MAX = 64;

export const adminListSiteThemes = () =>
  axios.get<SiteThemeAdminList>('/battle-pass/admin/site-themes').then((r) => r.data);

export const adminCreateSiteTheme = (form: SiteThemeForm) =>
  axios.post<SiteThemeAdmin>('/battle-pass/admin/site-themes', form).then((r) => r.data);

export const adminUpdateSiteTheme = (id: number, form: SiteThemeForm) =>
  axios.put<SiteThemeAdmin>(`/battle-pass/admin/site-themes/${id}`, form).then((r) => r.data);

export const adminDeleteSiteTheme = (id: number) =>
  axios.delete(`/battle-pass/admin/site-themes/${id}`).then(() => undefined);
