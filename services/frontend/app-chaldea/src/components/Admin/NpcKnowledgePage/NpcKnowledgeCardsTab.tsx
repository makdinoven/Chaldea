import { useCallback, useEffect, useRef, useState } from 'react';
import { apiErrorMessage } from '../../../api/errors';
import type { GeoOption } from '../../../api/adminGeo';
import { fetchNpcKnowledgeCards } from '../../../api/npcKnowledge';
import {
  NPC_KNOWLEDGE_LAYERS,
  NPC_KNOWLEDGE_LAYER_LABELS,
  NPC_KNOWLEDGE_PAGE_SIZE,
  type NpcKnowledgeCard,
  type NpcKnowledgeCardsQuery,
  type NpcKnowledgeLayer,
  type NpcKnowledgeTopic,
} from '../../../types/npcKnowledge';
import AdminPagination from '../AdminPagination/AdminPagination';
import { ExpandableRow, ExpandedPanelShell, useDirtyGuard } from '../ExpandableList';
import ConfirmDialog from '../../pages/LocationPage/ConfirmDialog';
import NpcKnowledgeCardEditor from './NpcKnowledgeCardEditor';
import NpcKnowledgeTargetPicker from './NpcKnowledgeTargetPicker';

/*
  FEAT-261 — tab «Памятки»: filters (layer, target, status, search), the paged list of cards on
  expandable plates (title, target, chars, «Черновик» / «Одобрено») and the editor under the open one.
*/

type StatusFilter = '' | 'draft' | 'approved';
type OpenTarget = number | 'new' | null;

const SEARCH_DEBOUNCE_MS = 400;

const LAYER_ICONS: Record<NpcKnowledgeLayer, string> = {
  world: '🌍',
  country: '🏛️',
  region: '🗺️',
  craft: '🛠️',
  organization: '🎖️',
};

const GRID = 'sm:grid-cols-[minmax(0,2fr)_minmax(0,1.2fr)_80px_110px_auto]';

const LayerAvatar = ({ layer }: { layer: NpcKnowledgeLayer }) => (
  <span className="w-10 h-10 shrink-0 rounded-full bg-white/[0.06] flex items-center justify-center text-lg" aria-hidden>
    {LAYER_ICONS[layer]}
  </span>
);

const StatusBadge = ({ approved }: { approved: boolean }) => (
  <span
    className={`inline-flex w-fit rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
      approved ? 'bg-gold/15 text-gold' : 'bg-white/[0.08] text-white/60'
    }`}
  >
    {approved ? 'Одобрено' : 'Черновик'}
  </span>
);

const targetLabel = (c: NpcKnowledgeCard): string => {
  if (c.layer === 'world') return 'Весь мир';
  if (c.target_missing) return '(цель удалена)';
  return `${NPC_KNOWLEDGE_LAYER_LABELS[c.layer]}: ${c.target_name ?? `#${c.target_id}`}`;
};

interface NpcKnowledgeCardsTabProps {
  countries: GeoOption[];
  topics: NpcKnowledgeTopic[];
  canEdit: boolean;
  canApprove: boolean;
}

