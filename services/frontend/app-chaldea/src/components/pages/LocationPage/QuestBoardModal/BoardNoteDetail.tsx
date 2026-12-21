// FEAT-222 — an opened board notice: the in-world text on parchment (customer, title, description, what to do),
// then in the dark UI the labels, «Провал, если…», rewards (+ variants), where it is turned in, «Нужно: …» and
// the action: «Взять задание» / «Взять для отряда» / «Пока нельзя взять» (or the character's status).
// FEAT-223: everything below the parchment is the shared `QuestOfferCard`.
import { Skull } from 'lucide-react';
import type { BoardQuestCard } from '../../../../types/quests';
import { QuestCardSteps } from '../../../CommonComponents/QuestSteps';
import QuestOfferCard from '../QuestOfferCard';
import { sealClass } from './BoardNote';

interface BoardNoteDetailProps {
  quest: BoardQuestCard;
  boardId: number;
  boardName: string;
  /** the character stands in the board's location */
  isCharacterHere: boolean;
  accepting: boolean;
  onAccept: () => void;
}

const BoardNoteDetail = ({ quest, boardId, boardName, isCharacterHere, accepting, onAccept }: BoardNoteDetailProps) => {
  const { notice } = quest;
  const style = notice?.style ?? 'plain';

  return (
    <div className="flex flex-col gap-5">
      {/* The notice itself — in-world text on parchment */}
      <article
        className={`board-note ${style === 'wanted' ? 'board-note-wanted' : ''} rounded-[3px] p-4 pt-7 sm:p-6 sm:pt-8 flex flex-col gap-3`}
      >
        {style === 'seal' ? (
          <span aria-hidden className={`wax-seal wax-seal-sm ${sealClass(notice.seal_color)} !absolute -top-3 right-4`} />
        ) : (
          <span aria-hidden className="board-note-pin" />
        )}

        <span className="text-[11px] uppercase tracking-[0.08em] text-ink-muted break-words pr-10">
          {quest.customer?.text ? `Заказчик: ${quest.customer.text}` : boardName}
        </span>

        {style === 'wanted' && (
          <div className="flex flex-col items-center gap-2">
            <span className="lore-heading text-xl sm:text-3xl tracking-[0.06em] sm:tracking-[0.12em] uppercase text-center break-words">
              Разыскивается
            </span>
            <span className="w-32 h-32 sm:w-40 sm:h-40 rounded-[3px] overflow-hidden border-2 border-ink/50 bg-parchment-dark flex items-center justify-center">
              {notice.wanted?.avatar ? (
                <img
                  src={notice.wanted.avatar}
                  alt={notice.wanted.name}
                  className="w-full h-full object-cover sepia-[.6] contrast-110"
                />
              ) : (
                <Skull size={56} strokeWidth={1.3} className="text-ink/50" />
              )}
            </span>
            {notice.wanted?.name && (
              <span className="lore-heading text-lg text-center break-words">{notice.wanted.name}</span>
            )}
            {quest.reward_currency > 0 && (
              <span className="font-semibold text-base">Награда: {quest.reward_currency} золотых</span>
            )}
            <div className="lore-divider w-full my-1" />
          </div>
        )}

        <h3 className="lore-heading text-xl sm:text-2xl break-words">{quest.title}</h3>
        {quest.description && (
          <p className="lore-body text-[15px] sm:text-base whitespace-pre-wrap break-words">{quest.description}</p>
        )}

        <QuestCardSteps quest={quest} tone="parchment" />
      </article>

      <QuestOfferCard
        quest={quest}
        accepting={accepting}
        onAccept={onAccept}
        ownBoardId={boardId}
        blockedHint={isCharacterHere ? null : 'Взять можно, только находясь у этой доски'}
      />
    </div>
  );
};

export default BoardNoteDetail;
