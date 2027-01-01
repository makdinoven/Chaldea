import { createSlice, createAsyncThunk, createSelector, PayloadAction } from '@reduxjs/toolkit';
import axios from 'axios';
import { appendCrop, recropCharacterAvatar, type CropArea } from '../../api/avatarCrop';
import type { RootState, AppDispatch } from '../store';
import { getMe } from './userSlice';
import type { EquipmentRules } from '../../utils/equipmentRules';
import type { ItemDamageEntry, ItemEffect, ItemXpBuff } from '../../utils/itemEffects';

// --- Types ---

export interface ItemData {
  id: number;
  name: string;
  image: string | null;
  /** FEAT-280: icon / name of the item a recipe item teaches (null for other items) */
  recipe_result_image?: string | null;
  recipe_result_name?: string | null;
  /** Uncropped original; `image` is the square icon cut from it */
  full_image?: string | null;
  item_level: number;
  item_type: string;
  item_rarity: string;
  price: number;
  max_stack_size: number;
  is_unique: boolean;
  description: string | null;
  armor_subclass: string | null;
  weapon_subclass: string | null;
  primary_damage_type: string | null;
  // modifiers
  strength_modifier: number;
  agility_modifier: number;
  intelligence_modifier: number;
  endurance_modifier: number;
  health_modifier: number;
  energy_modifier: number;
  mana_modifier: number;
  stamina_modifier: number;
  charisma_modifier: number;
  luck_modifier: number;
  /** FEAT-201; absent on payloads from before the column existed */
  stealth_modifier?: number;
  /** FEAT-277: «Урон по игрокам», % — only against player characters */
  pvp_damage_bonus?: number | null;
  /** FEAT-277: «Тираж» — null = unlimited; `copies_alive` = copies in the world (cached) */
  max_copies?: number | null;
  copies_alive?: number;
  damage_modifier: number;
  dodge_modifier: number;
  // recovery
  health_recovery: number;
  energy_recovery: number;
  mana_recovery: number;
  stamina_recovery: number;
  fast_slot_bonus: number;
  blueprint_recipe_id: number | null;
  socket_count: number;
  identify_level: number | null;
  // Buff fields
  buff_type: string | null;
  buff_value: number | null;
  buff_duration_minutes: number | null;
  // Durability
  max_durability: number;
  repair_power: number | null;
  /** Food gives satiety when eaten (FEAT-164); older payloads may omit it */
  is_food?: boolean;
  /** FEAT-272: a drink — food that fills its own slot next to food */
  is_drink?: boolean;
  /** «Скрывает личность» (FEAT-199/201): head gear only; older payloads may omit it */
  is_mask?: boolean;
  /** FEAT-223: the item has its own text to read (the text itself comes only from the read route) */
  has_read_text?: boolean;
  /**
   * Battle configuration (FEAT-168). Every field is optional: an item payload
   * from before the feature — or any non-consumable — simply omits them.
   */
  consumable_action?: string | null;
  coating_turns?: number | null;
  coating_bonus_damage?: number | null;
  effects?: ItemEffect[] | null;
  damage_entries?: ItemDamageEntry[] | null;
  /** XP books (§3.9-bis): wins over the legacy `buff_*` triple above */
  xp_buffs?: ItemXpBuff[] | null;
  /** Furniture (FEAT-180): the room type it goes into and its bonus */
  furniture_room_type?: string | null;
  furniture_sleep_bonus?: number | null;
  furniture_storage_stacks?: number | null;
  furniture_xp_bonus_pct?: number | null;
  furniture_refine_bonus_pct?: number | null;
  /** Seeds (FEAT-180 stage 6a): what grows, how many, in how many hours and where */
  seed_result_item_id?: number | null;
  seed_result_quantity?: number | null;
  seed_grow_hours?: number | null;
  seed_room_type?: string | null;
  seed_herbalism_xp?: number | null;
  /** FEAT-180 stage 6b: an elite trophy hangs in a house trophy hall (resource/trophy only) */
  is_elite_trophy?: boolean;
  /** FEAT-180 stage 6b: a scroll that carries its reader home to a return circle */
  is_home_teleport?: boolean;
  /** FEAT-278: «Сундук с выбором» (misc) — «Открыть» trades it for one of its variants */
  is_choice_chest?: boolean;
}

