import { useCallback, useEffect, useRef, useState } from 'react';
import type { FormEvent, KeyboardEvent, ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { motion } from 'motion/react';
import axios from 'axios';
import { BookOpen, MessageCircleQuestion, Moon } from 'lucide-react';
import { apiErrorMessage } from '../../api/errors';
import {
  QUESTION_MAX,
  QUESTION_MIN,
  askConsultant,
  fetchConsultantHistory,
  fetchConsultantStatus,
} from '../../api/consultant';
import type { ConsultantHistoryItem, ConsultantStatus } from '../../api/consultant';
import { useAppSelector } from '../../redux/store';
import { selectAuthInitialized, selectRole } from '../../redux/slices/userSlice';
import ConsultantAnswerCard from './ConsultantAnswerCard';

/*
  FEAT-267 — «Консультант»: an AI helper answering from Архив and Технобук articles.
  A chat column: the player's own past questions (oldest on top), the pending one, then the question box with a
  char counter and «Осталось вопросов сегодня: N из L» (a countdown to the Kyiv midnight when it reaches 0).
  Guests are asked to log in; a switched-off consultant shows «Консультант отдыхает».
*/

const HISTORY_LIMIT = 20;

const pad = (n: number) => String(n).padStart(2, '0');
const formatCountdown = (seconds: number) => {
  const s = Math.max(0, seconds);
  return `${pad(Math.floor(s / 3600))}:${pad(Math.floor((s % 3600) / 60))}:${pad(s % 60)}`;
};

const PageHeader = () => (
  <motion.header
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ duration: 0.3, ease: 'easeOut' }}
    className="text-center"
  >
    <h1 className="gold-text text-2xl font-medium uppercase leading-tight sm:text-4xl">Консультант</h1>
    <p className="mx-auto mt-3 max-w-2xl font-serif text-lg italic text-white/75 sm:text-xl">
      Спроси о мире и правилах сайта
    </p>
  </motion.header>
);

const Spinner = () => (
  <div className="flex justify-center py-16">
    <div className="h-10 w-10 animate-spin rounded-full border-2 border-white/20 border-t-gold" aria-label="Загрузка" />
  </div>
);

