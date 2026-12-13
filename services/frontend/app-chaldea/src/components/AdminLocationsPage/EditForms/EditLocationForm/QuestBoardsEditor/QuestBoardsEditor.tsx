/**
 * QuestBoardsEditor — FEAT-222 «Доски объявлений» of one saved location (admin location editor).
 *
 *  - list of the location's boards (inactive ones too) with quest counts, access summary;
 *  - create / edit (BoardForm) and delete (confirm shows how many quests are left without a source);
 *  - per board «Задания доски» = the shared QuestEditor with a board source;
 *  - «Задания без источника» (`?source=none`, FEAT-223: also item / place quests) with «Повесить на доску».
 *
 * Saved separately from the location form; must be rendered OUTSIDE the location <form>
 * (the quest editor has its own buttons and inputs). Tailwind only, no React.FC, 360px+.
 */
import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { useAppSelector } from '../../../../../redux/store';
import { selectPermissions } from '../../../../../redux/slices/userSlice';
import { hasPermission } from '../../../../../utils/permissions';
import { createBoard, deleteBoard, fetchAdminBoards, updateBoard } from '../../../../../api/questBoards';
import { apiErrorMessage } from '../../../../../api/errors';
import type { QuestBoardAdmin, QuestBoardWrite } from '../../../../../types/quests';
import QuestEditor from '../../../../AdminNpcsPage/QuestEditor';
import BoardForm from './BoardForm';
import OrphanQuestsList from './OrphanQuestsList';

interface QuestBoardsEditorProps {
  locationId: number;
}

type OpenPanel = { boardId: number; kind: 'edit' | 'quests' } | null;

