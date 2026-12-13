import { useCallback, useEffect, useState } from 'react';
import toast from 'react-hot-toast';
import { EntityListPicker } from '../Admin/DungeonsPage/editor/pickers';
import { fetchItem, setItemReadPages, type ItemReadPage } from '../../api/items';
import type { ApiError } from '../../api/client';
import { useAppSelector } from '../../redux/store';
import { selectPermissions } from '../../redux/slices/userSlice';
import { hasPermission } from '../../utils/permissions';
import { QUEST_SOURCE_ITEMS_MAX, type QuestSourceItemAdmin } from '../../types/quests';
import ReadPagesEditor, {
  cleanReadPages,
  readPagesProblem,
  sameReadPages,
  toEditableReadPages,
} from '../ItemsAdminPage/ReadPagesEditor';

/*
  FEAT-223: «Предмет» source of the quest editor — the linked note items and, per item, the text a player reads.
  FEAT-225: the text is a list of pages, an item property (inventory `items.read_pages`): it is saved at once
  through `PUT /inventory/admin/items/{id}/read-pages` (`items:update`), independently of the quest «Сохранить».
*/

const NO_EDIT_RIGHTS = 'Нет прав на редактирование предметов';
const NO_READ_RIGHTS = 'Нет прав на просмотр предметов';

/** inventory `client` errors are plain Errors with the backend text + `status` */
const itemsErrorMessage = (err: unknown, fallback: string, forbidden: string): string => {
  const e = err as ApiError | undefined;
  if (e?.status === 403) return forbidden;
  return e?.message || fallback;
};

interface ReadPagesRowProps {
  itemId: number;
  info: QuestSourceItemAdmin | undefined;
  canEdit: boolean;
  canRead: boolean;
  /** after a successful save: the item now has / has no text */
  onSaved: (hasText: boolean) => void;
}

