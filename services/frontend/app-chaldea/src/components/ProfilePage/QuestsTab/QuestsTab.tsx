// FEAT-151 — «Задания» tab, master-detail redesign per Claude Design mock
// (journal on the left / detail on the right; single column below `lg`).
// Same locations-service API as the former QuestLogTab.
// FEAT-166 — «Задания» / «Детали» panels, 392px journal column, shared primitives.
// FEAT-221 — timers (re-fetch on expiry), «Проваленные» tab, abandon confirmation in a modal.
// FEAT-249 — «Зацепки» tab (QuestLeadsPanel).
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { motion } from 'motion/react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { useSearchParams } from 'react-router-dom';
import { AlertTriangle, BookOpen, CheckCircle2, Scroll, XCircle } from 'lucide-react';
import { BASE_URL } from '../../../api/api';
import { apiErrorMessage } from '../../../api/errors';
import PanelShell, { PANEL_DESKTOP_HEIGHT_CLASS } from '../PanelShell';
import FilterChips, { type FilterChipItem } from '../shared/FilterChips';
import EmptyState from '../shared/EmptyState';
import ErrorState from '../shared/ErrorState';
import LoadingState from '../shared/LoadingState';
import PanelCounter from '../shared/PanelCounter';
import PanelScrollArea from '../shared/PanelScrollArea';
import PanelToolbar from '../shared/PanelToolbar';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import QuestJournalList from './QuestJournalList';
import QuestDetail from './QuestDetail';
import PendingRewardsBanner from './PendingRewardsBanner';
import QuestOffersPanel from './QuestOffersPanel';
import QuestHistoryList from './QuestHistoryList';
import QuestFailedList from './QuestFailedList';
import QuestLeadsPanel from './QuestLeadsPanel';
import { fetchQuestLeadsUnread } from '../../../api/questLeads';
import useQuestTurnIn from './useQuestTurnIn';
import {
  type ActiveQuestWithPlace,
  type PendingRewardGrant,
  type RewardRetryResult,
  abandonCountsAsFailure,
  endingBonus,
  endingTitle,
  isQuestComplete,
  mergeRewardItems,
  withCountdown,
} from './questModel';
import {
  QUEST_UPDATED_EVENT,
  type QuestAbandonResponse,
  type QuestUpdateEventDetail,
} from '../../../types/quests';

interface QuestsTabProps {
  characterId: number;
}

type QuestsView = 'active' | 'done' | 'failed' | 'leads';

const VIEWS: { key: QuestsView; label: string }[] = [
  { key: 'active', label: 'Активные' },
  { key: 'done', label: 'Выполненные' },
  { key: 'failed', label: 'Проваленные' },
  // FEAT-249: the character's notebook of quest leads
  { key: 'leads', label: 'Зацепки' },
];

/** Two timers (row chip + detail) may hit zero together — one re-fetch is enough */
const EXPIRE_REFETCH_COOLDOWN_MS = 3000;

/** FEAT-227: not a quest type — the «Мировые» chip filters world quests of any type */
const WORLD_FILTER = 'world';

const TYPE_FILTERS: FilterChipItem[] = [
  { key: 'all', label: 'Все' },
  { key: 'standard', label: 'Обычные', dot: 'bg-gold' },
  { key: 'daily', label: 'Ежедневные', dot: 'bg-site-blue' },
  { key: 'repeatable', label: 'Повторяемые', dot: 'bg-stat-energy' },
  // FEAT-227
  { key: 'weekly', label: 'Еженедельные', dot: 'bg-rarity-epic' },
  { key: WORLD_FILTER, label: 'Мировые', dot: 'bg-gold-light' },
];

/** «1 готово к сдаче», «2 готовы к сдаче», «5 готово к сдаче» */
const readyText = (n: number): string => {
  const mod10 = n % 10;
  const mod100 = n % 100;
  const verb =
    mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? 'готовы' : 'готово';
  return `${n} ${verb} к сдаче`;
};

