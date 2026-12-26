import { useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { createSoftSpotTexture } from '../../pages/BattlePage/Arena3D/textures';
import { noRaycast, useDisposable, useMetal } from './bookParts';
import { mulberry32 } from './bookTextures';
import { scrawl } from './spreadTextures';

/*
  The mage's table, lived on (owner, 2026-12-26): a ritual circle chalked on
  the pale wood, an hourglass of glowing sand, sheets of formulae and a
  crumpled failure, bundles of dried herbs, an owl on its perch, and the tower's
  window behind the table with the night outside. All in table coordinates,
  none of it takes clicks.
*/

type Spot = [number, number, number];

const MAGIC = '#7fb4ff';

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

/** Angular-looking glyphs, drawn as a few strokes each, for runes round circles and in margins. */
const glyph = (ctx: CanvasRenderingContext2D, rand: () => number, x: number, y: number, s: number) => {
  ctx.beginPath();
  ctx.moveTo(x, y - s);
  ctx.lineTo(x, y + s);
  const strokes = 1 + Math.floor(rand() * 3);
  for (let k = 0; k < strokes; k++) {
    const yy = y + (rand() - 0.5) * s * 1.6;
    const side = rand() < 0.5 ? -1 : 1;
    ctx.moveTo(x, yy);
    ctx.lineTo(x + side * s * (0.5 + rand() * 0.5), yy + (rand() - 0.5) * s);
  }
  if (rand() < 0.3) {
    ctx.moveTo(x + s * 0.4, y - s);
    ctx.arc(x, y - s, s * 0.4, 0, Math.PI * 2);
  }
  ctx.stroke();
};

/* ---------- The ritual circle ---------- */

const CIRCLE_RADIUS = 1.35;

/**
 * A circle of summoning in chalk: two rings with runes between them, a seven-
 * pointed star, an inner ring, and small sigils at the points. Drawn once as
 * chalk and once as the light that runs along its lines.
 */
const createCircleCanvas = (glow: boolean) => {
  const S = 1024;
  const { canvas, ctx } = makeCanvas(S, S);
  const rand = mulberry32(777);
  const c = S / 2;
  const R = S * 0.47;
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = glow ? 'rgba(160,205,255,1)' : 'rgba(40,46,70,0.95)';
  // Chalk is uneven: draw each line a few times, a little off.
  const passes = glow ? 1 : 3;
  for (let pass = 0; pass < passes; pass++) {
    const j = () => (glow ? 0 : (rand() - 0.5) * 3);
    ctx.lineWidth = glow ? 9 : 3.5 + rand() * 2;
    for (const r of [R, R * 0.86, R * 0.42]) {
      ctx.beginPath();
      ctx.arc(c + j(), c + j(), r, 0, Math.PI * 2);
      ctx.stroke();
    }
    // The heptagram, every third point.
    ctx.beginPath();
    for (let k = 0; k <= 7; k++) {
      const a = -Math.PI / 2 + ((k * 3) % 7) * ((Math.PI * 2) / 7);
      const x = c + Math.cos(a) * R * 0.86 + j();
      const y = c + Math.sin(a) * R * 0.86 + j();
      if (k === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  // Runes in the band between the outer rings.
  ctx.lineWidth = glow ? 6 : 3.5;
  const runes = 28;
  for (let k = 0; k < runes; k++) {
    const a = (k / runes) * Math.PI * 2;
    const r = R * 0.93;
    ctx.save();
    ctx.translate(c + Math.cos(a) * r, c + Math.sin(a) * r);
    ctx.rotate(a + Math.PI / 2);
    glyph(ctx, rand, 0, 0, 13);
    ctx.restore();
  }
  // A sigil at each point of the star.
  for (let k = 0; k < 7; k++) {
    const a = -Math.PI / 2 + k * ((Math.PI * 2) / 7);
    const x = c + Math.cos(a) * R * 0.62;
    const y = c + Math.sin(a) * R * 0.62;
    ctx.beginPath();
    ctx.arc(x, y, 16, 0, Math.PI * 2);
    ctx.stroke();
    glyph(ctx, rand, x, y, 9);
  }
  if (!glow) {
    // Smudged where a sleeve dragged over it, and chalk dust about.
    for (let i = 0; i < 600; i++) {
      ctx.fillStyle = `rgba(90,98,120,${0.05 + rand() * 0.1})`;
      const a = rand() * Math.PI * 2;
      const r = rand() * R * 1.05;
      ctx.fillRect(c + Math.cos(a) * r, c + Math.sin(a) * r, 1 + rand() * 3, 1 + rand() * 2);
    }
  }
  return canvas;
};

/** Wax stubs at the points of the star, each with a small cold flame. */
const STUBS = 5;

const RitualCircle = ({ position }: { position: Spot }) => {
  const chalk = useDisposable(() => canvasTexture(createCircleCanvas(false)), []);
  const light = useDisposable(() => canvasTexture(createCircleCanvas(true)), []);
  const spot = useDisposable(createSoftSpotTexture, []);
  const glowMat = useRef<THREE.MeshBasicMaterial>(null);
  const flames = useRef<THREE.Group>(null);
  const wax = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#e8e4dc', roughness: 0.7 }), []);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    if (glowMat.current) glowMat.current.opacity = 0.45 + 0.25 * (0.5 + 0.5 * Math.sin(t * 1.3));
    flames.current?.children.forEach((f, i) => {
      const s = 0.13 + Math.sin(t * 9 + i * 1.7) * 0.015;
      f.scale.set(s * 0.45, s, 1);
    });
  });
  return (
    <group position={position}>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.003, 0]} raycast={noRaycast} renderOrder={1}>
        <planeGeometry args={[CIRCLE_RADIUS * 2, CIRCLE_RADIUS * 2]} />
        <meshStandardMaterial map={chalk} transparent depthWrite={false} roughness={1} polygonOffset polygonOffsetFactor={-2} />
      </mesh>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.005, 0]} raycast={noRaycast} renderOrder={2}>
        <planeGeometry args={[CIRCLE_RADIUS * 2, CIRCLE_RADIUS * 2]} />
        <meshBasicMaterial
          ref={glowMat}
          map={light}
          color={MAGIC}
          transparent
          depthWrite={false}
          blending={THREE.AdditiveBlending}
          toneMapped={false}
          polygonOffset
          polygonOffsetFactor={-3}
        />
      </mesh>
      {Array.from({ length: STUBS }, (_, k) => {
        const a = -Math.PI / 2 + k * ((Math.PI * 2) / STUBS) + 0.2;
        const r = CIRCLE_RADIUS * 1.02;
        const h = 0.08 + ((k * 37) % 5) * 0.02;
        return (
          <group key={k} position={[Math.cos(a) * r, 0, Math.sin(a) * r]}>
            <mesh position={[0, h / 2, 0]} material={wax} castShadow>
              <cylinderGeometry args={[0.055, 0.07, h, 12]} />
            </mesh>
            {/* A puddle of wax round its foot */}
            <mesh position={[0, 0.006, 0]} scale={[1, 0.15, 1]} material={wax}>
              <sphereGeometry args={[0.11, 12, 6]} />
            </mesh>
          </group>
        );
      })}
      <group ref={flames}>
        {Array.from({ length: STUBS }, (_, k) => {
          const a = -Math.PI / 2 + k * ((Math.PI * 2) / STUBS) + 0.2;
          const r = CIRCLE_RADIUS * 1.02;
          const h = 0.08 + ((k * 37) % 5) * 0.02;
          return (
            <sprite key={k} raycast={noRaycast} position={[Math.cos(a) * r, h + 0.08, Math.sin(a) * r]}>
              <spriteMaterial map={spot} color={MAGIC} transparent depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
            </sprite>
          );
        })}
      </group>
    </group>
  );
};

