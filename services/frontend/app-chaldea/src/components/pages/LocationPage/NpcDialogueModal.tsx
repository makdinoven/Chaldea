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
import QuestRewardChips from '../../CommonComponents/QuestRewardChips';
import useQuestTurnIn from '../../ProfilePage/QuestsTab/useQuestTurnIn';
import {
  DIALOGUE_CHOICE_STALE_MESSAGES,
  QUEST_UPDATED_EVENT,
  type DialogueOptionView,
  type TurnInOffer,
} from '../../../types/quests';
import { useLocationInteraction } from './LocationInteractionContext';

/* ── Types ── */

/** FEAT-220: an answer may come locked («Нужно: …») — shown, but not clickable */
type DialogueOption = DialogueOptionView;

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
  /** FEAT-219: quests the own character hands in at this NPC (GET only) */
  turn_ins?: TurnInOffer[];
  /** FEAT-257: GET dialogue only — the conversation about the newest decision can be continued */
  after_choice?: { quest_title: string } | null;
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
  /** FEAT-257: a decision was put into the composer — the parent closes every NPC window */
  onChoicePicked?: () => void;
}

/** FEAT-257: 409 of an action whose node is no longer reachable — the conversation starts over */
const NODE_UNREACHABLE_MESSAGE = 'Разговор изменился';

/** One-off gifts: after a success (or «already received») the button stays disabled. */
const ONCE_ACTIONS = new Set(['give_item', 'give_gold', 'give_xp']);

/** FEAT-220: the server's `detail` of a failed request (to recognise a stale choice) */
const errorDetail = (err: unknown): string => {
  if (!axios.isAxiosError(err)) return '';
  const detail = (err.response?.data as { detail?: unknown } | undefined)?.detail;
  return typeof detail === 'string' ? detail : '';
};

/**
 * FEAT-220: the open node is stale after the choice — 409 «Выбор уже сделан» / «Задание не взято»,
 * 403 «Этот ответ сейчас недоступен[ — Нужно: …]» (the gate's 403 is not stale: the root would fail too).
 */
const isStaleChoice = (err: unknown): boolean => {
  if (!axios.isAxiosError(err)) return false;
  const status = err.response?.status;
  const detail = errorDetail(err);
  if (status === 409) return true;
  return status === 403 && DIALOGUE_CHOICE_STALE_MESSAGES.some((m) => detail.startsWith(m));
};

const num = (data: Record<string, unknown> | null, key: string): number | null => {
  const v = data?.[key];
  return typeof v === 'number' && Number.isFinite(v) ? v : null;
};

/* ── Component ── */