export interface InventoryItem {
  id: number;
  character_id: number;
  item_id: number;
  quantity: number;
  /* Optional: bridge objects built from equipment/fast slots (EquipmentSlot, FastSlots) omit these. */
  is_identified?: boolean;
  enhancement_points_spent?: number;
  socketed_gems?: string | null;
  current_durability?: number | null;
  item: ItemData;
}

export interface IdentifyResult {
  success: boolean;
  item_name: string;
  scroll_used: string;
  item_rarity: string;
}

export interface EquipmentSlotData {
  id?: number;
  character_id: number;
  slot_type: string;
  item_id: number | null;
  is_enabled: boolean;
  enhancement_points_spent?: number;
  /* Optional: synthetic empty-slot placeholders (EquipmentPanel, AvatarEquipmentGrid) omit these. */
  socketed_gems?: string | null;
  current_durability?: number | null;
  /**
   * FEAT-167: effective damage of the weapon in this slot as computed by
   * inventory-service (template modifier + sharpening + gems, 0 when broken).
   * Optional: 0.0 for non-weapon slots and absent on synthetic placeholders.
   */
  effective_damage?: number;
  item: ItemData | null;
}

export interface FastSlotData {
  slot_type: string;
  item_id: number;
  quantity: number;
  name: string;
  image: string | null;
}

/**
 * `GET /characters/{id}/full_profile`.
 *
 * FEAT-171: the private half of this document (`stat_points`,
 * `currency_balance`, `level_progress`, `attributes`) is **absent from the JSON**
 * when the viewer is not the owner / an admin. ProfilePage only ever loads the
 * viewer's own character, so in practice these are always present here — the
 * optional markers exist so no render site can assume them.
 */
export interface CharacterProfile {
  name: string;
  level: number;
  stat_points?: number;
  currency_balance?: number;
  avatar: string | null;
  active_title: string | null;
  active_title_rarity: string | null;
  level_progress?: {
    /** Earned within the current level (never below 0). */
    current_exp_in_level: number;
    /** Left until the next level. */
    exp_to_next_level: number;
    progress_fraction: number;
    /** The whole step from this level to the next (the bar's 100%). */
    exp_for_level?: number;
    next_level?: number | null;
    /** No threshold above: the table's last level is reached. */
    max_level?: boolean;
    /** All the experience ever earned. */
    total_exp?: number;
  };
  attributes?: {
    current_health: number;
    max_health: number;
    current_mana: number;
    max_mana: number;
    current_energy: number;
    max_energy: number;
    current_stamina: number;
    max_stamina: number;
  };
}

export interface CharacterAttributes {
  strength: number;
  agility: number;
  intelligence: number;
  endurance: number;
  health: number;
  mana: number;
  energy: number;
  stamina: number;
  charisma: number;
  luck: number;
  /** FEAT-201: out-of-battle stat (witnesses, flight, jail escape); 0 by default */
  stealth: number;
  /** FEAT-277: «Урон по игрокам», % from worn gear (absent on old payloads) */
  pvp_damage_bonus?: number;
  damage: number;
  dodge: number;
  critical_hit_chance: number;
  critical_damage: number;
  current_health: number;
  max_health: number;
  current_mana: number;
  max_mana: number;
  current_energy: number;
  max_energy: number;
  current_stamina: number;
  max_stamina: number;
  res_effects: number;
  res_physical: number;
  res_catting: number;
  res_crushing: number;
  res_piercing: number;
  res_magic: number;
  res_fire: number;
  res_ice: number;
  res_watering: number;
  res_electricity: number;
  res_sainting: number;
  res_wind: number;
  res_damning: number;
  // Vulnerabilities (gear's vul_*_modifier): battle subtracts each from the matching res_*.
  vul_effects?: number;
  vul_physical?: number;
  vul_catting?: number;
  vul_crushing?: number;
  vul_piercing?: number;
  vul_magic?: number;
  vul_fire?: number;
  vul_ice?: number;
  vul_watering?: number;
  vul_electricity?: number;
  vul_sainting?: number;
  vul_wind?: number;
  vul_damning?: number;
  active_experience: number;
}

export interface UpgradeStatsPayload {
  strength?: number;
  agility?: number;
  intelligence?: number;
  endurance?: number;
  health?: number;
  mana?: number;
  energy?: number;
  stamina?: number;
  charisma?: number;
  luck?: number;
  stealth?: number;
}

