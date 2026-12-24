import { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import toast from 'react-hot-toast';
import useDebounce from '../../../hooks/useDebounce';
import { apiErrorMessage } from '../../../api/errors';

/* FEAT-265 — search-as-you-type item picker (same source as the mob loot editor: GET /inventory/items?q=). */

export interface PickedItem {
  id: number;
  name: string;
  image?: string | null;
}

interface ItemPickerProps {
  value: PickedItem | null;
  onChange: (item: PickedItem | null) => void;
  placeholder?: string;
}

const ItemPicker = ({ value, onChange, placeholder = 'Найти предмет…' }: ItemPickerProps) => {
  const [query, setQuery] = useState('');
  const debounced = useDebounce(query, 300) as string;
  const [results, setResults] = useState<PickedItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [open, setOpen] = useState(false);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!debounced.trim()) {
      setResults([]);
      return;
    }
    let alive = true;
    setLoading(true);
    axios.get('/inventory/items', { params: { q: debounced.trim(), page: 1, page_size: 20 } })
      .then((res) => {
        if (!alive) return;
        const data = res.data;
        const items: PickedItem[] = (Array.isArray(data) ? data : data.items ?? [])
          .map((i: { id: number; name: string; image?: string | null }) => ({ id: i.id, name: i.name, image: i.image }));
        setResults(items);
        setOpen(true);
      })
      .catch((err) => toast.error(apiErrorMessage(err, 'Не удалось найти предметы')))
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
        {value.image && <img src={value.image} alt="" className="w-8 h-8 rounded-full object-cover shrink-0" />}
        <span className="text-white text-sm truncate">{value.name}</span>
        <span className="text-white/40 text-xs shrink-0">#{value.id}</span>
        <button
          type="button"
          onClick={() => onChange(null)}
          className="text-site-blue text-xs hover:underline shrink-0"
        >
          Сменить
        </button>
      </div>
    );
  }

  return (
    <div ref={boxRef} className="relative w-full min-w-0">
      <input
        className="input-underline w-full"
        placeholder={placeholder}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onFocus={() => results.length && setOpen(true)}
      />
      {loading && <span className="absolute right-0 top-1 text-white/40 text-xs">…</span>}
      {open && results.length > 0 && (
        <div className="dropdown-menu absolute left-0 right-0 top-full mt-1 z-30 max-h-64 overflow-y-auto gold-scrollbar">
          {results.map((item) => (
            <button
              key={item.id}
              type="button"
              className="dropdown-item w-full flex items-center gap-2 text-left"
              onClick={() => {
                onChange(item);
                setQuery('');
                setResults([]);
                setOpen(false);
              }}
            >
              {item.image && <img src={item.image} alt="" className="w-6 h-6 rounded-full object-cover shrink-0" />}
              <span className="truncate">{item.name}</span>
              <span className="text-white/40 text-xs ml-auto shrink-0">#{item.id}</span>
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

export default ItemPicker;
