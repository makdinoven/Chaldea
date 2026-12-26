import { useMemo } from 'react';
import * as THREE from 'three';
import { noRaycast, useDisposable, useMetal } from './bookParts';
import { mulberry32 } from './bookTextures';
import { scrawl } from './spreadTextures';
import { TABLE_TOP } from './tableLayout';

/*
  The warrior's table, lived on (owner, 2026-12-26): its wood cut, burnt and
  tallied with a knife; wooden pieces for the companies standing on the
  campaign; a purse holding down the map's corner; letters from home; and the
  end of a war banner thrown over the table's right edge. All in table
  coordinates, none of it takes clicks.
*/

type Spot = [number, number, number];

const makeCanvas = (width: number, height: number) => {
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (!ctx) throw new Error('2D canvas context unavailable');
  return { canvas, ctx };
};

const canvasTexture = (canvas: HTMLCanvasElement) => {
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  return texture;
};

/* ---------- The worn table top ---------- */

const TOP_WIDTH = TABLE_TOP.right - TABLE_TOP.left;
const TOP_DEPTH = TABLE_TOP.front - TABLE_TOP.back;
/** Canvas pixels per world unit of the table top. */
const WEAR_PX = 110;

/** Tally groups cut into the wood: [x, z, groups, yaw] in table coordinates. */
const TALLIES: [number, number, number, number][] = [
  [-8.4, 3.7, 3, -0.05],
  [-8.6, -1.4, 2, 1.45],
  [-3.6, 3.95, 4, 0.04],
];

/**
 * What years of a soldier's use leave on the wood, on a transparent sheet laid
 * over the top: knife scores, gouges, burns, ring stains from mugs, spilt
 * wax, an ink blot, the edges rubbed dark, and tallies cut in fives.
 */
/**
 * kind 'warrior' cuts tallies too; 'rogue' (owner, 2026-12-26) has no tallies but wine spilt
 * and rings left by cups of it.
 */