export interface CharacterRaceInfo {
  id: number;
  id_class: number;
  id_race: number;
  id_subrace: number;
  level: number;
}

export interface ActiveBuff {
  id: number;
  character_id: number;
  buff_type: string;
  value: number;
  expires_at: string;
  source_item_name: string | null;
  remaining_seconds: number;
}

export interface UseBuffItemResult {
  success: boolean;
  buff_type: string;
  value: number;
  duration_minutes: number;
  source_item_name: string;
  message: string;
}

/** FEAT-272: food and drink are separate satiety slots */
export type SatietyKind = 'food' | 'drink';

/* Mirrors character-attributes-service SatietyInfo (FEAT-164) */
export interface SatietyInfo {
  /** FEAT-272; older payloads may omit it (= food) */
  kind?: SatietyKind;
  item_id: number | null;
  source_item_name: string | null;
  rarity: string;
  regen_bonus_percent: number;
  modifiers: Record<string, number>;
  started_at: string;
  expires_at: string;
  remaining_seconds: number;
}

export type RestBusyReason = 'battle' | 'dungeon' | 'gathering';

/* Mirrors character-attributes-service RestStatusResponse (FEAT-164) */
export interface RestStatus {
  character_id: number;
  is_resting: boolean;
  busy_reason: RestBusyReason | null;
  base_regen_percent_per_hour: number;
  regen_percent_per_hour: number;
  /** The food slot */
  satiety: SatietyInfo | null;
  /** FEAT-272: the drink slot; `regen_percent_per_hour` includes both bonuses */
  drink?: SatietyInfo | null;
  /** FEAT-180: when the character fell asleep in a house bedroom (naive UTC); the sleep multiplier is already in `regen_percent_per_hour`. */
  asleep_since?: string | null;
}

export interface EatFoodResult {
  success: boolean;
  message: string;
  satiety: SatietyInfo;
  /** How long this meal keeps the character fed (longer at a house with a kitchen). */
  satiety_hours?: number;
  /** FEAT-274: the real instant change per resource ({ health: -25 } for harmful food). */
  recovery_applied?: Record<string, number>;
}

export interface RepairItemRequest {
  item_row_id: number;
  repair_kit_item_id: number;
  source?: string;
}

export interface RepairItemResult {
  success: boolean;
  new_durability: number;
  max_durability: number;
  repair_kit_consumed: boolean;
}

/* Mirrors inventory-service schemas.SocketedItemDetail */
export interface SocketedItemDetail {
  slot_index: number;
  item_id: number | null;
  name: string | null;
  image: string | null;
  item_type: string | null;
  modifiers: Record<string, number>;
}

export interface ItemDetailResponse {
  item: ItemData;
  current_durability: number | null;
  max_durability: number;
  enhancement_points_spent: number;
  enhancement_bonuses: Record<string, number> | null;
  socketed_gems: (number | null)[] | null;
  socketed_items?: SocketedItemDetail[];
  is_identified: boolean;
  source: string;
}

export interface ItemDetailModalState {
  isOpen: boolean;
  inventoryItem: InventoryItem | null;
  detail: ItemDetailResponse | null;
  loading: boolean;
  slotType?: string;
}

export interface ContextMenuState {
  isOpen: boolean;
  x: number;
  y: number;
  item: InventoryItem | null;
  slotType?: string;
}

export interface RaceNamesMap {
  [raceId: number]: string;
}

export interface ProfileState {
  character: CharacterProfile | null;
  raceInfo: CharacterRaceInfo | null;
  attributes: CharacterAttributes | null;
  inventory: InventoryItem[];
  equipment: EquipmentSlotData[];
  fastSlots: FastSlotData[];
  activeBuffs: ActiveBuff[];
  selectedCategory: string;
  contextMenu: ContextMenuState;
  itemDetailModal: ItemDetailModalState;
  itemDetail: ItemDetailResponse | null;
  itemDetailLoading: boolean;
  repairLoading: boolean;
  loading: boolean;
  error: string | null;
  avatarUploading: boolean;
  raceNamesMap: RaceNamesMap;
  /** What the character's class/subclass may wear; null until loaded */
  equipmentRules: EquipmentRules | null;
  equipmentRulesLoading: boolean;
  equipmentRulesError: string | null;
  /** Rest regen + satiety; null until loaded */
  restStatus: RestStatus | null;
  restStatusError: string | null;
}

