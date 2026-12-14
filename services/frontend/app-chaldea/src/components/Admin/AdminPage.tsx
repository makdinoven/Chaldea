import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { KeyboardEvent as ReactKeyboardEvent } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import toast from 'react-hot-toast';
import { useAppSelector } from '../../redux/store';
import { selectPermissions, selectRole } from '../../redux/slices/userSlice';
import { ADMIN_GROUPS, ADMIN_SECTIONS, isSectionVisible } from './adminPanel/adminSections';
import type { AdminSection } from './adminPanel/adminSections';
import { searchSections } from './adminPanel/adminSearch';
import {
  effectiveView,
  emptyPrefs,
  loadPrefs,
  setView,
  toggleCollapsed,
  toggleFavorite,
  updatePrefs,
} from './adminPanel/adminPrefs';
import type { AdminPrefs, AdminView } from './adminPanel/adminPrefs';
import { useAdminCounters } from './adminPanel/useAdminCounters';
import type { AdminCounters } from './adminPanel/useAdminCounters';
import AdminSectionCard, { CounterBadge } from './adminPanel/AdminSectionCard';

/** Below Tailwind's `sm` the compact list is the default view. */
const NARROW_SCREEN_QUERY = '(max-width: 639px)';

const useIsNarrowScreen = (): boolean => {
  const [narrow, setNarrow] = useState(() => window.matchMedia(NARROW_SCREEN_QUERY).matches);
  useEffect(() => {
    const media = window.matchMedia(NARROW_SCREEN_QUERY);
    const onChange = (e: MediaQueryListEvent) => setNarrow(e.matches);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, []);
  return narrow;
};

const isTypingTarget = (target: EventTarget | null): boolean => {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
};

const resultDomId = (id: string) => `admin-search-result-${id}`;

interface SectionGridProps {
  sections: AdminSection[];
  view: AdminView;
  counters: AdminCounters;
  favorites: string[];
  onToggleFavorite: (id: string) => void;
  activeId?: string;
  withDomIds?: boolean;
}

const SectionGrid = ({
  sections, view, counters, favorites, onToggleFavorite, activeId, withDomIds = false,
}: SectionGridProps) => (
  <div
    className={view === 'tiles'
      ? 'grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3 sm:gap-4'
      : 'grid grid-cols-1 lg:grid-cols-2 gap-x-4 gap-y-1'}
  >
    {sections.map((section) => (
      <AdminSectionCard
        key={section.id}
        section={section}
        view={view}
        counter={section.counter ? counters[section.counter] : undefined}
        isFavorite={favorites.includes(section.id)}
        onToggleFavorite={onToggleFavorite}
        active={section.id === activeId}
        domId={withDomIds ? resultDomId(section.id) : undefined}
      />
    ))}
  </div>
);

const AdminPage = () => {
  const navigate = useNavigate();
  const role = useAppSelector(selectRole);
  const permissions = useAppSelector(selectPermissions);
  const userId = useAppSelector((state) => state.user.id) as number | null;
  const counters = useAdminCounters(role, permissions);
  const isNarrow = useIsNarrowScreen();

  const [prefs, setPrefs] = useState<AdminPrefs>(() =>
    userId !== null ? loadPrefs(window.localStorage, userId) : emptyPrefs());
  useEffect(() => {
    setPrefs(userId !== null ? loadPrefs(window.localStorage, userId) : emptyPrefs());
  }, [userId]);

  const changePrefs = useCallback((change: (p: AdminPrefs) => AdminPrefs) => {
    if (userId === null) {
      setPrefs((p) => change(p));
      return;
    }
    const { prefs: next, saved } = updatePrefs(window.localStorage, userId, change);
    setPrefs(next);
    if (!saved) toast.error('Не удалось сохранить настройки панели в браузере');
  }, [userId]);

  const onToggleFavorite = useCallback((id: string) => changePrefs((p) => toggleFavorite(p, id)), [changePrefs]);

  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const searchRef = useRef<HTMLInputElement>(null);

  const visibleSections = useMemo(
    () => ADMIN_SECTIONS.filter((s) => isSectionVisible(s, role, permissions)),
    [role, permissions],
  );
  const byId = useMemo(() => new Map(visibleSections.map((s) => [s.id, s])), [visibleSections]);
  const results = useMemo(() => searchSections(visibleSections, query), [visibleSections, query]);
  const searching = query.trim().length > 0;
  const activeResult = results[Math.min(activeIndex, results.length - 1)];

  useEffect(() => setActiveIndex(0), [query]);

  useEffect(() => {
    if (activeResult) document.getElementById(resultDomId(activeResult.id))?.scrollIntoView({ block: 'nearest' });
  }, [activeResult]);

  // «/» focuses the search, unless the user is typing somewhere
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey || isTypingTarget(e.target)) return;
      e.preventDefault();
      searchRef.current?.focus();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, []);

  const onSearchKeyDown = (e: ReactKeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') {
      e.preventDefault();
      if (query) setQuery('');
      else searchRef.current?.blur();
    } else if (e.key === 'ArrowDown' && results.length > 0) {
      e.preventDefault();
      setActiveIndex((i) => (Math.min(i, results.length - 1) + 1) % results.length);
    } else if (e.key === 'ArrowUp' && results.length > 0) {
      e.preventDefault();
      setActiveIndex((i) => (Math.min(i, results.length - 1) - 1 + results.length) % results.length);
    } else if (e.key === 'Enter' && activeResult) {
      e.preventDefault();
      navigate(activeResult.route);
    }
  };

  const view = effectiveView(prefs, isNarrow);
  const favorites = prefs.favorites.map((id) => byId.get(id)).filter((s): s is AdminSection => !!s);
  const recents = prefs.recents.map((id) => byId.get(id)).filter((s): s is AdminSection => !!s);
  const groups = ADMIN_GROUPS
    .map((group) => ({ group, sections: visibleSections.filter((s) => s.group === group.id) }))
    .filter((g) => g.sections.length > 0);
  const failedCounters = Object.values(counters).filter((c) => c?.error).length;

  if (visibleSections.length === 0) {
    return (
      <div className="w-full max-w-container mx-auto">
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em] mb-8">Админ-панель</h1>
        <p className="text-white/60 text-base">У вас нет доступа к модулям администрирования</p>
      </div>
    );
  }

  return (
    <div className="w-full max-w-container mx-auto">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-4 sm:mb-6">
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em]">
          Админ-панель
        </h1>
        {/* Same dark surface as the tiles; the active option takes the design system's gold chip state */}
        <div className="flex gap-1 p-1 rounded-full bg-black/50 backdrop-blur-md" role="group" aria-label="Вид разделов">
          {(['tiles', 'list'] as AdminView[]).map((v) => (
            <button
              key={v}
              type="button"
              onClick={() => changePrefs((p) => setView(p, v))}
              aria-pressed={view === v}
              className={`rounded-full px-4 py-2 min-h-[36px] text-xs font-medium transition-colors duration-200 ease-site focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-gold/60 ${
                view === v
                  ? 'chip-outline chip-outline-active'
                  : 'border border-transparent text-white/70 hover:text-white hover:bg-white/10'
              }`}
            >
              {v === 'tiles' ? '▦ Плитки' : '☰ Список'}
            </button>
          ))}
        </div>
      </div>

      <div className="relative mb-6">
        <input
          ref={searchRef}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onSearchKeyDown}
          placeholder="Найти раздел…"
          aria-label="Найти раздел админ-панели"
          autoComplete="off"
          className="input-underline pr-10"
        />
        <kbd
          className="hidden sm:flex absolute right-2 top-1/2 -translate-y-1/2 items-center justify-center w-6 h-6 rounded border border-white/20 text-white/40 text-xs pointer-events-none"
          title="Нажмите «/», чтобы перейти к поиску"
        >
          /
        </kbd>
      </div>

      {failedCounters > 0 && (
        <p className="text-site-red/80 text-xs mb-4">
          Часть счётчиков не загрузилась — значок «!» на плитке, подробности в подсказке.
        </p>
      )}

      {searching ? (
        <section aria-label="Результаты поиска">
          {results.length === 0 ? (
            <p className="text-white/60 text-sm">Ничего не найдено</p>
          ) : (
            <>
              <p className="text-white/40 text-xs mb-3 hidden sm:block">
                ↑ ↓ — выбрать, Enter — открыть, Esc — очистить
              </p>
              <SectionGrid
                sections={results}
                view={view}
                counters={counters}
                favorites={prefs.favorites}
                onToggleFavorite={onToggleFavorite}
                activeId={activeResult?.id}
                withDomIds
              />
            </>
          )}
        </section>
      ) : (
        <div className="flex flex-col gap-6 sm:gap-8">
          {favorites.length > 0 && (
            <section aria-label="Избранное">
              <h2 className="gold-text text-lg sm:text-xl font-semibold uppercase tracking-[0.06em] mb-3">★ Избранное</h2>
              <SectionGrid
                sections={favorites}
                view={view}
                counters={counters}
                favorites={prefs.favorites}
                onToggleFavorite={onToggleFavorite}
              />
            </section>
          )}

          {recents.length > 0 && (
            <section aria-label="Недавние" className="flex flex-wrap items-center gap-2">
              <span className="text-white/50 text-xs uppercase tracking-[0.06em] mr-1">🕘 Недавние:</span>
              {recents.map((s) => (
                <Link
                  key={s.id}
                  to={s.route}
                  className="chip-outline rounded-full px-3 py-1.5 text-xs font-medium inline-flex items-center gap-1.5"
                >
                  <span aria-hidden="true">{s.icon}</span>
                  {s.label}
                </Link>
              ))}
            </section>
          )}

          {groups.map(({ group, sections }) => {
            const collapsed = prefs.collapsed.includes(group.id);
            const waiting = sections.reduce((sum, s) => sum + ((s.counter && counters[s.counter]?.value) || 0), 0);
            return (
              <section key={group.id} aria-label={group.label}>
                <button
                  type="button"
                  onClick={() => changePrefs((p) => toggleCollapsed(p, group.id))}
                  aria-expanded={!collapsed}
                  className="w-full flex items-center gap-2 py-2 mb-2 text-left border-b border-white/10 hover:border-white/30 transition-colors duration-200 ease-site"
                >
                  <span className="text-lg leading-none" aria-hidden="true">{group.icon}</span>
                  <h2 className="gold-text text-lg sm:text-xl font-semibold uppercase tracking-[0.06em]">{group.label}</h2>
                  <span className="text-white/40 text-sm">{sections.length}</span>
                  {collapsed && waiting > 0 && (
                    <CounterBadge counter={{ value: waiting, error: null, hint: 'Ждут внимания в свёрнутой группе' }} />
                  )}
                  <span
                    className={`ml-auto text-white/50 text-sm transition-transform duration-200 ease-site ${collapsed ? '-rotate-90' : ''}`}
                    aria-hidden="true"
                  >
                    ▾
                  </span>
                </button>
                {!collapsed && (
                  <SectionGrid
                    sections={sections}
                    view={view}
                    counters={counters}
                    favorites={prefs.favorites}
                    onToggleFavorite={onToggleFavorite}
                  />
                )}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
};

export default AdminPage;
