/**
 * FEAT-242: the quiet line on a quest card before accept — a daily / weekly quest has a deadline counted from the
 * take (missing it removes the quest without a penalty). Tailwind only, no React.FC.
 */
import { CalendarClock } from 'lucide-react';
import { type QuestIssuedItem, repeatDeadlineText } from '../../types/quests';

interface QuestRepeatDeadlineHintProps {
  quest: { quest_type: string; time_limit_minutes?: number | null; issued_items?: QuestIssuedItem[] };
  className?: string;
}

const QuestRepeatDeadlineHint = ({ quest, className = '' }: QuestRepeatDeadlineHintProps) => {
  const text = repeatDeadlineText(quest);
  if (!text) return null;
  return (
    <p
      className={`flex items-start gap-1.5 text-white/55 text-xs break-words ${className}`}
      title="Не успеете — задание снимется без штрафа, его можно будет взять снова"
    >
      <CalendarClock size={13} strokeWidth={2} className="shrink-0 mt-px text-site-blue/70" />
      <span className="min-w-0">{text}</span>
    </p>
  );
};

export default QuestRepeatDeadlineHint;
