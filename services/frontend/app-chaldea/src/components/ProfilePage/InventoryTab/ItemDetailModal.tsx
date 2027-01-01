import { useEffect } from 'react';
import { useAppSelector, useAppDispatch } from '../../../redux/store';
import {
  selectItemDetailModal,
  selectInventory,
  selectRepairLoading,
  closeItemDetailModal,
  fetchItemDetail,
  repairItem,
  selectEquipmentRules,
} from '../../../redux/slices/profileSlice';
import { STAT_LABELS, PERCENTAGE_STATS } from '../constants';
import toast from 'react-hot-toast';
import ItemArtwork from '../../CommonComponents/ItemArtwork';
import ItemTypeLine from '../../CommonComponents/ItemTypeLine';
import ItemStatsView from '../../CommonComponents/ItemStatsView';
import { ForbiddenCardNote } from '../../CommonComponents/EquipForbidden';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import { isForbiddenForCharacter } from '../../../utils/equipmentRules';
import { useCurrency } from '../../../hooks/useCurrency';

interface DurabilityBarProps {
  current: number;
  max: number;
  large?: boolean;
}

const DurabilityBar = ({ current, max, large = false }: DurabilityBarProps) => {
  const pct = max > 0 ? (current / max) * 100 : 0;
  const barColor =
    current === 0
      ? 'bg-red-800'
      : pct < 25
        ? 'bg-site-red'
        : pct < 50
          ? 'bg-yellow-500'
          : 'bg-stat-energy';

  return (
    <div className="w-full">
      <div className="flex justify-between items-center mb-1">
        <span className="text-xs text-white/70">Прочность</span>
        <span className={`text-xs ${current === 0 ? 'text-site-red font-medium' : 'text-white/70'}`}>
          {current === 0 ? 'Сломан' : `${current}/${max}`}
        </span>
      </div>
      <div className={`w-full ${large ? 'h-2.5' : 'h-1.5'} bg-white/10 rounded-full overflow-hidden`}>
        <div
          className={`h-full ${barColor} rounded-full transition-all duration-300`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
};

interface ItemDetailModalInnerProps {
  characterId: number;
}

const ItemDetailModalInner = ({ characterId }: ItemDetailModalInnerProps) => {
  const { format } = useCurrency();
  const dispatch = useAppDispatch();
  const modal = useAppSelector(selectItemDetailModal);
  const inventory = useAppSelector(selectInventory);
  const repairBusy = useAppSelector(selectRepairLoading);
  const equipmentRules = useAppSelector(selectEquipmentRules);

  const { isOpen, inventoryItem, detail, loading, slotType } = modal;

  // Fetch item detail when modal opens
  useEffect(() => {
    if (!isOpen || !inventoryItem || !characterId) return;
    const source = slotType ? 'equipment' : 'inventory';
    dispatch(fetchItemDetail({
      characterId,
      inventoryItemId: inventoryItem.id,
      source,
    }));
  }, [isOpen, inventoryItem, characterId, slotType, dispatch]);

  const handleClose = () => dispatch(closeItemDetailModal());

  // Find repair kits in inventory
  const repairKits = inventory.filter(
    (inv) => inv.item.repair_power != null && inv.item.repair_power > 0,
  );

  const handleRepair = async (repairKitItemId: number) => {
    if (!inventoryItem) return;
    const source = slotType ? 'equipment' : 'inventory';
    try {
      const result = await dispatch(
        repairItem({
          characterId,
          payload: {
            item_row_id: inventoryItem.id,
            repair_kit_item_id: repairKitItemId,
            source,
          },
        }),
      );
      if (result.meta.requestStatus === 'fulfilled') {
        toast.success('Предмет починен!');
        // Re-fetch detail
        dispatch(fetchItemDetail({
          characterId,
          inventoryItemId: inventoryItem.id,
          source,
        }));
      } else {
        const payload = result.payload as string | undefined;
        toast.error(payload ?? 'Не удалось починить предмет');
      }
    } catch {
      toast.error('Произошла ошибка при ремонте');
    }
  };

  const item = detail?.item ?? inventoryItem?.item;
  if (!item) return null;

  const isUnidentified = detail ? !detail.is_identified : inventoryItem?.is_identified === false;
  const enhancementSpent = detail?.enhancement_points_spent ?? inventoryItem?.enhancement_points_spent ?? 0;
  const maxDurability = detail?.max_durability ?? item.max_durability ?? 0;
  const currentDurability = detail?.current_durability ?? inventoryItem?.current_durability;
  const effectiveDurability = currentDurability ?? maxDurability;
  const hasDurability = maxDurability > 0;
  const needsRepair = hasDurability && effectiveDurability < maxDurability;

  // Class/subclass rules of the character (same check as the inventory cell lock)
  const isForbidden = isForbiddenForCharacter(item, equipmentRules);

  return (
    <ModalShell
      open={isOpen}
      onClose={handleClose}
      title={item.name}
      size="md"
    >
            {loading && !detail ? (
              <div className="flex items-center justify-center py-12">
                <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
              </div>
            ) : (
              <div className="overflow-hidden">
                {/* Header: full picture + enhancement + type (the name is the modal title) */}
                <div className="flex flex-col items-center gap-3 mb-4 text-center">
                  <ItemArtwork
                    name={item.name}
                    fullImage={item.full_image}
                    image={item.image}
                    recipeResultImage={item.recipe_result_image}
                    recipeResultName={item.recipe_result_name}
                  />
                  <div className="min-w-0 max-w-full">
                    {enhancementSpent > 0 && (
                      <span className="text-gold text-sm font-medium bg-gold/10 px-2 py-0.5 rounded-full">
                        +{enhancementSpent}
                      </span>
                    )}
                    <div className="mt-2">
                      <ItemTypeLine item={item} />
                    </div>
                  </div>
                </div>

                {isForbidden && <ForbiddenCardNote />}

                {/* Durability bar */}
                {hasDurability && (
                  <div className="mb-4">
                    <DurabilityBar current={effectiveDurability} max={maxDurability} large />
                  </div>
                )}

                {/* Description */}
                {item.description && (
                  <div className="mb-4">
                    <p className="text-white/80 text-sm leading-relaxed">{item.description}</p>
                  </div>
                )}

                <ItemStatsView
                  item={item}
                  enhancementBonuses={detail?.enhancement_bonuses}
                  enhancementSpent={enhancementSpent}
                  socketedItems={detail?.socketed_items}
                  unidentified={isUnidentified}
                />

                {/* Sockets */}
                {item.socket_count > 0 && (
                  <div className="mb-4">
                    <h3 className="gold-text text-base font-medium uppercase mb-2 text-center">
                      {['ring', 'necklace', 'bracelet'].includes(item.item_type) ? 'Камни' : 'Руны'} [{(detail?.socketed_items ?? []).filter((s: any) => s.item_id != null).length}/{item.socket_count}]
                    </h3>
                    <div className="flex gap-3 flex-wrap justify-center">
                      {Array.from({ length: item.socket_count }, (_, i) => {
                        const slot = (detail?.socketed_items ?? [])[i];
                        const hasFill = slot?.item_id != null;
                        return (
                          <div key={i} className="group relative">
                            <div
                              className={`w-12 h-12 rounded-lg border-2 ${
                                hasFill
                                  ? slot?.item_type === 'rune'
                                    ? 'border-purple-400/60 bg-purple-400/10'
                                    : 'border-gold/60 bg-gold/10'
                                  : 'border-white/20 bg-white/5'
                              } flex items-center justify-center overflow-hidden`}
                            >
                              {hasFill && slot?.image ? (
                                <img src={slot.image} alt={slot.name ?? ''} className="w-10 h-10 object-cover rounded" />
                              ) : hasFill ? (
                                <span className="text-gold text-sm font-medium">
                                  {slot?.item_type === 'rune' ? '᚛' : '◆'}
                                </span>
                              ) : (
                                <span className="text-white/20 text-lg">○</span>
                              )}
                            </div>
                            {/* Tooltip on hover */}
                            {hasFill && slot && (
                              <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 hidden group-hover:block z-50 pointer-events-none">
                                <div className="bg-[#1a1a2e] border border-gold/30 rounded-lg px-3 py-2 shadow-lg min-w-[160px]">
                                  <p className={`text-sm font-medium mb-1 ${slot.item_type === 'rune' ? 'text-purple-300' : 'text-gold'}`}>
                                    {slot.name}
                                  </p>
                                  {Object.entries(slot.modifiers || {}).filter(([, v]) => v !== 0).map(([key, val]) => (
                                    <p key={key} className="text-xs text-site-blue">
                                      {STAT_LABELS[key] ?? key}: {Number(val) > 0 ? '+' : ''}{val}
                                      {PERCENTAGE_STATS.has(key) ? '%' : ''}
                                    </p>
                                  ))}
                                  {Object.keys(slot.modifiers || {}).length === 0 && (
                                    <p className="text-xs text-white/40">Нет бонусов</p>
                                  )}
                                </div>
                                <div className="w-2 h-2 bg-[#1a1a2e] border-r border-b border-gold/30 rotate-45 absolute left-1/2 -translate-x-1/2 -bottom-1" />
                              </div>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}

                {/* Identification status */}
                {isUnidentified && (
                  <div className="mb-4 px-3 py-2 bg-white/5 rounded-card">
                    <span className="text-white/60 text-sm">Предмет не опознан</span>
                  </div>
                )}

                {/* Repair section */}
                {needsRepair && (
                  <div className="mb-4">
                    <h3 className="gold-text text-base font-medium uppercase mb-2">
                      Ремонт
                    </h3>
                    {repairKits.length === 0 ? (
                      <p className="text-white/50 text-sm">Нет ремонт-комплектов</p>
                    ) : (
                      <div className="flex flex-col gap-2">
                        {repairKits.map((kit) => (
                          <button
                            key={kit.id}
                            onClick={() => handleRepair(kit.item.id)}
                            disabled={repairBusy}
                            className={`
                              flex items-center justify-between gap-3
                              px-3 py-2 rounded-card
                              bg-white/5 hover:bg-white/10
                              transition-colors duration-200
                              text-left
                              ${repairBusy ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}
                            `}
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              {kit.item.image && (
                                <img
                                  src={kit.item.image}
                                  alt={kit.item.name}
                                  className="w-8 h-8 rounded-full object-cover flex-shrink-0"
                                />
                              )}
                              <div className="min-w-0">
                                <span className="text-white text-sm block truncate">
                                  {kit.item.name}
                                </span>
                                <span className="text-white/50 text-xs">
                                  +{kit.item.repair_power}% | x{kit.quantity}
                                </span>
                              </div>
                            </div>
                            <span className="text-site-blue text-sm font-medium flex-shrink-0">
                              Починить
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Footer: level, price */}
                <div className="flex items-center justify-between pt-3 border-t border-white/10">
                  <span className="text-white/50 text-xs">
                    Уровень {item.item_level}
                  </span>
                  {item.price > 0 && (
                    <span className="text-gold text-xs">
                      {format(item.price)}
                    </span>
                  )}
                </div>
              </div>
            )}
    </ModalShell>
  );
};

interface ItemDetailModalProps {
  characterId: number;
}

const ItemDetailModal = ({ characterId }: ItemDetailModalProps) => {
  const { isOpen } = useAppSelector(selectItemDetailModal);
  if (!isOpen) return null;
  return <ItemDetailModalInner characterId={characterId} />;
};

export default ItemDetailModal;
