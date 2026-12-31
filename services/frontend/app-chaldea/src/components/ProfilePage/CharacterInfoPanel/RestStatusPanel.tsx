import { useEffect, useRef, useState } from 'react';
import { Flame, GlassWater, Home, LibraryBig, Trophy, Hourglass, Utensils } from 'lucide-react';
import { useAppDispatch, useAppSelector } from '../../../redux/store';
import {
  fetchAttributes,
  fetchRestStatus,
  selectRestStatus,
  selectRestStatusError,
} from '../../../redux/slices/profileSlice';
import type { RestBusyReason, SatietyInfo } from '../../../redux/slices/profileSlice';
import { RARITY_TEXT_COLORS } from '../../../constants/items';
import { PERCENTAGE_STATS, STAT_LABELS } from '../constants';
import { getHouseBuffs, percentText, type HouseBuffs } from '../../../api/houses';
import { apiErrorMessage } from '../../../api/errors';
import { HouseBuffText } from '../../pages/HousesPage/HouseBuffs';
import { parseServerDate } from '../../../utils/serverDate';

/** Local countdown tick for the satiety timer */
const TICK_MS = 30_000;
/** Periodic refetch so resource values stay current on a long-open page */
const REFRESH_MS = 5 * 60_000;

const BUSY_REASON_LABELS: Record<RestBusyReason, string> = {
  battle: 'в бою',
  dungeon: 'в подземелье',
  gathering: 'на сборе ресурсов',
};

/** "23 ч 15 мин" with minute granularity; "<1 мин" for the tail */
export const formatHoursMinutes = (totalSeconds: number): string => {
  if (totalSeconds <= 0) return '0 мин';
  if (totalSeconds < 60) return '<1 мин';
  const totalMinutes = Math.floor(totalSeconds / 60);
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours === 0) return `${minutes} мин`;
  return `${hours} ч ${minutes} мин`;
};

const formatPercent = (value: number): string =>
  Number.isInteger(value) ? String(value) : value.toFixed(1).replace(/\.0$/, '');

const formatModifier = (key: string, value: number): string => {
  const sign = value > 0 ? '+' : '';
  const suffix = PERCENTAGE_STATS.has(key) ? '%' : '';
  const shown = Number.isInteger(value) ? String(value) : String(Math.round(value * 100) / 100);
  return `${sign}${shown}${suffix}`;
};

interface SatietyCardProps {
  info: SatietyInfo;
  title: string;
  Icon: typeof Utensils;
  remaining: number;
}

