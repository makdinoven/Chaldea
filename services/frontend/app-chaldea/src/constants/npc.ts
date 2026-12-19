export const NPC_ROLES = [
  { value: 'merchant', label: 'Торговец' },
  { value: 'guard', label: 'Стражник' },
  { value: 'hero', label: 'Народный герой' },
  { value: 'king', label: 'Король' },
  { value: 'ruler', label: 'Правитель' },
  { value: 'sage', label: 'Мудрец' },
  { value: 'blacksmith', label: 'Кузнец' },
  { value: 'alchemist', label: 'Алхимик' },
  { value: 'mercenary', label: 'Наёмник' },
  { value: 'priest', label: 'Жрец' },
  { value: 'bandit', label: 'Преступник' },
  { value: 'wanderer', label: 'Странник' },
  { value: 'healer', label: 'Целитель' },
  { value: 'bard', label: 'Бард' },
  { value: 'hunter', label: 'Охотник' },
  { value: 'auctioneer', label: 'Аукционист' },
  { value: 'teleport_master', label: 'Мастер Телепорта' },
  { value: 'banker', label: 'Банкир' },
  { value: 'minter', label: 'Монетчик' },
  { value: 'guild', label: 'Гильдия торговцев' },
  { value: 'quartermaster', label: 'Интендант' },
  { value: 'fence', label: 'Скупщик' },
  { value: 'caravaneer', label: 'Караванщик' },
  { value: 'captain', label: 'Капитан' },
  { value: 'customs', label: 'Таможенник' },
  { value: 'port_owner', label: 'Владелец порта' },
  { value: 'innkeeper', label: 'Трактирщик' },
] as const;

export const NPC_ROLE_LABELS: Record<string, string> = Object.fromEntries(
  NPC_ROLES.map((r) => [r.value, r.label])
);

export const NPC_ROLE_ICONS: Record<string, string> = {
  merchant: '🪙',
  guard: '🛡️',
  hero: '⚔️',
  king: '👑',
  ruler: '🏛️',
  sage: '📖',
  blacksmith: '🔨',
  alchemist: '⚗️',
  mercenary: '🗡️',
  priest: '✝️',
  bandit: '🏴',
  wanderer: '🧭',
  healer: '💚',
  bard: '🎵',
  hunter: '🏹',
  auctioneer: '⚖️',
  teleport_master: '🌀',
  banker: '🏦',
  minter: '⚒️',
  guild: '📜',
  quartermaster: '🎖️',
  fence: '🎭',
  caravaneer: '🐫',
  captain: '⚓',
  customs: '🛃',
  port_owner: '⛵',
  innkeeper: '🍺',
};

/** FEAT-246: «Отношение к романам» — goes into the AI reply context (tone only). '' = not set. */
export const NPC_ROMANCE_OPTIONS = [
  { value: '', label: 'Не указано' },
  { value: 'open', label: 'Открыт' },
  { value: 'shy', label: 'Застенчив' },
  { value: 'closed', label: 'Закрыт' },
  { value: 'taken', label: 'В браке / занят' },
] as const;

export const NPC_SEXES = [
  { value: 'male', label: 'Мужской' },
  { value: 'female', label: 'Женский' },
  { value: 'genderless', label: 'Бесполый' },
] as const;

export const NPC_CLASSES = [
  { value: 1, label: 'Воин' },
  { value: 2, label: 'Плут' },
  { value: 3, label: 'Маг' },
] as const;

export const NPC_RACES = [
  { value: 1, label: 'Человек' },
  { value: 2, label: 'Эльф' },
  { value: 3, label: 'Дварф' },
  { value: 4, label: 'Орк' },
  { value: 5, label: 'Полуэльф' },
  { value: 6, label: 'Тифлинг' },
  { value: 7, label: 'Гном' },
  { value: 8, label: 'Полурослик' },
] as const;