/** One linked item: status badges + an expandable editor of its read pages. */
const ReadPagesRow = ({ itemId, info, canEdit, canRead, onSaved }: ReadPagesRowProps) => {
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pages, setPages] = useState<ItemReadPage[]>([]);
  /** the stored pages (null = not loaded yet) */
  const [savedPages, setSavedPages] = useState<ItemReadPage[] | null>(null);
  const [name, setName] = useState<string | null>(info?.name ?? null);

  const deleted = info ? !info.exists : false;
  const hasText = savedPages !== null ? cleanReadPages(savedPages) !== null : info?.has_read_text;
  const pageCount = savedPages !== null ? (cleanReadPages(savedPages)?.length ?? 0) : null;

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const loaded = (await fetchItem(itemId)) as { name?: string; read_pages?: ItemReadPage[] | null };
      const editable = toEditableReadPages(loaded.read_pages);
      setPages(editable);
      setSavedPages(editable);
      if (loaded.name) setName(loaded.name);
    } catch (e) {
      setError(itemsErrorMessage(e, 'Не удалось загрузить текст предмета', NO_READ_RIGHTS));
    } finally {
      setLoading(false);
    }
  }, [itemId]);

  // A freshly picked item is not in the saved quest's view: load its name and text right away
  const known = Boolean(info);
  useEffect(() => {
    if (!known && canRead) void load();
  }, [known, canRead, load]);

  const toggle = () => {
    setOpen((v) => !v);
    if (!open && savedPages === null && !loading) void load();
  };

  const save = async () => {
    const problem = readPagesProblem(pages);
    if (problem) {
      setError(problem);
      toast.error(problem);
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const res = await setItemReadPages(itemId, cleanReadPages(pages));
      const editable = toEditableReadPages(res.read_pages);
      setSavedPages(editable);
      setPages(editable);
      onSaved(res.has_read_text);
      toast.success('Текст записки сохранён');
    } catch (e) {
      const msg = itemsErrorMessage(e, 'Не удалось сохранить текст записки', NO_EDIT_RIGHTS);
      setError(msg);
      toast.error(msg);
    } finally {
      setSaving(false);
    }
  };

  const dirty = savedPages !== null && !sameReadPages(pages, savedPages);

  return (
    <div className="flex flex-col gap-2 bg-white/[0.03] rounded-card p-3 min-w-0">
      <div className="flex flex-col sm:flex-row sm:items-center gap-2 min-w-0">
        <div className="flex items-center gap-2 flex-wrap min-w-0 flex-1">
          {info?.image && <img src={info.image} alt="" className="w-7 h-7 rounded object-cover bg-white/5 shrink-0" />}
          <span className="text-white text-sm break-words min-w-0">{name ?? `Предмет #${itemId}`}</span>
          <span className="text-white/40 text-xs">#{itemId}</span>
          {deleted ? (
            <span className="px-2 py-0.5 rounded-full bg-site-red/20 text-site-red text-[10px] font-medium uppercase">
              Удалён
            </span>
          ) : hasText === undefined ? null : hasText ? (
            <span className="px-2 py-0.5 rounded-full bg-site-blue/20 text-site-blue text-[10px] font-medium uppercase">
              {pageCount ? `${pageCount} стр.` : 'Есть текст'}
            </span>
          ) : (
            <span
              className="px-2 py-0.5 rounded-full bg-gold/15 text-gold text-[10px] font-medium uppercase"
              title="При чтении покажется описание предмета"
            >
              Нет текста
            </span>
          )}
        </div>
        {!deleted && canRead && (
          <button
            type="button"
            onClick={toggle}
            className={`self-start sm:self-center text-sm transition-colors shrink-0 ${
              open ? 'text-gold' : 'text-white hover:text-site-blue'
            }`}
          >
            {open ? 'Свернуть' : hasText ? 'Изменить текст' : 'Текст записки'}
          </button>
        )}
      </div>

      {open && (
        <div className="flex flex-col gap-2 min-w-0">
          {loading ? (
            <div className="flex items-center gap-2 text-white/50 text-sm">
              <div className="w-4 h-4 border-2 border-white/30 border-t-gold rounded-full animate-spin" />
              Загрузка текста…
            </div>
          ) : savedPages === null ? (
            error && <span className="text-site-red text-xs">{error}</span>
          ) : (
            <>
              <ReadPagesEditor pages={pages} onChange={setPages} readOnly={!canEdit} />
              <span className="text-white/40 text-xs leading-snug">
                Текст хранится у предмета (виден и в редакторе предмета) и сохраняется сразу, отдельно от задания.
                Без страниц — при чтении покажется описание предмета.
              </span>
              {canEdit ? (
                <button
                  type="button"
                  onClick={() => void save()}
                  disabled={saving || !dirty}
                  className="btn-line !w-auto self-start !text-xs !py-1.5 !px-4 disabled:opacity-50"
                >
                  {saving ? 'Сохранение…' : 'Сохранить текст'}
                </button>
              ) : (
                <span className="text-white/55 text-xs">{NO_EDIT_RIGHTS}</span>
              )}
              {error && <span className="text-site-red text-xs">{error}</span>}
            </>
          )}
        </div>
      )}
    </div>
  );
};

interface QuestSourceItemsFieldProps {
  ids: number[];
  /** the linked items of the saved quest (server view) */
  info: QuestSourceItemAdmin[];
  onChange: (ids: number[]) => void;
}

const QuestSourceItemsField = ({ ids, info, onChange }: QuestSourceItemsFieldProps) => {
  const permissions = useAppSelector(selectPermissions);
  const canEdit = hasPermission(permissions, 'items:update');
  const canRead = hasPermission(permissions, 'items:read');
  /** has_read_text after a save in this session (overrides the server view) */
  const [textState, setTextState] = useState<Record<number, boolean>>({});

  const infoOf = (id: number): QuestSourceItemAdmin | undefined => {
    const base = info.find((i) => i.item_id === id);
    if (!(id in textState)) return base;
    return { item_id: id, name: base?.name ?? null, image: base?.image ?? null, exists: true, has_read_text: textState[id] };
  };

  return (
    <div className="flex flex-col gap-2 min-w-0">
      <span className="text-white/50 text-xs font-medium uppercase tracking-[0.06em]">
        Предметы-записки ({ids.length}/{QUEST_SOURCE_ITEMS_MAX})
      </span>
      <EntityListPicker kind="item" ids={ids} onChange={onChange} />
      {ids.length > 0 && (
        <div className="flex flex-col gap-2 min-w-0">
          {ids.map((id) => (
            <ReadPagesRow
              key={id}
              itemId={id}
              info={infoOf(id)}
              canEdit={canEdit}
              canRead={canRead}
              onSaved={(has) => setTextState((prev) => ({ ...prev, [id]: has }))}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export default QuestSourceItemsField;
