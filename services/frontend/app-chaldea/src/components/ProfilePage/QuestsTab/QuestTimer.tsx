// FEAT-221 — the countdown of a timed quest (journal row chip / detail block).
// Runs from `ends_at_ms` (client time of the load + server `seconds_left`), ticks every second,
// calls `onExpire` once per deadline when it hits zero (the journal re-fetches and the quest
// moves to «Проваленные»; FEAT-242: a daily / weekly deadline just removes it, no failure).
import { useEffect, useRef, useState } from 'react';
import { Hourglass } from 'lucide-react';
import {
  type ActiveQuest,
  QUEST_TIMER_CHIP_CLASSES,
  QUEST_TIMER_TEXT_CLASSES,
  formatTimeLeft,
  timerLevel,
} from './questModel';

const TICK_MS = 1000;
/** Re-fetch a moment after zero so the server surely sees the deadline as passed */
const EXPIRE_REFETCH_DELAY_MS = 1500;

/** Seconds left until `endsAtMs`, re-rendered every second while positive */
const secondsUntil = (endsAtMs: number | null | undefined): number | null =>
  endsAtMs == null ? null : Math.max(0, Math.ceil((endsAtMs - Date.now()) / 1000));

export const useCountdown = (endsAtMs: number | null | undefined): number | null => {
  const [left, setLeft] = useState<number | null>(() => secondsUntil(endsAtMs));

  useEffect(() => {
    setLeft(secondsUntil(endsAtMs));
    if (endsAtMs == null) return undefined;
    const id = window.setInterval(() => {
      const next = secondsUntil(endsAtMs);
      setLeft(next);
      if (next === 0) window.clearInterval(id);
    }, TICK_MS);
    return () => window.clearInterval(id);
  }, [endsAtMs]);

  return left;
};

/** FEAT-242: a daily / weekly deadline («срок») removes the quest quietly, a FEAT-221 limit fails it */
const expiredLabel = (quiet: boolean): string => (quiet ? 'Срок истёк' : 'Время вышло');

const timerHint = (running: boolean, quiet: boolean): string => {
  if (quiet) {
    return running
      ? 'Не успеете — задание снимется без штрафа, его можно будет взять снова. Время идёт и когда вы не в игре.'
      : 'Срок истёк — задание снимается, журнал обновляется…';
  }
  return running
    ? 'Не успеете — задание будет провалено. Время идёт и когда вы не в игре.'
    : 'Задание провалено — журнал обновляется…';
};

interface QuestTimerProps {
  quest: ActiveQuest;
  variant: 'chip' | 'block';
  /** Called once when the countdown reaches zero */
  onExpire?: () => void;
}

const QuestTimer = ({ quest, variant, onExpire }: QuestTimerProps) => {
  const left = useCountdown(quest.ends_at_ms);
  const firedFor = useRef<string | null>(null);

  useEffect(() => {
    if (left !== 0 || !onExpire) return undefined;
    const key = `${quest.id}:${quest.deadline_at ?? ''}`;
    if (firedFor.current === key) return undefined;
    firedFor.current = key;
    // not cleared on re-render: the journal must re-fetch even if this timer unmounts meanwhile
    window.setTimeout(onExpire, EXPIRE_REFETCH_DELAY_MS);
    return undefined;
  }, [left, onExpire, quest.id, quest.deadline_at]);

  if (left == null) return null;
  const level = timerLevel(left, quest.time_limit_minutes);
  const text = left > 0 ? formatTimeLeft(left) : expiredLabel(Boolean(quest.expires_quietly));

  if (variant === 'chip') {
    return (
      <span
        className={`inline-flex items-center gap-1 px-1.5 py-px rounded-full border text-[10px] font-medium font-mono tabular-nums shrink-0 ${QUEST_TIMER_CHIP_CLASSES[level]}`}
        title={left > 0 ? `Осталось ${text}` : text}
      >
        <Hourglass size={10} strokeWidth={2} className="shrink-0" />
        {text}
      </span>
    );
  }

  return (
    <div
      role="timer"
      aria-live="off"
      className={`flex items-center gap-2.5 p-3 rounded-[10px] border ${QUEST_TIMER_CHIP_CLASSES[level]}`}
    >
      <Hourglass size={18} strokeWidth={1.8} className="shrink-0" />
      <div className="flex flex-col gap-0.5 min-w-0">
        <span className={`text-[15px] font-medium font-mono tabular-nums ${QUEST_TIMER_TEXT_CLASSES[level]}`}>
          {left > 0 ? `Осталось ${text}` : text}
        </span>
        <span className="text-white/55 text-xs">
          {timerHint(left > 0, Boolean(quest.expires_quietly))}
        </span>
      </div>
    </div>
  );
};

export default QuestTimer;
