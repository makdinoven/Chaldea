import { Link } from 'react-router-dom';
import type { LucideIcon } from 'lucide-react';

export type TileSize = 'big' | 'medium' | 'small';

export interface HomeTileData {
  key: string;
  title: string;
  to: string;
  icon: LucideIcon;
  size: TileSize;
  /** optional art; without it the tile is a dark translucent card with a large faint icon */
  img?: string;
  subtitle?: string;
}

const TITLE_CLASSES: Record<TileSize, string> = {
  big: 'text-xl min-[420px]:text-2xl sm:text-3xl lg:text-4xl',
  medium: 'text-lg sm:text-xl',
  small: 'text-base sm:text-lg',
};

const ICON_SIZE: Record<TileSize, number> = { big: 22, medium: 18, small: 16 };

/** FEAT-262: one «Куда отправимся» destination — a single link: art (or a faint icon), an icon and a title */
const HomeTile = ({ tile }: { tile: HomeTileData }) => {
  const { title, to, icon: Icon, size, img, subtitle } = tile;
  return (
    <Link
      to={to}
      className="group relative flex h-full w-full overflow-hidden rounded-card border border-white/[0.06] bg-site-bg shadow-card transition-[border-color,box-shadow] duration-300 ease-site hover:border-gold/40 hover:shadow-[0_0_18px_rgba(240,217,92,0.18)] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-gold/60"
    >
      {img ? (
        <span
          aria-hidden
          className="absolute inset-0 bg-cover bg-center transition-transform duration-700 ease-site group-hover:scale-[1.05]"
          style={{ backgroundImage: `url(${img})` }}
        />
      ) : (
        <span aria-hidden className="absolute -right-4 -top-4 text-gold/[0.12] transition-colors duration-300 ease-site group-hover:text-gold/[0.2]">
          <Icon size={size === 'big' ? 200 : 120} strokeWidth={0.8} />
        </span>
      )}
      {/* legibility: the art fades to the site's dark at the bottom-left, where the title sits */}
      <span aria-hidden className="absolute inset-0 bg-gradient-to-t from-black/90 via-black/40 to-transparent" />
      {/* a soft dark pool behind the title corner — busy art (characters, skills) stays readable */}
      <span aria-hidden className="absolute inset-0 bg-[radial-gradient(ellipse_at_0%_100%,rgba(0,0,0,0.6),transparent_60%)]" />

      <span className="relative z-10 mt-auto flex w-full items-end gap-3 p-4 sm:p-5">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-black/45 ring-1 ring-gold/40 transition-shadow duration-300 ease-site group-hover:ring-gold/80">
          <Icon size={ICON_SIZE[size]} strokeWidth={1.5} className="text-gold" />
        </span>
        <span className="flex min-w-0 flex-col">
          <span className={`gold-text truncate font-medium uppercase leading-tight tracking-[0.04em] ${TITLE_CLASSES[size]}`}>
            {title}
          </span>
          {subtitle && <span className="mt-0.5 truncate font-serif text-sm italic text-white/80 [text-shadow:0_1px_4px_rgba(0,0,0,0.9)] sm:text-base">{subtitle}</span>}
        </span>
      </span>
    </Link>
  );
};

export default HomeTile;
