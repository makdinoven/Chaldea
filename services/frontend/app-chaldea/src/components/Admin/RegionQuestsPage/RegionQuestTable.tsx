import { useState } from 'react';
import toast from 'react-hot-toast';
import { AlertTriangle, Pencil, Pin, StickyNote } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import {
  ANCHOR_LABELS,
  GROUP_LABELS,
  GROUP_ORDER,
  SOURCE_LABELS,
  STATE_LABELS,
  saveQuestNote,
  type RegionQuestRow,
  type RegionQuestState,
} from '../../../api/regionQuests';
import { formatServerDateTime, worldClosedByLabel } from '../../../types/quests';

/*
  FEAT-231 — the region's quests, grouped (world story → personal one-time → routine → courier → switched off).
  A row: source + where, state, holders / completed / failed (+ fail rate, average time, last completion), the world
  outcome, the pool (in today's subset / pinned), the admin note, and «Редактор» → the existing quest editor.
*/

const STATE_CHIP: Record<RegionQuestState, string> = {
  open: 'bg-stat-energy/20 text-stat-energy',
  closed: 'bg-site-red/20 text-site-red',
  waiting: 'bg-site-blue/20 text-site-blue',
  off: 'bg-white/10 text-white/60',
  gone: 'bg-stat-hp/20 text-stat-hp',
};

const formatMinutes = (m: number | null): string | null => {
  if (m === null || m === undefined) return null;
  if (m < 60) return `${Math.max(1, Math.round(m))} мин`;
  const h = m / 60;
  if (h < 48) return `${h.toFixed(h < 10 ? 1 : 0)} ч`;
  return `${(h / 24).toFixed(1)} дн`;
};

const Stat = ({ label, value }: { label: string; value: string | number }) => (
  <span className="whitespace-nowrap">
    <span className="text-white/45">{label}:</span> <span className="text-white/85">{value}</span>
  </span>
);

