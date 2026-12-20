import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import {
  NPC_FATE_FILTER_LABELS,
  NPC_FATE_STATUS_LABELS,
  approveNpcFate,
  fetchNpcFates,
  rejectNpcFate,
} from '../../../api/npcFates';
import { NPC_ROLE_LABELS } from '../../../constants/npc';
import type { NpcFateEvent, NpcFateFilter, NpcFatePage } from '../../../types/quests';
import { CHIP_BTN, CountPill, ErrorLine, Spinner } from './shared';

/*
  FEAT-252 — «Судьбы жителей»: fates fired by quest turn-ins. «Ждут подтверждения» = the admin decides
  («Применить» / «Отклонить» with a note); «Ошибки и в работе» = failed (retry / reject) or still being applied;
  «Применённые и отклонённые» = the audit with the NPC's previous state (a reset of a world quest does not undo a
  fate — restore the NPC by hand from this state).
*/

const FILTERS: NpcFateFilter[] = ['pending', 'failed', 'done', 'all'];
const PAGE_SIZE = 20;
const NOTE_MAX = 500;

const STATUS_CLS: Record<string, string> = {
  pending: 'text-gold',
  queued: 'text-site-blue',
  applying: 'text-site-blue',
  applied: 'text-white/60',
  rejected: 'text-white/40',
  failed: 'text-site-red',
};

const formatDate = (iso: string | null) => (iso ? new Date(iso).toLocaleString('ru-RU') : '');

