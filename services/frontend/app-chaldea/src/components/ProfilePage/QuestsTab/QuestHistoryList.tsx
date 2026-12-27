// FEAT-219 — «Выполненные»: completed quests, newest first, with the rewards really received
// (GET /locations/quests/completed, paginated; «Показать ещё» loads the next page).
import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { CheckCircle2, Flag, MessageCircle } from 'lucide-react';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import QuestRewardChips from '../../CommonComponents/QuestRewardChips';
import WorldQuestBadge from '../../CommonComponents/WorldQuestBadge';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import {
  type CompletedQuest,
  type CompletedQuestPage,
  QUEST_HISTORY_PAGE_SIZE,
  questFoundSourceText,
  questGmText,
} from '../../../types/quests';
import { QUEST_TYPE_LABELS, QUEST_TYPE_TEXT_COLORS } from './questModel';

interface QuestHistoryListProps {
  characterId: number;
}

/** The server's naive datetimes are UTC: without a zone suffix the browser would read them as local. */
const formatDate = (iso: string | null): string | null => {
  if (!iso) return null;
  const d = new Date(/([zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric', hour: '2-digit', minute: '2-digit' });
};

const QuestHistoryList = ({ characterId }: QuestHistoryListProps) => {
  const [items, setItems] = useState<CompletedQuest[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadPage = useCallback(
    async (nextPage: number) => {
      if (nextPage === 1) setLoading(true);
      else setLoadingMore(true);
      try {
        const res = await axios.get<CompletedQuestPage>(`${BASE_URL}/locations/quests/completed`, {
          params: { character_id: characterId, page: nextPage, page_size: QUEST_HISTORY_PAGE_SIZE },
        });
        const data = res.data;
        const pageItems = Array.isArray(data?.items) ? data.items : [];
        setItems((prev) => {
          if (nextPage === 1) return pageItems;
          // a quest completed meanwhile shifts the pages — skip what is already listed
          const seen = new Set(prev.map((q) => q.id));
          return [...prev, ...pageItems.filter((q) => !seen.has(q.id))];
        });
        setTotal(data?.total ?? 0);
        setPage(nextPage);
        setError(null);
      } catch (err) {
        const message = apiErrorMessage(err, 'Не удалось загрузить выполненные задания');
        if (nextPage === 1) setError(message);
        toast.error(message);
      } finally {
        setLoading(false);
        setLoadingMore(false);
      }
    },
    [characterId],
  );

  useEffect(() => {
    void loadPage(1);
  }, [loadPage]);

  if (loading) return <LoadingState />;
  if (error && items.length === 0) return <ErrorState message={error} onRetry={() => loadPage(1)} />;
  if (items.length === 0) {
    return (
      <EmptyState
        icon={<CheckCircle2 size={36} strokeWidth={1.3} className="text-white/20" />}
        message="Выполненных заданий пока нет"
      />
    );
  }

  const hasMore = items.length < total;

  return (
    <div className="flex flex-col gap-3 py-2">
      {items.map((q) => {
        const date = formatDate(q.completed_at);
        const r = q.rewards;
        return (
          <div
            key={q.id}
            className="flex flex-col gap-2.5 p-3 sm:p-4 rounded-card border border-white/10 bg-white/[0.03] min-w-0"
          >
            <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-1.5 min-w-0">
              <div className="flex flex-col gap-1 min-w-0">
                <h4 className="flex flex-wrap items-center gap-1.5 text-white text-sm sm:text-base font-medium min-w-0">
                  <span className="break-words min-w-0">{q.title}</span>
                  {/* FEAT-227: a world quest this character won */}
                  {q.is_world && <WorldQuestBadge size="xs" />}
                </h4>
                <span className="text-[11px] text-white/50 break-words">
                  <span className={QUEST_TYPE_TEXT_COLORS[q.quest_type] ?? 'text-white/60'}>
                    {QUEST_TYPE_LABELS[q.quest_type] ?? q.quest_type}
                  </span>
                  {q.source_type === 'personal'
                    ? ''
                    : q.npc_name
                    ? ` · ${q.npc_name}`
                    : q.source_type === 'board'
                      ? ` · ${q.customer_text || (q.board_name ? `доска «${q.board_name}»` : 'доска объявлений')}`
                      : questFoundSourceText(q)
                        ? ` · ${questFoundSourceText(q)}`
                        : ''}
                  {/* FEAT-224: given by a GM */}
                  {questGmText(q) ? ` · ${questGmText(q)}` : ''}
                </span>
                {q.gm_message && (
                  <span className="text-[11px] italic text-gold-light/75 whitespace-pre-wrap break-words">
                    «{q.gm_message}»
                  </span>
                )}
              </div>
              {date && (
                <span className="text-[11px] text-stat-energy/80 shrink-0 flex items-center gap-1">
                  <CheckCircle2 size={12} strokeWidth={2} className="shrink-0" />
                  {date}
                </span>
              )}
            </div>
            {/* FEAT-220: the ending reached and the path of stages with the answers given */}
            {q.ending && (
              <span className="flex items-start gap-1.5 text-[13px] text-gold-light min-w-0">
                <Flag size={14} strokeWidth={1.8} className="text-gold shrink-0 mt-0.5" />
                <span className="break-words min-w-0">
                  Концовка: «{q.ending.title || 'без названия'}»
                </span>
              </span>
            )}
            {(q.stages?.length ?? 0) > 0 && (
              <div className="flex flex-col gap-1.5">
                <span className="text-white/40 text-[11px] uppercase tracking-[0.06em]">Путь</span>
                <ol className="flex flex-col gap-1">
                  {q.stages!.map((st, idx) => (
                    <li key={idx} className="flex flex-col gap-0.5 pl-3 border-l-2 border-white/15 min-w-0">
                      <span className="text-xs text-white/70 break-words">
                        {idx + 1}. {st.title}
                      </span>
                      {st.choice_text && (
                        <span className="flex items-start gap-1.5 text-[11px] text-gold/75 min-w-0">
                          <MessageCircle size={11} strokeWidth={2} className="shrink-0 mt-0.5" />
                          <span className="break-words min-w-0">Ваш выбор: «{st.choice_text}»</span>
                        </span>
                      )}
                    </li>
                  ))}
                </ol>
              </div>
            )}
            <div className="flex flex-col gap-1.5">
              <span className="text-white/40 text-[11px] uppercase tracking-[0.06em]">Получено</span>
              <QuestRewardChips
                currency={r?.currency ?? 0}
                exp={r?.exp ?? 0}
                items={r?.items ?? []}
                shadow={r?.shadow ?? 0}
                titles={r?.titles}
                wanted={r?.wanted}
                emptyText="Без награды"
              />
              {r?.option && (
                <span className="text-xs text-gold/80 break-words">
                  Выбрана награда: «{r.option.title || `вариант #${r.option.id}`}»
                </span>
              )}
            </div>
          </div>
        );
      })}

      {hasMore && (
        <button
          type="button"
          onClick={() => loadPage(page + 1)}
          disabled={loadingMore}
          className="self-center flex items-center justify-center gap-2 px-5 py-2.5 rounded-[10px] border border-gold/40 text-gold text-[13px] font-medium uppercase tracking-[0.04em] transition-colors duration-200 ease-site hover:bg-gold/10 disabled:opacity-50 disabled:cursor-not-allowed w-full sm:w-auto"
        >
          {loadingMore && <LoadingState size="xs" />}
          Показать ещё ({total - items.length})
        </button>
      )}
    </div>
  );
};

export default QuestHistoryList;
