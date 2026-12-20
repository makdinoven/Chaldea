import { useCallback, useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { ArrowLeft, Search } from 'lucide-react';
import { apiErrorMessage } from '../../../api/errors';
import { useAppSelector } from '../../../redux/store';
import { selectPermissions, selectRole } from '../../../redux/slices/userSlice';
import { hasPermission } from '../../../utils/permissions';
import { NPC_FATE_DECIDE_PERMISSION, fetchNpcFateCounts } from '../../../api/npcFates';
import type { NpcFateCounts } from '../../../types/quests';
import {
  GROUP_LABELS,
  GROUP_ORDER,
  REGION_ALL,
  REGION_NONE,
  STATE_LABELS,
  fetchAttention,
  fetchRegionQuests,
  fetchRegionTree,
  type AttentionPage,
  type RegionQuestGroup,
  type RegionQuestPage,
  type RegionQuestRow,
  type RegionQuestState,
  type RegionTree,
} from '../../../api/regionQuests';
import AttentionList from './AttentionList';
import NpcFateQueue from './NpcFateQueue';
import QuestEditorModal, { editorSource } from './QuestEditorModal';
import RegionQuestTable from './RegionQuestTable';
import { CHIP_BTN, CountPill, ErrorLine, LABEL, Spinner } from './shared';

/*
  FEAT-231 — «Квесты краёв»: pick a region (country → region; «Все края»; «Без края») and see every quest of it in one
  table, grouped, with who holds / finished / failed it and how world quests ended, plus «Требует внимания».
  `?region=` keeps the choice in the URL (the staff bell alerts link here). Route: `quests:monitor`.
*/

const REGION_RE = /^(\d{1,18}|none|all)$/;
const RECENT_DAYS = 7;
const SEARCH_DEBOUNCE_MS = 350;
const SEARCH_MAX = 100;
/** the quest editor's endpoints accept these roles only (`get_admin_user`); `quests:monitor` alone does not open it */
const EDITOR_ROLES = ['admin', 'moderator'];

const STATE_FILTERS: (RegionQuestState | '')[] = ['', 'open', 'closed', 'waiting', 'off', 'gone'];

type Tab = 'quests' | 'attention' | 'fates';

const AdminRegionQuestsPage = () => {
  const [params, setParams] = useSearchParams();
  const role = useAppSelector(selectRole);
  const canEdit = typeof role === 'string' && EDITOR_ROLES.includes(role);
  const rawRegion = params.get('region') ?? REGION_ALL;
  const region = REGION_RE.test(rawRegion) ? rawRegion : REGION_ALL;
  const rawTab = params.get('tab');
  const tab: Tab = rawTab === 'attention' || rawTab === 'fates' ? rawTab : 'quests';
  // FEAT-252: «Судьбы жителей» — deciding needs `npcs:update`
  const permissions = useAppSelector(selectPermissions);
  const canDecideFates = hasPermission(permissions, NPC_FATE_DECIDE_PERMISSION);
  const [fateCounts, setFateCounts] = useState<NpcFateCounts | null>(null);

  const [tree, setTree] = useState<RegionTree | null>(null);
  const [treeError, setTreeError] = useState<string | null>(null);

  const [group, setGroup] = useState<RegionQuestGroup | ''>('');
  const [state, setState] = useState<RegionQuestState | ''>('');
  const [recent, setRecent] = useState(false);
  const [search, setSearch] = useState('');
  const [debounced, setDebounced] = useState('');

  const [page, setPage] = useState<RegionQuestPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [attention, setAttention] = useState<AttentionPage | null>(null);
  const [attLoading, setAttLoading] = useState(true);
  const [attError, setAttError] = useState<string | null>(null);

  const [editing, setEditing] = useState<RegionQuestRow | null>(null);

  const setQuery = (next: { region?: string; tab?: Tab }) => {
    const p = new URLSearchParams(params);
    if (next.region !== undefined) p.set('region', next.region);
    if (next.tab !== undefined) {
      if (next.tab === 'attention' || next.tab === 'fates') p.set('tab', next.tab);
      else p.delete('tab');
    }
    setParams(p, { replace: true });
  };

  useEffect(() => {
    const t = window.setTimeout(() => setDebounced(search.trim().slice(0, SEARCH_MAX)), SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(t);
  }, [search]);

  const loadTree = useCallback(async () => {
    try {
      setTree(await fetchRegionTree());
      setTreeError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить список краёв');
      setTreeError(message);
      toast.error(message);
    }
  }, []);

  const loadQuests = useCallback(async () => {
    setLoading(true);
    try {
      setPage(
        await fetchRegionQuests(region, {
          group,
          state,
          closedWithinDays: recent ? RECENT_DAYS : null,
          q: debounced,
        }),
      );
      setError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить задания края');
      setError(message);
      toast.error(message);
    } finally {
      setLoading(false);
    }
  }, [region, group, state, recent, debounced]);

  const loadAttention = useCallback(async () => {
    setAttLoading(true);
    try {
      setAttention(await fetchAttention(region));
      setAttError(null);
    } catch (e) {
      const message = apiErrorMessage(e, 'Не удалось загрузить «Требует внимания»');
      setAttError(message);
      toast.error(message);
    } finally {
      setAttLoading(false);
    }
  }, [region]);

  const loadFateCounts = useCallback(async () => {
    try {
      setFateCounts(await fetchNpcFateCounts());
    } catch (e) {
      toast.error(apiErrorMessage(e, 'Не удалось загрузить число судеб жителей'));
    }
  }, []);

  useEffect(() => {
    void loadTree();
  }, [loadTree]);

  useEffect(() => {
    void loadFateCounts();
  }, [loadFateCounts]);

  useEffect(() => {
    void loadQuests();
  }, [loadQuests]);

  useEffect(() => {
    void loadAttention();
  }, [loadAttention]);

  const regionNames = useMemo(() => {
    const m = new Map<number, string>();
    tree?.countries.forEach((c) => c.regions.forEach((r) => m.set(r.id, r.name)));
    return m;
  }, [tree]);

  const regionTitle =
    region === REGION_ALL
      ? 'Все края'
      : region === REGION_NONE
        ? 'Без края'
        : page?.region
          ? `${page.region.name}${page.region.country_name ? ` · ${page.region.country_name}` : ''}`
          : regionNames.get(Number(region)) ?? `Край #${region}`;

  const crossRegion = region === REGION_ALL;
  const attentionOpen = attention ? attention.new + attention.in_progress : 0;

  const afterAttentionChange = () => {
    void loadAttention();
    void loadTree();
    void loadQuests();
  };

  const openQuestById = (questId: number) => {
    const row = page?.items.find((r) => r.quest_id === questId);
    if (row && editorSource(row.editor)) {
      setEditing(row);
      return;
    }
    // not in the current (filtered) table — look it up without filters
    fetchRegionQuests(region, { q: String(questId) })
      .then((res) => {
        const found = res.items.find((r) => r.quest_id === questId);
        if (found && editorSource(found.editor)) setEditing(found);
        else toast.error('У этого задания нет источника, из которого его можно открыть в редакторе');
      })
      .catch((e) => toast.error(apiErrorMessage(e, 'Не удалось открыть задание')));
  };

  const editSource = editing ? editorSource(editing.editor) : null;

  return (
    <div className="w-full max-w-container mx-auto flex flex-col gap-5 pb-10 min-w-0">
      <Link to="/admin" className="self-start text-white/60 hover:text-white text-sm flex items-center gap-1">
        <ArrowLeft size={15} />
        Админ-панель
      </Link>
      <div className="flex flex-col gap-2">
        <h1 className="gold-text text-2xl sm:text-3xl font-semibold uppercase tracking-[0.06em]">Квесты краёв</h1>
        <p className="text-white/60 text-sm max-w-3xl">
          Все задания края одной таблицей: откуда берутся, кто держит, сколько выполнено и провалено, чем закончились
          мировые события. «Требует внимания» — закрытые события без продолжения, недостижимые ветки и задания, которые
          нельзя взять или сдать.
        </p>
      </div>

      <div className="flex flex-col sm:flex-row sm:items-end gap-3 min-w-0">
        <label className="flex flex-col gap-1 min-w-0 sm:w-80">
          <span className={LABEL}>Край</span>
          {tree ? (
            <select
              className="input-underline w-full"
              value={region}
              onChange={(e) => setQuery({ region: e.target.value })}
            >
              <option value={REGION_ALL} className="bg-site-dark text-white">
                Все края{tree.attention_new ? ` — внимание: ${tree.attention_new}` : ''}
              </option>
              {tree.countries.map((c) => (
                <optgroup key={c.id} label={c.name} className="bg-site-dark text-white/60">
                  {c.regions.map((r) => (
                    <option key={r.id} value={String(r.id)} className="bg-site-dark text-white">
                      {r.name} ({r.quest_count}){r.attention_new ? ` — внимание: ${r.attention_new}` : ''}
                    </option>
                  ))}
                </optgroup>
              ))}
              <option value={REGION_NONE} className="bg-site-dark text-white">
                Без края ({tree.no_region.quest_count})
                {tree.no_region.attention_new ? ` — внимание: ${tree.no_region.attention_new}` : ''}
              </option>
            </select>
          ) : treeError ? (
            <ErrorLine message={treeError} onRetry={() => void loadTree()} />
          ) : (
            <span className="text-white/40 text-sm py-1">Загрузка…</span>
          )}
        </label>
        <span className="text-white text-base font-medium break-words min-w-0">{regionTitle}</span>
      </div>

      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setQuery({ tab: 'quests' })}
          className={`${CHIP_BTN} ${tab === 'quests' ? 'chip-outline-active' : ''}`}
        >
          Задания{page ? ` · ${Object.values(page.counts).reduce((a, b) => a + (b ?? 0), 0)}` : ''}
        </button>
        <button
          type="button"
          onClick={() => setQuery({ tab: 'attention' })}
          className={`${CHIP_BTN} ${tab === 'attention' ? 'chip-outline-active' : ''} flex items-center gap-1.5`}
        >
          Требует внимания
          <CountPill value={attention?.new ?? 0} title="Новые пункты" />
          {attentionOpen > 0 && attention?.new === 0 ? <span className="text-white/50">· {attentionOpen}</span> : null}
        </button>
        <button
          type="button"
          onClick={() => setQuery({ tab: 'fates' })}
          className={`${CHIP_BTN} ${tab === 'fates' ? 'chip-outline-active' : ''} flex items-center gap-1.5`}
        >
          Судьбы жителей
          <CountPill
            value={(fateCounts?.pending ?? 0) + (fateCounts?.failed ?? 0)}
            title="Ждут подтверждения или не применились"
          />
        </button>
      </div>

      <div className="gray-bg p-3 sm:p-5 min-w-0">
        {tab === 'fates' ? (
          <NpcFateQueue
            canDecide={canDecideFates}
            pendingCount={fateCounts?.pending ?? 0}
            failedCount={fateCounts?.failed ?? 0}
            onCountsChanged={() => {
              void loadFateCounts();
              void loadAttention();
            }}
          />
        ) : tab === 'attention' ? (
          <AttentionList
            page={attention}
            loading={attLoading}
            error={attError}
            showRegion={crossRegion}
            onReload={afterAttentionChange}
            onOpenQuest={canEdit ? openQuestById : undefined}
          />
        ) : (
          <div className="flex flex-col gap-4 min-w-0">
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => setGroup('')}
                className={`${CHIP_BTN} ${group === '' ? 'chip-outline-active' : ''}`}
              >
                Все
              </button>
              {GROUP_ORDER.map((g) => (
                <button
                  key={g}
                  type="button"
                  onClick={() => setGroup(g)}
                  className={`${CHIP_BTN} ${group === g ? 'chip-outline-active' : ''}`}
                >
                  {GROUP_LABELS[g]}
                  {page?.counts[g] ? ` · ${page.counts[g]}` : ''}
                </button>
              ))}
            </div>
            <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-end gap-3 min-w-0">
              <label className="flex flex-col gap-1 sm:w-48">
                <span className={LABEL}>Состояние</span>
                <select
                  className="input-underline w-full"
                  value={state}
                  onChange={(e) => setState(e.target.value as RegionQuestState | '')}
                >
                  {STATE_FILTERS.map((s) => (
                    <option key={s || 'any'} value={s} className="bg-site-dark text-white">
                      {s ? STATE_LABELS[s] : 'Любое'}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex flex-col gap-1 flex-1 min-w-0 sm:max-w-xs">
                <span className={LABEL}>Поиск</span>
                <span className="flex items-center gap-2 min-w-0">
                  <Search size={14} className="text-white/40 shrink-0" />
                  <input
                    className="input-underline w-full"
                    value={search}
                    maxLength={SEARCH_MAX}
                    placeholder="Название или ID"
                    onChange={(e) => setSearch(e.target.value)}
                  />
                </span>
              </label>
              <button
                type="button"
                onClick={() => setRecent((v) => !v)}
                className={`${CHIP_BTN} ${recent ? 'chip-outline-active' : ''} self-start sm:self-end`}
              >
                Закрыто за {RECENT_DAYS} дней
              </button>
            </div>

            {loading && !page ? (
              <Spinner />
            ) : error && !page ? (
              <ErrorLine message={error} onRetry={() => void loadQuests()} />
            ) : page && page.items.length === 0 ? (
              <p className="text-center text-white/50 text-sm py-6">
                {region === REGION_NONE
                  ? 'Заданий без края нет.'
                  : 'Заданий не найдено. Проверьте фильтры или выберите другой край.'}
              </p>
            ) : page ? (
              <div className={loading ? 'opacity-60' : ''}>
                {error && <p className="text-site-red text-sm mb-3">{error}</p>}
                <RegionQuestTable
                  rows={page.items}
                  showRegion={crossRegion}
                  regionNames={regionNames}
                  onEdit={canEdit ? setEditing : undefined}
                  onNoteSaved={(questId, note) =>
                    setPage((prev) =>
                      prev
                        ? {
                            ...prev,
                            items: prev.items.map((r) => (r.quest_id === questId ? { ...r, admin_note: note } : r)),
                          }
                        : prev,
                    )
                  }
                />
              </div>
            ) : null}
          </div>
        )}
      </div>

      {editing && editSource && (
        <QuestEditorModal
          source={editSource}
          questId={editing.quest_id}
          title={editing.title}
          onClose={() => {
            setEditing(null);
            afterAttentionChange();
          }}
        />
      )}
    </div>
  );
};

export default AdminRegionQuestsPage;
