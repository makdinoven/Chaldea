import { useCallback, useEffect, useState } from 'react';
import QuestRequirementText from '../../CommonComponents/QuestRequirementText';
import axios from 'axios';
import toast from 'react-hot-toast';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import { fetchNpcTalkState } from '../../../api/npcAi';
import type { TalkStateOffer } from '../../../types/npcAi';
import { useAppSelector } from '../../../redux/store';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import QuestRewardChips, { QuestShadowChip, QuestTitleChips } from '../../CommonComponents/QuestRewardChips';
import WorldQuestBadge from '../../CommonComponents/WorldQuestBadge';
import QuestCourierLines from '../../CommonComponents/QuestCourierLines';
import { QuestCardSteps } from '../../CommonComponents/QuestSteps';
import QuestRotationHint from '../../CommonComponents/QuestRotationHint';
import QuestRepeatDeadlineHint from '../../CommonComponents/QuestRepeatDeadlineHint';
import useQuestTurnIn from '../../ProfilePage/QuestsTab/useQuestTurnIn';
import { AlertTriangle, Hourglass, Lock, RotateCcw, Users, XCircle } from 'lucide-react';
import { type PartyAcceptOutcome, QuestPartyConfirmModal, QuestPartyResultModal } from './QuestPartyDialogs';
import {
  type QuestAcceptResponse,
  type QuestCardObjective,
  type QuestCourierInfo,
  type QuestFailConditionView,
  type QuestPlayerStatus,
  type QuestPoolRotation,
  type QuestRequirement,
  type QuestRewardTitle,
  type QuestStagePath,
  type QuestTurnInMode,
  type RewardOption,
  type TurnInOffer,
  QUEST_UPDATED_EVENT,
  acceptIssuedMessage,
  formatMinutes,
  formatServerDateTime,
} from '../../../types/quests';

/* ── Types ── */

interface QuestRewardItem {
  item_id: number;
  item_name?: string | null;
  item_image?: string | null;
  quantity: number;
}

interface Quest extends QuestCourierInfo {
  id: number;
  title: string;
  description: string;
  quest_type: string;
  min_level: number;
  reward_currency: number;
  reward_exp: number;
  reward_items: QuestRewardItem[];
  is_active: boolean;
  /** FEAT-221: + cooldown (retake after `available_again_at`) and failed_final (closed for good) */
  player_status: QuestPlayerStatus;
  /* FEAT-197: minimum region reputation tier (code) and why the quest cannot be taken now. */
  min_reputation_tier?: string | null;
  locked_reason?: string | null;
  /** FEAT-218 (R11): a daily quest done today — when it can be taken again (UTC midnight) */
  available_again_at?: string | null;
  /** FEAT-219: what taking the quest needs (met / not met); locked = available + locked_reason */
  requirements?: QuestRequirement[];
  turn_in_mode?: QuestTurnInMode;
  turn_in_npc_id?: number | null;
  turn_in_npc_name?: string | null;
  reward_options?: RewardOption[];
  /** the first stage's objectives (all of them for a stageless quest) */
  objectives?: QuestCardObjective[];
  /** FEAT-220: a staged quest; FEAT-258: its path up to the first fork, null = hidden */
  has_stages?: boolean;
  stage_path?: QuestStagePath | null;
  /** FEAT-221: time limit, retake rule, party flag and quest-level fail conditions */
  time_limit_minutes?: number | null;
  retry_cooldown_minutes?: number | null;
  fail_is_final?: boolean;
  is_party?: boolean;
  fail_conditions?: QuestFailConditionView[];
  /** FEAT-227: a world quest — the first to turn it in wins */
  is_world?: boolean;
  /** FEAT-228: the quest-level «тень» (an ending's own value stays a surprise) */
  reward_shadow?: number;
  /** FEAT-233: the quest-level title (an ending's own title stays a surprise) */
  reward_titles?: QuestRewardTitle[];
  /** FEAT-230: part of the NPC's rotating pool */
  rotates?: QuestPoolRotation | null;
}

