import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { fetchOrphanQuests, moveQuestToBoard, type OrphanQuestItem } from '../../../../../api/questBoards';
import { apiErrorMessage } from '../../../../../api/errors';
import type { QuestBoardAdmin } from '../../../../../types/quests';

/*
  FEAT-222: «Задания без источника» (`?source=none`, the whole world) — board quests whose board was deleted;
  FEAT-223: also item quests without any linked item and place quests whose location was deleted.
  Players do not see them; here they can be hung on a board of this location.
*/

const OPTION = 'bg-site-dark text-white';

/** FEAT-223: why the quest has no source */
const orphanReason = (q: OrphanQuestItem): string => {
  switch (q.source_type) {
    case 'item':
      return 'Записка: не привязан ни один предмет';
    case 'place':
      return 'Находка: локация удалена';
    default:
      return 'Доска удалена';
  }
};

interface OrphanQuestsListProps {
  /** boards of the current location (targets of «Повесить на доску») */
  boards: QuestBoardAdmin[];
  /** after a quest was hung on a board (board counts changed) */
  onMoved: () => void;
}

const OrphanQuestsList = ({ boards, onMoved }: OrphanQuestsListProps) => {
  const [quests, setQuests] = useState<OrphanQuestItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [target, setTarget] = useState<Record<number, number>>({});
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setQuests(await fetchOrphanQuests());
    } catch (e) {
      setError(apiErrorMessage(e, 'Не удалось загрузить задания без источника'));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const hang = async (questId: number) => {
    const boardId = target[questId] ?? boards[0]?.id;
    if (!boardId) {
      toast.error('В этой локации нет досок — сначала создайте доску');
      return;
    }
    setBusyId(questId);
    try {
      await moveQuestToBoard(questId, boardId);
      toast.success('Задание повешено на доску');
      setQuests((prev) => prev.filter((q) => q.id !== questId));
      onMoved();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось повесить задание на доску'));
    } finally {
      setBusyId(null);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-4">
        <div className="w-6 h-6 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
      </div>
    );
  }
  if (error) {
    return (
      <div className="flex flex-wrap items-center gap-3">
        <span className="text-site-red text-xs">{error}</span>
        <button type="button" onClick={() => void load()} className="btn-line !w-auto !text-xs !py-1 !px-3">
          Повторить
        </button>
      </div>
    );
  }
  if (quests.length === 0) {
    return <p className="text-white/50 text-sm">Заданий без источника нет.</p>;
  }

  return (
    <div className="flex flex-col gap-2">
      <span className="text-white/40 text-xs leading-snug">
        Их доска, локация находки или предметы-записки удалены: игрокам они не попадаются, взятые сдаются из журнала.
        Можно повесить на доску здесь или открыть у предмета / в «Находках» локации. Список по всему миру.
      </span>
      {quests.map((q) => (
        <div
          key={q.id}
          className="flex flex-col sm:flex-row sm:items-center gap-2 bg-white/[0.03] rounded-card p-3 min-w-0"
        >
          <div className="flex flex-col min-w-0 flex-1">
            <span className="text-white text-sm truncate">{q.title}</span>
            <span className="text-white/40 text-xs">
              ID: {q.id} | {orphanReason(q)}
              {q.customer_text ? ` | Заказчик: ${q.customer_text}` : ''}
              {q.is_active ? '' : ' | Неактивно'}
            </span>
          </div>
          {boards.length > 0 ? (
            <div className="flex flex-col sm:flex-row gap-2 sm:items-center">
              <select
                value={target[q.id] ?? boards[0].id}
                onChange={(e) => setTarget((prev) => ({ ...prev, [q.id]: Number(e.target.value) }))}
                className="input-underline !text-sm w-full sm:w-[200px]"
              >
                {boards.map((b) => (
                  <option key={b.id} value={b.id} className={OPTION}>
                    {b.name}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => void hang(q.id)}
                disabled={busyId === q.id}
                className="btn-line !w-auto !text-xs !py-1.5 !px-3 disabled:opacity-50"
              >
                {busyId === q.id ? 'Переносим…' : 'Повесить на доску'}
              </button>
            </div>
          ) : (
            <span className="text-white/40 text-xs">Создайте доску в этой локации, чтобы повесить задание</span>
          )}
        </div>
      ))}
    </div>
  );
};

export default OrphanQuestsList;
