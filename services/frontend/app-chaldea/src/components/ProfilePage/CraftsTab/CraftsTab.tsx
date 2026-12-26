// «Ремесло» (owner, 2026-12-26): the profile's «Крафт» and «Сбор» tabs as one,
// the workshop first and a switch over to gathering.
import { useState } from 'react';
import ErrorBoundary from '../../ui/ErrorBoundary';
import ViewSwitch from '../shared/ViewSwitch';
import CraftTab from '../CraftTab/CraftTab';
import GatheringTab from '../GatheringTab/GatheringTab';

export type CraftsView = 'craft' | 'gathering';

const VIEWS = [
  { key: 'craft', label: 'Крафт' },
  { key: 'gathering', label: 'Сбор' },
] as const;

interface CraftsTabProps {
  characterId: number;
  /** Which view opens first: an old `?tab=gathering` link opens gathering. */
  initialView?: CraftsView;
}

const CraftsTab = ({ characterId, initialView = 'craft' }: CraftsTabProps) => {
  const [view, setView] = useState<CraftsView>(initialView);
  return (
    <div className="flex flex-col gap-4">
      <ViewSwitch<CraftsView> items={VIEWS} active={view} onChange={setView} label="Крафт или сбор" />
      <ErrorBoundary key={view}>
        {view === 'craft' ? <CraftTab characterId={characterId} /> : <GatheringTab characterId={characterId} />}
      </ErrorBoundary>
    </div>
  );
};

export default CraftsTab;
