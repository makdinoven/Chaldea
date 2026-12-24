import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import {
  DONATE_COINS_LABEL,
  getTarotStatus,
  pickTarotCard,
  type TarotPicked,
  type TarotReward,
  type TarotStatus,
} from '../../../api/activities';
import { apiErrorMessage } from '../../../api/errors';
import { useCurrency } from '../../../hooks/useCurrency';
import RewardIcon from './RewardIcon';
import { TarotBack, TarotFace } from './TarotArt';
import { formatCountdown, useResetCountdown } from './useResetCountdown';

/* FEAT-265 — «Карты Таро»: six face-down arcana a day per account; pick one, the other five burn away.
   The faces never reach the client before the pick; the burned ones never at all. */

type Phase = 'idle' | 'waiting' | 'burning' | 'revealed';

const BURN_SECONDS = 1.2;
const FLIP_SECONDS = 0.9;
const EMBERS = [0.15, 0.32, 0.5, 0.66, 0.84];

/* ── a face-down card on the table ── */

interface TableCardProps {
  index: number;
  backUrl: string | null;
  phase: Phase;
  chosen: number | null;
  disabled: boolean;
  reduceMotion: boolean;
  onPick: (index: number) => void;
}

const TableCard = ({ index, backUrl, phase, chosen, disabled, reduceMotion, onPick }: TableCardProps) => {
  const isChosen = chosen === index;
  const burning = phase === 'burning' && !isChosen;
  const delay = reduceMotion ? 0 : ((index * 37) % 5) * 0.08;

  return (
    <motion.button
      type="button"
      aria-label={`Карта ${index + 1}`}
      disabled={disabled}
      onClick={() => onPick(index)}
      className="relative aspect-[7/12] w-full rounded-[10px] focus:outline-none focus-visible:ring-2 focus-visible:ring-gold disabled:cursor-default"
      initial={{ opacity: 0, y: 16 }}
      animate={
        burning
          ? reduceMotion
            ? { opacity: 0 }
            : {
              opacity: [1, 1, 0],
              y: [0, -2, -10],
              scale: [1, 0.98, 0.9],
              filter: ['brightness(1) sepia(0)', 'brightness(0.7) sepia(1) saturate(2.5)', 'brightness(0.15) sepia(1)'],
            }
          : { opacity: 1, y: isChosen && phase !== 'idle' ? -12 : 0, scale: isChosen && phase !== 'idle' ? 1.04 : 1 }
      }
      transition={
        burning
          ? { duration: reduceMotion ? 0.2 : BURN_SECONDS, delay, ease: 'easeIn', times: [0, 0.45, 1] }
          : { duration: 0.35, delay: phase === 'idle' ? index * 0.06 : 0, ease: 'easeOut' }
      }
      whileHover={disabled || reduceMotion ? undefined : { y: -8 }}
    >
      <TarotBack imageUrl={backUrl} />
      {isChosen && phase === 'waiting' && (
        <span className="pointer-events-none absolute inset-0 rounded-[10px] shadow-[0_0_24px_4px_rgba(212,175,55,0.55)] animate-pulse" />
      )}
      {burning && !reduceMotion && (
        <>
          {/* the char line rising from the bottom edge */}
          <motion.span
            className="pointer-events-none absolute inset-0 rounded-[10px] origin-bottom bg-gradient-to-t from-orange-600/90 via-amber-400/50 to-transparent mix-blend-screen"
            initial={{ scaleY: 0, opacity: 0 }}
            animate={{ scaleY: [0, 1, 1], opacity: [0, 0.9, 0] }}
            transition={{ duration: BURN_SECONDS, delay, ease: 'easeOut' }}
          />
          {EMBERS.map((x, i) => (
            <motion.span
              key={x}
              className="pointer-events-none absolute bottom-[10%] w-1 h-1 rounded-full bg-amber-300 shadow-[0_0_6px_2px_rgba(251,191,36,0.7)]"
              style={{ left: `${x * 100}%` }}
              initial={{ opacity: 0, y: 0 }}
              animate={{ opacity: [0, 1, 0], y: [0, -40 - i * 9], x: [0, (i % 2 ? 1 : -1) * (6 + i * 2)] }}
              transition={{ duration: BURN_SECONDS * 0.9, delay: delay + 0.25 + i * 0.05, ease: 'easeOut' }}
            />
          ))}
        </>
      )}
    </motion.button>
  );
};

/* ── the drawn card (3D flip) ── */

