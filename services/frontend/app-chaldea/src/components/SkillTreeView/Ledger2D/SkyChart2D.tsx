import { useEffect, useId, useMemo, useRef, useState } from 'react';
import type { CharacterPerk } from '../../../types/perks';
import { SKY_CATEGORIES, SKY_CATEGORY, buildSkyChart, sectorLongitude } from '../Books3D/perkSky';
import { NOTE_PX, drawPerkNote } from '../Books3D/perkNoteInk';
import { mulberry32 } from '../Books3D/bookTextures';

/*
  The perks as a flat star chart (FEAT-270): the celestial sphere from the
  table, laid out as an old planisphere in a brass rim. The same stars in the
  same constellations (perkSky lays both out), seen from above the pole — the
  higher a star stands on the sphere, the nearer the middle it sits here. The
  chart turns under a dragging finger; a star, touched, is read on the same
  ink note the sphere hangs beside it.
*/

const SIZE = 1000;
const C = SIZE / 2;
/** The sky disc, and the brass rim round it. */
const SKY_R = 400;
const RIM_R = 470;
/** Latitudes the chart spans: the pole at the middle, this far south at the rim. */
const SOUTH = -62;

/** Where a direction on the sphere falls on the chart, before the chart is turned. */
const project = (x: number, y: number, z: number) => {
  const lon = Math.atan2(x, z);
  const lat = (Math.asin(Math.max(-1, Math.min(1, y))) * 180) / Math.PI;
  const rho = (SKY_R * (90 - lat)) / (90 - SOUTH);
  // Longitude runs clockwise from the top.
  return { x: C + rho * Math.sin(lon), y: C - rho * Math.cos(lon) };
};

interface SkyChart2DProps {
  perks: CharacterPerk[];
  selected: CharacterPerk | null;
  onSelect: (perk: CharacterPerk | null) => void;
  /** Side by side on a wide screen; the note under the chart on a phone. */
  wide: boolean;
}

