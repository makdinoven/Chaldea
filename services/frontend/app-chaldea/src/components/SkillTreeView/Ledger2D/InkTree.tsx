import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { STOCKS, BINDINGS, DEFAULT_BINDING } from '../Books3D/bookTextures';
import { CLASS_INK, RUNES, pathInk } from '../Books3D/spreadTextures';
import type { SpreadEdge, SpreadEdgeKind, SpreadModel, SpreadNode } from '../Books3D/spreadLayout';
import type { NodeVisualState } from '../types';

/*
  A class tree inked on a page, flat (FEAT-270). The same tree the 3D books
  draw — the same medallions, runes, branches and states, in the class's own
  colours (see spreadTextures) — but as SVG, so it stays sharp at any size and
  every node is a real button. It reads top-down, from the root at the head
  of the page to the subclass picks at its foot, which is how a phone scrolls.

  `wide` is a book page with the whole tree on it; narrow, a tall strip a
  phone scrolls through, with the medallions set wider apart for a finger.
*/

const PENCIL = 'rgba(70,70,70,0.55)';
const SERIF = 'Georgia, "Times New Roman", serif';

interface Metrics {
  width: number;
  top: number;
  /** Bottom of the last row: fixed on a book page, grows on a strip. */
  bottom: number | null;
  rowGap: number;
  r: number;
  large: number;
  maxStep: number;
  margin: number;
  title: number;
  label: number;
}

const WIDE: Metrics = { width: 1024, top: 270, bottom: 1175, rowGap: 0, r: 38, large: 47, maxStep: 118, margin: 150, title: 46, label: 22 };
const NARROW: Metrics = { width: 600, top: 200, bottom: null, rowGap: 150, r: 27, large: 33, maxStep: 84, margin: 44, title: 36, label: 16 };
/** A book page's proportions, as the 3D pages have. */
export const PAGE_RATIO = 1365 / 1024;

interface Placed {
  node: SpreadNode;
  x: number;
  y: number;
  r: number;
}

const layout = (model: SpreadModel, m: Metrics) => {
  const rings = [...new Set(model.nodes.map((n) => n.node.level_ring ?? 1))].sort((a, b) => a - b);
  const gap =
    m.bottom !== null ? (rings.length > 1 ? (m.bottom - m.top) / (rings.length - 1) : 0) : m.rowGap;
  const placed: Placed[] = [];
  rings.forEach((ring, i) => {
    // The book's own order along each level, left to right.
    const row = model.nodes.filter((n) => (n.node.level_ring ?? 1) === ring).sort((a, b) => a.u - b.u);
    const step = row.length > 1 ? Math.min(m.maxStep, (m.width - 2 * m.margin) / (row.length - 1)) : 0;
    row.forEach((node, k) => {
      placed.push({
        node,
        x: m.width / 2 + (k - (row.length - 1) / 2) * step,
        y: m.top + i * gap,
        r: node.large ? m.large : m.r,
      });
    });
  });
  const height = m.bottom !== null ? Math.round(m.width * PAGE_RATIO) : m.top + (rings.length - 1) * gap + 130;
  return { placed, levels: rings.map((level, i) => ({ level, y: m.top + i * gap })), height };
};

/** How far short of a medallion's centre a branch stops: its rim, and the outer ring an open node carries. */
const reach = (p: Placed) => p.r + (p.node.state === 'available' ? 10 : 3);

/** A branch from the foot of the upper medallion to the head of the lower. */
const branchPath = (upper: Placed, lower: Placed) => {
  const y0 = upper.y + reach(upper);
  const y1 = lower.y - reach(lower);
  const lift = (y1 - y0) * 0.55;
  return `M ${upper.x} ${y0} C ${upper.x} ${y0 + lift}, ${lower.x} ${y1 - lift}, ${lower.x} ${y1}`;
};

const STATE_WORDS: Record<NodeVisualState, string> = {
  chosen: 'выбран',
  available: 'можно выбрать',
  locked: 'ещё закрыт',
  blocked: 'путь закрыт выбором',
  unreachable: 'путь закрыт выбором',
};

