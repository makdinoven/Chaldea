interface Tab {
  key: string;
  label: string;
}

export const TABS: Tab[] = [
  { key: 'character', label: 'Персонаж' },
  { key: 'skills', label: 'Навыки' },
  { key: 'perks', label: 'Перки' },
  { key: 'party', label: 'Отряд' },
  { key: 'gathering', label: 'Сбор' },
  { key: 'quests', label: 'Задания' },
  { key: 'battles', label: 'Бои' },
  { key: 'logs', label: 'Логи персонажа' },
  { key: 'posts', label: 'История постов' },
  { key: 'reputation', label: 'Репутация' },
  { key: 'factions', label: 'Фракции' },
  { key: 'titles', label: 'Титулы' },
  { key: 'craft', label: 'Крафт' },
];

interface ProfileTabsProps {
  activeTab: string;
  onTabChange: (tabKey: string) => void;
}

const ProfileTabs = ({ activeTab, onTabChange }: ProfileTabsProps) => {
  return (
    <nav className="flex items-center gap-4 sm:gap-8 mb-8 overflow-x-auto pb-1 gold-scrollbar">
      {TABS.map((tab) => {
        const isActive = activeTab === tab.key;
        return (
          <button
            key={tab.key}
            type="button"
            onClick={() => onTabChange(tab.key)}
            className={`relative pb-2 whitespace-nowrap shrink-0 text-sm font-medium uppercase tracking-[0.06em] transition-all duration-200 ease-site gold-text ${
              isActive
                ? ''
                : 'opacity-70 hover:opacity-100'
            }`}
          >
            {tab.label}
            {isActive && (
              <span className="absolute bottom-0 left-0 right-0 h-[1px] bg-gradient-to-r from-transparent via-gold/60 to-transparent" />
            )}
          </button>
        );
      })}
    </nav>
  );
};

export default ProfileTabs;
