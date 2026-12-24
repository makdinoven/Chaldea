import { useEffect, useState } from 'react';
import { Award, CloudSnow, Droplet, Moon, Star, Sun, Wind, Zap, type LucideIcon } from 'lucide-react';
import { useAppDispatch, useAppSelector } from '../../../redux/store';
import { fetchGameTime } from '../../../redux/actions/gameTimeActions';
import { SEGMENT_LABELS } from '../../../utils/gameTime';

/** Re-check the clock so the greeting turns over at the hour boundary */
const CLOCK_TICK_MS = 60_000;

const SEGMENT_ICON: Record<string, LucideIcon> = {
  spring: Droplet,
  summer: Sun,
  autumn: Wind,
  winter: CloudSnow,
  beltane: Zap,
  lughnasad: Award,
  samhain: Moon,
  imbolc: Star,
};

/** The player's own local hour → the greeting: 5–11 morning, 12–17 day, 18–22 evening, 23–4 night */
export const greetingForHour = (hour: number): string => {
  if (hour >= 5 && hour <= 11) return 'Доброе утро';
  if (hour >= 12 && hour <= 17) return 'Добрый день';
  if (hour >= 18 && hour <= 22) return 'Добрый вечер';
  return 'Доброй ночи';
};

const GameDate = () => {
  const dispatch = useAppDispatch();
  const computed = useAppSelector((state) => state.gameTime.computed);
  const loading = useAppSelector((state) => state.gameTime.loading);
  const error = useAppSelector((state) => state.gameTime.error);

  useEffect(() => {
    // a failure leaves `computed` null without changing it — no refetch loop
    if (!computed) dispatch(fetchGameTime());
  }, [dispatch, computed]);

  if (error && !computed) {
    return <span className="text-xs text-site-red">Не удалось узнать игровую дату</span>;
  }
  if (!computed) {
    return loading ? <span className="h-4 w-44 animate-pulse rounded bg-white/10" /> : null;
  }

  const Icon = SEGMENT_ICON[computed.segment_name] ?? Moon;
  const parts = [
    SEGMENT_LABELS[computed.segment_name] ?? computed.segment_name,
    computed.week ? `${computed.week}-я неделя` : null,
    `${computed.year} год`,
  ].filter((p): p is string => Boolean(p));

  return (
    <span className="flex w-fit items-center gap-2 rounded-full bg-black/45 py-1 pl-1 pr-4 text-xs uppercase tracking-[0.12em] text-white/80 backdrop-blur-sm sm:text-[13px]">
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-gold/30 bg-black/30">
        <Icon size={14} className="text-gold" strokeWidth={1.6} />
      </span>
      <span>
        {parts.map((p, i) => (
          <span key={p}>
            {i > 0 && <span className="mx-1.5 text-gold/60">·</span>}
            <span className={i === 0 ? 'gold-text font-medium' : ''}>{p}</span>
          </span>
        ))}
      </span>
    </span>
  );
};

/** FEAT-262 (A): «Добрый вечер, Ашари» on the left, today in Эйдонэя on the right */
const Greeting = () => {
  const characterName = useAppSelector((state) => state.user.character?.name ?? null);
  const username = useAppSelector((state) => state.user.username);
  const [hour, setHour] = useState(() => new Date().getHours());

  useEffect(() => {
    const id = setInterval(() => setHour(new Date().getHours()), CLOCK_TICK_MS);
    return () => clearInterval(id);
  }, []);

  const name = characterName || username;

  return (
    <section className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
      <h1 className="min-w-0 font-serif text-[28px] font-medium italic leading-tight text-white/90 sm:text-[34px]">
        {greetingForHour(hour)}
        {name && (
          <>
            ,{' '}
            <span className="gold-text not-italic break-words">{name}</span>
          </>
        )}
      </h1>
      <GameDate />
    </section>
  );
};

export default Greeting;