const NpcDialogueModal = ({ npcId, npcName, npcAvatar, onClose, onOpenShop, onChoicePicked }: NpcDialogueModalProps) => {
  const [currentNode, setCurrentNode] = useState<DialogueNode | null>(null);
  const [deliveries, setDeliveries] = useState<DeliveryOffer[]>([]);
  const [turnIns, setTurnIns] = useState<TurnInOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [choosing, setChoosing] = useState(false);
  const [fadeIn, setFadeIn] = useState(false);
  const [actionProcessing, setActionProcessing] = useState(false);
  const [deliveringId, setDeliveringId] = useState<number | null>(null);
  // nodes whose one-off gift is already taken (this session)
  const [claimedNodes, setClaimedNodes] = useState<Set<number>>(new Set());
  // FEAT-257: «Продолжить разговор о решении»
  const [resuming, setResuming] = useState(false);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const { pickQuestChoice } = useLocationInteraction();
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
      setTurnIns(Array.isArray(res.data.turn_ins) ? res.data.turn_ins : []);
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

  /** FEAT-257: an answer that moves a quest goes into the composer; the post applies it, never `choose` */
  const handlePickDecision = (option: DialogueOption) => {
    if (!option.option_key || !option.quest_id) {
      toast.error('Не удалось подготовить решение — начните разговор заново');
      void startDialogue();
      return;
    }
    if (!pickQuestChoice) {
      toast.error('Решение принимается в посте — откройте страницу локации');
      return;
    }
    const picked = pickQuestChoice({
      npcId,
      npcName,
      questId: option.quest_id,
      questTitle: option.quest_title ?? 'без названия',
      optionKey: option.option_key,
      text: option.text,
    });
    if (!picked) return; // the reason is already shown
    if (onChoicePicked) onChoicePicked();
    else onClose();
  };

  /** FEAT-257: the NPC's answer to the newest decision, word for word, with its answers and action */
  const handleResume = async () => {
    if (!characterId || resuming) return;
    setResuming(true);
    setResumeError(null);
    try {
      const res = await axios.get<DialogueNode>(`${BASE_URL}/locations/npcs/${npcId}/dialogue/after-choice`, {
        params: { character_id: characterId },
      });
      setCurrentNode(res.data);
    } catch (err) {
      setResumeError(apiErrorMessage(err, 'Не удалось продолжить разговор о решении'));
    } finally {
      setResuming(false);
    }
  };

  const handleChooseOption = async (option: DialogueOption) => {
    if (!currentNode || choosing || option.locked) return;
    if (option.by_post) {
      handlePickDecision(option);
      return;
    }
    setChoosing(true);
    setFadeIn(false);

    try {
      const res = await axios.post<DialogueNode>(
        `${BASE_URL}/locations/npcs/${npcId}/dialogue/${currentNode.id}/choose`,
        // FEAT-198 / FEAT-220: the character is always sent when there is one — the server checks ownership,
        // the activity lock, the answer's conditions and applies its quest branch for this character.
        characterId ? { option_id: option.id, character_id: characterId } : { option_id: option.id },
      );
      setTimeout(() => {
        setCurrentNode(res.data);
        setFadeIn(true);
        setChoosing(false);
      }, 200);
    } catch (err) {
      // 400 «Выберите персонажа», 403 gate / «Этот ответ сейчас недоступен — Нужно: …»,
      // 409 «Выбор уже сделан» / «Задание не взято» — as the server says
      toast.error(apiErrorMessage(err, 'Ошибка при выборе ответа'));
      setChoosing(false);
      if (isStaleChoice(err)) {
        // the node is stale (the choice was made elsewhere / the quest changed) — start over from the root
        setFadeIn(false);
        void startDialogue();
        // the quest may have moved meanwhile — let an open journal catch up
        window.dispatchEvent(
          new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId ?? undefined } }),
        );
      } else {
        setFadeIn(true);
      }
    }
  };

  // FEAT-219: turn-in at this NPC (reward choice first when the quest has variants)
  const reloadTurnIns = useCallback(async () => {
    if (!characterId) return;
    try {
      const res = await axios.get<TurnInOffer[]>(`${BASE_URL}/locations/npcs/${npcId}/turn-ins`, {
        params: { character_id: characterId },
      });
      setTurnIns(Array.isArray(res.data) ? res.data : []);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось обновить список заданий для сдачи'));
    }
  }, [npcId, characterId]);

  const { startTurnIn, turningInId, modal: rewardChoiceModal } = useQuestTurnIn({
    characterId,
    onSuccess: async (target) => {
      setTurnIns((prev) => prev.filter((o) => o.quest_id !== target.questId));
      await reloadTurnIns();
    },
    onError: reloadTurnIns,
  });

  const handleTurnIn = (offer: TurnInOffer) =>
    startTurnIn({
      questId: offer.quest_id,
      title: offer.title,
      npcId,
      rewardCurrency: offer.reward_currency,
      rewardExp: offer.reward_exp,
      rewardItems: offer.reward_items ?? [],
      rewardOptions: offer.reward_options ?? [],
      endingTitle: offer.ending ? offer.ending.title : null,
    });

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
      // FEAT-257: the node left the conversation (tree saved, quest moved) — nothing was given
      if (errorDetail(err).startsWith(NODE_UNREACHABLE_MESSAGE)) {
        setFadeIn(false);
        void startDialogue();
      } else if (
        // 409 «Вы уже получили это» → the gift button stays disabled
        ONCE_ACTIONS.has(actionType) &&
        axios.isAxiosError(err) &&
        err.response?.status === 409
      ) {
        markClaimed(currentNode.id);
      }
      toast.error(apiErrorMessage(err, 'Не удалось выполнить действие'));
    } finally {
      setActionProcessing(false);
    }
  };

  /** Only the offers are re-read: the conversation stays where it is. */
  const reloadDeliveries = async () => {
    if (!characterId) return;
    try {
      const res = await axios.get<DialogueNode>(`${BASE_URL}/locations/npcs/${npcId}/dialogue`, {
        params: { character_id: characterId },
      });
      setDeliveries(Array.isArray(res.data.deliveries) ? res.data.deliveries : []);
    } catch (err) {
      toast.error(`Не удалось обновить список передач: ${apiErrorMessage(err, 'ошибка сервера')}`);
    }
  };

  const notifyQuestUpdated = () =>
    window.dispatchEvent(
      new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId ?? undefined } }),
    );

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
      notifyQuestUpdated(); // FEAT-259: the «Передать» chip of the composer goes too
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось передать предмет'));
      // 400 — the bag has changed; 409 — already handed over, or a party member is busy with it:
      // the server knows which offers are left
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status === 400 || status === 409) {
        await reloadDeliveries();
        notifyQuestUpdated();
      }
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

          {/* FEAT-219: quests handed in at this NPC */}
          {characterId && turnIns.length > 0 && (
            <div className={`flex flex-col gap-2 transition-opacity duration-300 ease-in-out ${fadeIn ? 'opacity-100' : 'opacity-0'}`}>
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Сдача заданий</span>
              {turnIns.map((offer) => (
                <div key={offer.character_quest_id} className="flex flex-col gap-1">
                  <button
                    type="button"
                    onClick={() => handleTurnIn(offer)}
                    disabled={!offer.ready || turningInId !== null}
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
                    <span className="min-w-0 flex-1 break-words">
                      {turningInId === offer.quest_id ? 'Сдаём...' : `Сдать: «${offer.title}»`}
                    </span>
                    {offer.reward_options?.length > 0 && offer.ready && (
                      <span className="text-[11px] text-gold/80 shrink-0 hidden sm:inline">награда на выбор</span>
                    )}
                  </button>
                  {/* FEAT-220: the ending and the totals it pays (bonus included) */}
                  {offer.ending?.title && (
                    <span className="text-xs text-gold-light break-words pl-1">Концовка: «{offer.ending.title}»</span>
                  )}
                  {offer.ready && (
                    <QuestRewardChips
                      currency={offer.reward_currency}
                      exp={offer.reward_exp}
                      items={offer.reward_items}
                      titles={offer.reward_titles}
                      className="pl-1"
                    />
                  )}
                  {!offer.ready && (
                    <span className="text-xs text-site-red/90 break-words pl-1">
                      Не готово: {offer.missing.length > 0 ? offer.missing.join('; ') : 'не все задачи выполнены'}
                    </span>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* FEAT-257: back to the answer the last decision brought */}
          {characterId && currentNode.after_choice && (
            <div className={`flex flex-col gap-1 transition-opacity duration-300 ease-in-out ${fadeIn ? 'opacity-100' : 'opacity-0'}`}>
              <button
                type="button"
                onClick={() => void handleResume()}
                disabled={resuming || choosing}
                className="
                  w-full text-left px-4 py-3 rounded-card
                  border border-site-blue/40 bg-site-blue/[0.07]
                  text-site-blue text-sm sm:text-base font-medium
                  hover:bg-site-blue/[0.14] hover:border-site-blue/70
                  disabled:opacity-50 disabled:cursor-not-allowed
                  transition-all duration-200 ease-site break-words
                "
              >
                {resuming ? 'Вспоминаем разговор…' : 'Продолжить разговор о решении'}
                {currentNode.after_choice.quest_title && (
                  <span className="block text-xs text-white/50 font-normal break-words">
                    Задание «{currentNode.after_choice.quest_title}»
                  </span>
                )}
              </button>
              {resumeError && (
                <span role="alert" className="flex flex-wrap items-center gap-x-2 text-xs text-site-red break-words pl-1">
                  <span className="min-w-0 break-words">{resumeError}</span>
                  <button
                    type="button"
                    onClick={() => void handleResume()}
                    className="min-h-[32px] text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
                  >
                    Повторить
                  </button>
                </span>
              )}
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
              currentNode.options.map((option) =>
                option.locked ? (
                  // FEAT-220: an answer whose conditions are unmet, shown with a lock and «Нужно: …»
                  <button
                    type="button"
                    key={option.id}
                    disabled
                    aria-disabled
                    title={option.locked_reason ?? undefined}
                    className="
                      w-full text-left px-4 py-3 rounded-card
                      border border-white/10 bg-white/[0.02]
                      text-white/45 text-sm sm:text-base
                      cursor-not-allowed flex items-start gap-2.5
                    "
                  >
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 shrink-0 mt-0.5 text-white/40" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2} aria-hidden>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                    </svg>
                    <span className="flex flex-col gap-0.5 min-w-0">
                      <span className="break-words">{option.text}</span>
                      {option.locked_reason && (
                        <span className="text-xs text-site-red/80 break-words">{option.locked_reason}</span>
                      )}
                    </span>
                  </button>
                ) : (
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
                    {option.by_post ? '⚖ ' : ''}
                    {option.text}
                    {option.by_post && (
                      <span className="block text-xs text-gold/80 break-words">
                        Решение{option.quest_title ? ` по заданию «${option.quest_title}»` : ''} — принимается постом
                      </span>
                    )}
                  </button>
                ),
              )
            )}
          </div>
        </div>
      ) : null}
      {rewardChoiceModal}
    </ModalShell>
  );
};

export default NpcDialogueModal;