// --- Initial State ---

const initialState: ProfileState = {
  character: null,
  raceInfo: null,
  attributes: null,
  inventory: [],
  equipment: [],
  fastSlots: [],
  activeBuffs: [],
  selectedCategory: 'all',
  contextMenu: {
    isOpen: false,
    x: 0,
    y: 0,
    item: null,
  },
  itemDetailModal: {
    isOpen: false,
    inventoryItem: null,
    detail: null,
    loading: false,
  },
  itemDetail: null,
  itemDetailLoading: false,
  repairLoading: false,
  loading: false,
  error: null,
  avatarUploading: false,
  raceNamesMap: {},
  equipmentRules: null,
  equipmentRulesLoading: false,
  equipmentRulesError: null,
  restStatus: null,
  restStatusError: null,
};

// --- Async Thunks ---

export const fetchProfile = createAsyncThunk<
  CharacterProfile,
  number,
  { rejectValue: string }
>(
  'profile/fetchProfile',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/characters/${characterId}/full_profile`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить профиль персонажа');
    }
  },
);

export const fetchRaceInfo = createAsyncThunk<
  CharacterRaceInfo,
  number,
  { rejectValue: string }
>(
  'profile/fetchRaceInfo',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/characters/${characterId}/race_info`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить информацию о расе');
    }
  },
);

interface RaceApiItem {
  id_race: number;
  name: string;
}

export const fetchRaceNames = createAsyncThunk<
  RaceNamesMap,
  void,
  { rejectValue: string }
>(
  'profile/fetchRaceNames',
  async (_, thunkAPI) => {
    try {
      const response = await axios.get<RaceApiItem[]>('/characters/races');
      const map: RaceNamesMap = {};
      for (const race of response.data) {
        map[race.id_race] = race.name;
      }
      return map;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить названия рас');
    }
  },
);

export const fetchAttributes = createAsyncThunk<
  CharacterAttributes,
  number,
  { rejectValue: string }
>(
  'profile/fetchAttributes',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/attributes/${characterId}`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить характеристики персонажа');
    }
  },
);

export const fetchInventory = createAsyncThunk<
  InventoryItem[],
  number,
  { rejectValue: string }
>(
  'profile/fetchInventory',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/inventory/${characterId}/items`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить инвентарь');
    }
  },
);

export const fetchEquipment = createAsyncThunk<
  EquipmentSlotData[],
  number,
  { rejectValue: string }
>(
  'profile/fetchEquipment',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/inventory/${characterId}/equipment`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить экипировку');
    }
  },
);

export const fetchFastSlots = createAsyncThunk<
  FastSlotData[],
  number,
  { rejectValue: string }
>(
  'profile/fetchFastSlots',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/inventory/characters/${characterId}/fast_slots`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить быстрые слоты');
    }
  },
);

export const fetchEquipmentRules = createAsyncThunk<
  EquipmentRules,
  number,
  { rejectValue: string }