const beforeText = (row: NpcFateEvent): string | null => {
  const b = row.before_state;
  if (!b) return null;
  const parts: string[] = [];
  if (b.npc_status) parts.push(b.npc_status === 'dead' ? 'мёртв' : 'жив');
  parts.push(b.location_id ? `локация: ${row.before_location_name ?? `#${b.location_id}`}` : 'не размещён');
  parts.push(`роль: ${b.npc_role ? NPC_ROLE_LABELS[b.npc_role] ?? b.npc_role : 'нет'}`);
  if (typeof b.bio_len === 'number') parts.push(`био до правки: ${b.bio_len} симв.`);
  return parts.join(' · ');
};

interface FateCardProps {
  row: NpcFateEvent;
  canDecide: boolean;
  onChanged: (row: NpcFateEvent) => void;
}

const FateCard = ({ row, canDecide, onChanged }: FateCardProps) => {
  const [busy, setBusy] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState('');
  const decidable = row.status === 'pending' || row.status === 'failed';

  const approve = async () => {
    const dies = row.rule.die ? ' Житель умрёт — это не отменить.' : '';
    if (!window.confirm(`Применить судьбу «${row.npc_name ?? `#${row.npc_id}`}»?${dies}`)) return;
    setBusy(true);
    try {
      const updated = await approveNpcFate(row.id);
      onChanged(updated);
      if (updated.status === 'applied') toast.success('Судьба применена');
      else toast.error(`Судьба не применилась: ${updated.last_error ?? 'повторим позже'}`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось применить судьбу'));
    } finally {
      setBusy(false);
    }
  };

  const reject = async () => {
    setBusy(true);
    try {
      onChanged(await rejectNpcFate(row.id, note));
      toast.success('Судьба отклонена');
      setRejecting(false);
      setNote('');
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось отклонить судьбу'));
    } finally {
      setBusy(false);
    }
  };

  const before = beforeText(row);
  return (
    <div className="flex flex-col gap-2 rounded-card border border-white/10 p-3 sm:p-4 min-w-0">
      <div className="flex items-start gap-3 min-w-0">
        {row.npc_avatar ? (
          <img src={row.npc_avatar} alt="" className="w-10 h-10 sm:w-12 sm:h-12 rounded-full object-cover shrink-0" />
        ) : (
          <div className="w-10 h-10 sm:w-12 sm:h-12 rounded-full bg-white/[0.07] shrink-0" />
        )}
        <div className="flex flex-col gap-0.5 min-w-0 flex-1">
          <span className="text-white text-sm font-medium break-words">
            {row.npc_name ?? `Житель #${row.npc_id}`}
            {!row.npc_exists && <span className="text-site-red text-xs"> · удалён</span>}
            {row.npc_status === 'dead' && <span className="text-white/50 text-xs"> · мёртв</span>}
          </span>
          <span className="text-white/50 text-xs break-words">
            сейчас: {row.npc_location_name ?? (row.npc_exists ? 'не размещён' : '—')}
          </span>
        </div>
        <span className={`text-xs font-medium shrink-0 ${STATUS_CLS[row.status] ?? 'text-white/60'}`}>
          {NPC_FATE_STATUS_LABELS[row.status] ?? row.status}
        </span>
      </div>

      <span className="text-white/70 text-xs break-words">
        «{row.quest_title}»{row.ending_title ? `, концовка «${row.ending_title}»` : ''}
        {row.character_name ? ` — сдал(а) ${row.character_name}` : ''}
        {row.created_at ? ` · ${formatDate(row.created_at)}` : ''}
        {row.mode === 'auto' ? ' · сразу при сдаче' : ''}
      </span>

      <ul className="flex flex-col gap-0.5 pl-4 list-disc text-white/90 text-sm">
        {row.preview.map((line) => (
          <li key={line} className="break-words">
            {line}
          </li>
        ))}
      </ul>

      {row.last_error && row.status !== 'applied' && (
        <span className="text-site-red text-xs break-words">
          Ошибка: {row.last_error}
          {row.attempts ? ` (попыток: ${row.attempts})` : ''}
        </span>
      )}
      {before && <span className="text-white/40 text-xs break-words">Было до судьбы: {before}</span>}
      {(row.decided_by || row.decision_note) && (
        <span className="text-white/40 text-xs break-words">
          {row.decided_by ? `Решение: ${row.decided_by}` : ''}
          {row.decided_at ? ` · ${formatDate(row.decided_at)}` : ''}
          {row.decision_note ? ` — ${row.decision_note}` : ''}
        </span>
      )}

      {canDecide && decidable && (
        <div className="flex flex-col gap-2">
          {rejecting ? (
            <div className="flex flex-col gap-2">
              <textarea
                value={note}
                maxLength={NOTE_MAX}
                onChange={(e) => setNote(e.target.value)}
                rows={2}
                className="textarea-bordered text-sm"
                placeholder="Почему отклонено (необязательно)"
              />
              <div className="flex flex-wrap gap-2">
                <button type="button" disabled={busy} onClick={() => void reject()} className="btn-line text-sm">
                  Отклонить
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => setRejecting(false)}
                  className="text-white/60 hover:text-site-blue text-sm transition-colors"
                >
                  Отмена
                </button>
              </div>
            </div>
          ) : (
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={busy} onClick={() => void approve()} className="btn-blue text-sm">
                {busy ? 'Применяем…' : row.status === 'failed' ? 'Повторить' : 'Применить'}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => setRejecting(true)}
                className="btn-line text-sm"
              >
                Отклонить
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
};

interface NpcFateQueueProps {
  canDecide: boolean;
  /** the badge numbers of the parent tab changed */
  onCountsChanged?: () => void;
  pendingCount: number;
  failedCount: number;
}

const NpcFateQueue = ({ canDecide, onCountsChanged, pendingCount, failedCount }: NpcFateQueueProps) => {
  const [filter, setFilter] = useState<NpcFateFilter>('pending');
  const [pageNo, setPageNo] = useState(1);
  const [page, setPage] = useState<NpcFatePage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setPage(await fetchNpcFates(filter, pageNo, PAGE_SIZE));
      setError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить судьбы жителей');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [filter, pageNo]);

  useEffect(() => {
    void load();
  }, [load]);

  const changed = (row: NpcFateEvent) => {
    setPage((prev) => (prev ? { ...prev, items: prev.items.map((r) => (r.id === row.id ? row : r)) } : prev));
    onCountsChanged?.();
  };

  const pages = page ? Math.max(1, Math.ceil(page.total / PAGE_SIZE)) : 1;

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <p className="text-white/50 text-xs leading-snug max-w-3xl">
        Последствия заданий для жителей: смерть, переезд, новая роль, строка в биографии. Судьба срабатывает один раз в
        мире — при первой сдаче. Сброс мирового задания судьбу не откатывает: прежнее состояние жителя видно в карточке
        («Было до судьбы»), вернуть его можно вручную в редакторе НПС.
      </p>
      <div className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f}
            type="button"
            onClick={() => {
              setFilter(f);
              setPageNo(1);
            }}
            className={`${CHIP_BTN} ${filter === f ? 'chip-outline-active' : ''} flex items-center gap-1.5`}
          >
            {NPC_FATE_FILTER_LABELS[f]}
            {f === 'pending' && <CountPill value={pendingCount} title="Ждут подтверждения" />}
            {f === 'failed' && <CountPill value={failedCount} title="Не применились" />}
          </button>
        ))}
      </div>
      {!canDecide && (
        <span className="text-white/40 text-xs">Применять и отклонять судьбы может только тот, кто правит НПС.</span>
      )}

      {loading && !page ? (
        <Spinner />
      ) : error && !page ? (
        <ErrorLine message={error} onRetry={() => void load()} />
      ) : page && page.items.length === 0 ? (
        <p className="text-center text-white/50 text-sm py-6">Здесь пусто.</p>
      ) : page ? (
        <div className={`flex flex-col gap-3 ${loading ? 'opacity-60' : ''}`}>
          {error && <p className="text-site-red text-sm">{error}</p>}
          {page.items.map((row) => (
            <FateCard key={row.id} row={row} canDecide={canDecide} onChanged={changed} />
          ))}
          {pages > 1 && (
            <div className="flex items-center justify-center gap-3 text-sm">
              <button
                type="button"
                disabled={pageNo <= 1}
                onClick={() => setPageNo((p) => p - 1)}
                className="text-site-blue hover:text-white disabled:opacity-30 transition-colors"
              >
                Назад
              </button>
              <span className="text-white/60">
                {pageNo} / {pages}
              </span>
              <button
                type="button"
                disabled={pageNo >= pages}
                onClick={() => setPageNo((p) => p + 1)}
                className="text-site-blue hover:text-white disabled:opacity-30 transition-colors"
              >
                Вперёд
              </button>
            </div>
          )}
        </div>
      ) : null}
    </div>
  );
};

export default NpcFateQueue;
