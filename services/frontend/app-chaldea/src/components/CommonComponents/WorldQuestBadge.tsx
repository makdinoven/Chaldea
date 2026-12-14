// FEAT-227 — the «Мировое событие» marker of a world quest (offer cards, NPC lists, journal, history).
// A world quest is unique in the world: the first one to turn it in wins, the others lose it.
import { Globe } from 'lucide-react';
import { WORLD_QUEST_BADGE, WORLD_QUEST_TOOLTIP } from '../../types/quests';

interface WorldQuestBadgeProps {
  /** `xs` — a tiny chip for list rows; `sm` — the regular chip of a card header */
  size?: 'xs' | 'sm';
  className?: string;
}

const SIZE_CLASSES: Record<NonNullable<WorldQuestBadgeProps['size']>, string> = {
  xs: 'px-1.5 py-px text-[10px] gap-1',
  sm: 'px-2 py-0.5 text-[10px] sm:text-xs gap-1',
};

const WorldQuestBadge = ({ size = 'sm', className = '' }: WorldQuestBadgeProps) => (
  <span
    className={`world-quest-badge ${SIZE_CLASSES[size]} ${className}`}
    title={WORLD_QUEST_TOOLTIP}
    aria-label={`${WORLD_QUEST_BADGE}: ${WORLD_QUEST_TOOLTIP}`}
  >
    <Globe size={size === 'xs' ? 10 : 11} strokeWidth={2} className="shrink-0" aria-hidden />
    {WORLD_QUEST_BADGE}
  </span>
);

export default WorldQuestBadge;
