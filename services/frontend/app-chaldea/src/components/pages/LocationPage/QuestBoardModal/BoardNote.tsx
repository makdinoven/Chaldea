// FEAT-222 — one notice pinned to the quest board. Three looks (plain note on a nail, «Разыскивается» poster,
// note with a wax seal) + automatic markers: «Срочно» (time limit), «Для отряда» (party), a lock (requirements
// not met), dimmed (already taken / done / closed for this character).
import { Coins, Lock, Skull } from 'lucide-react';
import { type BoardQuestCard, type SealColor, WORLD_QUEST_BADGE, WORLD_QUEST_TOOLTIP } from '../../../../types/quests';

/** Whitelist: seal colour → DS class (a server value never becomes a class name directly) */
export const SEAL_CLASS: Record<SealColor, string> = {
  red: 'wax-seal-red',
  black: 'wax-seal-black',
  green: 'wax-seal-green',
  blue: 'wax-seal-blue',
  gold: 'wax-seal-gold',
  purple: 'wax-seal-purple',
};

export const sealClass = (color: string | null | undefined): string =>
  SEAL_CLASS[(color ?? 'red') as SealColor] ?? SEAL_CLASS.red;

/* Deterministic per-note look (desktop only — below `sm` the notes are a straight stack).
   Written out in full so Tailwind's JIT emits every class. */
const ROTATIONS = ['sm:-rotate-3', 'sm:rotate-2', 'sm:-rotate-1', 'sm:rotate-3', 'sm:-rotate-2', 'sm:rotate-1', 'sm:rotate-0'];
const WIDTHS = ['sm:w-52', 'sm:w-60', 'sm:w-56', 'sm:w-64'];
const OFFSETS = ['sm:mt-0', 'sm:mt-4', 'sm:mt-2', 'sm:mt-6'];

export const noteLayoutClass = (seed: number): string => {
  const n = Math.abs(Math.floor(seed));
  return `${ROTATIONS[(n * 7) % ROTATIONS.length]} ${WIDTHS[(n * 5) % WIDTHS.length]} ${OFFSETS[(n * 3) % OFFSETS.length]}`;
};

/** The note cannot be taken right now because of requirements («Нужно: …» / faction / reputation) */
export const isNoteLocked = (quest: BoardQuestCard): boolean =>
  quest.player_status === 'available' && Boolean(quest.locked_reason);

/** Taken, done, or closed for this character — the note is drawn faded */
export const isNoteDimmed = (quest: BoardQuestCard): boolean => quest.player_status !== 'available';

const STATUS_STAMP: Partial<Record<BoardQuestCard['player_status'], string>> = {
  active: 'Взято',
  completed: 'Выполнено',
  failed_final: 'Провалено',
  cooldown: 'Провалено',
};

interface BoardNoteProps {
  quest: BoardQuestCard;
  onOpen: () => void;
}

const BoardNote = ({ quest, onOpen }: BoardNoteProps) => {
  const { notice } = quest;
  const style = notice?.style ?? 'plain';
  const wanted = style === 'wanted';
  const locked = isNoteLocked(quest);
  const dimmed = isNoteDimmed(quest);
  const stamp = STATUS_STAMP[quest.player_status];

  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={`Объявление «${quest.title}»`}
      className={`board-note ${wanted ? 'board-note-wanted' : ''} ${noteLayoutClass(quest.id)}
                  w-full text-left flex flex-col gap-2 p-4 pt-6 rounded-[3px] cursor-pointer
                  hover:-translate-y-1 sm:hover:rotate-0 focus-visible:outline focus-visible:outline-2 focus-visible:outline-gold
                  ${dimmed ? 'opacity-60' : ''}`}
    >
      {style === 'seal' ? (
        <span
          aria-hidden
          className={`wax-seal wax-seal-sm ${sealClass(notice.seal_color)} !absolute -top-3 right-3 z-[1]`}
        />
      ) : (
        <span aria-hidden className="board-note-pin" />
      )}

      {/* Markers */}
      {(quest.time_limit_minutes || quest.is_party || locked || quest.is_world) && (
        <span className="flex flex-wrap gap-1">
          {/* FEAT-227: a world quest — the first to turn it in wins */}
          {quest.is_world && (
            <span className="lore-badge lore-badge-warn" title={WORLD_QUEST_TOOLTIP}>
              {WORLD_QUEST_BADGE}
            </span>
          )}
          {quest.time_limit_minutes ? <span className="lore-badge lore-badge-danger">Срочно</span> : null}
          {quest.is_party && <span className="lore-badge lore-badge-warn">Для отряда</span>}
          {locked && (
            <span className="lore-badge" title={quest.locked_reason ?? undefined}>
              <Lock size={11} strokeWidth={2} className="shrink-0" />
              Нельзя взять
            </span>
          )}
        </span>
      )}

      {wanted ? (
        <>
          <span className="lore-heading text-center text-[15px] tracking-[0.02em] uppercase break-words leading-tight">
            Разыскивается
          </span>
          <span className="mx-auto w-24 h-24 sm:w-28 sm:h-28 rounded-[3px] overflow-hidden border-2 border-ink/50 bg-parchment-dark flex items-center justify-center shrink-0">
            {notice.wanted?.avatar ? (
              <img
                src={notice.wanted.avatar}
                alt={notice.wanted.name}
                className="w-full h-full object-cover sepia-[.6] contrast-110"
              />
            ) : (
              <Skull size={40} strokeWidth={1.4} className="text-ink/50" />
            )}
          </span>
          <span className="lore-heading text-center text-base break-words">
            {notice.wanted?.name ?? quest.title}
          </span>
          {quest.reward_currency > 0 && (
            <span className="flex items-center justify-center gap-1.5 font-semibold text-ink">
              <Coins size={15} strokeWidth={1.8} className="shrink-0" />
              Награда: {quest.reward_currency}
            </span>
          )}
          {notice.wanted && (
            <span className="text-center text-xs text-ink-muted italic break-words">{quest.title}</span>
          )}
        </>
      ) : (
        <>
          {quest.customer?.text && (
            <span className="text-[11px] uppercase tracking-[0.08em] text-ink-muted break-words pr-8">
              {quest.customer.text}
            </span>
          )}
          <span className="lore-heading text-lg leading-tight break-words">{quest.title}</span>
          {quest.description && (
            <span className="lore-body text-sm line-clamp-3 break-words">{quest.description}</span>
          )}
        </>
      )}

      {stamp && (
        <span className="self-end lore-badge lore-badge-ok uppercase tracking-[0.1em]">{stamp}</span>
      )}
    </button>
  );
};

/** The back of a note that cannot be read yet (no «Изучить доску» post / locked board) */
export const ClosedNote = ({ seed }: { seed: number }) => (
  <div
    aria-hidden
    className={`board-note ${noteLayoutClass(seed)} w-full h-24 sm:h-36 p-4 pt-6 rounded-[3px] flex flex-col gap-2 opacity-90`}
  >
    <span className="board-note-pin" />
    <span className="h-3 w-2/3 rounded-sm bg-ink/15" />
    <span className="h-2 w-full rounded-sm bg-ink/10" />
    <span className="h-2 w-5/6 rounded-sm bg-ink/10" />
    <span className="h-2 w-1/2 rounded-sm bg-ink/10 hidden sm:block" />
  </div>
);

export default BoardNote;
