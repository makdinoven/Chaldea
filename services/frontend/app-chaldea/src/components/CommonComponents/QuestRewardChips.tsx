// FEAT-219 — reward chips of a quest (gold / XP / items), shared by the reward choice
// modal, the NPC turn-in block and the «Выполненные» history.
import { Coins, Star } from 'lucide-react';
import GoldIconFrame from '../ProfilePage/shared/GoldIconFrame';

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
  /** Text when there is nothing to show (omit to render nothing) */
  emptyText?: string;
  className?: string;
}

const itemName = (ri: QuestRewardChipItem): string => ri.item_name || `Предмет #${ri.item_id}`;

const QuestRewardChips = ({ currency = 0, exp = 0, items, emptyText, className = '' }: QuestRewardChipsProps) => {
  const list = items ?? [];
  if (currency <= 0 && exp <= 0 && list.length === 0) {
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
    </div>
  );
};

export default QuestRewardChips;
