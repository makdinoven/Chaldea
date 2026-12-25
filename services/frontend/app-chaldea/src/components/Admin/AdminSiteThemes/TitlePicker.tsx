import { useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import useDebounce from '../../../hooks/useDebounce';
import { fetchTitles } from '../../../api/titles';

/* FEAT-263 — search-as-you-type title picker (character-service GET /characters/admin/titles?search=). */

export interface PickedTitle {
  id: number;
  name: string;
}

interface TitlePickerProps {
  value: PickedTitle | null;
  onChange: (title: PickedTitle | null) => void;
}

const TitlePicker = ({ value, onChange }: TitlePickerProps) => {
  const [query, setQuery] = useState('');
  const debounced = useDebounce(query, 300) as string;
  const [results, setResults] = useState<PickedTitle[]>([]);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!debounced.trim()) {
      setResults([]);
      return undefined;
    }
    let alive = true;
    setLoading(true);
    fetchTitles({ search: debounced.trim(), page: 1, per_page: 20 })
      .then((res) => {
        if (!alive) return;
        setResults(res.items.map((t) => ({ id: t.id_title, name: t.name })));
        setOpen(true);
      })
      .catch((err: Error) => toast.error(err.message || 'Не удалось найти титулы'))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [debounced]);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  if (value) {
    return (
      <div className="flex items-center gap-2 min-w-0">
        <span className="text-white text-sm truncate">«{value.name}»</span>
        <span className="text-white/40 text-xs shrink-0">#{value.id}</span>
        <button type="button" onClick={() => onChange(null)} className="text-site-blue text-xs hover:underline shrink-0">
          Сменить
        </button>
      </div>
    );
  }

  return (
    <div ref={boxRef} className="relative w-full min-w-0">
      <input
        className="input-underline w-full"
        placeholder="Найти титул…"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => results.length && setOpen(true)}
      />
      {loading && <span className="absolute right-0 top-1 text-white/40 text-xs">…</span>}
      {open && results.length > 0 && (
        <div className="dropdown-menu absolute left-0 right-0 top-full mt-1 z-30 max-h-64 overflow-y-auto gold-scrollbar">
          {results.map((t) => (
            <button
              key={t.id}
              type="button"
              className="dropdown-item w-full flex items-center gap-2 text-left"
              onClick={() => {
                onChange(t);
                setQuery('');
                setResults([]);
                setOpen(false);
              }}
            >
              <span className="truncate">{t.name}</span>
              <span className="text-white/40 text-xs ml-auto shrink-0">#{t.id}</span>
            </button>
          ))}
        </div>
      )}
      {open && !loading && debounced.trim() && results.length === 0 && (
        <div className="dropdown-menu absolute left-0 right-0 top-full mt-1 z-30 px-3 py-2 text-white/50 text-sm">
          Ничего не найдено
        </div>
      )}
    </div>
  );
};

export default TitlePicker;
