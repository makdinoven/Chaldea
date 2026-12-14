import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import axios from 'axios';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import { selectPermissions, selectRole } from '../../redux/slices/userSlice';
import { fetchAdminOpenCount, selectAdminOpenCount } from '../../redux/slices/ticketSlice';
import { hasAnyPermission, hasModuleAccess, hasPermission } from '../../utils/permissions';
import { WORLD_PAGE_PERMISSIONS } from '../../api/world';
import { BASE_URL_DEFAULT } from '../../api/api';

interface AdminSection {
  label: string;
  path: string;
  description: string;
  module: string;
  /** A single permission the route needs (stricter than any permission of the module) */
  permission?: string;
  /** FEAT-227: any of these permissions, and the role must be admin / moderator (the route's own check) */
  anyPermissions?: string[];
  staffOnly?: boolean;
}

const sections: AdminSection[] = [
  { label: 'Тикеты', path: '/admin/tickets', description: 'Управление тикетами поддержки', module: 'tickets' },
  { label: 'Заявки', path: '/requestsPage', description: 'Модерация заявок на создание персонажей', module: 'characters' },
  { label: 'Предметы', path: '/admin/items', description: 'Экипировка, украшения, расходуемое, крафт и инструменты', module: 'items' },
  { label: 'Экипировка классов', path: '/admin/equipment-rules', description: 'Что может носить каждый класс и подкласс: броня, основная и доп. рука', module: 'items' },
  { label: 'Локации', path: '/admin/locations', description: 'Редактирование мира, регионов и локаций', module: 'locations' },
  { label: 'Дома и участки', path: '/admin/houses', description: 'Участки под дома игроков: цена, комнаты, точка на карте', module: 'locations' },
  { label: 'Корабли', path: '/admin/ships', description: 'Корабли-локации, капитаны, маршруты между портами и настройки моря', module: 'locations' },
  { label: 'Плавающие структуры', path: '/admin/floating-structures', description: 'Управление плавающими структурами и телепортами', module: 'locations' },
  { label: 'Навыки', path: '/home/admin/skills', description: 'Редактирование деревьев навыков', module: 'skills' },
  { label: 'Деревья классов', path: '/admin/class-trees', description: 'Визуальный редактор деревьев навыков классов и подклассов', module: 'skill_trees' },
  { label: 'Стартовые наборы', path: '/admin/starter-kits', description: 'Настройка стартовых предметов и навыков по классам', module: 'characters' },
  { label: 'Персонажи', path: '/admin/characters', description: 'Управление персонажами всех игроков', module: 'characters' },
  { label: 'Уровни и опыт', path: '/admin/levels', description: 'Сколько опыта нужно на каждый уровень, заполнение по формуле', module: 'characters' },
  { label: 'Правила', path: '/admin/rules', description: 'Управление блоками правил игры', module: 'rules' },
  { label: 'Пользователи и роли', path: '/admin/users-roles', description: 'Управление ролями, правами доступа и разрешениями', module: 'users' },
  { label: 'Расы', path: '/admin/races', description: 'Управление расами, подрасами и пресетами статов', module: 'races' },
  { label: 'Происхождения', path: '/admin/origins', description: 'Справочник родных стран для создания персонажа', module: 'origins' },
  { label: 'Игровое время', path: '/admin/game-time', description: 'Настройка внутриигрового календаря', module: 'gametime' },
  { label: 'Модерация постов', path: '/admin/moderation', description: 'Жалобы и запросы на удаление постов локаций', module: 'moderation' },
  { label: 'НПС', path: '/admin/npcs', description: 'Управление НПС: создание, редактирование, размещение на локациях', module: 'npcs' },
  { label: 'Персональные задания', path: '/admin/personal-quests', description: 'Сюжетные задания от ГМа: создание, выдача персонажам, журнал выдач', module: 'quests', permission: 'quests:assign' },
  { label: 'Мир', path: '/admin/world', description: 'Мировые события, уникальные мобы и летопись: кто, когда и какой концовкой; сброс для тестов и ивентов', module: 'quests', anyPermissions: WORLD_PAGE_PERMISSIONS, staffOnly: true },
  { label: 'Мобы', path: '/admin/mobs', description: 'Управление шаблонами мобов: создание, навыки, лут, спавн', module: 'mobs' },
  { label: 'Активные мобы', path: '/admin/active-mobs', description: 'Мониторинг активных мобов, ручное размещение и удаление', module: 'mobs' },
  { label: 'Стаи мобов', path: '/admin/mob-packs', description: 'Сборка стай из разных мобов и размещение на локациях', module: 'mobs' },
  { label: 'Бои', path: '/admin/battles', description: 'Мониторинг активных боёв, принудительное завершение', module: 'battles' },
  { label: 'Архив', path: '/admin/archive', description: 'Управление статьями и категориями архива', module: 'archive' },
  { label: 'Перки', path: '/admin/perks', description: 'Управление перками персонажей', module: 'perks' },
  { label: 'Титулы', path: '/admin/titles', description: 'Управление титулами персонажей', module: 'titles' },
  { label: 'Профессии', path: '/admin/professions', description: 'Управление профессиями и рангами', module: 'professions' },
  { label: 'Рецепты', path: '/admin/recipes', description: 'Управление рецептами крафта', module: 'professions' },
  { label: 'Экономика', path: '/admin/economy', description: 'Где лежат деньги мира: казны, журнал операций, эмиссия, название валюты', module: 'economy' },
  { label: 'Фракции', path: '/admin/factions', description: 'Ордена и гильдии: звания, условия вступления, враждебность, заявки, участники', module: 'factions' },
  { label: 'Репутация', path: '/admin/reputation', description: 'Ступени репутации регионов, влияние на торговлю, вес действий и убийства НПС', module: 'reputation' },
  { label: 'Батл Пасс', path: '/admin/battle-pass', description: 'Управление сезонами, наградами и заданиями', module: 'battlepass' },
  { label: 'Косметика', path: '/admin/cosmetics', description: 'Управление рамками и подложками', module: 'cosmetics' },
  { label: 'Подземелья', path: '/admin/dungeons', description: 'Управление подземельями: создание, комнаты, коридоры', module: 'dungeons' },
];

