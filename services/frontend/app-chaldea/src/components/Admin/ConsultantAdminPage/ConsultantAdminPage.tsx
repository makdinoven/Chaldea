import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import {
  fetchConsultantAdminQuestions,
  fetchConsultantAdminSettings,
  updateConsultantAdminSettings,
} from '../../../api/consultant';
import type { ConsultantAdminQuestion, ConsultantAdminSettings } from '../../../api/consultant';
import { useAppSelector } from '../../../redux/store';
import { selectRole } from '../../../redux/slices/userSlice';
import { formatServerDateTime } from '../../../utils/serverDate';

/*
  FEAT-267 — «Консультант» in the admin panel: the switch, the daily question limit per account, today's
  stats and the spend log. Model, key and the monthly fuse are shared with «ИИ-жители».
  Everyone with `npcs:read` sees it; only the admin role changes settings (the server enforces it too).
*/

const LIMIT_MAX = 50;
const LOG_LIMIT = 30;

const STATUS_LABELS: Record<string, string> = {
  done: 'Ответил',
  no_sources: 'Не нашёл статей',
  failed: 'Ошибка',
  pending: 'В работе',
};

const STATUS_CLASSES: Record<string, string> = {
  done: 'text-green-400',
  no_sources: 'text-white/50',
  failed: 'text-site-red',
  pending: 'text-gold',
};

const usd = (v: string | number, digits = 4) => {
  const n = typeof v === 'number' ? v : Number(v);
  return `$${(Number.isFinite(n) ? n : 0).toFixed(digits)}`;
};

