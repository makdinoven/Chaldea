// FEAT-266 — one post of the full «Живая лента» as a compact row that expands to the whole text.
// Mirrors the profile «История постов» card (ProfilePage/PostHistoryTab): ProfileCard surface, gold location
// link, grey date, blue «Показать …» toggle, sanitized HTML when expanded.
import { useState } from 'react';
import { Link } from 'react-router-dom';
import type { LatestRoleplayPost } from '../../../api/api';
// Post bodies are player-written HTML — never render them raw.
import sanitizePostHtml from '../../../utils/sanitizePostHtml';
import { formatRelativeTime } from '../../../utils/serverDate';
import ProfileCard from '../../ProfilePage/shared/ProfileCard';
import {
  getRarityColorClass,
  toPlainPreview,
} from '../../HomePage/LatestRoleplayPosts/RoleplayPostCard';

interface FeedPostRowProps {
  post: LatestRoleplayPost;
}

const FeedPostRow = ({ post }: FeedPostRowProps) => {
  const [expanded, setExpanded] = useState(false);
  const preview = toPlainPreview(post.content);

  return (
    <ProfileCard className="p-3 sm:p-3.5">
      <div className="flex items-center gap-2.5 sm:gap-3 min-w-0">
        <div className="gold-outline relative w-8 h-8 sm:w-9 sm:h-9 shrink-0 rounded-full overflow-hidden bg-black/40">
          {post.character_photo ? (
            <img src={post.character_photo} alt={post.character_name ?? ''} className="w-full h-full object-cover" />
          ) : (
            <div className="w-full h-full flex items-center justify-center text-white/20 text-xs">?</div>
          )}
        </div>

        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-x-2 gap-y-0.5 flex-wrap min-w-0">
            <span className="text-white text-xs sm:text-sm font-medium truncate max-w-[45%] sm:max-w-none">
              {post.character_name}
            </span>
            <Link
              to={`/location/${post.location_id}`}
              className="gold-text text-xs sm:text-sm font-medium hover:underline transition-colors duration-200 ease-site truncate max-w-full"
            >
              {post.location_name}
            </Link>
            <span className="ml-auto text-white/40 text-[10px] sm:text-xs shrink-0">
              {formatRelativeTime(post.created_at)}
            </span>
          </div>

          {!expanded && (
            <p className="mt-0.5 text-white/70 text-xs sm:text-sm truncate">
              {preview || <span className="italic text-white/40">(без текста)</span>}
            </p>
          )}
        </div>
      </div>

      {expanded && (
        <div className="mt-2.5 text-white/85 text-sm leading-relaxed break-words overflow-hidden">
          <div dangerouslySetInnerHTML={{ __html: sanitizePostHtml(post.content) }} />
        </div>
      )}

      <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] sm:text-xs text-white/50">
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          className="text-site-blue text-xs sm:text-sm hover:underline transition-colors duration-200 ease-site"
        >
          {expanded ? 'Свернуть' : 'Показать весь пост'}
        </button>
        {expanded && post.character_title && (
          <span className={getRarityColorClass(post.character_title_rarity)}>{post.character_title}</span>
        )}
        {expanded && <span className="gold-text font-medium">LVL {post.character_level ?? '?'}</span>}
        {expanded && (
          <span className="flex items-center gap-1">
            <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="currentColor">
              <path d="M4.318 6.318a4.5 4.5 0 000 6.364L12 20.364l7.682-7.682a4.5 4.5 0 00-6.364-6.364L12 7.636l-1.318-1.318a4.5 4.5 0 00-6.364 0z" />
            </svg>
            {post.likes_count}
          </span>
        )}
        {/* FEAT-246: an NPC's AI-written reply is marked everywhere it is shown. */}
        {post.ai_reply && <span className="ml-auto italic">Сгенерировано ИИ</span>}
      </div>
    </ProfileCard>
  );
};

export default FeedPostRow;
