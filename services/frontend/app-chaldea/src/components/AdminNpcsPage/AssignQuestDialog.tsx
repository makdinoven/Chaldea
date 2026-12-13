import { useState } from 'react';
import toast from 'react-hot-toast';
import ModalShell from '../CommonComponents/ModalShell/ModalShell';
import { EntityListPicker } from '../Admin/DungeonsPage/editor/pickers';
import { apiErrorMessage } from '../../api/errors';
import {
  QUEST_ASSIGN_MAX_CHARACTERS,
  QUEST_ASSIGN_MESSAGE_MAX,
  QUEST_ASSIGN_MODE_LABELS,
  assignQuest,
  type QuestAssignMode,
  type QuestAssignResult,
} from '../../api/questAssignmentsAdmin';

/*
  FEAT-224: «Выдать персонажу» — a GM gives a quest (of any source) to up to 50 characters: offered (the player
  decides) or straight into the journal, optionally ignoring the requirements, with a short message signed
  «Летописец». The answer is per character; the dialog stays open to show it.
*/

interface AssignQuestDialogProps {
  questId: number;
  questTitle: string;
  /** Party quest: every pick is redirected to the party leader */
  isParty?: boolean;
  onClose: () => void;
  /** Called after a successful request (whatever the per-character outcome) */
  onAssigned?: () => void;
}

const MODES: QuestAssignMode[] = ['offer', 'direct'];

const MODE_HINTS: Record<QuestAssignMode, string> = {
  offer: 'Игрок получит уведомление и сам решит — принять или отказаться.',
  direct: 'Задание сразу появится в активных у персонажа (подземелье и «без сознания» не мешают).',
};

const RESULT_STYLES: Record<QuestAssignResult['status'], { mark: string; label: string; className: string }> = {
  offered: { mark: '✓', label: 'предложено', className: 'text-stat-energy' },
  assigned: { mark: '✓', label: 'выдано', className: 'text-stat-energy' },
  failed: { mark: '✗', label: 'не выдано', className: 'text-site-red' },
};