const ConsultantAdminPage = () => {
  const isAdmin = useAppSelector(selectRole) === 'admin';
  const [settings, setSettings] = useState<ConsultantAdminSettings | null>(null);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [enabled, setEnabled] = useState(true);
  const [limit, setLimit] = useState('3');
  const [saving, setSaving] = useState(false);
  const [log, setLog] = useState<ConsultantAdminQuestion[]>([]);
  const [logError, setLogError] = useState<string | null>(null);

  const apply = (s: ConsultantAdminSettings) => {
    setSettings(s);
    setEnabled(s.enabled);
    setLimit(String(s.daily_limit));
  };

  const loadSettings = useCallback(async () => {
    setSettingsError(null);
    try {
      apply(await fetchConsultantAdminSettings());
    } catch (err) {
      setSettingsError(apiErrorMessage(err, 'Не удалось загрузить настройки Консультанта'));
    }
  }, []);

  const loadLog = useCallback(async () => {
    setLogError(null);
    try {
      setLog(await fetchConsultantAdminQuestions(LOG_LIMIT));
    } catch (err) {
      setLogError(apiErrorMessage(err, 'Не удалось загрузить журнал вопросов'));
    }
  }, []);

  useEffect(() => {
    loadSettings();
    loadLog();
  }, [loadSettings, loadLog]);

  const limitNum = Number(limit);
  const limitValid = limit.trim() !== '' && Number.isInteger(limitNum) && limitNum >= 0 && limitNum <= LIMIT_MAX;
  const dirty = settings !== null && (enabled !== settings.enabled || limitNum !== settings.daily_limit);

  const save = async () => {
    if (!limitValid || !dirty) return;
    setSaving(true);
    try {
      apply(await updateConsultantAdminSettings({ enabled, daily_limit: limitNum }));
      toast.success('Настройки Консультанта сохранены');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить настройки'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="mx-auto flex w-full min-w-0 max-w-[1100px] flex-col gap-6">
      <div className="flex flex-col gap-1">
        <h1 className="gold-text text-2xl font-medium uppercase tracking-[0.06em] sm:text-3xl">Консультант</h1>
        <p className="text-sm text-white/50">
          ИИ-помощник на странице{' '}
          <Link to="/consultant" className="site-link">
            /consultant
          </Link>{' '}
          отвечает игрокам по статьям Архива и Руководства. Модель, ключ и месячный предохранитель — общие с{' '}
          <Link to="/admin/npc-ai" className="site-link">
            ИИ-жителями
          </Link>
          .
        </p>
      </div>

      <section className="gray-bg flex min-w-0 flex-col gap-5 rounded-card p-4 sm:p-6">
        {settingsError && (
          <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
            <span>{settingsError}</span>
            <button type="button" onClick={loadSettings} className="site-link min-h-[32px] text-xs">
              Повторить
            </button>
          </div>
        )}
        {!settings && !settingsError && <span className="text-sm text-white/60">Загрузка...</span>}

        {settings && (
          <>
            {!settings.api_key_configured && (
              <div className="rounded-card border border-site-red/40 bg-site-red/10 px-4 py-3 text-sm text-white/85">
                <span className="font-medium text-site-red">Ключ не задан.</span> Для выбранной модели нет ключа — игроки
                видят «Консультант отдыхает».
              </div>
            )}
            {settings.fuse_tripped && (
              <div className="rounded-card border border-gold/40 bg-gold/10 px-4 py-3 text-sm text-white/85">
                <span className="font-medium text-gold">Предохранитель сработал.</span> Месячный лимит расходов ИИ
                исчерпан — Консультант отдыхает до конца месяца или до повышения лимита.
              </div>
            )}

            <div className="grid min-w-0 grid-cols-2 gap-4 sm:grid-cols-4">
              <div className="flex flex-col gap-0.5">
                <span className="text-xs font-medium uppercase tracking-[0.06em] text-white/50">Сейчас</span>
                <span className={settings.available ? 'text-sm text-green-400' : 'text-sm text-white/60'}>
                  {settings.available ? 'Отвечает' : 'Отдыхает'}
                </span>
              </div>
              <div className="flex flex-col gap-0.5">
                <span className="text-xs font-medium uppercase tracking-[0.06em] text-white/50">Ответов сегодня</span>
                <span className="text-sm text-white">{settings.questions_today}</span>
              </div>
              <div className="flex flex-col gap-0.5">
                <span className="text-xs font-medium uppercase tracking-[0.06em] text-white/50">Ошибок сегодня</span>
                <span className="text-sm text-white">{settings.failed_today}</span>
              </div>
              <div className="flex flex-col gap-0.5">
                <span className="text-xs font-medium uppercase tracking-[0.06em] text-white/50">Расход сегодня</span>
                <span className="text-sm text-white">{usd(settings.cost_today_usd)}</span>
              </div>
            </div>

            <div className="grid min-w-0 grid-cols-1 gap-4 sm:grid-cols-3 sm:gap-5">
              <label className="flex min-w-0 cursor-pointer items-start gap-2 py-1 sm:self-end">
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                  disabled={!isAdmin}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-site-blue"
                />
                <span className="text-sm text-white">Консультант включён</span>
              </label>
              <label className="flex min-w-0 flex-col gap-1">
                <span className="text-xs font-medium uppercase tracking-[0.06em] text-white/50">
                  Вопросов в день на аккаунт
                </span>
                <input
                  type="number"
                  min={0}
                  max={LIMIT_MAX}
                  step={1}
                  value={limit}
                  onChange={(e) => setLimit(e.target.value)}
                  disabled={!isAdmin}
                  className="input-underline w-full"
                />
                {!limitValid && <span className="text-xs text-site-red">Целое число от 0 до {LIMIT_MAX}</span>}
              </label>
              <div className="flex items-end">
                <button
                  type="button"
                  onClick={save}
                  disabled={!isAdmin || !dirty || !limitValid || saving}
                  className="btn-blue w-full disabled:cursor-not-allowed disabled:opacity-50 sm:w-auto"
                >
                  {saving ? 'Сохранение...' : 'Сохранить'}
                </button>
              </div>
            </div>
            {!isAdmin && <p className="text-xs text-white/50">Менять настройки может только администратор.</p>}
            <p className="text-xs text-white/40">
              Модель: {settings.model}. День считается по Киеву; вопрос засчитывается, только если Консультант ответил.
            </p>
          </>
        )}
      </section>

      <section className="flex min-w-0 flex-col gap-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="gold-text text-xl font-medium uppercase">Последние вопросы</h2>
          <button type="button" onClick={loadLog} className="site-link min-h-[32px] text-xs">
            Обновить
          </button>
        </div>
        {logError && <p className="text-sm text-site-red">{logError}</p>}
        {!logError && log.length === 0 && <p className="text-sm text-white/50">Вопросов пока не было.</p>}
        {log.map((q) => (
          <div key={q.id} className="gray-bg flex min-w-0 flex-col gap-1 rounded-card p-3 sm:flex-row sm:items-center sm:gap-3 sm:p-4">
            <span className="shrink-0 text-xs text-white/40 sm:w-[140px]">
              {q.created_at ? formatServerDateTime(q.created_at) : '—'}
            </span>
            <span className="min-w-0 break-words text-sm text-white sm:flex-1">
              <span className="text-white/40">#{q.user_id} · </span>
              {q.question}
            </span>
            <span className={`shrink-0 text-xs ${STATUS_CLASSES[q.status] ?? 'text-white/60'}`}>
              {STATUS_LABELS[q.status] ?? q.status}
              {q.reason ? ` · ${q.reason}` : ''}
            </span>
            <span className="shrink-0 text-xs text-white/50">
              {q.input_tokens + q.output_tokens > 0 ? `${q.input_tokens}+${q.output_tokens} ток. · ` : ''}
              {usd(q.cost_usd)}
            </span>
          </div>
        ))}
      </section>
    </div>
  );
};

export default ConsultantAdminPage;
