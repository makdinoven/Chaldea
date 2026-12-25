import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import axios from 'axios';
import { motion } from 'motion/react';
import { Clock, Gift, Mail, MapPin, ScrollText } from 'lucide-react';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import { fetchQuestLeadsUnread, fetchQuestLetters } from '../../../api/questLeads';
import { useAppSelector } from '../../../redux/store';
import {
  type ActiveQuestWithPlace,
  type PendingRewardGrant,
  QUEST_TIMER_TEXT_CLASSES,
  formatTimeLeft,
  isObjectiveDone,
  isQuestComplete,
  questProgressPct,
  timerLevel,
  withCountdown,
} from '../../ProfilePage/QuestsTab/questModel';
import { pluralRu } from '../../../utils/currency';
import { currentPlace } from './currentPlace';

/** How many active quests the hero shows before «Ещё N» */
const HERO_QUESTS_LIMIT = 6;
/** The countdown of a limited quest is redrawn this often (minutes are enough here) */
const TIMER_TICK_MS = 30_000;
const JOURNAL_LINK = '/profile?tab=quests';
const LEADS_LINK = '/profile?tab=quests&view=leads';

interface QuestRowProps {
  quest: ActiveQuestWithPlace;
  nowMs: number;
  index: number;
}

/** «Сдать: Грета · Хопфенау» when done, otherwise the next unfinished objective and where the quest leads */
const questWhere = (quest: ActiveQuestWithPlace): { step: string; place: string | null } => {
  const turnInPlace =
    [quest.turn_in_npc_name, quest.turn_in_location_name ?? quest.turn_in_board_name].filter(Boolean).join(' · ') || null;
  if (isQuestComplete(quest)) {
    return { step: quest.can_turn_in_from_journal !== false ? 'Готово — можно сдать из журнала' : 'Готово — осталось сдать', place: turnInPlace };
  }
  const next = quest.objectives.find((o) => !isObjectiveDone(o));
  return {
    step: next ? next.description : quest.current_stage?.title ?? 'В процессе',
    place: turnInPlace ?? quest.board_location_name ?? null,
  };
};

const QuestRow = ({ quest, nowMs, index }: QuestRowProps) => {
  const navigate = useNavigate();
  const pct = questProgressPct(quest);
  const { step, place } = questWhere(quest);
  const secondsLeft = quest.ends_at_ms ? Math.max(0, Math.round((quest.ends_at_ms - nowMs) / 1000)) : null;
  const done = isQuestComplete(quest);

  return (
    <motion.li
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.35, delay: 0.1 + index * 0.08, ease: 'easeOut' }}
    >
      <button
        type="button"
        onClick={() => navigate(JOURNAL_LINK)}
        className="hover-gold-overlay group block w-full rounded-card border border-white/[0.06] bg-black/30 px-3.5 py-2 text-left transition-colors duration-200 ease-site hover:border-gold/25"
      >
        <span className="relative z-10 flex flex-col gap-1">
          <span className="flex items-center justify-between gap-3">
            <span className="min-w-0 truncate text-[13px] font-medium text-white sm:text-sm" title={quest.title}>
              {quest.is_world && <span className="mr-1.5 text-[10px] uppercase tracking-[0.1em] text-gold">мировое</span>}
              {quest.title}
            </span>
            {secondsLeft !== null && (
              <span
                className={`flex shrink-0 items-center gap-1 text-[11px] ${QUEST_TIMER_TEXT_CLASSES[timerLevel(secondsLeft, quest.time_limit_minutes)]}`}
              >
                <Clock size={11} />
                {secondsLeft > 0 ? formatTimeLeft(secondsLeft) : 'время вышло'}
              </span>
            )}
          </span>
          {/* one subline: what to do next, then where */}
          <span className="flex min-w-0 items-center gap-1.5 text-[11px] sm:text-xs" title={place ? `${step} · ${place}` : step}>
            <span className={`min-w-0 truncate ${done ? 'text-gold-light' : 'text-white/60'}`}>{step}</span>
            {place && (
              <span className="flex min-w-0 shrink items-center gap-1 text-site-blue">
                <MapPin size={10} className="shrink-0" />
                <span className="truncate">{place}</span>
              </span>
            )}
          </span>
          <span className="flex items-center gap-2">
            <span className="h-[2px] flex-1 overflow-hidden rounded-full bg-white/10">
              <span
                className="block h-full rounded-full bg-gradient-to-r from-gold-dark via-gold to-gold-light transition-[width] duration-700 ease-site"
                style={{ width: `${pct}%` }}
              />
            </span>
            <span className="w-7 text-right text-[10px] text-white/40">{pct}%</span>
          </span>
        </span>
      </button>
    </motion.li>
  );
};

