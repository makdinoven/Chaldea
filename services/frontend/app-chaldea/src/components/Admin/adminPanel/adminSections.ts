import { hasAnyPermission, hasModuleAccess, hasPermission } from '../../../utils/permissions';
import { WORLD_PAGE_PERMISSIONS } from '../../../api/world';
import { REGION_QUESTS_PERMISSION } from '../../../api/regionQuests';

/**
 * FEAT-232 — the admin panel's section registry: every tile of /admin, its group, search keywords,
 * visibility rule and counter. The visibility rules are carried over from the pre-FEAT-232 flat list unchanged.
 */

export type AdminGroupId =
  | 'inbox'
  | 'world'
  | 'quests'
  | 'mobs'
  | 'characters'
  | 'items'
  | 'economy'
  | 'texts'
  | 'system';

export type AdminCounterKey = 'tickets' | 'requests' | 'moderation' | 'battles' | 'regionQuests';

export interface AdminGroup {
  id: AdminGroupId;
  label: string;
  icon: string;
}

export interface AdminSection {
  /** Stable id: the key of favorites / recents in localStorage — never rename */
  id: string;
  label: string;
  route: string;
  description: string;
  group: AdminGroupId;
  icon: string;
  /** Synonyms and related words for the search (lowercase; «ё» is normalised anyway) */
  keywords: string[];
  /** Module whose any permission shows the tile (the default rule) */
  module: string;
  /** A single permission the route needs (stricter than any permission of the module) */
  permission?: string;
  /** FEAT-227: any of these permissions, and the role must be admin / moderator (the route's own check) */
  anyPermissions?: string[];
  staffOnly?: boolean;
  counter?: AdminCounterKey;
}

export const ADMIN_GROUPS: AdminGroup[] = [
  { id: 'inbox', label: 'Входящие', icon: '🛎' },
  { id: 'world', label: 'Мир', icon: '🌍' },
  { id: 'quests', label: 'Квесты и НПС', icon: '📜' },
  { id: 'mobs', label: 'Мобы и бои', icon: '⚔️' },
  { id: 'characters', label: 'Персонажи и прокачка', icon: '🧙' },
  { id: 'items', label: 'Предметы и ремёсла', icon: '🎒' },
  { id: 'economy', label: 'Экономика и общество', icon: '💰' },
  { id: 'texts', label: 'Тексты', icon: '📚' },
  { id: 'system', label: 'Система', icon: '⚙️' },
];

