// The header search («ПОИСК»): a command palette over the whole site — sections, locations, player characters,
// guide and Archive articles. Mounted once by the header; opened by the header triggers, Ctrl+K / ⌘K or «/».
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { BookOpen, LayoutGrid, Loader2, MapPin, ScrollText, Search, User } from 'lucide-react';
import ModalShell from '../../ModalShell/ModalShell';
import { useAppSelector } from '../../../../redux/store';
import { selectPermissions, selectRole } from '../../../../redux/slices/userSlice';
import {
  SEARCH_MAX_LENGTH,
  SEARCH_MIN_LENGTH,
  searchArchive,
  searchCharacters,
  searchLocations,
  searchRules,
} from '../../../../api/siteSearch';
import { GUIDE_SECTIONS } from '../../../../constants/guideSections';
import { buildSiteSections, matchSections, normalizeSearch } from './siteSections';
import { closeSiteSearch, openSiteSearch, useSiteSearchOpen } from './siteSearchStore';

const DEBOUNCE_MS = 250;
const SECTIONS_LIMIT = 6;

type GroupKey = 'sections' | 'locations' | 'characters' | 'rules' | 'archive';
type RemoteKey = Exclude<GroupKey, 'sections'>;

interface ResultItem {
  key: string;
  label: string;
  hint: string;
  path: string;
  image?: string | null;
}

interface GroupState {
  loading: boolean;
  error: string | null;
  items: ResultItem[];
}

const GROUPS: { key: GroupKey; title: string; icon: ReactNode }[] = [
  { key: 'sections', title: 'Разделы', icon: <LayoutGrid size={16} strokeWidth={1.8} /> },
  { key: 'locations', title: 'Локации', icon: <MapPin size={16} strokeWidth={1.8} /> },
  { key: 'characters', title: 'Персонажи', icon: <User size={16} strokeWidth={1.8} /> },
  { key: 'rules', title: 'Руководство', icon: <BookOpen size={16} strokeWidth={1.8} /> },
  { key: 'archive', title: 'Архив', icon: <ScrollText size={16} strokeWidth={1.8} /> },
];

const REMOTE_KEYS: RemoteKey[] = ['locations', 'characters', 'rules', 'archive'];

const EMPTY_GROUP: GroupState = { loading: false, error: null, items: [] };
const idleRemote = (): Record<RemoteKey, GroupState> => ({
  locations: EMPTY_GROUP,
  characters: EMPTY_GROUP,
  rules: EMPTY_GROUP,
  archive: EMPTY_GROUP,
});

const joinHint = (...parts: (string | null | undefined)[]): string => parts.filter(Boolean).join(' · ');

const guideLabel = (slug: string): string => GUIDE_SECTIONS.find((s) => s.slug === slug)?.label ?? 'Руководство';

/** One remote group: the request and how its hits become rows. */
const REMOTE_FETCHERS: Record<RemoteKey, (q: string, signal: AbortSignal) => Promise<ResultItem[]>> = {
  locations: async (q, signal) =>
    (await searchLocations(q, signal)).map((hit) => ({
      key: `location-${hit.id}`,
      label: hit.name,
      hint: joinHint(hit.region_name, hit.country_name) || 'Локация',
      path: `/location/${hit.id}`,
      image: hit.image_url,
    })),
  characters: async (q, signal) =>
    (await searchCharacters(q, signal)).map((hit) => ({
      key: `character-${hit.id}`,
      label: hit.name,
      hint: joinHint(hit.subrace_name ?? hit.race_name, hit.class_name, hit.level ? `${hit.level} ур.` : null),
      path: `/characters/list?character=${hit.id}`,
      image: hit.avatar,
    })),
  rules: async (q, signal) =>
    (await searchRules(q, signal)).map((hit) => ({
      key: `rule-${hit.id}`,
      label: hit.title,
      hint: guideLabel(hit.section),
      path: `/guide/${hit.section}/${hit.id}`,
    })),
  archive: async (q) =>
    (await searchArchive(q)).map((hit) => ({
      key: `archive-${hit.slug}`,
      label: hit.title,
      hint: hit.summary || 'Статья Архива',
      path: `/archive/${hit.slug}`,
    })),
};

/** Is the key press aimed at a text field (so «/» must type, not open the search)? */
const isTypingTarget = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
};

