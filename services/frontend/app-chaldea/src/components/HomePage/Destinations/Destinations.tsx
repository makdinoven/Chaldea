import {
  Archive,
  BookOpen,
  Crown,
  Gavel,
  Globe,
  MessageCircleQuestion,
  PawPrint,
  ShoppingBag,
  Sparkles,
  Users,
  UserSearch,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import HomeTile, { type HomeTileData } from './HomeTile';

import worldImg from '../../../assets/homepage_tile_world.png';
import guideImg from '../../../assets/homepage_tile_guide.png';
import bestiaryImg from '../../../assets/homepage_tile_bestiary.png';
import playersImg from '../../../assets/homepage_tile_players.png';
import charactersImg from '../../../assets/homepage_tile_characters.png';
import skillsImg from '../../../assets/homepage_tile_skills.png';
import auctionImg from '../../../assets/homepage_tile_auction.png';
import archiveImg from '../../../assets/homepage_tile_archive.png';
import shopImg from '../../../assets/homepage_tile_shop.png';
import administrationImg from '../../../assets/homepage_tile_administration.png';
import consultantImg from '../../../assets/homepage_tile_consultant.png';

/**
 * FEAT-262: the bento «Куда отправимся». Every tile is one destination. `place` is its cell in the grid:
 * lg — 4 columns: the world 2×2 on the left, four medium tiles 2×2 on the right, then a wide «Архив» and two
 * small tiles, then «Магазин», a wide «Администрация» and «Консультант» (FEAT-267); 420px–lg — 2 columns (the
 * world, «Архив» and «Консультант» full width); below — one column.
 * Tiles without `img` are drawn as dark cards with a large faint icon.
 */
const TILES: readonly (HomeTileData & { place: string })[] = [
  {
    key: 'world',
    title: 'Игровой мир',
    subtitle: 'Карта и события мира',
    to: '/world',
    icon: Globe,
    size: 'big',
    img: worldImg,
    place: 'h-[190px] min-[420px]:col-span-2 lg:row-span-2 lg:h-auto',
  },
  { key: 'characters', title: 'Персонажи', subtitle: 'Герои и странники граней', to: '/characters', icon: Users, size: 'medium', img: charactersImg, place: 'h-[130px] lg:h-auto' },
  { key: 'skills', title: 'Навыки', subtitle: 'Древа умений и таланты', to: '/skill-tree', icon: Sparkles, size: 'medium', img: skillsImg, place: 'h-[130px] lg:h-auto' },
  { key: 'auction', title: 'Аукцион', subtitle: 'Редкие лоты и торги', to: '/auction', icon: Gavel, size: 'medium', img: auctionImg, place: 'h-[130px] lg:h-auto' },
  {
    key: 'guide',
    title: 'Руководство',
    subtitle: 'Технобук и правила',
    to: '/guide',
    icon: BookOpen,
    size: 'medium',
    img: guideImg,
    place: 'h-[130px] lg:h-auto',
  },
  {
    key: 'archive',
    title: 'Архив',
    subtitle: 'Летописи и знания мира',
    to: '/archive',
    icon: Archive,
    size: 'medium',
    img: archiveImg,
    place: 'h-[120px] min-[420px]:col-span-2 lg:h-auto',
  },
  {
    key: 'bestiary',
    title: 'Бестиарий',
    subtitle: 'Твари и чудовища',
    to: '/bestiary',
    icon: PawPrint,
    size: 'small',
    img: bestiaryImg,
    place: 'h-[110px] lg:h-auto',
  },
  {
    key: 'players',
    title: 'Поиск игрока',
    subtitle: 'Найди соигроков',
    to: '/players',
    icon: UserSearch,
    size: 'small',
    img: playersImg,
    place: 'h-[110px] lg:h-auto',
  },
  // the closing row: small «Магазин», wide «Администрация», small «Консультант» (mirrors the «Архив» row above)
  { key: 'shop', title: 'Магазин', subtitle: 'Премиум-лавка', to: '/shop', icon: ShoppingBag, size: 'small', img: shopImg, place: 'h-[110px] lg:h-auto' },
  {
    key: 'administration',
    title: 'Администрация',
    subtitle: 'Наблюдающие за Падением Богов',
    to: '/administration',
    img: administrationImg,
    icon: Crown,
    size: 'small',
    place: 'h-[110px] lg:col-span-2 lg:h-auto',
  },
  {
    // FEAT-267
    key: 'consultant',
    title: 'Консультант',
    subtitle: 'Спроси о мире и правилах',
    to: '/consultant',
    icon: MessageCircleQuestion,
    img: consultantImg,
    size: 'small',
    place: 'h-[110px] min-[420px]:col-span-2 lg:col-span-1 lg:h-auto',
  },
];

interface SoonDestination {
  key: string;
  title: string;
  icon: LucideIcon;
}

/** Not-yet-available destinations. When one opens: move it into TILES with its route, size and place. */
const SOON: readonly SoonDestination[] = [];

const SOON_TITLE = 'Скоро на сайте';

const Destinations = () => (
  <div className="flex flex-col gap-5">
    <div className="grid grid-cols-1 gap-[18px] min-[420px]:grid-cols-2 lg:grid-cols-4 lg:grid-rows-[150px_150px_120px_110px]">
      {TILES.map(({ place, ...tile }) => (
        <div key={tile.key} className={place}>
          <HomeTile tile={tile} />
        </div>
      ))}
    </div>

    {/* «Скоро на сайте»: muted, non-navigating chips; hidden while nothing is coming */}
    {SOON.length > 0 && (
      <div className="flex flex-col gap-2.5 sm:flex-row sm:items-center sm:gap-4">
        <span className="shrink-0 text-[11px] font-medium uppercase tracking-[0.18em] text-gold/70">{SOON_TITLE}</span>
        <ul className="flex flex-wrap gap-2">
          {SOON.map(({ key, title, icon: Icon }) => (
            <li
              key={key}
              title={SOON_TITLE}
              aria-disabled="true"
              className="flex cursor-default items-center gap-1.5 rounded-full border border-white/10 bg-black/40 px-3 py-1.5 text-xs text-white/60"
            >
              <Icon size={13} strokeWidth={1.5} className="text-gold/55" />
              {title}
            </li>
          ))}
        </ul>
      </div>
    )}
  </div>
);

export default Destinations;
