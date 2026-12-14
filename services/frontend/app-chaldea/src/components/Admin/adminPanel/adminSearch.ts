/**
 * FEAT-232 — the admin panel's section search and route matching. Pure functions, no runtime imports,
 * so they can be checked outside the bundler.
 */

export interface SearchableSection {
  id: string;
  label: string;
  route: string;
  keywords: string[];
}

/** Lowercase, «ё» → «е», collapsed whitespace. */
export const normalizeSearchText = (value: string): string =>
  value.toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();

/** A keyword this long also matches a longer query word that starts with it («квест» ← «квестов»). */
const STEM_MIN_LENGTH = 4;

// Lower rank = better match.
const RANK_LABEL_PREFIX = 0;
const RANK_LABEL_INCLUDES = 1;
const RANK_KEYWORD_PREFIX = 2;
const RANK_KEYWORD_INCLUDES = 3;
const NO_MATCH = Number.POSITIVE_INFINITY;

const termRank = (term: string, token: string, prefixRank: number, includesRank: number): number => {
  if (term.startsWith(token)) return prefixRank;
  // word-level prefix inside a multi-word term («модерация постов» ← «пост»)
  if (term.split(' ').some((word) => word.startsWith(token))) return prefixRank;
  if (term.includes(token)) return includesRank;
  if (term.length >= STEM_MIN_LENGTH && token.startsWith(term)) return includesRank;
  return NO_MATCH;
};

const tokenRank = (section: SearchableSection, token: string): number => {
  let best = termRank(normalizeSearchText(section.label), token, RANK_LABEL_PREFIX, RANK_LABEL_INCLUDES);
  for (const keyword of section.keywords) {
    if (best === RANK_LABEL_PREFIX) break;
    best = Math.min(best, termRank(normalizeSearchText(keyword), token, RANK_KEYWORD_PREFIX, RANK_KEYWORD_INCLUDES));
  }
  return best;
};

/**
 * Sections whose name or keywords match every word of the query (case- and «ё»-insensitive),
 * best matches first; ties keep the registry order. An empty query matches nothing.
 */
export const searchSections = <T extends SearchableSection>(sections: T[], query: string): T[] => {
  const tokens = normalizeSearchText(query).split(' ').filter(Boolean);
  if (tokens.length === 0) return [];
  const scored: { section: T; rank: number; index: number }[] = [];
  sections.forEach((section, index) => {
    let total = 0;
    for (const token of tokens) {
      const rank = tokenRank(section, token);
      if (rank === NO_MATCH) return;
      total += rank;
    }
    scored.push({ section, rank: total, index });
  });
  scored.sort((a, b) => a.rank - b.rank || a.index - b.index);
  return scored.map((entry) => entry.section);
};

/**
 * The section a pathname belongs to: the longest section route that equals the path or is a
 * path-segment prefix of it (`/admin/dungeons/5/edit` → «Подземелья»). Null outside the sections.
 */
export const matchSectionByPath = <T extends SearchableSection>(sections: T[], pathname: string): T | null => {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, '') : pathname;
  let found: T | null = null;
  for (const section of sections) {
    const route = section.route;
    if ((path === route || path.startsWith(`${route}/`)) && (!found || route.length > found.route.length)) {
      found = section;
    }
  }
  return found;
};
