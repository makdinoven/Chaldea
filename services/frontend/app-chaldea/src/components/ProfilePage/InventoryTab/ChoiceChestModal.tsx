// FEAT-278 — «Открыть» a choice chest: every variant as a full item card, the player picks ONE and confirms.
// A variant the class/subclass cannot wear is allowed (e.g. to sell it) but marked and asked about once more;
// the level never restricts the choice. The chest is taken and the pick added by the server in one transaction.
import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { AlertTriangle, Check, Gift } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import ItemTypeLine from '../../CommonComponents/ItemTypeLine';
import ItemStatsView from '../../CommonComponents/ItemStatsView';
import { RARITY_TEXT_COLORS } from '../../../constants/items';
import { fetchChoiceChest, openChoiceChest, type ChoiceChestView } from '../../../api/choiceChest';
import { apiErrorMessage } from '../../../api/errors';
import { useAppDispatch } from '../../../redux/store';
import { fetchInventory } from '../../../redux/slices/profileSlice';

export const UNFIT_WARNING = 'Не подходит вашему классу — надеть не сможете';

interface ChoiceChestModalProps {
  characterId: number;
  inventoryItemId: number;
  chestName: string;
  onClose: () => void;
}

const ChoiceChestModal = ({ characterId, inventoryItemId, chestName, onClose }: ChoiceChestModalProps) => {
  const dispatch = useAppDispatch();
  const [view, setView] = useState<ChoiceChestView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [confirmUnfit, setConfirmUnfit] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let alive = true;
    fetchChoiceChest(characterId, inventoryItemId)
      .then((data) => {
        if (alive) setView(data);
      })
      .catch((e: unknown) => {
        if (!alive) return;
        const msg = apiErrorMessage(e, 'Не удалось открыть сундук');
        setError(msg);
        toast.error(msg);
      });
    return () => {
      alive = false;
    };
  }, [characterId, inventoryItemId]);

  const pickedOption = view?.options.find((o) => o.item_id === picked) ?? null;

  const submit = async () => {
    if (!pickedOption) return;
    if (!pickedOption.fits_class && !confirmUnfit) {
      setConfirmUnfit(true);
      return;
    }
    setBusy(true);
    try {
      const result = await openChoiceChest(characterId, inventoryItemId, pickedOption.item_id);
      toast.success(result.message);
      dispatch(fetchInventory(characterId));
      onClose();
    } catch (e: unknown) {
      toast.error(apiErrorMessage(e, 'Не удалось открыть сундук'));
      setBusy(false);
      setConfirmUnfit(false);
    }
  };

  const choose = (itemId: number) => {
    setPicked(itemId);
    setConfirmUnfit(false);
  };

  const footer = view && view.options.length > 0 && (
    <div className="flex flex-col gap-2.5 w-full">
      {confirmUnfit && pickedOption && (
        <p role="alert" className="flex items-start gap-2 text-site-red text-sm break-words">
          <AlertTriangle size={16} strokeWidth={2} className="shrink-0 mt-0.5" />
          <span>
            «{pickedOption.item.name}»: {UNFIT_WARNING.toLowerCase()}. Всё равно забрать? Сундук исчезнет.
          </span>
        </p>
      )}
      <div className="flex flex-col-reverse sm:flex-row sm:justify-end gap-2.5 w-full">
        <button
          type="button"
          onClick={confirmUnfit ? () => setConfirmUnfit(false) : onClose}
          disabled={busy}
          className="btn-line w-full sm:w-auto"
        >
          {confirmUnfit ? 'Назад' : 'Отмена'}
        </button>
        <button
          type="button"
          onClick={() => void submit()}
          disabled={picked == null || busy}
          className="btn-blue w-full sm:w-auto flex items-center justify-center gap-2 disabled:opacity-50 disabled:cursor-not-allowed"
        >
          {busy ? (
            <span className="w-4 h-4 border-2 border-white/30 border-t-white rounded-full animate-spin" />
          ) : (
            <Check size={16} strokeWidth={2.4} className="shrink-0" />
          )}
          {confirmUnfit ? 'Да, забрать' : 'Забрать'}
        </button>
      </div>
    </div>
  );

  return (
    <ModalShell
      open
      onClose={onClose}
      title={view?.chest.name ?? chestName}
      icon={<Gift size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      size="lg"
      dismissible={!busy}
      footer={footer || undefined}
    >
      {!view && !error && (
        <div className="flex items-center justify-center py-12">
          <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
        </div>
      )}
      {error && <p className="text-site-red text-sm text-center py-6 break-words">{error}</p>}
      {view && (
        <div className="flex flex-col gap-4 min-w-0">
          <p className="text-sm text-white/70 break-words">
            Выберите одну награду — сундук откроется, остальное исчезнет.
          </p>
          {view.options.length === 0 && (
            <p className="text-site-red text-sm">Сундук пуст — сообщите администрации.</p>
          )}
          <div role="radiogroup" className="grid grid-cols-1 md:grid-cols-2 gap-3 min-w-0">
            {view.options.map((opt) => {
              const active = picked === opt.item_id;
              const { item } = opt;
              return (
                // A div, not a button: the card holds the whole item card (block content)
                <div
                  key={opt.item_id}
                  role="radio"
                  aria-checked={active}
                  aria-disabled={busy}
                  tabIndex={0}
                  onClick={() => !busy && choose(opt.item_id)}
                  onKeyDown={(e) => {
                    if (!busy && (e.key === 'Enter' || e.key === ' ')) {
                      e.preventDefault();
                      choose(opt.item_id);
                    }
                  }}
                  className={`flex flex-col gap-3 text-left p-3 sm:p-4 rounded-card border min-w-0 cursor-pointer outline-none focus-visible:border-gold transition-colors duration-200 ease-site ${
                    active
                      ? 'border-gold/70 bg-gold/[0.10]'
                      : 'border-white/15 bg-white/[0.03] hover:border-gold/40 hover:bg-white/[0.06]'
                  }`}
                >
                  <span className="flex items-center gap-3 min-w-0">
                    <span
                      className={`w-4 h-4 shrink-0 rounded-full border-[1.5px] flex items-center justify-center ${
                        active ? 'border-gold bg-gold/30' : 'border-white/40'
                      }`}
                    >
                      {active && <span className="w-1.5 h-1.5 rounded-full bg-gold" />}
                    </span>
                    {item.image ? (
                      <img src={item.image} alt="" className="w-12 h-12 sm:w-14 sm:h-14 shrink-0 object-contain" />
                    ) : (
                      <span className="w-12 h-12 sm:w-14 sm:h-14 shrink-0 flex items-center justify-center text-2xl text-white/30">
                        ?
                      </span>
                    )}
                    <span className="flex flex-col gap-0.5 min-w-0">
                      <span
                        className={`text-sm sm:text-base font-medium break-words ${
                          RARITY_TEXT_COLORS[item.item_rarity] ?? 'text-white'
                        }`}
                      >
                        {item.name}
                        {opt.quantity > 1 && <span className="text-white/70"> ×{opt.quantity}</span>}
                      </span>
                    </span>
                  </span>
                  <div className="min-w-0">
                    <ItemTypeLine item={item} />
                  </div>
                  {!opt.fits_class && (
                    <p
                      role="note"
                      className="flex items-start gap-2 px-3 py-2 rounded-card border border-site-red/30 bg-site-red/10 text-site-red text-xs sm:text-sm"
                    >
                      <AlertTriangle size={15} strokeWidth={2} className="shrink-0 mt-0.5" />
                      {UNFIT_WARNING}
                    </p>
                  )}
                  {item.description && (
                    <p className="text-white/75 text-xs sm:text-sm leading-relaxed break-words">{item.description}</p>
                  )}
                  <div className="min-w-0">
                    <ItemStatsView item={item} />
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </ModalShell>
  );
};

export default ChoiceChestModal;
