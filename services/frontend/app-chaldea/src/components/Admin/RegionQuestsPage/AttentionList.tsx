import { useState } from 'react';
import toast from 'react-hot-toast';
import { Check, Hammer, RotateCcw } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import {
  saveAttentionMark,
  type AttentionAction,
  type AttentionItem,
  type AttentionPage,
  type AttentionSeverity,
} from '../../../api/regionQuests';
import { formatServerDateTime } from '../../../types/quests';
import { CHIP_BTN, ErrorLine, Spinner } from './shared';

/*
  FEAT-231 — «Требует внимания»: what is broken or waits for a writer in the region (or in all regions).
  🔴 a closed world quest nobody continues; 🟠 a branch that can no longer happen / a quest nobody can take or finish;
  🟡 a pointless pool, a fence that cannot buy, a treasury in debt. «В работе» / «Принято» + a note are stored per item;
  an item whose fact changes comes back as new.
*/

const SEVERITY: Record<AttentionSeverity, { dot: string; label: string }> = {
  red: { dot: 'bg-stat-hp', label: 'Важно' },
  orange: { dot: 'bg-site-red', label: 'Сломано' },
  yellow: { dot: 'bg-gold', label: 'Присмотреться' },
};

const STATE_CHIP: Record<string, { text: string; cls: string }> = {
  new: { text: 'Новое', cls: 'bg-site-red/20 text-site-red' },
  in_progress: { text: 'В работе', cls: 'bg-site-blue/20 text-site-blue' },
  accepted: { text: 'Принято', cls: 'bg-white/10 text-white/60' },
};

type View = 'open' | 'accepted';

interface AttentionListProps {
  page: AttentionPage | null;
  loading: boolean;
  error: string | null;
  /** the region page shows «Без края» / «все края» — then each item names its region */
  showRegion: boolean;
  onReload: () => void;
  /** absent = the viewer cannot use the quest editor (it needs the admin / moderator role) */
  onOpenQuest?: (questId: number) => void;
}

const AttentionRow = ({
  item,
  showRegion,
  onSaved,
  onOpenQuest,
}: {
  item: AttentionItem;
  showRegion: boolean;
  onSaved: () => void;
  onOpenQuest?: (questId: number) => void;
}) => {
  const [note, setNote] = useState(item.note ?? '');
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const severity = SEVERITY[item.severity] ?? SEVERITY.yellow;
  const chip = STATE_CHIP[item.state] ?? STATE_CHIP.new;
  const updated = formatServerDateTime(item.updated_at);

  const mark = async (status: AttentionAction) => {
    setBusy(true);
    try {
      await saveAttentionMark(item.key, status, note.trim() || null, item.region_id);
      toast.success(status === 'accepted' ? 'Принято' : status === 'in_progress' ? 'Отмечено «В работе»' : 'Возвращено');
      setEditing(false);
      onSaved();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось сохранить отметку'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex flex-col gap-2 bg-white/[0.03] rounded-card p-3 min-w-0">
      <div className="flex items-start gap-2 min-w-0">
        <span className={`w-2.5 h-2.5 rounded-full shrink-0 mt-1.5 ${severity.dot}`} title={severity.label} />
        <div className="flex flex-col gap-1 flex-1 min-w-0">
          <span className="text-white text-sm break-words">{item.message}</span>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-white/50 min-w-0">
            <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase ${chip.cls}`}>{chip.text}</span>
            {showRegion && <span className="break-words">{item.region_name || 'Без края'}</span>}
            {item.quest_id && onOpenQuest && (
              <button
                type="button"
                onClick={() => onOpenQuest(item.quest_id as number)}
                className="text-site-blue hover:text-white transition-colors break-words text-left"
              >
                Открыть «{item.quest_title || `#${item.quest_id}`}»
              </button>
            )}
            {updated && (
              <span>
                {updated}
                {item.updated_by ? ` · ${item.updated_by}` : ''}
              </span>
            )}
          </div>
          {item.note && !editing && (
            <span className="text-xs text-white/70 break-words whitespace-pre-line">Заметка: {item.note}</span>
          )}
        </div>
      </div>
      {editing && (
        <textarea
          className="textarea-bordered w-full text-sm min-h-[64px]"
          maxLength={2000}
          value={note}
          placeholder="Заметка: кто взялся, что решили…"
          onChange={(e) => setNote(e.target.value)}
        />
      )}
      <div className="flex flex-wrap gap-2 sm:pl-[18px]">
        {item.state !== 'accepted' && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void mark('accepted')}
            className="btn-line !w-auto !text-xs !px-3 !py-1.5 flex items-center gap-1.5 disabled:opacity-50"
          >
            <Check size={13} className="shrink-0" />
            Принято
          </button>
        )}
        {item.state !== 'in_progress' && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void mark('in_progress')}
            className="btn-line !w-auto !text-xs !px-3 !py-1.5 flex items-center gap-1.5 disabled:opacity-50"
          >
            <Hammer size={13} className="shrink-0" />
            В работе
          </button>
        )}
        {item.state !== 'new' && (
          <button
            type="button"
            disabled={busy}
            onClick={() => void mark('open')}
            className="btn-line !w-auto !text-xs !px-3 !py-1.5 flex items-center gap-1.5 disabled:opacity-50"
          >
            <RotateCcw size={13} className="shrink-0" />
            Вернуть
          </button>
        )}
        <button
          type="button"
          disabled={busy}
          onClick={() => setEditing((v) => !v)}
          className="text-site-blue hover:text-white text-xs transition-colors px-1"
        >
          {editing ? 'Скрыть заметку' : item.note ? 'Изменить заметку' : 'Заметка'}
        </button>
      </div>
    </div>
  );
};

const AttentionList = ({ page, loading, error, showRegion, onReload, onOpenQuest }: AttentionListProps) => {
  const [view, setView] = useState<View>('open');

  if (loading && !page) return <Spinner />;
  if (error && !page) return <ErrorLine message={error} onRetry={onReload} />;
  if (!page) return null;

  const items = page.items.filter((i) => (view === 'open' ? i.state !== 'accepted' : i.state === 'accepted'));

  return (
    <div className={`flex flex-col gap-3 min-w-0 ${loading ? 'opacity-60' : ''}`}>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setView('open')}
          className={`${CHIP_BTN} ${view === 'open' ? 'chip-outline-active' : ''}`}
        >
          Открытые · {page.new + page.in_progress}
        </button>
        <button
          type="button"
          onClick={() => setView('accepted')}
          className={`${CHIP_BTN} ${view === 'accepted' ? 'chip-outline-active' : ''}`}
        >
          Принятые · {page.accepted}
        </button>
      </div>
      {items.length === 0 ? (
        <p className="text-center text-white/50 text-sm py-4">
          {view === 'open' ? 'Здесь всё в порядке — ничего не требует внимания.' : 'Принятых пунктов нет.'}
        </p>
      ) : (
        items.map((item) => (
          <AttentionRow
            key={`${item.key}:${item.state}:${item.updated_at ?? ''}`}
            item={item}
            showRegion={showRegion}
            onSaved={onReload}
            onOpenQuest={onOpenQuest}
          />
        ))
      )}
    </div>
  );
};

export default AttentionList;
