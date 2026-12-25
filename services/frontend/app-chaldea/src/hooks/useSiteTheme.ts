import { useEffect, useSyncExternalStore } from 'react';
import { getActiveSiteTheme, type ActiveSiteTheme, type SiteThemeSlug } from '../api/siteTheme';

/* FEAT-263 — the seasonal theme of the whole site.
   - The server schedule (GET /battle-pass/site-theme/active) is fetched on start, every 10 minutes and when the
     window regains focus, so a theme switches itself on and off at its start / end.
   - Preview: `?theme=winter` / `?theme=none` in any URL (kept in sessionStorage for the tab; `?theme=auto` drops
     it). Purely cosmetic, so it is open to everyone — the owner uses it before switching a theme on.
   - Decorative: a failed fetch applies no theme and only warns in the console. */

const REFRESH_MS = 10 * 60_000;
const PREVIEW_STORAGE_KEY = 'siteThemePreview';
const PREVIEW_PARAM = 'theme';
const KNOWN: readonly SiteThemeSlug[] = ['winter'];

/** 'none' = preview with no theme; null = no preview, the schedule rules */
type Preview = SiteThemeSlug | 'none' | null;

interface SiteThemeState {
  server: ActiveSiteTheme | null;
  preview: Preview;
}

export interface SiteTheme {
  /** The theme in effect on this page (preview first, then the schedule) */
  theme: SiteThemeSlug | null;
  isPreview: boolean;
  /** The live theme's end (ISO UTC) — null in a preview or with no theme */
  endsAt: string | null;
}

const readPreview = (): Preview => {
  try {
    const v = sessionStorage.getItem(PREVIEW_STORAGE_KEY);
    if (v === 'none' || (KNOWN as readonly string[]).includes(v ?? '')) return v as Preview;
  } catch {
    /* storage blocked: no preview */
  }
  return null;
};

let state: SiteThemeState = { server: null, preview: readPreview() };
let snapshot: SiteTheme = compute(state);
const listeners = new Set<() => void>();

function compute(s: SiteThemeState): SiteTheme {
  if (s.preview) {
    return { theme: s.preview === 'none' ? null : s.preview, isPreview: true, endsAt: null };
  }
  const theme = s.server?.theme && KNOWN.includes(s.server.theme) ? s.server.theme : null;
  return { theme, isPreview: false, endsAt: theme ? s.server?.ends_at ?? null : null };
}

const setState = (next: Partial<SiteThemeState>) => {
  state = { ...state, ...next };
  const computed = compute(state);
  if (computed.theme !== snapshot.theme || computed.isPreview !== snapshot.isPreview || computed.endsAt !== snapshot.endsAt) {
    snapshot = computed;
    listeners.forEach((l) => l());
  }
};

const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => listeners.delete(listener);
};

/** The theme in effect (for components that adapt to it, e.g. the New Year greeting). */
export const useSiteTheme = (): SiteTheme => useSyncExternalStore(subscribe, () => snapshot);

/** Reads `?theme=` from the current URL into the session preview. */
const applyPreviewParam = () => {
  const value = new URLSearchParams(window.location.search).get(PREVIEW_PARAM);
  if (value === null) return;
  try {
    if (value === 'auto') sessionStorage.removeItem(PREVIEW_STORAGE_KEY);
    else if (value === 'none' || (KNOWN as readonly string[]).includes(value)) {
      sessionStorage.setItem(PREVIEW_STORAGE_KEY, value);
    }
  } catch {
    /* storage blocked: the preview lasts for this page only */
  }
  if (value === 'auto') setState({ preview: null });
  else if (value === 'none' || (KNOWN as readonly string[]).includes(value)) setState({ preview: value as Preview });
};

const refresh = () =>
  getActiveSiteTheme()
    .then((server) => setState({ server }))
    .catch((err) => {
      console.warn('Site theme unavailable:', err);
      setState({ server: null });
    });

/** Mount once (App): keeps the schedule fresh and the `theme-<slug>` class on <html>. */
export const useSiteThemeSync = () => {
  const { theme } = useSiteTheme();

  useEffect(() => {
    applyPreviewParam();
    refresh();
    const id = window.setInterval(refresh, REFRESH_MS);
    const onFocus = () => refresh();
    window.addEventListener('focus', onFocus);
    return () => {
      window.clearInterval(id);
      window.removeEventListener('focus', onFocus);
    };
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    KNOWN.forEach((slug) => root.classList.toggle(`theme-${slug}`, slug === theme));
  }, [theme]);
};
