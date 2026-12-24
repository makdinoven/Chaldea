import { Link } from 'react-router-dom';
import Stats from './Stats/Stats';
import LatestRoleplayPosts from './LatestRoleplayPosts/LatestRoleplayPosts';
import SectionTitle from './SectionTitle';
import Greeting from './Greeting/Greeting';
import Hero from './Hero/Hero';
import Destinations from './Destinations/Destinations';

export default function HomePage() {
  return (
    <>
      {/* A. Greeting + today in Эйдонэя */}
      <Greeting />

      {/* B. «Твой путь»: the wanderer and their deeds */}
      <section className="mt-5 flex flex-col gap-[18px]">
        <SectionTitle label="Твой путь" />
        <Hero />
      </section>

      {/* C. Where to go next — a bento of single-destination tiles, then the «Скоро на сайте» strip */}
      <main className="mt-[52px] flex flex-col gap-[18px]">
        <SectionTitle label="Куда отправимся" />
        <Destinations />
      </main>

      {/* E. Live feed: full-width section with the "Онлайн" pulse indicator */}
      <section className="mt-[52px]">
        <SectionTitle label="Живая лента">
          <span className="flex items-center gap-[7px] text-[11px] tracking-[0.08em] text-white/50">
            <span className="h-[7px] w-[7px] rounded-full bg-stat-energy animate-pulse" />
            <span className="hidden min-[400px]:inline">Онлайн</span>
          </span>
          <Link to="/feed" className="site-link whitespace-nowrap text-[11px] tracking-[0.08em] text-white/70">
            Вся лента →
          </Link>
        </SectionTitle>
        <div className="mt-[18px]">
          <LatestRoleplayPosts />
        </div>
      </section>

      {/* E. Hall of Fame: full-width section wrapper; card internals owned by Stats */}
      <section className="mt-[56px]">
        <SectionTitle label="Зал славы" />
        <div className="mt-[18px]">
          <Stats />
        </div>
      </section>
    </>
  );
}