const QuestsTab = ({ characterId }: QuestsTabProps) => {
  // FEAT-249: `?view=leads` (a «Зацепки» notification click) opens the notebook
  const [searchParams] = useSearchParams();
  const viewParam = searchParams.get('view');
  const [view, setView] = useState<QuestsView>(() =>
    VIEWS.some((v) => v.key === viewParam) ? (viewParam as QuestsView) : 'active',
  );
  // a bell click while the profile is already open changes only the query string
  useEffect(() => {
    if (VIEWS.some((v) => v.key === viewParam)) setView(viewParam as QuestsView);
  }, [viewParam]);
  // FEAT-249: «Зацепки (N)» — records changed since the notebook was last read
  const [leadsUnread, setLeadsUnread] = useState(0);
  const leadsUnreadErrorShown = useRef(false);
  const [quests, setQuests] = useState<ActiveQuestWithPlace[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState('all');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [abandoning, setAbandoning] = useState(false);
  // FEAT-221: the quest whose refusal waits for confirmation (in-app modal)
  const [abandonTarget, setAbandonTarget] = useState<ActiveQuestWithPlace | null>(null);
  // FEAT-221: bumped on a quest push — «Проваленные» reloads
  const [failedRefreshKey, setFailedRefreshKey] = useState(0);
  const lastExpireRefetch = useRef(0);
  // FEAT-218 (R13): reward items that did not reach the bag
  const [pendingRewards, setPendingRewards] = useState<PendingRewardGrant[]>([]);
  const [retrying, setRetrying] = useState(false);
  const [dismissingId, setDismissingId] = useState<number | null>(null);

  const fetchQuests = useCallback(async () => {
    try {
      const res = await axios.get<ActiveQuestWithPlace[]>(`${BASE_URL}/locations/quests/active`, {
        params: { character_id: characterId },
      });
      setQuests(withCountdown(Array.isArray(res.data) ? res.data : []));
      setError(null);
    } catch (err) {
      const message = apiErrorMessage(err, 'Не удалось загрузить активные задания');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [characterId]);

  const fetchPendingRewards = useCallback(async () => {
    try {
      const res = await axios.get<PendingRewardGrant[]>(`${BASE_URL}/locations/quests/rewards/pending`, {
        params: { character_id: characterId },
      });
      setPendingRewards(Array.isArray(res.data) ? res.data : []);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось проверить невыданные награды'));
    }
  }, [characterId]);

  useEffect(() => {
    fetchQuests();
  }, [fetchQuests]);

  // FEAT-221: a timer hit zero — the server fails the quest on read and it moves to «Проваленные»
  const handleTimerExpire = useCallback(() => {
    const now = Date.now();
    if (now - lastExpireRefetch.current < EXPIRE_REFETCH_COOLDOWN_MS) return;
    lastExpireRefetch.current = now;
    void fetchQuests();
    setFailedRefreshKey((k) => k + 1);
  }, [fetchQuests]);

  useEffect(() => {
    fetchPendingRewards();
  }, [fetchPendingRewards]);

  // FEAT-249: the «Зацепки (N)» counter — on load and on every quest push (the batched leads one included).
  // A failed read keeps the last number and is reported once (pushes re-read it often).
  const fetchLeadsUnread = useCallback(async () => {
    try {
      setLeadsUnread(await fetchQuestLeadsUnread(characterId));
      leadsUnreadErrorShown.current = false;
    } catch (err) {
      if (leadsUnreadErrorShown.current) return;
      leadsUnreadErrorShown.current = true;
      toast.error(apiErrorMessage(err, 'Не удалось проверить новые зацепки'));
    }
  }, [characterId]);

  useEffect(() => {
    void fetchLeadsUnread();
    const onQuestUpdated = (e: Event) => {
      const detail = (e as CustomEvent<QuestUpdateEventDetail>).detail;
      if (detail?.character_id != null && detail.character_id !== characterId) return;
      void fetchLeadsUnread();
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
  }, [characterId, fetchLeadsUnread]);

  // FEAT-219: a `quest_update` push (objective done / ready / unlocked) refreshes the open journal
  useEffect(() => {
    const onQuestUpdated = (e: Event) => {
      const detail = (e as CustomEvent<QuestUpdateEventDetail>).detail;
      if (detail?.character_id != null && detail.character_id !== characterId) return;
      void fetchQuests();
      // FEAT-221: failed / party_accepted / party_completed / … — the failure history may have changed too
      setFailedRefreshKey((k) => k + 1);
    };
    window.addEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
    return () => window.removeEventListener(QUEST_UPDATED_EVENT, onQuestUpdated);
  }, [characterId, fetchQuests]);

  const { startTurnIn, turningInId, modal: rewardChoiceModal } = useQuestTurnIn({
    characterId,
    onSuccess: async () => {
      setSelectedId(null);
      await Promise.all([fetchQuests(), fetchPendingRewards()]);
    },
    // 400 «Не хватает предметов…», 409 «только у НПС…», stale variants — reload what the server says now
    onError: async () => {
      await fetchQuests();
    },
  });

  const filteredQuests = useMemo(
    () =>
      typeFilter === 'all'
        ? quests
        : typeFilter === WORLD_FILTER
          ? quests.filter((q) => q.is_world)
          : quests.filter((q) => q.quest_type === typeFilter),
    [quests, typeFilter],
  );

  const selectedQuest = useMemo(
    () => filteredQuests.find((q) => q.id === selectedId) ?? null,
    [filteredQuests, selectedId],
  );

  const readyCount = useMemo(() => quests.filter(isQuestComplete).length, [quests]);

  const handleComplete = (quest: ActiveQuestWithPlace) => {
    // FEAT-220: the ending bonus is paid together with the base reward
    const bonus = endingBonus(quest);
    const stage = quest.current_stage;
    startTurnIn({
      questId: quest.quest_id,
      title: quest.title,
      rewardCurrency: quest.reward_currency + (bonus?.reward_currency ?? 0),
      rewardExp: quest.reward_exp + (bonus?.reward_exp ?? 0),
      rewardItems: mergeRewardItems(quest.reward_items, bonus?.reward_items),
      rewardOptions: quest.reward_options ?? [],
      endingTitle: quest.has_stages && stage?.is_ending ? endingTitle(stage) : null,
    });
  };

  const handleAbandon = async (quest: ActiveQuestWithPlace) => {
    setAbandoning(true);
    try {
      const res = await axios.post<QuestAbandonResponse>(
        `${BASE_URL}/locations/quests/${quest.quest_id}/abandon`,
        { character_id: characterId },
      );
      // FEAT-221: a timed / conditioned quest (or a party row) — the refusal counts as a failure
      if (res.data?.failed) {
        toast.error(res.data.detail || 'Задание провалено (вы отказались)', { duration: 6000 });
        setFailedRefreshKey((k) => k + 1);
      } else {
        toast.success(res.data?.detail || 'Вы отказались от задания');
      }
      setAbandonTarget(null);
      setSelectedId(null);
      await fetchQuests();
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось отказаться от задания'));
    } finally {
      setAbandoning(false);
    }
  };

  const handleDismissReward = async (grantId: number) => {
    setDismissingId(grantId);
    try {
      await axios.post(`${BASE_URL}/locations/quests/rewards/${grantId}/dismiss`, { character_id: characterId });
      setPendingRewards((prev) => prev.filter((g) => g.grant_id !== grantId));
      toast.success('Награда скрыта');
    } catch (err) {
      // 409 «Эту награду ещё можно получить — повторите выдачу», 403/404 — as the server says
      toast.error(apiErrorMessage(err, 'Не удалось скрыть награду'));
    } finally {
      setDismissingId(null);
    }
  };

  const handleRetryRewards = async () => {
    setRetrying(true);
    try {
      const res = await axios.post<RewardRetryResult>(`${BASE_URL}/locations/quests/rewards/retry`, {
        character_id: characterId,
      });
      const granted = res.data?.granted?.length ?? 0;
      const still = res.data?.still_pending ?? [];
      setPendingRewards(still);
      const retryableLeft = still.some((g) => g.status !== 'failed_permanent');
      if (granted > 0 && !retryableLeft) toast.success('Награды выданы');
      else if (granted > 0) toast.error('Выдана только часть наград — попробуйте ещё раз позже');
      else if (retryableLeft) toast.error('Не удалось выдать награды — попробуйте позже');
      else toast.error('Эти предметы больше не существуют — выдать их нельзя');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось повторить выдачу наград'));
    } finally {
      setRetrying(false);
    }
  };

  const readyChip = (className: string) => (
    <span
      className={`items-center gap-2 px-3 py-1 rounded-full border border-stat-energy/[0.35] bg-stat-energy/10 min-w-0 ${className}`}
    >
      <span className="w-2 h-2 shrink-0 rounded-full bg-stat-energy shadow-[0_0_8px_rgba(136,179,50,0.8)]" />
      <span className="text-[11px] font-medium text-stat-energy truncate">
        {readyText(readyCount)}
      </span>
    </span>
  );

  const counterText =
    typeFilter === 'all' ? `${quests.length}` : `${filteredQuests.length}/${quests.length}`;

  const renderJournal = () => {
    if (loading) return <LoadingState />;
    if (error && quests.length === 0) {
      return <ErrorState message={error} onRetry={fetchQuests} />;
    }
    if (quests.length === 0) {
      return (
        <EmptyState
          icon={<Scroll size={36} strokeWidth={1.3} className="text-white/20" />}
          message="Нет активных заданий"
          hint="Поговорите с НПС или загляните на доску объявлений, чтобы получить задания"
        />
      );
    }
    if (filteredQuests.length === 0) {
      return (
        <EmptyState
          icon={<Scroll size={36} strokeWidth={1.3} className="text-white/20" />}
          message="Нет заданий выбранного типа"
        />
      );
    }
    return (
      <QuestJournalList
        quests={filteredQuests}
        selectedId={selectedId}
        onSelect={setSelectedId}
        onExpire={handleTimerExpire}
      />
    );
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: 'easeOut' }}
      className="grid grid-cols-1 lg:grid-cols-[392px_1fr] gap-5 items-start"
    >
      <PendingRewardsBanner
        grants={pendingRewards}
        retrying={retrying}
        onRetry={handleRetryRewards}
        onDismiss={handleDismissReward}
        dismissingId={dismissingId}
      />

      {/* FEAT-224: open GM offers («Летописец») — hidden while there are none */}
      <QuestOffersPanel characterId={characterId} onAccepted={fetchQuests} />

      {/* FEAT-219: «Активные» / «Выполненные» */}
      <div role="tablist" className="lg:col-span-2 flex items-center gap-2 min-w-0 overflow-x-auto gold-scrollbar">
        {VIEWS.map((v) => {
          const active = view === v.key;
          return (
            <button
              key={v.key}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => setView(v.key)}
              className={`shrink-0 px-4 py-2 rounded-full border text-xs sm:text-[13px] font-medium uppercase tracking-[0.04em] transition-colors duration-200 ease-site ${
                active
                  ? 'border-gold/60 bg-gold/[0.12] text-gold'
                  : 'border-white/15 text-white/60 hover:text-white hover:border-white/35'
              }`}
            >
              {v.label}
              {v.key === 'leads' && leadsUnread > 0 && view !== 'leads' && (
                <span
                  className="ml-1.5 inline-flex items-center justify-center min-w-[1.25rem] h-5 px-1 rounded-full bg-gold text-[11px] font-semibold text-black tabular-nums"
                  aria-label={`непрочитанных: ${leadsUnread}`}
                >
                  {leadsUnread}
                </span>
              )}
            </button>
          );
        })}
      </div>

      {view === 'leads' ? (
        <QuestLeadsPanel characterId={characterId} onUnreadChange={setLeadsUnread} />
      ) : view === 'failed' ? (
        <PanelShell
          title="Проваленные"
          icon={<XCircle size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
          className={`${PANEL_DESKTOP_HEIGHT_CLASS} lg:col-span-2`}
          bodyClassName="flex-1 min-h-0 flex flex-col"
        >
          <PanelScrollArea>
            <QuestFailedList characterId={characterId} refreshKey={failedRefreshKey} />
          </PanelScrollArea>
        </PanelShell>
      ) : view === 'done' ? (
        <PanelShell
          title="Выполненные"
          icon={<CheckCircle2 size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
          className={`${PANEL_DESKTOP_HEIGHT_CLASS} lg:col-span-2`}
          bodyClassName="flex-1 min-h-0 flex flex-col"
        >
          <PanelScrollArea>
            <QuestHistoryList characterId={characterId} />
          </PanelScrollArea>
        </PanelShell>
      ) : (
      <>
      {/* Journal panel: filters in the toolbar, list in the scroll area */}
      <PanelShell
        title="Задания"
        icon={<BookOpen size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
        headerExtra={
          <div className="flex items-center gap-2.5 min-w-0">
            {!loading && readyCount > 0 && readyChip('hidden sm:flex')}
            {!loading && <PanelCounter>{counterText}</PanelCounter>}
          </div>
        }
        className={PANEL_DESKTOP_HEIGHT_CLASS}
        bodyClassName="flex-1 min-h-0 flex flex-col"
      >
        <PanelToolbar>
          {!loading && readyCount > 0 && readyChip('flex sm:hidden')}
          <FilterChips
            items={TYPE_FILTERS}
            active={typeFilter}
            onChange={setTypeFilter}
            className="w-full min-w-0"
          />
        </PanelToolbar>
        <PanelScrollArea>{renderJournal()}</PanelScrollArea>
      </PanelShell>

      {/* Detail panel — hidden below lg until a quest is selected */}
      <PanelShell
        title="Детали"
        icon={<Scroll size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
        className={`${PANEL_DESKTOP_HEIGHT_CLASS} ${selectedQuest ? '' : 'hidden lg:flex'}`}
        bodyClassName="flex-1 min-h-0 flex flex-col"
      >
        {selectedQuest ? (
          <QuestDetail
            key={selectedQuest.id}
            quest={selectedQuest}
            completing={turningInId === selectedQuest.quest_id}
            abandoning={abandoning}
            onComplete={() => handleComplete(selectedQuest)}
            onAbandon={() => setAbandonTarget(selectedQuest)}
            onExpire={handleTimerExpire}
            characterId={characterId}
          />
        ) : (
          <EmptyState
            className="flex-1"
            icon={<Scroll size={42} strokeWidth={1.3} className="text-white/20" />}
            message="Выберите задание из журнала"
          />
        )}
      </PanelShell>
      </>
      )}
      {rewardChoiceModal}

      {/* FEAT-221: refusal confirmation — warns when it counts as a failure */}
      <ModalShell
        open={abandonTarget !== null}
        onClose={() => setAbandonTarget(null)}
        title="Отказ от задания"
        icon={<AlertTriangle size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
        size="sm"
        dismissible={!abandoning}
        footer={
          <>
            <button
              type="button"
              className="btn-line w-full sm:w-auto"
              onClick={() => setAbandonTarget(null)}
              disabled={abandoning}
            >
              Отмена
            </button>
            <button
              type="button"
              className="btn-blue w-full sm:w-auto flex items-center justify-center gap-2"
              onClick={() => abandonTarget && void handleAbandon(abandonTarget)}
              disabled={abandoning}
            >
              {abandoning && <LoadingState size="xs" />}
              Отказаться
            </button>
          </>
        }
      >
        {abandonTarget && (
          <div className="flex flex-col gap-3 text-sm leading-relaxed">
            <p className="text-white/85 break-words">
              Отказаться от задания «{abandonTarget.title}»? Прогресс будет потерян.
            </p>
            {abandonTarget.party ? (
              <p className="text-gold-light">
                Это групповое задание: вы выйдете из него, у остальных участников оно продолжится. Награду за
                него вы не получите.
              </p>
            ) : abandonCountsAsFailure(abandonTarget) ? (
              <p className="text-site-red">
                У задания есть лимит времени или условия провала — отказ засчитается как провал. Задание попадёт
                в «Проваленные», и взять его снова можно будет только после отката (если провал не окончательный).
              </p>
            ) : (
              <p className="text-white/55 text-xs">
                Если у задания задан откат после провала, отказ засчитается как провал.
              </p>
            )}
          </div>
        )}
      </ModalShell>
    </motion.div>
  );
};

export default QuestsTab;
