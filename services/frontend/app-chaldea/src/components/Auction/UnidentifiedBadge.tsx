import type { AuctionEnhancementData } from '../../types/auction';

/** FEAT-272: an auction lot keeps the identification state of the item it was listed from. */
export const isUnidentifiedLot = (data: AuctionEnhancementData | null | undefined): boolean =>
  data?.is_identified === false;

interface UnidentifiedBadgeProps {
  data: AuctionEnhancementData | null | undefined;
  className?: string;
}

/** «Не опознан» under a lot's name — the buyer needs an identify scroll to wear it. */
const UnidentifiedBadge = ({ data, className = '' }: UnidentifiedBadgeProps) => {
  if (!isUnidentifiedLot(data)) return null;
  return (
    <span
      className={`inline-block text-gold text-xs font-medium ${className}`}
      title="Предмет не опознан: надеть его можно только после свитка опознания"
    >
      ? Не опознан
    </span>
  );
};

export default UnidentifiedBadge;
