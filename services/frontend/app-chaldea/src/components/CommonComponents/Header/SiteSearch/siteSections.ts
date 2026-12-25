// «Разделы» of the header search: a static, client-side list of site pages, plus the admin panel sections the
// viewer may open (the same filter as the /admin tiles). Only real routes of App.tsx are listed — some links of
// the nav mega-menu (navData.ts) still point at pages that are not built yet, so the list is curated here.
import { ADMIN_SECTIONS, isSectionVisible } from '../../../Admin/adminPanel/adminSections';
import { GUIDE_SECTIONS } from '../../../../constants/guideSections';

export interface SiteSection {
  key: string;
  label: string;
  path: string;
  /** Shown under the label: where the page lives */
  hint: string;
  /** Lowercase synonyms («ё» is normalised anyway) */
  keywords: string[];
  /** The route sits behind ProtectedRoute — hidden from guests */
  auth?: boolean;
}

const SITE_PAGES: SiteSection[] = [
  { key: 'home', label: 'Главная', path: '/home', hint: 'Сайт', keywords: ['домой', 'начало', 'старт'] },
  { key: 'feed', label: 'Лента постов', path: '/feed', hint: 'Сайт', keywords: ['посты', 'новое', 'отыгрыш'] },
  { key: 'world', label: 'Карта мира', path: '/world', hint: 'Игровой мир', keywords: ['мир', 'карта', 'страны', 'края', 'регионы', 'локации'] },
  { key: 'world-events', label: 'События мира', path: '/world?tab=events', hint: 'Игровой мир', keywords: ['хроника', 'события', 'новости мира'] },
  { key: 'characters', label: 'Персонажи', path: '/characters', hint: 'Игровой мир', keywords: ['анкеты', 'герои'] },
  { key: 'characters-list', label: 'Все персонажи', path: '/characters/list', hint: 'Персонажи', keywords: ['анкеты', 'список персонажей', 'паспорт'] },
  { key: 'create-character', label: 'Создать персонажа', path: '/createCharacter', hint: 'Персонажи', keywords: ['новый персонаж', 'анкета', 'заявка'], auth: true },
  { key: 'my-requests', label: 'Мои заявки', path: '/my-requests', hint: 'Персонажи', keywords: ['заявки', 'анкеты'], auth: true },
  { key: 'profile', label: 'Мой персонаж', path: '/profile', hint: 'Профиль', keywords: ['персонаж', 'инвентарь', 'статы', 'характеристики', 'экипировка'], auth: true },
  { key: 'user-profile', label: 'Мой профиль', path: '/user-profile', hint: 'Аккаунт', keywords: ['аккаунт', 'стена', 'друзья'], auth: true },
  { key: 'settings', label: 'Настройки', path: '/settings', hint: 'Аккаунт', keywords: ['аккаунт', 'пароль', 'почта', 'приватность'], auth: true },
  { key: 'messages', label: 'Сообщения', path: '/messages', hint: 'Аккаунт', keywords: ['личка', 'лс', 'переписка', 'мессенджер'], auth: true },
  { key: 'skill-tree', label: 'Навыки', path: '/skill-tree', hint: 'Прокачка', keywords: ['дерево навыков', 'древо', 'умения', 'подкласс', 'таланты'] },
  { key: 'bestiary', label: 'Бестиарий', path: '/bestiary', hint: 'Игровой мир', keywords: ['мобы', 'монстры', 'твари', 'чудовища'] },
  { key: 'factions', label: 'Фракции', path: '/factions', hint: 'Игровой мир', keywords: ['гильдии', 'ордены', 'репутация'], auth: true },
  { key: 'archive', label: 'Архив', path: '/archive', hint: 'Лор', keywords: ['лор', 'летописи', 'знания', 'история мира'] },
  { key: 'guide', label: 'Руководство', path: '/guide', hint: 'Правила', keywords: ['правила', 'гайд', 'помощь', 'справка'] },
  { key: 'episodes', label: 'Эпизоды', path: '/episodes', hint: 'Отыгрыш', keywords: ['эпизод', 'сюжет', 'отыгрыш'] },
  { key: 'events', label: 'Активности', path: '/events', hint: 'Активности', keywords: ['ивенты', 'события'] },
  { key: 'battle-pass', label: 'Боевой пропуск', path: '/events/battle-pass', hint: 'Активности', keywords: ['бп', 'сезон', 'награды', 'задания'] },
  { key: 'tarot', label: 'Карта дня', path: '/events/tarot', hint: 'Активности', keywords: ['таро', 'рулетка', 'ежедневно'] },
  { key: 'calendar', label: 'Календарь входа', path: '/events/calendar', hint: 'Активности', keywords: ['календарь', 'ежедневная награда', 'вход'] },
  { key: 'auction', label: 'Аукцион', path: '/auction', hint: 'Торговля', keywords: ['лоты', 'торги', 'продать', 'купить'] },
  { key: 'shop', label: 'Магазин', path: '/shop', hint: 'Торговля', keywords: ['премиум', 'лавка'] },
  { key: 'houses', label: 'Мои дома', path: '/houses', hint: 'Дома', keywords: ['дом', 'жильё', 'участок'], auth: true },
  { key: 'house-market', label: 'Продажа домов', path: '/houses/market', hint: 'Дома', keywords: ['дом', 'купить дом', 'рынок'] },
  { key: 'players', label: 'Игроки', path: '/players', hint: 'Сообщество', keywords: ['поиск игрока', 'соигрок', 'пользователи', 'аккаунты'] },
  { key: 'players-online', label: 'Игроки онлайн', path: '/players/online', hint: 'Сообщество', keywords: ['онлайн', 'кто в сети'] },
  { key: 'administration', label: 'Администрация', path: '/administration', hint: 'Сообщество', keywords: ['админы', 'модераторы', 'команда'] },
  { key: 'consultant', label: 'Консультант', path: '/consultant', hint: 'Помощь', keywords: ['вопрос', 'спросить', 'помощник'] },
  { key: 'support', label: 'Тикеты', path: '/support', hint: 'Помощь', keywords: ['поддержка', 'обращение', 'жалоба', 'тикет'] },
];

