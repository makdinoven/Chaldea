import { STAT_LABELS, PERCENTAGE_STATS } from '../ProfilePage/constants';
import { describeItemBattleLines, describeXpBuffLines } from '../../utils/itemEffects';
import type { ItemBattleConfig } from '../../utils/itemEffects';
import { furnitureItemSummary } from '../../utils/furniture';
import type { FurnitureItemFields } from '../../utils/furniture';
import { seedItemSummary } from '../../utils/seeds';
import type { SeedItemFields } from '../../utils/seeds';
import { houseItemSummary } from '../../utils/houseItems';
import type { HouseItemFields } from '../../utils/houseItems';
import { isRecoveryField, recoveryText } from '../../utils/foodRecovery';

/** Modifier field keys that are numeric on an item template */
export const MODIFIER_FIELDS = [
  // Main stats
  'strength_modifier',
  'agility_modifier',
  'intelligence_modifier',
  'endurance_modifier',
  'health_modifier',
  'energy_modifier',
  'mana_modifier',
  'stamina_modifier',
  'charisma_modifier',
  'luck_modifier',
  'stealth_modifier',
  'damage_modifier',
  'dodge_modifier',
  // FEAT-277: «Урон по игрокам», % (only against player characters)
  'pvp_damage_bonus',
  // Combat
  'critical_hit_chance_modifier',
  'critical_damage_modifier',
  // Resistances
  'res_physical_modifier',
  'res_catting_modifier',
  'res_crushing_modifier',
  'res_piercing_modifier',
  'res_magic_modifier',
  'res_fire_modifier',
  'res_ice_modifier',
  'res_watering_modifier',
  'res_electricity_modifier',
  'res_wind_modifier',
  'res_sainting_modifier',
  'res_damning_modifier',
  'res_effects_modifier',
  // Vulnerabilities
  'vul_physical_modifier',
  'vul_catting_modifier',
  'vul_crushing_modifier',
  'vul_piercing_modifier',
  'vul_magic_modifier',
  'vul_fire_modifier',
  'vul_ice_modifier',
  'vul_watering_modifier',
  'vul_electricity_modifier',
  'vul_wind_modifier',
  'vul_sainting_modifier',
  'vul_damning_modifier',
  'vul_effects_modifier',
  // Recovery
  'health_recovery',
  'energy_recovery',
  'mana_recovery',
  'stamina_recovery',
] as const;

type ModifierField = (typeof MODIFIER_FIELDS)[number];

const RECOVERY_FIELDS = new Set<string>([
  'health_recovery',
  'energy_recovery',
  'mana_recovery',
  'stamina_recovery',
]);

/** Stat label key of a modifier field: `strength_modifier` → `strength`, `health_recovery` → `health` */
const statKeyOf = (field: string): string => field.replace(/_(modifier|recovery)$/, '');

/** The template part of an item the stat list reads (inventory item, shop preview). */
export type ItemStatsSource = ItemBattleConfig &
  FurnitureItemFields &
  SeedItemFields &
  HouseItemFields &
  Partial<Record<ModifierField, number | null>> & {
    /** FEAT-277: «Тираж» — null/absent = unlimited */
    max_copies?: number | null;
    /** FEAT-277: copies in the world (cached by inventory-service) */
    copies_alive?: number | null;
  };

/** FEAT-277: «Тираж: X из N» of a limited item, null for an unlimited one. */
export const copiesLine = (item: Pick<ItemStatsSource, 'max_copies' | 'copies_alive'>): string | null => {
  const max = item.max_copies;
  if (max === null || max === undefined) return null;
  return `Тираж: ${Math.max(0, item.copies_alive ?? 0)} из ${max}`;
};

/** A filled socket: its stat keys may come with or without the `_modifier` suffix */
export interface ItemStatsSocket {
  item_id?: number | null;
  modifiers?: Record<string, number> | null;
}

interface ItemStatsViewProps {
  item: ItemStatsSource;
  /** Sharpening points per field (a character's copy only) */
  enhancementBonuses?: Record<string, number> | null;
  /** Sharpening level shown in the «Характеристики» header */
  enhancementSpent?: number;
  /** Gems / runes in the copy's sockets */
  socketedItems?: (ItemStatsSocket | null)[] | null;
  /** An unidentified copy: battle and XP lines hidden, stats «???» */
  unidentified?: boolean;
}

