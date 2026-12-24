import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { motion, useReducedMotion } from 'motion/react';
import {
  claimCalendar,
  getCalendarStatus,
  type CalendarSlot,
  type CalendarStatus,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';
import { useCurrency } from '../../../hooks/useCurrency';
import RewardIcon from './RewardIcon';
import { formatCountdown, useResetCountdown } from './useResetCountdown';

/* FEAT-265 — «Календарь входов» as a page of an old almanac: 20 day entries a month, one claim per day opens
   the next one; milestone days are drawn bigger; a month can carry its own theme (title, flavour, picture). */

const MONTHS_RU = [
  'январь', 'февраль', 'март', 'апрель', 'май', 'июнь',
  'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь',
];

const monthTitle = (monthKey: string): string => {
  const month = Number(monthKey.split('-')[1]);
  const name = MONTHS_RU[month - 1] ?? monthKey;
  return name.charAt(0).toUpperCase() + name.slice(1);
};

const DEFAULT_FLAVOR = 'Каждый день странствий — новая запись в альманахе. Загляни сюда, чтобы забрать дар дня.';

/** Wax seal pressed onto a taken day. */
const WaxSeal = ({ big }: { big: boolean }) => (
  <span
    aria-label="Получено"
    className={`absolute -top-2 -right-2 z-10 flex items-center justify-center rounded-full rotate-[-14deg] border border-[#5e130d] bg-[radial-gradient(circle_at_35%_30%,#c2412f,#8b1f15_60%,#5e130d)] shadow-[0_2px_6px_rgba(0,0,0,0.6)] ${big ? 'w-12 h-12' : 'w-9 h-9'}`}
  >
    <span className="absolute inset-[3px] rounded-full border border-dashed border-[#f3c9a6]/40" />
    <svg viewBox="0 0 24 24" className={big ? 'w-6 h-6' : 'w-4 h-4'} fill="none" stroke="#f6d7b8" strokeWidth="2" aria-hidden="true">
      <path d="M6 12.5l4 4 8-9" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  </span>
);

const Entry = ({ slot, onClaim, busy }: { slot: CalendarSlot; onClaim: () => void; busy: boolean }) => {
  const { format } = useCurrency();
  const reduceMotion = useReducedMotion();
  const state = slot.state ?? 'upcoming';
  const big = slot.is_milestone;
  const hasItem = Boolean(slot.item_id);
  const iconSize = big ? (slot.marks > 0 && hasItem ? 'md' : 'lg') : (slot.marks > 0 && hasItem ? 'sm' : 'md');

  const frame = big
    ? 'border-gold/70 bg-gradient-to-b from-gold/[0.10] to-transparent shadow-[0_0_22px_rgba(212,175,55,0.22)]'
    : 'border-[#c9b48a]/20 bg-[#1a1611]/40';
  const stateRing = state === 'available' ? 'ring-2 ring-gold shadow-[0_0_26px_rgba(212,175,55,0.35)]' : '';
  const dim = state === 'upcoming' ? 'opacity-55' : '';

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.2, ease: 'easeOut' }}
      className={`relative flex flex-col gap-2 rounded-[6px] border p-2.5 sm:p-3 ${big ? 'col-span-2 min-h-[160px]' : 'min-h-[150px]'} ${frame} ${stateRing} ${dim}`}
    >
      {big && <span className="pointer-events-none absolute inset-[4px] rounded-[4px] border border-gold/25" />}
      <div className="relative flex items-baseline justify-between gap-2 border-b border-dashed border-[#c9b48a]/25 pb-1">
        <span className={`font-serif italic ${big ? 'text-base sm:text-lg' : 'text-sm'} ${state === 'available' ? 'text-gold' : 'text-[#e8dcc0]/80'}`}>
          День {slot.slot}
        </span>
        {big && <span className="text-[10px] uppercase tracking-[0.2em] text-gold">веха</span>}
      </div>

      <div className={`relative flex flex-1 items-center gap-3 ${big ? 'flex-row justify-center' : 'flex-col justify-center'}`}>
        <div className="flex items-center justify-center gap-1">
          {hasItem && (
            <RewardIcon
              variant="item"
              itemName={slot.item_name}
              itemImage={slot.item_image}
              itemRarity={slot.item_rarity}
              itemType={slot.item_type}
              quantity={slot.quantity}
              size={iconSize}
            />
          )}
          {slot.marks > 0 && <RewardIcon variant="marks" marks={slot.marks} size={iconSize} />}
        </div>
        <div className={`flex flex-col gap-0.5 min-w-0 ${big ? 'text-left' : 'items-center text-center w-full'}`}>
          {hasItem && (
            <span className="font-serif text-[#efe4ca] text-[11px] sm:text-xs leading-tight line-clamp-2 break-words">
              {slot.item_name ?? 'Предмет'}{slot.quantity > 1 ? ` ×${slot.quantity}` : ''}
            </span>
          )}
          {slot.marks > 0 && <span className="text-gold text-[11px] sm:text-xs">{format(slot.marks)}</span>}
        </div>
      </div>

      {state === 'claimed' && <WaxSeal big={big} />}
      {state === 'pending' && <span className="relative text-site-blue text-[10px] text-center">Выдаётся…</span>}
      {state === 'available' && (
        <div className="relative flex flex-col items-center gap-1">
          <span className="text-gold text-[10px] sm:text-[11px] text-center leading-tight">Сегодня можно забрать</span>
          <motion.button
            type="button"
            onClick={onClaim}
            disabled={busy}
            animate={reduceMotion || busy ? undefined : { scale: [1, 1.04, 1] }}
            transition={{ duration: 1.6, repeat: Infinity, ease: 'easeInOut' }}
            className="btn-blue !px-3 !py-1 text-xs disabled:opacity-50"
          >
            Забрать
          </motion.button>
        </div>
      )}
    </motion.div>
  );
};