/** One satiety slot (FEAT-272: food and drink are shown apart) */
const SatietyCard = ({ info, title, Icon, remaining }: SatietyCardProps) => {
  const modifiers = Object.entries(info.modifiers ?? {}).filter(([, v]) => v !== 0);
  return (
    <div className="flex flex-col gap-1 rounded-card bg-white/[0.05] px-3 py-2 min-w-0">
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-0.5">
        <span className="flex items-center gap-1.5 gold-text text-xs font-medium uppercase tracking-[0.06em]">
          <Icon size={12} className="text-gold" aria-hidden="true" />
          {title}
        </span>
        <span className="text-white/70 text-xs">
          {remaining > 0 ? `осталось ${formatHoursMinutes(remaining)}` : 'заканчивается…'}
        </span>
      </div>
      {info.source_item_name && (
        <span className={`text-sm font-medium break-words ${RARITY_TEXT_COLORS[info.rarity] ?? 'text-white'}`}>
          {info.source_item_name}
        </span>
      )}
      <span className="text-white text-xs">
        +{formatPercent(info.regen_bonus_percent)}% к восстановлению
      </span>
      {modifiers.length > 0 && (
        <ul className="flex flex-col gap-0.5 text-xs">
          {modifiers.map(([key, value]) => (
            <li key={key} className="flex justify-between gap-2">
              <span className="text-white/70 break-words">{STAT_LABELS[key] ?? key}</span>
              <span className={value > 0 ? 'text-site-blue shrink-0' : 'text-site-red shrink-0'}>
                {formatModifier(key, value)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

const RestStatusPanel = () => {
  const dispatch = useAppDispatch();
  const characterId = useAppSelector((state) => state.user.character?.id ?? null);
  const restStatus = useAppSelector(selectRestStatus);
  const restError = useAppSelector(selectRestStatusError);

  // Wall-clock moment the current restStatus snapshot was received
  const [receivedAt, setReceivedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  /** expires_at values of satieties whose expiry already triggered a refetch */
  const expiryHandledRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    setReceivedAt(Date.now());
    setNow(Date.now());
  }, [restStatus]);

  // House blessings (library, shrine) and the trophy hall bonus — FEAT-180
  const [houseBuffs, setHouseBuffs] = useState<HouseBuffs | null>(null);
  const [houseError, setHouseError] = useState<string | null>(null);

  const loadHouseBuffs = (id: number) => {
    getHouseBuffs(id)
      .then((data) => {
        setHouseBuffs(data);
        setHouseError(null);
      })
      .catch((e) => setHouseError(apiErrorMessage(e, 'Не удалось загрузить бонусы дома')));
  };

  useEffect(() => {
    setHouseBuffs(null);
    if (!characterId) return undefined;
    loadHouseBuffs(characterId);
    const id = window.setInterval(() => loadHouseBuffs(characterId), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [characterId]);

  const refresh = () => {
    if (!characterId) return;
    dispatch(fetchRestStatus(characterId));
    dispatch(fetchAttributes(characterId));
  };

  // 30 s ticker for the satiety countdown
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), TICK_MS);
    return () => window.clearInterval(id);
  }, []);

  // Refetch every 5 minutes while mounted
  useEffect(() => {
    if (!characterId) return undefined;
    const id = window.setInterval(() => {
      dispatch(fetchRestStatus(characterId));
      dispatch(fetchAttributes(characterId));
    }, REFRESH_MS);
    return () => window.clearInterval(id);
  }, [dispatch, characterId]);

  // FEAT-272: food and drink are separate slots, each with its own countdown
  const satiety = restStatus?.satiety ?? null;
  const drink = restStatus?.drink ?? null;
  const remainingOf = (info: SatietyInfo | null): number =>
    info ? Math.max(0, info.remaining_seconds - Math.floor((now - receivedAt) / 1000)) : 0;
  const remaining = remainingOf(satiety);
  const drinkRemaining = remainingOf(drink);

  // A slot ran out — reload so the bonus disappears and stats are recomputed
  useEffect(() => {
    // Once per satiety: avoids a refetch loop if the server still reports it
    const ended = [
      satiety && remaining <= 0 ? satiety.expires_at : null,
      drink && drinkRemaining <= 0 ? drink.expires_at : null,
    ].filter((v): v is string => v !== null && !expiryHandledRef.current.has(v));
    if (ended.length > 0) {
      ended.forEach((v) => expiryHandledRef.current.add(v));
      refresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [satiety, drink, remaining, drinkRemaining]);

  if (!restStatus) {
    if (restError) {
      return <p className="text-site-red text-xs">{restError}</p>;
    }
    return null;
  }

  // Expired blessings drop out locally until the next refetch
  const activeHouseBuffs = (houseBuffs?.buffs ?? []).filter(
    (b) => (parseServerDate(b.expires_at)?.getTime() ?? 0) > now,
  );
  const trophyBonus = houseBuffs?.trophy_bonus ?? 0;

  return (
    <div className="flex flex-col gap-2 w-full min-w-0 text-sm">
      <div className="flex items-start gap-2 text-white">
        <Hourglass size={14} className="mt-0.5 shrink-0 text-gold" aria-hidden="true" />
        <div className="flex flex-col min-w-0">
          <span>
            Восстановление:{' '}
            <span className="gold-text font-medium">
              {formatPercent(restStatus.regen_percent_per_hour)}% в час
            </span>
          </span>
          {!restStatus.is_resting && (
            <span className="text-white/60 text-xs">
              Приостановлено
              {restStatus.busy_reason ? `: ${BUSY_REASON_LABELS[restStatus.busy_reason]}` : ''}
            </span>
          )}
        </div>
      </div>

      {satiety && <SatietyCard info={satiety} title="Сытость" Icon={Utensils} remaining={remaining} />}
      {drink && <SatietyCard info={drink} title="Напиток" Icon={GlassWater} remaining={drinkRemaining} />}

      {(activeHouseBuffs.length > 0 || trophyBonus > 0) && (
        <div className="flex flex-col gap-1 rounded-card bg-white/[0.05] px-3 py-2 min-w-0">
          <span className="flex items-center gap-1.5 gold-text text-xs font-medium uppercase tracking-[0.06em]">
            <Home size={12} className="text-gold" aria-hidden="true" />
            Дом
          </span>
          <ul className="flex flex-col gap-1 text-xs">
            {activeHouseBuffs.map((b) => {
              const Icon = b.source === 'library' ? LibraryBig : Flame;
              return (
                <li key={`${b.source}-${b.kind}`} className="flex items-start gap-1.5 text-white">
                  <Icon size={12} className="mt-0.5 shrink-0 text-gold" aria-hidden="true" />
                  <span className="break-words min-w-0"><HouseBuffText buff={b} /></span>
                </li>
              );
            })}
            {trophyBonus > 0 && (
              <li className="flex items-start gap-1.5 text-white">
                <Trophy size={12} className="mt-0.5 shrink-0 text-site-blue" aria-hidden="true" />
                <span className="break-words min-w-0">Трофеи: +{percentText(trophyBonus)} % опыта за бои</span>
              </li>
            )}
          </ul>
        </div>
      )}

      {houseError && <p className="text-site-red text-xs">{houseError}</p>}
      {restError && <p className="text-site-red text-xs">{restError}</p>}
    </div>
  );
};

export default RestStatusPanel;