interface ModifierRow {
  field: string;
  label: string;
  baseValue: number;
  enhBonus: number;
  gemBonus: number;
  totalValue: number;
  isPercentage: boolean;
}

/** Per-point sharpening increment: crit chance +0.5%, crit damage +1%, resistances +0.1%, main stats +1 */
const enhancementIncrement = (field: string): number => {
  if (field === 'critical_hit_chance_modifier') return 0.5;
  if (field === 'critical_damage_modifier') return 1.0;
  if (field.startsWith('res_')) return 0.1;
  return 1;
};

const buildModifierRows = (
  item: ItemStatsSource,
  enhancementBonuses: Record<string, number> | null | undefined,
  socketedItems: (ItemStatsSocket | null)[] | null | undefined,
): ModifierRow[] => {
  const baseModMap: Record<string, number> = {};
  for (const field of MODIFIER_FIELDS) {
    const val = item[field];
    if (val && val !== 0) baseModMap[field] = val;
  }

  const enhBonusMap: Record<string, number> = {};
  for (const [field, count] of Object.entries(enhancementBonuses ?? {})) {
    if (!count || count === 0) continue;
    enhBonusMap[field] = Math.round(count * enhancementIncrement(field) * 100) / 100;
  }

  const gemBonusMap: Record<string, number> = {};
  for (const slot of socketedItems ?? []) {
    if (!slot?.item_id || !slot.modifiers) continue;
    for (const [key, val] of Object.entries(slot.modifiers)) {
      if (val && val !== 0) {
        // Convert stat key (e.g. "strength") to field (e.g. "strength_modifier")
        const field = key.endsWith('_modifier') ? key : `${key}_modifier`;
        gemBonusMap[field] = (gemBonusMap[field] ?? 0) + val;
      }
    }
  }

  const allFields = new Set([...Object.keys(baseModMap), ...Object.keys(enhBonusMap), ...Object.keys(gemBonusMap)]);
  const rows: ModifierRow[] = [];
  for (const field of MODIFIER_FIELDS) {
    if (!allFields.has(field)) continue;
    const baseVal = baseModMap[field] ?? 0;
    const enhVal = enhBonusMap[field] ?? 0;
    const gemVal = gemBonusMap[field] ?? 0;
    const total = Math.round((baseVal + enhVal + gemVal) * 100) / 100;
    if (total === 0 && baseVal === 0) continue;
    const statKey = statKeyOf(field);
    const label = STAT_LABELS[statKey] ?? statKey;
    const isRecovery = RECOVERY_FIELDS.has(field);
    rows.push({
      field,
      label: isRecovery ? `${label} (восст.)` : label,
      baseValue: baseVal,
      enhBonus: enhVal,
      gemBonus: gemVal,
      totalValue: total,
      isPercentage: PERCENTAGE_STATS.has(statKey),
    });
  }
  return rows;
};

/**
 * What an item does: furniture / seed / house summaries, battle lines, XP acceleration
 * and the stat list. Shared by the inventory item card and the shop preview; the copy
 * extras (sharpening, sockets, unidentified) are optional.
 */
