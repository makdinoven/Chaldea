import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'motion/react';
import {
  getCalendarStatus,
  getTarotStatus,
  type CalendarStatus,
  type TarotStatus,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';

/* FEAT-265 — the «Карты Таро» and «Календарь входов» cards of the «Активности» hub. */

type Tone = 'ready' | 'done' | 'muted' | 'error';

const TONE_CLASS: Record<Tone, string> = {
  ready: 'text-gold',
  done: 'text-white/60',
  muted: 'text-white/40',
  error: 'text-site-red',
};

interface CardProps {
  to: string;
  title: string;
  description: string;
  statusText: string | null;
  tone: Tone;
  cta: string;
  icon: ReactNode;
}

const ActivityCard = ({ to, title, description, statusText, tone, cta, icon }: CardProps) => (
  <motion.div whileHover={{ scale: 1.01 }} transition={{ duration: 0.15, ease: 'easeOut' }}>
    <Link to={to} className="group block h-full">
      <div className="gold-outline hover-gold-overlay relative h-full rounded-card gray-bg p-5 sm:p-6 transition-shadow duration-200 ease-site shadow-card hover:shadow-hover">
        <div className="relative z-10 flex items-start gap-4">
          <div className="shrink-0 w-12 h-12 sm:w-14 sm:h-14 rounded-full flex items-center justify-center bg-gold/[0.08] border border-gold/40 text-gold">
            {icon}
          </div>
          <div className="flex flex-col gap-2 min-w-0">
            <h2 className="gold-text text-lg sm:text-xl font-medium uppercase">{title}</h2>
            <p className="text-white/70 text-sm">{description}</p>
            <span className={`text-sm ${TONE_CLASS[tone]}`}>{statusText ?? '…'}</span>
            <span className="text-site-blue text-sm group-hover:underline">{cta} &rarr;</span>
          </div>
        </div>
      </div>
    </Link>
  </motion.div>
);

const CardsIcon = () => (
  <svg viewBox="0 0 24 24" className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
    <rect x="3" y="5" width="10" height="15" rx="1.5" transform="rotate(-10 8 12.5)" />
    <rect x="10" y="4" width="10" height="15" rx="1.5" transform="rotate(8 15 11.5)" />
    <path d="M15 8.5l.9 2.1 2.1.9-2.1.9-.9 2.1-.9-2.1-2.1-.9 2.1-.9z" fill="currentColor" stroke="none" />
  </svg>
);

const CalendarIcon = () => (
  <svg viewBox="0 0 24 24" className="w-7 h-7" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
    <rect x="3.5" y="5" width="17" height="15" rx="2" />
    <path d="M3.5 10h17M8 3v4M16 3v4" />
    <path d="M8.5 14.5l2 2 4-4" />
  </svg>
);

const tarotLine = (s: TarotStatus): [string, Tone] => {
  if (s.picked?.pending) return ['Награда ждёт выдачи', 'ready'];
  if (s.picked) return [`Сегодня выпал аркан «${s.picked.name ?? s.picked.numeral}» — возвращайся завтра`, 'done'];
  if (s.can_pick) return ['Шесть карт ждут — выбери одну', 'ready'];
  return [s.reason ?? 'Недоступно', 'muted'];
};

const calendarLine = (s: CalendarStatus): [string, Tone] => {
  if (s.can_claim) return [`Награда дня ${s.next_slot} ждёт · получено ${s.claimed_count} из ${s.total_slots}`, 'ready'];
  if (s.claimed_today) return [`Получено ${s.claimed_count} из ${s.total_slots} — возвращайся завтра`, 'done'];
  return [s.reason ?? 'Недоступно', 'muted'];
};

const ActivityCards = () => {
  const [tarot, setTarot] = useState<[string, Tone] | null>(null);
  const [calendar, setCalendar] = useState<[string, Tone] | null>(null);

  useEffect(() => {
    let alive = true;
    getTarotStatus()
      .then((s) => alive && setTarot(tarotLine(s)))
      .catch((err) => alive && setTarot([apiErrorMessage(err, 'Не удалось загрузить карты Таро'), 'error']));
    getCalendarStatus()
      .then((s) => alive && setCalendar(calendarLine(s)))
      .catch((err) => alive && setCalendar([apiErrorMessage(err, 'Не удалось загрузить календарь'), 'error']));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4 sm:gap-5">
      <ActivityCard
        to="/events/tarot"
        title="Карты Таро"
        description="Каждый день — шесть старших арканов. Откройте один и заберите его дары, остальные сгорят."
        statusText={tarot?.[0] ?? null}
        tone={tarot?.[1] ?? 'muted'}
        cta="Открыть расклад"
        icon={<CardsIcon />}
      />
      <ActivityCard
        to="/events/calendar"
        title="Календарь входов"
        description="Заходите в игру и забирайте награду дня — 20 наград каждый месяц."
        statusText={calendar?.[0] ?? null}
        tone={calendar?.[1] ?? 'muted'}
        cta="Открыть календарь"
        icon={<CalendarIcon />}
      />
    </div>
  );
};

export default ActivityCards;