const AdminPage = () => {
  const dispatch = useAppDispatch();
  const role = useAppSelector(selectRole);
  const permissions = useAppSelector(selectPermissions);
  const openTicketCount = useAppSelector(selectAdminOpenCount);
  const [pendingRequestsCount, setPendingRequestsCount] = useState(0);
  const [pendingBattleJoinCount, setPendingBattleJoinCount] = useState(0);

  useEffect(() => {
    if (role === 'admin' || hasModuleAccess(permissions, 'tickets')) {
      dispatch(fetchAdminOpenCount());
    }
    if (role === 'admin' || hasModuleAccess(permissions, 'characters')) {
      const token = localStorage.getItem('accessToken');
      axios.get(`${BASE_URL_DEFAULT}/characters/moderation-requests`, {
        headers: { Authorization: `Bearer ${token}` },
      }).then((res) => {
        const data = res.data as Record<string, { status: string }>;
        const pending = Object.values(data).filter((r) => r.status === 'pending').length;
        setPendingRequestsCount(pending);
      }).catch(() => { /* ignore */ });
    }
    if (role === 'admin' || hasModuleAccess(permissions, 'battles')) {
      const token = localStorage.getItem('accessToken');
      axios.get<{ total: number }>(`${BASE_URL_DEFAULT}/battles/admin/join-requests`, {
        headers: { Authorization: `Bearer ${token}` },
        params: { status: 'pending', per_page: 1 },
      }).then((res) => {
        setPendingBattleJoinCount(res.data.total);
      }).catch(() => { /* ignore */ });
    }
  }, [dispatch, role, permissions]);

  // Tile visibility must be an exact preview of route access (FEAT-158):
  // ProtectedRoute is strict and has no admin bypass, so neither does this filter.
  // Admins receive every registered permission automatically, so they still see every tile.
  const visibleSections = sections.filter((section) =>
    section.anyPermissions
      ? (!section.staffOnly || role === 'admin' || role === 'moderator') &&
        hasAnyPermission(permissions, section.anyPermissions)
      : section.permission
        ? hasPermission(permissions, section.permission)
        : hasModuleAccess(permissions, section.module)
  );

  return (
    <div className="w-full max-w-container mx-auto">
      <h1 className="gold-text text-3xl font-semibold uppercase tracking-[0.06em] mb-8">
        Админ-панель
      </h1>
      {visibleSections.length === 0 ? (
        <p className="text-white/60 text-base">
          У вас нет доступа к модулям администрирования
        </p>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-6">
          {visibleSections.map((section) => (
            <Link
              key={section.path}
              to={section.path}
              className="bg-black/50 backdrop-blur-md rounded-card p-6 hover:bg-white/10 transition-colors duration-200 ease-site relative"
            >
              <div className="flex items-center gap-2 mb-2">
                <h2 className="text-white text-lg font-semibold uppercase tracking-[0.06em]">
                  {section.label}
                </h2>
                {section.module === 'tickets' && openTicketCount > 0 && (
                  <span className="bg-site-red text-white text-xs font-medium px-1.5 py-0.5 rounded-full min-w-[20px] text-center">
                    {openTicketCount}
                  </span>
                )}
                {section.path === '/requestsPage' && pendingRequestsCount > 0 && (
                  <span className="bg-site-red text-white text-xs font-medium px-1.5 py-0.5 rounded-full min-w-[20px] text-center">
                    {pendingRequestsCount}
                  </span>
                )}
                {section.module === 'battles' && pendingBattleJoinCount > 0 && (
                  <span className="bg-site-red text-white text-xs font-medium px-1.5 py-0.5 rounded-full min-w-[20px] text-center">
                    {pendingBattleJoinCount}
                  </span>
                )}
              </div>
              <p className="text-white/60 text-sm">
                {section.description}
              </p>
            </Link>
          ))}
        </div>
      )}
    </div>
  );
};

export default AdminPage;
