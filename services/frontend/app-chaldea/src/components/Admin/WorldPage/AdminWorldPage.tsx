import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { ArrowLeft, Globe, RotateCcw, Skull, Swords, Users } from 'lucide-react';
import { useAppSelector } from '../../../redux/store';
import { selectPermissions } from '../../../redux/slices/userSlice';
import { hasPermission } from '../../../utils/permissions';
import { apiErrorMessage } from '../../../api/errors';
import AdminPagination from '../AdminPagination/AdminPagination';
import {
  WORLD_EVENT_LABELS,
  WORLD_PAGE_SIZE,
  fetchUniqueMobs,
  fetchWorldEvents,
  fetchWorldQuests,
  resetUniqueMob,
  resetWorldQuest,
  type UniqueMobFilter,
  type UniqueMobRow,
  type WorldEventRow,
  type WorldEventType,
  type WorldQuestFilter,
  type WorldQuestRow,
} from '../../../api/world';
import { formatServerDateTime, worldClosedByLabel } from '../../../types/quests';

/*
  FEAT-227: «Мир» — what the world remembers.
  - «Мировые квесты»: open / closed world quests, who won, with which ending, how many hold them now; «Сбросить»
    (`quests:progress`) reopens a closed one.
  - «Уникальные мобы»: alive / dead / not placed, killers, where; «Воскресить» (`mobs:manage`) lifts the death —
    the mob is NOT placed back automatically.
  - «Летопись»: the append-only chronicle (closures, deaths, resets) — the source of the future newspaper.
  Route: admin / moderator with `quests:progress` or `mobs:manage`.
*/

type Tab = 'quests' | 'mobs' | 'events';

const CHIP_BTN = 'chip-outline rounded-full px-3 sm:px-4 py-1.5 sm:py-2 text-xs font-medium';
const LABEL = 'text-white/50 text-[11px] font-medium uppercase tracking-[0.06em]';

const Spinner = () => (
  <div className="flex items-center justify-center py-8">
    <div className="w-8 h-8 border-4 border-white/30 border-t-gold rounded-full animate-spin" />
  </div>
);

const ErrorLine = ({ message, onRetry }: { message: string; onRetry: () => void }) => (
  <div className="flex flex-col items-center gap-2 py-6 text-center">
    <span className="text-site-red text-sm">{message}</span>
    <button type="button" onClick={onRetry} className="text-site-blue hover:text-white text-sm transition-colors">
      Повторить
    </button>
  </div>
);

const FilterChips = <T extends string>({
  items,
  value,
  onChange,
}: {
  items: { key: T; label: string }[];
  value: T;
  onChange: (v: T) => void;
}) => (
  <div className="flex flex-wrap gap-2">
    {items.map((it) => (
      <button
        key={it.key}
        type="button"
        onClick={() => onChange(it.key)}
        className={`${CHIP_BTN} ${value === it.key ? 'chip-outline-active' : ''}`}
      >
        {it.label}
      </button>
    ))}
  </div>
);

/* ── World quests ── */

const QUEST_FILTERS: { key: WorldQuestFilter; label: string }[] = [
  { key: 'all', label: 'Все' },
  { key: 'open', label: 'Открытые' },
  { key: 'closed', label: 'Закрытые' },
];

