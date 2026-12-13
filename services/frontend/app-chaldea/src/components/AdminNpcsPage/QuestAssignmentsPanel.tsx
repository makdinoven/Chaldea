import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { EntityPicker } from '../Admin/DungeonsPage/editor/pickers';
import AdminPagination from '../Admin/AdminPagination/AdminPagination';
import ConfirmDialog from '../pages/LocationPage/ConfirmDialog';
import { apiErrorMessage } from '../../api/errors';
import { formatServerDateTime } from '../../utils/serverDate';
import {
  QUEST_ASSIGNMENTS_PAGE_SIZE,
  QUEST_ASSIGNMENT_STATUS_LABELS,
  QUEST_ASSIGN_MODE_LABELS,
  fetchQuestAssignments,
  revokeQuestAssignment,
  type QuestAssignment,
  type QuestAssignmentStatus,
} from '../../api/questAssignmentsAdmin';

/*
  FEAT-224: who was given a quest by a GM — когда, кем, как, чем кончилось — with «Отозвать» for open offers.
  With `questId` it is the panel of one quest (inside the quest editor); without it — the global journal with
  quest / character filters (the «Персональные задания» page). Accepted quests are moved / failed with the
  existing progress tools (QuestProgressPanel).
*/

interface QuestAssignmentsPanelProps {
  /** One quest; none = every quest (shows the quest column and the quest filter) */
  questId?: number;
  /** Bumped by the parent after an assignment — the list re-reads */
  refreshKey?: number;
}

const STATUS_FILTERS: (QuestAssignmentStatus | null)[] = [
  null,
  'offered',
  'accepted',
  'declined',
  'revoked',
  'failed_to_assign',
];

const STATUS_BADGE: Record<QuestAssignmentStatus, string> = {
  offered: 'bg-gold/15 text-gold',
  accepted: 'bg-stat-energy/20 text-stat-energy',
  declined: 'bg-white/10 text-white/60',
  revoked: 'bg-white/10 text-white/60',
  failed_to_assign: 'bg-site-red/20 text-site-red',
};

const SHORT_DATE: Intl.DateTimeFormatOptions = {
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
};

const statusLabel = (status: string): string =>
  QUEST_ASSIGNMENT_STATUS_LABELS[status as QuestAssignmentStatus] ?? status;

const statusBadge = (status: string): string =>
  STATUS_BADGE[status as QuestAssignmentStatus] ?? 'bg-white/10 text-white/60';

const modeLabel = (mode: string): string =>
  QUEST_ASSIGN_MODE_LABELS[mode as keyof typeof QUEST_ASSIGN_MODE_LABELS] ?? mode;

const characterLabel = (row: QuestAssignment): string =>
  row.character_name ? `${row.character_name} #${row.character_id}` : `#${row.character_id} (персонаж удалён)`;

const userLabel = (u: { user_id: number; username: string | null } | null): string =>
  u ? u.username || `#${u.user_id}` : '—';

/** When the row ended (answer / revoke), as one line */
const outcomeLine = (row: QuestAssignment): string | null => {
  if (row.status === 'revoked' && row.revoked_at) {
    return `Отозвал ${userLabel(row.revoked_by)} · ${formatServerDateTime(row.revoked_at, SHORT_DATE)}`;
  }
  if ((row.status === 'accepted' || row.status === 'declined') && row.responded_at) {
    return `${statusLabel(row.status)}: ${formatServerDateTime(row.responded_at, SHORT_DATE)}`;
  }
  return null;
};

