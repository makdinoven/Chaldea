import { useCallback, useEffect, useRef, useState, type TouchEvent } from 'react';
import toast from 'react-hot-toast';
import { AnimatePresence, motion } from 'motion/react';
import { ChevronLeft, ChevronRight, Flag, Puzzle, ScrollText } from 'lucide-react';
import ModalShell from '../../CommonComponents/ModalShell/ModalShell';
import QuestOfferCard from '../../pages/LocationPage/QuestOfferCard';
import useQuestOfferTake from '../../pages/LocationPage/useQuestOfferTake';
import RiddleAnswerForm from '../QuestsTab/RiddleAnswerForm';
import { apiErrorMessage } from '../../../api/errors';
import { readItem, takeItemQuest } from '../../../api/questSources';
import { useAppDispatch } from '../../../redux/store';
import { fetchInventory } from '../../../redux/slices/profileSlice';
import type { ItemReadView } from '../../../types/quests';

/*
  FEAT-223 — «Прочитать»: the note on parchment (its own text, else the item description), and below it in the
  dark UI the quest it opens (QuestOfferCard) with «Взять задание» / «Взять для отряда». When taking consumes the
  note, the hint says so and the window closes after the take (the note left the bag).
  FEAT-225 — a book: one page at a time (title per page), «‹ / N из M / ›» in the pinned footer, ←/→ keys and a
  horizontal swipe. The quest card and the open riddles of the quest sit under the LAST page; «Задание» jumps
  there. A one-page item looks like the old note (no pager).
*/

/** Minimal horizontal travel of a swipe, px */
const SWIPE_MIN_PX = 50;

interface ItemReadModalProps {
  characterId: number;
  itemId: number;
  itemName: string;
  onClose: () => void;
}

