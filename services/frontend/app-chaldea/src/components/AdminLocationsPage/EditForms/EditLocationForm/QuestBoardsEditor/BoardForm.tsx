import { useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import QuestConditionListEditor, {
  cleanCondition,
  conditionListProblem,
  conditionsFromRead,
} from '../../../../AdminNpcsPage/QuestConditionListEditor';
import { adminSaveErrorMessage, describeListLoc, validationEntries } from '../../../../AdminNpcsPage/validationErrors';
import { useFactionOptions } from '../../../../Admin/FactionsPage/adminShared';
import { adminGetFaction, type FactionRankAdmin } from '../../../../../api/factions';
import { apiErrorMessage } from '../../../../../api/errors';
import {
  DIALOGUE_CONDITIONS_MAX,
  DIALOGUE_CONDITION_KIND_LABELS,
  QUEST_BOARD_DESCRIPTION_MAX,
  QUEST_BOARD_NAME_MAX,
  QUEST_BOARD_SORT_MAX,
  WORLD_CONDITION_HINTS,
  type DialogueCondition,
  type QuestBoardAdmin,
  type QuestBoardWrite,
} from '../../../../../types/quests';

/*
  FEAT-222: create / edit form of one quest board — name, description, on / off, order,
  «faction board» (faction + minimal rank) and access conditions (all-of, the dialogue-condition editor).
*/

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const OPTION = 'bg-site-dark text-white';
const DIGITS_RE = /^\d*$/;

interface BoardFormState {
  name: string;
  description: string;
  is_active: boolean;
  sort_order: string;
  faction_id: number | null;
  min_faction_rank_id: number | null;
  access_conditions: DialogueCondition[];
}

const fromBoard = (b: QuestBoardAdmin | null): BoardFormState => ({
  name: b?.name ?? '',
  description: b?.description ?? '',
  is_active: b ? b.is_active : true,
  sort_order: String(b?.sort_order ?? 0),
  faction_id: b?.faction_id ?? null,
  min_faction_rank_id: b?.min_faction_rank_id ?? null,
  access_conditions: conditionsFromRead(b?.access_conditions),
});

/** 422 `loc` → «Условие доступа 2» */
const describeBoardLoc = describeListLoc('access_conditions', 'Условие доступа');

interface BoardFormProps {
  board: QuestBoardAdmin | null;
  /** saves the body (POST for a new board, PUT for an existing one) */
  onSave: (body: QuestBoardWrite) => Promise<void>;
  onCancel: () => void;
}

const BoardForm = ({ board, onSave, onCancel }: BoardFormProps) => {
  const [form, setForm] = useState<BoardFormState>(() => fromBoard(board));
  const [saving, setSaving] = useState(false);
  const [conditionErrors, setConditionErrors] = useState<Record<number, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const { factions, error: factionsError } = useFactionOptions();
  const [ranks, setRanks] = useState<FactionRankAdmin[]>([]);

  useEffect(() => {
    if (!form.faction_id) {
      setRanks([]);
      return undefined;
    }
    let alive = true;
    adminGetFaction(form.faction_id)
      .then((d) => alive && setRanks([...d.ranks].sort((a, b) => a.sort_order - b.sort_order)))
      .catch((e) => alive && toast.error(apiErrorMessage(e, 'Не удалось загрузить звания фракции')));
    return () => {
      alive = false;
    };
  }, [form.faction_id]);

  const handleSave = async () => {
    setFormError(null);
    const name = form.name.trim();
    if (!name) {
      setFormError('Укажите название доски');
      return;
    }
    const sort = form.sort_order === '' ? 0 : Number(form.sort_order);
    if (!Number.isInteger(sort) || sort < 0 || sort > QUEST_BOARD_SORT_MAX) {
      setFormError(`Порядок — целое число от 0 до ${QUEST_BOARD_SORT_MAX}`);
      return;
    }
    const problem = conditionListProblem(
      form.access_conditions,
      DIALOGUE_CONDITIONS_MAX,
      'Условие доступа',
      DIALOGUE_CONDITION_KIND_LABELS.map((k) => k.value),
    );
    if (problem) {
      setFormError(problem);
      return;
    }
    const body: QuestBoardWrite = {
      name,
      description: form.description.trim() || null,
      is_active: form.is_active,
      sort_order: sort,
      faction_id: form.faction_id,
      min_faction_rank_id: form.faction_id ? form.min_faction_rank_id : null,
      access_conditions: form.access_conditions.length ? form.access_conditions.map(cleanCondition) : null,
    };
    setSaving(true);
    setConditionErrors({});
    try {
      await onSave(body);
    } catch (err) {
      const message = adminSaveErrorMessage(err, 'Не удалось сохранить доску', describeBoardLoc);
      setFormError(message);
      toast.error(message);
      const errors: Record<number, string> = {};
      for (const { loc, msg } of validationEntries(err)) {
        const at = loc.indexOf('access_conditions');
        const index = at >= 0 ? loc[at + 1] : undefined;
        if (typeof index === 'number') errors[index] = errors[index] ?? msg;
      }
      setConditionErrors(errors);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="flex flex-col gap-4 bg-white/[0.03] rounded-card p-3 sm:p-4">
      <div className="grid grid-cols-1 sm:grid-cols-[1fr_120px] gap-4">
        <label className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Название</span>
          <input
            value={form.name}
            maxLength={QUEST_BOARD_NAME_MAX}
            onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
            placeholder="Доска старосты"
            className="input-underline w-full"
          />
        </label>
        <label className="flex flex-col gap-1 min-w-0">
          <span className={LABEL}>Порядок</span>
          <input
            inputMode="numeric"
            value={form.sort_order}
            onChange={(e) => DIGITS_RE.test(e.target.value) && setForm((p) => ({ ...p, sort_order: e.target.value }))}
            className="input-underline w-full"
          />
        </label>
      </div>

      <label className="flex flex-col gap-1 min-w-0">
        <span className={LABEL}>
          Описание ({form.description.length}/{QUEST_BOARD_DESCRIPTION_MAX})
        </span>
        <textarea
          value={form.description}
          maxLength={QUEST_BOARD_DESCRIPTION_MAX}
          onChange={(e) => setForm((p) => ({ ...p, description: e.target.value }))}
          rows={2}
          className="textarea-bordered text-sm"
          placeholder="Короткое описание, которое игрок видит на вкладке «Доска»"
        />
      </label>

      <label className="flex items-center gap-2 cursor-pointer select-none">
        <input
          type="checkbox"
          checked={form.is_active}
          onChange={(e) => setForm((p) => ({ ...p, is_active: e.target.checked }))}
          className="w-4 h-4 accent-gold"
        />
        <span className="text-white/80 text-sm">Включена (выключенную доску игроки не видят)</span>
      </label>

      {/* «Доска фракции» */}
      <div className="flex flex-col gap-2">
        <span className={LABEL}>Фракция</span>
        {factionsError ? (
          <p className="text-site-red text-xs">{factionsError}</p>
        ) : (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <select
              value={form.faction_id ?? ''}
              onChange={(e) => {
                const id = e.target.value === '' ? null : Number(e.target.value);
                setForm((p) => ({ ...p, faction_id: id, min_faction_rank_id: null }));
              }}
              className="input-underline w-full"
            >
              <option value="" className={OPTION}>— Для всех —</option>
              {factions.map((f) => (
                <option key={f.id} value={f.id} className={OPTION}>
                  {f.is_secret ? `${f.name} (тайная)` : f.name}
                </option>
              ))}
            </select>
            <select
              value={form.min_faction_rank_id ?? ''}
              disabled={!form.faction_id}
              onChange={(e) =>
                setForm((p) => ({ ...p, min_faction_rank_id: e.target.value === '' ? null : Number(e.target.value) }))
              }
              className="input-underline w-full disabled:opacity-50"
            >
              <option value="" className={OPTION}>Любой участник</option>
              {ranks.map((r, i) => (
                <option key={r.id} value={r.id} className={OPTION}>
                  {i + 1}. {r.name}
                </option>
              ))}
            </select>
          </div>
        )}
        <span className="text-white/40 text-xs leading-snug">
          Не-члены видят доску закрытой; у тайной фракции вместо названия — «Закрыто».
        </span>
      </div>

      {/* Access conditions (all-of) */}
      <div className="flex flex-col gap-2">
        <span className={LABEL}>
          Условия доступа ({form.access_conditions.length}/{DIALOGUE_CONDITIONS_MAX})
        </span>
        <span className="text-white/40 text-xs leading-snug">
          Нужны все условия. Без доступа доска видна с замком и списком «Нужно: …», объявления не читаются.
        </span>
        <QuestConditionListEditor
          conditions={form.access_conditions}
          onChange={(access_conditions) => setForm((p) => ({ ...p, access_conditions }))}
          kinds={DIALOGUE_CONDITION_KIND_LABELS}
          defaultKind="min_level"
          max={DIALOGUE_CONDITIONS_MAX}
          regionDefaultHint="По умолчанию — край локации доски"
          hints={WORLD_CONDITION_HINTS}
          errors={conditionErrors}
        />
      </div>

      {formError && <p className="text-site-red text-xs">{formError}</p>}

      <div className="flex flex-col sm:flex-row gap-3">
        <button
          type="button"
          onClick={() => void handleSave()}
          disabled={saving}
          className="btn-blue !text-sm !px-6 !py-2 disabled:opacity-50"
        >
          {saving ? 'Сохранение...' : board ? 'Сохранить доску' : 'Создать доску'}
        </button>
        <button type="button" onClick={onCancel} className="btn-line !w-auto !px-6 !text-sm">
          Отмена
        </button>
      </div>
    </div>
  );
};

export default BoardForm;
