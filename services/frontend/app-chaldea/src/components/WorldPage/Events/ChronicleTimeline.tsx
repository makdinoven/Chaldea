import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { MotionConfig, motion } from 'motion/react';
import { Crown, MapPin, Skull } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import { WORLD_CHRONICLE_MAX_LIMIT, fetchWorldChronicle, type WorldChronicleEntry } from '../../../api/worldChronicle';
import { formatRelativeTime, formatServerDateTime } from '../../../utils/serverDate';
import { pluralRu } from '../../../utils/currency';

/** Entries further down the list stop adding delay, so a long chronicle does not crawl in */
const STAGGER_CAP = 10;

/** «Ашари», «Ашари и Грета», «Ашари и ещё 3 странника» — the main hero first, the rest counted */
const heroesLine = (entry: WorldChronicleEntry): { label: string; names: string } | null => {
  const all = [entry.character_name, ...(entry.participant_names ?? [])].filter(
    (n): n is string => typeof n === 'string' && n.trim().length > 0,
  );
  const unique = Array.from(new Set(all));
  if (unique.length === 0) return null;
  const label = unique.length === 1 ? 'Герой' : 'Герои';
  if (unique.length === 1) return { label, names: unique[0] };
  if (unique.length === 2) return { label, names: `${unique[0]} и ${unique[1]}` };
  const rest = unique.length - 1;
  return { label, names: `${unique[0]} и ещё ${rest} ${pluralRu(rest, 'странник', 'странника', 'странников')}` };
};

const ChronicleItem = ({ entry, index }: { entry: WorldChronicleEntry; index: number }) => {
  const isMob = entry.event_type === 'unique_mob_killed';
  const Icon = isMob ? Skull : Crown;
  const heroes = heroesLine(entry);
  const kicker = isMob ? 'Охота окончена' : 'Свершилось';
  const title = isMob ? entry.mob_name ?? 'Неведомое чудовище' : `«${entry.quest_title ?? 'Мировое задание'}»`;

  return (
    <motion.li
      className="relative pb-7 pl-14 last:pb-0 sm:pl-16"
      initial={{ opacity: 0, x: -14 }}
      whileInView={{ opacity: 1, x: 0 }}
      viewport={{ once: true, margin: '-40px' }}
      transition={{ duration: 0.45, delay: Math.min(index, STAGGER_CAP) * 0.07, ease: 'easeOut' }}
    >
      {/* medallion on the thread (ring, not border: the border utility does not reach this span here) */}
      <span
        className={`absolute left-0 top-0 flex h-10 w-10 items-center justify-center rounded-full bg-[rgba(14,15,21,0.92)] shadow-[0_0_12px_rgba(0,0,0,0.6)] ring-1 ${
          isMob ? 'ring-site-red/50' : 'ring-gold/60'
        }`}
      >
        <Icon size={17} strokeWidth={1.5} className={isMob ? 'text-site-red' : 'text-gold'} />
      </span>

      <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
        <span className={`text-[10px] font-medium uppercase tracking-[0.18em] ${isMob ? 'text-site-red/80' : 'text-gold/80'}`}>
          {kicker}
        </span>
        <time dateTime={entry.created_at} title={formatServerDateTime(entry.created_at)} className="text-[11px] text-white/40">
          {formatRelativeTime(entry.created_at, { style: 'long' })}
        </time>
      </div>
      <p className="mt-0.5 break-words font-serif text-lg font-semibold leading-snug text-white sm:text-xl">{title}</p>
      {!isMob && entry.ending_title && (
        <p className="break-words font-serif text-[15px] italic text-gold-light/80">{entry.ending_title}</p>
      )}
      <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
        {heroes && (
          <span className="text-white/60">
            {heroes.label}: <span className="text-white/90">{heroes.names}</span>
          </span>
        )}
        {entry.location_name &&
          (entry.location_id ? (
            <Link
              to={`/location/${entry.location_id}`}
              className="flex min-w-0 items-center gap-1 text-site-blue transition-colors duration-200 ease-site hover:text-gold-light"
            >
              <MapPin size={11} className="shrink-0" />
              <span className="truncate">{entry.location_name}</span>
            </Link>
          ) : (
            <span className="flex items-center gap-1 text-white/50">
              <MapPin size={11} className="shrink-0" />
              {entry.location_name}
            </span>
          ))}
      </div>
    </motion.li>
  );
};

/** FEAT-262: «Хроника» — closed world quests and slain unique monsters, newest first */
const ChronicleTimeline = () => {
  const [items, setItems] = useState<WorldChronicleEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setItems(await fetchWorldChronicle(WORLD_CHRONICLE_MAX_LIMIT));
      setError(null);
    } catch (err) {
      setError(apiErrorMessage(err, 'Не удалось открыть летопись'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="relative overflow-hidden rounded-card bg-site-bg px-4 py-6 shadow-card sm:px-8 sm:py-8">
      {loading && items.length === 0 ? (
        <ul className="flex flex-col gap-6" aria-label="Загрузка летописи">
          {Array.from({ length: 4 }, (_, i) => (
            <li key={i} className="flex gap-4">
              <span className="h-10 w-10 shrink-0 animate-pulse rounded-full bg-white/[0.07]" />
              <span className="flex flex-1 flex-col gap-2">
                <span className="h-3 w-24 animate-pulse rounded bg-white/[0.07]" />
                <span className="h-5 w-3/4 animate-pulse rounded bg-white/[0.07]" />
              </span>
            </li>
          ))}
        </ul>
      ) : error ? (
        <div className="flex flex-col items-center gap-3 py-10 text-center">
          <p className="text-sm text-site-red">{error}</p>
          <button type="button" onClick={() => void load()} className="btn-blue !px-5 !py-2 !text-sm">
            Повторить
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="flex flex-col items-center gap-2 py-12 text-center">
          <Crown size={28} strokeWidth={1.2} className="text-gold/50" />
          <p className="font-serif text-lg italic text-white/70">Летопись пока пуста — мир ждёт своих героев.</p>
        </div>
      ) : (
        <MotionConfig reducedMotion="user">
          <ol className="relative">
            {/* the thread of the chronicle */}
            <span
              aria-hidden
              className="absolute bottom-2 left-5 top-2 w-px bg-gradient-to-b from-gold/60 via-gold/25 to-transparent"
            />
            {items.map((entry, i) => (
              <ChronicleItem key={entry.id} entry={entry} index={i} />
            ))}
          </ol>
        </MotionConfig>
      )}
    </div>
  );
};

export default ChronicleTimeline;
