import { useState } from 'react';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../api/errors';
import { NPC_FATE_DECIDE_PERMISSION, deactivateNpcContent } from '../../api/npcFates';
import { useAppSelector } from '../../redux/store';
import { selectPermissions } from '../../redux/slices/userSlice';
import { hasPermission } from '../../utils/permissions';

/*
  FEAT-252: «Снять повторяемые задания и деревья» — switches off the NPC's daily / weekly / repeatable quests and his
  dialogue trees (one-off quests stay: holders turn them in from the journal). Highlighted for a dead NPC.
*/

interface NpcDeactivateContentButtonProps {
  npcId: number;
  npcName: string;
  dead: boolean;
}

const NpcDeactivateContentButton = ({ npcId, npcName, dead }: NpcDeactivateContentButtonProps) => {
  const permissions = useAppSelector(selectPermissions);
  const [busy, setBusy] = useState(false);
  if (!hasPermission(permissions, NPC_FATE_DECIDE_PERMISSION)) return null;

  const run = async () => {
    if (
      !window.confirm(
        `Снять у «${npcName}» ежедневные, еженедельные и повторяемые задания и выключить его деревья диалогов? ` +
          'Разовые задания останутся.',
      )
    ) {
      return;
    }
    setBusy(true);
    try {
      const res = await deactivateNpcContent(npcId);
      toast.success(`Выключено заданий: ${res.quests}, деревьев диалогов: ${res.trees}`);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось снять задания и деревья'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <button
      type="button"
      onClick={() => void run()}
      disabled={busy}
      title="Выключить повторяемые задания и деревья диалогов жителя"
      className={`text-sm transition-colors duration-200 disabled:opacity-50 ${
        dead ? 'text-gold hover:text-white' : 'text-white/60 hover:text-site-blue'
      }`}
    >
      {busy ? 'Снимаем…' : 'Снять повторяемые и деревья'}
    </button>
  );
};

export default NpcDeactivateContentButton;
