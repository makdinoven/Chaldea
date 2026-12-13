import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../api/api';
import { apiErrorMessage } from '../../api/errors';
import useDebounce from '../../hooks/useDebounce';

/*
  FEAT-218 (R8): «Игроки с заданием». Objectives of type `custom` («Особое»)
  have no tracker — a moderator ticks them here (for good role-play and the
  like). Shown only with the `quests:progress` permission; the server checks
  the same permission on both routes.
*/

interface ProgressObjective {
  progress_id: number;
  objective_id: number;
  description: string;
  objective_type: string;
  current_count: number;
  target_count: number;
  is_completed: boolean;
  /** FEAT-218: collect — how many of the item are in the bag now */
  held?: number | null;
}

interface ProgressHolder {
  character_quest_id: number;
  character_id: number;
  character_name: string;
  accepted_at: string | null;
  objectives: ProgressObjective[];
}

interface ProgressPage {
  total: number;
  items: ProgressHolder[];
}

interface Props {
  questId: number;
}

const PAGE_SIZE = 20;

const formatDate = (iso: string | null): string => {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? '' : d.toLocaleDateString('ru-RU');
};

const QuestProgressPanel = ({ questId }: Props) => {
  const [search, setSearch] = useState('');
  const debouncedSearch = useDebounce(search, 300) as string;
  const [page, setPage] = useState(1);
  const [data, setData] = useState<ProgressPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await axios.get<ProgressPage>(`${BASE_URL}/locations/admin/quests/${questId}/progress`, {
        params: { search: debouncedSearch.trim() || undefined, page, page_size: PAGE_SIZE },
      });
      setData({ total: res.data?.total ?? 0, items: Array.isArray(res.data?.items) ? res.data.items : [] });
    } catch (e) {
      setError(apiErrorMessage(e, 'Не удалось загрузить игроков с заданием'));
    } finally {
      setLoading(false);
    }
  }, [questId, debouncedSearch, page]);

  useEffect(() => {
    load();
  }, [load]);

  // A new search starts from the first page.
  useEffect(() => {
    setPage(1);
  }, [debouncedSearch]);

  const toggle = async (holder: ProgressHolder, obj: ProgressObjective) => {
    const completed = !obj.is_completed;
    setBusyId(obj.progress_id);
    try {
      const res = await axios.post<Partial<ProgressObjective>>(
        `${BASE_URL}/locations/admin/quests/progress/${obj.progress_id}`,
        { completed },
      );
      const updated = res.data ?? {};
      setData((prev) =>
        prev && {
          ...prev,
          items: prev.items.map((h) =>
            h.character_quest_id !== holder.character_quest_id
              ? h
              : {
                  ...h,
                  objectives: h.objectives.map((o) =>
                    o.progress_id !== obj.progress_id
                      ? o
                      : {
                          ...o,
                          is_completed: updated.is_completed ?? completed,
                          current_count: updated.current_count ?? (completed ? o.target_count : 0),
                        },
                  ),
                },
          ),
        },
      );
      toast.success(completed ? `Цель отмечена: ${holder.character_name}` : `Отметка снята: ${holder.character_name}`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось изменить отметку цели'));
    } finally {
      setBusyId(null);
    }
  };

  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  return (
    <div className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
          Игроки с заданием{data ? ` (${total})` : ''}
        </span>
        <input
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          placeholder="Поиск по имени персонажа..."
          className="input-underline !text-sm w-full sm:w-64 sm:ml-auto"
        />
      </div>
      <span className="text-white/55 text-xs leading-snug">
        Цели «Особое» отмечаются здесь вручную. Остальные цели считаются сами — они показаны для справки.
      </span>

      {loading ? (
        <div className="flex items-center justify-center py-6">
          <div className="w-6 h-6 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : error ? (
        <div className="flex flex-col items-start gap-2 py-2">
          <p className="text-site-red text-sm">{error}</p>
          <button type="button" onClick={load} className="text-sm text-site-blue hover:text-white transition-colors">
            Повторить
          </button>
        </div>
      ) : !data || data.items.length === 0 ? (
        <p className="text-white/50 text-sm py-3">
          {debouncedSearch.trim() ? 'Никого не найдено' : 'Сейчас это задание никто не выполняет'}
        </p>
      ) : (
        <div className="flex flex-col gap-2">
          {data.items.map((holder) => (
            <div key={holder.character_quest_id} className="flex flex-col gap-2 rounded-card border border-white/10 p-3">
              <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                <span className="text-white text-sm font-medium break-all">{holder.character_name}</span>
                <span className="text-white/40 text-xs">#{holder.character_id}</span>
                {holder.accepted_at && (
                  <span className="text-white/40 text-xs sm:ml-auto">взято {formatDate(holder.accepted_at)}</span>
                )}
              </div>
              <ul className="flex flex-col gap-1.5">
                {holder.objectives.map((obj) => {
                  const isCustom = obj.objective_type === 'custom';
                  return (
                    <li key={obj.progress_id} className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-3">
                      <span
                        className={`text-sm min-w-0 flex-1 break-words ${obj.is_completed ? 'text-stat-energy' : 'text-white/80'}`}
                      >
                        {obj.description || 'Без описания'}
                      </span>
                      <span className="text-white/50 text-xs font-mono tabular-nums shrink-0">
                        {obj.objective_type === 'collect' && obj.held != null
                          ? `в сумке: ${obj.held} из ${obj.target_count}`
                          : `${obj.current_count}/${obj.target_count}`}
                      </span>
                      {isCustom ? (
                        <button
                          type="button"
                          disabled={busyId === obj.progress_id}
                          onClick={() => toggle(holder, obj)}
                          className={`shrink-0 self-start sm:self-auto text-xs px-3 py-1.5 rounded-full border transition-colors duration-200 ease-site disabled:opacity-50 ${
                            obj.is_completed
                              ? 'border-stat-energy/50 text-stat-energy hover:text-white'
                              : 'border-white/20 text-white hover:border-gold/60 hover:text-gold'
                          }`}
                        >
                          {busyId === obj.progress_id ? '...' : obj.is_completed ? 'Выполнено — снять' : 'Отметить выполненной'}
                        </button>
                      ) : (
                        <span className="text-white/30 text-xs shrink-0">авто</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          ))}
        </div>
      )}

      {pages > 1 && (
        <div className="flex items-center justify-center gap-4 pt-1">
          <button
            type="button"
            disabled={page <= 1 || loading}
            onClick={() => setPage((p) => Math.max(1, p - 1))}
            className="text-sm text-white hover:text-site-blue transition-colors disabled:opacity-40"
          >
            ← Назад
          </button>
          <span className="text-white/50 text-xs font-mono tabular-nums">
            {page} / {pages}
          </span>
          <button
            type="button"
            disabled={page >= pages || loading}
            onClick={() => setPage((p) => Math.min(pages, p + 1))}
            className="text-sm text-white hover:text-site-blue transition-colors disabled:opacity-40"
          >
            Вперёд →
          </button>
        </div>
      )}
    </div>
  );
};

export default QuestProgressPanel;