/** Small info chip of a quest card (FEAT-221) */
const chipClass = (tone: 'blue' | 'gold' | 'red' | 'epic'): string =>
  `inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[10px] sm:text-xs font-medium shrink-0 self-start ${
    {
      blue: 'bg-site-blue/15 text-site-blue',
      gold: 'bg-gold/15 text-gold',
      red: 'bg-site-red/15 text-site-red',
      epic: 'bg-rarity-epic/15 text-rarity-epic',
    }[tone]
  }`;

interface NpcQuestsModalProps {
  npcId: number;
  npcName: string;
  npcAvatar: string | null;
  onClose: () => void;
}

const QUEST_TYPE_LABELS: Record<string, string> = {
  standard: 'Обычный',
  daily: 'Ежедневный',
  repeatable: 'Повторяемый',
  // FEAT-227
  weekly: 'Еженедельный',
};

/** The server's naive datetimes are UTC: without a zone suffix the browser would read them as local. */
const parseServerTime = (iso: string): Date => new Date(/([zZ]|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`);

const formatAvailableAgain = (iso: string): string | null => {
  const d = parseServerTime(iso);
  if (Number.isNaN(d.getTime())) return null;
  return d.toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
};

/* ── Component ── */

const NpcQuestsModal = ({ npcId, npcName, npcAvatar, onClose }: NpcQuestsModalProps) => {
  const [quests, setQuests] = useState<Quest[]>([]);
  const [loading, setLoading] = useState(true);
  const [accepting, setAccepting] = useState<number | null>(null);
  const [dialogueQuestIds, setDialogueQuestIds] = useState<Set<number>>(new Set());
  const [turnIns, setTurnIns] = useState<TurnInOffer[]>([]);
  /** FEAT-257: which quests the NPC gives now — `single` = only the one he named in his reply */
  const [offer, setOffer] = useState<TalkStateOffer | null>(null);
  const [questsError, setQuestsError] = useState<string | null>(null);
  const [offerError, setOfferError] = useState<string | null>(null);
  // FEAT-221: a party quest asks first, then shows who joined and who was skipped
  const [partyConfirm, setPartyConfirm] = useState<Quest | null>(null);
  const [partyResult, setPartyResult] = useState<PartyAcceptOutcome | null>(null);
  const character = useAppSelector((state) => state.user.character);
  const characterId = character?.id ?? null;

  const fetchData = useCallback(async () => {
    try {
      const [questsRes, dqRes, turnInsRes, talkRes] = await Promise.allSettled([
        axios.get<Quest[]>(`${BASE_URL}/locations/npcs/${npcId}/quests`, {
          params: characterId ? { character_id: characterId } : {},
        }),
        axios.get<number[]>(`${BASE_URL}/locations/npcs/${npcId}/dialogue-quest-ids`),
        // FEAT-219: the character's quests handed in at this NPC
        characterId
          ? axios.get<TurnInOffer[]>(`${BASE_URL}/locations/npcs/${npcId}/turn-ins`, {
              params: { character_id: characterId },
            })
          : Promise.resolve({ data: [] as TurnInOffer[] }),
        characterId ? fetchNpcTalkState(npcId, characterId) : Promise.resolve(null),
      ]);

      if (questsRes.status === 'fulfilled') {
        setQuests(questsRes.value.data);
        setQuestsError(null);
      } else {
        setQuestsError(apiErrorMessage(questsRes.reason, 'ошибка сервера'));
      }

      if (talkRes.status === 'fulfilled') {
        setOffer(talkRes.value?.offer ?? null);
        setOfferError(null);
      } else {
        setOffer(null);
        setOfferError(apiErrorMessage(talkRes.reason, 'ошибка сервера'));
      }

      if (dqRes.status === 'fulfilled') {
        setDialogueQuestIds(new Set(dqRes.value.data));
      } else {
        toast.error(apiErrorMessage(dqRes.reason, 'Не удалось узнать, какие задания выдаются в диалоге'));
      }

      if (turnInsRes.status === 'fulfilled') {
        setTurnIns(Array.isArray(turnInsRes.value.data) ? turnInsRes.value.data : []);
      } else {
        toast.error(apiErrorMessage(turnInsRes.reason, 'Не удалось узнать, какие задания можно сдать'));
      }
    } finally {
      setLoading(false);
    }
  }, [npcId, characterId]);

  useEffect(() => {
    void fetchData();
  }, [fetchData]);

  const { startTurnIn, turningInId, modal: rewardChoiceModal } = useQuestTurnIn({
    characterId,
    onSuccess: async (target) => {
      setTurnIns((prev) => prev.filter((o) => o.quest_id !== target.questId));
      await fetchData();
    },
    onError: async () => {
      await fetchData();
    },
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

  const handleAccept = async (quest: Quest) => {
    if (!characterId) {
      toast.error('Персонаж не найден');
      return;
    }
    const questId = quest.id;
    setAccepting(questId);
    try {
      const res = await axios.post<QuestAcceptResponse>(`${BASE_URL}/locations/quests/${questId}/accept`, {
        character_id: characterId,
      });
      setPartyConfirm(null);
      const party = res.data?.party ?? null;
      if (party) {
        // FEAT-221: who got the quest and who was skipped (and why)
        setPartyResult({ title: quest.title, party });
        toast.success('Групповое задание принято!');
      } else {
        toast.success('Задание принято!');
      }
      const issued = res.data ? acceptIssuedMessage(res.data) : null; // FEAT-229: «Получено: …»
      if (issued) toast(issued, { duration: 7000 });
      // The taken quest stays in the window («Задание принято»), as the server lists it; the refetch below also
      // brings the new offer / hint of an AI NPC and the turn-in block
      setQuests((prev) =>
        prev.map((q) => (q.id === questId ? { ...q, player_status: 'active' as const, locked_reason: null } : q)),
      );
      void fetchData();
      window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
    } catch (err) {
      // FEAT-197: a reputation gate answers 403 «Нужна репутация: X» — shown as is.
      // FEAT-221: 400 cooldown / final failure / «нужен отряд хотя бы из двух участников…», 403 not the leader.
      toast.error(apiErrorMessage(err, 'Не удалось принять задание'), { duration: 7000 });
      setPartyConfirm(null);
      void fetchData();
    } finally {
      setAccepting(null);
    }
  };

  const startAccept = (quest: Quest) => {
    if (quest.is_party) setPartyConfirm(quest);
    else void handleAccept(quest);
  };

  return (
    <ModalShell
      open
      onClose={onClose}
      title="Задания"
      size="lg"
      icon={
        <div className="gold-outline relative w-9 h-9 rounded-full overflow-hidden bg-black/40 shrink-0">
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
      <p className="text-white/50 text-xs sm:text-sm mb-4">{npcName}</p>
      {/* FEAT-219: quests the character hands in at this NPC */}
      {!loading && characterId && turnIns.length > 0 && (
        <div className="flex flex-col gap-2 mb-5">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Сдать задание</span>
          {turnIns.map((offer) => (
            <div
              key={offer.character_quest_id}
              className={`flex flex-col gap-2.5 p-3 sm:p-4 rounded-card border ${
                offer.ready ? 'border-stat-energy/40 bg-stat-energy/[0.05]' : 'border-white/10 bg-black/40'
              }`}
            >
              <h3 className="text-white font-medium text-sm sm:text-base break-words">{offer.title}</h3>
              {/* FEAT-220: the ending (its bonus is in the totals below) */}
              {offer.ending?.title && (
                <span className="text-xs text-gold-light break-words">Концовка: «{offer.ending.title}»</span>
              )}
              <QuestRewardChips
                currency={offer.reward_currency}
                exp={offer.reward_exp}
                items={offer.reward_items}
                titles={offer.reward_titles}
              />
              {offer.reward_options?.length > 0 && (
                <span className="text-xs text-gold/80">
                  + награда на выбор ({offer.reward_options.length} вар.)
                </span>
              )}
              {offer.ready ? (
                <button
                  type="button"
                  onClick={() => handleTurnIn(offer)}
                  disabled={turningInId !== null}
                  className="w-full px-4 py-2.5 rounded-card border border-stat-energy/50 bg-stat-energy/10 text-stat-energy text-sm font-medium uppercase tracking-wide hover:bg-stat-energy/20 hover:border-stat-energy/70 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 flex items-center justify-center gap-2"
                >
                  {turningInId === offer.quest_id ? (
                    <div className="w-4 h-4 border-2 border-stat-energy/30 border-t-stat-energy rounded-full animate-spin" />
                  ) : (
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  )}
                  Сдать
                </button>
              ) : (
                <div className="flex flex-col gap-1 text-xs">
                  <span className="text-white/60">Не готово:</span>
                  <ul className="flex flex-col gap-0.5 pl-3">
                    {(offer.missing.length > 0 ? offer.missing : ['не все задачи выполнены']).map((m, idx) => (
                      <li key={idx} className="text-site-red/90 break-words list-disc">{m}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ))}
        </div>
      )}

      <div className="space-y-3">
        {!loading && <QuestRotationHint quests={quests} />}
        {/* FEAT-257: an NPC who answers by himself gives one quest at a time */}
        {!loading && offer?.mode === 'single' && (offer.pending || offer.quest_id !== null || (offer.hint && quests.length + turnIns.length > 0)) && (
          <p className="px-3 py-2 rounded-[10px] border border-site-blue/30 bg-site-blue/[0.06] text-xs text-white/70 break-words">
            {offer.pending
              ? 'Житель ещё обдумывает ответ на ваш пост — предложение может измениться.'
              : offer.quest_id !== null
                ? 'Житель предлагает одно дело за раз. Нужна другая работа — спросите о ней в новом посте.'
                : offer.hint}
          </p>
        )}
        {!loading &&
          [
            questsError && `Не удалось загрузить задания: ${questsError}`,
            offerError && `Не удалось узнать, что предлагает житель: ${offerError}`,
          ]
            .filter((message): message is string => Boolean(message))
            .map((message) => (
              <p key={message} role="alert" className="flex flex-wrap items-center gap-x-2 text-sm text-site-red break-words">
                <span className="min-w-0 break-words">{message}</span>
                <button
                  type="button"
                  onClick={() => void fetchData()}
                  className="min-h-[32px] text-xs text-site-blue hover:text-white transition-colors duration-200 ease-site underline underline-offset-2"
                >
                  Повторить
                </button>
              </p>
            ))}
        {loading ? (
          <div className="flex items-center justify-center py-12">
            <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
          </div>
        ) : questsError ? null : quests.length === 0 && turnIns.length === 0 ? (
          <p className="text-center text-white/50 text-sm py-8 break-words">
            {offer?.hint ?? 'Нет доступных заданий'}
          </p>
        ) : (
          quests.map((quest) => {
            // FEAT-197: a reputation-gated quest stays visible, greyed, with the reason instead of «Принять».
            const lockedReason = quest.player_status === 'available' ? quest.locked_reason : null;
            // FEAT-219: unmet requirements get their own list; the button then just says it is locked
            const hasUnmet = (quest.requirements ?? []).some((r) => !r.met);
            const lockedButtonText =
              lockedReason && hasUnmet && lockedReason.startsWith('Нужно:') ? 'Пока нельзя взять' : lockedReason;
            return (
            <div
              key={quest.id}
              className={`bg-black/50 rounded-card p-4 border transition-colors ${
                lockedReason ? 'border-white/10' : 'border-gold/20 hover:border-gold/40'
              }`}
            >
              <div className={lockedReason ? 'opacity-60' : ''}>
              {/* Title + type badge */}
              <div className="flex flex-col sm:flex-row sm:items-center gap-2 mb-2">
                <h3 className="text-white font-medium text-sm sm:text-base">
                  {quest.title}
                </h3>
                <span className="px-2 py-0.5 rounded-full bg-gold/20 text-gold text-[10px] sm:text-xs font-medium uppercase shrink-0 self-start">
                  {QUEST_TYPE_LABELS[quest.quest_type] || quest.quest_type}
                </span>
                {quest.is_world && <WorldQuestBadge className="self-start" />}
                {quest.has_stages && (
                  <span className="px-2 py-0.5 rounded-full bg-site-blue/15 text-site-blue text-[10px] sm:text-xs font-medium uppercase shrink-0 self-start">
                    Многоэтапное задание
                  </span>
                )}
              </div>

              {/* FEAT-221: time limit, party, retake rule */}
              {(quest.time_limit_minutes || quest.is_party || quest.fail_is_final || (quest.retry_cooldown_minutes ?? 0) > 0) && (
                <div className="flex flex-wrap gap-1.5 mb-2">
                  {quest.time_limit_minutes ? (
                    <span className={chipClass('blue')} title="Время на выполнение — с момента взятия">
                      <Hourglass size={11} strokeWidth={2} className="shrink-0" />
                      Лимит: {formatMinutes(quest.time_limit_minutes)}
                    </span>
                  ) : null}
                  {quest.is_party && (
                    <span className={chipClass('epic')} title="Берёт лидер отряда, прогресс общий, награда каждому">
                      <Users size={11} strokeWidth={2} className="shrink-0" />
                      Групповое
                    </span>
                  )}
                  {quest.fail_is_final ? (
                    <span className={chipClass('red')} title="После провала задание взять снова нельзя">
                      <Lock size={11} strokeWidth={2} className="shrink-0" />
                      Провал окончательный
                    </span>
                  ) : (quest.retry_cooldown_minutes ?? 0) > 0 ? (
                    <span className={chipClass('gold')} title="Через сколько можно взять снова после провала">
                      <RotateCcw size={11} strokeWidth={2} className="shrink-0" />
                      Провал — снова через {formatMinutes(quest.retry_cooldown_minutes ?? 0)}
                    </span>
                  ) : null}
                </div>
              )}

              {/* FEAT-242: a daily / weekly quest has a deadline counted from the take */}
              <QuestRepeatDeadlineHint quest={quest} className="mb-2" />

              {/* Description */}
              <p className="text-white/70 text-xs sm:text-sm mb-3 leading-relaxed">
                {quest.description}
              </p>

              {/* Min level (FEAT-219: the requirements list below covers it) */}
              {quest.min_level > 1 && !(quest.requirements?.length) && (
                <p className="text-white/40 text-xs mb-2">
                  Мин. уровень: {quest.min_level}
                </p>
              )}

              {/* FEAT-258: what is ahead */}
              <QuestCardSteps quest={quest} className="mb-3" />

              {/* Rewards */}
              <div className="flex flex-wrap items-center gap-3 mb-3">
                <span className="text-white/50 text-xs uppercase font-medium">Награда:</span>
                {quest.reward_currency > 0 && (
                  <span className="flex items-center gap-1 text-xs">
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 text-yellow-400" fill="currentColor" viewBox="0 0 20 20">
                      <circle cx="10" cy="10" r="8" />
                    </svg>
                    <span className="text-yellow-300 font-medium">{quest.reward_currency}</span>
                  </span>
                )}
                {quest.reward_exp > 0 && (
                  <span className="flex items-center gap-1 text-xs">
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 text-site-blue" fill="currentColor" viewBox="0 0 20 20">
                      <path d="M10 2l2.5 5.5L18 8.5l-4 4 1 5.5L10 15l-5 3 1-5.5-4-4 5.5-1z" />
                    </svg>
                    <span className="text-site-blue font-medium">{quest.reward_exp} XP</span>
                  </span>
                )}
                {quest.reward_items?.map((ri) => (
                  <span key={ri.item_id} className="flex items-center gap-1 text-xs">
                    {ri.item_image ? (
                      <img src={ri.item_image} alt={ri.item_name} className="w-5 h-5 rounded-full object-cover" />
                    ) : (
                      <span className="w-5 h-5 rounded-full bg-white/10 flex items-center justify-center text-[8px] text-white/30">?</span>
                    )}
                    <span className="text-white/80">{ri.item_name || `Предмет #${ri.item_id}`} x{ri.quantity}</span>
                  </span>
                ))}
                <QuestTitleChips titles={quest.reward_titles} />
                <QuestShadowChip amount={quest.reward_shadow ?? 0} />
              </div>

              {/* FEAT-219: reward variants */}
              {(quest.reward_options?.length ?? 0) > 0 && (
                <div className="flex flex-col gap-1.5 mb-3">
                  <span className="text-white/50 text-xs uppercase font-medium">Награда на выбор (одна):</span>
                  {quest.reward_options!.map((opt, idx) => (
                    <div key={opt.id} className="flex flex-col sm:flex-row sm:items-center gap-1.5 sm:gap-3 min-w-0">
                      <span className="text-white/70 text-xs shrink-0 break-words">{opt.title || `Вариант ${idx + 1}`}</span>
                      <QuestRewardChips currency={opt.reward_currency} exp={opt.reward_exp} items={opt.reward_items} />
                    </div>
                  ))}
                </div>
              )}

              {/* FEAT-229: issued at accept + the failure penalty */}
              <div className="mb-3 empty:hidden">
                <QuestCourierLines info={quest} />
              </div>

              {/* FEAT-221: what fails the quest */}
              {(quest.fail_conditions?.length ?? 0) > 0 && (
                <div className="flex items-start gap-2 mb-3 text-xs">
                  <AlertTriangle size={14} strokeWidth={2} className="text-site-red shrink-0 mt-px" />
                  <div className="flex flex-col gap-0.5 min-w-0">
                    <span className="text-site-red">Провал, если:</span>
                    <ul className="flex flex-col gap-0.5 pl-4 list-disc marker:text-site-red/60">
                      {quest.fail_conditions!.map((fc, idx) => (
                        <li key={`${fc.kind}-${idx}`} className="text-white/70 break-words">
                          {fc.text}
                        </li>
                      ))}
                    </ul>
                  </div>
                </div>
              )}

              {/* FEAT-219: where it is handed in */}
              {quest.turn_in_mode === 'npc' && (
                <p className="text-xs text-gold-light/80 mb-3 break-words">
                  {quest.turn_in_npc_id === npcId || !quest.turn_in_npc_name
                    ? 'Сдавать: этому НПС'
                    : `Сдавать: у НПС «${quest.turn_in_npc_name}»`}
                </p>
              )}
              </div>

              {/* FEAT-219: «Нужно: …» — met lines greyed out and crossed */}
              {lockedReason && hasUnmet && (
                <div className="flex flex-col gap-1 mb-3">
                  <span className="text-white/60 text-xs uppercase font-medium">Нужно:</span>
                  <ul className="flex flex-col gap-1">
                    {quest.requirements!.map((req, idx) => (
                      <li
                        key={`${req.kind}-${idx}`}
                        className={`flex items-start gap-2 text-xs break-words ${
                          req.met ? 'text-white/35 line-through' : 'text-site-red/90'
                        }`}
                      >
                        <span className="shrink-0 mt-px" aria-hidden>{req.met ? '✓' : '✗'}</span>
                        <QuestRequirementText requirement={req} />
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Action button based on status */}
              {lockedReason ? (
                <button
                  type="button"
                  disabled
                  className="w-full px-4 py-2.5 rounded-card border border-white/15 bg-white/[0.03] text-white/60 text-xs sm:text-sm font-medium tracking-wide cursor-not-allowed flex items-center justify-center gap-2 text-center"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z" />
                  </svg>
                  <span className="break-words">{lockedButtonText}</span>
                </button>
              ) : quest.player_status === 'active' ? (
                <div className="w-full px-4 py-2.5 rounded-card border border-site-blue/50 bg-site-blue/10 text-site-blue text-sm font-medium uppercase tracking-wide flex items-center justify-center gap-2">
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M12 8v4l3 3m6-3a9 9 0 11-18 0 9 9 0 0118 0z" />
                  </svg>
                  Задание принято
                </div>
              ) : quest.player_status === 'completed' ? (
                <div className="w-full px-4 py-2.5 rounded-card border border-stat-energy/50 bg-stat-energy/10 text-stat-energy text-sm font-medium tracking-wide flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 text-center">
                  <span className="flex items-center gap-2 uppercase">
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4 shrink-0" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                    Задание выполнено
                  </span>
                  {/* FEAT-218: a daily quest returns after the UTC day ends */}
                  {quest.available_again_at && formatAvailableAgain(quest.available_again_at) && (
                    <span className="text-xs text-white/60 normal-case">
                      доступно снова {formatAvailableAgain(quest.available_again_at)}
                    </span>
                  )}
                </div>
              ) : quest.player_status === 'failed_final' ? (
                <div className="w-full px-4 py-2.5 rounded-card border border-site-red/40 bg-site-red/[0.08] text-site-red text-sm font-medium tracking-wide flex items-center justify-center gap-2 text-center">
                  <XCircle size={16} strokeWidth={2} className="shrink-0" />
                  <span className="uppercase">Провалено — закрыто навсегда</span>
                </div>
              ) : quest.player_status === 'cooldown' ? (
                <div className="w-full px-4 py-2.5 rounded-card border border-gold/30 bg-gold/[0.06] text-gold text-sm font-medium tracking-wide flex flex-col sm:flex-row items-center justify-center gap-1 sm:gap-2 text-center">
                  <span className="flex items-center gap-2 uppercase">
                    <Lock size={16} strokeWidth={2} className="shrink-0" />
                    Задание провалено
                  </span>
                  <span className="text-xs text-white/65 normal-case">
                    {formatServerDateTime(quest.available_again_at)
                      ? `Можно взять снова: ${formatServerDateTime(quest.available_again_at)}`
                      : 'Скоро можно будет взять снова'}
                  </span>
                </div>
              ) : dialogueQuestIds.has(quest.id) ? (
                <button
                  disabled
                  className="w-full px-4 py-2.5 rounded-card border border-red-500/50 bg-red-900/20 text-red-400 text-sm font-medium uppercase tracking-wide cursor-not-allowed opacity-80 flex items-center justify-center gap-2"
                >
                  <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                    <path strokeLinecap="round" strokeLinejoin="round" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
                  </svg>
                  Можно взять в диалоге
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => startAccept(quest)}
                  disabled={accepting === quest.id}
                  className="w-full px-4 py-2.5 rounded-card border border-gold/50 bg-gold/10 text-gold text-sm font-medium uppercase tracking-wide hover:bg-gold/20 hover:border-gold/80 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 flex items-center justify-center gap-2"
                >
                  {accepting === quest.id ? (
                    <div className="w-4 h-4 border-2 border-gold/30 border-t-gold rounded-full animate-spin" />
                  ) : (
                    <svg xmlns="http://www.w3.org/2000/svg" className="w-4 h-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                      <path strokeLinecap="round" strokeLinejoin="round" d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
                    </svg>
                  )}
                  {quest.is_party ? 'Взять для отряда' : 'Принять задание'}
                </button>
              )}
            </div>
            );
          })
        )}
      </div>
      {rewardChoiceModal}

      {/* FEAT-221: party quest — confirm first, then who joined and who was skipped */}
      <QuestPartyConfirmModal
        quest={partyConfirm}
        busy={accepting !== null}
        onCancel={() => setPartyConfirm(null)}
        onConfirm={() => partyConfirm && void handleAccept(partyConfirm)}
      />
      <QuestPartyResultModal result={partyResult} onClose={() => setPartyResult(null)} />
    </ModalShell>
  );
};

export default NpcQuestsModal;
