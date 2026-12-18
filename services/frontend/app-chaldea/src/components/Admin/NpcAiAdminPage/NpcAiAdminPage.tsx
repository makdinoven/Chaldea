import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { apiErrorMessage } from '../../../api/errors';
import { fetchNpcAiReplies, fetchNpcAiSettings, updateNpcAiSettings } from '../../../api/npcAi';
import type { NpcAiRepliesPage, NpcAiReplyStatus, NpcAiSettings, NpcAiSettingsUpdate } from '../../../types/npcAi';
import { NPC_AI_MODEL_LABELS, isOpenRouterModel } from '../../../types/npcAi';
import { useAppSelector } from '../../../redux/store';
import { selectRole } from '../../../redux/slices/userSlice';
import { formatServerDateTime } from '../../../utils/serverDate';
import AdminPagination from '../AdminPagination/AdminPagination';
import NpcAiStyleSection from './NpcAiStyleSection';

/*
  FEAT-246 — «ИИ-жители»: the master switch, the monthly spend fuse and the
  model of AI replies, this month's spend, the editable reply style (FEAT-247)
  and the log of every reply attempt.
  Everyone with `npcs:read` sees it; only the admin role changes settings
  (the server enforces it too).
*/

const PAGE_SIZE = 20;
const LIMIT_MAX_USD = 1000;

const STATUS_LABELS: Record<NpcAiReplyStatus, string> = {
  done: 'Ответил',
  failed: 'Ошибка',
  skipped: 'Пропущен',
  pending: 'В работе',
};

const STATUS_CLASSES: Record<NpcAiReplyStatus, string> = {
  done: 'text-green-400',
  failed: 'text-site-red',
  skipped: 'text-white/50',
  pending: 'text-gold',
};

/** Mirrors locations-service `NPC_PURPOSES` — only for the log column. */
const PURPOSE_LABELS: Record<string, string> = {
  chat: 'Просто поговорить',
  quests: 'Запрос на задания',
  trade: 'Торговля',
  auction: 'Аукцион',
  bank: 'Банк',
  mint: 'Монетный двор',
  fence: 'Скупщик',
  guild: 'Гильдия',
  caravan: 'Караван',
  captain: 'Морской путь',
  customs: 'Таможня',
  shipyard: 'Верфь',
  teleport: 'Телепорт',
  quartermaster: 'Интендант',
};

const toNumber = (v: number | string | null | undefined): number => {
  const n = typeof v === 'number' ? v : Number(v);
  return Number.isFinite(n) ? n : 0;
};

const usd = (v: number | string | null | undefined, digits = 2): string => `$${toNumber(v).toFixed(digits)}`;

