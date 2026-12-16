import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import axios from 'axios';
import { battlePath } from '../utils/battlePath';
import { useLocationInteraction } from '../components/pages/LocationPage/LocationInteractionContext';
import { GATE_COST } from '../components/pages/LocationPage/gateConstants';

interface UseNpcAttackOptions {
  npcId: number;
  npcName: string;
  currentCharacterId: number | null;
}

interface UseNpcAttackReturn {
  attacking: boolean;
  handleAttack: () => Promise<void>;
  /** FEAT-237 stage 3: the character holds an open «Нападение на НПС» gate naming this NPC. */
  gateOpen: boolean;
  /** Why the attack is locked (null when the gate is open). */
  lockedHint: string | null;
}

const NPC_ATTACK_GATE = 'npc_attack';

/** FEAT-237 stage 3: the hint on a locked NPC «Напасть». */
export const NPC_ATTACK_HINT = `Нужен пост «Нападение на НПС» с этим персонажем (${GATE_COST[NPC_ATTACK_GATE]} симв.)`;

/**
 * NPC attack (FEAT-237 stage 3): `POST /battles/npc-attack` — the server spends the
 * character's `npc_attack` post gate naming this NPC and starts a `pvp_attack` battle.
 */
const useNpcAttack = ({ npcId, npcName, currentCharacterId }: UseNpcAttackOptions): UseNpcAttackReturn => {
  const navigate = useNavigate();
  const { locationId } = useParams<{ locationId: string }>();
  const { gateStatus, refetchGates } = useLocationInteraction();
  const [attacking, setAttacking] = useState(false);

  const gateOpen = (gateStatus[NPC_ATTACK_GATE] ?? []).some((t) => t === null || Number(t) === npcId);

  const handleAttack = async () => {
    if (!currentCharacterId) {
      toast.error('У вас нет персонажа для начала боя');
      return;
    }
    if (!gateOpen) {
      toast.error(NPC_ATTACK_HINT);
      return;
    }

    setAttacking(true);
    try {
      const { data: result } = await axios.post<{ battle_id: number }>('/battles/npc-attack', {
        character_id: currentCharacterId,
        npc_id: npcId,
      });
      toast.success(`Бой с ${npcName} начинается!`);
      navigate(battlePath(locationId, result.battle_id));
    } catch (err) {
      let message = 'Не удалось начать бой';
      if (axios.isAxiosError(err)) {
        const detail = err.response?.data?.detail;
        if (typeof detail === 'string' && detail.trim()) message = detail;
        else if (!err.response) message = 'Не удалось начать бой: нет связи с сервером';
        else message = `Не удалось начать бой (ошибка ${err.response.status})`;
      }
      toast.error(message);
    } finally {
      setAttacking(false);
      refetchGates();
    }
  };

  return { attacking, handleAttack, gateOpen, lockedHint: gateOpen ? null : NPC_ATTACK_HINT };
};

export default useNpcAttack;
