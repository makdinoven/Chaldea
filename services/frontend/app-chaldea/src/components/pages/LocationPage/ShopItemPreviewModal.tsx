import { useEffect, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../../api/api';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import ItemArtwork from '../../CommonComponents/ItemArtwork';
import ItemTypeLine from '../../CommonComponents/ItemTypeLine';
import ItemStatsView from '../../CommonComponents/ItemStatsView';
import type { ItemStatsSource } from '../../CommonComponents/ItemStatsView';
import { ForbiddenCardNote } from '../../CommonComponents/EquipForbidden';
import { isForbiddenForCharacter } from '../../../utils/equipmentRules';
import type { EquipmentRules } from '../../../utils/equipmentRules';

/**
 * GET /locations/npcs/{npc_id}/shop/{shop_item_id}/item — the catalogue template of a good on
 * sale. A bag item's template (`ItemData`) fits the same shape, so the sell tab reuses it.
 */
export type ShopItemPreview = ItemStatsSource & {
  shop_item_id?: number;
  npc_id?: number;
  item_id?: number;
  name: string;
  description?: string | null;
  image: string | null;
  full_image?: string | null;
  item_type: string;
  item_rarity: string;
  item_level: number;
  /** FEAT-280: icon / name of the item a recipe item teaches (null for other items) */
  recipe_result_image?: string | null;
  recipe_result_name?: string | null;
  armor_subclass?: string | null;
  weapon_subclass?: string | null;
  /** FEAT-273: a weapon's damage type («Тип урона» under the type line) */
  primary_damage_type?: string | null;
  is_food?: boolean;
  /** FEAT-272: a drink reads «Напиток» */
  is_drink?: boolean;
  is_backpack?: boolean;
  is_mask?: boolean;
  max_durability?: number | null;
  socket_count?: number | null;
};

const SOCKET_ITEM_TYPES: readonly string[] = ['ring', 'necklace', 'bracelet'];

const previewErrorText = (err: unknown): string => {
  if (axios.isAxiosError(err)) {
    const detail: unknown = err.response?.data?.detail;
    if (typeof detail === 'string' && detail) return detail;
    if (!err.response) return 'Нет связи с сервером';
  }
  return 'Не удалось загрузить характеристики предмета';
};

interface ShopItemPreviewModalProps {
  npcId: number;
  /** A shop row: its template is fetched from locations-service */
  shopItemId?: number | null;
  /** A template already at hand (a bag item on the sell tab): no request */
  initialItem?: ShopItemPreview | null;
  /** Shown as the title while the template loads */
  fallbackName: string;
  /** Rules of the current character; null = no character / not loaded (no warning) */
  rules: EquipmentRules | null;
  /** Must be stable (useCallback): a failed load closes the window through it */
  onClose: () => void;
}

const ShopItemPreviewModal = ({
  npcId,
  shopItemId,
  initialItem,
  fallbackName,
  rules,
  onClose,
}: ShopItemPreviewModalProps) => {
  const [item, setItem] = useState<ShopItemPreview | null>(initialItem ?? null);

  useEffect(() => {
    if (initialItem || shopItemId == null) return undefined;
    let cancelled = false;
    axios
      .get<ShopItemPreview>(`${BASE_URL}/locations/npcs/${npcId}/shop/${shopItemId}/item`)
      .then((res) => {
        if (!cancelled) setItem(res.data);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        toast.error(previewErrorText(err));
        onClose();
      });
    return () => {
      cancelled = true;
    };
  }, [npcId, shopItemId, initialItem, onClose]);

  const forbidden = item ? isForbiddenForCharacter(item, rules) : false;
  const maxDurability = item?.max_durability ?? 0;
  const socketCount = item?.socket_count ?? 0;

  return (
    <ModalShell open onClose={onClose} title={item?.name ?? fallbackName} size="md">
      {!item ? (
        <div className="flex items-center justify-center py-12">
          <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
        </div>
      ) : (
        <div className="overflow-hidden">
          <div className="flex flex-col items-center gap-3 mb-4 text-center">
            <ItemArtwork
              name={item.name}
              fullImage={item.full_image}
              image={item.image}
              recipeResultImage={item.recipe_result_image}
              recipeResultName={item.recipe_result_name}
            />
            <div className="min-w-0 max-w-full">
              <ItemTypeLine item={item} />
            </div>
          </div>

          {forbidden && <ForbiddenCardNote />}

          {item.description && (
            <p className="mb-4 text-white/80 text-sm leading-relaxed break-words">{item.description}</p>
          )}

          <ItemStatsView item={item} />

          {(maxDurability > 0 || socketCount > 0) && (
            <div className="mb-4 flex flex-col gap-0.5">
              {maxDurability > 0 && (
                <div className="flex justify-between items-center gap-3 text-xs sm:text-sm">
                  <span className="text-white/70">Прочность</span>
                  <span className="text-white/80">{maxDurability}</span>
                </div>
              )}
              {socketCount > 0 && (
                <div className="flex justify-between items-center gap-3 text-xs sm:text-sm">
                  <span className="text-white/70">
                    {SOCKET_ITEM_TYPES.includes(item.item_type) ? 'Гнёзда для камней' : 'Гнёзда для рун'}
                  </span>
                  <span className="text-white/80">{socketCount}</span>
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-between pt-3 border-t border-white/10">
            <span className="text-white/50 text-xs">Уровень {item.item_level}</span>
            <span className="text-white/35 text-[10px] sm:text-xs">Характеристики по каталогу</span>
          </div>
        </div>
      )}
    </ModalShell>
  );
};

export default ShopItemPreviewModal;