interface SealProps {
  to: string;
  icon: typeof Gift;
  count: number;
  label: string;
}

/** A wax-seal tile: a red-gold disc with the count, a short label */
const Seal = ({ to, icon: Icon, count, label }: SealProps) => (
  <Link
    to={to}
    className="hover-gold-overlay flex min-w-0 items-center gap-3 rounded-card border border-gold/15 bg-black/30 px-3 py-2.5 transition-colors duration-200 ease-site hover:border-gold/35"
  >
    <span className="relative z-10 flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-[radial-gradient(circle_at_35%_30%,#F37753_0%,#8a2f1e_70%,#4a1a12_100%)] shadow-[0_0_0_2px_rgb(var(--gold)/0.25),0_2px_6px_rgba(0,0,0,0.5)]">
      <Icon size={15} className="text-gold-light" strokeWidth={1.8} />
      <span className="absolute -right-1 -top-1 flex h-[18px] min-w-[18px] items-center justify-center rounded-full border border-gold/60 bg-[rgba(14,15,21,0.95)] px-1 text-[10px] font-medium text-gold-light">
        {count}
      </span>
    </span>
    <span className="relative z-10 min-w-0 text-xs leading-snug text-white/80">{label}</span>
  </Link>
);

/** FEAT-262 (B, right): «Дела в пути» — up to 3 active quests, then unread leads / undelivered rewards */
const JourneyDeeds = () => {
  const character = useAppSelector((state) => state.user.character);
  const characterId = character?.id ?? null;

  const [quests, setQuests] = useState<ActiveQuestWithPlace[]>([]);
  const [questsLoading, setQuestsLoading] = useState(true);
  const [questsError, setQuestsError] = useState<string | null>(null);
  const [leadsUnread, setLeadsUnread] = useState(0);
  const [pendingRewards, setPendingRewards] = useState(0);
  const [sealedLetters, setSealedLetters] = useState(0);
  const [sealsError, setSealsError] = useState<string | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());

  const loadQuests = useCallback(async () => {
    if (!characterId) return;
    setQuestsLoading(true);
    try {
      const res = await axios.get<ActiveQuestWithPlace[]>(`${BASE_URL}/locations/quests/active`, {
        params: { character_id: characterId },
      });
      setQuests(withCountdown(Array.isArray(res.data) ? res.data : []));
      setNowMs(Date.now());
      setQuestsError(null);
    } catch (err) {
      setQuestsError(apiErrorMessage(err, 'Не удалось загрузить активные задания'));
    } finally {
      setQuestsLoading(false);
    }
  }, [characterId]);

  useEffect(() => {
    void loadQuests();
  }, [loadQuests]);

  // The seals are independent: one failing request must not hide the other, nor the quests
  useEffect(() => {
    if (!characterId) return;
    let alive = true;
    const errors: string[] = [];
    Promise.allSettled([
      fetchQuestLeadsUnread(characterId),
      fetchQuestLetters(characterId),
      axios.get<PendingRewardGrant[]>(`${BASE_URL}/locations/quests/rewards/pending`, {
        params: { character_id: characterId },
      }),
    ]).then(([leads, letters, rewards]) => {
      if (!alive) return;
      if (leads.status === 'fulfilled') setLeadsUnread(leads.value);
      else errors.push(apiErrorMessage(leads.reason, 'Не удалось проверить новые зацепки'));
      if (letters.status === 'fulfilled') setSealedLetters(letters.value.filter((l) => l.sealed).length);
      else errors.push(apiErrorMessage(letters.reason, 'Не удалось проверить письма'));
      if (rewards.status === 'fulfilled') setPendingRewards(Array.isArray(rewards.value.data) ? rewards.value.data.length : 0);
      else errors.push(apiErrorMessage(rewards.reason, 'Не удалось проверить невыданные награды'));
      setSealsError(errors.length ? errors.join('. ') : null);
    });
    return () => {
      alive = false;
    };
  }, [characterId]);

  const hasTimers = quests.some((q) => q.ends_at_ms);
  useEffect(() => {
    if (!hasTimers) return;
    const id = setInterval(() => setNowMs(Date.now()), TIMER_TICK_MS);
    return () => clearInterval(id);
  }, [hasTimers]);

  const shown = quests.slice(0, HERO_QUESTS_LIMIT);
  const more = quests.length - shown.length;
  const place = currentPlace(character);

  const journalLinkClass =
    'text-xs uppercase tracking-[0.1em] text-white/60 transition-colors duration-200 ease-site hover:text-site-blue';

  return (
    // fills the column (the hero gives it the portrait's height on md+): list on top, links and seals at the bottom
    <div className="flex min-h-full min-w-0 flex-1 flex-col gap-3">
      {questsLoading && quests.length === 0 ? (
        <ul className="flex flex-col gap-2" aria-label="Загрузка заданий">
          {Array.from({ length: 3 }, (_, i) => (
            <li key={i} className="h-[58px] animate-pulse rounded-card bg-white/[0.05]" />
          ))}
        </ul>
      ) : questsError ? (
        <div className="flex flex-col items-start gap-2 rounded-card border border-site-red/20 bg-black/30 px-4 py-3">
          <p className="text-sm text-site-red">{questsError}</p>
          <button type="button" onClick={() => void loadQuests()} className="text-xs text-white/70 transition-colors duration-200 ease-site hover:text-site-blue">
            Повторить
          </button>
        </div>
      ) : shown.length === 0 ? (
        <div className="flex flex-1 flex-col items-center justify-center rounded-card border border-dashed border-white/10 bg-black/20 px-4 py-6 text-center">
          <p className="font-serif text-lg italic text-white/75">Сейчас дел нет.</p>
          <p className="mt-1 text-sm text-white/50">Загляни на доску заданий или поговори с жителями.</p>
          <span className="mt-3 flex flex-wrap items-center justify-center gap-x-5 gap-y-2">
            {place && (
              <Link to={place.to} className="inline-flex items-center gap-1.5 text-sm text-site-blue transition-colors duration-200 ease-site hover:text-gold-light">
                <MapPin size={13} />
                {place.label}
              </Link>
            )}
            <Link to={JOURNAL_LINK} className={journalLinkClass}>
              Весь журнал →
            </Link>
          </span>
        </div>
      ) : (
        <ul className="flex flex-col gap-2">
          {shown.map((q, i) => (
            <QuestRow key={q.id} quest={q} nowMs={nowMs} index={i} />
          ))}
        </ul>
      )}

      <div className="mt-auto flex flex-col gap-3">
        {shown.length > 0 && (
          <Link to={JOURNAL_LINK} className={`self-end ${journalLinkClass}`}>
            {more > 0 ? `Ещё ${more} ${pluralRu(more, 'задание', 'задания', 'заданий')} →` : 'Весь журнал →'}
          </Link>
        )}

        {(leadsUnread > 0 || sealedLetters > 0 || pendingRewards > 0) && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-[repeat(auto-fit,minmax(170px,1fr))]">
            {leadsUnread > 0 && (
              <Seal
                to={LEADS_LINK}
                icon={ScrollText}
                count={leadsUnread}
                label={`${pluralRu(leadsUnread, 'Новая зацепка', 'Новые зацепки', 'Новых зацепок')} в записной книжке`}
              />
            )}
            {sealedLetters > 0 && (
              <Seal
                to={place?.to ?? LEADS_LINK}
                icon={Mail}
                count={sealedLetters}
                label={`${pluralRu(sealedLetters, 'Запечатанное письмо', 'Запечатанных письма', 'Запечатанных писем')} — вскрывается постом`}
              />
            )}
            {pendingRewards > 0 && (
              <Seal
                to={JOURNAL_LINK}
                icon={Gift}
                count={pendingRewards}
                label={`${pluralRu(pendingRewards, 'Награда ждёт', 'Награды ждут', 'Наград ждут')} выдачи`}
              />
            )}
          </div>
        )}
        {sealsError && <p className="text-xs text-site-red">{sealsError}</p>}
      </div>
    </div>
  );
};

export default JourneyDeeds;