const AssignQuestDialog = ({ questId, questTitle, isParty = false, onClose, onAssigned }: AssignQuestDialogProps) => {
  const [characterIds, setCharacterIds] = useState<number[]>([]);
  const [mode, setMode] = useState<QuestAssignMode>('offer');
  const [ignoreRequirements, setIgnoreRequirements] = useState(false);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<QuestAssignResult[] | null>(null);

  const overLimit = characterIds.length > QUEST_ASSIGN_MAX_CHARACTERS;

  const submit = async () => {
    if (!characterIds.length) {
      toast.error('Выберите хотя бы одного персонажа');
      return;
    }
    if (overLimit) {
      toast.error(`За раз — не больше ${QUEST_ASSIGN_MAX_CHARACTERS} персонажей`);
      return;
    }
    setBusy(true);
    try {
      const res = await assignQuest(questId, {
        character_ids: characterIds,
        mode,
        ignore_requirements: ignoreRequirements,
        message: message.trim() || null,
      });
      const list = Array.isArray(res.results) ? res.results : [];
      setResults(list);
      const ok = list.filter((r) => r.status !== 'failed').length;
      const failed = list.length - ok;
      if (ok && !failed) toast.success(mode === 'offer' ? 'Задание предложено' : 'Задание выдано');
      else if (ok) toast(`Выдано: ${ok}, не выдано: ${failed}`, { duration: 6000 });
      else toast.error('Никому не выдано — причины в списке');
      if (ok) setCharacterIds([]);
      onAssigned?.();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось выдать задание'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      open
      onClose={onClose}
      title="Выдать персонажу"
      size="md"
      closeOnBackdrop={false}
      dismissible={!busy}
      footer={
        <>
          <button type="button" className="btn-line w-full sm:w-auto !text-xs !py-2 !px-5" onClick={onClose} disabled={busy}>
            Закрыть
          </button>
          <button
            type="button"
            className="btn-blue w-full sm:w-auto !py-2 !px-5 !text-xs disabled:opacity-50"
            onClick={submit}
            disabled={busy || !characterIds.length || overLimit}
          >
            {busy ? 'Выдача...' : 'Выдать'}
          </button>
        </>
      }
    >
      <div className="flex flex-col gap-5 min-w-0">
        <p className="text-white/80 text-sm break-words">
          Задание: <span className="text-white font-medium">«{questTitle}»</span>
        </p>

        {isParty && (
          <p className="text-gold/90 text-xs leading-snug">
            Групповое задание получит лидер отряда выбранного персонажа. Персонаж не в отряде — выдача отклоняется.
          </p>
        )}

        {/* Who */}
        <div className="flex flex-col gap-1.5 min-w-0">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Персонажи ({characterIds.length}/{QUEST_ASSIGN_MAX_CHARACTERS})
          </span>
          <EntityListPicker kind="character" ids={characterIds} onChange={setCharacterIds} />
          {overLimit && (
            <span className="text-site-red text-xs">За раз — не больше {QUEST_ASSIGN_MAX_CHARACTERS} персонажей</span>
          )}
        </div>

        {/* How */}
        <div className="flex flex-col gap-1.5">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Как выдать</span>
          <div className="flex flex-col sm:flex-row gap-2 sm:gap-6">
            {MODES.map((m) => (
              <label key={m} className="flex items-center gap-2 cursor-pointer select-none">
                <input
                  type="radio"
                  name={`assign_mode_${questId}`}
                  checked={mode === m}
                  onChange={() => setMode(m)}
                  className="w-4 h-4 accent-gold"
                />
                <span className="text-white/80 text-sm">{QUEST_ASSIGN_MODE_LABELS[m]}</span>
              </label>
            ))}
          </div>
          <span className="text-white/40 text-xs leading-snug">{MODE_HINTS[mode]}</span>
        </div>

        {/* Requirements */}
        <div className="flex flex-col gap-1">
          <label className="flex items-start gap-2 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={ignoreRequirements}
              onChange={(e) => setIgnoreRequirements(e.target.checked)}
              className="w-4 h-4 mt-0.5 accent-gold shrink-0"
            />
            <span className="text-white/80 text-sm">Игнорировать требования</span>
          </label>
          <span className="text-white/40 text-xs leading-snug">
            Уровень, репутация, фракция, предыдущие задания, откат и «уже выполнено» не проверяются. Уже взятое
            задание выдать нельзя.
          </span>
        </div>

        {/* Message */}
        <label className="flex flex-col gap-1 min-w-0">
          <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
            Сообщение игроку ({message.length}/{QUEST_ASSIGN_MESSAGE_MAX})
          </span>
          <textarea
            value={message}
            maxLength={QUEST_ASSIGN_MESSAGE_MAX}
            onChange={(e) => setMessage(e.target.value)}
            rows={3}
            placeholder="Необязательно. Пара строк от Летописца…"
            className="textarea-bordered w-full"
          />
          <span className="text-white/40 text-xs">Подпись для игрока — «Летописец», имя модератора не показывается.</span>
        </label>

        {/* Per-character results */}
        {results && (
          <div className="flex flex-col gap-2 min-w-0">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Результат</span>
            {results.length === 0 ? (
              <span className="text-white/50 text-sm">Пустой ответ сервера</span>
            ) : (
              <ul className="flex flex-col gap-1.5">
                {results.map((r, idx) => {
                  const style = RESULT_STYLES[r.status] ?? RESULT_STYLES.failed;
                  return (
                    <li key={`${r.character_id}-${idx}`} className="flex flex-col gap-0.5 text-sm min-w-0">
                      <span className="flex flex-wrap items-baseline gap-x-2 min-w-0">
                        <span className={`${style.className} font-medium shrink-0`}>{style.mark}</span>
                        <span className="text-white break-words">
                          {r.character_name || `Персонаж #${r.character_id}`}
                        </span>
                        <span className="text-white/40 text-xs">#{r.character_id}</span>
                        <span className={`${style.className} text-xs`}>{style.label}</span>
                      </span>
                      {r.delivered_to && (
                        <span className="text-white/60 text-xs pl-5 break-words">
                          → лидеру отряда {r.delivered_to.name || `#${r.delivered_to.character_id}`}
                        </span>
                      )}
                      {r.reason && <span className="text-white/60 text-xs pl-5 break-words">{r.reason}</span>}
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        )}
      </div>
    </ModalShell>
  );
};

export default AssignQuestDialog;
