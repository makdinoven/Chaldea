import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  getLatestRoleplayPosts,
  type LatestRoleplayPost,
} from '../../../api/api';
import RoleplayPostCard from './RoleplayPostCard';

/** How many recent posts to surface, and how often to silently refresh. */
const POSTS_LIMIT = 6;
const REFRESH_INTERVAL_MS = 30_000;

const LatestRoleplayPosts = () => {
  const navigate = useNavigate();
  const [posts, setPosts] = useState<LatestRoleplayPost[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const isMounted = useRef(true);

  useEffect(() => {
    isMounted.current = true;
    return () => {
      isMounted.current = false;
    };
  }, []);

  const load = useCallback(async (initial: boolean) => {
    if (initial) setLoading(true);
    try {
      const data = await getLatestRoleplayPosts(POSTS_LIMIT);
      if (!isMounted.current) return;
      setPosts(data);
      setError(null);
    } catch {
      if (!isMounted.current) return;
      // Only surface the error if we have nothing to show; a failed silent
      // refresh shouldn't wipe the posts already on screen.
      setError('Не удалось загрузить последние посты');
    } finally {
      if (isMounted.current && initial) setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(true);
    const interval = setInterval(() => load(false), REFRESH_INTERVAL_MS);
    return () => clearInterval(interval);
  }, [load]);

  const handleOpen = (locationId: number) => {
    navigate(`/location/${locationId}`);
  };

  return (
    <div className="w-full">
      {loading ? (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {Array.from({ length: 4 }).map((_, i) => (
            <div
              key={i}
              className="bg-black/40 rounded-card h-[150px] animate-pulse"
            />
          ))}
        </div>
      ) : error && posts.length === 0 ? (
        <div className="bg-black/50 rounded-card p-4 text-center">
          <p className="text-site-red text-sm mb-3">{error}</p>
          <button
            type="button"
            onClick={() => load(true)}
            className="btn-line text-xs px-4 py-1.5"
          >
            Повторить
          </button>
        </div>
      ) : posts.length === 0 ? (
        <div className="bg-black/40 rounded-card p-6 text-center text-white/50 text-sm">
          Пока никто ничего не написал. Будь первым!
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {posts.map((post) => (
            <RoleplayPostCard
              key={post.post_id}
              post={post}
              onOpen={handleOpen}
            />
          ))}
        </div>
      )}
    </div>
  );
};

export default LatestRoleplayPosts;