const NoteEditor = ({ row, onSaved }: { row: RegionQuestRow; onSaved: (note: string | null) => void }) => {
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState(row.admin_note ?? '');
  const [busy, setBusy] = useState(false);

  const save = async () => {
    setBusy(true);
    try {
      const saved = await saveQuestNote(row.quest_id, value.trim());
      onSaved(saved);
      setOpen(false);
      toast.success(saved ? 'Заметка сохранена' : 'Заметка удалена');
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось сохранить заметку'));
    } finally {
      setBusy(false);
    }
  };

  if (!open) {
    return (
      <div className="flex items-start gap-1.5 text-xs min-w-0">
        <StickyNote size={12} className="shrink-0 mt-0.5 text-white/40" />
        {row.admin_note ? (
          <span className="text-white/75 break-words whitespace-pre-line min-w-0">{row.admin_note}</span>
        ) : null}
        <button
          type="button"
          onClick={() => {
            setValue(row.admin_note ?? '');
            setOpen(true);
          }}
          className="text-site-blue hover:text-white transition-colors shrink-0"
        >
          {row.admin_note ? 'изменить' : 'Заметка'}
        </button>
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-2 min-w-0">
      <textarea
        className="textarea-bordered w-full text-sm min-h-[64px]"
        maxLength={2000}
        value={value}
        placeholder="Заметка для админов: «ждёт арта», «продолжение пишет …»"
        onChange={(e) => setValue(e.target.value)}
      />
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={busy} onClick={() => void save()} className="btn-blue !text-xs !px-4 !py-1.5">
          Сохранить
        </button>
        <button type="button" disabled={busy} onClick={() => setOpen(false)} className="btn-line !w-auto !text-xs !px-4 !py-1.5">
          Отмена
        </button>
      </div>
    </div>
  );
};

const QuestRowCard = ({
  row,
  showRegion,
  regionName,
  onEdit,
  onNoteSaved,
}: {
  row: RegionQuestRow;
  showRegion: boolean;
  regionName: string | null;
  onEdit?: (row: RegionQuestRow) => void;
  onNoteSaved: (questId: number, note: string | null) => void;
}) => {
  const source = row.source;
  const sourceLabel = SOURCE_LABELS[source.kind] ?? source.kind;
  const lastDone = formatServerDateTime(row.last_completed_at);
  const avg = formatMinutes(row.avg_completion_minutes);
  const closedAt = row.world ? formatServerDateTime(row.world.closed_at, true) : null;
  const closedBy = row.world?.closed_by ? worldClosedByLabel(row.world.closed_by) : null;

  return (
    <div className="flex flex-col gap-2 bg-white/[0.03] rounded-card p-3 sm:p-4 min-w-0">
      <div className="flex flex-col sm:flex-row sm:items-start gap-2 min-w-0">
        <div className="flex flex-col gap-1 flex-1 min-w-0">
          <div className="flex flex-wrap items-center gap-2 min-w-0">
            <span className="text-white text-sm font-medium break-words min-w-0">{row.title}</span>
            <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase shrink-0 ${STATE_CHIP[row.state]}`}>
              {STATE_LABELS[row.state] ?? row.state}
            </span>
            {row.attention_count > 0 && (
              <span
                className="flex items-center gap-1 text-site-red text-[11px] shrink-0"
                title="Пунктов «Требует внимания» по этому заданию"
              >
                <AlertTriangle size={12} />
                {row.attention_count}
              </span>
            )}
            <span className="text-white/40 text-xs">ID: {row.quest_id}</span>
          </div>
          <span className="text-xs text-white/60 break-words">
            {sourceLabel}
            {source.name ? ` «${source.name}»` : ''}
            {source.location_name ? ` · ${source.location_name}` : ''}
            {showRegion && regionName ? ` · ${regionName}` : ''}
            {row.anchor && row.anchor !== 'source' ? ` · край ${ANCHOR_LABELS[row.anchor] ?? row.anchor}` : ''}
          </span>
        </div>
        {!onEdit ? null : row.editor ? (
          <button
            type="button"
            onClick={() => onEdit(row)}
            className="btn-line !w-auto !text-xs !px-4 !py-1.5 self-start shrink-0 flex items-center gap-1.5"
          >
            <Pencil size={13} className="shrink-0" />
            Редактор
          </button>
        ) : (
          <span className="text-white/40 text-xs self-start" title="У задания не осталось источника — НПС, доски или места">
            без источника
          </span>
        )}
      </div>

      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs">
        <Stat label="Держат" value={row.holders} />
        <Stat label="Выполнено" value={row.completed} />
        <Stat label="Провалено" value={row.failed} />
        {row.fail_rate !== null && <Stat label="Провалы" value={`${Math.round(row.fail_rate * 100)}%`} />}
        {avg && <Stat label="Среднее время" value={avg} />}
        {lastDone && <Stat label="Последнее" value={lastDone} />}
      </div>

      {row.world && row.state === 'closed' && (
        <div className="text-xs text-white/70 break-words">
          {closedBy ? closedBy[0].toUpperCase() + closedBy.slice(1) : 'Закрыт'}
          {closedAt ? ` · ${closedAt}` : ''}
          {row.world.winner_name || row.world.winner_character_id ? (
            <>
              {' · '}
              {row.world.closed_by === 'target_gone' ? 'цель убил ' : 'победитель '}
              <span className="text-gold">{row.world.winner_name || `#${row.world.winner_character_id}`}</span>
            </>
          ) : null}
          {row.world.ending_title ? ` · концовка «${row.world.ending_title}»` : ''}
        </div>
      )}

      {row.pool && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-white/70">
          <span>Пул {row.pool.rotation === 'weekly' ? 'недели' : 'дня'}:</span>
          <span className={row.pool.in_today ? 'text-stat-energy' : 'text-white/50'}>
            {row.pool.in_today ? 'в сегодняшней выборке' : 'не в выборке'}
          </span>
          {row.pool.pinned && (
            <span className="flex items-center gap-1 text-gold">
              <Pin size={11} />
              закреплён
            </span>
          )}
        </div>
      )}

      <NoteEditor row={row} onSaved={(note) => onNoteSaved(row.quest_id, note)} />
    </div>
  );
};

interface RegionQuestTableProps {
  rows: RegionQuestRow[];
  showRegion: boolean;
  regionNames: Map<number, string>;
  /** absent = the viewer cannot use the quest editor (it needs the admin / moderator role) */
  onEdit?: (row: RegionQuestRow) => void;
  onNoteSaved: (questId: number, note: string | null) => void;
}

const RegionQuestTable = ({ rows, showRegion, regionNames, onEdit, onNoteSaved }: RegionQuestTableProps) => (
  <div className="flex flex-col gap-5 min-w-0">
    {GROUP_ORDER.map((group) => {
      const groupRows = rows.filter((r) => r.group === group);
      if (groupRows.length === 0) return null;
      return (
        <section key={group} className="flex flex-col gap-2.5 min-w-0">
          <h3 className="text-white/80 text-sm font-semibold uppercase tracking-[0.06em]">
            {GROUP_LABELS[group]} <span className="text-white/40 font-normal">· {groupRows.length}</span>
          </h3>
          {groupRows.map((row) => (
            <QuestRowCard
              key={row.quest_id}
              row={row}
              showRegion={showRegion}
              regionName={row.region_id ? regionNames.get(row.region_id) ?? null : 'Без края'}
              onEdit={onEdit}
              onNoteSaved={onNoteSaved}
            />
          ))}
        </section>
      );
    })}
  </div>
);

export default RegionQuestTable;