const QuestStatusChip = ({ row }: { row: WorldQuestRow }) => {
  const cls =
    row.status === 'closed'
      ? 'bg-site-red/20 text-site-red'
      : row.status === 'reserved'
        ? 'bg-site-blue/20 text-site-blue'
        : 'bg-stat-energy/20 text-stat-energy';
  const text = row.status === 'closed' ? 'Закрыт' : row.status === 'reserved' ? 'Сейчас сдают' : 'Открыт';
  return <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase shrink-0 ${cls}`}>{text}</span>;
};

const WorldQuestsTab = ({ canReset }: { canReset: boolean }) => {
  const [filter, setFilter] = useState<WorldQuestFilter>('all');
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<WorldQuestRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchWorldQuests(filter, page);
      setRows(data.items);
      setTotal(data.total);
      setError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить мировые квесты');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [filter, page]);

  useEffect(() => {
    void load();
  }, [load]);

  const reset = async (row: WorldQuestRow) => {
    if (
      !window.confirm(
        `Сбросить мировое событие «${row.title}»? Оно снова станет открытым для всех. Награды победителя и проваленные ` +
          'задания остальных не откатываются; в летописи появится запись о сбросе.',
      )
    ) {
      return;
    }
    setBusyId(row.quest_id);
    try {
      await resetWorldQuest(row.quest_id);
      toast.success('Мировое событие снова открыто');
      await load();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось сбросить мировое событие'));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <FilterChips
        items={QUEST_FILTERS}
        value={filter}
        onChange={(v) => {
          setFilter(v);
          setPage(1);
        }}
      />
      {loading && rows.length === 0 ? (
        <Spinner />
      ) : error && rows.length === 0 ? (
        <ErrorLine message={error} onRetry={() => void load()} />
      ) : rows.length === 0 ? (
        <p className="text-center text-white/50 text-sm py-6">
          Мировых квестов нет. Отметьте задание флагом «Мировое событие» в его редакторе.
        </p>
      ) : (
        <div className={`flex flex-col gap-3 ${loading ? 'opacity-60' : ''}`}>
          {rows.map((row) => {
            const closedAt = formatServerDateTime(row.closed_at, true);
            const party = row.party_member_names ?? [];
            return (
              <div
                key={row.quest_id}
                className="flex flex-col sm:flex-row sm:items-start gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4 min-w-0"
              >
                <div className="flex flex-col gap-1.5 flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className="text-white text-sm font-medium break-words min-w-0">{row.title}</span>
                    <QuestStatusChip row={row} />
                    <span className="text-white/40 text-xs">ID: {row.quest_id}</span>
                  </div>
                  {row.status === 'closed' ? (
                    <div className="flex flex-col gap-1 text-xs text-white/70 min-w-0">
                      <span className="break-words">
                        {worldClosedByLabel(row.closed_by)[0].toUpperCase() + worldClosedByLabel(row.closed_by).slice(1)}
                        {closedAt ? ` · ${closedAt}` : ''}
                      </span>
                      {row.winner && (
                        <span className="break-words">
                          {row.closed_by === 'target_gone' ? 'Цель убил: ' : 'Победитель: '}
                          <span className="text-gold">{row.winner.name || `#${row.winner.character_id}`}</span>
                        </span>
                      )}
                      {party.length > 1 && (
                        <span className="flex items-start gap-1.5 break-words min-w-0">
                          <Users size={12} strokeWidth={2} className="shrink-0 mt-0.5 text-rarity-epic" />
                          <span className="min-w-0">Отряд: {party.join(', ')}</span>
                        </span>
                      )}
                      {row.ending && (
                        <span className="break-words">
                          Концовка: «{row.ending.title || `этап #${row.ending.stage_id}`}»
                        </span>
                      )}
                    </div>
                  ) : (
                    <span className="text-xs text-white/60">
                      Держат сейчас: {row.active_holders}
                      {row.active_holders > 0 ? ' — побеждает первый, кто сдаст' : ''}
                    </span>
                  )}
                </div>
                {canReset && row.status === 'closed' && (
                  <button
                    type="button"
                    onClick={() => void reset(row)}
                    disabled={busyId === row.quest_id}
                    className="btn-line !text-xs !px-4 !py-2 self-start shrink-0 flex items-center gap-1.5 disabled:opacity-50"
                  >
                    <RotateCcw size={13} strokeWidth={2} className="shrink-0" />
                    Сбросить
                  </button>
                )}
              </div>
            );
          })}
        </div>
      )}
      <AdminPagination
        page={page}
        totalPages={Math.max(1, Math.ceil(total / WORLD_PAGE_SIZE))}
        onPageChange={setPage}
        total={total}
        pageSize={WORLD_PAGE_SIZE}
      />
    </div>
  );
};

