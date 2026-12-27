// FEAT-219 — reward chips of a quest (gold / XP / items), shared by the reward choice
// modal, the NPC turn-in block and the «Выполненные» history.
// FEAT-228 — + «Тень +N» (the hidden infamy scale) in a neutral, dark chip.
// FEAT-233 — + «Титул: <name>» (a title granted by the quest / its ending).
// FEAT-271 — + «Розыск: край «X»» (the reached ending puts the character under the law).
import { Coins, Crown, Moon, ShieldAlert, Star } from 'lucide-react';
import GoldIconFrame from '../ProfilePage/shared/GoldIconFrame';
import { questWantedText, type QuestRewardTitle, type QuestWanted } from '../../types/quests';

export interface QuestRewardChipItem {
  item_id: number;
  quantity: number;
  item_name?: string | null;
  item_image?: string | null;
}

interface QuestRewardChipsProps {
  currency?: number;
  exp?: number;
  items?: QuestRewardChipItem[] | null;
  /** FEAT-228: «тень» the quest gives (0 = none) */
  shadow?: number;
  /** FEAT-233: titles the quest gives */
  titles?: QuestRewardTitle[] | null;
  /** FEAT-271: «розыск» the completion put on the character */
  wanted?: QuestWanted | null;
  /** Text when there is nothing to show (omit to render nothing) */
  emptyText?: string;
  className?: string;
}

const itemName = (ri: QuestRewardChipItem): string => ri.item_name || `Предмет #${ri.item_id}`;

interface QuestShadowChipProps {
  amount: number;
  /** `md` matches the larger journal chips */
  size?: 'sm' | 'md';
}

/** FEAT-228: «Тень +N» — neutral and dark on purpose: it is notoriety in the underworld, not a prize. */
export const QuestShadowChip = ({ amount, size = 'sm' }: QuestShadowChipProps) => {
  if (amount <= 0) return null;
  const md = size === 'md';
  return (
    <span
      className={`flex items-center rounded-[10px] border border-white/15 bg-white/[0.03] ${
        md ? 'gap-2 px-3 py-2' : 'gap-1.5 px-2.5 py-1.5'
      }`}
      title="Дурная слава в подполье растёт"
    >
      <Moon size={md ? 14 : 13} strokeWidth={1.6} className="text-white/55 shrink-0" />
      <span className={`font-medium text-white/70 ${md ? 'text-[13px]' : 'text-xs'}`}>
        Тень <span className="font-mono tabular-nums">+{amount}</span>
      </span>
    </span>
  );
};

interface QuestWantedChipProps {
  wanted?: QuestWanted | null;
  /** `md` matches the larger journal chips */
  size?: 'sm' | 'md';
}

/** FEAT-271: «Розыск: край «X»» — red: the law of that region / country will be after the character. */
export const QuestWantedChip = ({ wanted, size = 'sm' }: QuestWantedChipProps) => {
  if (!wanted) return null;
  const md = size === 'md';
  return (
    <span
      className={`flex items-center rounded-[10px] border border-site-red/35 bg-site-red/[0.06] min-w-0 max-w-full ${
        md ? 'gap-2 px-3 py-2' : 'gap-1.5 px-2.5 py-1.5'
      }`}
      title="Стража этих земель будет вас искать"
    >
      <ShieldAlert size={md ? 14 : 13} strokeWidth={1.6} className="text-site-red shrink-0" />
      <span className={`text-white/85 break-words min-w-0 ${md ? 'text-[13px]' : 'text-xs'}`}>
        Розыск: <span className="font-medium text-site-red">{questWantedText(wanted)}</span>
      </span>
    </span>
  );
};

/** FEAT-233: «Титул: <name>» (`name` null = the title was deleted since). */
export const questTitleLabel = (t: QuestRewardTitle): string => t.name || `Титул #${t.id}`;

interface QuestTitleChipsProps {
  titles?: QuestRewardTitle[] | null;
  /** `md` matches the larger journal chips */
  size?: 'sm' | 'md';
}

/** FEAT-233: one gold-outlined chip per title — «Титул: <name>». Renders nothing for an empty list. */
export const QuestTitleChips = ({ titles, size = 'sm' }: QuestTitleChipsProps) => {
  const list = titles ?? [];
  if (list.length === 0) return null;
  const md = size === 'md';
  return (
    <>
      {list.map((t) => (
        <span
          key={`title-${t.id}`}
          className={`flex items-center rounded-[10px] border border-gold/30 bg-gold/[0.05] min-w-0 max-w-full ${
            md ? 'gap-2 px-3 py-2' : 'gap-1.5 px-2.5 py-1.5'
          }`}
        >
          <Crown size={md ? 14 : 13} strokeWidth={1.6} className="text-gold shrink-0" />
          <span className={`text-white/85 break-words min-w-0 ${md ? 'text-[13px]' : 'text-xs'}`}>
            Титул: <span className="font-medium gold-text">{questTitleLabel(t)}</span>
          </span>
        </span>
      ))}
    </>
  );
};

const QuestRewardChips = ({
  currency = 0,
  exp = 0,
  items,
  shadow = 0,
  titles,
  wanted,
  emptyText,
  className = '',
}: QuestRewardChipsProps) => {
  const list = items ?? [];
  if (currency <= 0 && exp <= 0 && list.length === 0 && shadow <= 0 && (titles?.length ?? 0) === 0 && !wanted) {
    return emptyText ? <span className={`text-xs text-white/40 ${className}`}>{emptyText}</span> : null;
  }
  return (
    <div className={`flex flex-wrap gap-2 ${className}`}>
      {currency > 0 && (
        <span className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-[10px] border border-gold/20 bg-gold/[0.06]">
          <Coins size={14} strokeWidth={1.6} className="text-gold shrink-0" />
          <span className="font-mono tabular-nums text-xs font-medium text-gold">{currency}</span>
        </span>
      )}
      {exp > 0 && (
        <span className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-[10px] border border-site-blue/25 bg-site-blue/[0.08]">
          <Star size={13} strokeWidth={1.6} className="text-site-blue shrink-0" />
          <span className="font-mono tabular-nums text-xs font-medium text-site-blue">{exp} XP</span>
        </span>
      )}
      {list.map((ri, idx) => (
        <span
          key={`${ri.item_id}-${idx}`}
          className="flex items-center gap-1.5 pl-1 pr-2.5 py-1 rounded-[10px] border border-white/10 bg-white/[0.04] min-w-0 max-w-full"
        >
          <GoldIconFrame
            size={26}
            shape="circle"
            src={ri.item_image}
            alt={itemName(ri)}
            fallback={<span className="text-[9px] text-white/30">?</span>}
          />
          <span className="text-xs text-white/85 break-words min-w-0">
            {itemName(ri)}{' '}
            <span className="font-mono tabular-nums font-medium text-white">×{ri.quantity}</span>
          </span>
        </span>
      ))}
      <QuestTitleChips titles={titles} />
      <QuestShadowChip amount={shadow} />
      <QuestWantedChip wanted={wanted} />
    </div>
  );
};

export default QuestRewardChips;
