// FEAT-151/166 — «Рецепты» panel of the Craft tab.
// FEAT-279: a recipe menu. Categories (from the result item) on the left on
// desktop / as a chip strip on mobile, with «Все» and «Избранное» on top.
// One row = one base item, the columns are the qualities
// обычное → тонкой → мастерской → безупречной; a quality that is not learned
// leaves its cell empty so the columns never shift. Desktop shows full cards
// in the cells; narrower screens show squares that open the card in a modal.
// Unlearned recipes are never in the list (the API returns learned ones only).
import { useEffect, useMemo, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { BookOpen, Hammer, Star } from 'lucide-react';
import type { Recipe } from '../../../types/professions';
import PanelShell, { PANEL_DESKTOP_HEIGHT_CLASS } from '../PanelShell';
import PanelCounter from '../shared/PanelCounter';
import PanelToolbar from '../shared/PanelToolbar';
import PanelScrollArea from '../shared/PanelScrollArea';
import FilterChips from '../shared/FilterChips';
import type { FilterChipItem } from '../shared/FilterChips';
import SectionHeader from '../shared/SectionHeader';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import RecipeCard from './RecipeCard';
import RecipeSquare from './RecipeSquare';
import RecipeDetailModal from './RecipeDetailModal';
import useRecipeFavorites from './useRecipeFavorites';
import useRegionDirectory from '../../../hooks/useRegionDirectory';
import {
  QUALITY_ABBR,
  QUALITY_LABELS,
  QUALITY_RARITY,
  QUALITY_SHORT_LABELS,
  QUALITY_TIERS,
  buildRows,
  categoryLabel,
  compareCategories,
  compareRegionGroups,
  compareRows,
  craftableCount,
  qualityTier,
  recipeMatches,
  regionGroupOf,
  REGION_GROUPED_CATEGORIES,
} from './recipeMenu';
import type { QualityTier, RecipeRow, RegionGroup, SortMode } from './recipeMenu';
import { rarityStyle } from './RarityIconFrame';

/** Full cards fit four to a row once the list is this wide (px); narrower lists show squares */
const FULL_CARDS_MIN_WIDTH = 600;
/** Rows rendered at once; «Показать ещё» adds the next batch */
const ROWS_PAGE = 40;

const ALL_KEY = 'all';
const FAVORITES_KEY = 'favorites';
const ALL_QUALITIES = 'any';

const SORT_OPTIONS: { key: SortMode; label: string }[] = [
  { key: 'strength', label: 'По силе' },
  { key: 'name', label: 'По названию' },
  { key: 'quality', label: 'По качеству' },
];

interface RecipeListProps {
  characterId: number;
  recipes: Recipe[];
  loading: boolean;
  error: string | null;
  onCraft: (recipe: Recipe) => void;
  currentRank?: number;
}

/** Keeps only the cells that pass `visible`; a row with no cell left drops out */
const filterRows = (rows: RecipeRow[], visible: (recipe: Recipe) => boolean): RecipeRow[] =>
  rows
    .map((row) => {
      const cells = row.cells.map((c) => (c && visible(c) ? c : null));
      return cells.some(Boolean) ? { ...row, cells } : null;
    })
    .filter((row): row is RecipeRow => row !== null);

const cellCount = (rows: RecipeRow[]) => rows.reduce((n, r) => n + r.cells.filter(Boolean).length, 0);

const QUALITY_DOT: Record<QualityTier, string> = {
  0: 'bg-white/70',
  1: 'bg-rarity-rare',
  2: 'bg-rarity-epic',
  3: 'bg-rarity-legendary',
};

interface Section {
  category: string;
  rows: RecipeRow[];
  /** Cook's dishes/drinks: the country → region group of each row (same order as `rows`) */
  groups?: RegionGroup[];
}

const RecipeList = ({ characterId, recipes, loading, error, onCraft, currentRank }: RecipeListProps) => {
  const [search, setSearch] = useState('');
  const [category, setCategory] = useState<string>(ALL_KEY);
  const [quality, setQuality] = useState<string>(ALL_QUALITIES);
  const [craftableOnly, setCraftableOnly] = useState(false);
  const [sort, setSort] = useState<SortMode>('strength');
  const [rowLimit, setRowLimit] = useState(ROWS_PAGE);
  const [openRecipeId, setOpenRecipeId] = useState<number | null>(null);

  // The list width, not the viewport, decides: the panel sits next to the 392px workshop column.
  const listRef = useRef<HTMLDivElement>(null);
  const [fullCards, setFullCards] = useState(false);
  useEffect(() => {
    const el = listRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setFullCards(entry.contentRect.width >= FULL_CARDS_MIN_WIDTH));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const { favorites, toggleFavorite } = useRecipeFavorites(characterId);

  // Region names load only when some result has a region of origin (the cook's dishes).
  const hasRegions = useMemo(() => recipes.some((r) => r.result_item?.origin_region_id != null), [recipes]);
  const { directory, error: regionsError } = useRegionDirectory(hasRegions);

  const counts = useMemo(() => new Map(recipes.map((r) => [r.id, craftableCount(r)])), [recipes]);
  const allRows = useMemo(() => buildRows(recipes), [recipes]);

  // Filters that act on single cells: search, quality, «можно создать», favourites.
  const cellVisible = useMemo(() => {
    const q = search.trim();
    const tier = quality === ALL_QUALITIES ? null : (Number(quality) as QualityTier);
    return (recipe: Recipe) =>
      (!q || recipeMatches(recipe, q)) &&
      (tier === null || qualityTier(recipe) === tier) &&
      (!craftableOnly || (counts.get(recipe.id) ?? 0) > 0);
  }, [search, quality, craftableOnly, counts]);

  const visibleAll = useMemo(() => filterRows(allRows, cellVisible), [allRows, cellVisible]);
  const visibleFavorites = useMemo(
    () => filterRows(visibleAll, (recipe) => favorites.has(recipe.id)),
    [visibleAll, favorites],
  );

  // Category list: every non-empty category of the learned recipes, counts under the current filters.
  const categoryItems: FilterChipItem[] = useMemo(() => {
    const present = [...new Set(allRows.map((r) => r.category))].sort(compareCategories);
    const perCategory = new Map<string, number>();
    for (const row of visibleAll) {
      perCategory.set(row.category, (perCategory.get(row.category) ?? 0) + row.cells.filter(Boolean).length);
    }
    return [
      { key: ALL_KEY, label: 'Все', count: cellCount(visibleAll) },
      { key: FAVORITES_KEY, label: 'Избранное', count: cellCount(visibleFavorites) },
      ...present.map((key) => ({ key, label: categoryLabel(key), count: perCategory.get(key) ?? 0 })),
    ];
  }, [allRows, visibleAll, visibleFavorites]);

  // A category that vanished after a refresh falls back to «Все».
  useEffect(() => {
    if (!categoryItems.some((c) => c.key === category)) setCategory(ALL_KEY);
  }, [categoryItems, category]);

  useEffect(() => {
    setRowLimit(ROWS_PAGE);
  }, [category, search, quality, craftableOnly, sort]);

  const sections: Section[] = useMemo(() => {
    const source = category === FAVORITES_KEY ? visibleFavorites : visibleAll;
    const rows = category === ALL_KEY || category === FAVORITES_KEY ? source : source.filter((r) => r.category === category);
    const byCategory = new Map<string, RecipeRow[]>();
    for (const row of rows) byCategory.set(row.category, [...(byCategory.get(row.category) ?? []), row]);
    return [...byCategory.entries()]
      .sort(([a], [b]) => compareCategories(a, b))
      .map(([cat, catRows]): Section => {
        const sorted = [...catRows].sort(compareRows(sort));
        if (!directory || !REGION_GROUPED_CATEGORIES.has(cat)) return { category: cat, rows: sorted };
        // Stable sort keeps the chosen row order inside each region.
        const withGroups = sorted
          .map((row) => ({ row, group: regionGroupOf(row, directory) }))
          .sort((a, b) => compareRegionGroups(a.group, b.group));
        return { category: cat, rows: withGroups.map((x) => x.row), groups: withGroups.map((x) => x.group) };
      });
  }, [category, visibleAll, visibleFavorites, sort, directory]);

  const totalRows = sections.reduce((n, s) => n + s.rows.length, 0);
  const shownCells = sections.reduce((n, s) => n + cellCount(s.rows), 0);
  const openRecipe = openRecipeId !== null ? recipes.find((r) => r.id === openRecipeId) ?? null : null;

  const isReady = !loading && !error;
  const showSectionHeaders = category === ALL_KEY || category === FAVORITES_KEY;

  const qualityItems: FilterChipItem[] = [
    { key: ALL_QUALITIES, label: 'Любое качество' },
    ...QUALITY_TIERS.map((t) => ({
      key: String(t),
      label: QUALITY_SHORT_LABELS[t],
      dot: QUALITY_DOT[t],
    })),
  ];

  const renderCell = (recipe: Recipe | null, tier: QualityTier, rowKey: string) => {
    if (!recipe) {
      return (
        <div
          key={`${rowKey}-${tier}`}
          aria-hidden
          className={`rounded-card border border-dashed border-white/[0.06] ${fullCards ? 'min-h-[120px]' : 'aspect-square'}`}
        />
      );
    }
    const count = counts.get(recipe.id) ?? 0;
    const favorite = favorites.has(recipe.id);
    return fullCards ? (
      <RecipeCard
        key={recipe.id}
        recipe={recipe}
        count={count}
        favorite={favorite}
        onToggleFavorite={toggleFavorite}
        onCraft={onCraft}
        currentRank={currentRank}
      />
    ) : (
      <RecipeSquare
        key={recipe.id}
        recipe={recipe}
        count={count}
        favorite={favorite}
        onOpen={(r) => setOpenRecipeId(r.id)}
      />
    );
  };

  const columnHeader = (
    <div className={`grid grid-cols-4 ${fullCards ? 'gap-3' : 'gap-2 sm:gap-3'}`}>
      {QUALITY_TIERS.map((t) => (
        <span
          key={t}
          className={`text-[9.5px] sm:text-[11px] uppercase tracking-normal sm:tracking-[0.06em] font-medium truncate ${
            rarityStyle(QUALITY_RARITY[t]).text
          } ${t === 0 ? 'opacity-70' : ''}`}
        >
          <span className="sm:hidden" title={QUALITY_LABELS[t]}>{QUALITY_ABBR[t]}</span>
          <span className="hidden sm:inline">{QUALITY_LABELS[t]}</span>
        </span>
      ))}
    </div>
  );

  let content: ReactNode;
  if (loading) {
    content = <LoadingState />;
  } else if (error) {
    content = <ErrorState message={error} />;
  } else if (totalRows === 0) {
    const favoritesEmpty = category === FAVORITES_KEY && favorites.size === 0;
    content = (
      <EmptyState
        icon={
          favoritesEmpty ? (
            <Star size={32} strokeWidth={1.5} className="text-white/20" />
          ) : (
            <Hammer size={32} strokeWidth={1.5} className="text-white/20" />
          )
        }
        message={
          recipes.length === 0
            ? 'Нет изученных рецептов'
            : favoritesEmpty
              ? 'В избранном пока пусто'
              : 'Ничего не найдено'
        }
        hint={favoritesEmpty ? 'Отметьте рецепт звёздочкой, и он появится здесь' : undefined}
      />
    );
  } else {
    let budget = rowLimit;
    content = (
      <div className="flex flex-col gap-6">
        {regionsError && (
          <p className="text-site-red text-xs">{regionsError} — блюда показаны без деления по краям</p>
        )}
        {sections.map((section) => {
          if (budget <= 0) return null;
          const rows = section.rows.slice(0, budget);
          budget -= rows.length;
          return (
            <section key={section.category} className="flex flex-col gap-3">
              {showSectionHeaders && (
                <SectionHeader
                  title={categoryLabel(section.category)}
                  extra={<PanelCounter>{cellCount(section.rows)}</PanelCounter>}
                />
              )}
              {columnHeader}
              {rows.map((row, i) => {
                const group = section.groups?.[i];
                const prev = i > 0 ? section.groups?.[i - 1] : undefined;
                const newCountry = group && (!prev || prev.country !== group.country);
                const newRegion = group && (!prev || prev.key !== group.key);
                return (
                  <div key={row.key} className="flex flex-col gap-1.5">
                    {group && newCountry && group.country && (
                      <span className="mt-2 text-[11px] font-medium uppercase tracking-[0.1em] text-gold/80">
                        {group.country}
                      </span>
                    )}
                    {group && newRegion && (
                      <span className="text-[13px] font-medium text-white/85 border-b border-white/10 pb-1 mb-1">
                        {group.label}
                      </span>
                    )}
                    <span className="text-[12.5px] text-white/60 leading-tight break-words">{row.baseName}</span>
                    <div className={`grid grid-cols-4 items-stretch ${fullCards ? 'gap-3' : 'gap-2 sm:gap-3'}`}>
                      {QUALITY_TIERS.map((t) => renderCell(row.cells[t], t, row.key))}
                    </div>
                  </div>
                );
              })}
            </section>
          );
        })}
        {totalRows > rowLimit && (
          <button
            type="button"
            onClick={() => setRowLimit((n) => n + ROWS_PAGE)}
            className="btn-line self-center"
          >
            Показать ещё ({totalRows - rowLimit})
          </button>
        )}
      </div>
    );
  }

  return (
    <PanelShell
      title="Рецепты"
      icon={<BookOpen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      headerExtra={isReady ? <PanelCounter>{shownCells}</PanelCounter> : undefined}
      className={PANEL_DESKTOP_HEIGHT_CLASS}
      bodyClassName="flex-1 min-h-0 flex"
    >
      {/* Desktop: category list on the left */}
      {isReady && recipes.length > 0 && (
        <nav
          aria-label="Категории рецептов"
          className="hidden lg:flex flex-col gap-0.5 w-44 shrink-0 py-3.5 pl-4 pr-2 border-r border-white/10 overflow-y-auto gold-scrollbar"
        >
          {categoryItems.map((item) => {
            const active = item.key === category;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => setCategory(item.key)}
                className={`flex items-center justify-between gap-2 px-3 py-2 rounded-[10px] text-left text-[13px] transition-colors duration-200 ease-site ${
                  active
                    ? 'bg-gold/[0.08] text-gold-light'
                    : 'text-white/65 hover:text-site-blue hover:bg-white/[0.03]'
                } ${item.key === FAVORITES_KEY ? 'mb-2' : ''}`}
              >
                <span className="flex items-center gap-1.5 min-w-0">
                  {item.key === FAVORITES_KEY && <Star size={13} strokeWidth={1.8} className="shrink-0 text-gold" />}
                  <span className="break-words leading-tight">{item.label}</span>
                </span>
                <span className={`font-mono tabular-nums text-[11px] ${active ? 'text-gold-light/70' : 'text-white/35'}`}>
                  {item.count}
                </span>
              </button>
            );
          })}
        </nav>
      )}

      <div className="flex-1 min-w-0 min-h-0 flex flex-col">
        {isReady && recipes.length > 0 && (
          <PanelToolbar>
            <div className="flex flex-col gap-2.5 w-full min-w-0">
              {/* Mobile / tablet: categories as a chip strip */}
              <FilterChips items={categoryItems} active={category} onChange={setCategory} className="w-full lg:hidden" />
              <div className="flex flex-wrap items-center gap-x-4 gap-y-2.5">
                <input
                  type="text"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Поиск по рецептам и материалам..."
                  className="input-underline w-full sm:max-w-xs"
                />
                <button
                  type="button"
                  aria-pressed={craftableOnly}
                  onClick={() => setCraftableOnly((v) => !v)}
                  className={`chip-outline flex items-center gap-1.5 rounded-full px-3 py-1.5 text-[11px] font-medium cursor-pointer ${
                    craftableOnly ? 'chip-outline-active' : ''
                  }`}
                >
                  <Hammer size={13} strokeWidth={1.8} className="shrink-0" />
                  Можно создать сейчас
                </button>
                <div role="group" aria-label="Сортировка" className="flex flex-wrap items-center gap-1.5">
                  {SORT_OPTIONS.map((o) => (
                    <button
                      key={o.key}
                      type="button"
                      aria-pressed={sort === o.key}
                      onClick={() => setSort(o.key)}
                      className={`chip-outline rounded-full px-3 py-1.5 text-[11px] font-medium cursor-pointer ${
                        sort === o.key ? 'chip-outline-active' : ''
                      }`}
                    >
                      {o.label}
                    </button>
                  ))}
                </div>
              </div>
              <FilterChips items={qualityItems} active={quality} onChange={setQuality} className="w-full" />
            </div>
          </PanelToolbar>
        )}
        <PanelScrollArea className={isReady && recipes.length > 0 ? '' : '!pt-4'}>
          <div ref={listRef}>{content}</div>
        </PanelScrollArea>
      </div>

      <RecipeDetailModal
        recipe={openRecipe}
        count={openRecipe ? counts.get(openRecipe.id) ?? 0 : 0}
        favorite={openRecipe ? favorites.has(openRecipe.id) : false}
        onToggleFavorite={toggleFavorite}
        onClose={() => setOpenRecipeId(null)}
        onCraft={(r) => {
          setOpenRecipeId(null);
          onCraft(r);
        }}
        currentRank={currentRank}
      />
    </PanelShell>
  );
};

export default RecipeList;