>(
  'profile/fetchEquipmentRules',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/inventory/${characterId}/equipment-rules`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить ограничения экипировки');
    }
  },
);

export const equipItem = createAsyncThunk<
  void,
  {
    characterId: number;
    itemId: number;
    inventoryItemId?: number;
    /** Target hand for weapons: 'main_weapon' | 'additional_weapons'; server picks when omitted */
    slotType?: string;
  },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/equipItem',
  async ({ characterId, itemId, inventoryItemId, slotType }, thunkAPI) => {
    try {
      const payload: { item_id: number; inventory_item_id?: number; slot_type?: string } = { item_id: itemId };
      if (inventoryItemId) payload.inventory_item_id = inventoryItemId;
      if (slotType) payload.slot_type = slotType;
      await axios.post(`/inventory/${characterId}/equip`, payload);
      // Re-fetch inventory, equipment, and attributes after successful equip
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchEquipment(characterId)),
        thunkAPI.dispatch(fetchFastSlots(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
      ]);
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось экипировать предмет');
    }
  },
);

export const unequipItem = createAsyncThunk<
  void,
  { characterId: number; slotType: string },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/unequipItem',
  async ({ characterId, slotType }, thunkAPI) => {
    try {
      await axios.post(`/inventory/${characterId}/unequip`, null, {
        params: { slot_type: slotType },
      });
      // Re-fetch inventory, equipment, and attributes after successful unequip
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchEquipment(characterId)),
        thunkAPI.dispatch(fetchFastSlots(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
      ]);
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось снять предмет');
    }
  },
);

export const useItem = createAsyncThunk<
  void,
  { characterId: number; itemId: number; quantity: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/useItem',
  async ({ characterId, itemId, quantity }, thunkAPI) => {
    try {
      await axios.post(`/inventory/${characterId}/use_item`, {
        item_id: itemId,
        quantity,
      });
      // Re-fetch inventory, equipment, fast slots, and attributes after use
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchEquipment(characterId)),
        thunkAPI.dispatch(fetchFastSlots(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
      ]);
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось использовать предмет');
    }
  },
);

export const dropItem = createAsyncThunk<
  void,
  { characterId: number; itemId: number; quantity: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/dropItem',
  async ({ characterId, itemId, quantity }, thunkAPI) => {
    try {
      await axios.delete(`/inventory/${characterId}/items/${itemId}`, {
        params: { quantity },
      });
      // Re-fetch inventory after drop
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchFastSlots(characterId)),
      ]);
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось удалить предмет');
    }
  },
);

export const learnRecipeFromItem = createAsyncThunk<
  void,
  { characterId: number; recipeId: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/learnRecipeFromItem',
  async ({ characterId, recipeId }, thunkAPI) => {
    try {
      await axios.post(`/inventory/crafting/${characterId}/learn-from-item`, {
        recipe_id: recipeId,
      });
      // Re-fetch inventory after consuming the item
      await thunkAPI.dispatch(fetchInventory(characterId));
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось изучить рецепт');
    }
  },
);

export const identifyItem = createAsyncThunk<
  IdentifyResult,
  { characterId: number; inventoryItemId: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/identifyItem',
  async ({ characterId, inventoryItemId }, thunkAPI) => {
    try {
      const response = await axios.post(`/inventory/${characterId}/identify`, {
        inventory_item_id: inventoryItemId,
      });
      // Re-fetch inventory after identification
      await thunkAPI.dispatch(fetchInventory(characterId));
      return response.data;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось опознать предмет');
    }
  },
);

export const fetchActiveBuffs = createAsyncThunk<
  ActiveBuff[],
  number,
  { rejectValue: string }
>(
  'profile/fetchActiveBuffs',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/inventory/${characterId}/active-buffs`);
      return response.data.buffs;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить активные баффы');
    }
  },
);

export const useBuffItem = createAsyncThunk<
  UseBuffItemResult,
  { characterId: number; inventoryItemId: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/useBuffItem',
  async ({ characterId, inventoryItemId }, thunkAPI) => {
    try {
      const response = await axios.post(`/inventory/${characterId}/use-buff-item`, {
        inventory_item_id: inventoryItemId,
      });
      // Re-fetch inventory and active buffs on success
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchActiveBuffs(characterId)),
      ]);
      return response.data;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось использовать предмет');
    }
  },
);

export const fetchRestStatus = createAsyncThunk<
  RestStatus,
  number,
  { rejectValue: string }
>(
  'profile/fetchRestStatus',
  async (characterId, thunkAPI) => {
    try {
      const response = await axios.get(`/attributes/${characterId}/rest-status`);
      return response.data;
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить состояние восстановления');
    }
  },
);

export const eatFood = createAsyncThunk<
  EatFoodResult,
  { characterId: number; inventoryItemId: number },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/eatFood',
  async ({ characterId, inventoryItemId }, thunkAPI) => {
    let result: EatFoodResult;
    try {
      const response = await axios.post(`/inventory/${characterId}/eat-food`, {
        inventory_item_id: inventoryItemId,
      });
      result = response.data;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && typeof error.response?.data?.detail === 'string') {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось съесть предмет');
    }
    // Refresh everything eating can change; each thunk reports its own errors
    await Promise.all([
      thunkAPI.dispatch(fetchInventory(characterId)),
      thunkAPI.dispatch(fetchFastSlots(characterId)),
      thunkAPI.dispatch(fetchAttributes(characterId)),
      thunkAPI.dispatch(fetchRestStatus(characterId)),
    ]);
    return result;
  },
);

export const fetchItemDetail = createAsyncThunk<
  ItemDetailResponse,
  { characterId: number; inventoryItemId: number; source: string },
  { rejectValue: string }
