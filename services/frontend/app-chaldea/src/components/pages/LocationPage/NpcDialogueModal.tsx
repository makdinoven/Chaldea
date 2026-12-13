import { useEffect, useRef, useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import { useAppDispatch, useAppSelector } from '../../../redux/store';
import { getMe } from '../../../redux/slices/userSlice';
import { useCurrency } from '../../../hooks/useCurrency';
import { battlePath } from '../../../utils/battlePath';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';

/* ── Types ── */

interface DialogueOption {
  id: number;
  text: string;
  next_node_id: number | null;
}

/**
 * FEAT-218 (R7): a `deliver` objective this NPC takes, returned by
 * GET dialogue (own character only). Field names per the architect's
 * description; `required` falls back to `target_count`.
 */
interface DeliveryOffer {
  progress_id: number;
  objective_id?: number;
  quest_id?: number;
  quest_title?: string | null;
  description?: string | null;
  item_id: number;
  item_name?: string | null;
  item_image?: string | null;
  required?: number;
  target_count?: number;
  held?: number;
}

interface DialogueNode {
  id: number;
  npc_text: string;
  is_end: boolean;
  action_type: string | null;
  action_data: Record<string, unknown> | null;
  options: DialogueOption[];
  deliveries?: DeliveryOffer[];
}

/** FEAT-218 §3.2 — answer of POST …/dialogue/{node}/action */
interface DialogueActionResult {
  action_type: string;
  success: boolean;
  message?: string | null;
  quest_id?: number | null;
  location_id?: number | null;
  battle_id?: number | null;
  skill_id?: number | null;
  item?: { item_id?: number; item_name?: string | null; quantity?: number } | null;
  gold?: number | null;
  xp?: number | null;
  healed?: number | null;
  price_paid?: number | null;
  new_balance?: number | null;
}

interface DeliverResult {
  objective_id: number;
  quest_id: number;
  current_count: number;
  target_count: number;
  is_completed: boolean;
  message?: string | null;
}

interface NpcDialogueModalProps {
  npcId: number;
  npcName: string;
  npcAvatar: string | null;
  onClose: () => void;
  /** FEAT-218: `open_shop` — the parent closes the dialogue and opens this NPC's shop */
  onOpenShop?: () => void;
}

/** One-off gifts: after a success (or «already received») the button stays disabled. */
const ONCE_ACTIONS = new Set(['give_item', 'give_gold', 'give_xp']);

const num = (data: Record<string, unknown> | null, key: string): number | null => {
  const v = data?.[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
};

/* ── Component ── */

const NpcDialogueModal = ({ npcId, npcName, npcAvatar, onClose, onOpenShop }: NpcDialogueModalProps) => {
  const [currentNode, setCurrentNode] = useState<DialogueNode | null>(null);
  const [deliveries, setDeliveries] = useState<DeliveryOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [choosing, setChoosing] = useState(false);
  const [fadeIn, setFadeIn] = useState(false);
  const [actionProcessing, setActionProcessing] = useState(false);
  const [deliveringId, setDeliveringId] = useState<number | null>(null);
  // nodes whose one-off gift is already taken (this session)
  const [claimedNodes, setClaimedNodes] = useState<Set<number>>(new Set());
  const characterId = useAppSelector((state) => state.user.character?.id) as number | null;
  const currentLocationId = useAppSelector((state) => state.user.character?.current_location?.id) as number | undefined;
  const dispatch = useAppDispatch();
  const navigate = useNavigate();
  const { format } = useCurrency();
  // The parent passes a fresh arrow each render; a store refresh (getMe after an
  // action) must not restart the conversation, so onClose is read through a ref.
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const startDialogue = useCallback(async () => {
    setLoading(true);
    try {
      const res = await axios.get<DialogueNode>(
        `${BASE_URL}/locations/npcs/${npcId}/dialogue`,
        characterId ? { params: { character_id: characterId } } : undefined,
      );
      setCurrentNode(res.data);
      setDeliveries(Array.isArray(res.data.deliveries) ? res.data.deliveries : []);
      setTimeout(() => setFadeIn(true), 50);
    } catch (err) {
      // FEAT-197: a reputation-gated NPC answers 403 «Нужна репутация: X» — shown as is.
      toast.error(apiErrorMessage(err, 'Не удалось начать диалог'));
      onCloseRef.current();
    } finally {
      setLoading(false);
    }
  }, [npcId, characterId]);

  useEffect(() => {
    startDialogue();
  }, [startDialogue]);

  const handleChooseOption = async (option: DialogueOption) => {
    if (!currentNode || choosing) return;
    setChoosing(true);
    setFadeIn(false);

    try {
      const res = await axios.post<DialogueNode>(
        `${BASE_URL}/locations/npcs/${npcId}/dialogue/${currentNode.id}/choose`,
        // FEAT-198: with the character the server checks ownership + the activity lock (jail, guards).
        characterId ? { option_id: option.id, character_id: characterId } : { option_id: option.id },
      );
      setTimeout(() => {
        setCurrentNode(res.data);
        setFadeIn(true);
        setChoosing(false);
      }, 200);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Ошибка при выборе ответа'));
      setFadeIn(true);
      setChoosing(false);
    }
  };

  const markClaimed = (nodeId: number) => setClaimedNodes((prev) => new Set(prev).add(nodeId));

  const handleAction = async () => {
    if (!currentNode?.action_type || !characterId || actionProcessing) return;
    const actionType = currentNode.action_type;

    // The shop has its own checks and screen: no server call here.
    if (actionType === 'open_shop') {
      if (onOpenShop) onOpenShop();
      else toast.error('Магазин этого НПС сейчас недоступен');
      return;
    }

    setActionProcessing(true);
    try {
      const res = await axios.post<DialogueActionResult>(
        `${BASE_URL}/locations/npcs/${npcId}/dialogue/${currentNode.id}/action`,
        { character_id: characterId },
      );
      const result = res.data;
      toast.success(result.message || 'Готово');
      if (ONCE_ACTIONS.has(actionType)) markClaimed(currentNode.id);

      if (actionType === 'teleport' && result.location_id) {
        dispatch(getMe());
        onClose();
        navigate(`/location/${result.location_id}`);
        return;
      }
      if (actionType === 'start_battle' && result.battle_id) {
        const where = result.location_id ?? currentLocationId;
        onClose();
        if (where) navigate(battlePath(where, result.battle_id));
        else toast.error('Бой начат, но не удалось открыть его — обновите страницу локации');
        return;
      }
      // money, hp or experience changed — refresh the character
      if (['give_gold', 'give_xp', 'heal', 'give_item', 'train_skill'].includes(actionType)) {
        dispatch(getMe());
      }
    } catch (err) {
      // 409 «Вы уже получили это» → the gift button stays disabled
      if (ONCE_ACTIONS.has(actionType) && axios.isAxiosError(err) && err.response?.status === 409) {
        markClaimed(currentNode.id);
      }
      toast.error(apiErrorMessage(err, 'Не удалось выполнить действие'));
    } finally {
      setActionProcessing(false);
    }
  };

  const handleDeliver = async (offer: DeliveryOffer) => {
    if (!characterId || deliveringId !== null) return;
    setDeliveringId(offer.progress_id);
    try {
      const res = await axios.post<DeliverResult>(`${BASE_URL}/locations/npcs/${npcId}/deliver`, {
        character_id: characterId,
        progress_id: offer.progress_id,
      });
      toast.success(res.data?.message || 'Предмет передан');
      if (res.data?.is_completed !== false) {
        setDeliveries((prev) => prev.filter((d) => d.progress_id !== offer.progress_id));
      }
    } catch (err) {
      // 409 «already delivered» — the offer is stale either way
      if (axios.isAxiosError(err) && err.response?.status === 409) {
        setDeliveries((prev) => prev.filter((d) => d.progress_id !== offer.progress_id));
      }
      toast.error(apiErrorMessage(err, 'Не удалось передать предмет'));
    } finally {
      setDeliveringId(null);
    }
  };

  const actionLabel = (node: DialogueNode): string => {
    const data = node.action_data;
    switch (node.action_type) {
      case 'give_quest':
        return 'Принять задание';
      case 'open_shop':
        return 'Открыть магазин';
      case 'heal': {
        const price = num(data, 'price') ?? 0;
        const amount = num(data, 'amount');
        const what = amount ? `Исцелиться (+${amount} HP)` : 'Исцелиться полностью';
        return price > 0 ? `${what} — ${format(price)}` : `${what} — бесплатно`;
      }
      case 'teleport':
        return 'Отправиться в путь';
      case 'give_item': {
        const qty = num(data, 'quantity');
        return qty && qty > 1 ? `Получить предметы (×${qty})` : 'Получить предмет';
      }
      case 'give_gold': {
        const amount = num(data, 'amount');
        return amount ? `Получить ${format(amount)}` : 'Получить деньги';
      }
      case 'give_xp': {
        const amount = num(data, 'amount');
        return amount ? `Получить опыт (+${amount})` : 'Получить опыт';
      }
      case 'start_battle':
        return 'Вступить в бой';
      case 'train_skill':
        return 'Обучиться навыку';
      default:
        return 'Выполнить действие';
    }
  };

  const isEnd = currentNode?.is_end || (currentNode && currentNode.options.length === 0);
  const hasAction = !!currentNode?.action_type;
  const claimed = currentNode ? claimedNodes.has(currentNode.id) : false;

  return (
    <ModalShell
      open
      onClose={onClose}
      title={npcName}
      size="lg"
      icon={
        <div className="gold-outline relative w-9 h-9 rounded-full overflow-hidden bg-site-dark shrink-0">
          {npcAvatar ? (
            <img src={npcAvatar} alt={npcName} className="w-full h-full object-cover" />
          ) : (
            <div className="w-full h-full flex items-center justify-center text-white/20">
              <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1}>
                <path strokeLinecap="round" strokeLinejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z" />
              </svg>
            </div>
          )}
        </div>
      }
    >
      {loading ? (
        <div className="flex items-center justify-center py-16">
          <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : currentNode ? (
        <div className="flex flex-col gap-4">
          {/* NPC speech bubble */}
          <div
            className={`
              relative bg-site-bg rounded-card p-4 sm:p-6
              border-l-4 border-l-gold-dark
              transition-opacity duration-300 ease-in-out
              ${fadeIn ? 'opacity-100' : 'opacity-0'}
            `}
          >
            <svg
              xmlns="http://www.w3.org/2000/svg"
              className="w-6 h-6 text-gold/30 absolute top-3 right-3 hidden sm:block"
              fill="currentColor"
              viewBox="0 0 24 24"
            >
              <path d="M14.017 21v-7.391c0-5.704 3.731-9.57 8.983-10.609l.995 2.151c-2.432.917-3.995 3.638-3.995 5.849h4v10h-9.983zm-14.017 0v-7.391c0-5.704 3.748-9.57 9-10.609l.996 2.151c-2.433.917-3.996 3.638-3.996 5.849h3.983v10h-9.983z" />
            </svg>
            <p className="text-white/90 text-sm sm:text-base leading-relaxed whitespace-pre-wrap break-words">
              {currentNode.npc_text}
            </p>
          </div>

          {/* FEAT-218 (R7): items this NPC is waiting for */}
          {characterId && deliveries.length > 0 && (
            <div className={`flex flex-col gap-2 transition-opacity duration-300 ease-in-out ${fadeIn ? 'opacity-100' : 'opacity-0'}`}>
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Доставка по заданиям</span>
              {deliveries.map((offer) => {
                const required = offer.required ?? offer.target_count ?? 1;
                const held = offer.held ?? 0;
                const enough = held >= required;
                const name = offer.item_name || `Предмет #${offer.item_id}`;
                return (
                  <div key={offer.progress_id} className="flex flex-col gap-1">
                    {(offer.quest_title || offer.description) && (
                      <span className="text-white/55 text-xs break-words">
                        {offer.quest_title}
                        {offer.quest_title && offer.description ? ' — ' : ''}
                        {offer.description}
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => handleDeliver(offer)}
                      disabled={!enough || deliveringId !== null}
                      title={enough ? undefined : `В сумке ${held} из ${required}`}
                      className="
                        w-full text-left px-4 py-3 rounded-card
                        border border-gold/40 bg-gold/[0.06]
                        text-gold-light text-sm sm:text-base font-medium
                        hover:bg-gold/[0.12] hover:border-gold/70
                        disabled:opacity-50 disabled:cursor-not-allowed
                        transition-all duration-200 ease-site
                        flex items-center gap-3
                      "
                    >
                      {offer.item_image ? (
                        <img src={offer.item_image} alt={name} className="w-7 h-7 rounded-full object-cover shrink-0" />
                      ) : (
                        <span className="w-7 h-7 rounded-full bg-white/10 shrink-0" />
                      )}
                      <span className="min-w-0 flex-1 break-words">
                        {deliveringId === offer.progress_id ? 'Передаём...' : `Передать: ${name}`}
                      </span>
                      <span className={`text-xs font-mono tabular-nums shrink-0 ${enough ? 'text-stat-energy' : 'text-site-red'}`}>
                        {held} из {required}
                      </span>
                    </button>
                  </div>
                );
              })}
            </div>
          )}

          {/* Action button */}
          {hasAction && characterId && (
            <div className={`transition-opacity duration-300 ease-in-out delay-75 ${fadeIn ? 'opacity-100' : 'opacity-0'}`}>
              <button
                type="button"
                onClick={handleAction}
                disabled={actionProcessing || claimed}
                className="
                  w-full text-left px-4 py-3 rounded-card
                  border border-stat-energy/50 bg-stat-energy/10
                  text-stat-energy text-sm sm:text-base font-medium
                  hover:bg-stat-energy/20 hover:border-stat-energy/70
                  disabled:opacity-50 disabled:cursor-not-allowed
                  transition-all duration-200 ease-site
                  flex items-center gap-2
                "
              >
                <svg xmlns="http://www.w3.org/2000/svg" className="w-5 h-5 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                  <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                </svg>
                <span className="min-w-0 break-words">
                  {actionProcessing ? 'Выполнение...' : claimed ? 'Уже получено' : actionLabel(currentNode)}
                </span>
              </button>
            </div>
          )}

          {/* Player options */}
          <div
            className={`
              flex flex-col gap-2 transition-opacity duration-300 ease-in-out delay-100
              ${fadeIn ? 'opacity-100' : 'opacity-0'}
            `}
          >
            {isEnd ? (
              <button
                type="button"
                onClick={onClose}
                className="
                  w-full text-left px-4 py-3 rounded-card
                  border border-gold/40 bg-transparent
                  text-gold text-sm sm:text-base font-medium
                  hover:bg-gold/10 hover:border-gold/70
                  transition-all duration-200 ease-site
                "
              >
                Завершить разговор
              </button>
            ) : (
              currentNode.options.map((option) => (
                <button
                  type="button"
                  key={option.id}
                  onClick={() => handleChooseOption(option)}
                  disabled={choosing || actionProcessing}
                  className="
                    w-full text-left px-4 py-3 rounded-card
                    border border-white/20 bg-white/[0.03]
                    text-white/80 text-sm sm:text-base break-words
                    hover:bg-white/10 hover:border-white/40 hover:text-white
                    disabled:opacity-50 disabled:cursor-not-allowed
                    transition-all duration-200 ease-site
                  "
                >
                  {option.text}
                </button>
              ))
            )}
          </div>
        </div>
      ) : null}
    </ModalShell>
  );
};

export default NpcDialogueModal;