/* ── Unique mobs ── */

const MOB_FILTERS: { key: UniqueMobFilter; label: string }[] = [
  { key: 'all', label: 'Все' },
  { key: 'alive', label: 'Живые' },
  { key: 'dead', label: 'Убитые' },
];

const MOB_STATUS: Record<string, { text: string; cls: string }> = {
  alive: { text: 'Жив', cls: 'bg-stat-energy/20 text-stat-energy' },
  dead: { text: 'Убит', cls: 'bg-site-red/20 text-site-red' },
  absent: { text: 'Не размещён', cls: 'bg-white/10 text-white/70' },
};

const TIER_LABELS: Record<string, string> = { normal: 'Обычный', elite: 'Элитный', boss: 'Босс' };

const UniqueMobsTab = () => {
  const [filter, setFilter] = useState<UniqueMobFilter>('all');
  const [rows, setRows] = useState<UniqueMobRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await fetchUniqueMobs(filter));
      setError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить уникальных мобов');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [filter]);

  useEffect(() => {
    void load();
  }, [load]);

  const revive = async (row: UniqueMobRow) => {
    if (
      !window.confirm(
        `Воскресить «${row.name}»? Смерть снимется, моба снова можно будет разместить (сам он не появится — ` +
          'разместите его в «Активных мобах» или стаей). Задания, проваленные из-за его гибели, останутся проваленными.',
      )
    ) {
      return;
    }
    setBusyId(row.template_id);
    try {
      await resetUniqueMob(row.template_id);
      toast.success(`«${row.name}» воскрешён — разместите его заново`);
      await load();
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось воскресить моба'));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <FilterChips<UniqueMobFilter> items={MOB_FILTERS} value={filter} onChange={setFilter} />
      <span className="text-white/40 text-xs leading-snug">
        Боссы уникальны по умолчанию, остальные — по флагу «Уникальный» в форме моба. Убитый уникальный моб больше не
        появляется (ни респавном, ни шансом, ни стаей), пока его не воскресят. Подземелья, налёты на караваны и морские
        монстры флаг не учитывают.
      </span>
      {loading && rows.length === 0 ? (
        <Spinner />
      ) : error && rows.length === 0 ? (
        <ErrorLine message={error} onRetry={() => void load()} />
      ) : rows.length === 0 ? (
        <p className="text-center text-white/50 text-sm py-6">Уникальных мобов нет</p>
      ) : (
        <div className={`grid grid-cols-1 lg:grid-cols-2 gap-3 ${loading ? 'opacity-60' : ''}`}>
          {rows.map((row) => {
            const status = MOB_STATUS[row.status] ?? MOB_STATUS.absent;
            const killedAt = formatServerDateTime(row.killed_at, true);
            return (
              <div key={row.template_id} className="flex gap-3 bg-white/[0.03] rounded-card p-3 sm:p-4 min-w-0">
                <div className="w-12 h-12 sm:w-14 sm:h-14 rounded-full overflow-hidden bg-black/40 shrink-0 flex items-center justify-center">
                  {row.avatar ? (
                    <img
                      src={row.avatar}
                      alt={row.name}
                      className={`w-full h-full object-cover ${row.status === 'dead' ? 'grayscale opacity-60' : ''}`}
                    />
                  ) : (
                    <Skull size={22} strokeWidth={1.5} className="text-white/40" />
                  )}
                </div>
                <div className="flex flex-col gap-1.5 flex-1 min-w-0">
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className="text-white text-sm font-medium break-words min-w-0">{row.name}</span>
                    <span className={`px-2 py-0.5 rounded-full text-[10px] font-medium uppercase shrink-0 ${status.cls}`}>
                      {status.text}
                    </span>
                    <span className="text-white/40 text-[11px]">
                      {TIER_LABELS[row.tier] ?? row.tier} · ID {row.template_id}
                    </span>
                  </div>
                  {row.status === 'alive' && row.alive_at_location && (
                    <span className="text-xs text-white/70 break-words">
                      Где: {row.alive_at_location.name || `локация #${row.alive_at_location.id}`}
                    </span>
                  )}
                  {row.status === 'dead' && (
                    <div className="flex flex-col gap-1 text-xs text-white/70 min-w-0">
                      {killedAt && <span>Убит: {killedAt}</span>}
                      {row.killers.length > 0 && (
                        <span className="flex items-start gap-1.5 break-words min-w-0">
                          <Swords size={12} strokeWidth={2} className="shrink-0 mt-0.5 text-gold" />
                          <span className="min-w-0">{row.killers.map((k) => k.name || `#${k.id}`).join(', ')}</span>
                        </span>
                      )}
                      {row.death_location && (
                        <span className="break-words">
                          Где: {row.death_location.name || `локация #${row.death_location.id}`}
                        </span>
                      )}
                      {row.battle_id != null && <span className="text-white/45">Бой #{row.battle_id}</span>}
                    </div>
                  )}
                  {row.status === 'dead' && (
                    <button
                      type="button"
                      onClick={() => void revive(row)}
                      disabled={busyId === row.template_id}
                      className="btn-line !text-xs !px-4 !py-2 self-start mt-1 flex items-center gap-1.5 disabled:opacity-50"
                    >
                      <RotateCcw size={13} strokeWidth={2} className="shrink-0" />
                      Воскресить
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

/* ── Chronicle ── */

const EVENT_FILTERS: { key: WorldEventType | ''; label: string }[] = [
  { key: '', label: 'Все' },
  { key: 'world_quest_closed', label: 'События' },
  { key: 'unique_mob_killed', label: 'Гибель мобов' },
  { key: 'world_quest_reset', label: 'Сбросы событий' },
  { key: 'unique_mob_reset', label: 'Воскрешения' },
];

const eventText = (ev: WorldEventRow): string => {
  const names = ev.participant_names && ev.participant_names.length > 0 ? ev.participant_names.join(', ') : ev.character_name;
  switch (ev.event_type) {
    case 'world_quest_closed': {
      const quest = `«${ev.quest_title ?? 'задание'}»`;
      if (ev.closed_by === 'target_gone') return `${quest}: цель уничтожена${names ? ` — ${names}` : ''}`;
      if (ev.closed_by === 'admin') return `${quest}: закрыто администрацией`;
      return `${quest}: ${names ? `сдал${ev.participant_names && ev.participant_names.length > 1 ? 'и' : ''} ${names}` : 'сдано'}${
        ev.ending_title ? `, концовка «${ev.ending_title}»` : ''
      }`;
    }
    case 'world_quest_reset':
      return `«${ev.quest_title ?? 'задание'}» снова открыто`;
    case 'unique_mob_killed':
      return `«${ev.mob_name ?? 'моб'}» повержен${names ? ` — ${names}` : ''}${ev.location_name ? ` (${ev.location_name})` : ''}`;
    case 'unique_mob_reset':
      return `«${ev.mob_name ?? 'моб'}» воскрешён`;
    default:
      return ev.quest_title || ev.mob_name || '—';
  }
};

const EVENT_ICON_CLS: Record<string, string> = {
  world_quest_closed: 'text-gold',
  world_quest_reset: 'text-site-blue',
  unique_mob_killed: 'text-site-red',
  unique_mob_reset: 'text-stat-energy',
};

const ChronicleTab = () => {
  const [type, setType] = useState<WorldEventType | ''>('');
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<WorldEventRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchWorldEvents(type, page);
      setRows(data.items);
      setTotal(data.total);
      setError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить летопись');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [type, page]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="flex flex-col gap-4 min-w-0">
      <FilterChips
        items={EVENT_FILTERS}
        value={type}
        onChange={(v) => {
          setType(v);
          setPage(1);
        }}
      />
      {loading && rows.length === 0 ? (
        <Spinner />
      ) : error && rows.length === 0 ? (
        <ErrorLine message={error} onRetry={() => void load()} />
      ) : rows.length === 0 ? (
        <p className="text-center text-white/50 text-sm py-6">Летопись пока пуста</p>
      ) : (
        <ol className={`flex flex-col gap-2 ${loading ? 'opacity-60' : ''}`}>
          {rows.map((ev) => {
            const at = formatServerDateTime(ev.created_at, true);
            const label = WORLD_EVENT_LABELS[ev.event_type as WorldEventType] ?? ev.event_type;
            const isMob = ev.event_type === 'unique_mob_killed' || ev.event_type === 'unique_mob_reset';
            return (
              <li key={ev.id} className="flex items-start gap-3 bg-white/[0.03] rounded-card p-3 min-w-0">
                {isMob ? (
                  <Skull size={16} strokeWidth={2} className={`shrink-0 mt-0.5 ${EVENT_ICON_CLS[ev.event_type] ?? 'text-white/60'}`} />
                ) : (
                  <Globe size={16} strokeWidth={2} className={`shrink-0 mt-0.5 ${EVENT_ICON_CLS[ev.event_type] ?? 'text-white/60'}`} />
                )}
                <div className="flex flex-col gap-0.5 min-w-0 flex-1">
                  <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-0.5 sm:gap-3 min-w-0">
                    <span className={LABEL}>{label}</span>
                    {at && <span className="text-white/40 text-[11px] shrink-0">{at}</span>}
                  </div>
                  <span className="text-white/85 text-sm break-words">{eventText(ev)}</span>
                </div>
              </li>
            );
          })}
        </ol>
      )}
      <AdminPagination
        page={page}
        totalPages={Math.max(1, Math.ceil(total / WORLD_PAGE_SIZE))}
        onPageChange={setPage}
        total={total}
        pageSize={WORLD_PAGE_SIZE}
      />
    </div>
  );
};

/* ── Page ── */

const AdminWorldPage = () => {
  const permissions = useAppSelector(selectPermissions);
  const canResetQuests = hasPermission(permissions, 'quests:progress');
  const canMobs = hasPermission(permissions, 'mobs:manage');
  const tabs: { key: Tab; label: string }[] = [
    { key: 'quests', label: 'Мировые квесты' },
    ...(canMobs ? [{ key: 'mobs' as Tab, label: 'Уникальные мобы' }] : []),
    { key: 'events', label: 'Летопись' },
  ];
  const [tab, setTab] = useState<Tab>('quests');

  return (
    <div className="w-full max-w-container mx-auto flex flex-col gap-5 pb-10 min-w-0">
      <Link to="/admin" className="self-start text-white/60 hover:text-white text-sm flex items-center gap-1">
        <ArrowLeft size={15} />
        Админ-панель
      </Link>
      <div className="flex flex-col gap-2">
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em]">Мир</h1>
        <p className="text-white/60 text-sm max-w-2xl">
          Что помнит мир: мировые события (кто и какой концовкой их закрыл), уникальные мобы (кто и где их убил) и
          летопись всех таких событий. Сброс — для тестов и ивентов.
        </p>
      </div>

      <FilterChips<Tab> items={tabs} value={tab} onChange={setTab} />

      <div className="gray-bg p-3 sm:p-5 min-w-0">
        {tab === 'quests' && <WorldQuestsTab canReset={canResetQuests} />}
        {tab === 'mobs' && canMobs && <UniqueMobsTab />}
        {tab === 'events' && <ChronicleTab />}
      </div>
    </div>
  );
};

export default AdminWorldPage;
