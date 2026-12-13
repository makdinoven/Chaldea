import axios from 'axios';
import { apiErrorMessage } from '../../api/errors';

/** A FastAPI / Pydantic v1 validation entry (`detail[]` of a 422). */
interface ValidationEntry {
  loc?: (string | number)[];
  msg?: string;
}

/** How many validation messages one toast shows at most. */
const MAX_SHOWN = 3;

/**
 * FEAT-218: the quest and dialogue editors get Russian 422s from the server
 * (objective whitelist, action_data checks, missing targets). A bare message
 * does not say *which* row is wrong, so `describeLoc` turns the location of the
 * error (`['body', 'objectives', 2, 'target_id']`) into «Задача 3» and the like.
 * Everything that is not a 422 list falls back to `apiErrorMessage`.
 */
export const adminSaveErrorMessage = (
  error: unknown,
  fallback: string,
  describeLoc?: (loc: (string | number)[]) => string | null,
): string => {
  if (axios.isAxiosError(error) && error.response?.status === 422) {
    const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
    if (Array.isArray(detail) && detail.length > 0) {
      const lines = (detail as ValidationEntry[])
        .filter((d) => typeof d?.msg === 'string' && d.msg.trim())
        .slice(0, MAX_SHOWN)
        .map((d) => {
          const where = d.loc && describeLoc ? describeLoc(d.loc) : null;
          return where ? `${where}: ${d.msg}` : String(d.msg);
        });
      if (lines.length) return lines.join('; ');
    }
  }
  return apiErrorMessage(error, fallback);
};

/** «Задача 3» / «Узел 2» for `[..., listName, index, ...]`; null when the list is not in the path. */
export const describeListLoc =
  (listName: string, label: string) =>
  (loc: (string | number)[]): string | null => {
    const at = loc.indexOf(listName);
    const index = at >= 0 ? loc[at + 1] : undefined;
    return typeof index === 'number' ? `${label} ${index + 1}` : null;
  };

/** FEAT-220: the `{loc, msg}` entries of a 422 list (empty for anything else) — for inline, per-row errors. */
export const validationEntries = (error: unknown): { loc: (string | number)[]; msg: string }[] => {
  if (!axios.isAxiosError(error) || error.response?.status !== 422) return [];
  const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
  if (!Array.isArray(detail)) return [];
  return (detail as ValidationEntry[])
    .filter((d) => Array.isArray(d?.loc) && typeof d?.msg === 'string' && d.msg.trim())
    .map((d) => ({ loc: d.loc as (string | number)[], msg: String(d.msg) }));
};

/**
 * FEAT-220: nested rows — `['body','nodes',1,'options',0,'conditions',2]` → «Узел 2, ответ 1, условие 3».
 * Levels are matched in order; a level that is not in the path is skipped. Null when none matched.
 */
export const describeNestedLoc =
  (...levels: [listName: string, label: string][]) =>
  (loc: (string | number)[]): string | null => {
    const parts = levels
      .map(([listName, label]) => describeListLoc(listName, label)(loc))
      .filter((p): p is string => p !== null);
    return parts.length ? parts.join(', ') : null;
  };
