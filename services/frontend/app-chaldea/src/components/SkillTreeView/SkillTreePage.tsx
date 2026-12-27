import { lazy, Suspense, useEffect, useCallback, useMemo, useState } from 'react';
import toast from 'react-hot-toast';
import axios from 'axios';
import { useAppDispatch, useAppSelector } from '../../redux/store';
import {
  fetchClassTree,
  fetchTreeProgress,
  fetchSubclassTrees,
} from '../../redux/actions/playerTreeActions';
import {
  setSelectedNodeId,
  clearPlayerTree,
} from '../../redux/slices/playerTreeSlice';
import { HeaderToggle, useFullscreenPage } from '../CommonComponents/Fullscreen/fullscreen';
import useNodePage from './useNodePage';
import useCharacterDamage from './useCharacterDamage';
import useSkillPage from './useSkillPage';
import useCharacterDossier from './useCharacterDossier';
import useCharacterPerks from './useCharacterPerks';
import useSubclassRegistry from '../../hooks/useSubclassRegistry';
import type { ShelfBook } from './Books3D/BookTableScene';
import type {
  FullClassTreeResponse,
  CharacterTreeProgressResponse,
} from './types';
import { isWebGLAvailable } from '../pages/BattlePage/Arena3D/webgl';

// three.js is heavy and only the books need it, so it loads on demand.
const BookTableScene = lazy(() => import('./Books3D/BookTableScene'));
// The flat book draws with the 3D books' page painters, which bring three.js along: on demand too.
const LedgerView = lazy(() => import('./Ledger2D/LedgerView'));

type TreeViewMode = 'wheel' | 'books';

/** Where the player's choice of view is remembered, per browser. */
const VIEW_MODE_KEY = 'skillTree.viewMode';

/** Screens at least this wide count as a computer: the same line the page draws for the whole wheel. */
const WIDE_SCREEN_QUERY = '(min-width: 768px)';

/**
 * The player's own choice if they have made one; otherwise the books on a
 * computer and the wheel on a phone.
 */
const readViewMode = (): TreeViewMode => {
  let saved: string | null = null;
  try {
    saved = localStorage.getItem(VIEW_MODE_KEY);
  } catch {
    // Nothing remembered; fall through to the default for this screen.
  }
  if (saved === 'books' || saved === 'wheel') return saved;
  return window.matchMedia(WIDE_SCREEN_QUERY).matches ? 'books' : 'wheel';
};

/** DB class ids, in the order they are laid out around the combined wheel. */
const CLASS_IDS = [1, 2, 3] as const;

const CLASS_LABELS: Record<number, string> = {
  1: 'Воин',
  2: 'Плут',
  3: 'Маг',
};