const QuestBoardsEditor = ({ locationId }: QuestBoardsEditorProps) => {
  const permissions = useAppSelector(selectPermissions);
  const canRead = hasPermission(permissions, 'locations:read');
  const canEdit = hasPermission(permissions, 'locations:update');

  const [boards, setBoards] = useState<QuestBoardAdmin[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [open, setOpen] = useState<OpenPanel>(null);
  const [deletingId, setDeletingId] = useState<number | null>(null);
  const [showOrphans, setShowOrphans] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setBoards(await fetchAdminBoards(locationId));
    } catch (e) {
      setLoadError(apiErrorMessage(e, 'Не удалось загрузить доски объявлений'));
    } finally {
      setLoading(false);
    }
  }, [locationId]);

  useEffect(() => {
    if (!canRead) return;
    setLoading(true);
    void load();
  }, [load, canRead]);

  if (!canRead) return null;

  const handleCreate = async (body: QuestBoardWrite) => {
    const board = await createBoard(locationId, body);
    toast.success('Доска создана');
    setCreating(false);
    setBoards((prev) => [...prev, board].sort((a, b) => a.sort_order - b.sort_order || a.id - b.id));
  };

  const handleUpdate = async (boardId: number, body: QuestBoardWrite) => {
    const board = await updateBoard(boardId, body);
    toast.success('Доска сохранена');
    setOpen(null);
    setBoards((prev) =>
      prev.map((b) => (b.id === boardId ? board : b)).sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
    );
  };

  const handleDelete = async (board: QuestBoardAdmin) => {
    const questsNote =
      board.quests_count > 0
        ? `\n\nЗаданий на доске: ${board.quests_count}. Они останутся «без источника» (игрокам не видны), взятые сдаются из журнала.`
        : '';
    if (!window.confirm(`Удалить доску «${board.name}»?${questsNote}`)) return;
    setDeletingId(board.id);
    try {
      const res = await deleteBoard(board.id);
      toast.success(
        res.detached_quests > 0 ? `Доска удалена. Заданий без источника: ${res.detached_quests}` : 'Доска удалена',
      );
      setBoards((prev) => prev.filter((b) => b.id !== board.id));
      if (open?.boardId === board.id) setOpen(null);
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось удалить доску'));
    } finally {
      setDeletingId(null);
    }
  };

  const toggle = (boardId: number, kind: 'edit' | 'quests') => {
    const closing = open?.boardId === boardId && open.kind === kind;
    // quest counts may have changed while the quests panel was open
    if (open?.kind === 'quests') void load();
    setOpen(closing ? null : { boardId, kind });
  };

  return (
    <div className="flex flex-col gap-3">
      <span className="text-white/40 text-xs leading-snug">
        Задания с доски берут после поста «Изучить доску» в этой локации. Доски и их задания сохраняются сразу, отдельно
        от формы локации.
      </span>

      {loading ? (
        <div className="flex items-center justify-center py-4">
          <div className="w-6 h-6 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
        </div>
      ) : loadError ? (
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-site-red text-xs">{loadError}</span>
          <button type="button" onClick={() => void load()} className="btn-line !w-auto !text-xs !py-1 !px-3">
            Повторить
          </button>
        </div>
      ) : boards.length === 0 && !creating ? (
        <p className="text-white/50 text-sm">В локации пока нет досок.</p>
      ) : null}

      {!loading &&
        !loadError &&
        boards.map((board) => {
          const conditions = board.access_conditions?.length ?? 0;
          const isEdit = open?.boardId === board.id && open.kind === 'edit';
          const isQuests = open?.boardId === board.id && open.kind === 'quests';
          return (
            <div key={board.id} className="flex flex-col gap-3 rounded-card border border-white/10 p-3 min-w-0">
              <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
                <div className="flex flex-col gap-1 min-w-0 flex-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-white text-sm font-medium break-words">{board.name}</span>
                    {!board.is_active && (
                      <span className="px-2 py-0.5 rounded-full bg-site-red/20 text-site-red text-[10px] font-medium uppercase">
                        Выключена
                      </span>
                    )}
                    {(conditions > 0 || board.faction_id) && (
                      <span
                        className="px-2 py-0.5 rounded-full bg-gold/15 text-gold text-[10px] font-medium uppercase"
                        title="У доски есть условия доступа"
                      >
                        {board.faction_id ? 'Фракция' : ''}
                        {board.faction_id && conditions > 0 ? ' + ' : ''}
                        {conditions > 0 ? `Условий: ${conditions}` : ''}
                      </span>
                    )}
                  </div>
                  {board.description && <span className="text-white/60 text-xs break-words">{board.description}</span>}
                  <span className="text-white/40 text-xs">
                    ID: {board.id} | Порядок: {board.sort_order} | Заданий: {board.quests_count} (активных{' '}
                    {board.active_quests_count})
                  </span>
                </div>
                <div className="flex flex-wrap gap-x-4 gap-y-1 shrink-0">
                  <button
                    type="button"
                    onClick={() => toggle(board.id, 'quests')}
                    className={`text-sm transition-colors ${isQuests ? 'text-gold' : 'text-white hover:text-site-blue'}`}
                  >
                    {isQuests ? 'Скрыть задания' : `Задания (${board.quests_count})`}
                  </button>
                  {canEdit && (
                    <>
                      <button
                        type="button"
                        onClick={() => toggle(board.id, 'edit')}
                        className={`text-sm transition-colors ${isEdit ? 'text-gold' : 'text-white hover:text-site-blue'}`}
                      >
                        {isEdit ? 'Свернуть' : 'Изменить'}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDelete(board)}
                        disabled={deletingId === board.id}
                        className="text-sm text-site-red hover:text-white transition-colors disabled:opacity-50"
                      >
                        {deletingId === board.id ? 'Удаление…' : 'Удалить'}
                      </button>
                    </>
                  )}
                </div>
              </div>

              {isEdit && (
                <BoardForm
                  board={board}
                  onSave={(body) => handleUpdate(board.id, body)}
                  onCancel={() => setOpen(null)}
                />
              )}
              {isQuests && (
                <QuestEditor
                  embedded
                  source={{ kind: 'board', boardId: board.id, boardName: board.name, locationId }}
                />
              )}
            </div>
          );
        })}

      {creating && <BoardForm board={null} onSave={handleCreate} onCancel={() => setCreating(false)} />}

      <div className="flex flex-wrap gap-4">
        {canEdit && !creating && !loading && !loadError && (
          <button type="button" onClick={() => setCreating(true)} className="text-sm text-site-blue hover:text-white transition-colors">
            + Новая доска
          </button>
        )}
        <button
          type="button"
          onClick={() => setShowOrphans((v) => !v)}
          className="text-sm text-white/70 hover:text-white transition-colors"
        >
          {showOrphans ? 'Скрыть задания без источника' : 'Задания без источника'}
        </button>
      </div>

      {showOrphans && (
        <OrphanQuestsList boards={canEdit ? boards : []} onMoved={() => void load()} />
      )}
    </div>
  );
};

export default QuestBoardsEditor;
