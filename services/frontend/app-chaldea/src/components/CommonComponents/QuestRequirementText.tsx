import { MapPin } from 'lucide-react';
import type { QuestRequirement } from '../../types/quests';

interface QuestRequirementTextProps {
  requirement: QuestRequirement;
}

/**
 * FEAT-245: the text of one «Нужно: …» line plus, for an unmet required quest, where that quest is given
 * («Где взять: Застава — Наставник»). The hint is never crossed out and is left out when the server sends none.
 */
const QuestRequirementText = ({ requirement }: QuestRequirementTextProps) => (
  <span className="min-w-0 flex flex-col gap-0.5">
    <span>{requirement.text}</span>
    {requirement.source_hint && !requirement.met && (
      <span className="flex items-start gap-1 text-gold-light/75 no-underline">
        <MapPin size={11} strokeWidth={2} className="shrink-0 mt-[3px]" aria-hidden />
        <span className="min-w-0 break-words">{requirement.source_hint}</span>
      </span>
    )}
  </span>
);

export default QuestRequirementText;