const SkillTreePage = () => {
  const dispatch = useAppDispatch();
  const user = useAppSelector((state) => state.user);
  const character = user.character;
  const authInitialized = user.authInitialized;
  const characterId = character?.id ?? null;
  const classId = (character as Record<string, unknown>)?.id_class as number | undefined;

  const { tree: classTree, progress: classProgress, selectedNodeId, loading, error, subclassTrees } = useAppSelector(
    (state) => state.playerTree
  );

  // Other classes' trees — reference only, never choosable.
  const [otherTrees, setOtherTrees] = useState<FullClassTreeResponse[]>([]);

  // In both views, the chosen subclass is a later chapter of the class's book:
  // its tree and the player's progress in it, loaded as soon as one is chosen
  // so its ribbon is there to follow; and whether the book lies open at it.
  const [bookChapter, setBookChapter] = useState<{
    tree: FullClassTreeResponse;
    progress: CharacterTreeProgressResponse | null;
  } | null>(null);
  const [atChapter, setAtChapter] = useState(false);

  // The 3D books need WebGL; without it, and whenever the player prefers, the
  // same books lie open flat (FEAT-270).
  const webglAvailable = useMemo(() => isWebGLAvailable(), []);
  const [viewMode, setViewMode] = useState<TreeViewMode>(readViewMode);
  const showsBooks = webglAvailable && viewMode === 'books';
  const booksLoading = (
    <div className="flex h-full items-center justify-center">
      <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
    </div>
  );
  // The player's passport, laid on the table beside their book.
  const dossier = useCharacterDossier(characterId, showsBooks);
  // Their perks: the stars of the celestial sphere on the table, or of the flat chart.
  const perks = useCharacterPerks(characterId, true);
  const handleViewMode = useCallback((mode: TreeViewMode) => {
    setViewMode(mode);
    try {
      localStorage.setItem(VIEW_MODE_KEY, mode);
    } catch {
      // Not remembered across visits; the switch itself still works.
    }
  }, []);

  // FEAT-188: subclass passives for the subclass_choice nodes. Every class's
  // trees can be on screen (the other classes for reference), so the whole
  // registry is loaded once rather than per class.
  const { passives: subclassPassives, error: subclassRegistryError } = useSubclassRegistry(!!classTree);
  useEffect(() => {
    if (subclassRegistryError) toast.error(`Пассивки подклассов: ${subclassRegistryError}`);
  }, [subclassRegistryError]);

  // Load class tree on mount
  useEffect(() => {
    if (!classId) return;
    dispatch(fetchClassTree(classId));
    return () => {
      dispatch(clearPlayerTree());
    };
  }, [dispatch, classId]);

  // Load the other classes' trees for reference. A class without a tree yet
  // simply drops out — that is not an error worth showing the player.
  useEffect(() => {
    if (!classId) return;
    let cancelled = false;
    const ids = CLASS_IDS.filter((id) => id !== classId);
    Promise.all(
      ids.map((id) =>
        axios
          .get<FullClassTreeResponse>(`/skills/class_trees/by_class/${id}`)
          .then((res) => res.data)
          .catch(() => null),
      ),
    ).then((results) => {
      if (cancelled) return;
      setOtherTrees(results.filter((t): t is FullClassTreeResponse => t !== null));
    });
    return () => {
      cancelled = true;
    };
  }, [classId]);

  // Load progress + subclass trees after class tree loaded
  useEffect(() => {
    if (!classTree || !characterId) return;
    dispatch(fetchTreeProgress({ treeId: classTree.id, characterId }));
    dispatch(fetchSubclassTrees(classTree.id));
  }, [dispatch, classTree?.id, characterId]);

  useEffect(() => {
    if (error) toast.error(error);
  }, [error]);

  /** Every class tree we have, ordered by class id so sectors stay stable. */
  const allTrees = useMemo(() => {
    // Right after switching characters the store can still hold the previous
    // character's class tree while the others are already the new set; never
    // let one class appear twice.
    const trees = classTree
      ? [classTree, ...otherTrees.filter((t) => t.class_id !== classTree.class_id)]
      : otherTrees;
    return [...trees].sort((a, b) => a.class_id - b.class_id);
  }, [classTree, otherTrees]);

  // The books hold every class's tree, whatever the screen size; only the
  // player's own carries progress.
  const shelf = useMemo(
    () =>
      allTrees.map((tree) => ({
        classId: tree.class_id,
        title: CLASS_LABELS[tree.class_id] ?? tree.name,
        own: tree.class_id === classId,
        tree,
        progress: tree.class_id === classId ? classProgress : null,
      })),
    [allTrees, classId, classProgress],
  );

  const handleNodeClick = useCallback(
    (nodeId: number) => {
      dispatch(setSelectedNodeId(nodeId));
    },
    [dispatch]
  );

  const handleClosePanel = useCallback(() => {
    dispatch(setSelectedNodeId(null));
  }, [dispatch]);

  const refreshChapterProgress = useCallback(
    (treeId: number) => {
      if (!characterId) return;
      axios
        .get<CharacterTreeProgressResponse>(`/skills/class_trees/${treeId}/progress/${characterId}`)
        .then((res) => setBookChapter((ch) => (ch && ch.tree.id === treeId ? { ...ch, progress: res.data } : ch)))
        .catch(() => toast.error('Ошибка обновления прогресса подкласса'));
    },
    [characterId],
  );

  const handleRefreshProgress = useCallback(() => {
    // A choice in either chapter can change what the other shows.
    if (classTree && characterId) dispatch(fetchTreeProgress({ treeId: classTree.id, characterId }));
    if (bookChapter) refreshChapterProgress(bookChapter.tree.id);
  }, [dispatch, bookChapter, refreshChapterProgress, classTree, characterId]);

  /** A chosen subclass's page leads on to its chapter, once its tree is there to turn to. */
  const handleNavigateToSubclass = useCallback(() => {
    if (!bookChapter) {
      toast.error(subclassTrees.length === 0 ? 'Деревья подклассов ещё не созданы' : 'Дерево этого подкласса ещё не загружено');
      return;
    }
    setAtChapter(true);
    dispatch(setSelectedNodeId(null));
  }, [bookChapter, subclassTrees.length, dispatch]);

  // The opened node is written onto the left-hand page of its book.
  // The subclass chosen on the class's tree, if its own tree exists yet.
  const chosenSubclassTreeId = useMemo(() => {
    if (!classTree || !classProgress) return null;
    const chosen = new Set(classProgress.chosen_nodes.map((c) => c.node_id));
    const key = classTree.nodes.find((n) => n.node_type === 'subclass_choice' && chosen.has(n.id))?.subclass_key;
    return key ? subclassTrees.find((st) => st.subclass_key === key)?.id ?? null : null;
  }, [classTree, classProgress, subclassTrees]);

  useEffect(() => {
    if (chosenSubclassTreeId === null || !characterId) {
      setBookChapter(null);
      setAtChapter(false);
      return;
    }
    let cancelled = false;
    Promise.all([
      axios.get<FullClassTreeResponse>(`/skills/admin/class_trees/${chosenSubclassTreeId}/full`),
      axios
        .get<CharacterTreeProgressResponse>(`/skills/class_trees/${chosenSubclassTreeId}/progress/${characterId}`)
        .catch(() => ({ data: null })),
    ])
      .then(([treeRes, progressRes]) => {
        if (!cancelled) setBookChapter({ tree: treeRes.data, progress: progressRes.data });
      })
      .catch(() => {
        if (!cancelled) toast.error('Ошибка загрузки дерева подкласса');
      });
    return () => {
      cancelled = true;
    };
  }, [chosenSubclassTreeId, characterId]);

  // Every book, the player's own carrying its subclass chapter once there is one.
  const bookShelf = useMemo(
    (): ShelfBook[] =>
      shelf.map((b) => {
        if (!b.own || !bookChapter) return b;
        const title = bookChapter.tree.subclass_name ?? bookChapter.tree.name;
        return {
          ...b,
          chapter: {
            title,
            tree: bookChapter.tree,
            progress: bookChapter.progress,
            intro: [
              bookChapter.tree.description ||
                `Здесь путь ${title} продолжается с того места, где кончилось древо класса.`,
            ],
          },
        };
      }),
    [shelf, bookChapter],
  );

  const bookNode = useMemo(() => {
    if (selectedNodeId === null) return null;
    const trees = bookShelf.flatMap((b) => [
      { tree: b.tree, progress: b.progress, own: b.own },
      ...(b.chapter ? [{ tree: b.chapter.tree, progress: b.chapter.progress, own: true }] : []),
    ]);
    for (const book of trees) {
      const node = book.tree.nodes.find((n) => n.id === selectedNodeId);
      if (node) return { node, book };
    }
    return null;
  }, [selectedNodeId, bookShelf]);
  // Upgrading a skill from its node's page turns the book to the skill's own card; reading
  // about one opens a glance at it — picture, name, description — with no numbers or buttons.
  const [skillPageId, setSkillPageId] = useState<number | null>(null);
  const [skillGlance, setSkillGlance] = useState<{ note: string | null } | null>(null);
  const handleUpgradeSkill = useCallback((skillId: number) => {
    setSkillGlance(null);
    setSkillPageId(skillId);
  }, []);
  const handleViewSkill = useCallback(
    (skillId: number, foreign: boolean) => {
      const learned = !foreign && !!classProgress?.purchased_skills.some((p) => p.skill_id === skillId);
      const chapterLearned = !foreign && !!bookChapter?.progress?.purchased_skills.some((p) => p.skill_id === skillId);
      setSkillGlance({
        note: learned || chapterLearned ? null : foreign ? 'Навык другого класса.' : 'Навык ещё не изучен — изучите его на странице узла.',
      });
      setSkillPageId(skillId);
    },
    [classProgress, bookChapter],
  );
  // The character's damage, so a skill's hit reads as what they would deal now.
  const characterDamage = useCharacterDamage(characterId, classId, true);
  const closeSkillPage = useCallback(() => setSkillPageId(null), []);
  const skillPage = useSkillPage({
    skillId: skillPageId,
    characterId,
    glance: skillGlance,
    damage: characterDamage,
    onBack: closeSkillPage,
    onRefresh: handleRefreshProgress,
  });
  /** Leaving a book, or shutting it, puts away whatever was open in it, and its place in it. */
  const handleLeaveBook = useCallback(() => {
    setSkillPageId(null);
    setAtChapter(false);
    handleClosePanel();
  }, [handleClosePanel]);
  /** The chapter ribbon: turn to the subclass chapter, or back to the class's. */
  const handleToggleChapter = useCallback(() => {
    setSkillPageId(null);
    handleClosePanel();
    setAtChapter((v) => !v);
  }, [handleClosePanel]);

  const nodePage = useNodePage({
    node: bookNode?.node ?? null,
    tree: bookNode?.book.tree ?? null,
    progress: bookNode?.book.progress ?? null,
    readOnly: bookNode ? !bookNode.book.own : true,
    characterId,
    onClose: handleClosePanel,
    onRefresh: handleRefreshProgress,
    onNavigateToSubclass:
      bookNode?.book.own && bookNode.node.node_type === 'subclass_choice' ? handleNavigateToSubclass : undefined,
    onUpgradeSkill: handleUpgradeSkill,
    onViewSkill: handleViewSkill,
    passives: subclassPassives,
  });


  // The 3D books take the whole screen under the site header — once they are on the table.
  const booksOnTable =
    showsBooks && authInitialized && user.status !== 'loading' && !!user.id && !!characterId && !!classId && shelf.length > 0;
  const { top: headerTop, headerHidden, toggleHeader } = useFullscreenPage(booksOnTable);

  // Auth loading
  if (!authInitialized || user.status === 'loading') {
    return (
      <div className="flex items-center justify-center py-32">
        <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  // Not logged in
  if (!user.id) {
    return (
      <div className="flex flex-col items-center justify-center py-32">
        <h2 className="gold-text text-3xl font-medium uppercase mb-4">Навыки</h2>
        <p className="text-white/50 text-lg">Войдите в аккаунт, чтобы просматривать навыки.</p>
      </div>
    );
  }

  // No character
  if (!characterId || !classId) {
    return (
      <div className="flex flex-col items-center justify-center py-32">
        <h2 className="gold-text text-3xl font-medium uppercase mb-4">Навыки</h2>
        <p className="text-white/50 text-lg">Создайте персонажа, чтобы открыть дерево навыков.</p>
      </div>
    );
  }

  // Loading tree
  if (loading && shelf.length === 0) {
    return (
      <div className="flex items-center justify-center py-32">
        <div className="w-8 h-8 border-2 border-gold border-t-transparent rounded-full animate-spin" />
      </div>
    );
  }

  // No tree
  if (!loading && shelf.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-32">
        <h2 className="gold-text text-3xl font-medium uppercase mb-4">Навыки</h2>
        <p className="text-white/50 text-lg">Дерево навыков в разработке</p>
      </div>
    );
  }

  /** Flat or 3D: the books either way, laid flat or on the table. */
  const viewSwitch = webglAvailable && (
    <div className="flex rounded-lg bg-black/50 backdrop-blur-sm p-1 gap-1">
      {(
        [
          ['wheel', 'Схема'],
          ['books', 'Книги'],
        ] as const
      ).map(([mode, label]) => (
        <button
          key={mode}
          onClick={() => handleViewMode(mode)}
          className={`rounded-md px-3 py-1.5 text-xs uppercase tracking-wide transition-colors duration-200 ${
            viewMode === mode ? 'bg-white/10 text-gold' : 'text-white/50 hover:text-white'
          }`}
        >
          {label}
        </button>
      ))}
    </div>
  );

  // The table is laid only once the player's own book is on it, so the view
  // opens on their class rather than on whichever book happened to arrive first.
  const ownBookReady = bookShelf.some((b) => b.own);

  if (!showsBooks) {
    return (
      // On a phone the page reaches nearly to the screen's edges: the site's own margins are given back.
      <div className="-mx-8 w-[calc(100%+4rem)] px-1.5 py-4 md:mx-0 md:w-full md:px-6">
        <div className="mx-auto flex w-full max-w-[1500px] flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h2 className="gold-text text-lg font-medium uppercase">Древо навыков</h2>
              {classProgress && (
                <p className="text-white/40 text-[11px]">
                  Уровень {classProgress.character_level} &middot; Опыт: {classProgress.active_experience}
                </p>
              )}
            </div>
            {viewSwitch}
          </div>
          <Suspense fallback={booksLoading}>
            {!ownBookReady ? (
              booksLoading
            ) : (
              <LedgerView
                books={bookShelf}
                initialClassId={classId}
                selectedNodeId={selectedNodeId}
                onNodeClick={handleNodeClick}
                onLeaveBook={handleLeaveBook}
                nodePage={nodePage}
                skillPage={skillPage}
                atChapter={atChapter}
                onToggleChapter={handleToggleChapter}
                perks={perks}
              />
            )}
          </Suspense>
        </div>
        {nodePage.modals}
      </div>
    );
  }

  return (
    <div className="w-full py-4 keep-gold">
      {/* The whole screen is the books' room: no page showing round the site header. */}
      <div className="fixed inset-0 z-0 bg-[#12121e]" />
      <HeaderToggle top={headerTop} hidden={headerHidden} onToggle={toggleHeader} />
      <div className="fixed inset-x-0 bottom-0 z-0" style={{ top: headerTop }}>
        <div className="absolute inset-0 overflow-hidden bg-[#12121e]">
          <Suspense fallback={booksLoading}>
            {!ownBookReady ? (
              booksLoading
            ) : (
              <BookTableScene
                books={bookShelf}
                initialClassId={classId}
                onNodeClick={handleNodeClick}
                nodePage={nodePage.model}
                onNodeAction={nodePage.onAction}
                skillPage={skillPage.model}
                onSkillAction={skillPage.onAction}
                onLeaveBook={handleLeaveBook}
                atChapter={atChapter}
                onToggleChapter={handleToggleChapter}
                passport={dossier.passport}
                currentGameYear={dossier.currentGameYear}
                perks={perks}
              />
            )}
          </Suspense>
        </div>
        {viewSwitch && <div className="absolute bottom-3 left-1/2 -translate-x-1/2 z-10">{viewSwitch}</div>}
        {/* Windows opened from a node's page in a book */}
        {nodePage.modals}
      </div>
    </div>
  );
};

export default SkillTreePage;