>(
  'profile/fetchItemDetail',
  async ({ characterId, inventoryItemId, source }, thunkAPI) => {
    try {
      const response = await axios.get(
        `/inventory/${characterId}/item-detail/${inventoryItemId}`,
        { params: { source } },
      );
      return response.data;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось загрузить информацию о предмете');
    }
  },
);

export const repairItem = createAsyncThunk<
  RepairItemResult,
  { characterId: number; payload: RepairItemRequest },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/repairItem',
  async ({ characterId, payload }, thunkAPI) => {
    try {
      const response = await axios.post(
        `/inventory/${characterId}/repair-item`,
        {
          inventory_item_id: payload.item_row_id,
          repair_kit_item_id: payload.repair_kit_item_id,
          source: payload.source ?? 'inventory',
        },
      );
      // Re-fetch inventory and equipment after repair
      await Promise.all([
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchEquipment(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
      ]);
      return response.data;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось починить предмет');
    }
  },
);

// --- Composite Thunk ---

export const loadProfileData = createAsyncThunk<
  void,
  number,
  { dispatch: AppDispatch; rejectValue: string }
>(
  'profile/loadProfileData',
  async (characterId, thunkAPI) => {
    try {
      await Promise.all([
        thunkAPI.dispatch(fetchProfile(characterId)),
        thunkAPI.dispatch(fetchRaceInfo(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
        thunkAPI.dispatch(fetchInventory(characterId)),
        thunkAPI.dispatch(fetchEquipment(characterId)),
        thunkAPI.dispatch(fetchFastSlots(characterId)),
        thunkAPI.dispatch(fetchRaceNames()),
        thunkAPI.dispatch(fetchActiveBuffs(characterId)),
        thunkAPI.dispatch(fetchEquipmentRules(characterId)),
        thunkAPI.dispatch(fetchRestStatus(characterId)),
      ]);
    } catch {
      return thunkAPI.rejectWithValue('Не удалось загрузить данные профиля');
    }
  },
);

export const uploadCharacterAvatar = createAsyncThunk<
  string,
  { characterId: number; userId: number; file: File | null; crop: CropArea },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/uploadCharacterAvatar',
  // A new picture with its frame, or (no file) a new frame for the current one.
  async ({ characterId, userId, file, crop }, thunkAPI) => {
    try {
      let avatarUrl: string;
      if (file) {
        const formData = new FormData();
        formData.append('character_id', String(characterId));
        formData.append('user_id', String(userId));
        formData.append('file', file);
        appendCrop(formData, crop);
        const response = await axios.post('/photo/change_character_avatar_photo', formData);
        avatarUrl = response.data.avatar_url;
      } else {
        avatarUrl = await recropCharacterAvatar(characterId, crop);
      }

      // Refresh header avatar via userSlice
      thunkAPI.dispatch(getMe());

      return avatarUrl;
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось загрузить аватарку');
    }
  },
);

export const upgradeStats = createAsyncThunk<
  void,
  { characterId: number; stats: UpgradeStatsPayload },
  { rejectValue: string; dispatch: AppDispatch }
>(
  'profile/upgradeStats',
  async ({ characterId, stats }, thunkAPI) => {
    try {
      await axios.post(`/attributes/${characterId}/upgrade`, stats);
      await Promise.all([
        thunkAPI.dispatch(fetchProfile(characterId)),
        thunkAPI.dispatch(fetchAttributes(characterId)),
      ]);
    } catch (error: unknown) {
      if (axios.isAxiosError(error) && error.response?.data?.detail) {
        return thunkAPI.rejectWithValue(error.response.data.detail);
      }
      return thunkAPI.rejectWithValue('Не удалось распределить очки характеристик');
    }
  },
);

// --- Slice ---

const profileSlice = createSlice({
  name: 'profile',
  initialState,
  reducers: {
    setSelectedCategory(state, action: PayloadAction<string>) {
      state.selectedCategory = action.payload;
    },
    openContextMenu(state, action: PayloadAction<{ x: number; y: number; item: InventoryItem; slotType?: string }>) {
      state.contextMenu = {
        isOpen: true,
        x: action.payload.x,
        y: action.payload.y,
        item: action.payload.item,
        slotType: action.payload.slotType,
      };
    },
    closeContextMenu(state) {
      state.contextMenu = {
        isOpen: false,
        x: 0,
        y: 0,
        item: null,
        slotType: undefined,
      };
    },
    openItemDetailModal(state, action: PayloadAction<{ inventoryItem: InventoryItem; slotType?: string }>) {
      state.itemDetailModal = {
        isOpen: true,
        inventoryItem: action.payload.inventoryItem,
        detail: null,
        loading: true,
        slotType: action.payload.slotType,
      };
    },
    closeItemDetailModal(state) {
      state.itemDetailModal = {
        isOpen: false,
        inventoryItem: null,
        detail: null,
        loading: false,
      };
    },
    clearItemDetail(state) {
      state.itemDetail = null;
      state.itemDetailLoading = false;
    },
  },
  extraReducers: (builder) => {
    builder
      // loadProfileData
      .addCase(loadProfileData.pending, (state) => {
        state.loading = true;
        state.error = null;
      })
      .addCase(loadProfileData.fulfilled, (state) => {
        state.loading = false;
      })
      .addCase(loadProfileData.rejected, (state, action) => {
        state.loading = false;
        state.error = action.payload ?? 'Не удалось загрузить данные профиля';
      })
      // fetchProfile
      .addCase(fetchProfile.fulfilled, (state, action) => {
        state.character = action.payload;
      })
      .addCase(fetchProfile.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить профиль персонажа';
      })
      // fetchRaceInfo
      .addCase(fetchRaceInfo.fulfilled, (state, action) => {
        state.raceInfo = action.payload;
      })
      .addCase(fetchRaceInfo.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить информацию о расе';
      })
      // fetchAttributes
      .addCase(fetchAttributes.fulfilled, (state, action) => {
        state.attributes = action.payload;
      })
      .addCase(fetchAttributes.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить характеристики';
      })
      // fetchInventory
      .addCase(fetchInventory.fulfilled, (state, action) => {
        state.inventory = action.payload;
      })
      .addCase(fetchInventory.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить инвентарь';
      })
      // fetchEquipment
      .addCase(fetchEquipment.fulfilled, (state, action) => {
        state.equipment = action.payload;
      })
      .addCase(fetchEquipment.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить экипировку';
      })
      // fetchFastSlots
      .addCase(fetchFastSlots.fulfilled, (state, action) => {
        state.fastSlots = action.payload;
      })
      .addCase(fetchFastSlots.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить быстрые слоты';
      })
      // equipItem
      .addCase(equipItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось экипировать предмет';
      })
      // unequipItem
      .addCase(unequipItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось снять предмет';
      })
      // useItem
      .addCase(useItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось использовать предмет';
      })
      // dropItem
      .addCase(dropItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось удалить предмет';
      })
      // learnRecipeFromItem
      .addCase(learnRecipeFromItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось изучить рецепт';
      })
      // identifyItem
      .addCase(identifyItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось опознать предмет';
      })
      // fetchEquipmentRules
      .addCase(fetchEquipmentRules.pending, (state) => {
        state.equipmentRulesLoading = true;
        state.equipmentRulesError = null;
      })
      .addCase(fetchEquipmentRules.fulfilled, (state, action) => {
        state.equipmentRulesLoading = false;
        state.equipmentRules = action.payload;
      })
      .addCase(fetchEquipmentRules.rejected, (state, action) => {
        state.equipmentRulesLoading = false;
        state.equipmentRules = null;
        state.equipmentRulesError = action.payload ?? 'Не удалось загрузить ограничения экипировки';
        state.error = state.equipmentRulesError;
      })
      // fetchActiveBuffs
      .addCase(fetchActiveBuffs.fulfilled, (state, action) => {
        state.activeBuffs = action.payload;
      })
      .addCase(fetchActiveBuffs.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось загрузить активные баффы';
      })
      // useBuffItem
      .addCase(useBuffItem.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось использовать предмет';
      })
      // fetchRestStatus
      .addCase(fetchRestStatus.fulfilled, (state, action) => {
        state.restStatus = action.payload;
        state.restStatusError = null;
      })
      .addCase(fetchRestStatus.rejected, (state, action) => {
        state.restStatusError = action.payload ?? 'Не удалось загрузить состояние восстановления';
      })
      // eatFood
      .addCase(eatFood.fulfilled, (state, action) => {
        if (state.restStatus && action.payload.satiety) {
          if (action.payload.satiety.kind === 'drink') {
            state.restStatus.drink = action.payload.satiety;
          } else {
            state.restStatus.satiety = action.payload.satiety;
          }
        }
      })
      // fetchItemDetail
      .addCase(fetchItemDetail.pending, (state) => {
        state.itemDetailModal.loading = true;
        state.itemDetailLoading = true;
      })
      .addCase(fetchItemDetail.fulfilled, (state, action) => {
        state.itemDetailModal.loading = false;
        state.itemDetailModal.detail = action.payload;
        state.itemDetail = action.payload;
        state.itemDetailLoading = false;
      })
      .addCase(fetchItemDetail.rejected, (state, action) => {
        state.itemDetailModal.loading = false;
        state.itemDetailLoading = false;
        state.error = action.payload ?? 'Не удалось загрузить информацию о предмете';
      })
      // repairItem
      .addCase(repairItem.pending, (state) => {
        state.repairLoading = true;
      })
      .addCase(repairItem.fulfilled, (state) => {
        state.repairLoading = false;
      })
      .addCase(repairItem.rejected, (state, action) => {
        state.repairLoading = false;
        state.error = action.payload ?? 'Не удалось починить предмет';
      })
      // upgradeStats
      .addCase(upgradeStats.rejected, (state, action) => {
        state.error = action.payload ?? 'Не удалось распределить очки характеристик';
      })
      // fetchRaceNames
      .addCase(fetchRaceNames.fulfilled, (state, action) => {
        state.raceNamesMap = action.payload;
      })
      // uploadCharacterAvatar
      .addCase(uploadCharacterAvatar.pending, (state) => {
        state.avatarUploading = true;
      })
      .addCase(uploadCharacterAvatar.fulfilled, (state, action) => {
        state.avatarUploading = false;
        if (state.character) {
          state.character.avatar = action.payload;
        }
      })
      .addCase(uploadCharacterAvatar.rejected, (state) => {
        state.avatarUploading = false;
      });
  },
});

