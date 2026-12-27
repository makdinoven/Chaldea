import { useCallback, useEffect, useMemo, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import useMediaQuery from '../../../hooks/useMediaQuery';
import type { CharacterPerk } from '../../../types/perks';
import type { ShelfBook } from '../Books3D/BookTableScene';
import { BINDINGS, DEFAULT_BINDING, STOCKS, paper } from '../Books3D/bookTextures';
import { buildSpread } from '../Books3D/spreadLayout';
import {
  CLASS_INK,
  PAGE_H,
  PAGE_W,
  createIntroInkCanvas,
  createLeftPaperCanvas,
  createRightPaperCanvas,
} from '../Books3D/spreadTextures';
import { drawNodePageInk, loadPicture, loadPictures } from '../Books3D/nodePageInk';
import { actionKey, type NodePageAction, type NodePageModel } from '../Books3D/nodePageModel';
import { drawPerks, drawSkillCard } from '../Books3D/skillPageInk';
import { skillActionKey, type SkillPageAction, type SkillPageModel } from '../Books3D/skillPageModel';
import InkCanvas from './InkCanvas';
import InkTree, { PAGE_RATIO } from './InkTree';
import SkyChart2D from './SkyChart2D';

/*
  The 2D skill tree (FEAT-270): the 3D books' twin, flat. A book of the
  player's class opened on the screen — on a computer as a spread, the node's
  page on the left and the tree on the right; on a phone as one long page of
  tree, with a node's page sliding up over it. Everything on the pages is the
  books' own ink: the same tree, node pages, skill cards and perks, driven by
  the same hooks (useNodePage, useSkillPage). Beside the tree, the sky: the
  perks as a flat star chart.
*/

const WIDE_QUERY = '(min-width: 768px)';

type Section = 'tree' | 'sky';

interface LedgerViewProps {
  books: ShelfBook[];
  initialClassId: number;
  selectedNodeId: number | null;
  onNodeClick: (nodeId: number) => void;
  /** Leaving a book (another class's tab) puts away whatever was open in it. */
  onLeaveBook: () => void;
  nodePage: { model: NodePageModel | null; onAction: (action: NodePageAction) => void };
  skillPage: { model: SkillPageModel | null; onAction: (action: SkillPageAction) => void };
  atChapter: boolean;
  onToggleChapter: () => void;
  perks: CharacterPerk[] | null;
}

/** A tall sheet of a class's paper for the phone's long page, the height of the tree it carries. */
const stripPaper = (classId: number, height: number) => {
  const binding = BINDINGS[classId] ?? DEFAULT_BINDING;
  const canvas = document.createElement('canvas');
  canvas.width = 900;
  canvas.height = Math.round(height * 1.5);
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  paper(ctx, canvas.width, canvas.height, 'left', 34 + classId, STOCKS[binding.sigil]);
  return canvas.toDataURL('image/jpeg', 0.85);
};

const LedgerView = ({
  books,
  initialClassId,
  selectedNodeId,
  onNodeClick,
  onLeaveBook,
  nodePage,
  skillPage,
  atChapter,
  onToggleChapter,
  perks,
}: LedgerViewProps) => {
  const wide = useMediaQuery(WIDE_QUERY);
  const [classId, setClassId] = useState(initialClassId);
  const [section, setSection] = useState<Section>('tree');
  const [perk, setPerk] = useState<CharacterPerk | null>(null);

  const book = books.find((b) => b.classId === classId) ?? books[0];
  const chapter = book?.own && atChapter ? book.chapter ?? null : null;
  const tree = chapter ? chapter.tree : book?.tree;
  const progress = chapter ? chapter.progress : book?.progress ?? null;
  const foreign = !book?.own;
  const title = chapter ? chapter.title : book?.title ?? '';

  const model = useMemo(() => (tree ? buildSpread(tree, progress, foreign) : null), [tree, progress, foreign]);
  const binding = BINDINGS[classId] ?? DEFAULT_BINDING;
  const stock = STOCKS[binding.sigil];
  const classInk = CLASS_INK[classId] ?? stock.ink;

  const papers = useMemo(
    () => ({ left: createLeftPaperCanvas(binding), right: createRightPaperCanvas(binding) }),
    [binding],
  );
  const rightPaperUrl = useMemo(() => papers.right.toDataURL('image/jpeg', 0.85), [papers]);
  // The phone's page grows with its tree; its paper is cut to fit.
  const stripHeight = model ? 200 + (new Set(model.nodes.map((n) => n.node.level_ring)).size - 1) * 150 + 130 : 0;
  const stripUrl = useMemo(() => (wide || !stripHeight ? null : stripPaper(classId, stripHeight)), [wide, classId, stripHeight]);

  const intro = useMemo(
    () => createIntroInkCanvas(binding, title, classId, foreign, chapter ? chapter.intro : undefined),
    [binding, title, classId, foreign, chapter],
  );

  // Pictures on a page come in after it is first written; each arrival rewrites it.
  const [pictures, setPictures] = useState(0);
  const repaint = useCallback(() => setPictures((v) => v + 1), []);
  useEffect(() => {
    if (nodePage.model) loadPictures(nodePage.model, repaint);
  }, [nodePage.model, repaint]);
  useEffect(() => {
    if (skillPage.model?.image) loadPicture(skillPage.model.image, repaint);
  }, [skillPage.model, repaint]);

  const drawIntro = useCallback(
    (ctx: CanvasRenderingContext2D) => {
      ctx.drawImage(papers.left, 0, 0);
      ctx.drawImage(intro, 0, 0);
      return [];
    },
    [papers, intro],
  );
  const drawNode = useCallback(
    (ctx: CanvasRenderingContext2D, hovered: string | null) => {
      ctx.drawImage(papers.left, 0, 0);
      return nodePage.model ? drawNodePageInk(ctx, PAGE_H, nodePage.model, stock, classInk, hovered) : [];
    },
    [papers, nodePage.model, stock, classInk],
  );
  const drawCard = useCallback(
    (ctx: CanvasRenderingContext2D, hovered: string | null) => {
      ctx.drawImage(papers.left, 0, 0);
      return skillPage.model ? drawSkillCard(ctx, PAGE_W, PAGE_H, skillPage.model, stock, classInk, hovered) : [];
    },
    [papers, skillPage.model, stock, classInk],
  );
  const drawPerkPage = useCallback(
    (ctx: CanvasRenderingContext2D, hovered: string | null) => {
      ctx.drawImage(papers.right, 0, 0);
      return skillPage.model ? drawPerks(ctx, PAGE_W, PAGE_H, skillPage.model, stock, classInk, hovered) : [];
    },
    [papers, skillPage.model, stock, classInk],
  );

  const chooseClass = (id: number) => {
    if (id === classId) return;
    onLeaveBook();
    setClassId(id);
  };

  // Esc puts away the open page, as in the books.
  useEffect(() => {
    if (!nodePage.model && !skillPage.model) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      if (skillPage.model) skillPage.onAction({ kind: 'back' });
      else nodePage.onAction({ kind: 'close' });
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [nodePage, skillPage]);

  if (!book || !model) return null;

  const nodeCanvas = nodePage.model && (
    <InkCanvas
      width={PAGE_W}
      height={PAGE_H}
      draw={drawNode}
      actionKey={actionKey}
      onAction={nodePage.onAction}
      version={pictures}
      label={`Страница узла «${nodePage.model.title}»`}
    />
  );
  const skillCard = skillPage.model && (
    <InkCanvas
        width={PAGE_W}
        height={PAGE_H}
        draw={drawCard}
        actionKey={skillActionKey}
        onAction={skillPage.onAction}
        version={pictures}
        label={`Навык «${skillPage.model.title}»`}
      />
  );
  const skillPerks = skillPage.model && (
    <InkCanvas
        width={PAGE_W}
        height={PAGE_H}
        draw={drawPerkPage}
        actionKey={skillActionKey}
        onAction={skillPage.onAction}
        label="Перки навыка"
      />
  );
  const skillCanvases = skillPage.model && (
    <>
      {skillCard}
      {/* A glance at a skill has no perks to show */}
      {!skillPage.model.glance && skillPerks}
    </>
  );
  const treeSvg = (
    <InkTree
      model={model}
      title={title}
      subtitle={foreign ? 'только просмотр' : chapter ? 'подкласс' : 'ваш класс'}
      wide={wide}
      selectedId={selectedNodeId}
      onSelect={onNodeClick}
    />
  );

  return (
    <div className="flex flex-col gap-3">
      {/* Bookmarks: the class books, and the tree or the sky */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="tablist" aria-label="Книга класса" className="flex gap-1.5">
          {books.map((b) => {
            const active = b.classId === classId;
            const ink = CLASS_INK[b.classId] ?? '#7a1a12';
            return (
              <button
                key={b.classId}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => chooseClass(b.classId)}
                className={`relative rounded-b-md px-3.5 pt-1.5 pb-2.5 text-xs font-medium uppercase tracking-wide transition-all duration-200 ${
                  active ? 'text-white' : 'text-white/55 hover:text-white'
                }`}
                style={{
                  background: active ? ink : `${ink}55`,
                  clipPath: 'polygon(0 0, 100% 0, 100% 100%, 50% 82%, 0 100%)',
                }}
              >
                {b.title}
                {b.own && <span className="block text-[9px] normal-case opacity-80">ваш класс</span>}
              </button>
            );
          })}
        </div>
        {perks && perks.length > 0 && (
          <div role="tablist" aria-label="Раздел" className="flex rounded-full border border-gold/25 p-0.5">
            {(
              [
                ['tree', 'Древо'],
                ['sky', 'Небо'],
              ] as const
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={section === key}
                onClick={() => setSection(key)}
                className={`rounded-full px-4 py-1.5 text-xs font-medium transition-colors duration-200 ${
                  section === key ? 'bg-gold/15 text-gold' : 'text-white/50 hover:text-white'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      {section === 'sky' && perks ? (
        <SkyChart2D perks={perks} selected={perk} onSelect={setPerk} wide={wide} />
      ) : (
        <>
          {/* The subclass is a later chapter of the class's book: a ribbon turns to it and back */}
          {book.own && book.chapter && (
            <button
              type="button"
              onClick={onToggleChapter}
              className="self-start rounded-md px-3 py-1.5 text-xs text-white/80 hover:text-white transition-colors duration-200"
              style={{ background: `${classInk}88` }}
            >
              {atChapter ? `← К древу класса` : `Глава подкласса: ${book.chapter.title} →`}
            </button>
          )}

          {wide ? (
            /* A spread: the open page on the left, the tree (or a skill's perks) on the right */
            <div
              className="mx-auto w-full rounded-lg p-2.5 shadow-[0_18px_40px_rgba(0,0,0,0.55)]"
              style={{ maxWidth: `calc(82vh * ${(2 / PAGE_RATIO).toFixed(4)})`, background: binding.leather }}
            >
              <div className="relative grid grid-cols-2">
                <div className="relative">
                  {skillPage.model ? (
                    skillCard
                  ) : nodeCanvas ? (
                    nodeCanvas
                  ) : (
                    <InkCanvas width={PAGE_W} height={PAGE_H} draw={drawIntro} actionKey={() => ''} onAction={() => undefined} label={title} />
                  )}
                </div>
                <div className="relative">
                  {skillPage.model && !skillPage.model.glance ? (
                    skillPerks
                  ) : (
                    <div style={{ backgroundImage: `url(${rightPaperUrl})`, backgroundSize: '100% 100%' }}>{treeSvg}</div>
                  )}
                </div>
                {/* The fold of the binding */}
                <div className="pointer-events-none absolute inset-y-0 left-1/2 w-16 -translate-x-1/2 bg-[linear-gradient(90deg,transparent,rgba(0,0,0,0.28)_45%,rgba(0,0,0,0.35)_50%,rgba(0,0,0,0.28)_55%,transparent)]" />
              </div>
            </div>
          ) : (
            /* A phone: one long page of tree, the open page sliding up over it */
            <div
              className="w-full overflow-hidden rounded-md shadow-[0_12px_28px_rgba(0,0,0,0.5)]"
              style={{ backgroundImage: stripUrl ? `url(${stripUrl})` : undefined, backgroundSize: '100% 100%', backgroundColor: stock.centre }}
            >
              {treeSvg}
            </div>
          )}
        </>
      )}

      {/* The phone's open page */}
      <AnimatePresence>
        {!wide && section === 'tree' && (nodeCanvas || skillCanvases) && (
          <motion.div
            className="fixed inset-0 z-[60] flex items-end justify-center bg-black/60"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={() => (skillPage.model ? skillPage.onAction({ kind: 'back' }) : nodePage.onAction({ kind: 'close' }))}
          >
            <motion.div
              className="max-h-[88vh] w-full max-w-[560px] overflow-y-auto rounded-t-xl gold-scrollbar"
              style={{ background: binding.leather }}
              initial={{ y: '100%' }}
              animate={{ y: 0 }}
              exit={{ y: '100%' }}
              transition={{ duration: 0.3, ease: 'easeOut' }}
              onClick={(e) => e.stopPropagation()}
            >
              <div className="mx-auto my-2 h-1 w-12 rounded-full bg-white/30" />
              <div className="flex flex-col gap-1 px-1 pb-2">{skillCanvases ?? nodeCanvas}</div>
            </motion.div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
};

export default LedgerView;
