import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { CalendarCheck, Gift, Sparkles } from 'lucide-react';
import { getDailyHints, type DailyHints } from '../../../api/activities';

/* FEAT-265 — small «something waits today» chips in the «Твой путь» hero: the login-calendar gift, the Tarot
   pick and a claimable battle-pass reward. One status call; a decorative hint, so a failure hides the chips
   and only warns in the console. Rendered only for a player with an active character (the hero checks that). */

const HINTS = [
  { key: 'calendar_available', label: 'Дар дня ждёт', to: '/events/calendar', icon: Gift },
  { key: 'tarot_available', label: 'Карта Таро не открыта', to: '/events/tarot', icon: Sparkles },
  { key: 'battle_pass_claimable', label: 'Награда пропуска ждёт', to: '/events/battle-pass', icon: CalendarCheck },
] as const;

const DailyGiftHints = () => {
  const [hints, setHints] = useState<DailyHints | null>(null);

  useEffect(() => {
    let alive = true;
    getDailyHints()
      .then((h) => alive && setHints(h))
      .catch((err) => console.warn('Daily hints unavailable:', err));
    return () => {
      alive = false;
    };
  }, []);

  const shown = hints ? HINTS.filter((h) => hints[h.key]) : [];
  if (shown.length === 0) return null;

  return (
    <div className="flex flex-wrap justify-center gap-2">
      {shown.map(({ key, label, to, icon: Icon }) => (
        <Link
          key={key}
          to={to}
          className="chip-outline flex items-center gap-1.5 rounded-full px-3 py-1 text-[11px] font-medium uppercase tracking-[0.08em] text-gold transition-colors duration-200 ease-site hover:text-white"
        >
          <Icon size={13} strokeWidth={1.7} aria-hidden="true" />
          {label}
        </Link>
      ))}
    </div>
  );
};

export default DailyGiftHints;