export const { setSelectedCategory, openContextMenu, closeContextMenu, openItemDetailModal, closeItemDetailModal, clearItemDetail } = profileSlice.actions;

// --- Selectors ---

export const selectProfile = (state: RootState) => state.profile.character;
export const selectRaceInfo = (state: RootState) => state.profile.raceInfo;
export const selectAttributes = (state: RootState) => state.profile.attributes;
export const selectInventory = (state: RootState) => state.profile.inventory;
export const selectEquipment = (state: RootState) => state.profile.equipment;
export const selectFastSlots = (state: RootState) => state.profile.fastSlots;
export const selectSelectedCategory = (state: RootState) => state.profile.selectedCategory;
export const selectContextMenu = (state: RootState) => state.profile.contextMenu;
export const selectProfileLoading = (state: RootState) => state.profile.loading;
export const selectProfileError = (state: RootState) => state.profile.error;
export const selectActiveBuffs = (state: RootState) => state.profile.activeBuffs;
export const selectAvatarUploading = (state: RootState) => state.profile.avatarUploading;
export const selectRaceNamesMap = (state: RootState) => state.profile.raceNamesMap;
export const selectItemDetailModal = (state: RootState) => state.profile.itemDetailModal;
export const selectItemDetail = (state: RootState) => state.profile.itemDetail;
export const selectItemDetailLoading = (state: RootState) => state.profile.itemDetailLoading;
export const selectRepairLoading = (state: RootState) => state.profile.repairLoading;
export const selectEquipmentRules = (state: RootState) => state.profile.equipmentRules;
export const selectRestStatus = (state: RootState) => state.profile.restStatus;
export const selectRestStatusError = (state: RootState) => state.profile.restStatusError;

export const selectFilteredInventory = createSelector(
  [selectInventory, selectSelectedCategory],
  (inventory, selectedCategory): InventoryItem[] => {
    if (selectedCategory === 'all') {
      return inventory;
    }
    return inventory.filter((item) => item.item.item_type === selectedCategory);
  },
);

export const selectEquipmentSlots = createSelector(
  [selectEquipment],
  (equipment): EquipmentSlotData[] => {
    return equipment.filter(
      (slot) => !slot.slot_type.startsWith('fast_slot_'),
    );
  },
);

export default profileSlice.reducer;