const QuestAssignmentsPanel = ({ questId, refreshKey = 0 }: QuestAssignmentsPanelProps) => {
  const global = questId == null;
  const [status, setStatus] = useState<QuestAssignmentStatus | null>(null);
  const [questFilter, setQuestFilter] = useState<number | null>(null);
  const [characterFilter, setCharacterFilter] = useState<number | null>(null);
  const [page, setPage] = useState(1);
  const [items, setItems] = useState<QuestAssignment[]>([]);
  const [total, setTotal] = useState(0);
  /** Open offers (any page) of the quest / of the whole journal */
  const [openCount, setOpenCount] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [revoking, setRevoking] = useState<QuestAssignment | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const questParam = global ? questFilter : questId;
      const [res, open] = await Promise.all([
        fetchQuestAssignments({
          quest_id: questParam,
          character_id: characterFilter,
          status,
          page,
          page_size: QUEST_ASSIGNMENTS_PAGE_SIZE,
        }),
        fetchQuestAssignments({ quest_id: questParam, character_id: characterFilter, status: 'offered', page_size: 1 }),
      ]);
      setItems(Array.isArray(res.items) ? res.items : []);
      setTotal(res.total ?? 0);
      setOpenCount(open.total ?? 0);
    } catch (e) {
      const msg = apiErrorMessage(e, 'Не удалось загрузить выдачи');
      setError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, [global, questFilter, questId, characterFilter, status, page]);

  useEffect(() => {
    load();
  }, [load, refreshKey]);

  // A new filter starts from the first page.
  const changeStatus = (next: QuestAssignmentStatus | null) => {
    setStatus(next);
    setPage(1);
  };
  const changeQuest = (next: number | null) => {
    setQuestFilter(next);
    setPage(1);
  };
  const changeCharacter = (next: number | null) => {
    setCharacterFilter(next);
    setPage(1);
  };

  const revoke = async () => {
    if (!revoking) return;
    const row = revoking;
    setRevoking(null);
    setBusyId(row.id);
    try {
      await revokeQuestAssignment(row.id);
      toast.success('Предложение отозвано');
      await load();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось отозвать предложение'));
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const totalPages = Math.max(1, Math.ceil(total / QUEST_ASSIGNMENTS_PAGE_SIZE));

  return (
    <section className="flex flex-col gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4 min-w-0">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
          {global ? 'Журнал выдач' : 'Выдано персонажам'}
        </span>
        {!loading && !error && (
          <span className="text-white/40 text-xs">
            Найдено: {total}
            {openCount != null && ` · открытых предложений: ${openCount}`}
          </span>
        )}
      </div>

      {/* Filters */}
      <div className="flex flex-wrap gap-2">
        {STATUS_FILTERS.map((s) => (
          <button
            key={s ?? 'all'}
            type="button"
            onClick={() => changeStatus(s)}
            className={`chip-outline rounded-full px-3 py-1.5 text-xs font-medium ${status === s ? 'chip-outline-active' : ''}`}
          >
            {s ? QUEST_ASSIGNMENT_STATUS_LABELS[s] : 'Все'}
          </button>
        ))}
      </div>
      <div className={`grid grid-cols-1 ${global ? 'sm:grid-cols-2' : 'sm:max-w-sm'} gap-3`}>
        {global && (
          <div className="flex flex-col gap-1 min-w-0">
            <span className="text-white/50 text-xs">Задание</span>
            <EntityPicker kind="quest" value={questFilter} onChange={changeQuest} />
          </div>
        )}
        <div className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs">Персонаж</span>
          <EntityPicker kind="character" value={characterFilter} onChange={changeCharacter} />
        </div>
      </div>

      {/* List */}
      {loading ? (
        <div className="flex items-center justify-center py-6">
          <div className="w-6 h-6 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : error ? (
        <div className="flex flex-col items-start gap-2 py-2">
          <span className="text-site-red text-sm">{error}</span>
          <button type="button" onClick={load} className="text-sm text-site-blue hover:text-white transition-colors">
            Повторить
          </button>
        </div>
      ) : items.length === 0 ? (
        <p className="text-white/50 text-sm py-3">Выдач нет</p>
      ) : (
        <ul className="flex flex-col divide-y divide-white/10">
          {items.map((row) => {
            const outcome = outcomeLine(row);
            return (
              <li key={row.id} className="flex flex-col md:flex-row md:items-start gap-2 md:gap-4 py-3 min-w-0">
                <div className="flex flex-col gap-1 min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span
                      className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase shrink-0 ${statusBadge(row.status)}`}
                    >
                      {statusLabel(row.status)}
                    </span>
                    <span className="text-white text-sm font-medium break-words">{characterLabel(row)}</span>
                    {global && (
                      <span className="text-white/70 text-sm break-words">
                        — «{row.quest_title}»
                        {row.quest_id == null ? ' (задание удалено)' : ` #${row.quest_id}`}
                      </span>
                    )}
                  </div>
                  {row.requested_character_id != null && row.requested_character_id !== row.character_id && (
                    <span className="text-white/55 text-xs break-words">
                      Выбран {row.requested_character_name || `#${row.requested_character_id}`} → лидеру отряда
                    </span>
                  )}
                  <span className="text-white/45 text-xs break-words">
                    {formatServerDateTime(row.created_at, SHORT_DATE)} · выдал {userLabel(row.assigned_by)} ·{' '}
                    {modeLabel(row.mode)}
                    {row.ignore_requirements && ' · без требований'}
                  </span>
                  {outcome && <span className="text-white/45 text-xs">{outcome}</span>}
                  {row.fail_reason && <span className="text-site-red/90 text-xs break-words">{row.fail_reason}</span>}
                  {row.message && (
                    <p className="text-white/70 text-xs whitespace-pre-wrap break-words border-l border-gold/30 pl-2">
                      {row.message}
                    </p>
                  )}
                </div>
                {row.status === 'offered' && (
                  <button
                    type="button"
                    onClick={() => setRevoking(row)}
                    disabled={busyId === row.id}
                    className="text-sm text-site-red hover:text-white transition-colors self-start shrink-0 disabled:opacity-50"
                  >
                    {busyId === row.id ? 'Отзыв...' : 'Отозвать'}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}

      <AdminPagination
        page={page}
        totalPages={totalPages}
        onPageChange={setPage}
        total={total}
        pageSize={QUEST_ASSIGNMENTS_PAGE_SIZE}
      />

      {revoking && (
        <ConfirmDialog
          title="Отозвать предложение"
          message={`Отозвать предложение задания «${revoking.quest_title}» у ${
            revoking.character_name || `персонажа #${revoking.character_id}`
          }? Игрок больше не сможет его принять.`}
          confirmLabel="Отозвать"
          danger
          onConfirm={revoke}
          onCancel={() => setRevoking(null)}
        />
      )}
    </section>
  );
};

export default QuestAssignmentsPanel;
