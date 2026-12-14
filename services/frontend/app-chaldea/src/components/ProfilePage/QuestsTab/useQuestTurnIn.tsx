// FEAT-219 — turn-in flow shared by the journal, the NPC quest board and the NPC dialogue:
// a quest with reward variants opens the choice modal first; then one POST …/complete.
import { useState } from 'react';
import toast from 'react-hot-toast';
import { useAppDispatch } from '../../../redux/store';
import { getMe } from '../../../redux/slices/userSlice';
import QuestRewardChoiceModal from '../../CommonComponents/QuestRewardChoiceModal';
import type { QuestRewardChipItem } from '../../CommonComponents/QuestRewardChips';
import { QUEST_UPDATED_EVENT, type RewardOption } from '../../../types/quests';
import type { QuestCompleteResult } from './questModel';
import { announceTurnIn, isWorldTurnInConflict, turnInErrorMessage, turnInQuest } from './turnIn';

export interface TurnInTarget {
  questId: number;
  title: string;
  /** Set for an NPC turn-in (board / dialogue); omitted from the journal */
  npcId?: number | null;
  /** FEAT-222: set for a turn-in at a quest board */
  boardId?: number | null;
  rewardCurrency: number;
  rewardExp: number;
  rewardItems: QuestRewardChipItem[];
  rewardOptions: RewardOption[];
  /** FEAT-220: the ending the quest is turned in with (its bonus is already in the totals above) */
  endingTitle?: string | null;
}

interface UseQuestTurnInArgs {
  characterId: number | null;
  /** After a successful turn-in */
  onSuccess?: (target: TurnInTarget, result: QuestCompleteResult) => void | Promise<void>;
  /** After a failed one (e.g. reload the list — the reward variants may have changed) */
  onError?: (target: TurnInTarget, err: unknown) => void | Promise<void>;
}

const useQuestTurnIn = ({ characterId, onSuccess, onError }: UseQuestTurnInArgs) => {
  const [choiceTarget, setChoiceTarget] = useState<TurnInTarget | null>(null);
  const [turningInId, setTurningInId] = useState<number | null>(null);
  const dispatch = useAppDispatch();

  const submit = async (target: TurnInTarget, optionId: number | null) => {
    if (!characterId) {
      toast.error('Персонаж не найден');
      return;
    }
    setTurningInId(target.questId);
    try {
      const result = await turnInQuest({
        questId: target.questId,
        characterId,
        npcId: target.npcId,
        boardId: target.boardId,
        optionId,
      });
      announceTurnIn(result);
      setChoiceTarget(null);
      // gold / XP changed — refresh the character in the header
      void dispatch(getMe());
      await onSuccess?.(target, result);
    } catch (err) {
      const message = turnInErrorMessage(err);
      if (isWorldTurnInConflict(message)) {
        // FEAT-227: a world quest — someone else turned it in (the row moved to «Проваленные») or is turning it in
        toast.error(message, { duration: 8000 });
        window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
      } else {
        toast.error(message);
      }
      // wrong place / no gate / stale variants: close — the caller reloads the list with fresh data
      setChoiceTarget(null);
      await onError?.(target, err);
    } finally {
      setTurningInId(null);
    }
  };

  /** Start a turn-in: with reward variants — the choice modal; otherwise straight away. */
  const startTurnIn = (target: TurnInTarget) => {
    if (turningInId !== null) return;
    if (target.rewardOptions.length > 0) {
      setChoiceTarget(target);
      return;
    }
    void submit(target, null);
  };

  const modal = (
    <QuestRewardChoiceModal
      open={choiceTarget !== null}
      questTitle={choiceTarget?.title ?? ''}
      baseCurrency={choiceTarget?.rewardCurrency ?? 0}
      baseExp={choiceTarget?.rewardExp ?? 0}
      baseItems={choiceTarget?.rewardItems ?? []}
      endingTitle={choiceTarget?.endingTitle ?? null}
      options={choiceTarget?.rewardOptions ?? EMPTY_OPTIONS}
      submitting={choiceTarget !== null && turningInId === choiceTarget.questId}
      onConfirm={(optionId) => choiceTarget && void submit(choiceTarget, optionId)}
      onClose={() => setChoiceTarget(null)}
    />
  );

  return { startTurnIn, turningInId, modal };
};

const EMPTY_OPTIONS: RewardOption[] = [];

export default useQuestTurnIn;
