// FEAT-225 — the answer box of a riddle objective. Shared by the journal (QuestDetail, under the objective) and the
// book (ItemReadModal, `active_riddles` under the quest section); both sit in the dark UI. The answer is checked on
// the server only — this form never knows the right answer. After a correct answer / a failed quest the journal is
// refreshed through QUEST_UPDATED_EVENT; `onAnswered` lets the host reload its own view too.
import { useEffect, useState, type FormEvent } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import { AlertTriangle, CheckCircle2, HelpCircle, Hourglass, XCircle } from 'lucide-react';
import { answerRiddle } from '../../../api/questSources';
import { apiErrorMessage } from '../../../api/errors';
import { useCountdownTo } from '../../../hooks/useCountdown';
import {
  QUEST_UPDATED_EVENT,
  type RiddleAnswerResponse,
  type RiddleState,
} from '../../../types/quests';

/** Mirrors locations-service `RIDDLE_ANSWER_MAX` */
export const RIDDLE_ANSWER_MAX = 200;

/** nginx `riddle_limit` answers 429 with an HTML page — no JSON detail */
const MSG_TOO_OFTEN = 'Слишком часто — подождите немного';

/** Statuses after which the riddle state shown here is stale — re-read it from the server */
const STALE_STATUSES = new Set([404, 409, 429]);

interface RiddleAnswerFormProps {
  characterId: number;
  /** the journal entry id (`character_quest_id`) */
  characterQuestId: number;
  objectiveId: number;
  state: RiddleState;
  /** called after every server answer (and after a stale-state error) so the host can re-read its data */
  onAnswered?: (result: RiddleAnswerResponse | null) => void;
}

interface ResultLine {
  tone: 'ok' | 'bad' | 'fail';
  text: string;
}

const RESULT_CLASSES: Record<ResultLine['tone'], string> = {
  ok: 'text-stat-energy',
  bad: 'text-site-red',
  fail: 'text-site-red font-medium',
};

const errorText = (error: unknown): string => {
  if (axios.isAxiosError(error) && error.response?.status === 429) {
    const detail = (error.response.data as { detail?: unknown } | undefined)?.detail;
    return typeof detail === 'string' && detail.trim() ? detail : MSG_TOO_OFTEN;
  }
  return apiErrorMessage(error, 'Не удалось отправить ответ');
};

const RiddleAnswerForm = ({
  characterId,
  characterQuestId,
  objectiveId,
  state,
  onAnswered,
}: RiddleAnswerFormProps) => {
  const [answer, setAnswer] = useState('');
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<ResultLine | null>(null);
  /** the server's latest numbers — newer than `state` until the host re-reads */
  const [local, setLocal] = useState({
    attempts_left: state.attempts_left,
    retry_at: state.retry_at,
    exhausted: state.exhausted,
  });

  useEffect(() => {
    setLocal({ attempts_left: state.attempts_left, retry_at: state.retry_at, exhausted: state.exhausted });
  }, [state.attempts_left, state.retry_at, state.exhausted]);

  const countdown = useCountdownTo(local.retry_at);
  const waiting = local.retry_at !== null && countdown.remaining > 0;
  const exhausted = local.exhausted || local.attempts_left === 0;
  const trimmed = answer.trim();
  const canSend = !sending && !waiting && !exhausted && trimmed.length > 0;

  const notifyJournal = () => {
    window.dispatchEvent(new CustomEvent(QUEST_UPDATED_EVENT, { detail: { character_id: characterId } }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSend) return;
    setSending(true);
    try {
      const res = await answerRiddle(characterQuestId, objectiveId, characterId, trimmed);
      setLocal({
        attempts_left: res.attempts_left,
        retry_at: res.retry_at,
        exhausted: res.attempts_left === 0,
      });
      if (res.correct) {
        setResult({ tone: 'ok', text: res.detail || 'Верно!' });
        toast.success(res.detail || 'Верно!');
        setAnswer('');
      } else if (res.quest_failed) {
        setResult({ tone: 'fail', text: res.detail || 'Задание провалено: Загадка не разгадана' });
        toast.error(res.detail || 'Задание провалено: Загадка не разгадана');
      } else {
        setResult({ tone: 'bad', text: res.detail || 'Неверно' });
        toast.error(res.detail || 'Неверно');
      }
      // every answer changes the journal (attempts, cooldown, done, failed)
      notifyJournal();
      onAnswered?.(res);
    } catch (err) {
      const msg = errorText(err);
      setResult({ tone: 'bad', text: msg });
      toast.error(msg);
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      if (status !== undefined && STALE_STATUSES.has(status)) {
        notifyJournal();
        onAnswered?.(null);
      }
    } finally {
      setSending(false);
    }
  };

  const attemptsText =
    state.max_attempts === null
      ? 'Без ограничения попыток'
      : `Попыток осталось: ${local.attempts_left ?? 0} из ${state.max_attempts}`;

  return (
    <form onSubmit={submit} className="flex flex-col gap-2 min-w-0">
      {state.question && (
        <p className="flex items-start gap-1.5 text-[13px] italic text-white/80 break-words min-w-0">
          <HelpCircle size={14} strokeWidth={2} className="shrink-0 mt-0.5 text-gold" />
          <span className="min-w-0 whitespace-pre-wrap">{state.question}</span>
        </p>
      )}

      {!exhausted && (
        <div className="flex flex-col sm:flex-row sm:items-end gap-2 min-w-0">
          <input
            type="text"
            value={answer}
            onChange={(e) => setAnswer(e.target.value)}
            maxLength={RIDDLE_ANSWER_MAX}
            placeholder="Ваш ответ"
            aria-label="Ответ на загадку"
            autoComplete="off"
            disabled={sending}
            className="input-underline !text-sm flex-1 min-w-0"
          />
          <button
            type="submit"
            disabled={!canSend}
            className="btn-blue !text-xs !px-5 !py-2 min-h-[40px] shrink-0 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {sending ? 'Проверяем…' : 'Ответить'}
          </button>
        </div>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-white/50">
        {exhausted ? (
          <span className="flex items-center gap-1 text-site-red">
            <XCircle size={12} strokeWidth={2} className="shrink-0" />
            Попытки закончились
          </span>
        ) : (
          <span>{attemptsText}</span>
        )}
        {waiting && !exhausted && (
          <span className="flex items-center gap-1 text-gold-light/80">
            <Hourglass size={12} strokeWidth={2} className="shrink-0" />
            Следующая попытка через {countdown.formatted}
          </span>
        )}
      </div>

      {state.fail_on_exhaust && !exhausted && (
        <span className="flex items-start gap-1 text-[11px] text-gold-light/80 break-words">
          <AlertTriangle size={12} strokeWidth={2} className="shrink-0 mt-px" />
          При исчерпании попыток задание провалится
        </span>
      )}

      {result && (
        <span
          role="status"
          className={`flex items-start gap-1 text-xs break-words ${RESULT_CLASSES[result.tone]}`}
        >
          {result.tone === 'ok' ? (
            <CheckCircle2 size={13} strokeWidth={2} className="shrink-0 mt-px" />
          ) : (
            <XCircle size={13} strokeWidth={2} className="shrink-0 mt-px" />
          )}
          <span className="min-w-0">{result.text}</span>
        </span>
      )}
    </form>
  );
};

export default RiddleAnswerForm;