/** A key press that belongs to a text field (the riddle answer) or to a dialog stacked above the book */
const keyBelongsElsewhere = (e: KeyboardEvent): boolean => {
  const el = e.target as HTMLElement | null;
  if (el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return true;
  return document.querySelectorAll('[role="dialog"]').length > 1;
};

const ItemReadModal = ({ characterId, itemId, itemName, onClose }: ItemReadModalProps) => {
  const dispatch = useAppDispatch();
  const [view, setView] = useState<ItemReadView | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** the note went into the quest — the sheet is gone, only the party result (if any) stays */
  const [consumed, setConsumed] = useState(false);
  const [page, setPage] = useState(0);
  /** +1 forward, −1 back — the slide direction of the page change */
  const [direction, setDirection] = useState(1);
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  const topRef = useRef<HTMLDivElement | null>(null);

  const load = useCallback(async () => {
    try {
      setView(await readItem(itemId, characterId));
      setError(null);
    } catch (e) {
      const msg = apiErrorMessage(e, 'Не удалось прочитать предмет');
      setError(msg);
      toast.error(msg);
    }
  }, [itemId, characterId]);

  useEffect(() => {
    void load();
  }, [load]);

  const { acceptingId, startTake, dialogs, partyResultOpen } = useQuestOfferTake({
    characterId,
    take: () => takeItemQuest(itemId, characterId),
    onTaken: async () => {
      void dispatch(fetchInventory(characterId));
      if (view?.consume_item) setConsumed(true);
      else await load();
    },
    onFailed: async () => {
      void dispatch(fetchInventory(characterId));
      await load();
    },
  });

  // Close once the note is gone and the party result (if shown) is dismissed
  useEffect(() => {
    if (consumed && !partyResultOpen) onClose();
  }, [consumed, partyResultOpen, onClose]);

  const pages = view?.pages?.length ? view.pages : [{ title: null, text: 'Текст не разобрать.' }];
  const pageCount = pages.length;
  const lastPage = pageCount - 1;
  const current = Math.min(page, lastPage);
  const quest = view?.quest ?? null;
  const riddles = view?.active_riddles ?? [];
  const hasQuestSection = quest !== null || riddles.length > 0;
  const busy = acceptingId !== null;

  const goTo = useCallback(
    (target: number) => {
      const next = Math.max(0, Math.min(target, lastPage));
      if (next === current) return;
      setDirection(next > current ? 1 : -1);
      setPage(next);
      // a long page was scrolled down — start the next one from its top
      topRef.current?.closest('.overflow-y-auto')?.scrollTo({ top: 0 });
    },
    [current, lastPage],
  );

  // ←/→ turn the pages (not while typing an answer or while a dialog sits on top of the book)
  useEffect(() => {
    if (view === null || pageCount < 2 || consumed) return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
      if (keyBelongsElsewhere(e)) return;
      e.preventDefault();
      goTo(current + (e.key === 'ArrowRight' ? 1 : -1));
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [view, pageCount, consumed, current, goTo]);

  const onTouchStart = (e: TouchEvent) => {
    const t = e.touches[0];
    touchStart.current = t ? { x: t.clientX, y: t.clientY } : null;
  };
  const onTouchEnd = (e: TouchEvent) => {
    const start = touchStart.current;
    touchStart.current = null;
    const t = e.changedTouches[0];
    if (!start || !t || pageCount < 2) return;
    const dx = t.clientX - start.x;
    const dy = t.clientY - start.y;
    if (Math.abs(dx) < SWIPE_MIN_PX || Math.abs(dx) <= Math.abs(dy)) return;
    goTo(current + (dx < 0 ? 1 : -1));
  };

  const pager =
    view !== null && pageCount > 1 ? (
      <div className="w-full flex items-center justify-between gap-2">
        <button
          type="button"
          onClick={() => goTo(current - 1)}
          disabled={current === 0}
          aria-label="Предыдущая страница"
          className="flex items-center gap-1 min-h-[40px] px-2 sm:px-3 rounded-card text-sm text-white/80 hover:text-gold transition-colors duration-200 ease-site disabled:opacity-30 disabled:hover:text-white/80 disabled:cursor-not-allowed"
        >
          <ChevronLeft size={18} strokeWidth={2} className="shrink-0" />
          <span className="hidden sm:inline">Назад</span>
        </button>
        <div className="flex items-center gap-2 sm:gap-3 min-w-0">
          <span className="font-mono tabular-nums text-xs sm:text-sm text-white/60 whitespace-nowrap" aria-live="polite">
            {current + 1} / {pageCount}
          </span>
          {hasQuestSection && current !== lastPage && (
            <button
              type="button"
              onClick={() => goTo(lastPage)}
              className="flex items-center gap-1 min-h-[40px] px-2 sm:px-3 rounded-card text-xs sm:text-sm text-gold hover:text-gold-light transition-colors duration-200 ease-site"
            >
              <Flag size={14} strokeWidth={2} className="shrink-0" />
              Задание
            </button>
          )}
        </div>
        <button
          type="button"
          onClick={() => goTo(current + 1)}
          disabled={current === lastPage}
          aria-label="Следующая страница"
          className="flex items-center gap-1 min-h-[40px] px-2 sm:px-3 rounded-card text-sm text-white/80 hover:text-gold transition-colors duration-200 ease-site disabled:opacity-30 disabled:hover:text-white/80 disabled:cursor-not-allowed"
        >
          <span className="hidden sm:inline">Вперёд</span>
          <ChevronRight size={18} strokeWidth={2} className="shrink-0" />
        </button>
      </div>
    ) : undefined;

  const shown = pages[current];

  return (
    <>
      <ModalShell
        open={!consumed}
        onClose={onClose}
        title={view?.item_name || itemName}
        icon={<ScrollText size={18} strokeWidth={1.8} className="text-gold shrink-0" />}
        size="lg"
        dismissible={!busy}
        bodyClassName="p-3 sm:p-6"
        footer={pager}
      >
        {view === null ? (
          error ? (
            <div className="flex flex-col items-center gap-3 py-10 text-center">
              <p className="text-white/70 text-sm break-words">{error}</p>
              <button type="button" className="btn-blue text-xs px-4 py-1.5" onClick={() => void load()}>
                Повторить
              </button>
            </div>
          ) : (
            <div className="flex items-center justify-center py-16">
              <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
            </div>
          )
        ) : (
          <div ref={topRef} className="flex flex-col gap-6 max-w-2xl mx-auto overflow-x-hidden">
            {/* The page itself — in-world text on parchment; a swipe turns it */}
            <div onTouchStart={onTouchStart} onTouchEnd={onTouchEnd} className="touch-pan-y">
              <AnimatePresence mode="wait" initial={false} custom={direction}>
                <motion.article
                  key={current}
                  custom={direction}
                  initial={{ opacity: 0, x: direction * 24 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: direction * -24 }}
                  transition={{ duration: 0.2, ease: 'easeOut' }}
                  className="book-page rounded-card shadow-page p-4 sm:p-8 flex flex-col gap-3 min-w-0 min-h-[14rem]"
                >
                  {current === 0 && (
                    <>
                      <div className="flex items-center gap-3 min-w-0">
                        {view.item_image && (
                          <img
                            src={view.item_image}
                            alt=""
                            className="w-10 h-10 sm:w-12 sm:h-12 object-contain shrink-0 sepia-[.35]"
                          />
                        )}
                        <h3 className="lore-heading text-lg sm:text-2xl break-words min-w-0">
                          {view.item_name || itemName}
                        </h3>
                      </div>
                      <div className="lore-divider" />
                    </>
                  )}
                  {shown.title && (
                    <h4 className="lore-heading text-base sm:text-xl break-words">{shown.title}</h4>
                  )}
                  <p className="lore-body text-base sm:text-lg whitespace-pre-wrap break-words">{shown.text}</p>
                  {view.text_is_description && (
                    <span className="text-xs italic text-ink-muted">Своего текста у предмета нет — это его описание.</span>
                  )}
                  {pageCount > 1 && (
                    <span className="mt-auto pt-2 self-center font-serif text-sm text-ink-muted tabular-nums">
                      — {current + 1} —
                    </span>
                  )}
                </motion.article>
              </AnimatePresence>
            </div>

            {/* The quest the note opens and its open riddles — dark UI, under the last page */}
            {current === lastPage && hasQuestSection && (
              <section className="flex flex-col gap-4">
                <div className="flex flex-col gap-1.5">
                  <span className="text-white/50 text-xs uppercase font-medium tracking-[0.06em]">Задание</span>
                  {/* only while the quest can actually be taken now */}
                  {quest && view.bag_hint && quest.player_status === 'available' && !quest.locked_reason && (
                    <p className="flex items-start gap-1.5 text-xs text-gold-light/80 break-words">
                      <ScrollText size={13} strokeWidth={2} className="shrink-0 mt-px" />
                      <span className="min-w-0">{view.bag_hint}</span>
                    </p>
                  )}
                </div>
                {quest && (
                  <QuestOfferCard
                    quest={quest}
                    showSummary
                    accepting={acceptingId === quest.id}
                    onAccept={() => startTake(quest)}
                  />
                )}
                {riddles.map((r) => (
                  <div
                    key={`${r.character_quest_id}:${r.objective_id}`}
                    className="flex flex-col gap-2 rounded-card border border-white/10 p-3 sm:p-4 min-w-0"
                  >
                    <span className="flex items-start gap-1.5 text-[13px] text-white/85 break-words min-w-0">
                      <Puzzle size={14} strokeWidth={2} className="shrink-0 mt-0.5 text-gold" />
                      <span className="min-w-0">{r.description}</span>
                    </span>
                    <RiddleAnswerForm
                      characterId={characterId}
                      characterQuestId={r.character_quest_id}
                      objectiveId={r.objective_id}
                      state={r}
                      onAnswered={() => void load()}
                    />
                  </div>
                ))}
              </section>
            )}
          </div>
        )}
      </ModalShell>
      {dialogs}
    </>
  );
};

export default ItemReadModal;
