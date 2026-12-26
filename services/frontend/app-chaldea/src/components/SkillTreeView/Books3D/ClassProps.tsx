import { useEffect, useMemo, useRef, type ReactNode } from 'react';
import { useFrame } from '@react-three/fiber';
import { Sparkles } from '@react-three/drei';
import * as THREE from 'three';
import { noRaycast, useDisposable, useMetal, useMetalEnv } from './bookParts';
import { mulberry32 } from './bookTextures';
import { scrawl } from './spreadTextures';
import WarriorDressing from './WarriorDressing';
import MageDressing from './MageDressing';
import RogueDressing from './RogueDressing';

/*
  What each class has left lying on its table: a soldier's notched blade,
  battered shield, a pint of ale and a campaign marked on the map; a rogue's
  poison, a bundle of paper marks, dice and picks; a mage's crystal ball, star
  chart and clusters of glowing crystals.

  Only the table's own class is built. Everything is placed in table
  coordinates round the open spread (see tableLayout and the note above
  WarriorProps). None of it takes clicks.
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

/* ===================== Warrior ===================== */

/**
 * Worn steel: fine scratches running one way, grime, a few rust freckles, and
 * the honed edges brighter where `edges` asks for them (rows at the top and
 * bottom of the canvas).
 */
const createWornSteelTexture = (seed: number, base: string, edges: boolean) => {
  const W = 512;
  const H = 128;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(seed);
  ctx.fillStyle = base;
  ctx.fillRect(0, 0, W, H);
  // Grime settled in patches.
  for (let i = 0; i < 18; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = 10 + rand() * 40;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(30,24,18,${0.15 + rand() * 0.2})`);
    g.addColorStop(1, 'rgba(30,24,18,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  // Scratches, nearly all along the length.
  for (let i = 0; i < 260; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const len = 10 + rand() * 90;
    const a = (rand() - 0.5) * 0.12 + (rand() < 0.08 ? (rand() - 0.5) * 2 : 0);
    ctx.strokeStyle = rand() < 0.6 ? `rgba(230,232,240,${0.08 + rand() * 0.15})` : `rgba(20,20,24,${0.1 + rand() * 0.15})`;
    ctx.lineWidth = 0.6 + rand() * 0.8;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + Math.cos(a) * len, y + Math.sin(a) * len);
    ctx.stroke();
  }
  // Rust freckles, on a blade mostly along its edges.
  for (let i = 0; i < 26; i++) {
    const x = rand() * W;
    const y = edges ? (rand() < 0.5 ? rand() * 18 : H - rand() * 18) : rand() * H;
    ctx.fillStyle = `rgba(${120 + rand() * 40},${55 + rand() * 25},20,${0.25 + rand() * 0.35})`;
    ctx.beginPath();
    ctx.arc(x, y, 1 + rand() * 4, 0, Math.PI * 2);
    ctx.fill();
  }
  if (edges) {
    // The honed edges, bright and narrow.
    for (const y of [0, H - 7]) {
      const g = ctx.createLinearGradient(0, y, 0, y + 7);
      g.addColorStop(y === 0 ? 0 : 1, 'rgba(235,238,245,0.55)');
      g.addColorStop(y === 0 ? 1 : 0, 'rgba(235,238,245,0)');
      ctx.fillStyle = g;
      ctx.fillRect(0, y, W, 7);
    }
  }
  const texture = canvasTexture(canvas);
  texture.wrapS = THREE.RepeatWrapping;
  texture.wrapT = THREE.RepeatWrapping;
  return texture;
};

/** Leather thong wound slantwise round a grip. */
const createGripTexture = () => {
  const { canvas, ctx } = makeCanvas(128, 128);
  ctx.fillStyle = '#3a2416';
  ctx.fillRect(0, 0, 128, 128);
  for (let i = -128; i < 256; i += 16) {
    ctx.strokeStyle = 'rgba(12,6,2,0.75)';
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(i, 0);
    ctx.lineTo(i + 128 * 0.45, 128);
    ctx.stroke();
    ctx.strokeStyle = 'rgba(140,95,60,0.35)';
    ctx.lineWidth = 3;
    ctx.beginPath();
    ctx.moveTo(i + 7, 0);
    ctx.lineTo(i + 7 + 128 * 0.45, 128);
    ctx.stroke();
  }
  const texture = canvasTexture(canvas);
  texture.wrapS = THREE.RepeatWrapping;
  texture.wrapT = THREE.RepeatWrapping;
  texture.repeat.set(2, 1);
  return texture;
};

const BLADE = { length: 2.4, halfWidth: 0.125, ridge: 0.032, edge: 0.004, stations: 48 } as const;

/**
 * A blade with a ridge down its middle — two bevelled faces meeting in a crisp
 * line — lying flat on the table, tip toward +x. Its edges are bitten in
 * places, each side on its own.
 */
const createBladeGeometry = () => {
  const rand = mulberry32(17);
  const n = BLADE.stations;
  const positions: number[] = [];
  const uvs: number[] = [];
  const index: number[] = [];
  const left: number[] = [];
  const right: number[] = [];
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    // Straight, narrowing a little, then drawn to a point over the last fifth.
    let w = BLADE.halfWidth * (1 - 0.18 * t);
    if (t > 0.8) w *= Math.pow(1 - (t - 0.8) / 0.2, 0.75);
    const bite = () => (i > 2 && i < n * 0.8 && rand() < 0.16 ? 0.025 + rand() * 0.035 : 0);
    left.push(Math.max(0.002, w - bite()));
    right.push(Math.max(0.002, w - bite()));
  }
  // Two faces, each its own strip, so the ridge stays sharp.
  for (const side of [-1, 1]) {
    const start = positions.length / 3;
    for (let i = 0; i <= n; i++) {
      const t = i / n;
      const x = BLADE.length * t;
      const w = side < 0 ? left[i] : right[i];
      const ridge = BLADE.edge + BLADE.ridge * (t > 0.8 ? 1 - (t - 0.8) / 0.2 : 1);
      positions.push(x, BLADE.edge, side * w, x, ridge, 0);
      uvs.push(t, side < 0 ? 0 : 1, t, 0.5);
    }
    for (let i = 0; i < n; i++) {
      const a = start + i * 2;
      // Wound so both faces look up.
      if (side < 0) index.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
      else index.push(a, a + 2, a + 1, a + 1, a + 2, a + 3);
    }
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3));
  geometry.setAttribute('uv', new THREE.Float32BufferAttribute(uvs, 2));
  geometry.setIndex(index);
  geometry.computeVertexNormals();
  return geometry;
};

/** A crossguard bowed a little toward the blade. */
const createGuardGeometry = () => {
  const curve = new THREE.QuadraticBezierCurve3(
    new THREE.Vector3(0.06, 0.045, -0.36),
    new THREE.Vector3(-0.04, 0.045, 0),
    new THREE.Vector3(0.06, 0.045, 0.36),
  );
  return new THREE.TubeGeometry(curve, 24, 0.032, 8, false);
};

/** A wheel pommel, turned on the lathe: its axis across the sword. */
const POMMEL_PROFILE: [number, number][] = [
  [0, -0.045], [0.07, -0.045], [0.095, -0.025], [0.1, 0], [0.095, 0.025], [0.07, 0.045], [0, 0.045],
];

/** A soldier's sword, notched and worn from use, dropped on the table. */
const NotchedSword = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const bladeTexture = useDisposable(() => createWornSteelTexture(17, '#8d9096', true), []);
  const ironTexture = useDisposable(() => createWornSteelTexture(23, '#5a5b60', false), []);
  const gripTexture = useDisposable(createGripTexture, []);
  const steel = useDisposable(
    () => new THREE.MeshStandardMaterial({ map: bladeTexture, roughness: 0.42, metalness: 0.88 }),
    [bladeTexture],
  );
  const iron = useDisposable(
    () => new THREE.MeshStandardMaterial({ map: ironTexture, roughness: 0.55, metalness: 0.8 }),
    [ironTexture],
  );
  useMetalEnv(steel);
  useMetalEnv(iron);
  const blade = useDisposable(createBladeGeometry, []);
  const guard = useDisposable(createGuardGeometry, []);
  const pommel = useMemo(() => POMMEL_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <mesh geometry={blade} material={steel} castShadow />
      <mesh geometry={guard} material={iron} castShadow />
      {[-0.36, 0.36].map((z) => (
        <mesh key={z} position={[0.06, 0.045, z]} material={iron}>
          <sphereGeometry args={[0.045, 12, 8]} />
        </mesh>
      ))}
      <mesh position={[-0.25, 0.045, 0]} rotation={[0, 0, Math.PI / 2]} castShadow>
        <cylinderGeometry args={[0.04, 0.044, 0.4, 14]} />
        <meshStandardMaterial map={gripTexture} roughness={0.85} />
      </mesh>
      <mesh position={[-0.5, 0.075, 0]} rotation={[Math.PI / 2, 0, 0]} material={iron} castShadow>
        <latheGeometry args={[pommel, 20]} />
      </mesh>
    </group>
  );
};

/*
  A two-hander (Zweihänder) for the warrior's table: the same worn blade, but a
  long two-hand grip with a raised middle, a wide straight crossguard with a side
  ring looping over each face, parrying hooks on the ricasso and a pear pommel.
  Sword units, blade along +x from the guard at x = 0, faces up (+y).
*/
const Zweihander = () => {
  const bladeTexture = useDisposable(() => createWornSteelTexture(31, '#8d9096', true), []);
  const ironTexture = useDisposable(() => createWornSteelTexture(37, '#55565b', false), []);
  const gripTexture = useDisposable(createGripTexture, []);
  const steel = useDisposable(
    () => new THREE.MeshStandardMaterial({ map: bladeTexture, roughness: 0.42, metalness: 0.88 }),
    [bladeTexture],
  );
  const iron = useDisposable(
    () => new THREE.MeshStandardMaterial({ map: ironTexture, roughness: 0.5, metalness: 0.82 }),
    [ironTexture],
  );
  const leather = useDisposable(() => new THREE.MeshStandardMaterial({ map: gripTexture, roughness: 0.85 }), [gripTexture]);
  useMetalEnv(steel);
  useMetalEnv(iron);
  const blade = useDisposable(createBladeGeometry, []);
  const y = BLADE.edge + BLADE.ridge / 2;
  return (
    <group>
      <mesh geometry={blade} material={steel} castShadow />
      {/* the underside of the blade, so it reads from both sides */}
      <mesh geometry={blade} material={steel} scale={[1, -1, 1]} position={[0, 2 * y, 0]} />
      {/* Parrying hooks on the bare ricasso; the grip stays behind the guard */}
      {[-1, 1].map((s) => (
        <mesh key={s} position={[0.36, y, s * 0.17]} rotation={[0, s * 0.5, Math.PI / 2]} material={iron} castShadow>
          <coneGeometry args={[0.025, 0.16, 8]} />
        </mesh>
      ))}
      {/* Wide straight crossguard with knobbed ends */}
      <mesh position={[0, y, 0]} rotation={[Math.PI / 2, 0, 0]} material={iron} castShadow>
        <cylinderGeometry args={[0.034, 0.03, 1.1, 12]} />
      </mesh>
      {[-0.55, 0.55].map((z) => (
        <mesh key={z} position={[0, y, z]} material={iron} castShadow>
          <sphereGeometry args={[0.05, 12, 8]} />
        </mesh>
      ))}
      {/* Side rings, one over each face of the blade */}
      {[-1, 1].map((s) => (
        <mesh key={s} position={[0.1, y + s * 0.02, 0]} rotation={[s * Math.PI / 2, 0, 0]} material={iron} castShadow>
          <torusGeometry args={[0.11, 0.016, 8, 24]} />
        </mesh>
      ))}
      {/* Long two-hand grip with a raised band in the middle */}
      <mesh position={[-0.45, y, 0]} rotation={[0, 0, Math.PI / 2]} material={leather} castShadow>
        <cylinderGeometry args={[0.045, 0.05, 0.84, 14]} />
      </mesh>
      <mesh position={[-0.45, y, 0]} rotation={[0, 0, Math.PI / 2]} material={iron}>
        <cylinderGeometry args={[0.058, 0.058, 0.05, 14]} />
      </mesh>
      {/* Pear pommel */}
      <mesh position={[-0.95, y, 0]} scale={[1.5, 1, 1]} material={iron} castShadow>
        <sphereGeometry args={[0.075, 16, 12]} />
      </mesh>
    </group>
  );
};

/*
  Owner, 2026-12-25: a big soldier's sword stands on the floor just past the
  table's left edge, leaning on it, so only the hilt and a hand of blade show
  above the top. The table top is y = 0, the floor y = FLOOR_Y.
*/
const FLOOR_Y = -3.2;
/** Where the flat of the blade rests on the table's left edge, and how far it leans in (radians from upright). */
// Steep enough that the tip stays out of sight on the floor beside the table (owner, 2026-12-25).
const STANDING_SWORD = { edgeX: -9.6, z: -2.0, scale: 3.0, lean: 0.42 } as const;
/**
 * The flat lies square along the table's left edge (normal straight at the table, +x), so from mid-table
 * the viewer looks at the blade's edge at a slant (owner, 2026-12-25).
 */
const SWORD_FACING = new THREE.Vector3(1, 0, 0);

const StandingSword = () => {
  const { edgeX, z, scale, lean } = STANDING_SWORD;
  // The flat sword lies along +x (tip) with its faces up (+y). Stand it tip-down, leaning in over
  // the table, its flat on the edge and turned mostly to the viewer so the blade reads as a blade.
  const quaternion = useMemo(() => {
    // Blade axis: from the guard down and out to the tip on the floor.
    const axis = new THREE.Vector3(-Math.sin(lean), -Math.cos(lean), 0);
    // The flat's normal: the facing, with any part along the blade removed.
    const normal = SWORD_FACING.clone().sub(axis.clone().multiplyScalar(SWORD_FACING.dot(axis))).normalize();
    const side = new THREE.Vector3().crossVectors(axis, normal);
    return new THREE.Quaternion().setFromRotationMatrix(new THREE.Matrix4().makeBasis(axis, normal, side));
  }, [lean]);
  // The blade touches the edge (edgeX, 0) and its tip stands on the floor further out; the guard
  // sits a blade's length up the same line, which puts the hilt above the table.
  const tipX = edgeX + FLOOR_Y * Math.tan(lean);
  const length = BLADE.length * scale;
  const guard: Spot = [tipX + length * Math.sin(lean), FLOOR_Y + length * Math.cos(lean), z];
  return (
    <group position={guard} quaternion={quaternion} scale={scale}>
      <Zweihander />
    </group>
  );
};

/** A heater shield's outline, top edge straight, sides running down to a point; shield units, top at +y. */
const SHIELD = { width: 1.1, top: 0.55, shoulder: 0.05, point: -0.8, thickness: 0.06, bulge: 0.05 } as const;
const SHIELD_HEIGHT = SHIELD.top - SHIELD.point;

const shieldOutline = () => {
  const half = SHIELD.width / 2;
  const shape = new THREE.Shape();
  shape.moveTo(-half, SHIELD.top);
  shape.lineTo(half, SHIELD.top);
  shape.lineTo(half, SHIELD.shoulder);
  shape.quadraticCurveTo(half, -0.45, 0, SHIELD.point);
  shape.quadraticCurveTo(-half, -0.45, -half, SHIELD.shoulder);
  shape.closePath();
  return shape;
};

/** How far the face swells up across its width, at a point x from the middle. */
const shieldBulge = (x: number) => SHIELD.bulge * (1 - (x / (SHIELD.width / 2)) ** 2);

/**
 * The arms painted on the face: an oxblood field, a gold chevron and three
 * pale towers — then years of it being used as a shield: paint chipped to the
 * wood, scratches, a deep gash, grime at the rim. Canvas top is the shield's top.
 */
const createArmsTexture = () => {
  const W = 512;
  const H = Math.round((W * SHIELD_HEIGHT) / SHIELD.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(61);
  const px = (x: number) => (x / SHIELD.width + 0.5) * W;
  const py = (y: number) => ((SHIELD.top - y) / SHIELD_HEIGHT) * H;

  // Wood under the paint, seen where it has chipped.
  const WOOD = '#6a4a2c';
  ctx.fillStyle = '#6e1a14';
  ctx.fillRect(0, 0, W, H);
  for (let i = 0; i < 4000; i++) {
    ctx.fillStyle = `rgba(${rand() < 0.5 ? '0,0,0' : '255,210,190'},${0.02 + rand() * 0.04})`;
    ctx.fillRect(rand() * W, rand() * H, 1 + rand() * 3, 1 + rand() * 3);
  }

  // The chevron, rising from the lower flanks to a peak above the middle.
  const band = 0.17;
  ctx.fillStyle = '#c29a4a';
  ctx.beginPath();
  ctx.moveTo(px(-0.55), py(-0.38));
  ctx.lineTo(px(0), py(0.2));
  ctx.lineTo(px(0.55), py(-0.38));
  ctx.lineTo(px(0.55), py(-0.38 - band));
  ctx.lineTo(px(0), py(0.2 - band * 1.35));
  ctx.lineTo(px(-0.55), py(-0.38 - band));
  ctx.closePath();
  ctx.fill();
  ctx.strokeStyle = 'rgba(40,10,5,0.6)';
  ctx.lineWidth = 3;
  ctx.stroke();

  // Three towers: two in chief, one in base.
  const tower = (x: number, y: number, s: number) => {
    const cx = px(x);
    const cy = py(y);
    const w = s * W * 0.17;
    const h = w * 1.25;
    ctx.fillStyle = '#d9d2bf';
    ctx.beginPath();
    ctx.moveTo(cx - w / 2, cy + h / 2);
    ctx.lineTo(cx - w / 2, cy - h / 2);
    // Battlements
    const merlons = 3;
    const mw = w / (merlons * 2 - 1);
    for (let m = 0; m < merlons * 2 - 1; m++) {
      const x0 = cx - w / 2 + m * mw;
      const up = m % 2 === 0 ? -h / 2 - mw * 0.9 : -h / 2;
      ctx.lineTo(x0, cy + up);
      ctx.lineTo(x0 + mw, cy + up);
    }
    ctx.lineTo(cx + w / 2, cy - h / 2);
    ctx.lineTo(cx + w / 2, cy + h / 2);
    ctx.closePath();
    ctx.fill();
    ctx.strokeStyle = 'rgba(30,20,10,0.65)';
    ctx.lineWidth = 2.5;
    ctx.stroke();
    // Gate and a window slit
    ctx.fillStyle = 'rgba(30,20,10,0.75)';
    ctx.beginPath();
    ctx.moveTo(cx - w * 0.17, cy + h / 2);
    ctx.lineTo(cx - w * 0.17, cy + h * 0.15);
    ctx.arc(cx, cy + h * 0.15, w * 0.17, Math.PI, 0);
    ctx.lineTo(cx + w * 0.17, cy + h / 2);
    ctx.fill();
    ctx.fillRect(cx - w * 0.04, cy - h * 0.25, w * 0.08, h * 0.2);
  };
  tower(-0.27, 0.36, 1);
  tower(0.27, 0.36, 1);
  tower(0, -0.33, 1.05);

  // Chips down to the wood, crowded toward the rim where blows land.
  for (let i = 0; i < 90; i++) {
    const nearRim = rand() < 0.6;
    const x = nearRim ? (rand() < 0.5 ? rand() * 50 : W - rand() * 50) : rand() * W;
    const y = nearRim && rand() < 0.4 ? rand() * 40 : rand() * H;
    const r = 2 + rand() * (nearRim ? 12 : 6);
    ctx.fillStyle = WOOD;
    ctx.beginPath();
    for (let k = 0; k < 6; k++) {
      const a = (k / 6) * Math.PI * 2 + rand() * 0.6;
      const d = r * (0.5 + rand() * 0.7);
      if (k === 0) ctx.moveTo(x + Math.cos(a) * d, y + Math.sin(a) * d);
      else ctx.lineTo(x + Math.cos(a) * d, y + Math.sin(a) * d);
    }
    ctx.closePath();
    ctx.fill();
  }
  // Scratches.
  for (let i = 0; i < 70; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const a = rand() * Math.PI;
    const len = 10 + rand() * 70;
    ctx.strokeStyle = `rgba(${rand() < 0.5 ? '20,8,4' : '200,170,140'},${0.15 + rand() * 0.25})`;
    ctx.lineWidth = 0.8 + rand();
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + Math.cos(a) * len, y + Math.sin(a) * len);
    ctx.stroke();
  }
  // A deep gash from a blade, across the upper right.
  ctx.lineCap = 'round';
  ctx.strokeStyle = WOOD;
  ctx.lineWidth = 9;
  ctx.beginPath();
  ctx.moveTo(W * 0.56, H * 0.12);
  ctx.lineTo(W * 0.86, H * 0.36);
  ctx.stroke();
  ctx.strokeStyle = 'rgba(15,6,2,0.85)';
  ctx.lineWidth = 3;
  ctx.stroke();

  // Grime and darkening toward the rim.
  const g = ctx.createRadialGradient(W / 2, H * 0.4, W * 0.2, W / 2, H * 0.45, W * 0.8);
  g.addColorStop(0, 'rgba(0,0,0,0)');
  g.addColorStop(1, 'rgba(20,10,4,0.5)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
  return canvasTexture(canvas);
};

/** A soldier's heater shield laid face up, its arms battered, an iron rim round it. */
const Shield = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const arms = useDisposable(createArmsTexture, []);
  const rimTexture = useDisposable(() => createWornSteelTexture(31, '#55565b', false), []);
  const face = useDisposable(() => new THREE.MeshStandardMaterial({ map: arms, roughness: 0.72, metalness: 0.05 }), [arms]);
  const wood = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#4a3220', roughness: 0.9 }), []);
  const iron = useDisposable(
    () => new THREE.MeshStandardMaterial({ map: rimTexture, roughness: 0.55, metalness: 0.8 }),
    [rimTexture],
  );
  useMetalEnv(iron);
  const materials = useMemo(() => [face, wood], [face, wood]);

  const body = useDisposable(() => {
    const g = new THREE.ExtrudeGeometry(shieldOutline(), {
      depth: SHIELD.thickness,
      bevelEnabled: false,
      curveSegments: 24,
    });
    // Its face maps the arms whole, top of the arms at the top of the shield.
    const pos = g.attributes.position;
    const uv = g.attributes.uv;
    for (let i = 0; i < pos.count; i++) {
      uv.setXY(i, pos.getX(i) / SHIELD.width + 0.5, (pos.getY(i) - SHIELD.point) / SHIELD_HEIGHT);
    }
    // Face up on the table, top away from the reader; then swelled across.
    g.rotateX(-Math.PI / 2);
    for (let i = 0; i < pos.count; i++) pos.setY(i, pos.getY(i) + shieldBulge(pos.getX(i)));
    g.computeVertexNormals();
    return g;
  }, []);

  const rim = useDisposable(() => {
    const points = shieldOutline()
      .getSpacedPoints(80)
      .map((p) => new THREE.Vector3(p.x, SHIELD.thickness + shieldBulge(p.x) - 0.005, -p.y));
    return new THREE.TubeGeometry(new THREE.CatmullRomCurve3(points, true), 160, 0.026, 6, true);
  }, []);

  const rivets = useMemo(
    () =>
      shieldOutline()
        .getSpacedPoints(14)
        .slice(0, 14)
        .map((p) => {
          // Just inside the rim.
          const inward = new THREE.Vector2(-p.x, (SHIELD.top + SHIELD.point) / 2 - p.y).normalize().multiplyScalar(0.07);
          const x = p.x + inward.x;
          const y = p.y + inward.y;
          return [x, SHIELD.thickness + shieldBulge(x), -y] as Spot;
        }),
    [],
  );

  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <mesh geometry={body} material={materials} castShadow receiveShadow />
      <mesh geometry={rim} material={iron} castShadow />
      {rivets.map((p, i) => (
        <mesh key={i} position={p} material={iron}>
          <sphereGeometry args={[0.022, 8, 6]} />
        </mesh>
      ))}
    </group>
  );
};

/** Oak staves round a tankard: a darker seam between each, grain running up them. */
const createStaveTexture = () => {
  const W = 512;
  const H = 128;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(71);
  const staves = 12;
  const sw = W / staves;
  for (let i = 0; i < staves; i++) {
    const shade = 0.85 + rand() * 0.3;
    ctx.fillStyle = `rgb(${Math.round(112 * shade)},${Math.round(76 * shade)},${Math.round(44 * shade)})`;
    ctx.fillRect(i * sw, 0, sw, H);
    for (let k = 0; k < 9; k++) {
      ctx.strokeStyle = `rgba(40,22,10,${0.12 + rand() * 0.2})`;
      ctx.lineWidth = 0.6 + rand();
      const x = i * sw + rand() * sw;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.bezierCurveTo(x + (rand() - 0.5) * 6, H * 0.3, x + (rand() - 0.5) * 6, H * 0.7, x + (rand() - 0.5) * 4, H);
      ctx.stroke();
    }
    ctx.fillStyle = 'rgba(25,12,5,0.7)';
    ctx.fillRect(i * sw, 0, 2, H);
  }
  // Dark where hands and ale have soaked it, near the rim and the foot.
  const g = ctx.createLinearGradient(0, 0, 0, H);
  g.addColorStop(0, 'rgba(30,15,5,0.4)');
  g.addColorStop(0.25, 'rgba(30,15,5,0)');
  g.addColorStop(0.8, 'rgba(30,15,5,0)');
  g.addColorStop(1, 'rgba(30,15,5,0.35)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
  return canvasTexture(canvas);
};

const TANKARD = { radiusTop: 0.2, radiusFoot: 0.23, height: 0.5 } as const;

/**
 * Head of foam on the ale: a lumpy cap a little wider than the mouth, run over
 * the rim on one side.
 */
const createFoamGeometry = () => {
  const g = new THREE.SphereGeometry(TANKARD.radiusTop * 1.04, 28, 12, 0, Math.PI * 2, 0, Math.PI / 2);
  const rand = mulberry32(73);
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    const lump = 1 + (rand() - 0.5) * 0.08;
    // Squashed into a low dome, slumping over the rim toward +x.
    const spill = x > 0.08 && y < 0.03 ? -0.05 * (x / TANKARD.radiusTop) : 0;
    pos.setXYZ(i, x * lump, y * 0.35 * lump + spill, z * lump);
  }
  g.computeVertexNormals();
  return g;
};

/** A wooden tankard of dark ale, hooped in iron, a head of foam run over its rim. */
const Tankard = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const staves = useDisposable(createStaveTexture, []);
  const foam = useDisposable(createFoamGeometry, []);
  const iron = useMetal('#3f4044', 0.6, 0.75);
  const handle = useDisposable(() => {
    const r = TANKARD.radiusFoot;
    const curve = new THREE.CubicBezierCurve3(
      new THREE.Vector3(r - 0.01, TANKARD.height * 0.82, 0),
      new THREE.Vector3(r + 0.24, TANKARD.height * 0.86, 0),
      new THREE.Vector3(r + 0.22, TANKARD.height * 0.2, 0),
      new THREE.Vector3(r - 0.01, TANKARD.height * 0.22, 0),
    );
    return new THREE.TubeGeometry(curve, 20, 0.035, 8, false);
  }, []);
  const { radiusTop: rt, radiusFoot: rf, height: h } = TANKARD;
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      {/* A wet ring where it was set down before, and spilled drops */}
      <mesh position={[0.32, 0.003, 0.18]} rotation={[-Math.PI / 2, 0, 0]}>
        <ringGeometry args={[rf * 0.92, rf * 1.04, 32]} />
        <meshStandardMaterial color="#2a1608" transparent opacity={0.35} roughness={0.2} depthWrite={false} />
      </mesh>
      {[[-0.32, 0.12, 0.035], [-0.26, 0.24, 0.02], [0.05, 0.36, 0.028]].map(([x, z, r]) => (
        <mesh key={`${x}${z}`} position={[x, 0.003, z]} rotation={[-Math.PI / 2, 0, 0]}>
          <circleGeometry args={[r, 12]} />
          <meshStandardMaterial color="#3a2008" transparent opacity={0.45} roughness={0.1} depthWrite={false} />
        </mesh>
      ))}
      <mesh position={[0, h / 2, 0]} castShadow>
        <cylinderGeometry args={[rt, rf, h, 28, 1, true]} />
        <meshStandardMaterial map={staves} roughness={0.8} side={THREE.DoubleSide} />
      </mesh>
      <mesh position={[0, 0.01, 0]}>
        <cylinderGeometry args={[rf, rf, 0.02, 28]} />
        <meshStandardMaterial color="#4a3018" roughness={0.9} />
      </mesh>
      {/* Iron hoops near the foot, the middle and the rim */}
      {[0.06, 0.26, 0.45].map((y) => {
        const r = rf + (rt - rf) * (y / h) + 0.006;
        return (
          <mesh key={y} position={[0, y, 0]} rotation={[Math.PI / 2, 0, 0]} material={iron}>
            <torusGeometry args={[r, 0.014, 6, 32]} />
          </mesh>
        );
      })}
      <mesh geometry={handle} castShadow>
        <meshStandardMaterial map={staves} roughness={0.8} />
      </mesh>
      {/* The ale under its head, and the head itself */}
      <mesh position={[0, h - 0.04, 0]} rotation={[-Math.PI / 2, 0, 0]}>
        <circleGeometry args={[rt * 0.97, 24]} />
        <meshStandardMaterial color="#5a2e08" roughness={0.15} />
      </mesh>
      <mesh geometry={foam} position={[0, h - 0.02, 0]} castShadow>
        <meshStandardMaterial color="#efe3c4" roughness={0.95} />
      </mesh>
    </group>
  );
};

/** Set down at a spot on the table, at its own size. */
/* Owner, 2026-12-25: a snack to go with the ale — a turned wooden plate of jerky strips. */

const PLATE = { radius: 0.62, rim: 0.05, height: 0.07 } as const;

/** Slices of dried meat: torn, wavy strips of uneven width, heaped loosely on the plate. */
const JERKY: { x: number; z: number; yaw: number; len: number; width: number; seed: number }[] = [
  { x: -0.2, z: -0.16, yaw: 0.35, len: 0.6, width: 0.15, seed: 1 },
  { x: 0.14, z: -0.22, yaw: -0.5, len: 0.48, width: 0.12, seed: 2 },
  { x: 0.22, z: 0.14, yaw: 1.15, len: 0.44, width: 0.17, seed: 3 },
  { x: -0.16, z: 0.2, yaw: -0.95, len: 0.52, width: 0.13, seed: 4 },
  { x: 0.0, z: 0.02, yaw: 2.3, len: 0.42, width: 0.16, seed: 5 },
  { x: -0.32, z: 0.02, yaw: 1.7, len: 0.32, width: 0.11, seed: 6 },
  { x: 0.3, z: -0.04, yaw: 0.2, len: 0.3, width: 0.12, seed: 7 },
];

/** One strip: a thin slab bent into waves along its length, ragged and tapered at the ends. */
const createJerkyGeometry = (len: number, width: number, seed: number) => {
  const g = new THREE.BoxGeometry(len, 0.035, width, 14, 1, 3);
  const rand = mulberry32(seed * 977);
  const phase = rand() * Math.PI * 2;
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i);
    const y = pos.getY(i);
    const z = pos.getZ(i);
    const u = x / len + 0.5;
    const taper = 0.55 + 0.45 * Math.sin(Math.PI * u);
    const wave = Math.sin(u * Math.PI * 3 + phase) * 0.03 + (rand() - 0.5) * 0.008;
    const ragged = 1 + (rand() - 0.5) * 0.35;
    pos.setXYZ(i, x, y * (0.8 + rand() * 0.5) + wave, z * taper * ragged + Math.sin(u * 7 + phase) * 0.012);
  }
  g.computeVertexNormals();
  return g;
};

/**
 * A slice cut from a round rye loaf: flat at the base, domed on top, the outline
 * a little lumpy, and one corner broken off in a ragged bite. Extruded, so the cut
 * faces take the crumb and the sides the crust (material groups 0 and 1).
 */
const createBreadSliceGeometry = () => {
  const rand = mulberry32(4242);
  const jitter = (v: number) => v + (rand() - 0.5) * 0.018;
  const outline: [number, number][] = [];
  // Base, left to right, nearly flat
  for (let i = 0; i <= 6; i++) outline.push([jitter(-0.3 + i * 0.1), jitter(0)]);
  // Right flank up to where the break starts
  outline.push([jitter(0.32), jitter(0.08)]);
  outline.push([jitter(0.3), 0.15]);
  // The broken corner: a ragged notch bitten out of the upper right
  outline.push([0.24, 0.13], [0.21, 0.17], [0.17, 0.145], [0.15, 0.2], [0.11, 0.185], [0.09, 0.235]);
  // Domed crown back across to the left
  for (let i = 1; i <= 8; i++) {
    const a = (i / 8) * (Math.PI * 0.55);
    outline.push([jitter(0.09 - Math.sin(a) * 0.39), jitter(0.24 + Math.cos(a) * 0.04 - i * 0.012)]);
  }
  outline.push([jitter(-0.31), jitter(0.07)]);
  const shape = new THREE.Shape(outline.map(([x, y]) => new THREE.Vector2(x, y)));
  const g = new THREE.ExtrudeGeometry(shape, {
    depth: 0.07,
    bevelEnabled: true,
    bevelThickness: 0.012,
    bevelSize: 0.012,
    bevelSegments: 2,
    curveSegments: 4,
  });
  // Pock the cut faces a little so the crumb is not glass-flat
  const pos = g.attributes.position;
  for (let i = 0; i < pos.count; i++) {
    const z = pos.getZ(i);
    if (z < 0.005 || z > 0.065) pos.setZ(i, z + (rand() - 0.5) * 0.01);
  }
  g.computeVertexNormals();
  g.center();
  return g;
};

const JerkyStrip = ({ len, width, seed, material }: { len: number; width: number; seed: number; material: THREE.Material }) => {
  const geometry = useDisposable(() => createJerkyGeometry(len, width, seed), [len, width, seed]);
  return <mesh geometry={geometry} material={material} castShadow receiveShadow />;
};

const JerkyPlate = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const wood = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#7a5636', roughness: 0.85 }), []);
  const woodDark = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#4e301b', roughness: 0.9 }), []);
  // Two cuts, darker and lighter, so the heap does not read as one stamped shape.
  const meat = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#3f1a10', roughness: 0.5, metalness: 0.04 }), []);
  const meatPale = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#5c2a18', roughness: 0.55, metalness: 0.03 }), []);
  const crumb = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#c9a06a', roughness: 0.95 }), []);
  const crust = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#5a3215', roughness: 0.8 }), []);
  const handle = useDisposable(() => new THREE.MeshStandardMaterial({ color: '#3a2414', roughness: 0.7 }), []);
  const steel = useMetal('#9a9ea4', 0.35, 0.9);
  const bread = useDisposable(createBreadSliceGeometry, []);
  const { radius: r, rim, height: h } = PLATE;
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      {/* Turned plate: a shallow dish with a raised lip */}
      <mesh position={[0, h / 2, 0]} material={wood} castShadow receiveShadow>
        <cylinderGeometry args={[r, r * 0.9, h, 32]} />
      </mesh>
      <mesh position={[0, h, 0]} rotation={[Math.PI / 2, 0, 0]} material={woodDark} castShadow>
        <torusGeometry args={[r - rim, rim, 8, 32]} />
      </mesh>
      {JERKY.map((j, i) => (
        <group key={i} position={[j.x, h + 0.03 + (i % 3) * 0.022, j.z]} rotation={[0, j.yaw, 0]}>
          <JerkyStrip len={j.len} width={j.width} seed={j.seed} material={i % 2 ? meatPale : meat} />
        </group>
      ))}
      {/* A thick slice of rye, its crust dark, leaning on the heap at the far left, clear of the tankard */}
      <mesh
        geometry={bread}
        material={[crumb, crust]}
        position={[-0.34, h + 0.08, -0.2]}
        rotation={[-Math.PI / 2 - 0.16, 0.12, 0.9]}
        scale={1.15}
        castShadow
        receiveShadow
      />
      {/* A short knife laid across the plate, its handle off the rim */}
      <group position={[0.18, h + 0.09, 0.2]} rotation={[0, -0.65, 0.04]}>
        <mesh position={[-0.12, 0, 0]} material={steel} castShadow>
          <boxGeometry args={[0.5, 0.012, 0.07]} />
        </mesh>
        <mesh position={[-0.39, 0, 0.012]} rotation={[0, Math.PI / 4, 0]} material={steel} castShadow>
          <boxGeometry args={[0.07, 0.012, 0.07]} />
        </mesh>
        <mesh position={[0.3, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={handle} castShadow>
          <cylinderGeometry args={[0.035, 0.04, 0.32, 12]} />
        </mesh>
        <mesh position={[0.135, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={steel}>
          <cylinderGeometry args={[0.045, 0.045, 0.025, 12]} />
        </mesh>
      </group>
    </group>
  );
};

const Placed = ({ at, scale = 1, children }: { at: [number, number]; scale?: number; children: ReactNode }) => (
  <group position={[at[0], 0, at[1]]} scale={scale}>
    {children}
  </group>
);

/**
 * The marks of a campaign drawn over the world's map in red-brown: a marching
 * route in dashes, crosses where battles were fought, a ring round the goal.
 * Its own transparent sheet just over the map, so the map itself stays as the
 * world page draws it. Canvas top is the far edge.
 */
const CAMPAIGN = { width: 9, depth: 4.6 } as const;
const createCampaignTexture = () => {
  const W = 1024;
  const H = Math.round((W * CAMPAIGN.depth) / CAMPAIGN.width);
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(91);
  const ink = 'rgba(128,28,18,0.85)';
  const route: [number, number][] = [
    [0.08, 0.82], [0.22, 0.66], [0.36, 0.7], [0.5, 0.48], [0.63, 0.4], [0.78, 0.22], [0.9, 0.16],
  ];
  ctx.lineCap = 'round';
  ctx.lineJoin = 'round';
  ctx.strokeStyle = ink;
  ctx.lineWidth = 6;
  ctx.setLineDash([22, 16]);
  ctx.beginPath();
  route.forEach(([u, v], i) => (i ? ctx.lineTo(u * W, v * H) : ctx.moveTo(u * W, v * H)));
  ctx.stroke();
  ctx.setLineDash([]);
  // An arrowhead where the march ends.
  const [ax, ay] = route[route.length - 1];
  ctx.fillStyle = ink;
  ctx.beginPath();
  ctx.moveTo(ax * W + 26, ay * H - 10);
  ctx.lineTo(ax * W - 12, ay * H - 18);
  ctx.lineTo(ax * W - 2, ay * H + 16);
  ctx.closePath();
  ctx.fill();
  // Crosses where it came to blows.
  ctx.lineWidth = 7;
  for (const [u, v] of [route[2], route[4]]) {
    const s = 18 + rand() * 6;
    ctx.beginPath();
    ctx.moveTo(u * W - s, v * H - s);
    ctx.lineTo(u * W + s, v * H + s);
    ctx.moveTo(u * W + s, v * H - s);
    ctx.lineTo(u * W - s, v * H + s);
    ctx.stroke();
  }
  // The goal, ringed twice in haste.
  ctx.lineWidth = 5;
  for (let k = 0; k < 2; k++) {
    ctx.beginPath();
    ctx.ellipse(0.9 * W, 0.16 * H, 52 + k * 9, 36 + k * 7, rand() * 0.3, 0, Math.PI * 2);
    ctx.stroke();
  }
  // A few hasty notes along the way.
  ctx.lineWidth = 2.5;
  for (const [u, v] of [route[1], route[3], route[5]]) scrawl(ctx, rand, u * W + 24, u * W + 150, v * H + 40);
  return canvasTexture(canvas);
};

/** Where the route's camp pins stand, as shares of the sheet, matching the route above. */
const CAMPAIGN_PINS: [number, number, string][] = [
  [0.08, 0.82, '#7a1a12'],
  [0.5, 0.48, '#7a1a12'],
  [0.9, 0.16, '#c29a4a'],
];

/** The campaign drawn over the map, and iron pins with little pennants pushed into it. */
const CampaignMarks = ({ center }: { center: [number, number] }) => {
  const texture = useDisposable(createCampaignTexture, []);
  const iron = useMetal('#4a4b50', 0.55);
  return (
    <group position={[center[0], 0, center[1]]}>
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0.004, 0]} raycast={noRaycast} renderOrder={1}>
        <planeGeometry args={[CAMPAIGN.width, CAMPAIGN.depth]} />
        <meshStandardMaterial map={texture} transparent depthWrite={false} roughness={0.9} polygonOffset polygonOffsetFactor={-2} />
      </mesh>
      {CAMPAIGN_PINS.map(([u, v, colour]) => {
        const x = (u - 0.5) * CAMPAIGN.width;
        const z = (v - 0.5) * CAMPAIGN.depth;
        return (
          <group key={`${u}${v}`} position={[x, 0, z]} rotation={[0.12, u * 4, -0.1]}>
            <mesh position={[0, 0.2, 0]} material={iron} castShadow>
              <cylinderGeometry args={[0.012, 0.006, 0.4, 6]} />
            </mesh>
            <mesh position={[0, 0.41, 0]} material={iron}>
              <sphereGeometry args={[0.03, 8, 6]} />
            </mesh>
            <mesh position={[0.09, 0.34, 0]}>
              <planeGeometry args={[0.18, 0.1]} />
              <meshStandardMaterial color={colour} roughness={0.85} side={THREE.DoubleSide} />
            </mesh>
          </group>
        );
      })}
    </group>
  );
};

/*
  Each class's things spread over its own table: placed in table coordinates
  (see tableLayout), clear of the open spread, the candle, the inkwell, the
  pile of other books, the passport, the fastening each book lays out to its
  right as it opens, and the spot kept for the celestial sphere.
*/

const WarriorProps = () => (
  <>
    <CampaignMarks center={[1.6, -5.3]} />
    <WarriorDressing />
    <StandingSword />
    {/* Owner, 2026-12-25: the sword and shield read as small clutter and are gone; the tankard is
        scaled to a real tankard beside the book. */}
    <Placed at={[-5.6, 2.3]} scale={2.8}>
      <Tankard position={[0, 0, 0]} yaw={2.4} />
    </Placed>
    <Placed at={[-6.3, 0.05]} scale={1.9}>
      <JerkyPlate position={[0, 0, 0]} yaw={0.4} />
    </Placed>
  </>
);

/* ===================== Rogue ===================== */

/*
  Money in this world is paper — «марки», printed notes; there are no coins.
  A rogue's takings are a bundle of them, tied with string, and a few loose.
*/

const NOTE = { width: 0.62, depth: 0.3, thickness: 0.007 } as const;
const NOTE_PX = { w: 384, h: 186 } as const;

/** One printed note: a guilloche field, an ornate border, an oval with a tower in it, and its worth. */
const createBanknoteTexture = (worth: number, tint: string, seed: number) => {
  const { w: W, h: H } = NOTE_PX;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(seed);
  ctx.fillStyle = tint;
  ctx.fillRect(0, 0, W, H);
  // The engraved field: fine waves crossing one another.
  ctx.strokeStyle = 'rgba(40,50,35,0.22)';
  ctx.lineWidth = 1;
  for (let k = 0; k < 22; k++) {
    ctx.beginPath();
    for (let x = 0; x <= W; x += 6) {
      const y = H / 2 + Math.sin(x * 0.045 + k * 0.6) * (H * 0.38) * Math.cos(k * 0.3);
      if (x === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  // Border: a double frame with a beaded band between.
  ctx.strokeStyle = 'rgba(30,38,26,0.85)';
  ctx.lineWidth = 3;
  ctx.strokeRect(8, 8, W - 16, H - 16);
  ctx.lineWidth = 1.5;
  ctx.strokeRect(17, 17, W - 34, H - 34);
  ctx.fillStyle = 'rgba(30,38,26,0.6)';
  for (let x = 22; x < W - 20; x += 9) {
    ctx.fillRect(x, 11, 3, 3);
    ctx.fillRect(x, H - 14, 3, 3);
  }
  // The oval vignette, a tower drawn in it.
  const ox = W * 0.68;
  const oy = H / 2;
  ctx.fillStyle = 'rgba(255,250,230,0.35)';
  ctx.beginPath();
  ctx.ellipse(ox, oy, 46, 58, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = 'rgba(30,38,26,0.8)';
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.fillStyle = 'rgba(30,38,26,0.75)';
  ctx.fillRect(ox - 12, oy - 22, 24, 52);
  for (let m = 0; m < 3; m++) ctx.fillRect(ox - 12 + m * 9, oy - 30, 6, 8);
  // Its worth, large, and the word under it.
  ctx.fillStyle = 'rgba(28,34,24,0.9)';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.font = 'bold 54px Georgia, serif';
  ctx.fillText(String(worth), W * 0.28, H * 0.44);
  ctx.font = 'bold 20px Georgia, serif';
  ctx.fillText(worth === 1 ? 'МАРКА' : 'МАРОК', W * 0.28, H * 0.72);
  // Handled: creases and grime.
  for (let i = 0; i < 3; i++) {
    ctx.strokeStyle = `rgba(60,45,25,${0.12 + rand() * 0.12})`;
    ctx.lineWidth = 1.5;
    const x = W * (0.25 + rand() * 0.5);
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x + (rand() - 0.5) * 30, H);
    ctx.stroke();
  }
  const g = ctx.createRadialGradient(W / 2, H / 2, H * 0.3, W / 2, H / 2, W * 0.6);
  g.addColorStop(0, 'rgba(60,40,20,0)');
  g.addColorStop(1, 'rgba(60,40,20,0.3)');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, W, H);
  return canvasTexture(canvas);
};

/** Notes in the bundle: how many, and how askew each lies on the one under it. */
const BUNDLE_NOTES = 14;
/** The loose notes: [x, z, yaw, worth] from the bundle. */
const LOOSE_NOTES: [number, number, number, number][] = [
  [0.66, 0.36, 0.55, 10],
  [0.98, 0.02, -0.35, 50],
  [-0.05, 0.52, 0.18, 10],
];

/** A bundle of paper marks tied crosswise with string, and a few loose notes fanned beside it. */
const Banknotes = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const faces = useMemo(
    () => ({
      10: createBanknoteTexture(10, '#c9c39a', 3),
      50: createBanknoteTexture(50, '#b9c4a6', 7),
    }),
    [],
  );
  const materials = useMemo(() => {
    const edge = new THREE.MeshStandardMaterial({ color: '#cfc7a4', roughness: 0.95 });
    const face = (map: THREE.Texture) => new THREE.MeshStandardMaterial({ map, roughness: 0.9 });
    // Box faces: +x, -x, +y, -y, +z, -z — the note's face up.
    const of = (map: THREE.Texture) => {
      const top = face(map);
      return [edge, edge, top, edge, edge, edge];
    };
    return { edge, ten: of(faces[10]), fifty: of(faces[50]) };
  }, [faces]);
  useEffect(
    () => () => {
      Object.values(faces).forEach((t) => t.dispose());
      materials.edge.dispose();
      materials.ten[2].dispose();
      materials.fifty[2].dispose();
    },
    [faces, materials],
  );
  const bundle = useMemo(() => {
    const rand = mulberry32(13);
    return Array.from({ length: BUNDLE_NOTES }, (_, i) => ({
      position: [(rand() - 0.5) * 0.03, NOTE.thickness * (i + 0.5), (rand() - 0.5) * 0.02] as Spot,
      yaw: (rand() - 0.5) * 0.06,
    }));
  }, []);
  const height = NOTE.thickness * BUNDLE_NOTES;
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      {bundle.map((n, i) => (
        <mesh key={i} position={n.position} rotation={[0, n.yaw, 0]} material={materials.ten} castShadow receiveShadow>
          <boxGeometry args={[NOTE.width, NOTE.thickness, NOTE.depth]} />
        </mesh>
      ))}
      {/* The string, round the bundle both ways and knotted on top */}
      <mesh position={[0, height / 2, 0]}>
        <boxGeometry args={[0.014, height + 0.006, NOTE.depth + 0.008]} />
        <meshStandardMaterial color="#6b4a2a" roughness={0.95} />
      </mesh>
      <mesh position={[0, height / 2, 0]}>
        <boxGeometry args={[NOTE.width + 0.008, height + 0.006, 0.014]} />
        <meshStandardMaterial color="#6b4a2a" roughness={0.95} />
      </mesh>
      <mesh position={[0, height + 0.01, 0]} scale={[1, 0.6, 1]}>
        <sphereGeometry args={[0.022, 8, 6]} />
        <meshStandardMaterial color="#5a3c20" roughness={0.95} />
      </mesh>
      {LOOSE_NOTES.map(([x, z, turn, worth], i) => (
        <mesh
          key={i}
          position={[x, NOTE.thickness * (0.5 + i), z]}
          rotation={[0, turn, 0]}
          material={worth === 50 ? materials.fifty : materials.ten}
          castShadow
          receiveShadow
        >
          <boxGeometry args={[NOTE.width, NOTE.thickness, NOTE.depth]} />
        </mesh>
      ))}
    </group>
  );
};

/** A die's face of bone, with its pips. */
const createDieFace = (value: number) => {
  const { canvas, ctx } = makeCanvas(96, 96);
  ctx.fillStyle = '#e6dcc2';
  ctx.fillRect(0, 0, 96, 96);
  ctx.strokeStyle = 'rgba(90,70,40,0.35)';
  ctx.lineWidth = 6;
  ctx.strokeRect(0, 0, 96, 96);
  const at: Record<number, [number, number][]> = {
    1: [[48, 48]],
    2: [[26, 26], [70, 70]],
    3: [[24, 24], [48, 48], [72, 72]],
    4: [[26, 26], [70, 26], [26, 70], [70, 70]],
    5: [[24, 24], [72, 24], [48, 48], [24, 72], [72, 72]],
    6: [[26, 22], [70, 22], [26, 48], [70, 48], [26, 74], [70, 74]],
  };
  ctx.fillStyle = value === 1 ? '#7a1010' : '#1d1410';
  at[value].forEach(([x, y]) => {
    ctx.beginPath();
    ctx.arc(x, y, value === 1 ? 11 : 8, 0, Math.PI * 2);
    ctx.fill();
  });
  return canvasTexture(canvas);
};

/** Box faces: +x, -x, +y, -y, +z, -z — opposite faces add up to seven. */
const DIE_FACES = [3, 4, 1, 6, 2, 5];

const Dice = ({ position }: { position: Spot }) => {
  const materials = useMemo(
    () => DIE_FACES.map((v) => new THREE.MeshStandardMaterial({ map: createDieFace(v), roughness: 0.55 })),
    [],
  );
  useEffect(
    () => () =>
      materials.forEach((m) => {
        m.map?.dispose();
        m.dispose();
      }),
    [materials],
  );
  const size = 0.19;
  return (
    <group position={position}>
      {/* Rolled: one showing a single pip up, the other turned over on its side */}
      <mesh position={[0, size / 2, 0]} rotation={[0, 0.5, 0]} material={materials} castShadow>
        <boxGeometry args={[size, size, size]} />
      </mesh>
      <mesh position={[0.3, size / 2, 0.12]} rotation={[Math.PI / 2, 1.1, 0]} material={materials} castShadow>
        <boxGeometry args={[size, size, size]} />
      </mesh>
    </group>
  );
};

/** The roll's leather, stitched into pockets across. */
const createPickRollTexture = () => {
  const { canvas, ctx } = makeCanvas(256, 512);
  ctx.fillStyle = '#3a2416';
  ctx.fillRect(0, 0, 256, 512);
  const rand = mulberry32(9);
  for (let i = 0; i < 300; i++) {
    ctx.fillStyle = `rgba(${rand() < 0.5 ? '0,0,0' : '120,80,50'},${0.05 + rand() * 0.08})`;
    ctx.fillRect(rand() * 256, rand() * 512, 2 + rand() * 6, 1 + rand() * 3);
  }
  ctx.strokeStyle = '#b89a6a';
  ctx.lineWidth = 2;
  ctx.setLineDash([7, 6]);
  ctx.strokeRect(10, 10, 236, 492);
  for (let k = 1; k < 6; k++) {
    ctx.beginPath();
    ctx.moveTo(14, 60 + k * 70);
    ctx.lineTo(150, 60 + k * 70);
    ctx.stroke();
  }
  return canvasTexture(canvas);
};

/** A thief's leather roll undone on the table, picks and a tension wrench in its pockets. */
const PickRoll = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const leather = useDisposable(createPickRollTexture, []);
  const steel = useMetal('#a4a6ab', 0.35, 0.9);
  const picks = [
    { z: -0.32, hook: 0.6 },
    { z: -0.18, hook: 1.4 },
    { z: -0.04, hook: 0.2 },
    { z: 0.1, hook: 2.2 },
    { z: 0.24, hook: 0.9 },
  ];
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <mesh position={[0, 0.006, 0]} rotation={[-Math.PI / 2, 0, Math.PI / 2]} receiveShadow>
        <planeGeometry args={[0.7, 1.4]} />
        <meshStandardMaterial map={leather} roughness={0.85} />
      </mesh>
      {/* The rest of the roll, still wound up at one end */}
      <mesh position={[-0.75, 0.07, 0]} rotation={[Math.PI / 2, 0, 0]} castShadow>
        <cylinderGeometry args={[0.07, 0.07, 0.7, 14]} />
        <meshStandardMaterial map={leather} roughness={0.85} />
      </mesh>
      {picks.map((p, i) => (
        <group key={i} position={[0.12, 0.018, p.z]}>
          <mesh rotation={[0, 0, Math.PI / 2]} material={steel}>
            <cylinderGeometry args={[0.008, 0.008, 0.7, 6]} />
          </mesh>
          {/* The handle, and the bent tip */}
          <mesh position={[-0.3, 0, 0]} rotation={[0, 0, Math.PI / 2]} material={steel}>
            <cylinderGeometry args={[0.018, 0.018, 0.16, 8]} />
          </mesh>
          <mesh position={[0.36, 0, 0]} rotation={[Math.PI / 2, 0, p.hook]} material={steel}>
            <torusGeometry args={[0.025, 0.007, 5, 10, Math.PI]} />
          </mesh>
        </group>
      ))}
    </group>
  );
};

/** Outline of a round-bellied flask: base to lip. */
const FLASK_PROFILE: [number, number][] = [
  [0, 0], [0.12, 0.01], [0.2, 0.08], [0.22, 0.18], [0.19, 0.29], [0.1, 0.36], [0.06, 0.4], [0.06, 0.52], [0.075, 0.54],
];

/** A stoppered flask of something green and wrong, a thread of fumes rising from it. */
const PoisonFlask = ({ position }: { position: Spot }) => {
  const profile = useMemo(() => FLASK_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const liquid = useRef<THREE.MeshStandardMaterial>(null);
  useFrame(({ clock }) => {
    if (liquid.current) liquid.current.emissiveIntensity = 0.7 + Math.sin(clock.elapsedTime * 1.7) * 0.2;
  });
  return (
    <group position={position} scale={1.25}>
      <mesh castShadow>
        <latheGeometry args={[profile, 24]} />
        <meshStandardMaterial color="#cfe8c8" roughness={0.08} metalness={0.1} transparent opacity={0.3} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      <mesh position={[0, 0.15, 0]} scale={[1, 0.8, 1]}>
        <sphereGeometry args={[0.18, 20, 14]} />
        <meshStandardMaterial ref={liquid} color="#2f6b1c" emissive="#58d22c" emissiveIntensity={0.7} roughness={0.2} transparent opacity={0.85} />
      </mesh>
      <mesh position={[0, 0.56, 0]}>
        <cylinderGeometry args={[0.065, 0.055, 0.1, 12]} />
        <meshStandardMaterial color="#7b5a36" roughness={0.9} />
      </mesh>
      <pointLight position={[0, 0.2, 0]} color="#6cff3a" intensity={1.1} distance={2} decay={2} />
      <Sparkles raycast={noRaycast} count={6} scale={[0.15, 0.5, 0.15]} position={[0, 0.85, 0]} size={2.5} speed={0.35} color="#8cff5a" opacity={0.6} />
    </group>
  );
};

const RogueProps = () => (
  <>
    {/* On the map's far right (owner, 2026-12-26) */}
    <PoisonFlask position={[3.3, 0, -7.2]} />
    {/* The night's takings, in paper marks */}
    <Banknotes position={[-5.7, 0, 1.55]} yaw={0.3} />
    <Dice position={[-4.0, 0, 3.0]} />
    <PickRoll position={[-5.75, 0, -0.75]} yaw={0.25} />
    <RogueDressing />
  </>
);

/* ===================== Mage ===================== */

/** Slow swirls of light for the inside of the crystal ball. */
const createSwirlTexture = () => {
  const { canvas, ctx } = makeCanvas(256, 128);
  ctx.fillStyle = '#1a1040';
  ctx.fillRect(0, 0, 256, 128);
  const rand = mulberry32(21);
  for (let i = 0; i < 26; i++) {
    const y = rand() * 128;
    ctx.strokeStyle = `rgba(${150 + rand() * 100},${120 + rand() * 80},255,${0.2 + rand() * 0.4})`;
    ctx.lineWidth = 2 + rand() * 6;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.bezierCurveTo(80, y + (rand() - 0.5) * 80, 170, y + (rand() - 0.5) * 80, 256, y);
    ctx.stroke();
  }
  const texture = canvasTexture(canvas);
  texture.wrapS = THREE.RepeatWrapping;
  return texture;
};

const STAND_PROFILE: [number, number][] = [
  [0, 0], [0.3, 0], [0.3, 0.05], [0.18, 0.1], [0.13, 0.2], [0.22, 0.28], [0.2, 0.32], [0, 0.32],
];
const BALL_RADIUS = 0.34;

/** A crystal ball on a bronze stand, slow light turning inside it. */
const CrystalBall = ({ position }: { position: Spot }) => {
  const bronze = useMetal('#8a6a3a', 0.4);
  const swirl = useDisposable(createSwirlTexture, []);
  const profile = useMemo(() => STAND_PROFILE.map(([r, h]) => new THREE.Vector2(r, h)), []);
  const core = useRef<THREE.Mesh>(null);
  const light = useRef<THREE.PointLight>(null);
  useFrame(({ clock }, delta) => {
    if (core.current) {
      core.current.rotation.y += delta * 0.4;
      core.current.rotation.x = Math.sin(clock.elapsedTime * 0.3) * 0.3;
    }
    if (light.current) light.current.intensity = 1.6 + Math.sin(clock.elapsedTime * 1.2) * 0.4;
  });
  const center = 0.32 + BALL_RADIUS - 0.04;
  return (
    <group position={position}>
      <mesh material={bronze} castShadow>
        <latheGeometry args={[profile, 24]} />
      </mesh>
      <mesh ref={core} position={[0, center, 0]}>
        <sphereGeometry args={[BALL_RADIUS * 0.72, 24, 16]} />
        <meshStandardMaterial map={swirl} emissiveMap={swirl} emissive="#ffffff" emissiveIntensity={0.9} transparent opacity={0.9} />
      </mesh>
      <mesh position={[0, center, 0]} castShadow>
        <sphereGeometry args={[BALL_RADIUS, 32, 24]} />
        <meshStandardMaterial color="#d8d4ff" roughness={0.04} metalness={0.15} transparent opacity={0.22} depthWrite={false} />
      </mesh>
      <pointLight ref={light} position={[0, center, 0]} color="#9a7cff" intensity={1.6} distance={2.6} decay={2} />
    </group>
  );
};

/** A chart of the night sky: rings, stars by magnitude, and the lines between them. */
const createStarChartTexture = () => {
  const W = 512;
  const H = 768;
  const { canvas, ctx } = makeCanvas(W, H);
  const rand = mulberry32(33);
  ctx.fillStyle = '#d9c79f';
  ctx.fillRect(0, 0, W, H);
  for (let i = 0; i < 20; i++) {
    const x = rand() * W;
    const y = rand() * H;
    const r = 30 + rand() * 120;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, 'rgba(120,85,40,0.12)');
    g.addColorStop(1, 'rgba(120,85,40,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  const ink = 'rgba(28,30,70,0.85)';
  const cx = W / 2;
  const cy = H * 0.45;
  ctx.strokeStyle = ink;
  ctx.lineWidth = 2;
  [210, 196, 120, 60].forEach((r) => {
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();
  });
  // Twelve houses round the rim.
  ctx.lineWidth = 1.2;
  for (let i = 0; i < 12; i++) {
    const a = (i / 12) * Math.PI * 2;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(a) * 196, cy + Math.sin(a) * 196);
    ctx.lineTo(cx + Math.cos(a) * 210, cy + Math.sin(a) * 210);
    ctx.stroke();
  }
  // Stars, a few joined into figures.
  const stars: [number, number][] = [];
  ctx.fillStyle = ink;
  for (let i = 0; i < 90; i++) {
    const a = rand() * Math.PI * 2;
    const d = Math.sqrt(rand()) * 190;
    const x = cx + Math.cos(a) * d;
    const y = cy + Math.sin(a) * d;
    stars.push([x, y]);
    const s = rand() < 0.15 ? 4 : 1.2 + rand() * 1.5;
    ctx.beginPath();
    ctx.arc(x, y, s, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.lineWidth = 1;
  for (let f = 0; f < 6; f++) {
    ctx.beginPath();
    let [x, y] = stars[Math.floor(rand() * stars.length)];
    ctx.moveTo(x, y);
    for (let k = 0; k < 4; k++) {
      const near = stars
        .filter(([sx, sy]) => Math.hypot(sx - x, sy - y) > 15)
        .sort((p, q) => Math.hypot(p[0] - x, p[1] - y) - Math.hypot(q[0] - x, q[1] - y))[Math.floor(rand() * 3)];
      [x, y] = near;
      ctx.lineTo(x, y);
    }
    ctx.stroke();
  }
  // Notes under the chart, long faded.
  ctx.strokeStyle = 'rgba(28,30,70,0.55)';
  ctx.lineWidth = 1.6;
  for (let y = H * 0.8; y < H - 40; y += 30) scrawl(ctx, rand, 50, W - 50 - rand() * 120, y);
  return canvasTexture(canvas);
};

const CHART = { width: 1.0, depth: 1.5, roll: 0.07 } as const;

/** A star chart, unrolled and held flat, its far end still curled into a roll. */
const StarChart = ({ position, yaw }: { position: Spot; yaw: number }) => {
  const chart = useDisposable(createStarChartTexture, []);
  return (
    <group position={position} rotation={[0, yaw, 0]}>
      <mesh position={[0, 0.006, 0]} rotation={[-Math.PI / 2, 0, 0]} receiveShadow>
        <planeGeometry args={[CHART.width, CHART.depth]} />
        <meshStandardMaterial map={chart} roughness={0.9} />
      </mesh>
      <mesh position={[0, CHART.roll, -CHART.depth / 2 - CHART.roll * 0.6]} rotation={[0, 0, Math.PI / 2]} castShadow>
        <cylinderGeometry args={[CHART.roll, CHART.roll, CHART.width * 1.02, 16]} />
        <meshStandardMaterial color="#cbb88f" roughness={0.9} />
      </mesh>
      {/* A small smooth stone keeping the near end from curling up */}
      <mesh position={[0.28, 0.05, CHART.depth / 2 - 0.15]} scale={[1, 0.55, 0.8]} castShadow>
        <sphereGeometry args={[0.1, 14, 10]} />
        <meshStandardMaterial color="#3d3a48" roughness={0.6} />
      </mesh>
    </group>
  );
};

/** One crystal of the cluster: a six-sided prism with a pointed end, its foot at the origin, pointing up. */
const createCrystalGeometry = () =>
  new THREE.LatheGeometry(
    [
      new THREE.Vector2(0, 0),
      new THREE.Vector2(0.07, 0.02),
      new THREE.Vector2(0.07, 0.3),
      new THREE.Vector2(0, 0.42),
    ],
    6,
  );

/** A cluster of crystals grown from a lump of rock, faintly alight. */
const CrystalCluster = ({ position }: { position: Spot }) => {
  const crystal = useDisposable(createCrystalGeometry, []);
  const glow = useDisposable(
    () =>
      new THREE.MeshStandardMaterial({
        color: '#b9a8ff',
        emissive: '#6a4cff',
        emissiveIntensity: 0.45,
        roughness: 0.15,
        metalness: 0.1,
        transparent: true,
        opacity: 0.85,
        flatShading: true,
      }),
    [],
  );
  useFrame(({ clock }) => {
    glow.emissiveIntensity = 0.45 + Math.sin(clock.elapsedTime * 0.9) * 0.15;
  });
  const crystals = useMemo(() => {
    const rand = mulberry32(41);
    return Array.from({ length: 7 }, (_, i) => {
      const a = (i / 7) * Math.PI * 2 + rand() * 0.4;
      const lean = i === 0 ? 0 : 0.35 + rand() * 0.4;
      return {
        position: [Math.cos(a) * 0.08 * (i ? 1 : 0), 0.08, Math.sin(a) * 0.08 * (i ? 1 : 0)] as Spot,
        // Lean outward from the middle.
        rotation: [Math.sin(a) * lean, 0, -Math.cos(a) * lean] as Spot,
        scale: (i === 0 ? 1.6 : 0.8 + rand() * 0.6) as number,
      };
    });
  }, []);
  return (
    <group position={position}>
      <mesh position={[0, 0.06, 0]} scale={[1.3, 0.5, 1.1]} castShadow>
        <dodecahedronGeometry args={[0.2, 0]} />
        <meshStandardMaterial color="#3a3640" roughness={0.95} />
      </mesh>
      {crystals.map((c, i) => (
        <mesh key={i} geometry={crystal} material={glow} position={c.position} rotation={c.rotation} scale={c.scale} castShadow />
      ))}
    </group>
  );
};

const MageProps = () => (
  <>
    <CrystalBall position={[-2.4, 0, -4.8]} />
    {/* Clear of the ritual circle in front of it (owner, 2026-12-26) */}
    <StarChart position={[-5.6, 0, 0.15]} yaw={0.3} />
    <CrystalCluster position={[2.7, 0, -6.1]} />
    {/* The small cluster stands at the heart of the ritual circle (owner, 2026-12-26) */}
    <Placed at={[-6.1, 3.0]} scale={0.75}>
      <CrystalCluster position={[0, 0, 0]} />
    </Placed>
    <MageDressing />
  </>
);

/* DB class ids: 1=Warrior, 2=Rogue, 3=Mage */
const PROPS: Record<number, () => JSX.Element> = {
  1: WarriorProps,
  2: RogueProps,
  3: MageProps,
};

/** The things of the class whose table this is — only that class's, nothing of the other two is built. */
const ClassProps = ({ classId }: { classId: number }) => {
  const Props = PROPS[classId];
  return Props ? <Props /> : null;
};

export default ClassProps;
