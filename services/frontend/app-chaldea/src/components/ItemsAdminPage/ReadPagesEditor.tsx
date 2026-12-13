import { useRef } from 'react';
import {
  READ_PAGES_MAX,
  READ_PAGE_TEXT_MAX,
  READ_PAGE_TITLE_MAX,
  type ItemReadPage,
} from '../../api/items';

/*
  FEAT-225: the pages a player reads on an item (a book / note) — `items.read_pages`.
  Shared by the item form and the «Предмет» source of the quest editor. Controlled: the
  caller owns the list; titles are kept as typed ('' = no title) and cleaned on save.
*/

/** The server form of the pages: trimmed, blank title → null, empty pages dropped, nothing left → null */
export const cleanReadPages = (pages: ItemReadPage[] | null | undefined): ItemReadPage[] | null => {
  if (!pages) return null;
  const out = pages
    .map((p) => ({ title: (p.title ?? '').trim() || null, text: (p.text ?? '').trim() }))
    .filter((p) => p.title !== null || p.text !== '');
  return out.length ? out : null;
};

/** The server's checks (inventory `normalize_read_pages`) in Russian, or null when the pages can be saved */
export const readPagesProblem = (pages: ItemReadPage[] | null | undefined): string | null => {
  if (!pages) return null;
  if (pages.length > READ_PAGES_MAX) return `Не больше ${READ_PAGES_MAX} страниц`;
  for (let i = 0; i < pages.length; i += 1) {
    const title = (pages[i].title ?? '').trim();
    const text = (pages[i].text ?? '').trim();
    if (title && !text) return `Страница ${i + 1}: нет текста`;
    if (title.length > READ_PAGE_TITLE_MAX) return `Страница ${i + 1}: заголовок длиннее ${READ_PAGE_TITLE_MAX} символов`;
    if (text.length > READ_PAGE_TEXT_MAX) return `Страница ${i + 1}: текст длиннее ${READ_PAGE_TEXT_MAX} символов`;
  }
  return null;
};

/** true when both lists save to the same pages */
export const sameReadPages = (a: ItemReadPage[] | null | undefined, b: ItemReadPage[] | null | undefined): boolean =>
  JSON.stringify(cleanReadPages(a)) === JSON.stringify(cleanReadPages(b));

/** A server value (or null) → the editable list (titles as strings) */
export const toEditableReadPages = (pages: ItemReadPage[] | null | undefined): ItemReadPage[] =>
  Array.isArray(pages) ? pages.map((p) => ({ title: p.title ?? '', text: p.text ?? '' })) : [];

const LABEL = 'text-white/50 text-xs font-medium uppercase tracking-[0.06em]';
const ICON_BTN =
  'min-w-[36px] h-9 px-2 rounded-card border border-white/15 text-white/80 text-sm hover:border-gold/60 hover:text-gold transition-colors duration-200 ease-site disabled:opacity-30 disabled:hover:border-white/15 disabled:hover:text-white/80';

interface ReadPagesEditorProps {
  pages: ItemReadPage[];
  onChange: (pages: ItemReadPage[]) => void;
  readOnly?: boolean;
}

const ReadPagesEditor = ({ pages, onChange, readOnly = false }: ReadPagesEditorProps) => {
  // Stable React keys that follow the pages through reorder / removal
  const keysRef = useRef<number[]>([]);
  const nextKey = useRef(1);
  if (keysRef.current.length !== pages.length) {
    keysRef.current = pages.map(() => nextKey.current++);
  }

  const commit = (next: ItemReadPage[], keys: number[]) => {
    keysRef.current = keys;
    onChange(next);
  };

  const update = (index: number, patch: Partial<ItemReadPage>) =>
    commit(
      pages.map((p, i) => (i === index ? { ...p, ...patch } : p)),
      keysRef.current,
    );

  const move = (index: number, delta: number) => {
    const to = index + delta;
    if (to < 0 || to >= pages.length) return;
    const next = [...pages];
    const keys = [...keysRef.current];
    [next[index], next[to]] = [next[to], next[index]];
    [keys[index], keys[to]] = [keys[to], keys[index]];
    commit(next, keys);
  };

  const remove = (index: number) =>
    commit(
      pages.filter((_, i) => i !== index),
      keysRef.current.filter((_, i) => i !== index),
    );

  const add = () => {
    if (pages.length >= READ_PAGES_MAX) return;
    commit([...pages, { title: '', text: '' }], [...keysRef.current, nextKey.current++]);
  };

  const problem = readPagesProblem(pages);

  return (
    <div className="flex flex-col gap-3 min-w-0">
      {pages.length === 0 && <span className="text-white/50 text-sm">Нет текста для чтения</span>}

      {pages.map((page, index) => {
        const title = page.title ?? '';
        const titleOnly = title.trim() !== '' && page.text.trim() === '';
        return (
          <div
            key={keysRef.current[index]}
            className="flex flex-col gap-2 border border-white/10 rounded-card p-3 bg-white/[0.02] min-w-0"
          >
            <div className="flex flex-wrap items-center gap-2 min-w-0">
              <span className="text-gold text-xs font-medium uppercase tracking-[0.06em] flex-1 min-w-0">
                Страница {index + 1} из {pages.length}
              </span>
              {!readOnly && (
                <div className="flex items-center gap-1.5 shrink-0">
                  <button
                    type="button"
                    onClick={() => move(index, -1)}
                    disabled={index === 0}
                    className={ICON_BTN}
                    title="Выше"
                    aria-label={`Страница ${index + 1}: выше`}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    onClick={() => move(index, 1)}
                    disabled={index === pages.length - 1}
                    className={ICON_BTN}
                    title="Ниже"
                    aria-label={`Страница ${index + 1}: ниже`}
                  >
                    ↓
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(index)}
                    className="h-9 px-3 rounded-card border border-site-red/40 text-site-red text-xs hover:bg-site-red/10 transition-colors duration-200 ease-site"
                  >
                    Удалить
                  </button>
                </div>
              )}
            </div>

            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>
                Заголовок (необязательно, {title.length}/{READ_PAGE_TITLE_MAX})
              </span>
              <input
                value={title}
                maxLength={READ_PAGE_TITLE_MAX}
                readOnly={readOnly}
                onChange={(e) => update(index, { title: e.target.value })}
                placeholder="Глава I"
                className="input-underline !text-sm w-full"
              />
            </label>

            <label className="flex flex-col gap-1 min-w-0">
              <span className={LABEL}>
                Текст ({page.text.length}/{READ_PAGE_TEXT_MAX})
              </span>
              <textarea
                value={page.text}
                maxLength={READ_PAGE_TEXT_MAX}
                readOnly={readOnly}
                onChange={(e) => update(index, { text: e.target.value })}
                rows={5}
                placeholder="Если ты читаешь это…"
                className="textarea-bordered w-full"
              />
            </label>
            {titleOnly && <span className="text-site-red text-xs">На странице есть заголовок, но нет текста</span>}
          </div>
        );
      })}

      {!readOnly && (
        <div className="flex flex-wrap items-center gap-3">
          <button
            type="button"
            onClick={add}
            disabled={pages.length >= READ_PAGES_MAX}
            className="btn-line !w-auto !text-xs !py-1.5 !px-4 disabled:opacity-50"
          >
            + Страница
          </button>
          <span className="text-white/40 text-xs tabular-nums">
            {pages.length}/{READ_PAGES_MAX} стр.
          </span>
        </div>
      )}
      {problem && <span className="text-site-red text-xs">{problem}</span>}
    </div>
  );
};

export default ReadPagesEditor;
