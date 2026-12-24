/** FEAT-262: the thin runic ring around the wanderer's portrait. Two layers turn very slowly in opposite
 *  directions; the global prefers-reduced-motion rule (index.css) stops them. */

const VIEW = 200;
const C = VIEW / 2;
const TICK_COUNT = 60;
const MARK_EVERY = 5;
const RUNE_COUNT = 8;

const ticks = Array.from({ length: TICK_COUNT }, (_, i) => {
  const a = (i / TICK_COUNT) * Math.PI * 2;
  const long = i % MARK_EVERY === 0;
  const r1 = long ? 89 : 92;
  const r2 = 96;
  return {
    x1: C + Math.cos(a) * r1,
    y1: C + Math.sin(a) * r1,
    x2: C + Math.cos(a) * r2,
    y2: C + Math.sin(a) * r2,
    long,
  };
});

/** Small diamond «runes» on the inner ring */
const runes = Array.from({ length: RUNE_COUNT }, (_, i) => {
  const a = (i / RUNE_COUNT) * Math.PI * 2 + Math.PI / RUNE_COUNT;
  return { x: C + Math.cos(a) * 83, y: C + Math.sin(a) * 83, rot: (a * 180) / Math.PI };
});

const RunicRing = () => (
  <>
    <svg
      aria-hidden
      viewBox={`0 0 ${VIEW} ${VIEW}`}
      className="pointer-events-none absolute inset-0 h-full w-full animate-spin-runic"
    >
      <defs>
        <linearGradient id="home-ring-gold" x1="0" y1="0" x2="1" y2="1">
          <stop offset="0%" stopColor="#fff9b8" />
          <stop offset="55%" stopColor="#f0d95c" />
          <stop offset="100%" stopColor="#bcab4c" stopOpacity="0.4" />
        </linearGradient>
      </defs>
      <circle cx={C} cy={C} r={97.5} fill="none" stroke="url(#home-ring-gold)" strokeWidth={0.6} strokeOpacity={0.6} />
      {ticks.map((t, i) => (
        <line
          key={i}
          x1={t.x1}
          y1={t.y1}
          x2={t.x2}
          y2={t.y2}
          stroke="url(#home-ring-gold)"
          strokeWidth={t.long ? 1.1 : 0.5}
          strokeOpacity={t.long ? 0.85 : 0.45}
        />
      ))}
    </svg>
    <svg
      aria-hidden
      viewBox={`0 0 ${VIEW} ${VIEW}`}
      className="pointer-events-none absolute inset-0 h-full w-full animate-spin-runic-reverse"
    >
      <circle cx={C} cy={C} r={83} fill="none" stroke="#f0d95c" strokeWidth={0.4} strokeOpacity={0.35} strokeDasharray="1 5" />
      {runes.map((r, i) => (
        <rect
          key={i}
          x={r.x - 2}
          y={r.y - 2}
          width={4}
          height={4}
          fill="#05060a"
          stroke="#f0d95c"
          strokeWidth={0.6}
          strokeOpacity={0.8}
          transform={`rotate(${r.rot + 45} ${r.x} ${r.y})`}
        />
      ))}
    </svg>
  </>
);

export default RunicRing;
