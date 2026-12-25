import axios from 'axios';
import { apiErrorMessage } from './errors';
import { fetchArticles } from './archive';
import type { GuideSection } from '../constants/guideSections';

/** Header search («ПОИСК»): the query bounds the backend enforces (422 outside them). */
export const SEARCH_MIN_LENGTH = 2;
export const SEARCH_MAX_LENGTH = 50;
/** How many archive articles the palette shows (the other endpoints cap at 8 themselves). */
const ARCHIVE_LIMIT = 5;

export interface LocationSearchHit {
  id: number;
  name: string;
  image_url: string | null;
  region_name: string | null;
  country_name: string | null;
}

export interface CharacterSearchHit {
  id: number;
  name: string;
  avatar: string | null;
  level: number | null;
  race_name: string | null;
  subrace_name: string | null;
  class_name: string | null;
}

export interface RuleSearchHit {
  id: number;
  title: string;
  section: GuideSection;
}

export interface ArchiveSearchHit {
  slug: string;
  title: string;
  summary: string | null;
}

export const searchLocations = async (q: string, signal?: AbortSignal): Promise<LocationSearchHit[]> => {
  try {
    const { data } = await axios.get<LocationSearchHit[]>('/locations/search', { params: { q }, signal });
    return data;
  } catch (error) {
    if (axios.isCancel(error)) throw error;
    throw new Error(apiErrorMessage(error, 'Не удалось найти локации'));
  }
};

export const searchCharacters = async (q: string, signal?: AbortSignal): Promise<CharacterSearchHit[]> => {
  try {
    const { data } = await axios.get<CharacterSearchHit[]>('/characters/search', { params: { q }, signal });
    return data;
  } catch (error) {
    if (axios.isCancel(error)) throw error;
    throw new Error(apiErrorMessage(error, 'Не удалось найти персонажей'));
  }
};

export const searchRules = async (q: string, signal?: AbortSignal): Promise<RuleSearchHit[]> => {
  try {
    const { data } = await axios.get<RuleSearchHit[]>('/rules/search', { params: { q }, signal });
    return data;
  } catch (error) {
    if (axios.isCancel(error)) throw error;
    throw new Error(apiErrorMessage(error, 'Не удалось найти статьи руководства'));
  }
};

/** The Archive already has a public title search — reused as is, the newest few. */
export const searchArchive = async (q: string): Promise<ArchiveSearchHit[]> => {
  try {
    const { articles } = await fetchArticles({ search: q, per_page: ARCHIVE_LIMIT });
    return articles.map(({ slug, title, summary }) => ({ slug, title, summary }));
  } catch (error) {
    throw new Error(apiErrorMessage(error, 'Не удалось найти статьи Архива'));
  }
};
