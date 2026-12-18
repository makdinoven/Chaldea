import type { AiReplyMark } from '../../../types/npcAi';

interface AiReplyPanelProps {
  mark: AiReplyMark;
  /** The NPC who wrote the reply (the post's author). */
  npcId: number;
  isCharacterHere: boolean;
  /** Opens the NPC window straight on this action (`NpcProfileModal` `initialAction`). */
  onOpenNpcAction?: (npcId: number, action: string) => void;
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
 */
const AiReplyPanel = ({ mark, npcId, isCharacterHere, onOpenNpcAction }: AiReplyPanelProps) => {
  const actions = Array.isArray(mark.actions) ? mark.actions : [];
  const primary = actions.find((a) => a.key === mark.purpose) ?? null;
  const others = actions.filter((a) => a.key !== mark.purpose);
  const quest = mark.offered_quest ?? null;
  const canOpen = isCharacterHere && onOpenNpcAction !== undefined;

  if (!primary && others.length === 0 && !quest) return null;

  return (
    <div className="flex flex-col gap-2 min-w-0">
      {quest && (
        <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0 px-3 py-2 rounded-[10px] border border-gold/30 bg-gold/[0.06]">
          <span className="flex-1 min-w-0 text-[12px] text-white/85 break-words">
            <span className="text-white/50">Предлагает задание:</span> 📜 {quest.title}
          </span>
          <button
            type="button"
            onClick={() => onOpenNpcAction?.(npcId, QUESTS_ACTION)}
            disabled={!canOpen}
            title={!isCharacterHere ? NOT_HERE_HINT : 'Откроется окно заданий жителя'}
            className="btn-blue !py-1.5 !px-4 !text-xs min-h-[32px] self-start sm:self-auto shrink-0 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            Взять
          </button>
        </div>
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
