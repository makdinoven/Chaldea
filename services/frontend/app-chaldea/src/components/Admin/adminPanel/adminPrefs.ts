/**
 * FEAT-232 — per-admin preferences of the admin panel in localStorage: favorites, recently opened
 * sections, collapsed groups and the tiles/list view. One JSON entry per user id. Pure functions over a
 * Storage-like object, no runtime imports, so they can be checked outside the bundler.
 */

export type AdminView = 'tiles' | 'list';

export interface AdminPrefs {
  favorites: string[];
  /** Most recent first, at most RECENT_LIMIT */
  recents: string[];
  collapsed: string[];
  /** null = the user has not chosen; the page picks by screen width */
  view: AdminView | null;
}

export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export const RECENT_LIMIT = 5;
const STORAGE_PREFIX = 'chaldea.adminPanel.v1.';

export const emptyPrefs = (): AdminPrefs => ({ favorites: [], recents: [], collapsed: [], view: null });

export const prefsStorageKey = (userId: number): string => `${STORAGE_PREFIX}${userId}`;

const stringList = (value: unknown): string[] =>
  Array.isArray(value) ? Array.from(new Set(value.filter((v): v is string => typeof v === 'string'))) : [];

/** Never throws: a missing, broken or foreign entry reads as empty prefs. */
export const loadPrefs = (storage: KeyValueStorage, userId: number): AdminPrefs => {
  try {
    const raw = storage.getItem(prefsStorageKey(userId));
    if (!raw) return emptyPrefs();
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object') return emptyPrefs();
    const data = parsed as Record<string, unknown>;
    return {
      favorites: stringList(data.favorites),
      recents: stringList(data.recents).slice(0, RECENT_LIMIT),
      collapsed: stringList(data.collapsed),
      view: data.view === 'tiles' || data.view === 'list' ? data.view : null,
    };
  } catch {
    return emptyPrefs();
  }
};

/** Returns false when the storage refused the write (quota, private mode). */
export const savePrefs = (storage: KeyValueStorage, userId: number, prefs: AdminPrefs): boolean => {
  try {
    storage.setItem(prefsStorageKey(userId), JSON.stringify(prefs));
    return true;
  } catch {
    return false;
  }
};

const toggle = (list: string[], id: string): string[] =>
  list.includes(id) ? list.filter((x) => x !== id) : [...list, id];

export const toggleFavorite = (prefs: AdminPrefs, id: string): AdminPrefs => ({
  ...prefs, favorites: toggle(prefs.favorites, id),
});

export const toggleCollapsed = (prefs: AdminPrefs, groupId: string): AdminPrefs => ({
  ...prefs, collapsed: toggle(prefs.collapsed, groupId),
});

export const setView = (prefs: AdminPrefs, view: AdminView): AdminPrefs => ({ ...prefs, view });

/** Moves the id to the front, without duplicates, keeping the last RECENT_LIMIT. */
export const pushRecent = (prefs: AdminPrefs, id: string): AdminPrefs => ({
  ...prefs, recents: [id, ...prefs.recents.filter((x) => x !== id)].slice(0, RECENT_LIMIT),
});

/** Read-modify-write against the storage, so writers in different components never clobber each other. */
export const updatePrefs = (
  storage: KeyValueStorage,
  userId: number,
  change: (prefs: AdminPrefs) => AdminPrefs,
): { prefs: AdminPrefs; saved: boolean } => {
  const prefs = change(loadPrefs(storage, userId));
  return { prefs, saved: savePrefs(storage, userId, prefs) };
};

/** The view actually shown: the user's choice, else the compact list on narrow screens. */
export const effectiveView = (prefs: AdminPrefs, isNarrowScreen: boolean): AdminView =>
  prefs.view ?? (isNarrowScreen ? 'list' : 'tiles');
