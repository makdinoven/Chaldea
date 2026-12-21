import type { AiReplyMark, TalkStateChoice } from '../../../types/npcAi';
import { useLocationInteraction } from './LocationInteractionContext';
import type { NpcTalkEntry } from './useNpcTalkStates';

interface AiReplyPanelProps {
  mark: AiReplyMark;
  /** The NPC who wrote the reply (the post's author). */
  npcId: number;
  npcName: string;
  isCharacterHere: boolean;
  /** Opens the NPC window straight on this action (`NpcProfileModal` `initialAction`). */
  onOpenNpcAction?: (npcId: number, action: string) => void;
  /** FEAT-257: the NPC's `talk-state`; absent = not asked (the character is elsewhere). */
  talk?: NpcTalkEntry;
  onRetryTalk?: (npcId: number) => void;
  /** FEAT-257: the NPC's newest reply to this character — only it carries the decisions. */
  isNewestReply?: boolean;
}

const NOT_HERE_HINT = 'Вы не на этой локации';
/** «Взять» opens the NPC's «Задания» window (purpose key of section 3.3). */
const QUESTS_ACTION = 'quests';

/**
 * FEAT-246: what the addressed character can do right under an NPC's AI reply.
 *
 * Rendered ONLY for the addressed character (owner's decision, 3.0-Q2) — the
 * caller checks `mark.character_id`. The chosen purpose is the prominent button,
 * the NPC's other actions a small row; an offered quest is a card with «Взять».
 * The buttons only open the usual windows — «Взять» too: it opens the NPC's
 * «Задания» window, so every existing check (party confirmation, gates,
 * cooldowns) applies exactly as there. Every rule stays on the server.
 *
 * FEAT-257: next to an offered quest there is no «Задания» button, and the card
 * is alive only while the NPC still offers this quest. Answers that move a quest
 * are buttons that put the decision into the composer; nothing is applied here.
 */
const AiReplyPanel = ({
  mark,
  npcId,
  npcName,
  isCharacterHere,
  onOpenNpcAction,
  talk,
  onRetryTalk,
  isNewestReply = false,
}: AiReplyPanelProps) => {
  const { pickQuestChoice } = useLocationInteraction();
  const quest = mark.offered_quest ?? null;
  const actions = (Array.isArray(mark.actions) ? mark.actions : []).filter(
    (a) => !(quest && a.key === QUESTS_ACTION),
  );
  const primary = actions.find((a) => a.key === mark.purpose) ?? null;
  const others = actions.filter((a) => a.key !== mark.purpose);
  const canOpen = isCharacterHere && onOpenNpcAction !== undefined;

  const talkState = talk?.state ?? null;
  const offer = talkState?.offer ?? null;
  const offerGone =
    quest !== null && offer !== null && offer.mode === 'single' && offer.quest_id !== quest.quest_id;
  const offerUnknown = quest !== null && talkState === null && talk?.loading === true;
  const choices = isNewestReply && isCharacterHere ? talkState?.choices ?? [] : [];
  const blockedReason = talkState?.choices_blocked_reason ?? null;
  const talkError = talk?.error && (isNewestReply || quest) ? talk.error : null;

  if (!primary && others.length === 0 && !quest && choices.length === 0 && !talkError) return null;

  const handlePick = (c: TalkStateChoice) =>
    pickQuestChoice?.({
      npcId,
      npcName: talkState?.npc_name ?? npcName,
      questId: c.quest_id,
      questTitle: c.quest_title,
      optionKey: c.option_key,
      text: c.text,
    });

  return (
    <div className="flex flex-col gap-2 min-w-0">
      {quest && (
        <div
          className={`flex flex-col sm:flex-row sm:items-center gap-2 min-w-0 px-3 py-2 rounded-[10px] border ${
            offerGone ? 'border-white/10 bg-white/[0.02]' : 'border-gold/30 bg-gold/[0.06]'
          }`}
        >
          <span className={`flex-1 min-w-0 text-[12px] break-words ${offerGone ? 'text-white/50' : 'text-white/85'}`}>
            <span className="text-white/50">{offerGone ? 'Предложенное задание:' : 'Предлагает задание:'}</span> 📜{' '}
            {quest.title}
          </span>
          {offerGone ? (
            <span className="text-[11.5px] text-white/45 break-words">Предложение уже неактуально</span>
          ) : (
            <button
              type="button"
              onClick={() => onOpenNpcAction?.(npcId, QUESTS_ACTION)}
              disabled={!canOpen || offerUnknown}
              title={!isCharacterHere ? NOT_HERE_HINT : 'Откроется окно заданий жителя'}
              className="btn-blue !py-1.5 !px-4 !text-xs min-h-[32px] self-start sm:self-auto shrink-0 disabled:opacity-50 disabled:cursor-not-allowed"
            >
              Взять
            </button>
          )}
        </div>
      )}

      {choices.length > 0 && (
        <div className="flex flex-col gap-1.5 min-w-0 px-3 py-2.5 rounded-[10px] border border-white/10 bg-white/[0.02]">
          <span className="text-[11.5px] text-white/70 font-medium">Ваше решение — примется вместе с постом</span>
          {choices.map((c) => (
            <button
              key={c.option_key}
              type="button"
              onClick={() => handlePick(c)}
              disabled={blockedReason !== null || pickQuestChoice === null}
              title={`Задание «${c.quest_title}»`}
              className="chip-outline rounded-card px-3 py-1.5 min-h-[36px] max-w-full text-left text-[12px] font-medium break-words disabled:opacity-40 disabled:cursor-not-allowed"
            >
              ⚖ {c.text}
              <span className="block text-[10.5px] text-white/40 font-normal break-words">{c.quest_title}</span>
            </button>
          ))}
          {blockedReason && <span className="text-[11px] text-site-red break-words">{blockedReason}</span>}
          <span className="text-[10.5px] text-white/40 break-words">
            Возможно, это не единственный путь: другие жители могут предложить иное.
          </span>
        </div>
      )}

      {talkError && (
        <span className="flex flex-wrap items-center gap-x-2 text-[11px] text-site-red break-words">
          <span className="min-w-0 break-words">Не удалось узнать, что предлагает житель: {talkError}</span>
          {onRetryTalk && (
            <button
              type="button"
              onClick={() => onRetryTalk(npcId)}
              className="min-h-[28px] text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
            >
              Повторить
            </button>
          )}
        </span>
      )}

      {(primary || others.length > 0) && (
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 min-w-0">
          {primary && (
            <button
              type="button"
              onClick={() => onOpenNpcAction?.(npcId, primary.key)}
              disabled={!canOpen}
              title={!isCharacterHere ? NOT_HERE_HINT : undefined}
              className="btn-blue !py-1.5 !px-4 !text-xs min-h-[32px] disabled:opacity-50 disabled:cursor-not-allowed"
            >
              {primary.label}
            </button>
          )}
          {others.map((a) => (
            <button
              key={a.key}
              type="button"
              onClick={() => onOpenNpcAction?.(npcId, a.key)}
              disabled={!canOpen}
              title={!isCharacterHere ? NOT_HERE_HINT : undefined}
              className="text-[11.5px] min-h-[28px] text-white/55 hover:text-site-blue transition-colors duration-200 ease-site disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {a.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

export default AiReplyPanel;
