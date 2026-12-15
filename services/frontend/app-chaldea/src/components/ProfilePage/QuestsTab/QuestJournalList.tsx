// FEAT-151 — QuestsTab journal list (left master column of the master-detail layout).
// FEAT-166 — rows are ProfileCards with GoldIconFrame + ProgressBar.
// FEAT-221 — timer chip and party mark.
import { motion } from 'motion/react';
import { Check, Globe, Scroll, Users } from 'lucide-react';
import { MotionProfileCard } from '../shared/ProfileCard';
import GoldIconFrame from '../shared/GoldIconFrame';
import ProgressBar from '../shared/ProgressBar';
import QuestTimer from './QuestTimer';
import {
  type ActiveQuest,
  QUEST_TYPE_LABELS,
  QUEST_TYPE_TEXT_COLORS,
  isQuestComplete,
  questProgressPct,
} from './questModel';
import { WORLD_QUEST_BADGE, WORLD_QUEST_TOOLTIP } from '../../../types/quests';

interface QuestJournalListProps {
  quests: ActiveQuest[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  /** FEAT-221: a timer hit zero — re-fetch the journal */
  onExpire?: () => void;
}

const QuestJournalList = ({ quests, selectedId, onSelect, onExpire }: QuestJournalListProps) => {
  return (
    <motion.div
      initial="hidden"
      animate="visible"
      variants={{
        hidden: {},
        visible: { transition: { staggerChildren: 0.05 } },
      }}
      className="flex flex-col gap-2.5"
    >
      {quests.map((quest) => {
        const complete = isQuestComplete(quest);
        const pct = questProgressPct(quest);
        const active = quest.id === selectedId;
        const typeLabel = QUEST_TYPE_LABELS[quest.quest_type] ?? quest.quest_type;
        const typeColor = QUEST_TYPE_TEXT_COLORS[quest.quest_type] ?? 'text-white/60';
        return (
          <MotionProfileCard
            key={quest.id}
            variants={{
              hidden: { opacity: 0, y: 10 },
              visible: { opacity: 1, y: 0 },
            }}
            as="button"
            interactive
            active={active}
            onClick={() => onSelect(quest.id)}
            className="p-3"
          >
            {/* inner flex row: ProfileCard `as="button"` is `block w-full` */}
            <span className="flex items-center gap-3 min-w-0">
              <GoldIconFrame size={42}>
                <Scroll size={18} strokeWidth={1.6} className="text-gold/70" />
              </GoldIconFrame>

              <span className="flex flex-col gap-1.5 flex-1 min-w-0">
                <span className="flex items-center gap-1.5 min-w-0">
                  <span className="text-white text-[13.5px] font-medium leading-tight truncate">
                    {quest.title}
                  </span>
                  {quest.party && (
                    <Users
                      size={13}
                      strokeWidth={2}
                      className="text-rarity-epic shrink-0"
                      aria-label="Групповое задание"
                    />
                  )}
                  {/* FEAT-227: a world quest — someone else may turn it in first */}
                  {quest.is_world && (
                    <span
                      className="flex shrink-0"
                      title={`${WORLD_QUEST_BADGE}: ${WORLD_QUEST_TOOLTIP}`}
                      aria-label={WORLD_QUEST_BADGE}
                    >
                      <Globe size={13} strokeWidth={2} className="text-gold" aria-hidden />
                    </span>
                  )}
                </span>
                {/* FEAT-236: ready to turn in — same look as the «готово к сдаче» counter of the tab */}
                {complete && (
                  <span className="flex min-w-0">
                    <span className="flex items-center gap-1 px-2 py-0.5 rounded-full border border-stat-energy/[0.35] bg-stat-energy/10 shrink-0">
                      <Check size={11} strokeWidth={2.8} className="text-stat-energy shrink-0" />
                      <span className="text-[10px] font-medium uppercase tracking-[0.05em] text-stat-energy whitespace-nowrap">
                        Можно сдать
                      </span>
                    </span>
                  </span>
                )}
                {/* FEAT-221: time left */}
                {quest.ends_at_ms != null && (
                  <span className="flex min-w-0">
                    <QuestTimer quest={quest} variant="chip" onExpire={onExpire} />
                  </span>
                )}
                <span className="flex items-center gap-2 min-w-0">
                  <span
                    className={`text-[10px] font-medium uppercase tracking-[0.05em] shrink-0 ${typeColor}`}
                  >
                    {typeLabel}
                  </span>
                  {/* FEAT-220: the stage number of a staged quest */}
                  {quest.has_stages && quest.current_stage && (
                    <span className="text-[10px] text-white/50 shrink-0">
                      этап {quest.current_stage.number}
                    </span>
                  )}
                  <ProgressBar
                    value={pct}
                    max={100}
                    size="sm"
                    variant={complete ? 'energy' : 'mana'}
                    className="flex-1"
                  />
                </span>
              </span>

            </span>
          </MotionProfileCard>
        );
      })}
    </motion.div>
  );
};

export default QuestJournalList;