/** In group order, and inside a group in the owner's order. */
export const ADMIN_SECTIONS: AdminSection[] = [
  // 🛎 Входящие
  {
    id: 'tickets', label: 'Тикеты', route: '/admin/tickets', group: 'inbox', icon: '🎫', module: 'tickets',
    description: 'Управление тикетами поддержки', counter: 'tickets',
    keywords: ['тикет', 'поддержка', 'саппорт', 'support', 'обращение', 'вопрос', 'помощь', 'входящие'],
  },
  {
    id: 'requests', label: 'Заявки', route: '/requestsPage', group: 'inbox', icon: '📝', module: 'characters',
    description: 'Модерация заявок на создание персонажей', counter: 'requests',
    keywords: ['заявка', 'анкета', 'создание персонажа', 'новый персонаж', 'присвоение', 'claim', 'одобрить',
      'отклонить', 'входящие'],
  },
  {
    id: 'moderation', label: 'Модерация постов', route: '/admin/moderation', group: 'inbox', icon: '🛡', module: 'moderation',
    description: 'Жалобы и запросы на удаление постов локаций', counter: 'moderation',
    keywords: ['модерация', 'пост', 'жалоба', 'репорт', 'report', 'удаление поста', 'намерение', 'гейт', 'отыгрыш',
      'входящие'],
  },
  // 🌍 Мир
  {
    id: 'locations', label: 'Локации', route: '/admin/locations', group: 'world', icon: '🗺', module: 'locations',
    description: 'Редактирование мира, регионов и локаций',
    keywords: ['локация', 'регион', 'страна', 'район', 'область', 'карта', 'переход', 'путь', 'дорога', 'соседи'],
  },
  {
    id: 'world', label: 'Мир', route: '/admin/world', group: 'world', icon: '🌐', module: 'quests',
    anyPermissions: WORLD_PAGE_PERMISSIONS, staffOnly: true,
    description: 'Мировые события, уникальные мобы и летопись: кто, когда и какой концовкой; сброс для тестов и ивентов',
    keywords: ['мировые события', 'событие', 'ивент', 'квест', 'сюжет', 'уникальный моб', 'босс', 'летопись',
      'концовка', 'сброс'],
  },
  {
    id: 'region-quests', label: 'Квесты краёв', route: '/admin/region-quests', group: 'world', icon: '🧭', module: 'quests',
    permission: REGION_QUESTS_PERMISSION, counter: 'regionQuests',
    description: 'Все задания края одной таблицей: кто держит, кто закрыл, чем кончилось; «Требует внимания» — что сломано или ждёт продолжения',
    keywords: ['квест', 'задание', 'край', 'требует внимания', 'доска заданий', 'курьер', 'ежедневные',
      'еженедельные', 'мониторинг'],
  },
  {
    id: 'game-time', label: 'Игровое время', route: '/admin/game-time', group: 'world', icon: '⏳', module: 'gametime',
    description: 'Настройка внутриигрового календаря',
    keywords: ['время', 'календарь', 'дата', 'год', 'сезон', 'праздник', 'эпоха'],
  },
  {
    id: 'dungeons', label: 'Подземелья', route: '/admin/dungeons', group: 'world', icon: '🕳', module: 'dungeons',
    description: 'Управление подземельями: создание, комнаты, коридоры',
    keywords: ['данж', 'dungeon', 'подземелье', 'рейд', 'комната', 'коридор', 'забег', 'сессия', 'мини-игра'],
  },
  {
    id: 'houses', label: 'Дома и участки', route: '/admin/houses', group: 'world', icon: '🏠', module: 'locations',
    description: 'Участки под дома игроков: цена, комнаты, точка на карте',
    keywords: ['дом', 'участок', 'жильё', 'недвижимость', 'поместье', 'покупка дома'],
  },
  {
    id: 'ships', label: 'Корабли', route: '/admin/ships', group: 'world', icon: '⛵', module: 'locations',
    description: 'Корабли-локации, капитаны, маршруты между портами и настройки моря',
    keywords: ['корабль', 'судно', 'море', 'морской путь', 'капитан', 'порт', 'плавание', 'шторм', 'пират'],
  },
  {
    id: 'floating-structures', label: 'Плавающие структуры', route: '/admin/floating-structures', group: 'world',
    icon: '🏝', module: 'locations',
    description: 'Управление плавающими структурами и телепортами',
    keywords: ['плавающий', 'остров', 'телепорт', 'портал', 'летающий', 'структура'],
  },
  // 📜 Квесты и НПС
  {
    id: 'npcs', label: 'НПС', route: '/admin/npcs', group: 'quests', icon: '🧑‍🌾', module: 'npcs',
    description: 'Управление НПС: создание, редактирование, размещение на локациях',
    keywords: ['нпс', 'npc', 'непись', 'житель', 'торговец', 'стражник', 'диалог', 'квест', 'задание', 'размещение'],
  },
  {
    id: 'npc-ai', label: 'ИИ-жители', route: '/admin/npc-ai', group: 'quests', icon: '🤖', module: 'npcs',
    permission: 'npcs:read',
    description: 'Ответы жителей нейросетью: выключатель, лимит расходов, журнал ответов',
    keywords: ['ии', 'ai', 'нейросеть', 'житель', 'нпс', 'npc', 'ответ', 'лимит', 'расход', 'предохранитель', 'модель'],
  },
  {
    id: 'consultant', label: 'Консультант', route: '/admin/consultant', group: 'quests', icon: '💬', module: 'npcs',
    permission: 'npcs:read',
    description: 'ИИ-помощник игроков по Архиву и Технобуку: выключатель, лимит вопросов в день, журнал',
    keywords: ['консультант', 'ии', 'ai', 'нейросеть', 'помощник', 'вопрос', 'лимит', 'архив', 'технобук', 'расход'],
  },
  {
    id: 'npc-knowledge', label: 'Знания жителей', route: '/admin/npc-knowledge', group: 'quests', icon: '🧠',
    module: 'npc_knowledge', permission: 'npc_knowledge:read',
    description: 'Что ИИ-жители знают о мире, стране, крае, ремесле и организациях: памятки и справочник',
    keywords: ['знания', 'памятка', 'ии', 'ai', 'житель', 'нпс', 'npc', 'ремесло', 'организация', 'орден', 'лор', 'справочник'],
  },
  {
    id: 'personal-quests', label: 'Персональные задания', route: '/admin/personal-quests', group: 'quests', icon: '✉️',
    module: 'quests', permission: 'quests:assign',
    description: 'Сюжетные задания от ГМа: создание, выдача персонажам, журнал выдач',
    keywords: ['квест', 'задание', 'персональное', 'сюжетное', 'гм', 'мастер', 'выдать задание', 'журнал выдач'],
  },
  // ⚔️ Мобы и бои
  {
    id: 'mobs', label: 'Мобы', route: '/admin/mobs', group: 'mobs', icon: '👹', module: 'mobs',
    description: 'Управление шаблонами мобов: создание, навыки, лут, спавн',
    keywords: ['моб', 'монстр', 'враг', 'чудовище', 'бестиарий', 'лут', 'добыча', 'дроп', 'спавн', 'шаблон'],
  },
  {
    id: 'mob-packs', label: 'Стаи мобов', route: '/admin/mob-packs', group: 'mobs', icon: '🐺', module: 'mobs',
    description: 'Сборка стай из разных мобов и размещение на локациях',
    keywords: ['стая', 'пачка', 'группа мобов', 'отряд', 'засада'],
  },
  {
    id: 'active-mobs', label: 'Активные мобы', route: '/admin/active-mobs', group: 'mobs', icon: '👁', module: 'mobs',
    description: 'Мониторинг активных мобов, ручное размещение и удаление',
    keywords: ['живые мобы', 'размещение мобов', 'респавн', 'мониторинг', 'удалить моба'],
  },
  {
    id: 'battles', label: 'Бои', route: '/admin/battles', group: 'mobs', icon: '⚔️', module: 'battles', counter: 'battles',
    description: 'Мониторинг активных боёв, принудительное завершение',
    keywords: ['бой', 'битва', 'сражение', 'pvp', 'пвп', 'pve', 'пве', 'вступление в бой', 'завершить бой'],
  },
  // 🧙 Персонажи и прокачка
  {
    id: 'characters', label: 'Персонажи', route: '/admin/characters', group: 'characters', icon: '🧝', module: 'characters',
    description: 'Управление персонажами всех игроков',
    keywords: ['персонаж', 'чар', 'игрок', 'герой', 'профиль', 'инвентарь', 'выдать предмет'],
  },
  {
    id: 'races', label: 'Расы', route: '/admin/races', group: 'characters', icon: '🧬', module: 'races',
    description: 'Управление расами, подрасами и пресетами статов',
    keywords: ['раса', 'подраса', 'пресет', 'статы расы'],
  },
  {
    id: 'origins', label: 'Происхождения', route: '/admin/origins', group: 'characters', icon: '🏳', module: 'origins',
    description: 'Справочник родных стран для создания персонажа',
    keywords: ['происхождение', 'родина', 'родная страна', 'место рождения'],
  },
  {
    id: 'class-trees', label: 'Деревья классов', route: '/admin/class-trees', group: 'characters', icon: '🌳',
    module: 'skill_trees',
    description: 'Визуальный редактор деревьев навыков классов и подклассов',
    keywords: ['класс', 'подкласс', 'древо', 'дерево', 'ветка', 'узел'],
  },
  {
    id: 'skills', label: 'Навыки', route: '/home/admin/skills', group: 'characters', icon: '✨', module: 'skills',
    description: 'Редактирование деревьев навыков',
    keywords: ['навык', 'скилл', 'skill', 'умение', 'способность', 'заклинание', 'абилка'],
  },
  {
    id: 'perks', label: 'Перки', route: '/admin/perks', group: 'characters', icon: '🎖', module: 'perks',
    description: 'Управление перками персонажей',
    keywords: ['перк', 'пассивка', 'бонус', 'особенность'],
  },
  {
    id: 'titles', label: 'Титулы', route: '/admin/titles', group: 'characters', icon: '👑', module: 'titles',
    description: 'Управление титулами персонажей',
    keywords: ['титул', 'прозвище', 'звание персонажа'],
  },
  {
    id: 'levels', label: 'Уровни и опыт', route: '/admin/levels', group: 'characters', icon: '📈', module: 'characters',
    description: 'Сколько опыта нужно на каждый уровень, заполнение по формуле',
    keywords: ['уровень', 'левел', 'опыт', 'exp', 'xp', 'прокачка', 'формула'],
  },
  {
    id: 'starter-kits', label: 'Стартовые наборы', route: '/admin/starter-kits', group: 'characters', icon: '🎁',
    module: 'characters',
    description: 'Настройка стартовых предметов и навыков по классам',
    keywords: ['стартовый набор', 'старт', 'новичок', 'стартовые предметы'],
  },
  {
    id: 'equipment-rules', label: 'Экипировка классов', route: '/admin/equipment-rules', group: 'characters', icon: '🛡',
    module: 'items',
    description: 'Что может носить каждый класс и подкласс: броня, основная и доп. рука',
    keywords: ['экипировка', 'снаряжение', 'броня', 'оружие', 'слот', 'ограничения класса', 'носить'],
  },
  // 🎒 Предметы и ремёсла
  {
    id: 'items', label: 'Предметы', route: '/admin/items', group: 'items', icon: '🗡', module: 'items',
    description: 'Экипировка, украшения, расходуемое, крафт и инструменты',
    keywords: ['предмет', 'айтем', 'item', 'вещь', 'шмот', 'лут', 'оружие', 'броня', 'украшение', 'расходник',
      'зелье', 'инструмент', 'редкость'],
  },
  {
    id: 'professions', label: 'Профессии', route: '/admin/professions', group: 'items', icon: '⚒', module: 'professions',
    description: 'Управление профессиями и рангами',
    keywords: ['профессия', 'ремесло', 'ранг', 'крафт', 'кузнец', 'алхимик', 'ремесленник'],
  },
  {
    id: 'recipes', label: 'Рецепты', route: '/admin/recipes', group: 'items', icon: '📖', module: 'professions',
    description: 'Управление рецептами крафта',
    keywords: ['рецепт', 'крафт', 'ремесло', 'создание предметов', 'ингредиент'],
  },
  {
    id: 'cosmetics', label: 'Косметика', route: '/admin/cosmetics', group: 'items', icon: '🎨', module: 'cosmetics',
    description: 'Управление рамками и подложками',
    keywords: ['косметика', 'рамка', 'подложка', 'аватар', 'фон', 'оформление'],
  },
  // 💰 Экономика и общество
  {
    id: 'economy', label: 'Экономика', route: '/admin/economy', group: 'economy', icon: '💰', module: 'economy',
    description: 'Где лежат деньги мира: казны, журнал операций, эмиссия, название валюты',
    keywords: ['экономика', 'деньги', 'валюта', 'золото', 'казна', 'касса', 'скупщик', 'налог', 'эмиссия',
      'торговля', 'цены', 'караван', 'гильдия', 'журнал операций'],
  },
  {
    id: 'factions', label: 'Фракции', route: '/admin/factions', group: 'economy', icon: '🏴', module: 'factions',
    description: 'Ордена и гильдии: звания, условия вступления, враждебность, заявки, участники',
    keywords: ['фракция', 'орден', 'гильдия', 'звание', 'вступление', 'враждебность'],
  },
  {
    id: 'reputation', label: 'Репутация', route: '/admin/reputation', group: 'economy', icon: '⚖️', module: 'reputation',
    description: 'Ступени репутации регионов, влияние на торговлю, вес действий и убийства НПС',
    keywords: ['репутация', 'слава', 'тень', 'дурная слава', 'закон', 'стража', 'преступление', 'тюрьма'],
  },
  {
    id: 'battle-pass', label: 'Батл Пасс', route: '/admin/battle-pass', group: 'economy', icon: '🎟', module: 'battlepass',
    description: 'Управление сезонами, наградами и заданиями',
    keywords: ['батл пасс', 'battle pass', 'боевой пропуск', 'пропуск', 'сезон', 'награда'],
  },
  {
    id: 'activities', label: 'Карты Таро и календарь', route: '/admin/activities', group: 'economy', icon: '🃏', module: 'activities',
    description: '22 аркана карт Таро с наградами и 20 наград календаря входов на месяц',
    keywords: ['таро', 'карты таро', 'аркан', 'рулетка', 'календарь входов', 'ежедневная награда', 'вход', 'активности', 'награда дня'],
  },
  // 📚 Тексты
  {
    id: 'rules', label: 'Правила', route: '/admin/rules', group: 'texts', icon: '📜', module: 'rules',
    description: 'Управление блоками правил игры',
    keywords: ['правила', 'свод правил', 'регламент'],
  },
  {
    id: 'archive', label: 'Архив', route: '/admin/archive', group: 'texts', icon: '🗄', module: 'archive',
    description: 'Управление статьями и категориями архива',
    keywords: ['архив', 'статья', 'лор', 'вики', 'энциклопедия', 'категория'],
  },
  // ⚙️ Система
  {
    id: 'site-themes', label: 'Оформление сайта', route: '/admin/site-themes', group: 'system', icon: '🎄',
    module: 'themes', permission: 'themes:manage',
    description: 'Праздничные темы сайта по расписанию и подарок «Зимний свёрток»',
    keywords: ['оформление', 'тема', 'праздник', 'новый год', 'зима', 'зимняя тема', 'подарок', 'свёрток', 'расписание'],
  },
  {
    id: 'users-roles', label: 'Пользователи и роли', route: '/admin/users-roles', group: 'system', icon: '👥', module: 'users',
    description: 'Управление ролями, правами доступа и разрешениями',
    keywords: ['пользователь', 'юзер', 'аккаунт', 'роль', 'права', 'разрешения', 'доступ', 'rbac', 'бан',
      'блокировка', 'модератор', 'админ'],
  },
];

/**
 * Tile visibility must be an exact preview of route access (FEAT-158):
 * ProtectedRoute is strict and has no admin bypass, so neither does this filter.
 * Admins receive every registered permission automatically, so they still see every tile.
 */
export const isSectionVisible = (section: AdminSection, role: string | null, permissions: string[]): boolean => {
  if (section.anyPermissions) {
    return (!section.staffOnly || role === 'admin' || role === 'moderator')
      && hasAnyPermission(permissions, section.anyPermissions);
  }
  if (section.permission) return hasPermission(permissions, section.permission);
  return hasModuleAccess(permissions, section.module);
};