const createWearTexture = (kind: 'warrior' | 'rogue' = 'warrior') => {
  const W = Math.round(TOP_WIDTH * WEAR_PX);
  const H = Math.round(TOP_DEPTH * WEAR_PX);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(kind === 'warrior' ? 268 : 269);
  const px = (x: number) => (x - TABLE_TOP.left) * WEAR_PX;
  const pz = (z: number) => (z - TABLE_TOP.back) * WEAR_PX;
  ctx.lineCap = 'round';

  // Edges and corners rubbed dark by hands and elbows.
  const edge = 1.1 * WEAR_PX;
  for (const [x0, y0, x1, y1] of [
    [0, 0, edge, 0],
    [W, 0, W - edge, 0],
    [0, 0, 0, edge],
    [0, H, 0, H - edge],
  ] as const) {
    const g = ctx.createLinearGradient(x0, y0, x1, y1);
    g.addColorStop(0, 'rgba(18,8,2,0.55)');
    g.addColorStop(1, 'rgba(18,8,2,0)');
    ctx.fillStyle = g;
    if (y0 === 0 && y1 === 0) ctx.fillRect(Math.min(x0, x1), 0, edge, H);
    else ctx.fillRect(0, Math.min(y0, y1), W, edge);
  }

  // Dark blotches where things were spilt and soaked in.
  for (let i = 0; i < 26; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = (0.25 + rand() * 0.7) * WEAR_PX;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(25,10,3,${0.18 + rand() * 0.2})`);
    g.addColorStop(1, 'rgba(25,10,3,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }

  // Ring stains left by wet mugs, some overlapping.
  for (let i = 0; i < 9; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = (0.28 + rand() * 0.12) * WEAR_PX;
    ctx.strokeStyle = `rgba(30,12,4,${0.3 + rand() * 0.25})`;
    ctx.lineWidth = 3 + rand() * 4;
    ctx.beginPath();
    ctx.arc(x, y, r, rand() * 1.5, Math.PI * (1.4 + rand() * 0.6) + rand() * 1.5);
    ctx.stroke();
  }

  // Burns: a charred core in a brown scorch.
  for (let i = 0; i < 6; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = (0.12 + rand() * 0.22) * WEAR_PX;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, 'rgba(5,2,0,0.85)');
    g.addColorStop(0.45, 'rgba(30,12,2,0.6)');
    g.addColorStop(1, 'rgba(60,25,5,0)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.ellipse(x, y, r * (1 + rand() * 0.6), r, rand() * Math.PI, 0, Math.PI * 2);
    ctx.fill();
  }

  // Knife scores: fine cuts, a dark line with the raw pale wood along one side.
  for (let i = 0; i < 140; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const len = (0.15 + rand() * (rand() < 0.15 ? 1.6 : 0.6)) * WEAR_PX;
    const a = rand() * Math.PI;
    const dx = Math.cos(a) * len;
    const dy = Math.sin(a) * len;
    ctx.lineWidth = 1 + rand() * 1.5;
    ctx.strokeStyle = `rgba(15,6,1,${0.35 + rand() * 0.35})`;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + dx, y + dy);
    ctx.stroke();
    ctx.strokeStyle = `rgba(215,170,115,${0.12 + rand() * 0.18})`;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x + 1.5, y + 1.5);
    ctx.lineTo(x + dx + 1.5, y + dy + 1.5);
    ctx.stroke();
  }

  // Gouges: short deep wedges, as a dagger driven in and worked out leaves.
  for (let i = 0; i < 22; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const a = rand() * Math.PI;
    const len = (0.08 + rand() * 0.12) * WEAR_PX;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(a);
    ctx.fillStyle = 'rgba(8,3,0,0.8)';
    ctx.beginPath();
    ctx.moveTo(-len, 0);
    ctx.lineTo(0, -3 - rand() * 3);
    ctx.lineTo(len, 0);
    ctx.lineTo(0, 2 + rand() * 2);
    ctx.closePath();
    ctx.fill();
    ctx.fillStyle = 'rgba(200,150,95,0.25)';
    ctx.fillRect(-len * 0.8, 3, len * 1.6, 2);
    ctx.restore();
  }

  // Old wax, pale and dripped, where candles stood before these ones (the rogue burns a lamp: none).
  for (let i = 0; i < (kind === 'warrior' ? 7 : 0); i++) {
    const x = rand() * W;
    const y = rand() * H;
    for (let k = 0; k < 6; k++) {
      ctx.fillStyle = `rgba(225,205,165,${0.35 + rand() * 0.3})`;
      ctx.beginPath();
      ctx.ellipse(x + (rand() - 0.5) * 30, y + (rand() - 0.5) * 30, 3 + rand() * 9, 3 + rand() * 7, rand() * 3, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  // An ink blot with its splashes.
  {
    const x = px(5.2);
    const y = pz(-1.2);
    ctx.fillStyle = 'rgba(8,6,14,0.7)';
    ctx.beginPath();
    ctx.ellipse(x, y, 26, 19, 0.4, 0, Math.PI * 2);
    ctx.fill();
    for (let k = 0; k < 9; k++) {
      const a = rand() * Math.PI * 2;
      const d = 30 + rand() * 40;
      ctx.beginPath();
      ctx.arc(x + Math.cos(a) * d, y + Math.sin(a) * d, 2 + rand() * 4, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  if (kind === 'rogue') {
    // Wine: spilt in pools that soaked in, splashed, and rings where cups stood.
    for (let i = 0; i < 8; i++) {
      const x = rand() * W;
      const y = rand() * H;
      const r = (0.2 + rand() * 0.45) * WEAR_PX;
      const g = ctx.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, `rgba(70,8,18,${0.35 + rand() * 0.25})`);
      g.addColorStop(0.8, `rgba(60,6,16,${0.2 + rand() * 0.15})`);
      g.addColorStop(1, 'rgba(60,6,16,0)');
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.ellipse(x, y, r * (1 + rand()), r, rand() * Math.PI, 0, Math.PI * 2);
      ctx.fill();
      for (let k = 0; k < 6; k++) {
        ctx.fillStyle = 'rgba(70,8,18,0.45)';
        ctx.beginPath();
        ctx.arc(x + (rand() - 0.5) * r * 3, y + (rand() - 0.5) * r * 3, 2 + rand() * 5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    for (let i = 0; i < 10; i++) {
      ctx.strokeStyle = `rgba(80,10,22,${0.35 + rand() * 0.3})`;
      ctx.lineWidth = 3 + rand() * 3;
      ctx.beginPath();
      ctx.arc(rand() * W, rand() * H, (0.22 + rand() * 0.1) * WEAR_PX, rand() * 2, 2 + Math.PI * (1.2 + rand() * 0.8));
      ctx.stroke();
    }
    return canvasTexture(canvas);
  }

  // Tallies: four strokes and a fifth across, cut deep, a few groups to a row.
  for (const [x, z, groups, yaw] of TALLIES) {
    ctx.save();
    ctx.translate(px(x), pz(z));
    ctx.rotate(yaw);
    const stroke = 0.32 * WEAR_PX;
    const gap = 0.07 * WEAR_PX;
    for (let g = 0; g < groups; g++) {
      const ox = g * (gap * 5 + 0.14 * WEAR_PX);
      const marks = g === groups - 1 ? 2 + Math.floor(rand() * 3) : 4;
      for (const [colour, off, width] of [
        ['rgba(10,4,0,0.85)', 0, 4],
        ['rgba(220,175,120,0.3)', 2, 1.5],
      ] as const) {
        ctx.strokeStyle = colour;
        ctx.lineWidth = width;
        ctx.beginPath();
        for (let m = 0; m < marks; m++) {
          const mx = ox + m * gap + (rand() - 0.5) * 2;
          ctx.moveTo(mx + off, -stroke / 2 + (rand() - 0.5) * 4);
          ctx.lineTo(mx + off + (rand() - 0.5) * 5, stroke / 2);
        }
        if (marks === 4) {
          ctx.moveTo(ox - gap * 0.6 + off, stroke * 0.3);
          ctx.lineTo(ox + gap * 3.6 + off, -stroke * 0.3);
        }
        ctx.stroke();
      }
    }
    ctx.restore();
  }

  return canvasTexture(canvas);
};

export const TableWear = ({ kind = 'warrior' }: { kind?: 'warrior' | 'rogue' }) => {
  const texture = useDisposable(() => createWearTexture(kind), [kind]);
  return (
    <mesh
      rotation={[-Math.PI / 2, 0, 0]}
      position={[(TABLE_TOP.left + TABLE_TOP.right) / 2, -0.008, (TABLE_TOP.back + TABLE_TOP.front) / 2]}
      raycast={noRaycast}
      receiveShadow
    >
      <planeGeometry args={[TOP_WIDTH, TOP_DEPTH]} />
      <meshStandardMaterial map={texture} transparent depthWrite={false} roughness={0.9} polygonOffset polygonOffsetFactor={-1} />
    </mesh>
  );
};

/* ---------- Pieces for the companies on the campaign ---------- */

/** A turned wooden piece, base to head. */
const PIECE_PROFILE: [number, number][] = [
  [0, 0], [0.15, 0], [0.155, 0.03], [0.12, 0.06], [0.08, 0.1], [0.065, 0.28], [0.1, 0.31], [0.06, 0.34], [0.085, 0.4], [0.08, 0.46], [0.04, 0.5], [0, 0.505],
];

/** Each piece: [x, z, side, toppled]; side 0 is ours (red), 1 the enemy (black). */
const PIECES: [number, number, 0 | 1, boolean][] = [
  [-1.9, -3.7, 0, false],
  [-1.5, -3.45, 0, false],
  [0.6, -4.1, 0, false],
  [1.25, -5.0, 0, false],
  [1.7, -4.75, 0, false],
  [2.95, -5.45, 0, true],
  [4.0, -6.15, 1, false],
  [4.45, -6.35, 1, false],
  [4.15, -6.75, 1, false],
  [3.4, -6.05, 1, true],
];

/** A banner on a pin over the head of our foremost piece: whose army this is. */
const CampaignPieces = () => {
  const profile = useMemo(() => PIECE_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const ours = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#8a2116', roughness: 0.55 }), []);
  const theirs = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#1d1b1a', roughness: 0.45 }), []);
  const felt = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#2f4a2a', roughness: 1 }), []);
  const iron = useMetal('#4a4b50', 0.55);
  const rand = mulberry32(31);
  return (
    <group>
      {PIECES.map(([x, z, side, toppled], i) => {
        const yaw = rand() * Math.PI * 2;
        const material = side ? theirs : ours;
        return (
          <group
            key={i}
            position={[x, toppled ? 0.13 : 0.003, z]}
            rotation={toppled ? [0, yaw, Math.PI / 2 - 0.12] : [0, yaw, 0]}
            scale={1.25}
          >
            <mesh material={material} castShadow receiveShadow>
              <latheGeometry args={[profile, 18]} />
            </mesh>
            <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.001, 0]} material={felt}>
              <circleGeometry args={[0.148, 18]} />
            </mesh>
          </group>
        );
      })}
      {/* Our vanguard carries a little standard */}
      <group position={[1.25, 0, -5.0]} scale={1.25}>
        <mesh position={[0.06, 0.62, 0]} material={iron} castShadow>
          <cylinderGeometry args={[0.008, 0.008, 0.44, 6]} />
        </mesh>
        <mesh position={[0.15, 0.78, 0]}>
          <planeGeometry args={[0.18, 0.11]} />
          <meshStandardMaterial color="#8a2116" roughness={0.85} side={THREE.DoubleSide} />
        </mesh>
      </group>
    </group>
  );
};

/* ---------- A purse holding down the map's corner ---------- */

/** A leather purse, bellied out with marks, its neck gathered with a thong. */
const PURSE_PROFILE: [number, number][] = [
  [0, 0], [0.18, 0.005], [0.28, 0.04], [0.32, 0.1], [0.3, 0.17], [0.22, 0.23], [0.12, 0.27], [0.06, 0.29], [0.05, 0.31], [0.08, 0.35], [0.12, 0.39], [0.13, 0.41], [0.08, 0.42], [0, 0.41],
];

const createPurseGeometry = () => {
  const g = new THREE.LatheGeometry(
    PURSE_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)),
    28,
  );
  // Slumped and lumpy: nobody's purse is round.
  const rand = mulberry32(77);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    const angle = Math.atan2(z, x);
    // The body: lumpy with the marks inside, slumped wider than it is tall.
    // The mouth above the thong: gathered into ruffles, open a little.
    const ruffle = y > 0.31 ? 1 + 0.18 * Math.sin(angle * 7) * Math.min(1, (y - 0.31) / 0.08) : 1;
    const lump = y < 0.29 ? 1 + 0.08 * Math.sin(angle * 3 + 1) + 0.05 * Math.sin(angle * 5) : 1;
    const bump = 1 + (rand() - 0.5) * 0.04;
    const k = ruffle * lump * bump;
    pos.setXYZ(i, x * k * 1.2, y * (y < 0.29 ? 0.75 : 0.85), z * k);
  }
  g.computeVertexNormals();
  return g;
};

const Purse = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const geometry = useDisposable(createPurseGeometry, []);
  const leather = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#5a3a1e', roughness: 0.8 }), []);
  const thong = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#2e1c0e', roughness: 0.9 }), []);
  return (
    <group position={position} rotation={[0, yaw, 0.28]} scale={1.5}>
      <mesh geometry={geometry} material={leather} castShadow receiveShadow />
      <mesh position={[0, 0.25, 0]} rotation={[Math.PI / 2, 0, 0]} material={thong} castShadow>
        <torusGeometry args={[0.072, 0.017, 6, 20]} />
      </mesh>
      {/* The thong's loose ends, trailing on the map */}
      <mesh position={[0.17, 0.16, 0.04]} rotation={[0, 0.3, -1.0]} material={thong}>
        <cylinderGeometry args={[0.01, 0.01, 0.32, 5]} />
      </mesh>
      <mesh position={[0.28, 0.012, 0.12]} rotation={[0, -0.6, Math.PI / 2]} material={thong}>
        <cylinderGeometry args={[0.01, 0.01, 0.3, 5]} />
      </mesh>
    </group>
  );
};

/* ---------- Letters from home ---------- */

const LETTER = { width: 0.9, depth: 0.6 } as const;

/** A folded letter's face: the address in an unsteady hand, a wax seal, the fold lines. */
const createLetterTexture = (seed: number, open: boolean) => {
  const W = 512;
  const H = Math.round((W * LETTER.depth) / LETTER.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(seed);
  const tone = 200 + Math.floor(rand() * 25);
  ctx.fillStyle = `rgb(${tone},${tone - 18},${tone - 55})`;
  ctx.fillRect(0, 0, W, H);
  // Handled and travelled: stains and darkened edges.
  for (let i = 0; i < 12; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = 20 + rand() * 70;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(120,80,30,${0.08 + rand() * 0.12})`);
    g.addColorStop(1, 'rgba(120,80,30,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  ctx.strokeStyle = 'rgba(90,60,25,0.5)';
  ctx.lineWidth = 10;
  ctx.strokeRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(40,25,15,0.8)';
  ctx.lineWidth = 2;
  ctx.lineCap = 'round';
  if (open) {
    // Opened and read many times: lines of writing across the whole sheet, the folds showing.
    for (let y = 34; y < H - 20; y += 22) scrawl(ctx, rand, 30, W - 30 - rand() * 60, y);
    ctx.strokeStyle = 'rgba(90,60,25,0.35)';
    ctx.lineWidth = 2;
    for (const f of [W / 3, (2 * W) / 3]) {
      ctx.beginPath();
      ctx.moveTo(f, 0);
      ctx.lineTo(f, H);
      ctx.stroke();
    }
  } else {
    // Folded: the address, and the seal over the flap.
    scrawl(ctx, rand, W * 0.3, W * 0.75, H * 0.42);
    scrawl(ctx, rand, W * 0.34, W * 0.7, H * 0.56);
    ctx.strokeStyle = 'rgba(90,60,25,0.35)';
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(W / 2, H * 0.6);
    ctx.lineTo(W, 0);
    ctx.stroke();
    ctx.fillStyle = '#7d1712';
    ctx.beginPath();
    ctx.arc(W / 2, H * 0.6, 26, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = 'rgba(255,200,180,0.25)';
    ctx.beginPath();
    ctx.arc(W / 2 - 6, H * 0.6 - 6, 9, 0, Math.PI * 2);
    ctx.fill();
  }
  return canvasTexture(canvas);
};

/** A few letters: [x, z, yaw, lift, seed, open], relative to the bundle's spot. */
const LETTERS: [number, number, number, number, number, boolean][] = [
  [0, 0, 0.15, 0, 11, false],
  [0.05, -0.03, -0.12, 0.012, 12, false],
  [-0.02, 0.02, 0.32, 0.024, 13, false],
  [1.0, 0.15, -0.35, 0, 14, true],
];

const Letter = ({ seed, open }: { seed: number; open: boolean }) => {
  const texture = useDisposable(() => createLetterTexture(seed, open), [seed, open]);
  const scale = open ? 1.45 : 1;
  return (
    <mesh rotation={[-Math.PI / 2, 0, 0]} scale={[scale, scale, 1]} castShadow receiveShadow>
      <boxGeometry args={[LETTER.width, LETTER.depth, 0.01]} />
      <meshStandardMaterial map={texture} roughness={0.95} />
    </mesh>
  );
};

/** Letters from home, the sealed ones tied in a bundle with twine, one read and laid open beside. */
const LettersFromHome = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const twine = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#8c7350', roughness: 1 }), []);
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={1.35}>
      {LETTERS.map(([x, z, ry, lift, seed, open]) => (
        <group key={seed} position={[x, 0.006 + lift, z]} rotation={[0, ry, 0]}>
          <Letter seed={seed} open={open} />
        </group>
      ))}
      {/* The twine round the bundle, crosswise */}
      <mesh position={[0.01, 0.045, 0]} rotation={[0, 0.12, 0]} material={twine} castShadow>
        <boxGeometry args={[0.012, 0.012, LETTER.depth + 0.04]} />
      </mesh>
      <mesh position={[0.01, 0.045, 0]} rotation={[0, 0.12, 0]} material={twine} castShadow>
        <boxGeometry args={[LETTER.width + 0.04, 0.012, 0.012]} />
      </mesh>
      <mesh position={[0.01, 0.05, 0]} material={twine}>
        <sphereGeometry args={[0.025, 8, 6]} />
      </mesh>
    </group>
  );
};

