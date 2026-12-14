/**
 * QuestPoolPanel — FEAT-230 «Пул заданий» of a board or an NPC giver (inside the shared QuestEditor).
 *
 * The source shows N of its M rotating daily quests per quest day and N of its weekly quests per quest week —
 * the same subset for everyone, changing at 03:00 МСК (weekly: Monday 03:00 МСК). Empty / 0 = no pool.
 * Quests flagged «Всегда на доске» are shown every day outside the pool. Preview: today and tomorrow.
 *
 * Tailwind only, no React.FC, 360px+.
 */
import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { fetchQuestPool, saveQuestPool } from '../../api/questPools';
import { apiErrorMessage } from '../../api/errors';
import type { QuestPoolDay, QuestPoolQuestRef, QuestPoolSourceKind, QuestPoolView } from '../../types/quests';

interface QuestPoolPanelProps {
  kind: QuestPoolSourceKind;
  sourceId: number;
  /** Changes whenever the source's quest list was reloaded (a quest saved / switched) — the preview follows it */
  reloadToken?: unknown;
}

const POOL_SIZE_MAX = 50;
const SIZE_RE = /^\d{0,2}$/;

const toInput = (value: number | null): string => (value ? String(value) : '');
const toSize = (value: string): number | null => {
  const n = parseInt(value, 10);
  return Number.isFinite(n) && n > 0 ? n : null;
};

const formatDay = (iso: string): string => {
  const [y, m, d] = iso.split('-');
  return y && m && d ? `${d}.${m}` : iso;
};

const summary = (n: number | null, total: number, noun: string): string =>
  n ? `${Math.min(n, total)} из ${total} ${noun}` : `${noun}: все`;

const QuestList = ({ quests, empty }: { quests: QuestPoolQuestRef[]; empty: string }) =>
  quests.length === 0 ? (
    <span className="text-white/40 text-xs">{empty}</span>
  ) : (
    <ul className="flex flex-col gap-0.5">
      {quests.map((q) => (
        <li key={q.id} className="text-white/80 text-xs break-words">
          {q.title} <span className="text-white/30">#{q.id}</span>
        </li>
      ))}
    </ul>
  );

const DayPreview = ({ day, view, place }: { day: QuestPoolDay; view: QuestPoolView; place: string }) => {
  const title = day.label === 'today' ? `Сегодня ${place}` : day.label === 'tomorrow' ? 'Завтра' : day.date;
  return (
    <div className="flex flex-col gap-2 min-w-0">
      <span className="text-gold text-xs font-medium uppercase tracking-[0.06em]">
        {title} ({formatDay(day.date)})
      </span>
      {view.daily_size ? (
        <div className="flex flex-col gap-1">
          <span className="text-white/50 text-[11px] uppercase">Ежедневные</span>
          <QuestList quests={day.daily} empty="нет ежедневных в пуле" />
        </div>
      ) : null}
      {view.weekly_size ? (
        <div className="flex flex-col gap-1">
          <span className="text-white/50 text-[11px] uppercase">
            Еженедельные (неделя с {formatDay(day.week_start)})
          </span>
          <QuestList quests={day.weekly} empty="нет еженедельных в пуле" />
        </div>
      ) : null}
    </div>
  );
};