const CalendarPage = () => {
  const [status, setStatus] = useState<CalendarStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { format } = useCurrency();

  const load = useCallback(async () => {
    try {
      setStatus(await getCalendarStatus());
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
    load();
  }, [load]);

  const secondsLeft = useResetCountdown(status?.seconds_until_reset, load);

  const handleClaim = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const result = await claimCalendar();
      const parts: string[] = [];
      if (result.reward.item_id) {
        parts.push(`${result.reward.item_name ?? 'предмет'}${result.reward.quantity > 1 ? ` ×${result.reward.quantity}` : ''}`);
      }
      if (result.reward.marks > 0) parts.push(format(result.reward.marks));
      toast.success(`День ${result.slot}: ${parts.join(' и ')}${result.character_name ? ` — ${result.character_name}` : ''}`);
      await load();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось забрать награду'));
      load();
    } finally {
      setBusy(false);
    }
  };

  const total = status?.total_slots ?? 20;
  const percent = status ? Math.min(100, (status.claimed_count / total) * 100) : 0;
  const theme = status?.theme ?? null;
  const month = status ? monthTitle(status.month_key) : '';

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className="flex flex-col gap-6 sm:gap-8 py-6 sm:py-10"
    >
      <Link to="/events" className="site-link text-sm self-start">&larr; Активности</Link>

      {loading && (
        <div className="flex items-center justify-center py-12">
          <div className="animate-spin-slow w-8 h-8 border-2 border-gold border-t-transparent rounded-full" />
        </div>
      )}

      {!loading && loadError && !status && (
        <div className="flex flex-col items-center gap-3 py-10">
          <p className="text-site-red text-center">{loadError}</p>
          <button type="button" className="btn-line" onClick={() => { setLoading(true); load(); }}>
            Повторить
          </button>
        </div>
      )}

      {status && (
        <article className="relative overflow-hidden rounded-card border border-gold/30 shadow-card bg-[linear-gradient(180deg,#191510_0%,#120f0b_55%,#0d0b08_100%)]">
          {/* ruled page + inner frame */}
          <div className="pointer-events-none absolute inset-0 opacity-[0.05] bg-[repeating-linear-gradient(180deg,transparent_0_27px,#e8dcc0_27px_28px)]" />
          <div className="pointer-events-none absolute inset-2 sm:inset-3 rounded-[10px] border border-gold/20" />

          {/* header: the month's illustration (or a soft default glow) */}
          <header className="relative">
            {theme?.image_url ? (
              <div className="relative h-32 sm:h-48">
                <img src={theme.image_url} alt="" className="absolute inset-0 w-full h-full object-cover opacity-70" draggable={false} />
                <div className="absolute inset-0 bg-gradient-to-b from-transparent via-[#191510]/40 to-[#191510]" />
              </div>
            ) : (
              <div className="h-10 sm:h-14 bg-[radial-gradient(ellipse_at_50%_0%,rgba(212,175,55,0.16),transparent_70%)]" />
            )}
            <div className={`relative flex flex-col items-center gap-2 px-5 text-center ${theme?.image_url ? '-mt-14 sm:-mt-20' : ''}`}>
              <span className="text-[10px] sm:text-xs uppercase tracking-[0.3em] text-[#c9b48a]/70">
                Альманах странника · {month}
              </span>
              <h1 className="gold-text text-2xl sm:text-4xl font-medium uppercase">
                {theme?.title || `Календарь входов`}
              </h1>
              <p className="font-serif italic text-[#e8dcc0]/75 text-sm sm:text-base max-w-xl">
                {theme?.flavor || DEFAULT_FLAVOR}
              </p>
              <span aria-hidden className="mt-1 h-px w-40 bg-gradient-to-r from-transparent via-gold/50 to-transparent" />
            </div>
          </header>

          <div className="relative flex flex-col gap-5 sm:gap-6 px-4 pb-6 pt-5 sm:px-8 sm:pb-8">
            {!status.configured ? (
              <p className="text-[#e8dcc0]/60 text-center py-8 font-serif italic">Страницы этого месяца ещё пусты — награды не настроены</p>
            ) : (
              <>
                <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3">
                  <div className="flex items-center gap-3 flex-1 max-w-md">
                    <span className="text-[#efe4ca] text-sm whitespace-nowrap">
                      Получено <span className="gold-text font-medium">{status.claimed_count}</span> из {total}
                    </span>
                    <div className="stat-bar flex-1">
                      <div className="stat-bar-fill stat-bar-stamina" style={{ width: `${percent}%` }} />
                    </div>
                  </div>
                  <span className="text-[#c9b48a]/70 text-xs sm:text-sm">
                    До конца месяца: {status.days_left_in_month} дн.
                  </span>
                </div>

                <div className="flex flex-col items-center gap-2">
                  {status.can_claim ? (
                    <button type="button" className="btn-blue w-full sm:w-auto min-w-[220px]" onClick={handleClaim} disabled={busy}>
                      {busy ? 'Забираем…' : `Забрать награду дня ${status.next_slot ?? ''}`}
                    </button>
                  ) : status.claimed_today ? (
                    <div className="flex flex-col items-center gap-1 text-center">
                      <span className="gold-text text-lg sm:text-xl font-medium uppercase">Возвращайся завтра</span>
                      <span className="text-[#e8dcc0]/70 text-sm">
                        Следующая награда через <span className="text-white tabular-nums">{formatCountdown(secondsLeft)}</span>
                      </span>
                    </div>
                  ) : (
                    status.reason && <p className="text-site-red text-sm text-center">{status.reason}</p>
                  )}
                  {status.can_claim && status.character_name && (
                    <span className="text-[#c9b48a]/60 text-xs">Награду получит: {status.character_name}</span>
                  )}
                </div>

                {/* 2 / 3 / 6 columns: four ordinary days + one milestone (two cells) fill whole rows */}
                <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 sm:gap-3 pt-2">
                  {status.slots.map((slot) => (
                    <Entry key={slot.slot} slot={slot} onClaim={handleClaim} busy={busy || !status.can_claim} />
                  ))}
                </div>

                <p className="text-[#c9b48a]/50 text-xs text-center font-serif italic">
                  Пропуск ничем не грозит: запись ждёт своего дня. С 1-го числа альманах открывается на новой странице.
                </p>
              </>
            )}
          </div>
        </article>
      )}
    </motion.div>
  );
};

export default CalendarPage;