/* ---------- A war banner hung behind the table ---------- */

/**
 * Hung on the tent wall past the table's far left corner, behind the two-hander: its lower end
 * comes into view there, torn into tongues (owner, 2026-12-26). Its foot is BANNER.bottom above the table top.
 */
const BANNER = { width: 2.8, height: 8, bottom: -2.2, segments: 40 } as const;
const BANNER_LENGTH = BANNER.height;

/** Red cloth, a gold border, a black tower worn half away, the end torn ragged. */
const createBannerTexture = () => {
  const W = 512;
  const H = Math.round((W * BANNER_LENGTH) / BANNER.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(512);
  ctx.fillStyle = '#6e1410';
  ctx.fillRect(0, 0, W, H);
  // The weave, and the cloth faded and stained.
  for (let i = 0; i < 9000; i++) {
    ctx.fillStyle = `rgba(${rand() < 0.5 ? '0,0,0' : '255,170,140'},${0.03 + rand() * 0.05})`;
    ctx.fillRect(rand() * W, rand() * H, 1 + rand() * 3, 1);
  }
  for (let i = 0; i < 14; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = 30 + rand() * 90;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(20,5,2,${0.15 + rand() * 0.25})`);
    g.addColorStop(1, 'rgba(20,5,2,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  // Gold border down both long sides.
  ctx.fillStyle = '#b8903e';
  ctx.fillRect(18, 0, 14, H);
  ctx.fillRect(W - 32, 0, 14, H);
  ctx.fillStyle = 'rgba(60,35,10,0.5)';
  for (let y = 0; y < H; y += 18) {
    ctx.fillRect(18, y, 14, 3);
    ctx.fillRect(W - 32, y, 14, 3);
  }
  // A black tower low on the cloth, where it shows over the table.
  const cx = W / 2;
  const cy = H * 0.72;
  ctx.fillStyle = 'rgba(15,10,8,0.85)';
  ctx.fillRect(cx - 70, cy - 60, 140, 190);
  for (let k = 0; k < 4; k++) ctx.fillRect(cx - 80 + k * 44, cy - 100, 28, 44);
  ctx.fillStyle = '#6e1410';
  ctx.beginPath();
  ctx.arc(cx, cy + 130, 32, Math.PI, 0);
  ctx.fillRect(cx - 32, cy + 130, 64, 2);
  ctx.fill();
  // The far end torn into tongues: cut away to transparent.
  ctx.globalCompositeOperation = 'destination-out';
  ctx.beginPath();
  ctx.moveTo(0, H);
  let x = 0;
  while (x < W) {
    const step = 18 + rand() * 40;
    ctx.lineTo(x + step / 2, H - 30 - rand() * 120);
    x += step;
    ctx.lineTo(x, H - rand() * 20);
  }
  ctx.lineTo(W, H);
  ctx.closePath();
  ctx.fill();
  // A few holes, burnt or cut through.
  for (let i = 0; i < 3; i++) {
    ctx.beginPath();
    ctx.ellipse(60 + rand() * (W - 120), H * (0.5 + rand() * 0.35), 8 + rand() * 18, 6 + rand() * 12, rand() * 3, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalCompositeOperation = 'source-over';
  return canvasTexture(canvas);
};

/** The banner's cloth, hanging in soft vertical folds that swing out a little toward its loose foot. */
const createBannerGeometry = () => {
  const g = new THREE.PlaneGeometry(BANNER.width, BANNER.height, 24, BANNER.segments);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    // 0 at the top, 1 at the foot
    const t = 0.5 - y / BANNER.height;
    const fold = Math.sin(x * 3.4 + 0.6) * 0.14 + Math.sin(x * 7.1) * 0.04;
    pos.setXYZ(i, x * (1 - 0.05 * t), y, fold * (0.4 + t) + t * t * 0.35);
  }
  g.computeVertexNormals();
  return g;
};

const HangingBanner = ({ x, z, yaw }: { x: number; z: number; yaw: number }) => {
  const texture = useDisposable(createBannerTexture, []);
  const geometry = useDisposable(createBannerGeometry, []);
  return (
    <group position={[x, BANNER.bottom + BANNER.height / 2, z]} rotation={[0, yaw, 0]}>
      <mesh geometry={geometry} receiveShadow raycast={noRaycast}>
        <meshStandardMaterial map={texture} roughness={0.92} side={THREE.DoubleSide} alphaTest={0.5} />
      </mesh>
    </group>
  );
};

/* ---------- All together ---------- */

const WarriorDressing = () => (
  <>
    <TableWear />
    <CampaignPieces />
    <Purse position={[6.0, 0.06, -3.05]} yaw={0.6} />
    {/* Off the front-right corner, where the sphere first stood */}
    <LettersFromHome position={[6.0, 0, 3.6]} yaw={-0.25} />
    <HangingBanner x={-11.4} z={-5.6} yaw={0.85} />
  </>
);

export default WarriorDressing;
