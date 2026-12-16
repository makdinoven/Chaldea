// FEAT-222 — the notice board of a location, over the page. A wooden board with parchment notes: a switcher when
// the location has several boards; a locked board shows a lock and «Нужно: …» / «Закрыто»; without the «Изучить
// доску» post the notes are closed with a hint; otherwise the notes open (BoardNote → BoardNoteDetail). The
// character's quests turned in at this board get a «Сдать» block. Mobile: a single-column stack, the opened note
// takes the whole modal.
import { useCallback, useEffect, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import { ArrowLeft, ClipboardList, Lock, ScrollText } from 'lucide-react';
import ModalShell from '../../../CommonComponents/ModalShell/ModalShell';
import QuestRewardChips from '../../../CommonComponents/QuestRewardChips';
import QuestRotationHint from '../../../CommonComponents/QuestRotationHint';
import useQuestTurnIn from '../../../ProfilePage/QuestsTab/useQuestTurnIn';
import { apiErrorMessage } from '../../../../api/errors';
import {
  acceptBoardQuest,
  fetchBoardQuests,
  fetchBoardTurnIns,
  fetchLocationBoards,
} from '../../../../api/questBoards';
import {
  type BoardQuestCard,
  type BoardQuestsView,
  type LocationBoardBrief,
  type QuestBoardSummary,
  type TurnInOffer,
  QUEST_UPDATED_EVENT,
} from '../../../../types/quests';
import { type PartyAcceptOutcome, QuestPartyConfirmModal, QuestPartyResultModal } from '../QuestPartyDialogs';
import BoardNote, { ClosedNote } from './BoardNote';
import BoardNoteDetail from './BoardNoteDetail';
import QuestRequirementText from '../../../CommonComponents/QuestRequirementText';

/** Closed backs drawn when the count is unknown / zero, so the board never looks bare */
const MIN_CLOSED_NOTES = 3;
const MAX_CLOSED_NOTES = 12;

export const BOARD_GATE_HINT = 'Напишите пост с намерением «Изучить доску», чтобы прочитать объявления.';

interface QuestBoardModalProps {
  locationId: number;
  /** switched-on boards of the location (from the location details) */
  boards: LocationBoardBrief[];
  initialBoardId: number;
  characterId: number;
  isCharacterHere: boolean;
  onClose: () => void;
  /** the gate status of the location may have changed (e.g. a 403 «нужен пост») */
  onGatesStale?: () => void;
}

const QuestBoardModal = ({
  locationId,
  boards,
  initialBoardId,
  characterId,
  isCharacterHere,
  onClose,
  onGatesStale,
}: QuestBoardModalProps) => {
  const [activeBoardId, setActiveBoardId] = useState<number>(initialBoardId);
  const [summaries, setSummaries] = useState<QuestBoardSummary[]>([]);
  const [view, setView] = useState<BoardQuestsView | null>(null);
  const [turnIns, setTurnIns] = useState<TurnInOffer[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [openQuestId, setOpenQuestId] = useState<number | null>(null);
  const [accepting, setAccepting] = useState<number | null>(null);
  const [partyConfirm, setPartyConfirm] = useState<BoardQuestCard | null>(null);
  const [partyResult, setPartyResult] = useState<PartyAcceptOutcome | null>(null);

  /** The switcher data (locks, ready turn-ins) for every board of the location */
  const loadSummaries = useCallback(async () => {
    try {
      const res = await fetchLocationBoards(locationId, characterId);
      setSummaries(Array.isArray(res.boards) ? res.boards : []);
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось загрузить доски локации'));
    }
  }, [locationId, characterId]);

  /** One board: its notes and the character's quests turned in at it */
  const loadBoard = useCallback(
    async (boardId: number) => {
      const [boardRes, turnInsRes] = await Promise.allSettled([
        fetchBoardQuests(boardId, characterId),
        fetchBoardTurnIns(boardId, characterId),
      ]);
      if (boardRes.status === 'fulfilled') {
        setView(boardRes.value);
        setLoadError(null);
      } else {
        const message = apiErrorMessage(boardRes.reason, 'Не удалось загрузить доску');
        setView(null);
        setLoadError(message);
        toast.error(message);
      }
      if (turnInsRes.status === 'fulfilled') {
        setTurnIns(turnInsRes.value);
      } else {
        setTurnIns([]);
        toast.error(apiErrorMessage(turnInsRes.reason, 'Не удалось узнать, какие задания можно сдать на доске'));
      }
      setLoading(false);
    },
    [characterId],
  );

  const reload = useCallback(async () => {
    await Promise.all([loadBoard(activeBoardId), loadSummaries()]);
  }, [activeBoardId, loadBoard, loadSummaries]);

  useEffect(() => {
    void loadSummaries();
  }, [loadSummaries]);

  useEffect(() => {
    setLoading(true);
    setOpenQuestId(null);
    void loadBoard(activeBoardId);
  }, [activeBoardId, loadBoard]);

  const { startTurnIn, turningInId, modal: rewardChoiceModal } = useQuestTurnIn({
    characterId,
    onSuccess: async (target) => {
      setTurnIns((prev) => prev.filter((o) => o.quest_id !== target.questId));
      window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
      await reload();
    },
    onError: async () => {
      onGatesStale?.();
      await reload();
    },
  });

  const handleTurnIn = (offer: TurnInOffer) =>
    startTurnIn({
      questId: offer.quest_id,
      title: offer.title,
      boardId: offer.board_id ?? activeBoardId,
      rewardCurrency: offer.reward_currency,
      rewardExp: offer.reward_exp,
      rewardItems: offer.reward_items ?? [],
      rewardOptions: offer.reward_options ?? [],
      endingTitle: offer.ending ? offer.ending.title : null,
    });

  const handleAccept = async (quest: BoardQuestCard) => {
    setAccepting(quest.id);
    try {
      const res = await acceptBoardQuest(quest.id, characterId, activeBoardId);
      setPartyConfirm(null);
      if (res?.party) {
        setPartyResult({ title: quest.title, party: res.party });
        toast.success('Групповое задание взято!');
      } else {
        toast.success('Задание взято!');
      }
      window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
      setOpenQuestId(null);
      await reload();
    } catch (err) {
      // 403 not here / no «Изучить доску» post / «Нужно: …», 409 wrong board, 404 board gone, 400 cooldown, …
      toast.error(apiErrorMessage(err, 'Не удалось взять задание'), { duration: 7000 });
      setPartyConfirm(null);
      onGatesStale?.();
      await reload();
    } finally {
      setAccepting(null);
    }
  };

  const startAccept = (quest: BoardQuestCard) => {
    if (quest.is_party) setPartyConfirm(quest);
    else void handleAccept(quest);
  };

  // The switcher: the server's summaries (lock / ready marks), falling back to the location's board list
  const switcher = useMemo(() => {
    if (summaries.length > 0) return summaries.map((s) => ({ id: s.id, name: s.name, locked: s.locked, ready: s.ready_turn_ins }));
    return boards.map((b) => ({ id: b.id, name: b.name, locked: false, ready: 0 }));
  }, [summaries, boards]);

  const board = view?.board ?? null;
  const boardName = board?.name ?? boards.find((b) => b.id === activeBoardId)?.name ?? 'Доска объявлений';
  const gateOpen = view?.gate_open ?? false;
  const locked = board?.locked ?? false;
  const quests = view?.quests ?? [];
  const openQuest = openQuestId != null ? quests.find((q) => q.id === openQuestId) ?? null : null;
  const closedCount = Math.min(MAX_CLOSED_NOTES, Math.max(board?.notes_count ?? 0, MIN_CLOSED_NOTES));
  const unmet = (board?.requirements ?? []).filter((r) => !r.met);

  return (
    <ModalShell
      open
      onClose={onClose}
      title={openQuest ? 'Объявление' : boardName}
      size="xl"
      icon={<ClipboardList size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
      headerStart={
        openQuest ? (
          <button
            type="button"
            onClick={() => setOpenQuestId(null)}
            aria-label="Назад к доске"
            className="flex items-center justify-center w-8 h-8 -ml-1.5 shrink-0 text-white/60 hover:text-white transition-colors duration-200 ease-site"
          >
            <ArrowLeft size={18} strokeWidth={1.8} />
          </button>
        ) : undefined
      }
      bodyClassName="p-3 sm:p-6"
    >
      {openQuest ? (
        <div className="max-w-2xl mx-auto">
          <BoardNoteDetail
            quest={openQuest}
            boardId={activeBoardId}
            boardName={boardName}
            isCharacterHere={isCharacterHere}
            accepting={accepting === openQuest.id}
            onAccept={() => startAccept(openQuest)}
          />
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          {/* Board switcher */}
          {switcher.length > 1 && (
            <div className="flex flex-wrap gap-1.5">
              {switcher.map((b) => (
                <button
                  key={b.id}
                  type="button"
                  onClick={() => setActiveBoardId(b.id)}
                  className={`chip-outline ${b.id === activeBoardId ? 'chip-outline-active' : ''} rounded-full px-3 py-1 text-xs font-medium flex items-center gap-1.5 max-w-full`}
                >
                  {b.locked && <Lock size={11} strokeWidth={2} className="shrink-0" />}
                  <span className="truncate">{b.name}</span>
                  {b.ready > 0 && (
                    <span className="text-[9px] font-bold px-1.5 py-px rounded-full bg-stat-energy/25 text-stat-energy">
                      {b.ready}
                    </span>
                  )}
                </button>
              ))}
            </div>
          )}

          {board?.description && <p className="text-white/60 text-xs sm:text-sm break-words">{board.description}</p>}

          {/* Quests turned in at this board */}
          {turnIns.length > 0 && (
            <div className="flex flex-col gap-2">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Сдать задание</span>
              {turnIns.map((offer) => (
                <div
                  key={offer.character_quest_id}
                  className={`flex flex-col gap-2.5 p-3 sm:p-4 rounded-card border ${
                    offer.ready ? 'border-stat-energy/40 bg-stat-energy/[0.05]' : 'border-white/10 bg-black/40'
                  }`}
                >
                  <h3 className="text-white font-medium text-sm sm:text-base break-words">{offer.title}</h3>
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
                    <span className="text-xs text-gold/80">+ награда на выбор ({offer.reward_options.length} вар.)</span>
                  )}
                  {offer.ready ? (
                    <>
                      {!gateOpen && <span className="text-xs text-gold/80">{BOARD_GATE_HINT}</span>}
                      <button
                        type="button"
                        onClick={() => handleTurnIn(offer)}
                        disabled={turningInId !== null || !isCharacterHere || !gateOpen}
                        className="w-full px-4 py-2.5 rounded-card border border-stat-energy/50 bg-stat-energy/10 text-stat-energy text-sm font-medium uppercase tracking-wide hover:bg-stat-energy/20 hover:border-stat-energy/70 disabled:opacity-50 disabled:cursor-not-allowed transition-all duration-200 flex items-center justify-center gap-2"
                      >
                        {turningInId === offer.quest_id && (
                          <div className="w-4 h-4 border-2 border-stat-energy/30 border-t-stat-energy rounded-full animate-spin" />
                        )}
                        {isCharacterHere ? 'Сдать' : 'Сдать можно только у этой доски'}
                      </button>
                    </>
                  ) : (
                    <div className="flex flex-col gap-1 text-xs">
                      <span className="text-white/60">Не готово:</span>
                      <ul className="flex flex-col gap-0.5 pl-3">
                        {(offer.missing.length > 0 ? offer.missing : ['не все задачи выполнены']).map((m, idx) => (
                          <li key={idx} className="text-site-red/90 break-words list-disc">
                            {m}
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          {/* Why the notes are closed */}
          {!loading && view && locked && (
            <div className="flex items-start gap-2.5 p-3 rounded-card border border-white/15 bg-black/40">
              <Lock size={16} strokeWidth={2} className="text-white/70 shrink-0 mt-0.5" />
              <div className="flex flex-col gap-1 min-w-0 text-xs sm:text-sm">
                {unmet.length > 0 ? (
                  <>
                    <span className="text-white/75">Доска закрыта для вас. Нужно:</span>
                    <ul className="flex flex-col gap-0.5">
                      {(board?.requirements ?? []).map((r, idx) => (
                        <li
                          key={`${r.kind}-${idx}`}
                          className={`flex items-start gap-2 break-words ${
                            r.met ? 'text-white/35 line-through' : 'text-site-red/90'
                          }`}
                        >
                          <span aria-hidden className="shrink-0">{r.met ? '✓' : '✗'}</span>
                          <QuestRequirementText requirement={r} />
                        </li>
                      ))}
                    </ul>
                  </>
                ) : (
                  <span className="text-white/75 break-words">{board?.locked_reason || 'Закрыто'}</span>
                )}
              </div>
            </div>
          )}
          {!loading && view && !locked && !gateOpen && (
            <div className="flex items-start gap-2.5 p-3 rounded-card border border-gold/30 bg-gold/[0.06]">
              <ScrollText size={16} strokeWidth={1.8} className="text-gold shrink-0 mt-0.5" />
              <span className="text-gold-light text-xs sm:text-sm break-words">
                {BOARD_GATE_HINT}
                {!isCharacterHere && ' Для этого нужно находиться в этой локации.'}
              </span>
            </div>
          )}

          {/* The board */}
          <div className="wood-board rounded-card p-3 sm:p-6 min-h-[200px]">
            {loading ? (
              <div className="flex items-center justify-center py-16">
                <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
              </div>
            ) : loadError ? (
              <div className="flex flex-col items-center gap-3 py-10 text-center">
                <p className="text-parchment-light text-sm break-words">{loadError}</p>
                <button type="button" className="btn-blue text-xs px-4 py-1.5" onClick={() => void reload()}>
                  Повторить
                </button>
              </div>
            ) : locked || !gateOpen ? (
              <div className="flex flex-col sm:flex-row sm:flex-wrap sm:justify-center sm:items-start gap-3 sm:gap-6">
                {Array.from({ length: closedCount }, (_, idx) => (
                  <ClosedNote key={idx} seed={idx + activeBoardId} />
                ))}
              </div>
            ) : quests.length === 0 ? (
              <div className="flex items-center justify-center py-12">
                <div className="board-note rounded-[3px] px-6 py-5 pt-7 text-center sm:-rotate-1">
                  <span className="board-note-pin" />
                  <span className="lore-body">Объявлений пока нет</span>
                </div>
              </div>
            ) : (
              <div className="flex flex-col gap-3">
                <QuestRotationHint quests={quests} />
                <div className="flex flex-col sm:flex-row sm:flex-wrap sm:justify-center sm:items-start gap-4 sm:gap-6">
                  {quests.map((quest) => (
                    <BoardNote key={quest.id} quest={quest} onOpen={() => setOpenQuestId(quest.id)} />
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {rewardChoiceModal}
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

export default QuestBoardModal;
