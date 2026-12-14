// FEAT-229 — the courier part of a quest card / journal entry: «Вам выдадут: …» (items put into the bag at accept)
// and «При провале: −N репутации, тень +M» (+ «выданное станет краденым»), shown before the quest is taken.
import { AlertTriangle, Package } from 'lucide-react';
import { type QuestCourierInfo, failPenaltyText, issuedItemsText } from '../../types/quests';

interface QuestCourierLinesProps {
  info: QuestCourierInfo;
  /** the journal of a taken quest: «Выдано: …» instead of «Вам выдадут: …» */
  taken?: boolean;
}

const QuestCourierLines = ({ info, taken = false }: QuestCourierLinesProps) => {
  const issued = info.issued_items ?? [];
  const penalty = failPenaltyText(info.fail_reputation_penalty, info.fail_shadow_penalty);
  const stolen = issued.length > 0 && !!info.issued_become_stolen;
  if (issued.length === 0 && !penalty) return null;

  return (
    <div className="flex flex-col gap-1.5 text-xs sm:text-sm min-w-0">
      {issued.length > 0 && (
        <p className="flex items-start gap-2 text-white/80 break-words">
          <Package size={15} strokeWidth={2} className="text-gold shrink-0 mt-px" />
          <span className="min-w-0">
            <span className="text-gold">{taken ? 'Выдано:' : 'Вам выдадут:'}</span> {issuedItemsText(issued)}
          </span>
        </p>
      )}
      {(penalty || stolen) && (
        <p className="flex items-start gap-2 text-white/70 break-words">
          <AlertTriangle size={15} strokeWidth={2} className="text-site-red shrink-0 mt-px" />
          <span className="min-w-0">
            <span className="text-site-red">При провале:</span>{' '}
            {[penalty, stolen ? 'выданное станет краденым' : null].filter(Boolean).join('; ')}
          </span>
        </p>
      )}
    </div>
  );
};

export default QuestCourierLines;