const ItemStatsView = ({
  item,
  enhancementBonuses,
  enhancementSpent = 0,
  socketedItems,
  unidentified = false,
}: ItemStatsViewProps) => {
  // Battle effects (FEAT-168). Empty for every item without a configuration.
  const battleLines = unidentified ? [] : describeItemBattleLines(item);
  // XP books (§3.9-bis): several sources per item, legacy single buff included.
  const xpLines = unidentified ? [] : describeXpBuffLines(item);
  const modifiers = buildModifierRows(item, enhancementBonuses, socketedItems);
  const furniture = furnitureItemSummary(item);
  const seed = seedItemSummary(item);
  const house = houseItemSummary(item);
  const copies = copiesLine(item);

  return (
    <>
      {/* FEAT-277: a limited item — how many copies exist out of the limit */}
      {copies && (
        <p className="mb-4 text-xs sm:text-sm text-white/60" title="Сколько копий предмета существует в мире">
          {copies}
        </p>
      )}

      {/* Furniture (FEAT-180): its room and bonus */}
      {furniture && <p className="mb-4 text-gold-light text-sm">{furniture}</p>}

      {/* Seeds (FEAT-180 stage 6a): where and how long they grow */}
      {seed && <p className="mb-4 text-gold-light text-sm">{seed}</p>}

      {/* Elite trophy / home teleport scroll (FEAT-180 stage 6b) */}
      {house && <p className="mb-4 text-gold-light text-sm">{house}</p>}

      {/* Battle effects (FEAT-168) */}
      {battleLines.length > 0 && (
        <div className="mb-4">
          <h3 className="gold-text text-base font-medium uppercase mb-2">В бою</h3>
          <ul className="flex flex-col gap-1">
            {battleLines.map((line, i) => (
              <li key={i} className="text-site-blue text-xs sm:text-sm leading-relaxed break-words">
                {line}
              </li>
            ))}
          </ul>
          <p className="text-white/40 text-xs mt-2">
            Действует только в бою. Применяется из быстрого слота и не тратит ход.
          </p>
        </div>
      )}

      {/* XP acceleration (FEAT-168 §3.9-bis) */}
      {xpLines.length > 0 && (
        <div className="mb-4">
          <h3 className="gold-text text-base font-medium uppercase mb-2">Ускорение опыта</h3>
          <ul className="flex flex-col gap-1">
            {xpLines.map((line, i) => (
              <li key={i} className="text-gold text-xs sm:text-sm leading-relaxed break-words">
                {line}
              </li>
            ))}
          </ul>
        </div>
      )}

      {/* Modifiers / Stats */}
      {modifiers.length > 0 && (
        <div className="mb-4">
          <h3 className="gold-text text-base font-medium uppercase mb-2">
            Характеристики
            {enhancementSpent > 0 && (
              <span className="text-gold/60 text-xs ml-2 normal-case">(заточка {enhancementSpent}/15)</span>
            )}
          </h3>
          {unidentified ? (
            <p className="text-white/50 text-sm">???</p>
          ) : (
            <div className="flex flex-col gap-0.5">
              {modifiers.map((mod) => {
                // FEAT-274: harmful food / drink — a minus to a resource right away, not a restore
                if (mod.totalValue < 0 && isRecoveryField(mod.field)) {
                  return (
                    <div key={mod.field} className="py-0.5 text-xs sm:text-sm font-medium text-site-red break-words">
                      {recoveryText(mod.field, mod.totalValue)}
                    </div>
                  );
                }
                const hasBonuses = mod.enhBonus !== 0 || mod.gemBonus !== 0;
                const isNewStat = mod.baseValue === 0 && hasBonuses;
                const suffix = mod.isPercentage ? '%' : '';
                return (
                  <div key={mod.field} className="flex justify-between items-center py-0.5 gap-3">
                    <span className={`text-xs sm:text-sm truncate ${isNewStat ? 'text-purple-300' : 'text-white/70'}`}>
                      {mod.label}
                      {isNewStat && <span className="text-purple-400/60 text-[10px] ml-1">NEW</span>}
                    </span>
                    <span className="flex items-center gap-1 shrink-0 text-right">
                      <span className={`text-sm font-medium ${mod.totalValue > 0 ? 'text-stat-energy' : 'text-site-red'}`}>
                        {mod.totalValue > 0 ? '+' : ''}
                        {mod.totalValue}
                        {suffix}
                      </span>
                      {hasBonuses && (
                        <span className="text-[9px] text-white/25 whitespace-nowrap">
                          ({mod.baseValue}
                          {suffix}
                          {mod.enhBonus !== 0 && (
                            <span className="text-gold/70">
                              +{mod.enhBonus}
                              {suffix}
                            </span>
                          )}
                          {mod.gemBonus !== 0 && (
                            <span className="text-site-blue/70">
                              +{mod.gemBonus}
                              {suffix}
                            </span>
                          )}
                          )
                        </span>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}
    </>
  );
};

export default ItemStatsView;
