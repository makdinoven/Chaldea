/**
 * FEAT-230: the quiet line under a pooled source (board / NPC) — its daily (weekly) quests change at 03:00 МСК.
 * Rendered only when some listed quest takes part in a rotation (`rotates`). Tailwind only, no React.FC.
 */
import type { QuestPoolRotation } from '../../types/quests';

interface QuestRotationHintProps {
  quests: { rotates?: QuestPoolRotation | null }[];
  className?: string;
}

const QuestRotationHint = ({ quests, className = '' }: QuestRotationHintProps) => {
  const daily = quests.some((q) => q.rotates === 'daily');
  const weekly = quests.some((q) => q.rotates === 'weekly');
  if (!daily && !weekly) return null;
  const text =
    daily && weekly
      ? 'Поручения меняются каждый день в 03:00 МСК, недельные — по понедельникам'
      : daily
        ? 'Поручения меняются каждый день (в 03:00 МСК)'
        : 'Недельные поручения меняются по понедельникам (в 03:00 МСК)';
  return <p className={`text-white/40 text-xs italic text-center ${className}`}>{text}</p>;
};

export default QuestRotationHint;
