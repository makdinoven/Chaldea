import React, { useCallback, useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'motion/react';
import toast from 'react-hot-toast';
import axios from 'axios';
import { useAppDispatch, useAppSelector } from '../../../redux/store';
import {
  selectContextMenu,
  closeContextMenu,
  equipItem,
  unequipItem,
  useItem,
  useBuffItem,
  eatFood,
  dropItem,
  learnRecipeFromItem,
  identifyItem,
  fetchInventory,
  openItemDetailModal,
  selectInventory,
  InventoryItem,
} from '../../../redux/slices/profileSlice';
import { BASE_URL } from '../../../api/api';
import { EQUIPMENT_TYPES } from '../constants';
import ConfirmationModal from '../../ui/ConfirmationModal';
import RepairModal from './RepairModal';
import SharpeningModal from '../CraftTab/SharpeningModal';
import type { SharpenableItemRef } from '../CraftTab/SharpeningModal';
import GemSocketModal from '../CraftTab/GemSocketModal';
import type { JewelryItemRef } from '../CraftTab/GemSocketModal';
import {
  JEWELRY_SOCKET_TYPES,
  MAX_ENHANCEMENT_POINTS,
  RUNE_SOCKET_TYPES,
  SHARPENABLE_ITEM_TYPES,
} from '../../../constants/professions';
import { getClientPrefs } from '../../../utils/clientPrefs';
import { packIntoBackpack } from '../../../api/backpack';
import { apiErrorMessage } from '../../../api/errors';
import useBackpack from '../../CommonComponents/ItemSlot/useBackpack';
import { isHomeTeleportScroll } from '../../../utils/houseItems';
import HomeTeleportModal from './HomeTeleportModal';
import ChoiceChestModal from './ChoiceChestModal';
import ItemReadModal from './ItemReadModal';
import { fetchReadableItemIds } from '../../../api/questSources';
import { QUEST_UPDATED_EVENT } from '../../../types/quests';

const parseSocketedGems = (raw: string | null | undefined): (number | null)[] => {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as (number | null)[]) : [];
  } catch {
    return [];
  }
};

interface ItemContextMenuProps {
  characterId: number;
}

interface MenuAction {
  label: string;
  handler: () => void;
}

