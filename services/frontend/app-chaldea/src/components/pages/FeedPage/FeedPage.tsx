import { useCallback, useEffect, useRef, useState } from 'react';
import {
  getPostsFeed,
  type LatestRoleplayPost,
  type PostsFeedAuthor,
} from '../../../api/api';
import FeedPostRow from './FeedPostRow';

/** FEAT-266: page size, the window (the server caps it at 7 days) and how often to look for fresh posts. */
const PAGE_SIZE = 20;
const FEED_DAYS = 7;
const NEW_POSTS_CHECK_MS = 30_000;

const AUTHOR_FILTERS: { value: PostsFeedAuthor; label: string }[] = [
  { value: 'all', label: 'Все' },
  { value: 'players', label: 'Игроки' },
  { value: 'npc', label: 'Жители' },
];

const LOAD_ERROR = 'Не удалось загрузить ленту. Проверьте соединение и попробуйте ещё раз.';
const MORE_ERROR = 'Не удалось загрузить следующие посты.';

const FeedPage = () => {
  const [author, setAuthor] = useState<PostsFeedAuthor>('all');
  const [posts, setPosts] = useState<LatestRoleplayPost[]>([]);
  const [cursor, setCursor] = useState<number | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [hasNewPosts, setHasNewPosts] = useState(false);
  // Bumped on every first-page load, so a slow answer for an old filter never overwrites the current one.
  const requestSeq = useRef(0);

  const loadFirstPage = useCallback(async (filter: PostsFeedAuthor) => {
    const seq = ++requestSeq.current;
    setLoading(true);
    setError(null);
    setMoreError(null);
    setHasNewPosts(false);
    try {
      const page = await getPostsFeed({ limit: PAGE_SIZE, days: FEED_DAYS, author: filter });
      if (seq !== requestSeq.current) return;
      setPosts(page.items);
      setCursor(page.next_before_id);
      setHasMore(page.has_more);
    } catch {
      if (seq !== requestSeq.current) return;
      setPosts([]);
      setHasMore(false);
      setError(LOAD_ERROR);
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadFirstPage(author);
  }, [author, loadFirstPage]);

  const loadMore = async () => {
    if (!cursor || loadingMore) return;
    const seq = requestSeq.current;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await getPostsFeed({ beforeId: cursor, limit: PAGE_SIZE, days: FEED_DAYS, author });
      if (seq !== requestSeq.current) return;
      setPosts((prev) => {
        const known = new Set(prev.map((p) => p.post_id));
        return [...prev, ...page.items.filter((p) => !known.has(p.post_id))];
      });
      setCursor(page.next_before_id);
      setHasMore(page.has_more);
    } catch {
      if (seq === requestSeq.current) setMoreError(MORE_ERROR);
    } finally {
      setLoadingMore(false);
    }
  };

  // Quietly look for posts newer than the top one; the reader decides when to jump back to the top.
  const topPostId = posts[0]?.post_id;
  useEffect(() => {
    if (loading || error) return undefined;
    const interval = setInterval(async () => {
      try {
        const page = await getPostsFeed({ limit: 1, days: FEED_DAYS, author });
        const newest = page.items[0]?.post_id;
        if (newest && (!topPostId || newest > topPostId)) setHasNewPosts(true);
      } catch {
        // A failed background check changes nothing on screen; the next tick retries.
      }
    }, NEW_POSTS_CHECK_MS);
    return () => clearInterval(interval);
  }, [author, topPostId, loading, error]);

  return (
    <div className="mt-6 sm:mt-10 w-full">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="gold-text text-xl sm:text-2xl font-medium uppercase">Живая лента</h1>
          <p className="mt-1.5 flex items-center gap-[7px] text-xs sm:text-sm text-white/50">
            <span className="h-[7px] w-[7px] shrink-0 rounded-full bg-stat-energy animate-pulse" />
            Все посты за последние {FEED_DAYS} дней
          </p>
        </div>
        <div className="flex flex-wrap gap-2" role="group" aria-label="Чьи посты показывать">
          {AUTHOR_FILTERS.map((f) => (
            <button
              key={f.value}
              type="button"
              onClick={() => setAuthor(f.value)}
              aria-pressed={author === f.value}
              className={`chip-outline rounded-full px-4 py-2 text-xs font-medium ${
                author === f.value ? 'chip-outline-active' : ''
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
      </div>
      <span className="mt-4 block h-px w-full bg-gradient-to-r from-gold/50 to-transparent" />

      {hasNewPosts && (
        <div className="mt-4 flex justify-center">
          <button
            type="button"
            onClick={() => {
              window.scrollTo({ top: 0, behavior: 'smooth' });
              loadFirstPage(author);
            }}
            className="btn-line text-xs px-4 py-1.5"
          >
            Есть новые посты — обновить
          </button>
        </div>
      )}

      <div className="mt-5">
        {loading ? (
          <div className="flex flex-col gap-3">
            {Array.from({ length: 8 }).map((_, i) => (
              <div key={i} className="bg-white/[0.03] border border-white/10 rounded-card h-[76px] animate-pulse" />
            ))}
          </div>
        ) : error ? (
          <div className="bg-black/50 rounded-card p-4 text-center">
            <p className="text-site-red text-sm mb-3">{error}</p>
            <button type="button" onClick={() => loadFirstPage(author)} className="btn-line text-xs px-4 py-1.5">
              Повторить
            </button>
          </div>
        ) : posts.length === 0 ? (
          <div className="bg-black/40 rounded-card p-6 text-center text-white/50 text-sm">
            {author === 'npc'
              ? 'За последние 7 дней жители ничего не написали.'
              : author === 'players'
                ? 'За последние 7 дней игроки ничего не написали.'
                : 'За последние 7 дней никто ничего не написал. Будь первым!'}
          </div>
        ) : (
          <>
            <div className="flex flex-col gap-3">
              {posts.map((post) => (
                <FeedPostRow key={post.post_id} post={post} />
              ))}
            </div>
            <div className="mt-6 flex flex-col items-center gap-2">
              {moreError && <p className="text-site-red text-sm text-center">{moreError}</p>}
              {hasMore ? (
                <button
                  type="button"
                  onClick={loadMore}
                  disabled={loadingMore}
                  className="btn-line text-xs px-6 py-2 disabled:opacity-50"
                >
                  {loadingMore ? 'Загрузка…' : moreError ? 'Повторить' : 'Показать ещё'}
                </button>
              ) : (
                <p className="text-white/40 text-xs text-center">Это все посты за последние {FEED_DAYS} дней.</p>
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
};

export default FeedPage;