const QuestPoolPanel = ({ kind, sourceId, reloadToken }: QuestPoolPanelProps) => {
  const [view, setView] = useState<QuestPoolView | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [daily, setDaily] = useState('');
  const [weekly, setWeekly] = useState('');
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const apply = (next: QuestPoolView) => {
    setView(next);
    setDaily(toInput(next.daily_size));
    setWeekly(toInput(next.weekly_size));
  };

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      apply(await fetchQuestPool(kind, sourceId));
    } catch (e) {
      setLoadError(apiErrorMessage(e, 'Не удалось загрузить пул заданий'));
    }
  }, [kind, sourceId]);

  useEffect(() => {
    void load();
  }, [load, reloadToken]);

  const place = kind === 'board' ? 'на доске' : 'у жителя';
  const dirty = !!view && (toSize(daily) !== view.daily_size || toSize(weekly) !== view.weekly_size);

  const handleSave = async () => {
    const d = toSize(daily);
    const w = toSize(weekly);
    if ((d ?? 0) > POOL_SIZE_MAX || (w ?? 0) > POOL_SIZE_MAX) {
      setSaveError(`Не больше ${POOL_SIZE_MAX}`);
      return;
    }
    setSaving(true);
    setSaveError(null);
    try {
      apply(await saveQuestPool(kind, sourceId, { daily_size: d, weekly_size: w }));
      toast.success('Пул сохранён');
    } catch (e) {
      setSaveError(apiErrorMessage(e, 'Не удалось сохранить пул'));
    } finally {
      setSaving(false);
    }
  };

  if (loadError) {
    return (
      <div className="flex flex-wrap items-center gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4">
        <span className="text-site-red text-xs">{loadError}</span>
        <button type="button" onClick={() => void load()} className="btn-line !w-auto !text-xs !py-1 !px-3">
          Повторить
        </button>
      </div>
    );
  }
  if (!view) return null;

  const pooled = !!(view.daily_size || view.weekly_size);

  return (
    <div
      className={`flex flex-col gap-3 rounded-card p-3 sm:p-4 min-w-0 ${
        pooled ? 'border border-gold/30 bg-gold/[0.04]' : 'bg-white/[0.03]'
      }`}
    >
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 text-left min-w-0"
        aria-expanded={open}
      >
        <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em] shrink-0">Пул заданий</span>
        <span className={`text-sm min-w-0 break-words ${pooled ? 'text-gold' : 'text-white/60'}`}>
          {pooled
            ? `${summary(view.daily_size, view.daily_total, 'ежедневных')} · ${summary(
                view.weekly_size,
                view.weekly_total,
                'еженедельных',
              )}`
            : 'выключен — видны все задания'}
        </span>
        <span className="text-site-blue text-xs sm:ml-auto shrink-0">{open ? 'Свернуть' : 'Настроить'}</span>
      </button>

      {open && (
        <>
          <span className="text-white/40 text-xs leading-snug">
            Каждый день {place} видна часть ежедневных заданий (N из M), раз в неделю — часть еженедельных. Набор
            одинаковый для всех и меняется в 03:00 МСК (еженедельные — в понедельник). Пусто или 0 — пула нет, видны
            все. Взятое задание остаётся у игрока и сдаётся как обычно, даже если ушло из набора. Разовые и
            повторяемые задания и задания с отметкой «Всегда {place}» видны всегда.
          </span>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                Ежедневные: показывать
              </span>
              <span className="flex items-center gap-2">
                <input
                  inputMode="numeric"
                  value={daily}
                  onChange={(e) => SIZE_RE.test(e.target.value) && setDaily(e.target.value)}
                  placeholder="все"
                  className="input-underline !w-20"
                />
                <span className="text-white/60 text-sm">из {view.daily_total}</span>
              </span>
            </label>
            <label className="flex flex-col gap-1">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                Еженедельные: показывать
              </span>
              <span className="flex items-center gap-2">
                <input
                  inputMode="numeric"
                  value={weekly}
                  onChange={(e) => SIZE_RE.test(e.target.value) && setWeekly(e.target.value)}
                  placeholder="все"
                  className="input-underline !w-20"
                />
                <span className="text-white/60 text-sm">из {view.weekly_total}</span>
              </span>
            </label>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={() => void handleSave()}
              disabled={!dirty || saving}
              className="btn-blue !text-sm !px-5 !py-2 disabled:opacity-50"
            >
              {saving ? 'Сохранение…' : 'Сохранить пул'}
            </button>
            {saveError && <span className="text-site-red text-xs">{saveError}</span>}
          </div>

          {view.pinned.length > 0 && (
            <div className="flex flex-col gap-1">
              <span className="text-white/50 text-[11px] uppercase">Всегда {place} (вне пула)</span>
              <QuestList quests={view.pinned} empty="" />
            </div>
          )}

          {pooled ? (
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
              {view.days.map((day) => (
                <DayPreview key={day.label} day={day} view={view} place={place} />
              ))}
            </div>
          ) : (
            <span className="text-white/40 text-xs">Предпросмотр появится, когда пул будет включён.</span>
          )}
        </>
      )}
    </div>
  );
};

export default QuestPoolPanel;