const NpcKnowledgeCardsTab = ({ countries, topics, canEdit, canApprove }: NpcKnowledgeCardsTabProps) => {
  const [layer, setLayer] = useState<NpcKnowledgeLayer | ''>('');
  const [targetId, setTargetId] = useState<number | null>(null);
  const [status, setStatus] = useState<StatusFilter>('');
  const [qInput, setQInput] = useState('');
  const [q, setQ] = useState('');
  const [page, setPage] = useState(1);

  const [items, setItems] = useState<NpcKnowledgeCard[]>([]);
  const [total, setTotal] = useState(0);
  const [pageSize, setPageSize] = useState(NPC_KNOWLEDGE_PAGE_SIZE);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [open, setOpen] = useState<OpenTarget>(null);
  const openRowRef = useRef<HTMLDivElement>(null);
  const { onDirtyChange, guard, pendingLeave, confirmLeave, cancelLeave, resetDirty } = useDirtyGuard(open !== null);

  useEffect(() => {
    const t = window.setTimeout(() => {
      setQ(qInput.trim());
      setPage(1);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(t);
  }, [qInput]);

  const load = useCallback(() => {
    const query: NpcKnowledgeCardsQuery = { page };
    if (layer) query.layer = layer;
    if (layer && layer !== 'world' && targetId) query.target_id = targetId;
    if (status) query.approved = status === 'approved';
    if (q) query.q = q;
    setLoading(true);
    setError(null);
    fetchNpcKnowledgeCards(query)
      .then((data) => {
        setItems(data.items);
        setTotal(data.total);
        if (data.page_size) setPageSize(data.page_size);
      })
      .catch((err: unknown) => setError(apiErrorMessage(err, 'Не удалось загрузить памятки')))
      .finally(() => setLoading(false));
  }, [layer, targetId, status, q, page]);

  useEffect(() => {
    load();
  }, [load]);

  const onSaved = (card: NpcKnowledgeCard, created: boolean) => {
    if (created) {
      setItems((prev) => [card, ...prev]);
      setTotal((t) => t + 1);
      setOpen(card.id);
    } else {
      setItems((prev) => prev.map((c) => (c.id === card.id ? card : c)));
    }
  };

  const onDeleted = (id: number) => {
    resetDirty();
    setOpen(null);
    setItems((prev) => prev.filter((c) => c.id !== id));
    setTotal((t) => Math.max(0, t - 1));
  };

  const editor = (card: NpcKnowledgeCard | null) => (
    <ExpandedPanelShell
      title={card ? card.title : 'Новая памятка'}
      bodyKey={card ? `card-${card.id}` : 'card-new'}
      scrollTargetRef={openRowRef}
    >
      <NpcKnowledgeCardEditor
        card={card}
        countries={countries}
        topics={topics}
        canEdit={canEdit}
        canApprove={canApprove}
        onSaved={onSaved}
        onDeleted={onDeleted}
        onCancel={() => guard(() => setOpen(null))}
        onDirtyChange={onDirtyChange}
      />
    </ExpandedPanelShell>
  );

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div className="flex flex-col gap-4 min-w-0">
      {/* Filters */}
      <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-end gap-3 min-w-0">
        <label className="flex flex-col gap-1 min-w-0 sm:w-[170px]">
          <span className="text-white/50 text-xs">Слой</span>
          <select
            value={layer}
            onChange={(e) => {
              setLayer(e.target.value as NpcKnowledgeLayer | '');
              setTargetId(null);
              setPage(1);
            }}
            className="input-underline !text-sm w-full"
          >
            <option value="" className="bg-site-dark text-white">
              Все слои
            </option>
            {NPC_KNOWLEDGE_LAYERS.map((l) => (
              <option key={l} value={l} className="bg-site-dark text-white">
                {NPC_KNOWLEDGE_LAYER_LABELS[l]}
              </option>
            ))}
          </select>
        </label>
        {layer && layer !== 'world' && (
          <div className="flex flex-col gap-1 min-w-0 sm:w-[260px]">
            <span className="text-white/50 text-xs">О чём</span>
            <NpcKnowledgeTargetPicker
              layer={layer}
              value={targetId}
              onChange={(id) => {
                setTargetId(id);
                setPage(1);
              }}
              countries={countries}
              topics={topics}
              allowAll
            />
          </div>
        )}
        <label className="flex flex-col gap-1 min-w-0 sm:w-[150px]">
          <span className="text-white/50 text-xs">Статус</span>
          <select
            value={status}
            onChange={(e) => {
              setStatus(e.target.value as StatusFilter);
              setPage(1);
            }}
            className="input-underline !text-sm w-full"
          >
            <option value="" className="bg-site-dark text-white">
              Все
            </option>
            <option value="draft" className="bg-site-dark text-white">
              Черновики
            </option>
            <option value="approved" className="bg-site-dark text-white">
              Одобренные
            </option>
          </select>
        </label>
        <label className="flex flex-col gap-1 min-w-0 sm:flex-1 sm:min-w-[180px]">
          <span className="text-white/50 text-xs">Поиск</span>
          <input
            value={qInput}
            onChange={(e) => setQInput(e.target.value)}
            className="input-underline !text-sm w-full"
            placeholder="Название или текст"
          />
        </label>
        {canEdit && (
          <button
            type="button"
            onClick={() => guard(() => setOpen('new'))}
            disabled={open === 'new'}
            className="btn-blue !text-sm !px-5 !py-1.5 self-start sm:self-end disabled:opacity-50"
          >
            Новая памятка
          </button>
        )}
      </div>

      {open === 'new' && (
        <ExpandableRow
          open
          onToggle={() => guard(() => setOpen(null))}
          avatar={<LayerAvatar layer="region" />}
          title="Новая памятка"
          gridClassName={GRID}
          rowRef={openRowRef}
        >
          {editor(null)}
        </ExpandableRow>
      )}

      {error && (
        <div className="flex flex-wrap items-center gap-3 text-sm text-site-red">
          <span>{error}</span>
          <button type="button" onClick={load} className="site-link text-xs min-h-[32px]">
            Повторить
          </button>
        </div>
      )}

      {loading && items.length === 0 && !error && <span className="text-white/40 text-sm">Загрузка...</span>}
      {!loading && !error && items.length === 0 && <span className="text-white/40 text-sm">Памяток не найдено</span>}

      <div className={`flex flex-col gap-1 min-w-0 ${loading ? 'opacity-60' : ''}`}>
        {items.map((c) => {
          const isOpen = open === c.id;
          return (
            <ExpandableRow
              key={c.id}
              open={isOpen}
              onToggle={() => guard(() => setOpen(isOpen ? null : c.id))}
              avatar={<LayerAvatar layer={c.layer} />}
              title={c.title}
              subtitle={`#${c.id} · ${NPC_KNOWLEDGE_LAYER_LABELS[c.layer]}`}
              gridClassName={GRID}
              rowRef={isOpen ? openRowRef : undefined}
              cells={
                <>
                  <span
                    className={`pl-[52px] sm:pl-0 text-xs sm:text-sm break-words min-w-0 ${
                      c.target_missing ? 'text-site-red' : 'text-white/70'
                    }`}
                  >
                    {targetLabel(c)}
                  </span>
                  <span className="pl-[52px] sm:pl-0 text-white/40 text-xs">{c.chars} зн.</span>
                  <span className="pl-[52px] sm:pl-0">
                    <StatusBadge approved={c.approved} />
                  </span>
                </>
              }
            >
              {isOpen && editor(c)}
            </ExpandableRow>
          );
        })}
      </div>

      {totalPages > 1 && (
        <AdminPagination
          page={page}
          totalPages={totalPages}
          total={total}
          pageSize={pageSize}
          onPageChange={(p) => guard(() => setPage(p))}
        />
      )}

      {pendingLeave && (
        <ConfirmDialog
          title="Несохранённые изменения"
          message="Есть несохранённые изменения. Уйти без сохранения?"
          confirmLabel="Уйти"
          danger
          onConfirm={confirmLeave}
          onCancel={cancelLeave}
        />
      )}
    </div>
  );
};

export default NpcKnowledgeCardsTab;