const FlipCard = ({ card, backUrl, animate, reduceMotion }: {
  card: TarotPicked; backUrl: string | null; animate: boolean; reduceMotion: boolean;
}) => (
  <div className="w-40 sm:w-56 aspect-[7/12] shrink-0 [perspective:1200px]">
    <motion.div
      className="relative w-full h-full [transform-style:preserve-3d]"
      initial={{ rotateY: animate && !reduceMotion ? 0 : 180 }}
      animate={{ rotateY: 180 }}
      transition={{ duration: animate && !reduceMotion ? FLIP_SECONDS : 0, ease: [0.4, 0, 0.2, 1] }}
    >
      <div className="absolute inset-0 [backface-visibility:hidden]">
        <TarotBack imageUrl={backUrl} />
      </div>
      <div className="absolute inset-0 [backface-visibility:hidden] [transform:rotateY(180deg)] shadow-[0_0_40px_6px_rgba(212,175,55,0.25)] rounded-[10px]">
        <TarotFace numeral={card.numeral} name={card.name} imageUrl={card.image_url} />
      </div>
    </motion.div>
  </div>
);

/* ── rewards ── */

const RewardRow = ({ reward, marksName }: { reward: TarotReward; marksName: string }) => {
  const label = {
    item: `${reward.item_name ?? 'Предмет'}${reward.amount > 1 ? ` ×${reward.amount}` : ''}`,
    active_xp: `Активный опыт: ${reward.amount}`,
    marks: `${marksName}: ${reward.amount}`,
    donate_coins: `${DONATE_COINS_LABEL}: ${reward.amount}`,
  }[reward.kind] ?? String(reward.amount);
  return (
    <li className="flex items-center gap-3">
      <RewardIcon
        variant={reward.kind}
        itemName={reward.item_name}
        itemImage={reward.item_image}
        itemRarity={reward.item_rarity}
        itemType={reward.item_type}
        quantity={reward.amount}
        marks={reward.amount}
        amount={reward.amount}
        size="sm"
      />
      <span className="text-white text-sm sm:text-base">{label}</span>
    </li>
  );
};

/* ── page ── */