const Notice = ({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) => (
  <div className="gray-bg gold-outline relative mx-auto mt-10 flex max-w-xl flex-col items-center gap-3 rounded-card px-5 py-8 text-center">
    <span className="text-gold">{icon}</span>
    <h2 className="gold-text text-xl font-medium uppercase">{title}</h2>
    <div className="text-sm text-white/75">{children}</div>
  </div>
);

const ConsultantPage = () => {
  const authInitialized = useAppSelector(selectAuthInitialized);
  const role = useAppSelector(selectRole);
  const loggedIn = Boolean(role);

  const [status, setStatus] = useState<ConsultantStatus | null>(null);
  const [history, setHistory] = useState<ConsultantHistoryItem[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [question, setQuestion] = useState('');
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null);
  const [askError, setAskError] = useState<string | null>(null);
  const [secondsLeft, setSecondsLeft] = useState(0);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadStatus = useCallback(async () => {
    const s = await fetchConsultantStatus();
    setStatus(s);
    setSecondsLeft(s.seconds_until_reset);
    return s;
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [, h] = await Promise.all([loadStatus(), fetchConsultantHistory(HISTORY_LIMIT)]);
      setHistory([...h].reverse());
    } catch (err) {
      setLoadError(apiErrorMessage(err, 'Не удалось загрузить Консультанта. Попробуйте обновить страницу.'));
    } finally {
      setLoading(false);
    }
  }, [loadStatus]);

  useEffect(() => {
    if (authInitialized && loggedIn) load();
  }, [authInitialized, loggedIn, load]);

  const outOfQuestions = status !== null && status.remaining_today <= 0;

  // countdown to the Kyiv midnight while the questions are spent
  useEffect(() => {
    if (!outOfQuestions) return undefined;
    const timer = window.setInterval(() => setSecondsLeft((s) => Math.max(0, s - 1)), 1000);
    return () => window.clearInterval(timer);
  }, [outOfQuestions]);

  useEffect(() => {
    if (outOfQuestions && secondsLeft === 0) {
      loadStatus().catch((err) => setAskError(apiErrorMessage(err, 'Не удалось обновить счётчик вопросов.')));
    }
  }, [outOfQuestions, secondsLeft, loadStatus]);

  useEffect(() => {
    if (pendingQuestion !== null || history.length > 0) {
      bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [pendingQuestion, history.length]);

  const trimmed = question.trim();
  const tooShort = trimmed.length < QUESTION_MIN;
  const tooLong = question.length > QUESTION_MAX;
  const busy = pendingQuestion !== null;
  const canAsk = !busy && !tooShort && !tooLong && !outOfQuestions;

  const submit = async () => {
    if (!canAsk) return;
    setAskError(null);
    setPendingQuestion(trimmed);
    try {
      const res = await askConsultant(trimmed);
      setHistory((prev) => [
        ...prev,
        { id: Date.now(), question: trimmed, answer: res.answer, sources: res.sources, created_at: null },
      ]);
      setQuestion('');
      setStatus((prev) => (prev ? { ...prev, remaining_today: res.remaining_today } : prev));
      if (res.remaining_today <= 0) loadStatus().catch(() => undefined);
    } catch (err) {
      setAskError(apiErrorMessage(err, 'Консультант не смог ответить. Попробуйте ещё раз чуть позже.'));
      if (axios.isAxiosError(err) && [429, 503].includes(err.response?.status ?? 0)) {
        loadStatus().catch(() => undefined);
      }
    } finally {
      setPendingQuestion(null);
    }
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    submit();
  };

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) {
      e.preventDefault();
      submit();
    }
  };

  if (!authInitialized) {
    return (
      <div className="mx-auto w-full max-w-3xl px-3 py-6 sm:px-6 sm:py-10">
        <PageHeader />
        <Spinner />
      </div>
    );
  }

  if (!loggedIn) {
    return (
      <div className="mx-auto w-full max-w-3xl px-3 py-6 sm:px-6 sm:py-10">
        <PageHeader />
        <Notice icon={<MessageCircleQuestion size={36} strokeWidth={1.2} />} title="Нужно войти">
          <p>Консультант отвечает только Скитальцам, вошедшим на сайт.</p>
          <Link to="/" className="btn-blue mt-5 inline-block">
            Войти
          </Link>
        </Notice>
      </div>
    );
  }

  return (
    <div className="mx-auto w-full max-w-3xl px-3 py-6 sm:px-6 sm:py-10">
      <PageHeader />

      {loading && <Spinner />}

      {!loading && loadError && (
        <div className="mt-10 flex flex-col items-center gap-3 text-center">
          <p className="text-sm text-site-red">{loadError}</p>
          <button type="button" onClick={load} className="btn-line text-sm">
            Повторить
          </button>
        </div>
      )}

      {!loading && !loadError && status && !status.enabled && (
        <Notice icon={<Moon size={36} strokeWidth={1.2} />} title="Консультант отдыхает">
          <p>Загляните позже. А пока ответы можно поискать самому:</p>
          <div className="mt-4 flex flex-wrap justify-center gap-2">
            <Link to="/guide/technobook" className="chip-outline rounded-full px-4 py-2 text-xs font-medium">
              Технобук
            </Link>
            <Link to="/archive" className="chip-outline rounded-full px-4 py-2 text-xs font-medium">
              Архив
            </Link>
            <Link to="/support" className="chip-outline rounded-full px-4 py-2 text-xs font-medium">
              Поддержка
            </Link>
          </div>
        </Notice>
      )}

      {!loading && !loadError && status && status.enabled && (
        <div className="mt-8 flex flex-col gap-5 sm:mt-10">
          {history.length === 0 && !busy && (
            <p className="text-center text-sm text-white/50">
              Здесь появятся ваши вопросы и ответы. Консультант опирается на статьи Архива и Технобука и даёт ссылки на
              них.
            </p>
          )}

          {history.map((item) => (
            <ConsultantAnswerCard key={item.id} question={item.question} answer={item.answer} sources={item.sources} />
          ))}

          {busy && (
            <ConsultantAnswerCard question={pendingQuestion ?? ''}>
              <p className="flex items-center gap-2 font-serif text-base italic text-white/70">
                <BookOpen size={16} strokeWidth={1.5} className="animate-pulse text-gold" />
                Консультант листает Архив…
              </p>
            </ConsultantAnswerCard>
          )}

          <div ref={bottomRef} />

          <form onSubmit={onSubmit} className="gray-bg flex flex-col gap-3 rounded-card p-4 sm:p-5">
            <label htmlFor="consultant-question" className="text-xs font-medium uppercase tracking-[0.06em] text-white/60">
              Ваш вопрос
            </label>
            <textarea
              id="consultant-question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              onKeyDown={onKeyDown}
              rows={3}
              maxLength={QUESTION_MAX + 50}
              disabled={busy || outOfQuestions}
              placeholder="Например: как улучшить снаряжение?"
              className="textarea-bordered w-full resize-y text-base disabled:opacity-60"
            />
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex flex-col gap-0.5 text-xs">
                <span className={tooLong ? 'text-site-red' : 'text-white/50'}>
                  {question.length} / {QUESTION_MAX}
                </span>
                <span className="text-white/80">
                  Осталось вопросов сегодня:{' '}
                  <span className="text-gold">
                    {status.remaining_today} из {status.daily_limit}
                  </span>
                </span>
                {outOfQuestions && (
                  <span className="text-white/60">
                    Новые вопросы через <span className="tabular-nums text-gold">{formatCountdown(secondsLeft)}</span>
                  </span>
                )}
              </div>
              <button type="submit" disabled={!canAsk} className="btn-blue w-full disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto">
                Спросить
              </button>
            </div>
            {askError && (
              <p role="alert" className="text-sm text-site-red">
                {askError}
              </p>
            )}
          </form>
        </div>
      )}
    </div>
  );
};

export default ConsultantPage;
