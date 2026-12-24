import { Banknote, Gem, Sparkles } from 'lucide-react';
import { shownRarity } from '../../../constants/items';
import { ITEM_TYPE_ICONS } from '../../ProfilePage/constants';
import { useCurrency } from '../../../hooks/useCurrency';
import { DONATE_COINS_LABEL } from '../../../api/activities';

/* FEAT-265 — one reward picture: an item cell (with rarity ring and count), a paper banknote for marks,
   a glowing sigil for active XP or a violet gem token for donate coins. */

interface RewardIconProps {
  itemName?: string | null;
  itemImage?: string | null;
  itemRarity?: string | null;
  itemType?: string | null;
  quantity?: number;
  /** Marks amount (shown on the note); `marksLabel` overrides it, e.g. «1–10». */
  marks?: number;
  marksLabel?: string;
  /** Amount for `active_xp` / `donate_coins`. */
  amount?: number;
  /** `item` draws the item cell, `marks` the banknote, `active_xp` / `donate_coins` a round token. */
  variant: 'item' | 'marks' | 'active_xp' | 'donate_coins';
  size?: 'sm' | 'md' | 'lg';
  dim?: boolean;
}

const SIZE: Record<NonNullable<RewardIconProps['size']>, string> = {
  sm: 'w-11 h-11 sm:w-12 sm:h-12',
  md: 'w-14 h-14 sm:w-16 sm:h-16',
  lg: 'w-24 h-24 sm:w-28 sm:h-28',
};

/* The note is a landscape rectangle that fits the same square box as the item cell. */
const NOTE_SIZE: Record<NonNullable<RewardIconProps['size']>, string> = {
  sm: 'w-11 h-7 sm:w-12 sm:h-8',
  md: 'w-14 h-9 sm:w-16 sm:h-10',
  lg: 'w-28 h-[4.5rem] sm:w-32 sm:h-20',
};

const NOTE_TEXT: Record<NonNullable<RewardIconProps['size']>, string> = {
  sm: 'text-[10px]',
  md: 'text-xs',
  lg: 'text-xl',
};

const NOTE_ICON: Record<NonNullable<RewardIconProps['size']>, number> = { sm: 12, md: 14, lg: 22 };

const TOKEN_ICON: Record<NonNullable<RewardIconProps['size']>, number> = { sm: 16, md: 20, lg: 34 };

const TOKEN_STYLE = {
  active_xp: {
    ring: 'border-gold/60 bg-[radial-gradient(circle_at_35%_30%,rgba(255,236,170,0.35),rgba(80,60,20,0.55)_70%)] text-gold-light',
    Icon: Sparkles,
  },
  donate_coins: {
    ring: 'border-violet-300/60 bg-[radial-gradient(circle_at_35%_30%,rgba(221,214,254,0.45),rgba(76,29,149,0.7)_70%)] text-violet-100',
    Icon: Gem,
  },
} as const;

const RewardIcon = ({
  itemName, itemImage, itemRarity, itemType, quantity = 1, marks = 0, marksLabel, amount = 0, variant, size = 'md',
  dim = false,
}: RewardIconProps) => {
  const { forms, word } = useCurrency();

  if (variant === 'active_xp' || variant === 'donate_coins') {
    const { ring, Icon } = TOKEN_STYLE[variant];
    const title = variant === 'active_xp' ? `${amount} активного опыта` : `${DONATE_COINS_LABEL}: ${amount}`;
    return (
      <div className={`${SIZE[size]} shrink-0 relative ${dim ? 'opacity-40' : ''}`} title={title}>
        <div className={`w-full h-full rounded-full border shadow-card flex items-center justify-center ${ring}`}>
          <Icon size={TOKEN_ICON[size]} strokeWidth={1.5} aria-hidden="true" />
        </div>
        <span className="absolute -bottom-1 -right-1 z-10 min-w-[20px] h-[20px] flex items-center justify-center text-[10px] font-medium text-white bg-site-bg rounded-full border border-white/30 px-1 pointer-events-none tabular-nums">
          {amount}
        </span>
      </div>
    );
  }

  if (variant === 'marks') {
    // Paper banknote («марки»): the world of Эйдонэя has no coins.
    return (
      <div className={`${SIZE[size]} shrink-0 flex items-center justify-center ${dim ? 'opacity-40' : ''}`}>
        <div
          className={`${NOTE_SIZE[size]} relative rounded-[3px] bg-gradient-to-br from-banknote-light via-banknote to-banknote-dark border border-banknote-dark shadow-card -rotate-3 flex items-center justify-center gap-1 text-banknote-ink`}
          title={marksLabel ? `${marksLabel} ${forms.many}` : `${marks} ${word(marks)}`}
        >
          <span className="pointer-events-none absolute inset-[2px] rounded-[2px] border border-dashed border-banknote-ink/30" />
          <Banknote size={NOTE_ICON[size]} strokeWidth={1.75} className="shrink-0 opacity-70" aria-hidden="true" />
          <span className={`${NOTE_TEXT[size]} font-medium leading-none tabular-nums`}>{marksLabel ?? marks}</span>
        </div>
      </div>
    );
  }

  const visible = shownRarity(itemType, itemRarity);
  const rarityClass = visible && visible !== 'common' ? `rarity-${visible}` : '';
  const icon = ITEM_TYPE_ICONS[itemType ?? 'consumable'] ?? ITEM_TYPE_ICONS.consumable;
  return (
    <div className={`relative shrink-0 ${SIZE[size]} ${dim ? 'opacity-40' : ''}`}>
      <div className={`item-cell w-full h-full ${rarityClass}`} title={itemName ?? undefined}>
        {itemImage ? (
          <img src={itemImage} alt={itemName ?? ''} className="w-full h-full object-cover" draggable={false} />
        ) : (
          <img src={icon} alt="" className="w-1/2 h-1/2 opacity-70" draggable={false} />
        )}
      </div>
      {quantity > 1 && (
        <span className="absolute -bottom-1 -right-1 z-10 min-w-[20px] h-[20px] flex items-center justify-center text-[10px] font-medium text-white bg-site-bg rounded-full border border-white/30 px-1 pointer-events-none">
          {quantity}
        </span>
      )}
    </div>
  );
};

export default RewardIcon;