const SkyChart2D = ({ perks, selected, onSelect, wide }: SkyChart2DProps) => {
  const uid = useId().replace(/:/g, '');
  const chart = useMemo(() => buildSkyChart(perks), [perks]);
  const points = useMemo(() => chart.stars.map((s) => project(s.dir.x, s.dir.y, s.dir.z)), [chart]);
  // Faint stars of the background sky, the same on every visit.
  const dust = useMemo(() => {
    const rand = mulberry32(269);
    return Array.from({ length: 160 }, () => {
      const a = rand() * Math.PI * 2;
      const r = Math.sqrt(rand()) * (SKY_R - 6);
      return { x: C + r * Math.cos(a), y: C + r * Math.sin(a), s: 0.6 + rand() * 1.6, o: 0.15 + rand() * 0.4 };
    });
  }, []);

  // Turning: by dragging round the middle; a touch that hardly moves is a tap.
  const [turn, setTurn] = useState(0);
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ from: number; start: number; moved: boolean } | null>(null);
  const angleAt = (e: React.PointerEvent) => {
    const box = svg.current!.getBoundingClientRect();
    return (Math.atan2(e.clientY - (box.top + box.height / 2), e.clientX - (box.left + box.width / 2)) * 180) / Math.PI;
  };

  // The note: the tally, or the chosen star's page.
  const note = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    if (note.current) drawPerkNote(note.current, perks, selected, 'карту');
  }, [perks, selected]);

  return (
    <div className={`flex gap-5 ${wide ? 'flex-row items-start' : 'flex-col items-center'}`}>
      <svg
        ref={svg}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        className={`block h-auto touch-none select-none ${wide ? 'w-[58%]' : 'w-full max-w-[520px]'} ${drag.current?.moved ? 'cursor-grabbing' : 'cursor-grab'}`}
        role="group"
        aria-label="Звёздная карта перков"
        onPointerDown={(e) => {
          // Captured only once it turns into a drag: captured at once, a tap would never reach its star.
          drag.current = { from: angleAt(e), start: turn, moved: false };
        }}
        onPointerMove={(e) => {
          if (!drag.current) return;
          let delta = angleAt(e) - drag.current.from;
          if (delta > 180) delta -= 360;
          if (delta < -180) delta += 360;
          if (!drag.current.moved && Math.abs(delta) > 2) {
            drag.current.moved = true;
            (e.currentTarget as Element).setPointerCapture(e.pointerId);
          }
          if (drag.current.moved) setTurn(drag.current.start + delta);
        }}
        onPointerLeave={() => {
          if (drag.current && !drag.current.moved) drag.current = null;
        }}
        onPointerUp={() => {
          // Let the click that follows see whether this was a drag.
          setTimeout(() => {
            drag.current = null;
          }, 0);
        }}
      >
        <defs>
          <radialGradient id={`night-${uid}`} cx="50%" cy="50%" r="50%">
            <stop offset="0%" stopColor="#1d2550" />
            <stop offset="75%" stopColor="#10163a" />
            <stop offset="100%" stopColor="#090c22" />
          </radialGradient>
          <linearGradient id={`brass-${uid}`} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="#e9cf8a" />
            <stop offset="45%" stopColor="#b8913f" />
            <stop offset="100%" stopColor="#6e5420" />
          </linearGradient>
          <filter id={`glow-${uid}`} x="-100%" y="-100%" width="300%" height="300%">
            <feGaussianBlur stdDeviation="9" />
          </filter>
          <filter id={`nebula-${uid}`} x="-100%" y="-100%" width="300%" height="300%">
            <feGaussianBlur stdDeviation="14" />
          </filter>
          {/* The band of the rim the constellation names are engraved along */}
          <path id={`band-${uid}`} d={`M ${C} ${C + 438} A 438 438 0 1 1 ${C + 0.01} ${C + 438}`} />
        </defs>

        {/* Brass rim */}
        <circle cx={C} cy={C} r={RIM_R} fill={`url(#brass-${uid})`} />
        <circle cx={C} cy={C} r={RIM_R - 6} fill="none" stroke="#5a4418" strokeWidth={2} opacity={0.7} />
        <circle cx={C} cy={C} r={SKY_R + 8} fill="#3a2c10" />

        <g transform={`rotate(${turn} ${C} ${C})`}>
          {/* Degree ticks on the rim */}
          {Array.from({ length: 72 }, (_, i) => {
            const a = (i * 5 * Math.PI) / 180;
            const long = i % 6 === 0;
            const r0 = SKY_R + 10;
            const r1 = SKY_R + (long ? 26 : 18);
            return (
              <line
                key={i}
                x1={C + r0 * Math.sin(a)}
                y1={C - r0 * Math.cos(a)}
                x2={C + r1 * Math.sin(a)}
                y2={C - r1 * Math.cos(a)}
                stroke="#4a3812"
                strokeWidth={long ? 2.5 : 1.2}
              />
            );
          })}
          {/* Constellation names, engraved in the rim over their sectors */}
          {SKY_CATEGORIES.map((key) => {
            const lon = sectorLongitude(key);
            // The band starts at the bottom and runs clockwise, so no name sits across its two ends.
            const offset = `${((((lon - 180) % 360) + 360) % 360 / 360) * 100}%`;
            return (
              <text key={key} fontFamily="Georgia, serif" fontSize={26} fontWeight="bold" letterSpacing={3} fill="#3b2a0c">
                <textPath href={`#band-${uid}`} startOffset={offset} textAnchor="middle">
                  {SKY_CATEGORY[key].name.toUpperCase()}
                </textPath>
              </text>
            );
          })}

          {/* The night sky */}
          <circle cx={C} cy={C} r={SKY_R} fill={`url(#night-${uid})`} />
          {dust.map((d, i) => (
            <circle key={i} cx={d.x} cy={d.y} r={d.s} fill="#dfe6ff" opacity={d.o} />
          ))}
          {/* Rings of latitude and the five sectors' bounds */}
          {[0.35, 0.65].map((f) => (
            <circle key={f} cx={C} cy={C} r={SKY_R * f} fill="none" stroke="#8fa0e0" strokeOpacity={0.14} strokeWidth={1.5} />
          ))}
          {SKY_CATEGORIES.map((key) => {
            const a = ((sectorLongitude(key) + 36) * Math.PI) / 180;
            return (
              <line
                key={key}
                x1={C}
                y1={C}
                x2={C + SKY_R * Math.sin(a)}
                y2={C - SKY_R * Math.cos(a)}
                stroke="#8fa0e0"
                strokeOpacity={0.12}
                strokeWidth={1.5}
                strokeDasharray="4 8"
              />
            );
          })}

          {/* Constellation figures: faint, and in gold where both stars are open */}
          {chart.edges.map((e, i) => (
            <line
              key={i}
              x1={points[e.a].x}
              y1={points[e.a].y}
              x2={points[e.b].x}
              y2={points[e.b].y}
              stroke={e.lit ? '#e9c867' : '#9aa6d8'}
              strokeOpacity={e.lit ? 0.85 : 0.22}
              strokeWidth={e.lit ? 2.5 : 1.5}
            />
          ))}

          {/* Stars */}
          {chart.stars.map((star, i) => {
            const { x, y } = points[i];
            const perk = star.perk;
            const open = perk.is_unlocked;
            const hiddenLegend = !open && perk.rarity === 'legendary';
            const isSelected = selected?.id === perk.id;
            return (
              <g
                key={perk.id}
                role="button"
                tabIndex={0}
                aria-label={hiddenLegend ? 'Скрытая легендарная звезда' : `${perk.name}${open ? ', зажжена' : ''}`}
                className="cursor-pointer outline-none"
                onClick={() => {
                  if (drag.current?.moved) return;
                  onSelect(isSelected ? null : perk);
                }}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelect(isSelected ? null : perk);
                  }
                }}
              >
                {open && <circle cx={x} cy={y} r={20} fill={star.colour} opacity={0.55} filter={`url(#glow-${uid})`} />}
                {hiddenLegend && <circle cx={x} cy={y} r={26} fill="#8a5cd0" opacity={0.5} filter={`url(#nebula-${uid})`} />}
                {!open && perk.rarity === 'rare' && (
                  <circle cx={x} cy={y} r={14} fill="#a888e8" opacity={0.35} filter={`url(#glow-${uid})`} />
                )}
                {!hiddenLegend && (
                  <circle cx={x} cy={y} r={open ? 7 : 4} fill={open ? '#ffe9a8' : '#8d93b0'} />
                )}
                {isSelected && (
                  <circle cx={x} cy={y} r={17} fill="none" stroke="#f3dc8e" strokeWidth={2.5}>
                    <animate attributeName="r" values="15;20;15" dur="1.8s" repeatCount="indefinite" />
                  </circle>
                )}
                <circle cx={x} cy={y} r={22} fill="transparent" />
              </g>
            );
          })}
        </g>

        {/* The pole, fixed in the middle */}
        <circle cx={C} cy={C} r={9} fill={`url(#brass-${uid})`} stroke="#4a3812" strokeWidth={2} />
      </svg>

      <canvas
        ref={note}
        width={NOTE_PX.w}
        height={NOTE_PX.h}
        role="img"
        aria-label={selected ? `Записка: ${selected.name}` : 'Записка: зажжённые звёзды'}
        className={`block h-auto drop-shadow-[0_10px_18px_rgba(0,0,0,0.45)] ${wide ? 'w-[38%] mt-6' : 'w-full max-w-[420px]'}`}
      />
    </div>
  );
};

export default SkyChart2D;
