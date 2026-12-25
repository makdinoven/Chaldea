import { Link } from 'react-router-dom';
import { motion } from 'motion/react';
import { ArrowLeft, Crown, Rocket, ShoppingBag, Sparkles } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import RunicRing from '../HomePage/Hero/RunicRing';
import Embers from '../HomePage/Hero/Embers';

interface ShopTeaser {
  key: string;
  title: string;
  icon: LucideIcon;
}

/** What the shop will hold — named only, no prices or dates promised */
const TEASERS: readonly ShopTeaser[] = [
  { key: 'cosmetics', title: 'Облик аккаунта', icon: Sparkles },
  { key: 'subscriptions', title: 'Подписки', icon: Crown },
  { key: 'boosts', title: 'Ускорения', icon: Rocket },
];

/** FEAT-262: the premium shop placeholder at /shop until the real shop opens */
const ShopPage = () => (
  <motion.section
    initial={{ opacity: 0, y: 10 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ duration: 0.4, ease: 'easeOut' }}
    className="flex justify-center px-0 py-8 sm:py-14"
  >
    <div className="relative w-full max-w-[640px] overflow-hidden rounded-card border border-white/[0.08] bg-black/45 px-5 py-10 text-center shadow-card backdrop-blur-sm sm:px-10 sm:py-14">
      <Embers />

      <div className="relative mx-auto h-[132px] w-[132px] sm:h-[160px] sm:w-[160px]">
        <RunicRing />
        <span className="absolute inset-[22%] flex items-center justify-center rounded-full bg-black/55 ring-1 ring-gold/40 shadow-[0_0_28px_rgb(var(--gold)/0.22)]">
          <ShoppingBag size={40} strokeWidth={1.2} className="text-gold" />
        </span>
      </div>

      <span className="relative mt-6 inline-block rounded-full border border-gold/30 px-3 py-1 text-[11px] font-medium uppercase tracking-[0.2em] text-gold/80">
        Скоро
      </span>

      <h1 className="gold-text relative mt-4 text-lg font-medium uppercase tracking-[0.04em] min-[400px]:text-2xl sm:text-4xl">
        Премиум-магазин
      </h1>

      <p className="relative mx-auto mt-4 max-w-[460px] font-serif text-base italic leading-relaxed text-white/80 sm:text-lg">
        Лавка ещё готовится к открытию. Здесь появятся облик для аккаунта, подписки, ускорения и другие приятные
        удобства для твоих странствий.
      </p>

      <ul className="relative mt-7 flex flex-wrap justify-center gap-2">
        {TEASERS.map(({ key, title, icon: Icon }) => (
          <li
            key={key}
            className="flex items-center gap-1.5 rounded-full border border-white/10 bg-black/40 px-3 py-1.5 text-xs text-white/70"
          >
            <Icon size={13} strokeWidth={1.5} className="text-gold/70" />
            {title}
          </li>
        ))}
      </ul>

      <Link to="/home" className="site-link relative mt-9 inline-flex items-center gap-1.5 text-sm">
        <ArrowLeft size={14} strokeWidth={1.5} />
        На главную
      </Link>
    </div>
  </motion.section>
);

export default ShopPage;
