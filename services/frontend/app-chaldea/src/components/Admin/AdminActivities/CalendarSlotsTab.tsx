import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import {
  adminCopyPreviousCalendar,
  adminGetCalendar,
  adminPutCalendar,
  CALENDAR_DEFAULT_MILESTONES,
  CALENDAR_MAX_MARKS,
  CALENDAR_SLOTS,
  MAX_ITEM_QUANTITY,
  type AdminCalendar,
  type CalendarTheme,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';
import { useCurrency } from '../../../hooks/useCurrency';
import ItemPicker, { type PickedItem } from './ItemPicker';
import CalendarThemeEditor from './CalendarThemeEditor';

/* FEAT-265 — admin: the 20 login-calendar slots of a month, with «copy the previous month». */

interface SlotRow {
  slot: number;
  item: PickedItem | null;
  quantity: number;
  marks: number;
  is_milestone: boolean;
}

/** Current month in Europe/Kyiv as "YYYY-MM" (the server's day boundary). */
const kyivMonthKey = (): string => {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Kyiv', year: 'numeric', month: '2-digit' })
    .formatToParts(new Date());
  const year = parts.find((p) => p.type === 'year')?.value ?? '1970';
  const month = parts.find((p) => p.type === 'month')?.value ?? '01';
  return `${year}-${month}`;
};

const emptyRows = (): SlotRow[] =>
  Array.from({ length: CALENDAR_SLOTS }, (_, i) => ({
    slot: i + 1, item: null, quantity: 1, marks: 0, is_milestone: CALENDAR_DEFAULT_MILESTONES.includes(i + 1),
  }));

const rowsFrom = (cal: AdminCalendar): SlotRow[] => {
  const rows = emptyRows();
  cal.slots.forEach((s) => {
    const row = rows[s.slot - 1];
    if (!row) return;
    row.item = s.item_id ? { id: s.item_id, name: s.item_name ?? `Предмет #${s.item_id}`, image: s.item_image } : null;
    row.quantity = s.item_id ? s.quantity || 1 : 1;
    row.marks = s.marks;
    row.is_milestone = s.is_milestone;
  });
  return rows;
};

const CalendarSlotsTab = () => {
  const { forms } = useCurrency();
  const [monthKey, setMonthKey] = useState<string>(kyivMonthKey);
  const [rows, setRows] = useState<SlotRow[]>(emptyRows);
  const [configured, setConfigured] = useState(false);
  const [previousKey, setPreviousKey] = useState<string>('');
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [theme, setTheme] = useState<CalendarTheme | null>(null);

  const load = useCallback(async (key: string) => {
    setLoading(true);
    try {
      const cal = await adminGetCalendar(key);
      setRows(rowsFrom(cal));
      setConfigured(cal.slots.length > 0);
      setPreviousKey(cal.previous_month_key);
      setTheme(cal.theme);
      setLoadError(null);
    } catch (err) {
      const msg = apiErrorMessage(err, 'Не удалось загрузить календарь');
      setLoadError(msg);
      toast.error(msg);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (/^\d{4}-\d{2}$/.test(monthKey)) load(monthKey);
  }, [monthKey, load]);

  const update = (slot: number, patch: Partial<SlotRow>) =>
    setRows((prev) => prev.map((r) => (r.slot === slot ? { ...r, ...patch } : r)));

  const handleSave = async () => {
    for (const r of rows) {
      if (!r.item && r.marks < 1) {
        toast.error(`День ${r.slot}: укажите предмет и/или ${forms.name.toLowerCase()}`);
        return;
      }
      if (r.item && (r.quantity < 1 || r.quantity > MAX_ITEM_QUANTITY)) {
        toast.error(`День ${r.slot}: количество — от 1 до ${MAX_ITEM_QUANTITY}`);
        return;
      }
      if (r.marks < 0 || r.marks > CALENDAR_MAX_MARKS) {
        toast.error(`День ${r.slot}: ${forms.name.toLowerCase()} — от 0 до ${CALENDAR_MAX_MARKS}`);
        return;
      }
    }
    setSaving(true);
    try {
      const cal = await adminPutCalendar(monthKey, rows.map((r) => ({
        slot: r.slot,
        item_id: r.item?.id ?? null,
        quantity: r.item ? r.quantity : 0,
        marks: r.marks,
        is_milestone: r.is_milestone,
      })));
      setRows(rowsFrom(cal));
      setConfigured(true);
      toast.success('Календарь сохранён');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить календарь'));
    } finally {
      setSaving(false);
    }
  };

  const handleCopy = async () => {
    if (configured && !window.confirm('Заменить слоты этого месяца копией прошлого?')) return;
    setSaving(true);
    try {
      const cal = await adminCopyPreviousCalendar(monthKey);
      setRows(rowsFrom(cal));
      setConfigured(true);
      toast.success('Слоты скопированы из прошлого месяца');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось скопировать прошлый месяц'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-col sm:flex-row sm:items-end gap-4">
        <label className="flex flex-col gap-1">
          <span className="text-white/60 text-xs">Месяц</span>
          <input
            type="month"
            className="input-underline"
            value={monthKey}
            onChange={(e) => e.target.value && setMonthKey(e.target.value)}
          />
        </label>
        <div className="flex flex-wrap gap-3">
          <button type="button" className="btn-line" onClick={handleCopy} disabled={saving || loading}>
            Скопировать {previousKey || 'прошлый месяц'}
          </button>
          <button type="button" className="btn-blue" onClick={handleSave} disabled={saving || loading}>
            {saving ? 'Сохраняем…' : 'Сохранить 20 слотов'}
          </button>
        </div>
      </div>
      <p className="text-white/50 text-xs">
        {configured ? 'Календарь этого месяца настроен.' : 'Месяц ещё не настроен — игроки увидят «Призы ещё не настроены».'}
        {' '}В каждом слоте — предмет с количеством и/или {forms.genitive}. Изменения не трогают уже полученные награды.
      </p>
      {loadError && <span className="text-site-red text-sm">{loadError}</span>}

      {!loading && !loadError && <CalendarThemeEditor key={monthKey} monthKey={monthKey} initial={theme} onSaved={setTheme} />}

      <div className={`grid grid-cols-1 lg:grid-cols-2 gap-2 ${loading ? 'opacity-50 pointer-events-none' : ''}`}>
        {rows.map((r) => (
          <div
            key={r.slot}
            className={`flex flex-col sm:flex-row sm:items-end gap-3 rounded-card border p-3 ${
              r.is_milestone ? 'border-gold/50 bg-gold/[0.05]' : 'border-white/10 bg-white/[0.04]'
            }`}
          >
            <div className="flex sm:flex-col items-center sm:items-start gap-3 sm:gap-1 w-auto sm:w-20 shrink-0">
              <span className="gold-text text-sm font-medium">День {r.slot}</span>
              <label className="flex items-center gap-1.5 text-[11px] text-white/60 cursor-pointer select-none">
                <input
                  type="checkbox"
                  className="accent-gold"
                  checked={r.is_milestone}
                  onChange={(e) => update(r.slot, { is_milestone: e.target.checked })}
                />
                Веха
              </label>
            </div>
            <label className="flex flex-col gap-1 flex-1 min-w-0">
              <span className="text-white/50 text-[11px]">Предмет</span>
              <ItemPicker value={r.item} onChange={(item) => update(r.slot, { item })} />
            </label>
            <div className="flex gap-3">
              <label className="flex flex-col gap-1">
                <span className="text-white/50 text-[11px]">Кол-во</span>
                <input
                  type="number" min={1} max={MAX_ITEM_QUANTITY} disabled={!r.item}
                  className="input-underline w-16 text-center disabled:opacity-40"
                  value={r.quantity} onChange={(e) => update(r.slot, { quantity: Number(e.target.value) })}
                />
              </label>
              <label className="flex flex-col gap-1">
                <span className="text-white/50 text-[11px]">{forms.name}</span>
                <input
                  type="number" min={0} max={CALENDAR_MAX_MARKS}
                  className="input-underline w-20 text-center"
                  value={r.marks} onChange={(e) => update(r.slot, { marks: Number(e.target.value) })}
                />
              </label>
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

export default CalendarSlotsTab;
