import { useState, useEffect } from 'react';
import toast from 'react-hot-toast';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  fetchListing,
  placeBid,
  buyoutListing,
  cancelListing,
  setSelectedListingId,
  selectSelectedListing,
  selectSelectedListingLoading,
  selectSelectedListingError,
  selectActionLoading,
} from '../../redux/slices/auctionSlice';
import { formatTimeRemaining, RARITY_COLOR_MAP } from './AuctionListingCard';
import { STAT_LABELS } from '../ProfilePage/constants';
import ItemArtwork from '../CommonComponents/ItemArtwork';
import ItemTypeLine from '../CommonComponents/ItemTypeLine';
import { shownRarity } from '../../constants/items';
import ModalShell from '../CommonComponents/ModalShell/ModalShell';
import ConfirmationModal from '../ui/ConfirmationModal';
import { getClientPrefs } from '../../utils/clientPrefs';
import { useCurrency } from '../../hooks/useCurrency';
import UnidentifiedBadge from './UnidentifiedBadge';

interface AuctionListingDetailProps {
  listingId: number;
  characterId: number;
}

const AuctionListingDetail = ({ listingId, characterId }: AuctionListingDetailProps) => {
  const { format, forms } = useCurrency();
  const dispatch = useAppDispatch();
  const listing = useAppSelector(selectSelectedListing);
  const loading = useAppSelector(selectSelectedListingLoading);
  const error = useAppSelector(selectSelectedListingError);
  const actionLoading = useAppSelector(selectActionLoading);

  const [bidAmount, setBidAmount] = useState('');

  useEffect(() => {
    dispatch(fetchListing(listingId));
  }, [dispatch, listingId]);

  // Pre-fill bid amount with current_bid + 1 or start_price
  useEffect(() => {
    if (listing) {
      const minBid = listing.current_bid > 0 ? listing.current_bid + 1 : listing.start_price;
      setBidAmount(String(minBid));
    }
  }, [listing]);

  const handleClose = () => {
    dispatch(setSelectedListingId(null));
  };

  const handleBid = async () => {
    const amount = parseInt(bidAmount, 10);
    if (isNaN(amount) || amount <= 0) {
      toast.error('Введите корректную сумму ставки');
      return;
    }
    try {
      await dispatch(placeBid({ listingId, payload: { character_id: characterId, amount } })).unwrap();
      toast.success('Ставка принята');
    } catch (err) {
      toast.error(typeof err === 'string' ? err : 'Не удалось сделать ставку');
    }
  };

  const [buyoutConfirmOpen, setBuyoutConfirmOpen] = useState(false);

  /** A buyout spends the gold at once: ask first, unless confirmations are off in the settings. */
  const requestBuyout = () => {
    if (getClientPrefs().confirmDangerous) setBuyoutConfirmOpen(true);
    else void handleBuyout();
  };

  const handleBuyout = async () => {
    try {
      await dispatch(buyoutListing({ listingId, payload: { character_id: characterId } })).unwrap();
      toast.success('Предмет выкуплен');
    } catch (err) {
      toast.error(typeof err === 'string' ? err : 'Не удалось выкупить лот');
    }
  };

  const handleCancel = async () => {
    try {
      await dispatch(cancelListing({ listingId, payload: { character_id: characterId } })).unwrap();
      toast.success('Лот отменён');
    } catch (err) {
      toast.error(typeof err === 'string' ? err : 'Не удалось отменить лот');
    }
  };

  const isSeller = listing?.seller_character_id === characterId;
  const rarityColor =
    RARITY_COLOR_MAP[shownRarity(listing?.item.item_type, listing?.item.item_rarity) ?? ''] ?? 'text-white';

  return (
    <ModalShell open onClose={handleClose} title="Лот аукциона" size="md">
          {loading && (
            <div className="flex items-center justify-center py-12">
              <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
            </div>
          )}

          {error && (
            <div className="text-center py-8">
              <p className="text-site-red">{error}</p>
              <button onClick={handleClose} className="text-site-blue mt-4 hover:text-white transition-colors">
                Закрыть
              </button>
            </div>
          )}

          {listing && !loading && (
            <>
              {/* Header: full picture + name */}
              <div className="flex flex-col items-center gap-3 mb-5 text-center">
                <div className="w-full px-6">
                  <ItemArtwork
                    name={listing.item.name}
                    fullImage={listing.item.full_image}
                    image={listing.item.image}
                    recipeResultImage={listing.item.recipe_result_image}
                    recipeResultName={listing.item.recipe_result_name}
                  />
                </div>
                <div className="min-w-0 max-w-full">
                  <h2 className={`${rarityColor} text-xl sm:text-2xl font-medium break-words`}>
                    {listing.item.name}
                  </h2>
                  {listing.quantity > 1 && (
                    <p className="text-white/60 text-sm">Количество: {listing.quantity}</p>
                  )}
                  <UnidentifiedBadge data={listing.enhancement_data} className="mt-1" />
                  <p className="text-white/50 text-sm mt-1">
                    Продавец: <span className="text-white">{listing.seller_name}</span>
                  </p>
                  <div className="mt-2">
                    <ItemTypeLine item={listing.item} />
                  </div>
                  <p className="text-white/40 text-xs mt-2">
                    Осталось: {formatTimeRemaining(listing.time_remaining_seconds)}
                  </p>
                </div>
              </div>

              {/* Enhancement data */}
              {listing.enhancement_data && (
                <div className="mb-4 p-3 rounded-card bg-white/5">
                  <p className="text-white/60 text-xs uppercase tracking-wide mb-2">Улучшения</p>
                  {listing.enhancement_data.enhancement_points_spent != null && listing.enhancement_data.enhancement_points_spent > 0 && (
                    <p className="text-white text-sm">
                      Очков улучшения: {listing.enhancement_data.enhancement_points_spent}
                    </p>
                  )}
                  {listing.enhancement_data.enhancement_bonuses &&
                    Object.entries(listing.enhancement_data.enhancement_bonuses).length > 0 && (
                      <div className="text-white/80 text-sm mt-1">
                        {Object.entries(listing.enhancement_data.enhancement_bonuses).map(([stat, val]) => {
                          const statKey = stat.replace('_modifier', '');
                          const label = STAT_LABELS[statKey] || statKey;
                          return (
                            <span key={stat} className="mr-3">
                              +{val} {label}
                            </span>
                          );
                        })}
                      </div>
                    )}
                  {listing.enhancement_data.current_durability != null && (
                    <p className="text-white/60 text-sm mt-1">
                      Прочность: {listing.enhancement_data.current_durability}
                    </p>
                  )}
                </div>
              )}

              {/* Pricing info */}
              <div className="grid grid-cols-2 gap-3 mb-5">
                <div className="p-3 rounded-card bg-white/5">
                  <p className="text-white/50 text-xs mb-1">Начальная цена</p>
                  <p className="gold-text text-lg font-medium">
                    {format(listing.start_price, true)}
                  </p>
                </div>
                <div className="p-3 rounded-card bg-white/5">
                  <p className="text-white/50 text-xs mb-1">Текущая ставка</p>
                  <p className="gold-text text-lg font-medium">
                    {listing.current_bid > 0
                      ? format(listing.current_bid, true)
                      : 'Нет ставок'}
                  </p>
                </div>
                {listing.buyout_price && (
                  <div className="p-3 rounded-card bg-white/5">
                    <p className="text-white/50 text-xs mb-1">Цена выкупа</p>
                    <p className="text-site-blue text-lg font-medium">
                      {format(listing.buyout_price, true)}
                    </p>
                  </div>
                )}
                <div className="p-3 rounded-card bg-white/5">
                  <p className="text-white/50 text-xs mb-1">Ставок</p>
                  <p className="text-white text-lg font-medium">{listing.bid_count}</p>
                </div>
              </div>

              {/* Current bidder */}
              {listing.current_bidder_name && (
                <p className="text-white/50 text-sm mb-4">
                  Лидирует: <span className="text-white">{listing.current_bidder_name}</span>
                </p>
              )}

              {/* Actions */}
              {!isSeller && listing.status === 'active' && (
                <div className="space-y-3">
                  {/* Bid */}
                  <div className="flex gap-2 items-end">
                    <div className="flex-1">
                      <label className="text-white/50 text-xs block mb-1">Ваша ставка</label>
                      <input
                        type="number"
                        value={bidAmount}
                        onChange={(e) => setBidAmount(e.target.value)}
                        min={listing.current_bid > 0 ? listing.current_bid + 1 : listing.start_price}
                        className="input-underline text-sm"
                        disabled={actionLoading}
                      />
                    </div>
                    <button
                      onClick={handleBid}
                      disabled={actionLoading}
                      className="btn-blue !px-5 !py-2.5 !text-sm whitespace-nowrap disabled:opacity-50"
                    >
                      {actionLoading ? '...' : 'Ставка'}
                    </button>
                  </div>

                  {/* Buyout */}
                  {listing.buyout_price && (
                    <button
                      onClick={requestBuyout}
                      disabled={actionLoading}
                      className="btn-blue w-full !text-sm disabled:opacity-50"
                    >
                      {actionLoading
                        ? 'Обработка...'
                        : `Выкупить за ${format(listing.buyout_price, true)}`}
                    </button>
                  )}
                </div>
              )}

              {/* Seller: cancel */}
              {isSeller && listing.status === 'active' && (
                <button
                  onClick={handleCancel}
                  disabled={actionLoading}
                  className="w-full py-2.5 rounded-card text-sm font-medium uppercase transition-colors duration-200 ease-site text-site-red border border-site-red/30 hover:bg-site-red/10 disabled:opacity-50"
                >
                  {actionLoading ? 'Отмена...' : 'Отменить лот'}
                </button>
              )}
            </>
          )}

      <ConfirmationModal
        isOpen={buyoutConfirmOpen}
        title="Выкупить лот?"
        message={
          listing?.buyout_price
            ? `Выкупить за ${format(listing.buyout_price, true)}? ${forms.name} спишется сразу.`
            : ''
        }
        onCancel={() => setBuyoutConfirmOpen(false)}
        onConfirm={() => {
          setBuyoutConfirmOpen(false);
          void handleBuyout();
        }}
      />
    </ModalShell>
  );
};

export default AuctionListingDetail;