const SiteSearchPalette = () => {
  const open = useSiteSearchOpen();
  const navigate = useNavigate();
  const location = useLocation();
  const userId = useAppSelector((state) => state.user.id);
  const role = useAppSelector(selectRole);
  const permissions = useAppSelector(selectPermissions);

  const [query, setQuery] = useState('');
  const [remote, setRemote] = useState<Record<RemoteKey, GroupState>>(idleRemote);
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

  // Global shortcuts: Ctrl+K / ⌘K anywhere, «/» outside text fields.
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === 'k') {
        event.preventDefault();
        openSiteSearch();
        return;
      }
      if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.altKey && !isTypingTarget(event.target)) {
        event.preventDefault();
        openSiteSearch();
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, []);

  // Leaving the page closes the palette.
  useEffect(() => {
    closeSiteSearch();
  }, [location.pathname, location.search]);

  // A fresh palette every time it opens.
  useEffect(() => {
    if (!open) return;
    setQuery('');
    setRemote(idleRemote());
    setActiveIndex(0);
    const timer = window.setTimeout(() => inputRef.current?.focus(), 50);
    return () => window.clearTimeout(timer);
  }, [open]);

  const normalized = normalizeSearch(query);
  // The servers get the user's own spelling (only trimmed): their collation already ignores case.
  const remoteQuery = query.replace(/\s+/g, ' ').trim();
  const ready = remoteQuery.length >= SEARCH_MIN_LENGTH;

  // Debounced remote search; a newer query aborts the older requests.
  useEffect(() => {
    if (!open || !ready) {
      setRemote(idleRemote());
      return undefined;
    }
    setRemote({
      locations: { ...EMPTY_GROUP, loading: true },
      characters: { ...EMPTY_GROUP, loading: true },
      rules: { ...EMPTY_GROUP, loading: true },
      archive: { ...EMPTY_GROUP, loading: true },
    });
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      REMOTE_KEYS.forEach((key) => {
        REMOTE_FETCHERS[key](remoteQuery, controller.signal)
          .then((items) => {
            if (controller.signal.aborted) return;
            setRemote((prev) => ({ ...prev, [key]: { loading: false, error: null, items } }));
          })
          .catch((error: unknown) => {
            if (controller.signal.aborted) return;
            const message = error instanceof Error ? error.message : 'Не удалось выполнить поиск';
            setRemote((prev) => ({ ...prev, [key]: { loading: false, error: message, items: [] } }));
          });
      });
    }, DEBOUNCE_MS);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [open, ready, remoteQuery]);

  const sections = useMemo(
    () => buildSiteSections(userId !== null, role, permissions),
    [userId, role, permissions],
  );

  const groups = useMemo(() => {
    const sectionItems: ResultItem[] = ready
      ? matchSections(sections, normalized, SECTIONS_LIMIT).map((s) => ({
          key: `section-${s.key}`,
          label: s.label,
          hint: s.hint,
          path: s.path,
        }))
      : [];
    const byKey: Record<GroupKey, GroupState> = {
      sections: { loading: false, error: null, items: sectionItems },
      ...remote,
    };
    return GROUPS.map((group) => ({ ...group, state: byKey[group.key] }));
  }, [ready, sections, normalized, remote]);

  const flatItems = useMemo(() => groups.flatMap((g) => g.state.items), [groups]);
  const anyLoading = groups.some((g) => g.state.loading);
  const anyError = groups.some((g) => g.state.error);

  useEffect(() => {
    setActiveIndex(0);
  }, [normalized]);

  useEffect(() => {
    if (activeIndex >= flatItems.length) setActiveIndex(0);
  }, [activeIndex, flatItems.length]);

  // Keep the keyboard selection in view.
  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-result-index="${activeIndex}"]`)
      ?.scrollIntoView({ block: 'nearest' });
  }, [activeIndex]);

  const go = useCallback(
    (item: ResultItem) => {
      closeSiteSearch();
      navigate(item.path);
    },
    [navigate],
  );

  const handleKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (flatItems.length === 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveIndex((i) => (i + 1) % flatItems.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveIndex((i) => (i - 1 + flatItems.length) % flatItems.length);
    } else if (event.key === 'Enter') {
      event.preventDefault();
      const item = flatItems[activeIndex];
      if (item) go(item);
    }
  };

  let runningIndex = 0;

  return (
    <ModalShell
      open={open}
      onClose={closeSiteSearch}
      title="Поиск по сайту"
      icon={<Search size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      size="md"
      bodyClassName="p-0 flex flex-col"
    >
      <div className="shrink-0 px-4 sm:px-5 pt-4 pb-3">
        <div className="flex items-center gap-2 border-b border-white/30 focus-within:border-site-blue pb-1.5 transition-colors duration-200 ease-site">
          <Search size={18} strokeWidth={2} className="text-white/60 shrink-0" />
          <input
            ref={inputRef}
            type="text"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={handleKeyDown}
            maxLength={SEARCH_MAX_LENGTH}
            placeholder="Локация, персонаж, раздел…"
            aria-label="Поиск по сайту"
            role="combobox"
            aria-expanded={flatItems.length > 0}
            aria-controls="site-search-results"
            aria-activedescendant={flatItems.length > 0 ? `site-search-item-${activeIndex}` : undefined}
            autoComplete="off"
            spellCheck={false}
            className="flex-1 min-w-0 bg-transparent text-base text-white placeholder-white/40 outline-none"
          />
          {anyLoading && <Loader2 size={16} className="text-white/50 shrink-0 animate-spin" aria-hidden />}
        </div>
      </div>

      <div
        ref={listRef}
        id="site-search-results"
        role="listbox"
        aria-label="Результаты поиска"
        className="h-[min(60dvh,440px)] overflow-y-auto gold-scrollbar px-2 sm:px-3 pb-3"
      >
        {!ready && (
          <p className="px-3 py-6 text-sm text-white/50 text-center">
            Введите хотя бы {SEARCH_MIN_LENGTH} символа — найдём разделы, локации, персонажей и статьи.
          </p>
        )}

        {ready &&
          groups.map((group) => {
            const { state } = group;
            if (state.items.length === 0 && !state.error) return null;
            return (
              <div key={group.key} className="pt-2" role="group" aria-label={group.title}>
                <div className="flex items-center gap-2 px-3 py-1.5 text-gold text-xs font-medium uppercase tracking-[0.12em]">
                  {group.icon}
                  <span>{group.title}</span>
                </div>
                {state.error && <p className="px-3 py-1.5 text-sm text-site-red">{state.error}</p>}
                {state.items.map((item) => {
                  const index = runningIndex;
                  runningIndex += 1;
                  const active = index === activeIndex;
                  return (
                    <button
                      key={item.key}
                      id={`site-search-item-${index}`}
                      data-result-index={index}
                      type="button"
                      role="option"
                      aria-selected={active}
                      onMouseMove={() => setActiveIndex(index)}
                      onClick={() => go(item)}
                      className={`w-full flex items-center gap-3 px-3 py-2 rounded-card text-left transition-colors duration-200 ease-site ${
                        active ? 'bg-white/[0.07]' : 'bg-transparent'
                      }`}
                    >
                      {item.image !== undefined && (
                        <span className="w-9 h-9 shrink-0 rounded-full overflow-hidden border border-gold/30 bg-white/5 flex items-center justify-center text-white/40">
                          {item.image ? (
                            <img src={item.image} alt="" loading="lazy" className="w-full h-full object-cover" />
                          ) : (
                            group.icon
                          )}
                        </span>
                      )}
                      <span className="min-w-0 flex-1">
                        <span
                          className={`block truncate text-sm font-medium transition-colors duration-200 ease-site ${
                            active ? 'text-site-blue' : 'text-white'
                          }`}
                        >
                          {item.label}
                        </span>
                        {item.hint && <span className="block truncate text-xs text-white/50">{item.hint}</span>}
                      </span>
                    </button>
                  );
                })}
              </div>
            );
          })}

        {ready && !anyLoading && !anyError && flatItems.length === 0 && (
          <p className="px-3 py-6 text-sm text-white/50 text-center">Ничего не найдено</p>
        )}
      </div>

      <div className="hidden sm:flex shrink-0 items-center justify-end gap-4 px-5 py-2.5 border-t border-white/10 text-[11px] text-white/40">
        <span>↑ ↓ — выбрать</span>
        <span>Enter — открыть</span>
        <span>Esc — закрыть</span>
        <span>Ctrl+K или / — поиск</span>
      </div>
    </ModalShell>
  );
};

export default SiteSearchPalette;
