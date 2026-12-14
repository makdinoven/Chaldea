// FEAT-223 — taking a quest offered by a note or a place discovery: a party quest asks «Взять для отряда?» first
// (FEAT-221 dialogs), then the result shows who got it. Toasts on success / error, and the journal and open
// panels are told via QUEST_UPDATED_EVENT.
import { useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import {
  type QuestAcceptResponse,
  type QuestOfferCardData,
  QUEST_UPDATED_EVENT,
  acceptIssuedMessage,
} from '../../../types/quests';
import { type PartyAcceptOutcome, QuestPartyConfirmModal, QuestPartyResultModal } from './QuestPartyDialogs';

interface UseQuestOfferTakeOptions {
  characterId: number;
  /** the source-specific take request */
  take: (quest: QuestOfferCardData) => Promise<QuestAcceptResponse>;
  onTaken?: (quest: QuestOfferCardData, res: QuestAcceptResponse) => void | Promise<void>;
  /** after a refusal — e.g. reload the offer, its status may have changed */
  onFailed?: (quest: QuestOfferCardData) => void | Promise<void>;
}

const useQuestOfferTake = ({ characterId, take, onTaken, onFailed }: UseQuestOfferTakeOptions) => {
  const [acceptingId, setAcceptingId] = useState<number | null>(null);
  const [partyConfirm, setPartyConfirm] = useState<QuestOfferCardData | null>(null);
  const [partyResult, setPartyResult] = useState<PartyAcceptOutcome | null>(null);

  const doTake = async (quest: QuestOfferCardData) => {
    setAcceptingId(quest.id);
    try {
      const res = await take(quest);
      setPartyConfirm(null);
      if (res?.party) {
        setPartyResult({ title: quest.title, party: res.party });
        toast.success('Групповое задание взято!');
      } else {
        toast.success('Задание взято!');
      }
      const issued = res ? acceptIssuedMessage(res) : null; // FEAT-229
      if (issued) toast(issued, { duration: 7000 });
      window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
      await onTaken?.(quest, res);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось взять задание'), { duration: 7000 });
      setPartyConfirm(null);
      await onFailed?.(quest);
    } finally {
      setAcceptingId(null);
    }
  };

  const startTake = (quest: QuestOfferCardData) => {
    if (quest.is_party) setPartyConfirm(quest);
    else void doTake(quest);
  };

  const dialogs = (
    <>
      <QuestPartyConfirmModal
        quest={partyConfirm}
        busy={acceptingId !== null}
        onCancel={() => setPartyConfirm(null)}
        onConfirm={() => partyConfirm && void doTake(partyConfirm)}
      />
      <QuestPartyResultModal result={partyResult} onClose={() => setPartyResult(null)} />
    </>
  );

  return { acceptingId, startTake, dialogs, partyResultOpen: partyResult !== null };
};

export default useQuestOfferTake;