const GUIDE_PAGES: SiteSection[] = GUIDE_SECTIONS.map((section) => ({
  key: `guide-${section.slug}`,
  label: section.label,
  path: `/guide/${section.slug}`,
  hint: 'Руководство',
  keywords: ['правила', 'руководство'],
}));

/** Every section the viewer may open: public pages, signed-in pages, and the admin tiles their rights allow. */
export const buildSiteSections = (
  signedIn: boolean,
  role: string | null,
  permissions: string[],
): SiteSection[] => {
  const pages = [...SITE_PAGES, ...GUIDE_PAGES].filter((page) => signedIn || !page.auth);
  const admin = ADMIN_SECTIONS.filter((s) => isSectionVisible(s, role, permissions)).map((s) => ({
    key: `admin-${s.id}`,
    label: s.label,
    path: s.route,
    hint: 'Админ-панель',
    keywords: ['админка', ...s.keywords],
  }));
  if (admin.length > 0) {
    admin.unshift({ key: 'admin', label: 'Админ-панель', path: '/admin', hint: 'Админ-панель', keywords: ['админка'] });
  }
  return [...pages, ...admin];
};

/** Lowercase, «ё» → «е», collapsed spaces: the one normal form both sides are compared in. */
export const normalizeSearch = (value: string): string =>
  value.toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();

/** Sections whose label (best), or one of whose keywords, contains the query; label prefix matches first. */
export const matchSections = (sections: SiteSection[], query: string, limit: number): SiteSection[] => {
  const q = normalizeSearch(query);
  if (!q) return [];
  const scored: { section: SiteSection; score: number }[] = [];
  sections.forEach((section) => {
    const label = normalizeSearch(section.label);
    let score = -1;
    if (label.startsWith(q)) score = 0;
    else if (label.includes(q)) score = 1;
    else if (section.keywords.some((k) => normalizeSearch(k).startsWith(q))) score = 2;
    else if (section.keywords.some((k) => normalizeSearch(k).includes(q))) score = 3;
    if (score >= 0) scored.push({ section, score });
  });
  return scored
    .sort((a, b) => a.score - b.score || a.section.label.localeCompare(b.section.label, 'ru'))
    .slice(0, limit)
    .map(({ section }) => section);
};
