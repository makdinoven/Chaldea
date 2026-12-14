import { useState } from 'react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import QuestEditor, { type QuestEditorSource } from '../../AdminNpcsPage/QuestEditor';
import type { RegionQuestEditorRef } from '../../../api/regionQuests';

/** The editor's source of a quest row (null = the quest has no source the editor can open) */
export const editorSource = (ref: RegionQuestEditorRef | null): QuestEditorSource | null => {
  if (!ref) return null;
  switch (ref.kind) {
    case 'npc':
      return ref.id ? { kind: 'npc', npcId: ref.id, npcName: ref.name || `НПС #${ref.id}` } : null;
    case 'board':
      return ref.id
        ? { kind: 'board', boardId: ref.id, boardName: ref.name || `Доска #${ref.id}`, locationId: ref.location_id ?? 0 }
        : null;
    case 'item':
      return ref.id ? { kind: 'item', itemId: ref.id, itemName: ref.name || `Предмет #${ref.id}` } : null;
    case 'place':
      return ref.id ? { kind: 'place', locationId: ref.id, locationName: ref.name || `Локация #${ref.id}` } : null;
    case 'personal':
      return { kind: 'personal' };
    default:
      return null;
  }
};

interface QuestEditorModalProps {
  source: QuestEditorSource;
  questId: number;
  title: string;
  /** closed; the page re-reads its rows (the quest may have changed) */
  onClose: () => void;
}

/** FEAT-231: the existing quest editor (FEAT-208/222/223) in the site modal, opened straight on one quest */
const QuestEditorModal = ({ source, questId, title, onClose }: QuestEditorModalProps) => {
  const [dirty, setDirty] = useState(false);

  const close = () => {
    if (dirty && !window.confirm('Есть несохранённые изменения. Закрыть редактор без сохранения?')) return;
    onClose();
  };

  return (
    <ModalShell open onClose={close} title={title} size="xl" closeOnBackdrop={false} closeOnEscape={false}>
      <QuestEditor source={source} embedded initialQuestId={questId} onDirtyChange={setDirty} />
    </ModalShell>
  );
};

export default QuestEditorModal;
