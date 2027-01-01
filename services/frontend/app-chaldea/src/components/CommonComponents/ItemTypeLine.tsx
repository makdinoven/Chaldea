import { Fragment } from 'react';
import {
  ARMOR_SUBCLASS_LABELS,
  ARMOR_SUBCLASS_TYPES,
  ITEM_TYPE_LABELS,
  RARITY_LABELS,
  RARITY_TEXT_COLORS,
  WEAPON_KIND_CATEGORY,
  WEAPON_SUBCLASS_GROUPS,
  WEAPON_SUBCLASS_LABELS,
  itemHasRarity,
  weaponDamageTypeLabel,
} from '../../constants/items';
import { FURNITURE_GROUP_LABEL } from '../../api/houses';
import { isFurnitureGroup } from '../../utils/furniture';

interface ItemTypeLineProps {
  item: {
    item_type: string;
    item_rarity: string;
    item_level: number;
    weapon_subclass?: string | null;
    armor_subclass?: string | null;
    /** FEAT-273: a weapon's damage type, shown as «Тип урона: …» under the line */
    primary_damage_type?: string | null;
    is_food?: boolean;
    is_drink?: boolean;
    is_backpack?: boolean;
    is_mask?: boolean;
    furniture_room_type?: string | null;
    /** FEAT-278: a misc item opened for one of its variants */
    is_choice_chest?: boolean;
  };
}

interface Segment {
  text: string;
  className: string;
}

/** "Одноручное оружие ◆ Меч ◆ Обычный ◆ Ур. 1" under an item's name, «Тип урона: Режущий» under a weapon's */
const ItemTypeLine = ({ item }: ItemTypeLineProps) => {
  const segments: Segment[] = [];
  const kind = item.weapon_subclass;

  if (item.item_type === 'weapon' && kind && WEAPON_SUBCLASS_LABELS[kind]) {
    const category = WEAPON_SUBCLASS_GROUPS.find((g) => g.key === WEAPON_KIND_CATEGORY[kind]);
    if (category) segments.push({ text: category.label, className: 'text-white/55' });
    segments.push({ text: WEAPON_SUBCLASS_LABELS[kind], className: 'text-white' });
  } else {
    const typeLabel =
      item.item_type === 'consumable' && item.is_food
        ? (item.is_drink ? 'Напиток' : 'Еда')
        : item.item_type === 'cloak' && item.is_backpack
          ? 'Походный рюкзак'
          : item.item_type === 'misc' && item.is_choice_chest
            ? 'Сундук с выбором'
            : ITEM_TYPE_LABELS[item.item_type] ?? item.item_type;
    segments.push({ text: typeLabel, className: 'text-white/80' });
    // FEAT-201: «Скрывает личность» is a property of the head gear, not a type of its own.
    if (item.item_type === 'head' && item.is_mask) {
      segments.push({ text: 'Скрывает личность', className: 'text-site-blue' });
    }
    if (item.item_type === 'furniture' && isFurnitureGroup(item.furniture_room_type)) {
      segments.push({ text: FURNITURE_GROUP_LABEL[item.furniture_room_type], className: 'text-white' });
    }
    if (ARMOR_SUBCLASS_TYPES.includes(item.item_type) && item.armor_subclass) {
      segments.push({ text: ARMOR_SUBCLASS_LABELS[item.armor_subclass] ?? item.armor_subclass, className: 'text-white' });
    }
  }

  if (itemHasRarity(item.item_type)) {
    segments.push({
      text: RARITY_LABELS[item.item_rarity] ?? item.item_rarity,
      className: `font-medium ${RARITY_TEXT_COLORS[item.item_rarity] ?? 'text-white'}`,
    });
  }
  segments.push({ text: `Ур. ${item.item_level}`, className: 'text-gold' });
  const damageType = weaponDamageTypeLabel(item);

  return (
    <div className="flex flex-col items-center gap-1">
      <div className="flex flex-wrap items-center justify-center gap-x-2.5 gap-y-1 text-[11px] sm:text-xs uppercase tracking-[0.08em]">
        {segments.map((segment, index) => (
          <Fragment key={`${segment.text}-${index}`}>
            {index > 0 && (
              <span aria-hidden className="w-1 h-1 rotate-45 bg-gold/50 shrink-0" />
            )}
            <span className={`whitespace-nowrap ${segment.className}`}>{segment.text}</span>
          </Fragment>
        ))}
      </div>
      {damageType && (
        <p className="text-xs sm:text-sm text-white/60 text-center">
          Тип урона: <span className="text-white">{damageType}</span>
        </p>
      )}
    </div>
  );
};

export default ItemTypeLine;