const TarotPage = () => {
  const reduceMotion = Boolean(useReducedMotion());
  const { forms } = useCurrency();
  const [status, setStatus] = useState<TarotStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [phase, setPhase] = useState<Phase>('idle');
  const [chosen, setChosen] = useState<number | null>(null);
  const [fresh, setFresh] = useState<TarotPicked | null>(null);
  const [retrying, setRetrying] = useState(false);

  const load = useCallback(() => {
    getTarotStatus()
      .then((s) => {
        setStatus(s);
        setLoadError(null);
      })
      .catch((err) => setLoadError(apiErrorMessage(err, 'Не удалось загрузить карты')))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const secondsLeft = useResetCountdown(status?.seconds_until_reset, () => {
    setPhase('idle');
    setChosen(null);
    setFresh(null);
    load();
  });

  const pick = async (position: number) => {
    if (!status?.can_pick || phase !== 'idle') return;
    setChosen(position);
    setPhase('waiting');
    try {
      const result = await pickTarotCard(position);
      setFresh(result.card);
      setPhase('burning');
      window.setTimeout(() => setPhase('revealed'), (reduceMotion ? 0.25 : BURN_SECONDS + 0.5) * 1000);
      toast.success(result.retried ? 'Награда выдана' : 'Карта открыта!');
      setStatus(await getTarotStatus());
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось открыть карту'));
      setPhase('idle');
      setChosen(null);
      load();
    }
  };

  const retryPending = async (position: number) => {
    setRetrying(true);
    try {
      const result = await pickTarotCard(position);
      toast.success('Награда выдана');
      setFresh(result.card);
      setStatus(await getTarotStatus());
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось выдать награду'));
      load();
    } finally {
      setRetrying(false);
    }
  };

  // The table stays while the pick is in flight and the five burn; then the drawn card takes its place.
  const onTable = Boolean(status) && (phase === 'waiting' || phase === 'burning' || (phase === 'idle' && !status?.picked));
  const picked = onTable ? null : (phase === 'revealed' ? (fresh ?? status?.picked ?? null) : status?.picked ?? null);
  const justFlipped = phase === 'revealed' && fresh !== null;

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className="flex flex-col gap-6 sm:gap-8 py-6 sm:py-10"
    >
      <Link to="/events" className="site-link text-sm self-start">&larr; Активности</Link>

      <div className="flex flex-col gap-2">
        <h1 className="gold-text text-2xl sm:text-4xl font-medium uppercase">Карты Таро</h1>
        <p className="text-white/70 text-sm sm:text-base max-w-2xl">
          Каждый день судьба раскладывает перед тобой шесть старших арканов. Открой один — его дары получит
          выбранный персонаж, остальные сгорят. Новый расклад — в полночь по Киеву.
        </p>
      </div>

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
        <section className="relative overflow-hidden flex flex-col justify-center min-h-[420px] md:min-h-[480px] rounded-card px-3 py-6 sm:px-8 sm:py-10 bg-[radial-gradient(ellipse_at_center,rgba(60,40,90,0.45),rgba(10,8,16,0.85)_75%)] border border-gold/25 shadow-card">
          {/* table cloth glyph ring */}
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center opacity-[0.07]">
            <div className="w-[120%] aspect-square max-w-[900px] rounded-full border-[18px] border-double border-gold" />
          </div>

          {!status.configured && !status.picked && (
            <p className="relative text-white/60 text-center py-10">{status.reason ?? 'Карты Таро ещё не настроены'}</p>
          )}

          {(status.configured || phase !== 'idle') && onTable && (
            <div className="relative flex flex-col items-center gap-6">
              <p className="gold-text text-lg sm:text-xl font-medium uppercase text-center">Выбери одну карту из шести</p>
              <div className="grid grid-cols-3 sm:grid-cols-6 gap-3 sm:gap-4 lg:gap-5 w-full max-w-[300px] min-[400px]:max-w-[360px] sm:max-w-none">
                {Array.from({ length: status.positions }, (_, i) => (
                  <TableCard
                    key={i}
                    index={i}
                    backUrl={status.back_image_url}
                    phase={phase}
                    chosen={chosen}
                    disabled={!status.can_pick || phase !== 'idle'}
                    reduceMotion={reduceMotion}
                    onPick={pick}
                  />
                ))}
              </div>
              {phase === 'waiting' && <span className="text-white/70 text-sm">Карта открывается…</span>}
              {phase === 'idle' && !status.can_pick && status.reason && (
                <p className="text-site-red text-sm text-center">{status.reason}</p>
              )}
              {phase === 'idle' && status.can_pick && status.character_name && (
                <span className="text-white/50 text-xs">Дары получит: {status.character_name}</span>
              )}
            </div>
          )}

          <AnimatePresence>
            {picked && (
              <motion.div
                key="result"
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                transition={{ duration: 0.3 }}
                className="relative flex flex-col md:flex-row items-center md:items-start justify-center gap-6 md:gap-10"
              >
                <FlipCard card={picked} backUrl={status.back_image_url} animate={justFlipped} reduceMotion={reduceMotion} />
                <motion.div
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.4, delay: justFlipped && !reduceMotion ? FLIP_SECONDS : 0 }}
                  className="flex flex-col gap-4 w-full max-w-sm"
                >
                  <div className="flex flex-col gap-1 text-center md:text-left">
                    <span className="text-white/50 text-xs uppercase tracking-widest">Аркан {picked.numeral}</span>
                    <h2 className="gold-text text-xl sm:text-2xl font-medium uppercase">{picked.name}</h2>
                  </div>
                  {picked.rewards.length > 0 ? (
                    <ul className="flex flex-col gap-3">
                      {picked.rewards.map((r, i) => (
                        <RewardRow key={`${r.kind}-${i}`} reward={r} marksName={forms.name} />
                      ))}
                    </ul>
                  ) : (
                    <p className="text-white/60 text-sm">Эта карта ничего не принесла</p>
                  )}
                  {picked.character_name && (
                    <span className="text-white/50 text-xs">
                      {picked.pending ? 'Получит' : 'Получил(а)'}: {picked.character_name}
                    </span>
                  )}
                  {picked.pending ? (
                    <div className="flex flex-col gap-2">
                      <p className="text-site-red text-sm">Награда ещё не выдана — попробуй забрать её снова.</p>
                      <button
                        type="button"
                        className="btn-blue w-full sm:w-auto"
                        disabled={retrying}
                        onClick={() => retryPending(picked.position)}
                      >
                        Забрать награду
                      </button>
                    </div>
                  ) : (
                    <div className="flex flex-col gap-1 text-center md:text-left pt-2">
                      <span className="gold-text text-lg font-medium uppercase">Возвращайся завтра</span>
                      <span className="text-white/70 text-sm">
                        Новый расклад через <span className="text-white tabular-nums">{formatCountdown(secondsLeft)}</span>
                      </span>
                    </div>
                  )}
                </motion.div>
              </motion.div>
            )}
          </AnimatePresence>
        </section>
      )}
    </motion.div>
  );
};

export default TarotPage;