const NpcAiAdminPage = () => {
  const isAdmin = useAppSelector(selectRole) === 'admin';

  /* ── Settings ── */
  const [settings, setSettings] = useState<NpcAiSettings | null>(null);
  const [settingsError, setSettingsError] = useState<string | null>(null);
  const [enabled, setEnabled] = useState(false);
  const [limitText, setLimitText] = useState('');
  const [model, setModel] = useState('');
  const [saving, setSaving] = useState(false);

  const applySettings = (s: NpcAiSettings) => {
    setSettings(s);
    setEnabled(Boolean(s.enabled));
    setLimitText(toNumber(s.monthly_limit_usd).toFixed(2));
    setModel(s.model);
  };

  const loadSettings = useCallback(() => {
    setSettingsError(null);
    fetchNpcAiSettings()
      .then(applySettings)
      .catch((err: unknown) => setSettingsError(apiErrorMessage(err, 'Не удалось загрузить настройки ИИ-жителей')));
  }, []);

  useEffect(() => {
    loadSettings();
  }, [loadSettings]);

  const dirty =
    settings !== null &&
    (enabled !== Boolean(settings.enabled) ||
      limitText.trim() !== toNumber(settings.monthly_limit_usd).toFixed(2) ||
      model !== settings.model);

  const saveSettings = async () => {
    if (!settings || saving) return;
    const limit = Number(limitText.replace(',', '.'));
    if (!Number.isFinite(limit) || limit < 0 || limit > LIMIT_MAX_USD) {
      toast.error(`Лимит — число от 0 до ${LIMIT_MAX_USD}`);
      return;
    }
    const body: NpcAiSettingsUpdate = {};
    if (enabled !== Boolean(settings.enabled)) body.enabled = enabled;
    if (Math.round(limit * 100) !== Math.round(toNumber(settings.monthly_limit_usd) * 100)) {
      body.monthly_limit_usd = Math.round(limit * 100) / 100;
    }
    if (model !== settings.model) body.model = model;
    setSaving(true);
    try {
      applySettings(await updateNpcAiSettings(body));
      toast.success('Настройки сохранены');
    } catch (err) {
      toast.error(apiErrorMessage(err, 'Не удалось сохранить настройки'));
    } finally {
      setSaving(false);
    }
  };

  /* ── Replies log ── */
  const [log, setLog] = useState<NpcAiRepliesPage | null>(null);
  const [logLoading, setLogLoading] = useState(true);
  const [logError, setLogError] = useState<string | null>(null);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<NpcAiReplyStatus | ''>('');
  const [npcFilterText, setNpcFilterText] = useState('');
  const [npcFilter, setNpcFilter] = useState<number | null>(null);
  const [expandedId, setExpandedId] = useState<number | null>(null);

  const loadLog = useCallback(() => {
    setLogLoading(true);
    setLogError(null);
    fetchNpcAiReplies({
      page,
      page_size: PAGE_SIZE,
      ...(statusFilter ? { status: statusFilter } : {}),
      ...(npcFilter !== null ? { npc_id: npcFilter } : {}),
    })
      .then(setLog)
      .catch((err: unknown) => setLogError(apiErrorMessage(err, 'Не удалось загрузить журнал ответов')))
      .finally(() => setLogLoading(false));
  }, [page, statusFilter, npcFilter]);

  useEffect(() => {
    loadLog();
  }, [loadLog]);

  const applyNpcFilter = () => {
    const t = npcFilterText.trim();
    if (t === '') {
      setNpcFilter(null);
      setPage(1);
      return;
    }
    const n = Number(t);
    if (!Number.isInteger(n) || n < 1) {
      toast.error('ID жителя — целое число');
      return;
    }
    setNpcFilter(n);
    setPage(1);
  };

  const totalPages = log ? Math.max(1, Math.ceil(log.total / PAGE_SIZE)) : 1;

  /* ── Render ── */
  const spent = toNumber(settings?.spent_usd);
  const limit = toNumber(settings?.monthly_limit_usd);
  const spentPct = limit > 0 ? Math.min(100, (spent / limit) * 100) : spent > 0 ? 100 : 0;
  // FEAT-247: the key of the model selected in the form (an older backend has no `keys` → the saved model's flag).
  const selectedOpenRouter = isOpenRouterModel(model);
  const selectedKeyMissing = settings
    ? settings.keys
      ? !(selectedOpenRouter ? settings.keys.openrouter : settings.keys.anthropic)
      : !settings.api_key_configured
    : false;

  return (
    <div className="w-full max-w-[1100px] mx-auto flex flex-col gap-6 min-w-0">
      <div className="flex flex-col gap-1">
        <h1 className="gold-text text-2xl sm:text-3xl font-medium uppercase tracking-[0.06em]">ИИ-жители</h1>
        <p className="text-white/50 text-sm">
          Жители с галочкой «Отвечает сам» отвечают на посты «Поговорить с НПС». Галочка — в карточке жителя.
        </p>
      </div>

      {/* Settings + spend */}
      <section className="gray-bg rounded-card p-4 sm:p-6 flex flex-col gap-5 min-w-0">
        {settingsError && (
          <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
            <span>{settingsError}</span>
            <button type="button" onClick={loadSettings} className="site-link text-xs min-h-[32px]">
              Повторить
            </button>
          </div>
        )}

        {!settings && !settingsError && <span className="text-white/60 text-sm">Загрузка...</span>}

        {settings && (
          <>
            {selectedKeyMissing && (
              <div className="rounded-card border border-site-red/40 bg-site-red/10 px-4 py-3 text-sm text-white/85">
                <span className="text-site-red font-medium">Ключ не задан.</span> На сервере нет ключа{' '}
                {selectedOpenRouter ? 'OpenRouter' : 'Anthropic'} для выбранной модели — с ней жители молчат, механика
                работает как обычно.
              </div>
            )}
            {settings.fuse_tripped && (
              <div className="rounded-card border border-gold/40 bg-gold/10 px-4 py-3 text-sm text-white/85">
                <span className="text-gold font-medium">Предохранитель сработал.</span> Расходы за {settings.month}{' '}
                достигли лимита — жители молчат до конца месяца или до повышения лимита.
              </div>
            )}

            <div className="flex flex-col gap-2 min-w-0">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
                  Расход за {settings.month}
                </span>
                <span className="text-white text-sm">
                  {usd(spent, 4)} из {usd(limit)} · ответов: {settings.calls}
                </span>
              </div>
              <div className="h-2 w-full rounded-full bg-white/10 overflow-hidden">
                <div
                  className={`h-full rounded-full ${settings.fuse_tripped ? 'bg-site-red' : 'bg-site-blue'}`}
                  style={{ width: `${spentPct}%` }}
                />
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-4 sm:gap-5 min-w-0">
              <label className="flex items-start gap-2 min-w-0 cursor-pointer sm:self-end py-1">
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                  disabled={!isAdmin}
                  className="w-4 h-4 mt-0.5 accent-gold shrink-0"
                />
                <span className="flex flex-col gap-0.5 min-w-0">
                  <span className="text-white text-sm">Включено</span>
                  <span className="text-white/40 text-xs">Общий выключатель для всех жителей</span>
                </span>
              </label>

              <label className="flex flex-col gap-1 min-w-0">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Лимит в месяц, $</span>
                <input
                  inputMode="decimal"
                  value={limitText}
                  onChange={(e) => {
                    if (/^\d*([.,]\d{0,2})?$/.test(e.target.value)) setLimitText(e.target.value);
                  }}
                  disabled={!isAdmin}
                  className="input-underline"
                />
              </label>

              <label className="flex flex-col gap-1 min-w-0">
                <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Модель</span>
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  disabled={!isAdmin}
                  className="input-underline"
                >
                  {(settings.models.includes(settings.model) ? settings.models : [settings.model, ...settings.models]).map(
                    (m) => (
                      <option key={m} value={m} className="bg-site-dark text-white">
                        {NPC_AI_MODEL_LABELS[m] ?? m}
                      </option>
                    ),
                  )}
                </select>
              </label>
            </div>

            {isAdmin ? (
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={saveSettings}
                  disabled={!dirty || saving}
                  className="btn-blue !text-sm !px-6 !py-2 disabled:opacity-50"
                >
                  {saving ? 'Сохранение...' : 'Сохранить'}
                </button>
                {dirty && <span className="text-gold/80 text-xs">Есть несохранённые изменения</span>}
              </div>
            ) : (
              <span className="text-white/40 text-xs">Менять настройки может только администратор</span>
            )}
          </>
        )}
      </section>

      {settings && <NpcAiStyleSection settings={settings} isAdmin={isAdmin} onSaved={setSettings} />}

      {/* Replies log */}
      <section className="flex flex-col gap-3 min-w-0">
        <h2 className="gold-text text-lg sm:text-xl font-medium uppercase tracking-[0.06em]">Журнал ответов</h2>

        <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-end gap-3">
          <label className="flex flex-col gap-1 min-w-0 sm:w-[180px]">
            <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">Статус</span>
            <select
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value as NpcAiReplyStatus | '');
                setPage(1);
              }}
              className="input-underline"
            >
              <option value="" className="bg-site-dark text-white">Все</option>
              {(Object.keys(STATUS_LABELS) as NpcAiReplyStatus[]).map((s) => (
                <option key={s} value={s} className="bg-site-dark text-white">
                  {STATUS_LABELS[s]}
                </option>
              ))}
            </select>
          </label>
          <form
            className="flex items-end gap-2 min-w-0"
            onSubmit={(e) => {
              e.preventDefault();
              applyNpcFilter();
            }}
          >
            <label className="flex flex-col gap-1 min-w-0 w-[140px]">
              <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">ID жителя</span>
              <input
                inputMode="numeric"
                value={npcFilterText}
                onChange={(e) => {
                  if (/^\d*$/.test(e.target.value)) setNpcFilterText(e.target.value);
                }}
                placeholder="любой"
                className="input-underline"
              />
            </label>
            <button type="submit" className="btn-line !w-auto !px-4 !text-sm">
              Найти
            </button>
          </form>
        </div>

        {logError && (
          <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
            <span>{logError}</span>
            <button type="button" onClick={loadLog} className="site-link text-xs min-h-[32px]">
              Повторить
            </button>
          </div>
        )}

        {logLoading && !log && <span className="text-white/60 text-sm">Загрузка...</span>}

        {log && log.items.length === 0 && !logLoading && (
          <span className="text-white/40 text-sm">Пока пусто</span>
        )}

        <div className={`flex flex-col gap-2 min-w-0 ${logLoading ? 'opacity-60' : ''}`}>
          {log?.items.map((r) => {
            const open = expandedId === r.id;
            return (
              <div key={r.id} className="gray-bg rounded-card p-3 sm:p-4 flex flex-col gap-2 min-w-0">
                <button
                  type="button"
                  onClick={() => setExpandedId(open ? null : r.id)}
                  className="flex flex-col sm:flex-row sm:items-center gap-1 sm:gap-3 text-left min-w-0"
                >
                  <span className="text-white/40 text-xs shrink-0 sm:w-[140px]">{formatServerDateTime(r.created_at)}</span>
                  <span className="text-white text-sm min-w-0 break-words sm:flex-1">
                    {r.npc_name || `Житель #${r.npc_id}`}
                    <span className="text-white/40"> → </span>
                    {r.character_name || `Персонаж #${r.character_id}`}
                    <span className="text-white/40"> · {PURPOSE_LABELS[r.purpose] ?? r.purpose}</span>
                  </span>
                  <span className={`text-xs shrink-0 ${STATUS_CLASSES[r.status] ?? 'text-white/60'}`}>
                    {STATUS_LABELS[r.status] ?? r.status}
                    {r.reason ? ` · ${r.reason}` : ''}
                  </span>
                  <span className="text-white/50 text-xs shrink-0">{usd(r.cost_usd, 4)}</span>
                </button>

                {open && (
                  <div className="flex flex-col gap-3 pt-2 border-t border-white/[0.06] min-w-0">
                    <div className="flex flex-col gap-1 min-w-0">
                      <span className="text-white/50 text-xs uppercase tracking-[0.06em]">
                        Пост игрока #{r.source_post_id}
                      </span>
                      <p className="text-white/80 text-sm whitespace-pre-wrap break-words">
                        {r.source_excerpt || '—'}
                      </p>
                    </div>
                    <div className="flex flex-col gap-1 min-w-0">
                      <span className="text-white/50 text-xs uppercase tracking-[0.06em]">
                        Ответ жителя{r.reply_post_id ? ` #${r.reply_post_id}` : ''}
                      </span>
                      <p className="text-white/80 text-sm whitespace-pre-wrap break-words">
                        {r.reply_excerpt || '—'}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-white/45">
                      <span>Модель: {r.model || '—'}</span>
                      {r.retried && <span>Переделка: {r.retried}</span>}
                      <Link to={`/location/${r.location_id}`} className="site-link">
                        К посту
                      </Link>
                      <Link to={`/post-history/${r.character_id}`} className="site-link">
                        Посты персонажа
                      </Link>
                    </div>
                  </div>
                )}
              </div>
            );
          })}
        </div>

        <AdminPagination
          page={page}
          totalPages={totalPages}
          onPageChange={setPage}
          total={log?.total}
          pageSize={PAGE_SIZE}
        />
      </section>
    </div>
  );
};

export default NpcAiAdminPage;
