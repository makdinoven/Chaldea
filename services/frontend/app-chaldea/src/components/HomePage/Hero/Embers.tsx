import type { CSSProperties } from 'react';

interface Ember {
  left: string;
  bottom: string;
  size: number;
  duration: number;
  delay: number;
  dx: number;
  opacity: number;
}

/** FEAT-262: a handful of slow motes behind the hero — fixed, so the page never re-rolls them */
const EMBERS: readonly Ember[] = [
  { left: '6%', bottom: '4%', size: 3, duration: 16, delay: 0, dx: 18, opacity: 0.7 },
  { left: '14%', bottom: '22%', size: 2, duration: 19, delay: 5, dx: -10, opacity: 0.5 },
  { left: '27%', bottom: '8%', size: 4, duration: 21, delay: 9, dx: 24, opacity: 0.45 },
  { left: '38%', bottom: '0%', size: 2, duration: 15, delay: 2, dx: -16, opacity: 0.6 },
  { left: '49%', bottom: '14%', size: 3, duration: 23, delay: 12, dx: 14, opacity: 0.4 },
  { left: '61%', bottom: '3%', size: 2, duration: 17, delay: 7, dx: -22, opacity: 0.55 },
  { left: '72%', bottom: '18%', size: 3, duration: 20, delay: 3, dx: 12, opacity: 0.5 },
  { left: '83%', bottom: '6%', size: 2, duration: 18, delay: 10, dx: -8, opacity: 0.65 },
  { left: '91%', bottom: '26%', size: 4, duration: 24, delay: 6, dx: -18, opacity: 0.35 },
  { left: '96%', bottom: '2%', size: 2, duration: 16, delay: 14, dx: -12, opacity: 0.5 },
];

/** Pure CSS, pointer-events none, hidden entirely under prefers-reduced-motion */
const Embers = () => (
  <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden motion-reduce:hidden">
    {EMBERS.map((e, i) => (
      <span
        key={i}
        className="absolute animate-ember-drift rounded-full bg-gold-light opacity-0 shadow-[0_0_6px_2px_rgba(240,217,92,0.45)]"
        style={
          {
            left: e.left,
            bottom: e.bottom,
            width: e.size,
            height: e.size,
            animationDuration: `${e.duration}s`,
            animationDelay: `${e.delay}s`,
            '--dx': `${e.dx}px`,
            '--ember-o': e.opacity,
          } as CSSProperties
        }
      />
    ))}
  </div>
);

export default Embers;
