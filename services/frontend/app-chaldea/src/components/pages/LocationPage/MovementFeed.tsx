import { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import toast from 'react-hot-toast';
import { ChevronDown, ChevronUp, User } from 'react-feather';
import { fetchLocationMovements } from '../../../api/locationMovements';
import type { MovementItem } from '../../../types/locationMovements';
import { formatRelativeTime } from '../../../utils/serverDate';

/**
 * FEAT-250: «Кто приходил и уходил» — a compact strip between the composer
 * and the chronicle. The sentences come rendered from the server (`parts`);
 * here they only become links. Nothing is shown while the feed is empty.
 */

const FEED_LIMIT = 30;
const INITIAL_VISIBLE = 5;
const MORE_STEP = 10;
const COLLAPSED_KEY = 'chaldea:movementFeedCollapsed';
const LOAD_ERROR_TEXT = 'Не удалось загрузить перемещения';

interface MovementFeedProps {
  locationId: number;
  /** bumped by the page when the feed may have changed (poll, own move) */
  refreshKey: number;
}

const readCollapsed = (): boolean => {
  try {
    return window.localStorage.getItem(COLLAPSED_KEY) === '1';
  } catch {
    return false;
  }
};

const MovementRow = ({ item }: { item: MovementItem }) => (
  <li className="flex items-start gap-2 min-w-0 py-1">
    <span className="relative flex-shrink-0 w-6 h-6 rounded-full overflow-hidden border border-white/20 bg-white/[0.04] flex items-center justify-center mt-0.5">
      {item.character_avatar ? (
        <img
          src={item.character_avatar}
          alt=""
          className="w-full h-full object-cover"
          loading="lazy"
        />
      ) : (
        <User size={14} className="text-white/40" aria-hidden />
      )}
    </span>
    <div className="flex-1 min-w-0 flex flex-col sm:flex-row sm:items-baseline sm:gap-3">
      <p className="flex-1 min-w-0 break-words text-white/70 text-xs sm:text-sm leading-snug">
        {item.parts.map((part, i) => {
          if (part.type === 'character') {
            const name = part.text || item.character_name;
            return item.user_id !== null ? (
              <Link
                key={i}
                to={`/user-profile/${item.user_id}`}
                className="gold-text font-medium hover:underline"
              >
                {name}
              </Link>
            ) : (
              <span key={i} className="gold-text font-medium">
                {name}
              </span>
            );
          }
          if (part.type === 'location' && item.other_location_id !== null) {
            return (
              <Link key={i} to={`/location/${item.other_location_id}`} className="site-link">
                {part.text}
              </Link>
            );
          }
          return <span key={i}>{part.text}</span>;
        })}
      </p>
      <span className="flex-shrink-0 text-white/35 text-[11px] sm:text-xs whitespace-nowrap">
        {formatRelativeTime(item.created_at)}
      </span>
    </div>
  </li>
);

const MovementFeed = ({ locationId, refreshKey }: MovementFeedProps) => {
  const [items, setItems] = useState<MovementItem[]>([]);
  const [failed, setFailed] = useState(false);
  const [visible, setVisible] = useState(INITIAL_VISIBLE);
  const [collapsed, setCollapsed] = useState<boolean>(readCollapsed);
  const errorToastShown = useRef(false);
  /** only the newest request may write (a slow answer for the previous location is dropped) */
  const requestSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    try {
      const next = await fetchLocationMovements(locationId, FEED_LIMIT);
      if (seq !== requestSeq.current) return;
      setItems(next);
      setFailed(false);
      errorToastShown.current = false;
    } catch {
      if (seq !== requestSeq.current) return;
      setFailed(true);
      // one toast per failure streak; the inline line stays until a reload works
      if (!errorToastShown.current) {
        errorToastShown.current = true;
        toast.error(LOAD_ERROR_TEXT);
      }
    }
  }, [locationId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  // a new location starts with the short list again
  useEffect(() => {
    setVisible(INITIAL_VISIBLE);
    setItems([]); // never show the previous location's rows under this one
  }, [locationId]);

  const toggleCollapsed = () => {
    setCollapsed((prev) => {
      const next = !prev;
      try {
        window.localStorage.setItem(COLLAPSED_KEY, next ? '1' : '0');
      } catch {
        /* private mode: the choice just isn't remembered */
      }
      return next;
    });
  };

  if (failed && items.length === 0) {
    return (
      <div className="flex flex-wrap items-center gap-x-2 px-1 text-xs text-white/50">
        <span>{LOAD_ERROR_TEXT}.</span>
        <button type="button" className="site-link text-xs" onClick={() => void load()}>
          Повторить
        </button>
      </div>
    );
  }

  if (items.length === 0) return null;

  const shown = items.slice(0, visible);
  const canShowMore = visible < items.length;
  const canShrink = visible > INITIAL_VISIBLE;

  return (
    <section className="px-1" aria-label="Перемещения">
      <button
        type="button"
        onClick={toggleCollapsed}
        className="flex items-center gap-1.5 min-h-[36px] text-white/45 hover:text-white/70 text-xs uppercase tracking-wide transition-colors"
        aria-expanded={!collapsed}
      >
        <span>Перемещения</span>
        <span className="text-white/30 normal-case">{items.length}</span>
        {collapsed ? <ChevronDown size={14} aria-hidden /> : <ChevronUp size={14} aria-hidden />}
      </button>
      {!collapsed && (
        <>
          <ul className="flex flex-col">
            {shown.map((item) => (
              <MovementRow key={item.id} item={item} />
            ))}
          </ul>
          {(canShowMore || canShrink) && (
            <div className="flex gap-4 pt-1">
              {canShowMore && (
                <button
                  type="button"
                  className="site-link text-xs min-h-[32px]"
                  onClick={() => setVisible((v) => Math.min(v + MORE_STEP, items.length))}
                >
                  ещё
                </button>
              )}
              {canShrink && (
                <button
                  type="button"
                  className="site-link text-xs min-h-[32px]"
                  onClick={() => setVisible(INITIAL_VISIBLE)}
                >
                  свернуть
                </button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
};

export default MovementFeed;
