// FEAT-221 — «Проваленные»: failed quests, newest first, with the reason and the retake rule
// (GET /locations/quests/failed, paginated like «Выполненные»; «Показать ещё» loads the next page).
import { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { AlertTriangle, Ban, Globe, Hourglass, Lock, MessageCircle, Package, RotateCcw, Users, XCircle } from 'lucide-react';
import WorldQuestBadge from '../../CommonComponents/WorldQuestBadge';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import {
  type FailedQuest,
  type FailedQuestPage,
  QUEST_HISTORY_PAGE_SIZE,
  QUEST_WORLD_FAIL_REASONS,
  failPenaltyText,
  failReasonLabel,
  formatServerDateTime,
  issuedItemsText,
  parseServerTime,
  questFoundSourceText,
  questGmText,
} from '../../../types/quests';

interface QuestFailedListProps {
  characterId: number;
  /** Bumped by the tab on a `quest_update` push — the list reloads its first page */
  refreshKey?: number;
}

/** The retake line of an entry: closed for good / a cooldown that still runs / free to retake */
const RetakeLine = ({ q }: { q: FailedQuest }) => {
  // FEAT-227: the world quest is done (by others) or its unique target is gone — nothing to retake
  if (q.fail_reason && QUEST_WORLD_FAIL_REASONS.has(q.fail_reason)) {
    return (
      <span className="flex items-center gap-1.5 text-xs text-white/55">
        <Globe size={13} strokeWidth={2} className="shrink-0" />
        {q.fail_reason === 'world_closed' ? 'Дело сделано другими — без штрафа' : 'Цели больше нет — без штрафа'}
      </span>
    );
  }
  if (q.final) {
    return (
      <span className="flex items-center gap-1.5 text-xs text-site-red">
        <Lock size={13} strokeWidth={2} className="shrink-0" />
        Закрыто навсегда
      </span>
    );
  }
  const again = q.available_again_at ? parseServerTime(q.available_again_at) : null;
  if (again && !Number.isNaN(again.getTime()) && again.getTime() > Date.now()) {
    return (
      <span className="flex items-start gap-1.5 text-xs text-gold min-w-0">
        <Hourglass size={13} strokeWidth={2} className="shrink-0 mt-px" />
        <span className="break-words min-w-0">
          Можно взять снова: {formatServerDateTime(q.available_again_at)}
        </span>
      </span>
    );
  }
  return (
    <span className="flex items-center gap-1.5 text-xs text-stat-energy/90">
      <RotateCcw size={13} strokeWidth={2} className="shrink-0" />
      Можно взять снова у НПС
    </span>
  );
};

const QuestFailedList = ({ characterId, refreshKey = 0 }: QuestFailedListProps) => {
  const [items, setItems] = useState<FailedQuest[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadPage = useCallback(
    async (nextPage: number) => {
      // page 1 reloads (a push) keep the list on screen; the first load starts with `loading` already true
      if (nextPage > 1) setLoadingMore(true);
      try {
        const res = await axios.get<FailedQuestPage>(`${BASE_URL}/locations/quests/failed`, {
          params: { character_id: characterId, page: nextPage, page_size: QUEST_HISTORY_PAGE_SIZE },
        });
        const data = res.data;
        const pageItems = Array.isArray(data?.items) ? data.items : [];
        setItems((prev) => {
          if (nextPage === 1) return pageItems;
          // a quest failed meanwhile shifts the pages — skip what is already listed
          const seen = new Set(prev.map((q) => q.character_quest_id));
          return [...prev, ...pageItems.filter((q) => !seen.has(q.character_quest_id))];
        });
        setTotal(data?.total ?? 0);
        setPage(nextPage);
        setError(null);
      } catch (err) {
        const message = apiErrorMessage(err, 'Не удалось загрузить проваленные задания');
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
  }, [loadPage, refreshKey]);

  if (loading) return <LoadingState />;
  if (error && items.length === 0) return <ErrorState message={error} onRetry={() => {
          setLoading(true);
          void loadPage(1);
        }} />;
  if (items.length === 0) {
    return (
      <EmptyState
        icon={<XCircle size={36} strokeWidth={1.3} className="text-white/20" />}
        message="Проваленных заданий нет"
        hint="Сюда попадают задания, на которые вышло время или которые провалились по условию"
      />
    );
  }

  const hasMore = items.length < total;

  return (
    <div className="flex flex-col gap-3 py-2">
      {items.map((q) => {
        const failedAt = formatServerDateTime(q.failed_at, true);
        const reason = failReasonLabel(q.fail_reason);
        const worldReason = !!q.fail_reason && QUEST_WORLD_FAIL_REASONS.has(q.fail_reason);
        return (
          <div
            key={q.character_quest_id}
            className="flex flex-col gap-2.5 p-3 sm:p-4 rounded-card border border-white/10 bg-white/[0.03] min-w-0"
          >
            <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-1.5 min-w-0">
              <div className="flex flex-col gap-1 min-w-0">
                <h4 className="flex flex-wrap items-center gap-1.5 text-white text-sm sm:text-base font-medium min-w-0">
                  <span className="break-words min-w-0">{q.title}</span>
                  {q.party && (
                    <span className="flex items-center gap-1 text-[10px] font-medium uppercase tracking-[0.05em] px-1.5 py-0.5 rounded text-rarity-epic bg-rarity-epic/[0.14] shrink-0">
                      <Users size={10} strokeWidth={2} className="shrink-0" />
                      Групповое
                    </span>
                  )}
                  {q.is_world && <WorldQuestBadge size="xs" />}
                </h4>
                {questFoundSourceText(q) && (
                  <span className="text-[11px] text-white/50 break-words">{questFoundSourceText(q)}</span>
                )}
                {/* FEAT-224: given by a GM */}
                {questGmText(q) && (
                  <span className="text-[11px] text-white/50 break-words">{questGmText(q)}</span>
                )}
                {q.gm_message && (
                  <span className="text-[11px] italic text-gold-light/75 whitespace-pre-wrap break-words">
                    «{q.gm_message}»
                  </span>
                )}
                <span className={`text-[11px] break-words ${worldReason ? 'text-gold/90' : 'text-site-red/90'}`}>
                  {reason}
                </span>
              </div>
              {failedAt && (
                <span className="text-[11px] text-site-red/80 shrink-0 flex items-center gap-1">
                  <Ban size={12} strokeWidth={2} className="shrink-0" />
                  {failedAt}
                </span>
              )}
            </div>

            {q.fail_text && q.fail_text !== reason && (
              <p className="text-[13px] text-white/70 leading-snug break-words">{q.fail_text}</p>
            )}

            {/* FEAT-229: what the failure cost and what the parcel turned into */}
            {failPenaltyText(q.penalty_reputation, q.penalty_shadow) && (
              <p className="flex items-start gap-1.5 text-xs text-white/70 break-words">
                <AlertTriangle size={13} strokeWidth={2} className="text-site-red shrink-0 mt-px" />
                <span className="min-w-0">
                  <span className="text-site-red">Штраф:</span> {failPenaltyText(q.penalty_reputation, q.penalty_shadow)}
                </span>
              </p>
            )}
            {(q.stolen_items?.length ?? 0) > 0 && (
              <p className="flex items-start gap-1.5 text-xs text-white/70 break-words">
                <Package size={13} strokeWidth={2} className="text-gold shrink-0 mt-px" />
                <span className="min-w-0">
                  <span className="text-gold">Стало краденым:</span> {issuedItemsText(q.stolen_items ?? [])}
                </span>
              </p>
            )}

            {/* FEAT-220 path of a staged quest, when the server sends it */}
            {(q.stages?.length ?? 0) > 0 && (
              <div className="flex flex-col gap-1.5">
                <span className="text-white/40 text-[11px] uppercase tracking-[0.06em]">Путь</span>
                <ol className="flex flex-col gap-1">
                  {q.stages.map((st, idx) => (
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

            <RetakeLine q={q} />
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

export default QuestFailedList;
