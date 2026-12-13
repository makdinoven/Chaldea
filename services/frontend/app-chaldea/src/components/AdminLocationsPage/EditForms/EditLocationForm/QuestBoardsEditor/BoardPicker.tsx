import { useEffect, useState } from 'react';
import { EntityPicker } from '../../../../Admin/DungeonsPage/editor/pickers';
import { fetchAdminBoards } from '../../../../../api/questBoards';
import { apiErrorMessage } from '../../../../../api/errors';
import type { QuestBoardAdmin } from '../../../../../types/quests';

/*
  FEAT-222: picks a quest board — first the location (search by name), then one of its boards.
  Used by the quest editor (move a quest to a board) and by the «Задания без доски» list.
*/

const OPTION = 'bg-site-dark text-white';

interface BoardPickerProps {
  locationId: number | null;
  boardId: number | null;
  onLocationChange: (locationId: number | null) => void;
  onBoardChange: (boardId: number | null) => void;
  /** hide the location search (the boards of a fixed location) */
  fixedLocation?: boolean;
}

const BoardPicker = ({ locationId, boardId, onLocationChange, onBoardChange, fixedLocation = false }: BoardPickerProps) => {
  const [boards, setBoards] = useState<QuestBoardAdmin[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!locationId) {
      setBoards([]);
      setError(null);
      return undefined;
    }
    let alive = true;
    setLoading(true);
    setError(null);
    fetchAdminBoards(locationId)
      .then((list) => alive && setBoards(list))
      .catch((e) => alive && setError(apiErrorMessage(e, 'Не удалось загрузить доски локации')))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [locationId]);

  return (
    <div className="flex flex-col sm:flex-row gap-2 min-w-0">
      {!fixedLocation && (
        <div className="w-full sm:w-[240px] min-w-0">
          <EntityPicker
            kind="location"
            value={locationId}
            onChange={(id) => {
              onLocationChange(id);
              onBoardChange(null);
            }}
          />
        </div>
      )}
      <div className="flex flex-col gap-1 w-full sm:w-[240px] min-w-0">
        <select
          value={boardId ?? ''}
          disabled={!locationId || loading}
          onChange={(e) => onBoardChange(e.target.value ? Number(e.target.value) : null)}
          className="input-underline !text-sm w-full disabled:opacity-50"
        >
          <option value="" className={OPTION}>
            {!locationId ? '— Сначала локация —' : loading ? 'Загрузка…' : boards.length ? '— Доска —' : 'В локации нет досок'}
          </option>
          {boards.map((b) => (
            <option key={b.id} value={b.id} className={OPTION}>
              {b.name}
              {b.is_active ? '' : ' (выключена)'}
            </option>
          ))}
          {boardId != null && !loading && !boards.some((b) => b.id === boardId) && (
            <option value={boardId} className={OPTION}>Доска #{boardId}</option>
          )}
        </select>
        {error && <span className="text-site-red text-xs">{error}</span>}
      </div>
    </div>
  );
};

export default BoardPicker;