const ItemContextMenu = ({ characterId }: ItemContextMenuProps) => {
  const dispatch = useAppDispatch();
  const contextMenu = useAppSelector(selectContextMenu);
  const currentLocation = useAppSelector(state => state.user.character?.current_location);
  const menuRef = useRef<HTMLDivElement>(null);
  // FEAT-178: what the camp backpack has room for (only while a menu is open)
  const { state: backpack } = useBackpack(contextMenu.isOpen ? characterId : null, contextMenu.isOpen);

  // Confirmation modal state for drop actions
  const [confirmModal, setConfirmModal] = useState<{
    isOpen: boolean;
    message: string;
    onConfirm: () => void;
  }>({ isOpen: false, message: '', onConfirm: () => {} });

  /** Asks first — unless the player turned confirmations off in the settings. */
  const confirmDangerous = (request: { isOpen: true; message: string; onConfirm: () => void }) => {
    if (getClientPrefs().confirmDangerous) setConfirmModal(request);
    else request.onConfirm();
  };

  // Repair modal state
  const [repairModal, setRepairModal] = useState<{
    isOpen: boolean;
    inventoryItem: InventoryItem | null;
    source: string;
  }>({ isOpen: false, inventoryItem: null, source: 'inventory' });

  // Sharpening modal state (any player with a matching stone, FEAT-165)
  const [sharpenTarget, setSharpenTarget] = useState<SharpenableItemRef | null>(null);
  // Socket modal state: anyone inserts, only the matching profession extracts
  const [socketTarget, setSocketTarget] = useState<JewelryItemRef | null>(null);
  // Home teleport scroll dialog (FEAT-180 stage 6b)
  const [homeScroll, setHomeScroll] = useState<{ rowId: number; name: string } | null>(null);
  // «Открыть» a choice chest (FEAT-278)
  const [chestTarget, setChestTarget] = useState<{ rowId: number; name: string } | null>(null);
  // «Прочитать» (FEAT-223): a note with its own text or one that opens a quest
  const [readTarget, setReadTarget] = useState<{ itemId: number; name: string } | null>(null);
  const inventory = useAppSelector(selectInventory);
  const [readableIds, setReadableIds] = useState<Set<number>>(() => new Set());

  // Bag items that open a quest — refetched with the inventory and on every quest push
  const loadReadableIds = useCallback(async () => {
    try {
      setReadableIds(new Set(await fetchReadableItemIds(characterId)));
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось узнать, какие записки можно прочитать'), {
        id: 'readable-items-error',
      });
    }
  }, [characterId]);

  useEffect(() => {
    void loadReadableIds();
  }, [loadReadableIds, inventory]);

  useEffect(() => {
    const onQuestUpdate = () => void loadReadableIds();
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdate);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdate);
  }, [loadReadableIds]);

  // Close on click outside
  useEffect(() => {
    if (!contextMenu.isOpen) return;

    const handleClickOutside = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        dispatch(closeContextMenu());
      }
    };

    // Delay listener to avoid immediate close from the opening click
    const timer = setTimeout(() => {
      document.addEventListener('mousedown', handleClickOutside);
    }, 0);

    return () => {
      clearTimeout(timer);
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [contextMenu.isOpen, dispatch]);

  const handleAction = async (
    actionFn: () => Promise<unknown>,
    successMsg: string,
  ) => {
    dispatch(closeContextMenu());
    try {
      const result = await actionFn() as { meta?: { requestStatus?: string }; payload?: string };
      if (result?.meta?.requestStatus === 'rejected') {
        toast.error(result.payload ?? 'Произошла ошибка');
      } else {
        toast.success(successMsg);
      }
    } catch {
      toast.error('Произошла ошибка');
    }
  };

  const getActions = (inventoryItem: InventoryItem): MenuAction[] => {
    const { item } = inventoryItem;
    const itemType = item.item_type;
    const actions: MenuAction[] = [];

    // Описание — open item detail modal
    actions.push({
      label: 'Описание',
      handler: () => {
        dispatch(closeContextMenu());
        dispatch(openItemDetailModal({
          inventoryItem,
          slotType: contextMenu.slotType,
        }));
      },
    });

    // Опознать — only for unidentified items not in equipment
    if (!contextMenu.slotType && inventoryItem.is_identified === false) {
      actions.push({
        label: 'Опознать',
        handler: () => {
          dispatch(closeContextMenu());
          setConfirmModal({
            isOpen: true,
            message: `Опознать "${item.name}"? Будет израсходован подходящий свиток идентификации.`,
            onConfirm: () => {
              setConfirmModal((prev) => ({ ...prev, isOpen: false }));
              handleAction(
                () =>
                  dispatch(
                    identifyItem({
                      characterId,
                      inventoryItemId: inventoryItem.id,
                    }),
                  ),
                'Предмет опознан!',
              );
            },
          });
        },
      });
    }

    // Починить — for items with durability that need repair
    const maxDurability = item.max_durability ?? 0;
    const currentDurability = inventoryItem.current_durability;
    const effectiveDurability = currentDurability ?? maxDurability;
    if (maxDurability > 0 && effectiveDurability < maxDurability) {
      actions.push({
        label: 'Починить',
        handler: () => {
          dispatch(closeContextMenu());
          const source = contextMenu.slotType ? 'equipment' : 'inventory';
          setRepairModal({
            isOpen: true,
            inventoryItem,
            source,
          });
        },
      });
    }

    // Заточить — any player; the modal lists only stones of the matching group
    const pointsSpent = inventoryItem.enhancement_points_spent ?? 0;
    if (
      SHARPENABLE_ITEM_TYPES.has(itemType) &&
      inventoryItem.id > 0 &&
      (contextMenu.slotType || inventoryItem.is_identified !== false) &&
      pointsSpent < MAX_ENHANCEMENT_POINTS
    ) {
      actions.push({
        label: 'Заточить',
        handler: () => {
          dispatch(closeContextMenu());
          setSharpenTarget({
            rowId: inventoryItem.id,
            itemId: item.id,
            name: item.name,
            image: item.image,
            itemType,
            itemRarity: item.item_rarity,
            pointsSpent,
            source: contextMenu.slotType ? 'equipment' : 'inventory',
          });
        },
      });
    }

    // Гнёзда — runes (weapon/armor/helmet/cloak) or gems (jewelry) for everyone
    const socketedGems = parseSocketedGems(inventoryItem.socketed_gems);
    const hasSocketTypes = RUNE_SOCKET_TYPES.has(itemType) || JEWELRY_SOCKET_TYPES.has(itemType);
    // Legacy belts are listed only while they still hold runes (extraction)
    const legacyBeltWithRunes = itemType === 'belt' && socketedGems.some((g) => g !== null);
    if (
      ((hasSocketTypes && (item.socket_count ?? 0) > 0) || legacyBeltWithRunes) &&
      inventoryItem.id > 0 &&
      (contextMenu.slotType || inventoryItem.is_identified !== false)
    ) {
      actions.push({
        label: 'Гнёзда',
        handler: () => {
          dispatch(closeContextMenu());
          setSocketTarget({
            rowId: inventoryItem.id,
            itemId: item.id,
            name: item.name,
            image: item.image,
            itemType,
            itemRarity: item.item_rarity,
            socketCount: item.socket_count ?? 0,
            socketedGems,
            enhancementPointsSpent: inventoryItem.enhancement_points_spent ?? 0,
            source: contextMenu.slotType ? 'equipment' : 'inventory',
          });
        },
      });
    }

    // Снять — only when opened from an equipment/fast slot
    if (contextMenu.slotType) {
      actions.push({
        label: 'Снять',
        handler: () =>
          handleAction(
            () => dispatch(unequipItem({ characterId, slotType: contextMenu.slotType! })),
            'Предмет снят',
          ),
      });
    }

    // Надеть — only for equipment types and only when NOT already equipped
    if (!contextMenu.slotType && EQUIPMENT_TYPES.has(itemType)) {
      actions.push({
        label: 'Надеть',
        handler: () =>
          handleAction(
            () => dispatch(equipItem({ characterId, itemId: item.id, inventoryItemId: inventoryItem.id })),
            'Предмет экипирован',
          ),
      });
    }

    // Съесть — food gives satiety (FEAT-164); replaces «Использовать».
    // FEAT-272: a drink fills its own slot — «Выпить».
    if (itemType === 'consumable' && item.is_food) {
      const isDrink = Boolean(item.is_drink);
      actions.push({
        label: isDrink ? 'Выпить' : 'Съесть',
        handler: () => {
          dispatch(closeContextMenu());
          (async () => {
            try {
              const result = await dispatch(
                eatFood({ characterId, inventoryItemId: inventoryItem.id }),
              );
              if (eatFood.rejected.match(result)) {
                toast.error(result.payload ?? (isDrink ? 'Не удалось выпить напиток' : 'Не удалось съесть предмет'));
              } else if (eatFood.fulfilled.match(result)) {
                toast.success(result.payload.message || (isDrink ? 'Вы выпили' : 'Вы поели'));
              }
            } catch {
              toast.error(isDrink ? 'Не удалось выпить напиток' : 'Не удалось съесть предмет');
            }
          })();
        },
      });
    }
    if (itemType === 'consumable') {
      // В рюкзак — consumables for a dungeon run (FEAT-178), packed outside one
      if (!contextMenu.slotType && backpack?.backpack && !backpack.in_dungeon) {
        const pack = (quantity: number) => {
          dispatch(closeContextMenu());
          (async () => {
            try {
              await packIntoBackpack(characterId, inventoryItem.id, quantity);
              toast.success(quantity > 1 ? `В рюкзаке: ${item.name} ×${quantity}` : `В рюкзаке: ${item.name}`);
              dispatch(fetchInventory(characterId));
            } catch (e) {
              toast.error(apiErrorMessage(e, 'Не удалось положить в рюкзак'));
            }
          })();
        };
        actions.push({ label: 'В рюкзак', handler: () => pack(1) });
        if (inventoryItem.quantity > 1) {
          actions.push({ label: `В рюкзак — все (${inventoryItem.quantity})`, handler: () => pack(inventoryItem.quantity) });
        }
      }
    }
    if (itemType === 'consumable' && !item.is_food) {
      // Использовать — for buff items (books etc.) or regular consumables
      if (item.buff_type && item.buff_value != null && item.buff_duration_minutes != null) {
        // Buff item — use dedicated buff endpoint
        actions.push({
          label: 'Использовать',
          handler: () => {
            dispatch(closeContextMenu());
            (async () => {
              try {
                const result = await dispatch(
                  useBuffItem({ characterId, inventoryItemId: inventoryItem.id }),
                );
                if (result.meta.requestStatus === 'rejected') {
                  toast.error((result.payload as string) ?? 'Произошла ошибка');
                } else {
                  const data = result.payload as { message?: string };
                  toast.success(data?.message ?? 'Бафф активирован');
                }
              } catch {
                toast.error('Произошла ошибка');
              }
            })();
          },
        });
      } else {
        // Regular consumable
        actions.push({
          label: 'Использовать',
          handler: () =>
            handleAction(
              () =>
                dispatch(
                  useItem({ characterId, itemId: item.id, quantity: 1 }),
                ),
              'Предмет использован',
            ),
        });
      }
    }

    // Вернуться домой — a home teleport scroll goes through its own dialog (FEAT-180 stage 6b);
    // the generic use endpoint refuses it.
    if (!contextMenu.slotType && isHomeTeleportScroll(item) && inventoryItem.id > 0) {
      actions.push({
        label: 'Вернуться домой',
        handler: () => {
          dispatch(closeContextMenu());
          setHomeScroll({ rowId: inventoryItem.id, name: item.name });
        },
      });
    }

    // Открыть — a choice chest: pick one of its variants (FEAT-278); bag items only
    if (!contextMenu.slotType && item.is_choice_chest && inventoryItem.id > 0 && inventoryItem.is_identified !== false) {
      actions.push({
        label: 'Открыть',
        handler: () => {
          dispatch(closeContextMenu());
          setChestTarget({ rowId: inventoryItem.id, name: item.name });
        },
      });
    }

    // Прочитать — a note with its own text, or one that opens a quest (FEAT-223); bag items only
    if (!contextMenu.slotType && (item.has_read_text || readableIds.has(item.id))) {
      actions.push({
        label: 'Прочитать',
        handler: () => {
          dispatch(closeContextMenu());
          setReadTarget({ itemId: item.id, name: item.name });
        },
      });
    }

    // Изучить — only for recipe items
    if (itemType === 'recipe' && item.blueprint_recipe_id) {
      actions.push({
        label: 'Изучить',
        handler: () =>
          handleAction(
            () =>
              dispatch(
                learnRecipeFromItem({
                  characterId,
                  recipeId: item.blueprint_recipe_id!,
                }),
              ),
            'Рецепт изучен',
          ),
      });
    }

    // Выбросить — drop 1 (with confirmation)
    actions.push({
      label: 'Выбросить',
      handler: () => {
        dispatch(closeContextMenu());
        confirmDangerous({
          isOpen: true,
          message: `Предмет "${item.name}" (x1) будет выброшен.`,
          onConfirm: () => {
            setConfirmModal((prev) => ({ ...prev, isOpen: false }));
            handleAction(
              () =>
                dispatch(
                  dropItem({ characterId, itemId: item.id, quantity: 1 }),
                ),
              'Предмет выброшен',
            );
          },
        });
      },
    });

    // Удалить — drop all (with confirmation)
    if (inventoryItem.quantity > 1) {
      actions.push({
        label: 'Удалить',
        handler: () => {
          dispatch(closeContextMenu());
          confirmDangerous({
            isOpen: true,
            message: `Все предметы "${item.name}" (x${inventoryItem.quantity}) будут выброшены.`,
            onConfirm: () => {
              setConfirmModal((prev) => ({ ...prev, isOpen: false }));
              handleAction(
                () =>
                  dispatch(
                    dropItem({
                      characterId,
                      itemId: item.id,
                      quantity: inventoryItem.quantity,
                    }),
                  ),
                'Предметы удалены',
              );
            },
          });
        },
      });
    }

    // Бросить на локацию — only when character has a current location.
    // FEAT-272: not an unidentified piece (it would come back identified from the ground).
    if (currentLocation && inventoryItem.is_identified !== false) {
      actions.push({
        label: 'Бросить на локацию',
        handler: () => {
          dispatch(closeContextMenu());
          confirmDangerous({
            isOpen: true,
            message: `Бросить "${item.name}" (x1) на локацию "${currentLocation.name}"?`,
            onConfirm: async () => {
              setConfirmModal((prev) => ({ ...prev, isOpen: false }));
              try {
                await axios.post(
                  `${BASE_URL}/locations/${currentLocation.id}/loot/drop`,
                  {
                    character_id: characterId,
                    item_id: item.id,
                    quantity: 1,
                  }
                );
                toast.success('Предмет брошен на локацию');
                dispatch(fetchInventory(characterId));
              } catch (err) {
                const message =
                  axios.isAxiosError(err) && err.response?.data?.detail
                    ? err.response.data.detail
                    : 'Не удалось бросить предмет на локацию';
                toast.error(message);
              }
            },
          });
        },
      });
    }

    // Продать — placeholder for future
    actions.push({
      label: 'Продать',
      handler: () => {
        dispatch(closeContextMenu());
        toast('Продажа скоро будет доступна');
      },
    });

    return actions;
  };

  // Use callback ref to avoid "ref is not a prop" warning with motion components
  const setMenuRef = useCallback((node: HTMLDivElement | null) => {
    (menuRef as React.MutableRefObject<HTMLDivElement | null>).current = node;
  }, []);

  const closeConfirmModal = () => {
    setConfirmModal((prev) => ({ ...prev, isOpen: false }));
  };

  return (
    <>
      <AnimatePresence>
        {contextMenu.isOpen && contextMenu.item && (
          <motion.div
            key="item-context-menu"
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.95 }}
            transition={{ duration: 0.15 }}
            className="context-menu"
            style={{
              position: 'fixed',
              top: contextMenu.y,
              left: contextMenu.x,
              zIndex: 100,
            }}
          >
            <div ref={setMenuRef}>
              <div className="px-3 py-1.5 mb-1">
                <span className="gold-text text-sm font-medium">
                  {contextMenu.item.item.name}
                </span>
              </div>
              {getActions(contextMenu.item).map((action) => (
                <button
                  key={action.label}
                  onClick={action.handler}
                  className="dropdown-item w-full text-left"
                >
                  {action.label}
                </button>
              ))}
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      <ConfirmationModal
        isOpen={confirmModal.isOpen}
        message={confirmModal.message}
        onConfirm={confirmModal.onConfirm}
        onCancel={closeConfirmModal}
      />

      {repairModal.isOpen && repairModal.inventoryItem && (
        <RepairModal
          isOpen={repairModal.isOpen}
          characterId={characterId}
          inventoryItem={repairModal.inventoryItem}
          source={repairModal.source}
          onClose={() => setRepairModal({ isOpen: false, inventoryItem: null, source: 'inventory' })}
        />
      )}

      {sharpenTarget && (
        <SharpeningModal
          characterId={characterId}
          item={sharpenTarget}
          onClose={() => setSharpenTarget(null)}
        />
      )}

      {chestTarget && (
        <ChoiceChestModal
          characterId={characterId}
          inventoryItemId={chestTarget.rowId}
          chestName={chestTarget.name}
          onClose={() => setChestTarget(null)}
        />
      )}

      {homeScroll && (
        <HomeTeleportModal
          characterId={characterId}
          inventoryItemId={homeScroll.rowId}
          scrollName={homeScroll.name}
          onClose={() => setHomeScroll(null)}
        />
      )}

      {readTarget && (
        <ItemReadModal
          characterId={characterId}
          itemId={readTarget.itemId}
          itemName={readTarget.name}
          onClose={() => setReadTarget(null)}
        />
      )}

      {socketTarget && (
        <GemSocketModal
          characterId={characterId}
          item={socketTarget}
          onClose={() => setSocketTarget(null)}
        />
      )}
    </>
  );
};

export default ItemContextMenu;
