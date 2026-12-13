/**
 * DiscoveriesEditor — FEAT-223 «Находки» of one saved location (admin location editor).
 *
 * Place-source quests of the location: a character who is here and to whom the quest is available sees
 * «Вы замечаете…» with the scene text on the location page. The shared QuestEditor with a place source lists
 * them (`?place_location_id=`) and creates new ones with this location preselected.
 *
 * Saved separately from the location form; must be rendered OUTSIDE the location <form>
 * (the quest editor has its own buttons and inputs). Tailwind only, no React.FC, 360px+.
 */
import { useState } from 'react';
import { useAppSelector } from '../../../../../redux/store';
import { selectPermissions } from '../../../../../redux/slices/userSlice';
import { hasPermission } from '../../../../../utils/permissions';
import QuestEditor from '../../../../AdminNpcsPage/QuestEditor';

interface DiscoveriesEditorProps {
  locationId: number;
  locationName: string;
}

const DiscoveriesEditor = ({ locationId, locationName }: DiscoveriesEditorProps) => {
  const permissions = useAppSelector(selectPermissions);
  const canRead = hasPermission(permissions, 'locations:read');
  const [open, setOpen] = useState(false);

  if (!canRead) return null;

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2">
        <p className="text-white/50 text-xs leading-snug flex-1">
          Задания, которые персонаж «замечает» в этой локации: следы, раненый путник, объявление на двери. Блок «Вы
          замечаете…» появляется на странице локации, когда персонаж здесь и задание ему доступно.
        </p>
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className={`self-start sm:self-center text-sm transition-colors shrink-0 ${
            open ? 'text-gold' : 'text-white hover:text-site-blue'
          }`}
        >
          {open ? 'Скрыть находки' : 'Находки локации'}
        </button>
      </div>
      {open && (
        <QuestEditor
          embedded
          source={{ kind: 'place', locationId, locationName: locationName || `Локация #${locationId}` }}
        />
      )}
    </div>
  );
};

export default DiscoveriesEditor;
