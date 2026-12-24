import { useState } from 'react';
import TarotCardsTab from './TarotCardsTab';
import CalendarSlotsTab from './CalendarSlotsTab';

/* FEAT-265 — admin page of the «Активности» daily rewards (Admin only: activities:read / activities:update). */

const TABS = [
  { key: 'tarot', label: 'Карты Таро' },
  { key: 'calendar', label: 'Календарь входов' },
] as const;

type TabKey = (typeof TABS)[number]['key'];

const AdminActivitiesPage = () => {
  const [activeTab, setActiveTab] = useState<TabKey>('tarot');

  return (
    <div className="w-full max-w-container mx-auto">
      <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em] mb-6 sm:mb-8">
        Карты Таро и календарь
      </h1>

      <div className="flex flex-wrap gap-2 mb-6">
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            onClick={() => setActiveTab(tab.key)}
            className={`px-4 sm:px-5 py-2 text-xs sm:text-sm font-medium uppercase tracking-[0.06em] rounded-card transition-colors duration-200 ${
              activeTab === tab.key
                ? 'bg-site-blue text-white'
                : 'bg-white/[0.07] text-white/60 hover:text-white hover:bg-white/[0.12]'
            }`}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {activeTab === 'tarot' && <TarotCardsTab />}
      {activeTab === 'calendar' && <CalendarSlotsTab />}
    </div>
  );
};

export default AdminActivitiesPage;
