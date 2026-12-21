import { useCallback, useEffect, useState } from 'react';
import { apiErrorMessage } from '../../../api/errors';
import { fetchCountryOptions, type GeoOption } from '../../../api/adminGeo';
import { fetchNpcKnowledgeTopics } from '../../../api/npcKnowledge';
import type { NpcKnowledgeTopic } from '../../../types/npcKnowledge';
import { useAppSelector } from '../../../redux/store';
import { selectPermissions } from '../../../redux/slices/userSlice';
import { hasPermission } from '../../../utils/permissions';
import { PanelTabs } from '../ExpandableList';
import NpcKnowledgeCardsTab from './NpcKnowledgeCardsTab';
import NpcKnowledgeTopicsTab from './NpcKnowledgeTopicsTab';

/*
  FEAT-261 — «Знания жителей» (/admin/npc-knowledge): knowledge cards by layer that AI residents
  get in their prompt (only approved ones), and the directory of crafts and organisations.
  `npc_knowledge:read` sees, `npc_knowledge:update` writes drafts, `npc_knowledge:approve` (Admin) approves.
  An NPC's craft / organisations and the preview are on the NPC's «Память ИИ» tab.
*/

type Tab = 'cards' | 'topics';
const TABS: readonly Tab[] = ['cards', 'topics'];
const TAB_LABELS: Record<Tab, string> = { cards: 'Памятки', topics: 'Справочник' };

const NpcKnowledgePage = () => {
  const permissions = useAppSelector(selectPermissions);
  const canEdit = hasPermission(permissions, 'npc_knowledge:update');
  const canApprove = hasPermission(permissions, 'npc_knowledge:approve');

  const [tab, setTab] = useState<Tab>('cards');
  const [topics, setTopics] = useState<NpcKnowledgeTopic[]>([]);
  const [countries, setCountries] = useState<GeoOption[]>([]);
  const [refsError, setRefsError] = useState<string | null>(null);

  const loadRefs = useCallback(() => {
    setRefsError(null);
    Promise.all([fetchNpcKnowledgeTopics(), fetchCountryOptions()])
      .then(([t, c]) => {
        setTopics(t);
        setCountries(c);
      })
      .catch((err: unknown) => setRefsError(apiErrorMessage(err, 'Не удалось загрузить справочник и страны')));
  }, []);

  useEffect(() => {
    loadRefs();
  }, [loadRefs]);

  return (
    <div className="w-full max-w-[1100px] mx-auto flex flex-col gap-6 min-w-0">
      <div className="flex flex-col gap-1">
        <h1 className="gold-text text-2xl sm:text-3xl font-medium uppercase tracking-[0.06em]">Знания жителей</h1>
        <p className="text-white/50 text-sm">
          Что ИИ-жители знают о мире, своей стране, крае, ремесле и организациях. Жителям достаются только одобренные
          памятки{canApprove ? '' : ' — одобряет администратор'}. Ремесло и организации жителя — во вкладке «Память ИИ»
          его карточки.
        </p>
      </div>

      {refsError && (
        <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
          <span>{refsError}</span>
          <button type="button" onClick={loadRefs} className="site-link text-xs min-h-[32px]">
            Повторить
          </button>
        </div>
      )}

      <section className="gray-bg rounded-card p-4 sm:p-6 flex flex-col gap-5 min-w-0">
        <PanelTabs tabs={TABS} labels={TAB_LABELS} active={tab} onSelect={setTab} layoutId="npc-knowledge-tabs" />
        {tab === 'cards' ? (
          <NpcKnowledgeCardsTab countries={countries} topics={topics} canEdit={canEdit} canApprove={canApprove} />
        ) : (
          <NpcKnowledgeTopicsTab topics={topics} canEdit={canEdit} onChange={setTopics} />
        )}
      </section>
    </div>
  );
};

export default NpcKnowledgePage;
