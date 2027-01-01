import axios from 'axios';
import { BASE_URL } from './api';
import type { ItemData } from '../redux/slices/profileSlice';

/*
  FEAT-278: «Сундук с выбором» — a misc item the player opens and trades for ONE of its variants.
  Any variant may be picked, also one the class/subclass cannot wear (`fits_class: false`);
  the level never restricts the choice.
*/

export interface ChoiceChestOption {
  item_id: number;
  quantity: number;
  /** false — the class/subclass cannot wear it (still allowed, e.g. to sell it) */
  fits_class: boolean;
  /** The full item card */
  item: ItemData;
}

export interface ChoiceChestView {
  inventory_item_id: number;
  chest: ItemData;
  options: ChoiceChestOption[];
}

export interface ChoiceChestOpenResult {
  success: boolean;
  message: string;
  chest_item_id: number;
  item_id: number;
  item_name: string;
  quantity: number;
  fits_class: boolean;
}

/** GET /inventory/{cid}/choice-chest/{rowId} — the variants of a chest in the character's bag */
export const fetchChoiceChest = async (characterId: number, rowId: number): Promise<ChoiceChestView> => {
  const res = await axios.get<ChoiceChestView>(`${BASE_URL}/inventory/${characterId}/choice-chest/${rowId}`);
  return res.data;
};

/** POST /inventory/{cid}/choice-chest/{rowId}/open — one chest is taken, the picked variant added */
export const openChoiceChest = async (
  characterId: number,
  rowId: number,
  itemId: number,
): Promise<ChoiceChestOpenResult> => {
  const res = await axios.post<ChoiceChestOpenResult>(
    `${BASE_URL}/inventory/${characterId}/choice-chest/${rowId}/open`,
    { item_id: itemId },
  );
  return res.data;
};

/** Admin: one variant of a chest in the item editor (`choice_options` of the admin item read) */
export interface ChoiceOptionAdmin {
  item_id: number;
  quantity: number;
  sort_order?: number;
  name?: string | null;
  image?: string | null;
  item_type?: string | null;
  item_rarity?: string | null;
  /** A limited item cannot be a variant (the server refuses it) */
  max_copies?: number | null;
}
