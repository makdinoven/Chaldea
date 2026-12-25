import { Suspense, lazy, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { Castle, Feather, Map as MapIcon, ScrollText } from 'lucide-react';
import { useAppSelector } from '../../../redux/store';
import Embers from './Embers';
import WandererPortrait from './WandererPortrait';
import JourneyDeeds from './JourneyDeeds';
import useStandingPlace from './useStandingPlace';
import DailyGiftHints from './DailyGiftHints';
import WinterGift from './WinterGift';

// The maps (and their region requests) load only when «Карта края» / «Карта города» is chosen
const RegionMapPanel = lazy(() => import('./RegionMapPanel'));

type HeroTab = 'deeds' | 'map' | 'city';
const HERO_TAB_STORAGE_KEY = 'home.hero.tab';

const readStoredTab = (): HeroTab => {
  try {
    const stored = localStorage.getItem(HERO_TAB_STORAGE_KEY);
    return stored === 'map' || stored === 'city' ? stored : 'deeds';
  } catch {
    return 'deeds';
  }
};

const TABS: { key: HeroTab; label: string; short: string; icon: typeof ScrollText }[] = [
  { key: 'deeds', label: 'Дела в пути', short: 'Дела', icon: ScrollText },
  { key: 'map', label: 'Карта края', short: 'Край', icon: MapIcon },
  // offered only while the character is inside a city that has its own map
  { key: 'city', label: 'Карта города', short: 'Город', icon: Castle },
];

const HERO_SHELL =
  'relative overflow-hidden rounded-card border border-gold/20 bg-site-bg shadow-card';

/** A faint warm glow from below, so the card reads as lit by a fire rather than flat */
const Glow = () => (
  <span
    aria-hidden
    className="pointer-events-none absolute inset-x-0 bottom-0 h-2/3 bg-[radial-gradient(ellipse_at_30%_100%,rgb(var(--gold)/0.10),transparent_65%)]"
  />
);

/** No character yet: the hero turns into an invitation */
const NoCharacterCard = () => (
  <section className={`${HERO_SHELL} px-5 py-10 text-center sm:px-10 sm:py-14`}>
    <Glow />
    <Embers />
    <div className="relative z-10 mx-auto flex max-w-[520px] flex-col items-center gap-4">
      <span className="flex h-14 w-14 items-center justify-center rounded-full border border-gold/40 bg-black/40">
        <Feather size={24} className="text-gold" strokeWidth={1.4} />
      </span>
      <h2 className="gold-text text-2xl font-medium uppercase tracking-[0.06em] sm:text-3xl">Твоя история ещё не началась</h2>
      <p className="font-serif text-lg italic text-white/70">
        Мир ждёт нового странника. Придумай героя — и сделай первый шаг.
      </p>
      <Link to="/createCharacter" className="btn-blue mt-2 !px-8 !py-2.5 !text-base">
        Создать персонажа
      </Link>
      <Link to="/selectCharacter?return=/home" className="text-xs text-white/50 transition-colors duration-200 ease-site hover:text-site-blue">
        или выбрать из своих персонажей
      </Link>
    </div>
  </section>
);

/** Typical region map proportions (width / height) — the tab box reserves this much height on md+. */
const MAP_ASPECT = 1.5;
/** Room above the map inside the tab: tab switcher + region name row. */
const MAP_HEADER_SPACE = 44;
const MD_QUERY = '(min-width: 768px)';

/** md+: min height of the tab box = height of a region map stretched to the box width (+ its header). */
const useTabBoxMinHeight = () => {
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const [minHeight, setMinHeight] = useState<number | null>(null);
  useEffect(() => {
    if (!box) return;
    const measure = () =>
      setMinHeight(window.matchMedia(MD_QUERY).matches ? Math.round(box.clientWidth / MAP_ASPECT + MAP_HEADER_SPACE) : null);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(box);
    return () => ro.disconnect();
  }, [box]);
  return { setBox, minHeight };
};

/** FEAT-262 (B): «Твой путь» — the wanderer on the left; on the right their deeds or the map of their region */
const Hero = () => {
  const hasCharacter = useAppSelector((state) => Boolean(state.user.character));
  const [tab, setTab] = useState<HeroTab>(readStoredTab);
  const { setBox: setTabBox, minHeight: tabBoxMinHeight } = useTabBoxMinHeight();
  const standing = useStandingPlace();
  const inCity = Boolean(standing.place?.cityDistrictId);
  // a stored «Карта города» falls back to the deeds once the character has left the city
  // (while the place is still being resolved the city panel shows its loading state)
  const shownTab: HeroTab = tab === 'city' && !standing.loading && !inCity ? 'deeds' : tab;
  const tabs = TABS.filter((t) => t.key !== 'city' || inCity || shownTab === 'city');

  const chooseTab = (next: HeroTab) => {
    setTab(next);
    try {
      localStorage.setItem(HERO_TAB_STORAGE_KEY, next);
    } catch {
      /* private mode: the choice just isn't remembered */
    }
  };

  if (!hasCharacter) return <NoCharacterCard />;

  return (
    <section className={`${HERO_SHELL} px-4 py-6 sm:px-7 sm:py-7`}>
      <Glow />
      <Embers />
      <div className="relative z-10 grid grid-cols-1 gap-8 md:grid-cols-[40%_1fr] md:gap-0">
        <div className="flex flex-col gap-4 md:justify-center md:pr-8">
          <WandererPortrait />
          <WinterGift />
          <DailyGiftHints />
        </div>
        {/* md+: the tab box is as tall as a full-width region map would be (see useTabBoxMinHeight), so the map fills
            the column edge to edge, the quest list gets the same room and switching tabs does not make the hero
            jump; the portrait is centred against it. */}
        <div className="relative flex min-w-0 flex-col gap-3 md:pl-8">
          <span aria-hidden className="absolute -top-4 left-[10%] right-[10%] h-px bg-gradient-to-r from-transparent via-gold/30 to-transparent md:hidden" />
          <span aria-hidden className="absolute bottom-[4%] left-0 top-[4%] hidden w-px bg-gradient-to-b from-transparent via-gold/30 to-transparent md:block" />

          <div role="tablist" aria-label="Твой путь" className="flex w-fit max-w-full gap-1 overflow-x-auto rounded-full border border-gold/15 bg-black/30 p-1">
            {tabs.map(({ key, label, short, icon: Icon }) => (
              <button
                key={key}
                type="button"
                role="tab"
                aria-selected={shownTab === key}
                onClick={() => chooseTab(key)}
                className={`chip-outline flex items-center gap-1.5 whitespace-nowrap shrink-0 rounded-full px-2.5 py-1.5 text-[10px] font-medium uppercase tracking-[0.08em] min-[400px]:text-[11px] sm:px-4 sm:tracking-[0.1em] ${
                  shownTab === key ? 'chip-outline-active' : '!border-transparent !bg-transparent'
                }`}
              >
                <Icon size={13} strokeWidth={1.7} className="hidden min-[400px]:block" />
                {/* three tabs fit a 360px phone only with short names */}
                <span className="min-[400px]:hidden">{short}</span>
                <span className="hidden min-[400px]:inline">{label}</span>
              </button>
            ))}
          </div>

          <div ref={setTabBox} className="relative min-h-0 md:flex md:flex-1 md:flex-col" style={tabBoxMinHeight ? { minHeight: tabBoxMinHeight } : undefined}>
            <div className="flex flex-col md:flex-1">
              {shownTab === 'deeds' ? (
                <JourneyDeeds />
              ) : (
                <Suspense fallback={<div className="aspect-[16/10] w-full animate-pulse rounded-card bg-white/[0.05]" />}>
                  <RegionMapPanel key={shownTab} mode={shownTab === 'city' ? 'city' : 'region'} standing={standing} />
                </Suspense>
              )}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};

export default Hero;