/* ---------- The hourglass ---------- */

/** One bulb of the glass, from the neck at y = 0 out to its rim at the top. */
const BULB_PROFILE: [number, number][] = [
  [0.03, 0], [0.06, 0.03], [0.14, 0.09], [0.19, 0.17], [0.2, 0.25], [0.17, 0.33], [0.1, 0.38], [0.08, 0.4],
];
const BULB_HEIGHT = 0.4;
/** Seconds the sand takes to run through; then the glass turns itself over. */
const HOURGLASS_RUN = 40;
const HOURGLASS_TURN = 1.4;

const Hourglass = ({ position }: { position: Spot }) => {
  const bulb = useMemo(() => BULB_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const glass = useDisposable(
    () =>
      new THREE.MeshPhysicalMaterial({
        color: '#dfe8ff',
        roughness: 0.05,
        metalness: 0,
        transparent: true,
        opacity: 0.38,
        emissive: '#4a6aa8',
        emissiveIntensity: 0.25,
        side: THREE.DoubleSide,
        depthWrite: false,
      }),
    [],
  );
  const sand = useDisposable(
    () => new THREE.MeshStandardMaterial({ color: '#cfe0ff', emissive: '#6f9fff', emissiveIntensity: 0.9, roughness: 0.8 }),
    [],
  );
  const wood = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#6a5a78', roughness: 0.55 }), []);
  const brass = useMetal('#b49a5a', 0.35);
  const turn = useRef<THREE.Group>(null);
  const upper = useRef<THREE.Mesh>(null);
  const lower = useRef<THREE.Mesh>(null);
  const stream = useRef<THREE.Mesh>(null);

  useFrame(({ clock }) => {
    const cycle = HOURGLASS_RUN + HOURGLASS_TURN;
    const t = clock.elapsedTime % cycle;
    const run = Math.min(1, t / HOURGLASS_RUN);
    const turning = t > HOURGLASS_RUN ? (t - HOURGLASS_RUN) / HOURGLASS_TURN : 0;
    // Turned end over end; at the half turn the glass is symmetric, so starting again unturned is seamless.
    if (turn.current) turn.current.rotation.z = turning * Math.PI;
    const up = Math.cbrt(Math.max(0.001, 1 - run));
    const down = Math.cbrt(Math.max(0.001, run));
    if (upper.current) upper.current.scale.set(up, up, up);
    if (lower.current) lower.current.scale.set(down, down, down);
    if (stream.current) stream.current.visible = run < 0.995 && turning === 0;
  });

  return (
    <group position={position} scale={1.6}>
      <group position={[0, BULB_HEIGHT + 0.05, 0]}>
        <group ref={turn}>
          {/* The frame: two discs joined by three turned posts */}
          {[-1, 1].map((s) => (
            <mesh key={s} position={[0, s * (BULB_HEIGHT + 0.03), 0]} material={wood} castShadow receiveShadow>
              <cylinderGeometry args={[0.26, 0.26, 0.05, 24]} />
            </mesh>
          ))}
          {[0, 1, 2].map((k) => {
            const a = (k / 3) * Math.PI * 2;
            return (
              <mesh key={k} position={[Math.cos(a) * 0.22, 0, Math.sin(a) * 0.22]} material={brass} castShadow>
                <cylinderGeometry args={[0.014, 0.014, BULB_HEIGHT * 2 + 0.04, 8]} />
              </mesh>
            );
          })}
          <mesh material={glass}>
            <latheGeometry args={[bulb, 24]} />
          </mesh>
          <mesh rotation={[Math.PI, 0, 0]} material={glass}>
            <latheGeometry args={[bulb, 24]} />
          </mesh>
          {/* Sand left in the upper bulb: a funnel draining to the neck */}
          <mesh ref={upper} position={[0, 0.02, 0]} material={sand}>
            <coneGeometry args={[0.17, 0.22, 20, 1, false]} />
          </mesh>
          {/* The thread falling through */}
          <mesh ref={stream} position={[0, -0.18, 0]} material={sand}>
            <cylinderGeometry args={[0.006, 0.006, 0.36, 5]} />
          </mesh>
          {/* The heap growing in the lower bulb */}
          <mesh ref={lower} position={[0, -BULB_HEIGHT + 0.01, 0]} material={sand}>
            <coneGeometry args={[0.18, 0.2, 20]} />
          </mesh>
        </group>
      </group>
    </group>
  );
};

/* ---------- Sheets of formulae, a crumpled one, a broken quill ---------- */

const SHEET = { width: 0.85, depth: 1.15 } as const;

/** A sheet worked over: lines of hand, a geometric construction, a struck-out passage, runes in the margin. */
const createFormulaTexture = (seed: number) => {
  const W = 512;
  const H = Math.round((W * SHEET.depth) / SHEET.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(seed);
  ctx.fillStyle = `rgb(${232 + Math.floor(rand() * 10)},${226 + Math.floor(rand() * 8)},${212 + Math.floor(rand() * 8)})`;
  ctx.fillRect(0, 0, W, H);
  ctx.strokeStyle = 'rgba(30,35,70,0.8)';
  ctx.lineWidth = 2;
  ctx.lineCap = 'round';
  let y = 40;
  while (y < H - 30) {
    if (rand() < 0.22) {
      // A figure: a circle cut by chords, or nested polygons.
      const cx = 80 + rand() * (W - 160);
      const r = 40 + rand() * 40;
      ctx.beginPath();
      ctx.arc(cx, y + r, r, 0, Math.PI * 2);
      const n = 3 + Math.floor(rand() * 5);
      for (let k = 0; k <= n; k++) {
        const a = (k / n) * Math.PI * 2;
        const px = cx + Math.cos(a) * r;
        const py = y + r + Math.sin(a) * r;
        if (k === 0) ctx.moveTo(px, py);
        else ctx.lineTo(px, py);
      }
      ctx.stroke();
      ctx.lineWidth = 1.5;
      for (let k = 0; k < 3; k++) glyph(ctx, rand, cx + r + 20 + k * 22, y + r, 8);
      ctx.lineWidth = 2;
      y += r * 2 + 30;
    } else {
      const x1 = W - 30 - rand() * 120;
      scrawl(ctx, rand, 30, x1, y);
      if (rand() < 0.15) {
        ctx.beginPath();
        ctx.moveTo(26, y - 4);
        ctx.lineTo(x1 + 4, y - 2);
        ctx.stroke();
      }
      y += 24;
    }
  }
  // An ink blot and a ring from a cup set down on it.
  ctx.fillStyle = 'rgba(20,25,60,0.7)';
  ctx.beginPath();
  ctx.arc(W * (0.2 + rand() * 0.6), H * (0.2 + rand() * 0.6), 6 + rand() * 10, 0, Math.PI * 2);
  ctx.fill();
  return canvasTexture(canvas);
};

/** The sheets: [x, z, yaw, seed], relative to the pile. */
const SHEETS: [number, number, number, number][] = [
  [0, 0, 0.2, 21],
  [0.35, 0.12, -0.25, 22],
  [-0.3, 0.25, 0.55, 23],
];

const Sheet = ({ seed }: { seed: number }) => {
  const texture = useDisposable(() => createFormulaTexture(seed), [seed]);
  return (
    <mesh rotation={[-Math.PI / 2, 0, 0]} receiveShadow castShadow>
      <boxGeometry args={[SHEET.width, SHEET.depth, 0.006]} />
      <meshStandardMaterial map={texture} roughness={0.95} />
    </mesh>
  );
};

/** A sheet balled up in a temper: a lumpy, creased sphere. */
const createCrumpleGeometry = () => {
  const g = new THREE.IcosahedronGeometry(0.16, 2);
  const rand = mulberry32(5);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const v = new THREE.Vector3().fromBufferAttribute(pos, i);
    v.multiplyScalar(0.75 + rand() * 0.45);
    pos.setXYZ(i, v.x, v.y * 0.85, v.z);
  }
  g.computeVertexNormals();
  return g;
};

const Formulae = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const crumple = useDisposable(createCrumpleGeometry, []);
  const paper = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#e6dfd0', roughness: 1, flatShading: true }), []);
  const quill = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#8a93b8', roughness: 0.8 }), []);
  const shaft = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#d8d0bc', roughness: 0.6 }), []);
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={1.3}>
      {SHEETS.map(([x, z, ry, seed], i) => (
        <group key={seed} position={[x, 0.004 + i * 0.007, z]} rotation={[0, ry, 0]}>
          <Sheet seed={seed} />
        </group>
      ))}
      <mesh geometry={crumple} material={paper} position={[0.75, 0.12, -0.35]} castShadow />
      <mesh geometry={crumple} material={paper} position={[0.95, 0.1, 0.25]} rotation={[1, 2, 0]} scale={0.8} castShadow />
      {/* A quill snapped in two: the vaned half and the bare end */}
      <group position={[-0.1, 0.03, 0.75]} rotation={[0, 0.5, 0]}>
        <mesh position={[0.18, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={shaft} castShadow>
          <cylinderGeometry args={[0.012, 0.014, 0.42, 6]} />
        </mesh>
        <mesh position={[0.25, 0.005, 0]} scale={[0.3, 0.006, 0.045]} material={quill} castShadow>
          <sphereGeometry args={[1, 16, 8]} />
        </mesh>
      </group>
      <mesh position={[-0.45, 0.02, 0.85]} rotation={[0, -0.4, Math.PI / 2]} material={shaft} castShadow>
        <cylinderGeometry args={[0.012, 0.006, 0.22, 6]} />
      </mesh>
    </group>
  );
};

/* ---------- Bundles of dried herbs ---------- */

/** Each bundle: [x, z, yaw, length, stem colour, flower colour or null, seed], relative to the spot. */
const BUNDLES: [number, number, number, number, string, string | null, number][] = [
  [0, 0, 0.3, 1.0, '#6f7044', '#8a76b0', 1],
  [0.45, 0.4, -0.4, 0.85, '#7d6a3e', '#c9a64a', 2],
  [-0.2, 0.75, 0.9, 0.75, '#5c6a48', null, 3],
];

/** A bundle of stems laid on its side, tied near the cut ends, the dried heads splayed at the other. */
const HerbBundle = ({ length, stem, flower, seed }: { length: number; stem: string; flower: string | null; seed: number }) => {
  const stemMat = useDisposable(() => new THREE.MeshStandardMaterial({ color: stem, roughness: 0.95 }), [stem]);
  const leafMat = useDisposable(
    () => new THREE.MeshStandardMaterial({ color: new THREE.Color(stem).multiplyScalar(0.8), roughness: 1, side: THREE.DoubleSide }),
    [stem],
  );
  const flowerMat = useDisposable(() => (flower ? new THREE.MeshStandardMaterial({ color: flower, roughness: 0.9 }) : null), [flower]);
  const twine = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#b8a888', roughness: 1 }), []);
  const parts = useMemo(() => {
    const rand = mulberry32(seed * 101);
    return Array.from({ length: 24 }, () => ({
      spread: (rand() - 0.5) * 0.28,
      lift: rand() * 0.08,
      fan: (rand() - 0.5) * 0.35,
      len: length * (0.8 + rand() * 0.25),
      leaf: rand() < 0.6,
      leafAt: 0.4 + rand() * 0.4,
      leafYaw: rand() * Math.PI,
    }));
  }, [length, seed]);
  return (
    <group>
      {parts.map((p, i) => {
        // Stems start together at the tie (x = 0) and splay out toward the heads.
        const dir = new THREE.Vector3(1, 0, p.fan).normalize();
        return (
          <group key={i} position={[0, 0.03 + p.lift, p.spread * 0.2]} rotation={[0, -Math.atan2(dir.z, dir.x), 0]}>
            <mesh position={[p.len / 2 - 0.15, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={stemMat} castShadow>
              <cylinderGeometry args={[0.013, 0.016, p.len, 5]} />
            </mesh>
            {p.leaf && (
              <mesh position={[p.len * p.leafAt - 0.15, 0.01, 0.03]} rotation={[-Math.PI / 2 + 0.3, 0, p.leafYaw]} scale={[0.12, 0.045, 1]} material={leafMat}>
                <circleGeometry args={[1, 8]} />
              </mesh>
            )}
            {flowerMat && (
              <mesh position={[p.len - 0.15, 0, 0]} material={flowerMat} castShadow>
                <sphereGeometry args={[0.045, 6, 5]} />
              </mesh>
            )}
          </group>
        );
      })}
      {/* The tie */}
      <mesh position={[0.02, 0.07, 0]} rotation={[0, 0, Math.PI / 2]} material={twine} castShadow>
        <torusGeometry args={[0.07, 0.014, 6, 14]} />
      </mesh>
    </group>
  );
};

const Herbs = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const crumb = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#6a6440', roughness: 1, side: THREE.DoubleSide }), []);
  const crumbs = useMemo(() => {
    const rand = mulberry32(64);
    return Array.from({ length: 16 }, () => [(rand() - 0.3) * 1.6, (rand() - 0.3) * 1.4, rand() * Math.PI] as const);
  }, []);
  return (
    <group position={position} rotation={[0, yaw, 0]} scale={1.6}>
      {BUNDLES.map(([x, z, ry, length, stem, flower, seed]) => (
        <group key={seed} position={[x, 0, z]} rotation={[0, ry, 0]}>
          <HerbBundle length={length} stem={stem} flower={flower} seed={seed} />
        </group>
      ))}
      {/* Crumbled leaves fallen from them */}
      {crumbs.map(([x, z, r], i) => (
        <mesh key={i} position={[x, 0.004, z]} rotation={[-Math.PI / 2, 0, r]} scale={[0.04, 0.02, 1]} material={crumb}>
          <circleGeometry args={[1, 6]} />
        </mesh>
      ))}
    </group>
  );
};

/* ---------- The owl ---------- */

/*
  An eagle owl, built to read as a bird rather than a toy (owner, 2026-12-26):
  one egg-shaped body with no neck, feathers painted on — mottled and scalloped
  on the back, streaked down the breast — a two-lobed facial disc with a dark
  rim, deep-set orange eyes under pale brows, long ear tufts, folded wings with
  barred primaries, and feathered feet gripping the perch with dark claws.
*/

/** Feathers: 'back' mottled and scalloped, 'front' a body with streaked breast at u = 0.5, 'face' radial. */
const createOwlTexture = (kind: 'back' | 'front' | 'face') => {
  const W = 512;
  const H = 512;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(kind === 'back' ? 41 : kind === 'front' ? 43 : 47);
  if (kind === 'face') {
    const c = W / 2;
    const g = ctx.createRadialGradient(c, c, 10, c, c, c);
    g.addColorStop(0, '#d9c29a');
    g.addColorStop(0.75, '#b59670');
    g.addColorStop(0.88, '#3a2a1c');
    g.addColorStop(1, '#2a1d12');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    // Fine feathers fanning out from the eye.
    for (let i = 0; i < 700; i++) {
      const a = rand() * Math.PI * 2;
      const r0 = 20 + rand() * 120;
      const r1 = r0 + 30 + rand() * 60;
      ctx.strokeStyle = `rgba(${rand() < 0.5 ? '70,50,30' : '240,225,195'},${0.15 + rand() * 0.25})`;
      ctx.lineWidth = 1 + rand();
      ctx.beginPath();
      ctx.moveTo(c + Math.cos(a) * r0, c + Math.sin(a) * r0);
      ctx.lineTo(c + Math.cos(a) * r1, c + Math.sin(a) * r1);
      ctx.stroke();
    }
    return canvasTexture(canvas);
  }
  const backTone = (x: number, y: number) => {
    ctx.fillStyle = '#7a5f44';
    ctx.fillRect(x, y, W, H);
  };
  backTone(0, 0);
  // Scalloped rows of feathers, each a dark-edged arc with an ochre fleck.
  for (let row = 0; row < 26; row++) {
    const y = row * 20 + (rand() - 0.5) * 4;
    for (let col = 0; col < 26; col++) {
      const x = col * 20 + (row % 2) * 10 + (rand() - 0.5) * 4;
      ctx.fillStyle = `rgba(${rand() < 0.5 ? '150,116,74' : '92,70,48'},0.8)`;
      ctx.beginPath();
      ctx.ellipse(x, y, 11, 9, 0, 0, Math.PI);
      ctx.fill();
      ctx.strokeStyle = 'rgba(25,17,10,0.7)';
      ctx.lineWidth = 1.5;
      ctx.beginPath();
      ctx.ellipse(x, y, 11, 9, 0, 0.2, Math.PI - 0.2);
      ctx.stroke();
      if (rand() < 0.35) {
        ctx.fillStyle = 'rgba(205,160,95,0.7)';
        ctx.fillRect(x - 2, y + 2, 4, 3);
      }
    }
  }
  if (kind === 'front') {
    // The breast down the front (u 0.3–0.7): pale buff, dark streaks running down, fine bars across.
    const g = ctx.createLinearGradient(W * 0.22, 0, W * 0.78, 0);
    g.addColorStop(0, 'rgba(196,166,122,0)');
    g.addColorStop(0.2, 'rgba(196,166,122,1)');
    g.addColorStop(0.8, 'rgba(196,166,122,1)');
    g.addColorStop(1, 'rgba(196,166,122,0)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
    for (let y = 0; y < H; y += 5) {
      ctx.strokeStyle = `rgba(90,65,40,${0.12 + rand() * 0.12})`;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(W * 0.3, y);
      for (let x = W * 0.3; x < W * 0.7; x += 10) ctx.lineTo(x, y + Math.sin(x * 0.2) * 1.5);
      ctx.stroke();
    }
    for (let i = 0; i < 90; i++) {
      const x = W * (0.3 + rand() * 0.4);
      const y = rand() * H;
      ctx.fillStyle = `rgba(35,22,12,${0.5 + rand() * 0.35})`;
      ctx.beginPath();
      ctx.ellipse(x, y, 1.5 + rand() * 2, 7 + rand() * 12, (rand() - 0.5) * 0.2, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  return canvasTexture(canvas);
};

/** Body, base of the tail to the crown, in owl units; the head sits sunk into its top. */
const OWL_BODY: [number, number][] = [
  [0, -0.02], [0.09, 0.0], [0.19, 0.07], [0.25, 0.18], [0.27, 0.3], [0.26, 0.42], [0.23, 0.52], [0.2, 0.57], [0, 0.6],
];

/** Barred tips of the folded primaries, crossing over the tail: [side, drop, spread]. */
const PRIMARIES: [number, number, number][] = [
  [-1, 0, 0.0], [-1, 0.03, 0.035], [-1, 0.06, 0.07],
  [1, 0, 0.0], [1, 0.03, 0.035], [1, 0.06, 0.07],
];

/** An eagle owl on a turned perch: it looks about now and then, and blinks. */
const Owl = ({ position, yaw, scale = 1 }: { position: Spot; yaw: number; scale?: number }) => {
  const backTex = useDisposable(() => createOwlTexture('back'), []);
  const frontTex = useDisposable(() => createOwlTexture('front'), []);
  const faceTex = useDisposable(() => createOwlTexture('face'), []);
  const back = useDisposable(() => new THREE.MeshStandardMaterial({ map: backTex, roughness: 1 }), [backTex]);
  const body = useDisposable(() => new THREE.MeshStandardMaterial({ map: frontTex, roughness: 1 }), [frontTex]);
  const face = useDisposable(() => new THREE.MeshStandardMaterial({ map: faceTex, roughness: 1 }), [faceTex]);
  const brow = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#d8c6a4', roughness: 1 }), []);
  const eye = useDisposable(
    () =>
      new THREE.MeshPhysicalMaterial({
        color: '#e8780e',
        emissive: '#b0500a',
        emissiveIntensity: 0.35,
        roughness: 0.15,
        clearcoat: 1,
        clearcoatRoughness: 0.05,
      }),
    [],
  );
  const pupil = useDisposable(() => new THREE.MeshBasicMaterial({ color: '#050403' }), []);
  const glint = useDisposable(() => new THREE.MeshBasicMaterial({ color: '#ffffff', toneMapped: false }), []);
  const horn = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#1c1712', roughness: 0.4 }), []);
  const wood = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#3a3040', roughness: 0.6 }), []);
  const bodyProfile = useMemo(() => OWL_BODY.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const head = useRef<THREE.Group>(null);
  const lids = useRef<THREE.Group>(null);

  useFrame(({ clock }, delta) => {
    const t = clock.elapsedTime;
    // Holds a look for a while, then turns sharply, as owls do.
    const look = Math.sin(t * 0.21) + 0.6 * Math.sin(t * 0.47 + 1);
    const target = Math.round(Math.max(-1, Math.min(1, look * 1.4)) * 2) / 2;
    if (head.current) {
      head.current.rotation.y = THREE.MathUtils.damp(head.current.rotation.y, target * 1.0, 7, delta);
      head.current.rotation.z = THREE.MathUtils.damp(head.current.rotation.z, target * -0.12, 5, delta);
    }
    const blink = t % 5.1 < 0.16;
    lids.current?.children.forEach((l) => l.scale.setScalar(blink ? 1 : 0.001));
  });

  return (
    <group position={position} rotation={[0, yaw, 0]} scale={scale}>
      {/* The perch: a foot, a turned post, a crossbar */}
      <mesh position={[0, 0.03, 0]} material={wood} castShadow receiveShadow>
        <cylinderGeometry args={[0.32, 0.36, 0.06, 20]} />
      </mesh>
      <mesh position={[0, 0.55, 0]} material={wood} castShadow>
        <cylinderGeometry args={[0.035, 0.05, 1.0, 10]} />
      </mesh>
      <mesh position={[0, 1.06, 0]} rotation={[0, 0, Math.PI / 2]} material={wood} castShadow>
        <cylinderGeometry args={[0.035, 0.035, 0.7, 10]} />
      </mesh>

      {/* Moonlight from the window catching the bird, so it does not sink into the dark corner */}
      <pointLight position={[0.3, 2.2, 0.9]} color="#c8d6ff" intensity={2.2} distance={2.6} decay={1.5} />
      <group position={[0, 1.08, -0.02]} rotation={[-0.08, 0, 0]}>
        {/* Body: turned so the lathe's seam runs down the back, the breast to the front */}
        <mesh rotation={[0, Math.PI, 0]} scale={[1, 1, 0.82]} material={body} castShadow>
          <latheGeometry args={[bodyProfile, 32]} />
        </mesh>
        {/* Folded wings along the flanks, reaching down past the bar */}
        {[-1, 1].map((s) => (
          <group key={s}>
            <mesh position={[s * 0.2, 0.24, -0.06]} rotation={[0.18, s * 0.25, s * 0.08]} scale={[0.09, 0.3, 0.2]} material={back} castShadow>
              <sphereGeometry args={[1, 16, 14]} />
            </mesh>
          </group>
        ))}
        {PRIMARIES.map(([s, drop, spread], i) => (
          <mesh key={i} position={[s * (0.08 + spread), -0.06 - drop, -0.18]} rotation={[0.35, 0, s * 0.1]} scale={[0.035, 0.12, 0.012]} material={back} castShadow>
            <sphereGeometry args={[1, 8, 8]} />
          </mesh>
        ))}
        {/* Feathered feet and dark claws round the bar */}
        {[-1, 1].map((s) => (
          <group key={s} position={[s * 0.08, -0.01, 0.07]}>
            <mesh scale={[0.055, 0.04, 0.06]} material={body}>
              <sphereGeometry args={[1, 10, 8]} />
            </mesh>
            {[-0.035, 0, 0.035].map((dx, k) => (
              <mesh key={k} position={[dx, -0.04, 0.035]} rotation={[2.4, 0, dx * 4]} material={horn}>
                <coneGeometry args={[0.009, 0.06, 6]} />
              </mesh>
            ))}
          </group>
        ))}

        {/* The head tipped up a little, so the face is seen from above */}
        <group ref={head} position={[0, 0.6, 0.01]} rotation={[-0.25, 0, 0]}>
          <mesh scale={[0.235, 0.2, 0.2]} rotation={[0, -Math.PI / 2, 0]} material={back} castShadow>
            <sphereGeometry args={[1, 24, 18]} />
          </mesh>
          {/* The facial disc: two lobes, cupped toward the eyes */}
          {[-1, 1].map((s) => (
            <mesh key={s} position={[s * 0.085, -0.01, 0.15]} rotation={[0, s * 0.42, 0]} scale={[0.105, 0.12, 0.05]} material={face}>
              <sphereGeometry args={[1, 18, 12, 0, Math.PI * 2, 0, Math.PI / 2]} />
            </mesh>
          ))}
          {/* Pale brows sweeping up to the tufts */}
          {[-1, 1].map((s) => (
            <mesh key={s} position={[s * 0.07, 0.07, 0.185]} rotation={[0.2, 0, s * -1.05]} scale={[0.018, 0.07, 0.015]} material={brow}>
              <sphereGeometry args={[1, 8, 6]} />
            </mesh>
          ))}
          {/* Ear tufts, long and a little swept back */}
          {[-1, 1].map((s) => (
            <mesh key={s} position={[s * 0.13, 0.19, 0.02]} rotation={[-0.35, 0, -s * 0.3]} scale={[1, 1, 0.5]} material={back} castShadow>
              <coneGeometry args={[0.045, 0.2, 8]} />
            </mesh>
          ))}
          {/* Eyes, set deep in the disc: only the front shows */}
          {[-1, 1].map((s) => (
            <group key={s} position={[s * 0.085, 0.0, 0.165]} rotation={[0, s * 0.3, 0]}>
              <mesh material={eye}>
                <sphereGeometry args={[0.042, 18, 14]} />
              </mesh>
              <mesh position={[0, 0, 0.0415]} material={pupil}>
                <circleGeometry args={[0.022, 18]} />
              </mesh>
              <mesh position={[-0.012, 0.014, 0.043]} material={glint}>
                <circleGeometry args={[0.005, 8]} />
              </mesh>
            </group>
          ))}
          <group ref={lids}>
            {[-1, 1].map((s) => (
              <mesh key={s} position={[s * 0.085, 0.0, 0.168]} rotation={[0, s * 0.3, 0]} material={back}>
                <sphereGeometry args={[0.046, 14, 10]} />
              </mesh>
            ))}
          </group>
          {/* A short hooked beak, half hidden in the feathers between the lobes */}
          <mesh position={[0, -0.055, 0.2]} rotation={[Math.PI / 2 + 0.5, 0, 0]} material={horn}>
            <coneGeometry args={[0.018, 0.06, 6]} />
          </mesh>
        </group>
      </group>
    </group>
  );
};

/* ---------- The tower window behind the table ---------- */

const WINDOW = { width: 3.4, height: 6.2, bottom: -1.0, depth: 0.5 } as const;

/** The night outside: deep blue sky, stars by brightness, a pale moon, a thin cloud across it. */
const createNightTexture = () => {
  const W = 512;
  const H = Math.round((W * WINDOW.height) / WINDOW.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(1337);
  const sky = ctx.createLinearGradient(0, 0, 0, H);
  sky.addColorStop(0, '#060b22');
  sky.addColorStop(0.7, '#132350');
  sky.addColorStop(1, '#22386a');
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, W, H);
  for (let i = 0; i < 260; i++) {
    const b = rand();
    ctx.fillStyle = `rgba(220,230,255,${0.3 + b * 0.7})`;
    ctx.beginPath();
    ctx.arc(rand() * W, rand() * H * 0.85, 0.6 + b * b * 2.4, 0, Math.PI * 2);
    ctx.fill();
  }
  const mx = W * 0.62;
  const my = H * 0.3;
  const halo = ctx.createRadialGradient(mx, my, 20, mx, my, 170);
  halo.addColorStop(0, 'rgba(200,220,255,0.45)');
  halo.addColorStop(1, 'rgba(200,220,255,0)');
  ctx.fillStyle = halo;
  ctx.fillRect(0, 0, W, H);
  ctx.fillStyle = '#e8eeff';
  ctx.beginPath();
  ctx.arc(mx, my, 52, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = 'rgba(150,165,200,0.35)';
  for (let k = 0; k < 7; k++) {
    ctx.beginPath();
    ctx.arc(mx + (rand() - 0.5) * 60, my + (rand() - 0.5) * 60, 5 + rand() * 10, 0, Math.PI * 2);
    ctx.fill();
  }
  // A thin cloud drawn across the moon.
  ctx.fillStyle = 'rgba(40,55,95,0.55)';
  ctx.beginPath();
  ctx.ellipse(mx - 20, my + 30, 150, 14, -0.08, 0, Math.PI * 2);
  ctx.fill();
  // Far towers and roofs against the lower sky.
  ctx.fillStyle = '#05070f';
  let x = 0;
  while (x < W) {
    const w = 30 + rand() * 70;
    const h = 40 + rand() * 140;
    ctx.fillRect(x, H - h, w, h);
    if (rand() < 0.4) {
      ctx.beginPath();
      ctx.moveTo(x - 4, H - h);
      ctx.lineTo(x + w / 2, H - h - 40 - rand() * 50);
      ctx.lineTo(x + w + 4, H - h);
      ctx.fill();
    }
    x += w + rand() * 20;
  }
  return canvasTexture(canvas);
};

/** An arch-topped shape: the window's opening. */
const archShape = (w: number, h: number) => {
  const s = new THREE.Shape();
  const r = w / 2;
  s.moveTo(-r, 0);
  s.lineTo(-r, h - r);
  s.absarc(0, h - r, r, Math.PI, 0, true);
  s.lineTo(r, 0);
  s.lineTo(-r, 0);
  return s;
};

/** A deep-set lancet window in a stone wall, leaded panes over the night, cold light round its jambs. */
const TowerWindow = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const night = useDisposable(createNightTexture, []);
  const stone = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#2a2a36', roughness: 0.95 }), []);
  const lead = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#15151c', roughness: 0.5, metalness: 0.6 }), []);
  const { width: w, height: h, depth: d } = WINDOW;
  const wall = useDisposable(() => {
    // A slab of wall with the arch cut through it.
    const outer = new THREE.Shape();
    outer.moveTo(-w * 0.85, -0.5);
    outer.lineTo(w * 0.85, -0.5);
    outer.lineTo(w * 0.85, h + 1.2);
    outer.lineTo(-w * 0.85, h + 1.2);
    outer.lineTo(-w * 0.85, -0.5);
    outer.holes.push(archShape(w, h));
    return new THREE.ExtrudeGeometry(outer, { depth: d, bevelEnabled: false, curveSegments: 24 });
  }, []);
  const pane = useDisposable(() => new THREE.ShapeGeometry(archShape(w, h), 24), []);
  const sky = useDisposable(() => {
    const g = new THREE.ShapeGeometry(archShape(w, h), 24);
    // UVs from the shape's own coordinates, so the night fills the arch.
    const pos = g.attributes.position;
    const uv = new Float32Array(pos.count * 2);
    for (let i = 0; i < pos.count; i++) {
      uv[i * 2] = pos.getX(i) / w + 0.5;
      uv[i * 2 + 1] = pos.getY(i) / h;
    }
    g.setAttribute('uv', new THREE.BufferAttribute(uv, 2));
    return g;
  }, []);
  const mullions = useMemo(() => {
    const bars: { x: number; y: number; w: number; h: number }[] = [];
    bars.push({ x: 0, y: h / 2, w: 0.06, h });
    for (let y = 0.7; y < h - 0.3; y += 0.9) bars.push({ x: 0, y, w: w * 0.98, h: 0.04 });
    return bars;
  }, []);
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <group position={[0, WINDOW.bottom, 0]}>
        <mesh geometry={wall} material={stone} position={[0, 0, -d]} receiveShadow />
        {/* The night, set back in the reveal; unlit so it keeps its own light */}
        <mesh geometry={sky} position={[0, 0, -d - 0.02]} raycast={noRaycast}>
          <meshBasicMaterial map={night} toneMapped={false} />
        </mesh>
        {/* A faint sheen of old glass */}
        <mesh geometry={pane} position={[0, 0, -d * 0.5]} raycast={noRaycast}>
          <meshBasicMaterial color="#9fb8ff" transparent opacity={0.05} depthWrite={false} />
        </mesh>
        {mullions.map((b, i) => {
          // Keep the bars inside the arch.
          const half = b.y > h - w / 2 ? Math.sqrt(Math.max(0, (w / 2) ** 2 - (b.y - (h - w / 2)) ** 2)) : w / 2;
          const bw = b.w > 0.1 ? half * 2 : b.w;
          return (
            <mesh key={i} position={[b.x, b.y, -d * 0.5]} material={lead}>
              <boxGeometry args={[bw, b.h, 0.03]} />
            </mesh>
          );
        })}
        {/* The sill, worn */}
        <mesh position={[0, 0.02, -d * 0.3]} material={stone} castShadow receiveShadow>
          <boxGeometry args={[w * 1.05, 0.1, d * 1.6]} />
        </mesh>
      </group>
      {/* Moonlight falling in from the window */}
      <pointLight position={[0, WINDOW.bottom + h * 0.55, 0.8]} color="#9fb8ff" intensity={10} distance={12} decay={1.4} />
    </group>
  );
};

/* ---------- All together ---------- */

const MageDressing = () => (
  <>
    <TowerWindow position={[-12.2, 0, -6.6]} yaw={0.8} />
    <RitualCircle position={[-6.1, 0, 3.0]} />
    <Hourglass position={[-7.9, 0, 0.9]} />
    <Herbs position={[-8.6, 0, -1.7]} yaw={0.2} />
    <Owl position={[-8.5, 0, -3.3]} yaw={0.45} scale={1.6} />
    <Formulae position={[5.9, 0, 3.75]} yaw={-0.15} />
  </>
);

export default MageDressing;
