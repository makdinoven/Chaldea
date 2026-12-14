import { useEffect, useState } from 'react';
import axios from 'axios';
import { useAppDispatch } from '../../../redux/store';
import { fetchAdminOpenCount } from '../../../redux/slices/ticketSlice';
import { hasModuleAccess, hasPermission } from '../../../utils/permissions';
import { fetchAttentionCount, REGION_QUESTS_PERMISSION } from '../../../api/regionQuests';
import {
  fetchModerationCount,
  fetchPendingBattleJoinCount,
  fetchPendingRequestsCount,
} from '../../../api/adminCounters';
import type { AdminCounterKey } from './adminSections';

export interface CounterState {
  value: number | null;
  /** Russian message for the «!» hint when the counter failed to load */
  error: string | null;
  /** Tooltip of a loaded counter */
  hint?: string;
}

export type AdminCounters = Partial<Record<AdminCounterKey, CounterState>>;

const COUNTER_NAMES: Record<AdminCounterKey, string> = {
  tickets: 'открытых тикетов',
  requests: 'заявок',
  moderation: 'модерации постов',
  battles: 'заявок на вступление в бой',
  regionQuests: '«Требует внимания»',
};

const describeError = (error: unknown): string => {
  if (typeof error === 'string') return error;
  if (axios.isAxiosError(error)) {
    const status = error.response?.status;
    if (status === 401 || status === 403) return 'нет доступа';
    if (status) return `ошибка сервера (${status})`;
    return 'сервер недоступен';
  }
  return 'неизвестная ошибка';
};

/**
 * Loads every tile counter the user may see, in parallel. A failed counter shows no number on its tile:
 * it gets a console warning and an `error` the tile renders as a small «!» with a tooltip.
 */
export const useAdminCounters = (role: string | null, permissions: string[]): AdminCounters => {
  const dispatch = useAppDispatch();
  const [counters, setCounters] = useState<AdminCounters>({});

  useEffect(() => {
    let cancelled = false;
    const loaders: [AdminCounterKey, () => Promise<{ value: number; hint?: string }>][] = [];

    if (hasPermission(permissions, 'tickets:read')) {
      // via the slice, so the header's ticket badge gets the same number
      loaders.push(['tickets', async () => ({
        value: (await dispatch(fetchAdminOpenCount()).unwrap()).open_count,
        hint: 'Открытые тикеты (все, кроме закрытых)',
      })]);
    }
    if (hasPermission(permissions, 'characters:approve')) {
      loaders.push(['requests', async () => ({
        value: await fetchPendingRequestsCount(),
        hint: 'Заявки, ждущие решения',
      })]);
    }
    if (hasPermission(permissions, 'moderation:read')) {
      loaders.push(['moderation', async () => {
        const c = await fetchModerationCount();
        return {
          value: c.total,
          hint: `Удаление постов: ${c.deletion_requests}, жалобы: ${c.reports}, намерения: ${c.gate_requests}`,
        };
      }]);
    }
    if (role === 'admin' || hasModuleAccess(permissions, 'battles')) {
      loaders.push(['battles', async () => ({
        value: await fetchPendingBattleJoinCount(),
        hint: 'Заявки на вступление в бой',
      })]);
    }
    if (hasPermission(permissions, REGION_QUESTS_PERMISSION)) {
      // FEAT-231: «Требует внимания» — new items only (the badge is a hint; the page shows the errors)
      loaders.push(['regionQuests', async () => ({
        value: (await fetchAttentionCount()).new,
        hint: 'Новые пункты «Требует внимания»',
      })]);
    }

    loaders.forEach(([key, load]) => {
      load()
        .then(({ value, hint }) => {
          if (!cancelled) setCounters((prev) => ({ ...prev, [key]: { value, error: null, hint } }));
        })
        .catch((error: unknown) => {
          const reason = describeError(error);
          console.warn(`[admin] counter "${key}" failed to load:`, error);
          if (!cancelled) {
            setCounters((prev) => ({
              ...prev,
              [key]: { value: null, error: `Не удалось загрузить счётчик ${COUNTER_NAMES[key]}: ${reason}` },
            }));
          }
        });
    });

    return () => {
      cancelled = true;
    };
  }, [dispatch, role, permissions]);

  return counters;
};