const edgeKey = (e: SpreadEdge) => `${e.from.id}-${e.to.id}`;

interface InkTreeProps {
  model: SpreadModel;
  title: string;
  /** A line under the title: whose tree it is. */
  subtitle: string | null;
  wide: boolean;
  selectedId: number | null;
  onSelect: (nodeId: number) => void;
}

const InkTree = ({ model, title, subtitle, wide, selectedId, onSelect }: InkTreeProps) => {
  const uid = useId().replace(/:/g, '');
  const m = wide ? WIDE : NARROW;
  const binding = BINDINGS[model.classId] ?? DEFAULT_BINDING;
  const stock = STOCKS[binding.sigil];
  const classInk = CLASS_INK[model.classId] ?? stock.ink;
  const path = pathInk(model.classId);
  const [hovered, setHovered] = useState<number | null>(null);

  const { placed, levels, height } = useMemo(() => layout(model, m), [model, m]);
  const at = useMemo(() => new Map(placed.map((p) => [p.node.id, p])), [placed]);

  // Branches and seals newly walked since the last look are drawn in, as a pen would.
  const walked = useMemo(
    () => new Set(model.edges.filter((e) => e.kind === 'walked').map(edgeKey)),
    [model.edges],
  );
  const chosen = useMemo(
    () => new Set(model.nodes.filter((n) => n.state === 'chosen').map((n) => n.id)),
    [model.nodes],
  );
  const seen = useRef<{ classId: number; walked: Set<string>; chosen: Set<number> } | null>(null);
  const before = seen.current?.classId === model.classId ? seen.current : null;
  useEffect(() => {
    seen.current = { classId: model.classId, walked, chosen };
  }, [model.classId, walked, chosen]);

  const order: Record<SpreadEdgeKind, number> = { dead: 0, locked: 1, plain: 2, open: 3, walked: 4 };
  const edges = [...model.edges].sort((a, b) => order[a.kind] - order[b.kind]);
  const subclassRow = placed.filter((p) => p.node.large).sort((a, b) => a.x - b.x);
  const named = hovered ?? selectedId;

  return (
    <svg
      viewBox={`0 0 ${m.width} ${height}`}
      className="block w-full h-auto select-none"
      role="group"
      aria-label={title}
    >
      <defs>
        <filter id={`glow-${uid}`} x="-60%" y="-60%" width="220%" height="220%">
          <feDropShadow dx="0" dy="0" stdDeviation={wide ? 8 : 6} floodColor={path.glow} />
        </filter>
        <filter id={`run-${uid}`} x="-40%" y="-40%" width="180%" height="180%">
          <feGaussianBlur stdDeviation="2.2" />
        </filter>
        <radialGradient id={`seal-${uid}`} cx="35%" cy="35%" r="70%">
          <stop offset="0%" stopColor={path.light} />
          <stop offset="55%" stopColor={path.mid} />
          <stop offset="100%" stopColor={path.dark} />
        </radialGradient>
      </defs>

      {/* Heading */}
      <text
        x={m.width / 2}
        y={m.top - (wide ? 150 : 128)}
        textAnchor="middle"
        fontFamily={SERIF}
        fontSize={m.title}
        fontWeight="bold"
        fill={stock.ink}
        letterSpacing="2"
      >
        {title.toUpperCase()}
      </text>
      <path
        d={`M ${m.width / 2 - m.width * 0.22} ${m.top - (wide ? 128 : 108)} Q ${m.width / 2} ${m.top - (wide ? 116 : 98)} ${m.width / 2 + m.width * 0.22} ${m.top - (wide ? 128 : 108)}`}
        stroke={stock.ink}
        strokeWidth={2}
        fill="none"
        opacity={0.6}
      />
      {subtitle && (
        <text
          x={m.width / 2}
          y={m.top - (wide ? 92 : 76)}
          textAnchor="middle"
          fontFamily={SERIF}
          fontStyle="italic"
          fontSize={m.label}
          fill={stock.faintInk}
        >
          {subtitle}
        </text>
      )}

      {/* The level of each row, small in the margin */}
      {levels.map(({ level, y }) => (
        <text
          key={level}
          x={wide ? m.width - 34 : 10}
          y={wide ? y + 8 : y - m.r - 16}
          textAnchor={wide ? 'end' : 'start'}
          fontFamily={SERIF}
          fontStyle="italic"
          fontSize={m.label}
          fill={stock.faintInk}
        >
          {level} ур.
        </text>
      ))}

      {/* Branches: dead and pencil first, live ink and the walked path over them */}
      {edges.map((e) => {
        const a = at.get(e.from.id);
        const b = at.get(e.to.id);
        if (!a || !b) return null;
        const [upper, lower] = a.y <= b.y ? [a, b] : [b, a];
        const d = branchPath(upper, lower);
        const key = edgeKey(e);
        const fresh = before !== null && e.kind === 'walked' && !before.walked.has(key);
        switch (e.kind) {
          case 'walked':
            return (
              <g key={`${key}-${fresh ? 'new' : 'old'}`}>
                <path
                  d={d}
                  stroke={path.mid}
                  strokeWidth={wide ? 9 : 7}
                  fill="none"
                  strokeLinecap="round"
                  filter={`url(#glow-${uid})`}
                  pathLength={1}
                  strokeDasharray={fresh ? 1 : undefined}
                  strokeDashoffset={fresh ? 1 : undefined}
                >
                  {fresh && <animate attributeName="stroke-dashoffset" from="1" to="0" dur="1.1s" fill="freeze" />}
                </path>
                <path
                  d={d}
                  stroke={path.light}
                  strokeWidth={wide ? 3 : 2.5}
                  fill="none"
                  strokeLinecap="round"
                  pathLength={1}
                  strokeDasharray={fresh ? 1 : undefined}
                  strokeDashoffset={fresh ? 1 : undefined}
                >
                  {fresh && <animate attributeName="stroke-dashoffset" from="1" to="0" dur="1.1s" fill="freeze" />}
                </path>
              </g>
            );
          case 'open':
          case 'plain':
            return <path key={key} d={d} stroke={stock.ink} strokeWidth={e.kind === 'open' ? 5 : 3.5} fill="none" strokeLinecap="round" />;
          case 'locked':
            // Pencil: a light line drawn twice, a hair apart, as a sketch is.
            return (
              <g key={key} stroke={PENCIL} fill="none" strokeLinecap="round">
                <path d={d} strokeWidth={2} />
                <path d={d} strokeWidth={1} transform="translate(1.5,-1)" />
              </g>
            );
          default:
            return <path key={key} d={d} stroke={stock.faintInk} strokeWidth={4} fill="none" filter={`url(#run-${uid})`} />;
        }
      })}

      {/* Medallions */}
      {placed.map((p) => {
        const { node, x, y, r } = p;
        const state = model.foreign ? 'plain' : node.state;
        const rune = RUNES[node.id % RUNES.length];
        const runeSize = Math.round(r * 0.95);
        const fresh = before !== null && state === 'chosen' && !before.chosen.has(node.id);
        const selected = node.id === selectedId;
        const labelRow = Math.max(0, subclassRow.indexOf(p)) % 2;
        const runeText = (fill: string) => (
          <text x={x} y={y + runeSize * 0.36} textAnchor="middle" fontFamily="serif" fontWeight="bold" fontSize={runeSize} fill={fill}>
            {rune}
          </text>
        );
        let body: JSX.Element;
        switch (state) {
          case 'chosen':
            body = (
              <g className={fresh ? 'animate-ink-seal-in' : undefined} style={{ transformBox: 'fill-box', transformOrigin: 'center' }}>
                <circle cx={x} cy={y} r={r} fill={`url(#seal-${uid})`} filter={`url(#glow-${uid})`} />
                <circle cx={x} cy={y} r={r} fill="none" stroke={stock.ink} strokeWidth={4} />
                <circle cx={x} cy={y} r={r * 0.78} fill="none" stroke={path.rune} strokeOpacity={0.55} strokeWidth={2} />
                {runeText(path.rune)}
              </g>
            );
            break;
          case 'available':
            body = (
              <g>
                <circle cx={x} cy={y} r={r} fill="rgba(255,250,235,0.55)" stroke={stock.ink} strokeWidth={4.5} />
                <circle cx={x} cy={y} r={r + 7} fill="none" stroke={classInk} strokeWidth={3}>
                  <animate attributeName="opacity" values="1;0.35;1" dur="2.4s" repeatCount="indefinite" />
                </circle>
                {runeText(classInk)}
              </g>
            );
            break;
          case 'locked':
            body = (
              <g>
                <circle cx={x} cy={y} r={r} fill="none" stroke={PENCIL} strokeWidth={2} />
                <circle cx={x + 1.5} cy={y - 1} r={r - 1} fill="none" stroke={PENCIL} strokeWidth={1} />
                {runeText(PENCIL)}
              </g>
            );
            break;
          case 'blocked':
          case 'unreachable':
            // Ink that ran: a blurred, faded medallion, then struck through.
            body = (
              <g>
                <g filter={`url(#run-${uid})`}>
                  <circle cx={x} cy={y} r={r} fill="rgba(80,70,60,0.12)" stroke={stock.faintInk} strokeWidth={3} />
                  {runeText(stock.faintInk)}
                </g>
                <path
                  d={`M ${x - r * 0.85} ${y - r * 0.85} L ${x + r * 0.85} ${y + r * 0.85} M ${x + r * 0.85} ${y - r * 0.85} L ${x - r * 0.85} ${y + r * 0.85}`}
                  stroke={stock.ink}
                  strokeWidth={3}
                  strokeLinecap="round"
                />
              </g>
            );
            break;
          default:
            body = (
              <g>
                <circle cx={x} cy={y} r={r} fill="rgba(255,250,235,0.3)" stroke={stock.ink} strokeWidth={3} />
                {runeText(stock.ink)}
              </g>
            );
        }
        return (
          <g
            key={node.id}
            role="button"
            tabIndex={0}
            aria-label={`${node.node.name}, ${model.foreign ? 'только просмотр' : STATE_WORDS[node.state]}`}
            aria-pressed={selected}
            className="cursor-pointer outline-none"
            onClick={() => onSelect(node.id)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                onSelect(node.id);
              }
            }}
            onPointerEnter={(e) => e.pointerType === 'mouse' && setHovered(node.id)}
            onPointerLeave={() => setHovered((h) => (h === node.id ? null : h))}
          >
            {body}
            {node.large && (
              <>
                <circle cx={x} cy={y} r={r - (wide ? 9 : 7)} fill="none" stroke={state === 'locked' ? PENCIL : stock.ink} strokeWidth={1.5} />
                <text
                  x={x}
                  y={y + r + (labelRow === 0 ? m.label * 1.4 : m.label * 2.6)}
                  textAnchor="middle"
                  fontFamily={SERIF}
                  fontWeight="bold"
                  fontSize={m.label}
                  fill={state === 'chosen' ? path.mid : state === 'locked' ? PENCIL : stock.ink}
                >
                  {node.node.name.toUpperCase()}
                </text>
              </>
            )}
            {selected && (
              <circle
                cx={x}
                cy={y}
                r={r + 15}
                fill="none"
                stroke={stock.ink}
                strokeWidth={2}
                strokeDasharray="6 7"
                className="animate-ink-ring"
                style={{ transformBox: 'fill-box', transformOrigin: 'center' }}
              />
            )}
            {/* A finger needs more than the medallion */}
            <circle cx={x} cy={y} r={r + 14} fill="transparent" />
          </g>
        );
      })}

      {/* The name of the node under the pointer, or the one being read */}
      {named !== null &&
        (() => {
          const p = at.get(named);
          if (!p || p.node.large) return null;
          return (
            <text
              x={Math.min(Math.max(p.x, 90), m.width - 90)}
              y={p.y + p.r + m.label + 12}
              textAnchor="middle"
              fontFamily={SERIF}
              fontStyle="italic"
              fontWeight="bold"
              fontSize={m.label}
              fill={stock.ink}
              stroke={stock.centre}
              strokeWidth={5}
              paintOrder="stroke"
              pointerEvents="none"
            >
              {p.node.node.name}
            </text>
          );
        })()}
    </svg>
  );
};

export default InkTree;
