import { useEffect, useMemo, useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import { Sparkles } from '@react-three/drei';
import * as THREE from 'three';
import {
  createFlameTexture,
  createSoftSpotTexture,
  createTableWoodTexture,
  makeRectCanvas,
  mulberry32,
  toTexture,
} from '../../pages/BattlePage/Arena3D/textures';
import ClassCandle, { HurricaneLamp, MageWisp } from './ClassCandle';
import ClassProps from './ClassProps';
import Inkwell from './Inkwell';
import TableMap from './TableMap';
import { noRaycast, useDisposable } from './bookParts';
import type { MapMarks } from './worldMap';
import type { QuillStroke } from './quillStroke';
import {
  CANDLE_SPOT,
  INKWELL_SPOT,
  MAP_SPOT,
  ROSE_SPOT,
  STACK_SPOT,
  TABLE_MOODS,
  TABLE_TOP,
  type TableMood,
  type TableSpot,
} from './tableLayout';

/*
  The table of one class, everything on it but the books and the passport: the
  wood, the room round it glimpsed past its edges, the light, the map, and the
  class's candle, inkwell and keepsakes. Only this class's things are built.
*/

/** Mage and warrior keep a second candle off the far right, beyond the inkwell (warrior: owner, 2026-12-25). */
// Warrior (owner, 2026-12-25): on the map's far right corner, lighting the campaign; clear of the rolled curl.
const SECOND_CANDLE: TableSpot = [5.6, -7.3];
const HAS_SECOND_CANDLE = new Set([1, 3]);
/** The warrior's camp lamp: on the map, in the middle of its far side. */
const MAP_LIGHT_SPOT: TableSpot = [-0.6, -7.5];
/**
 * Where each class's own light stands (owner, 2026-12-26, making room for the
 * celestial sphere): the warrior's candle out to the left, the mage's floating
 * candles up behind the owl at the table's far edge, the rogue's hurricane
 * lamp on the map in the middle of its far side.
 */
const LIGHT_SPOTS: Record<number, TableSpot> = {
  // Clear of the map's rolled end, by the sword (owner, 2026-12-26).
  1: [-8.3, -3.8],
  2: [0.4, -7.4],
  3: [-8.2, -6.7],
};
const lightSpotOf = (classId: number): TableSpot => LIGHT_SPOTS[classId] ?? CANDLE_SPOT;
/** Whether a spot on the table lies on the map, where a candle drips wax onto it. */
const isOnMap = ([x, z]: TableSpot) =>
  Math.abs(x) < MAP_SPOT.width / 2 && Math.abs(z - MAP_SPOT.centerZ) < MAP_SPOT.depth / 2;

/**
 * Bleached ash for the mage's table, aged (owner, 2026-12-26: «слишком идеальный»): near-white
 * planks with a silver-grey grain, but spalted — black zone lines wandering through the wood —
 * with dark heartwood streaks, grime worked into the grain, scorches, old stains, scratches and
 * gouges. A matching bump map gives the grain, seams and cuts their relief.
 * Same layout as the oak (five planks to the tile) so it repeats the same way.
 */
const createPaleWood = () => {
  const rand = mulberry32(13);
  const size = 1024;
  const { canvas, ctx } = makeRectCanvas(size, size);
  const { canvas: bumpCanvas, ctx: bump } = makeRectCanvas(size, size);
  bump.fillStyle = 'rgb(140,140,140)';
  bump.fillRect(0, 0, size, size);
  const planks = 5;
  const plankH = size / planks;
  /** A wavy line along the plank, drawn the same on the colour and the relief. */
  const wave = (target: CanvasRenderingContext2D, gy: number, amp: number, freq: number, phase: number) => {
    target.beginPath();
    for (let x = 0; x <= size; x += 8) {
      const y = gy + Math.sin(x * freq + phase) * amp;
      if (x === 0) target.moveTo(x, y);
      else target.lineTo(x, y);
    }
    target.stroke();
  };

  for (let p = 0; p < planks; p++) {
    const y0 = p * plankH;
    const tone = 212 + Math.floor(rand() * 18);
    ctx.fillStyle = `rgb(${tone},${tone - 6},${tone - 16})`;
    ctx.fillRect(0, y0, size, plankH);
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, y0, size, plankH);
    ctx.clip();
    bump.save();
    bump.beginPath();
    bump.rect(0, y0, size, plankH);
    bump.clip();

    // Heartwood: one or two broad dark streaks running with the grain.
    for (let s = 0; s < 1 + Math.floor(rand() * 2); s++) {
      const gy = y0 + rand() * plankH;
      ctx.strokeStyle = `rgba(70,55,45,${0.12 + rand() * 0.14})`;
      ctx.lineWidth = 14 + rand() * 30;
      wave(ctx, gy, 4 + rand() * 8, 0.003 + rand() * 0.004, rand() * 100);
    }

    // Grain, coloured and grooved.
    const phase = rand() * 100;
    for (let g = 0; g < 90; g++) {
      const gy = y0 + rand() * plankH;
      const amp = 2 + rand() * 6;
      const freq = 0.004 + rand() * 0.01;
      const dark = rand() > 0.35;
      ctx.strokeStyle = dark ? `rgba(60,52,48,${0.1 + rand() * 0.22})` : `rgba(255,252,245,${0.2 + rand() * 0.2})`;
      ctx.lineWidth = 0.6 + rand() * 1.6;
      wave(ctx, gy, amp, freq, phase + g);
      if (dark) {
        bump.strokeStyle = `rgba(60,60,60,${0.25 + rand() * 0.35})`;
        bump.lineWidth = ctx.lineWidth + 0.5;
        wave(bump, gy, amp, freq, phase + g);
      }
    }

    // Spalting: thin black zone lines meandering across the plank, now and then closing on themselves.
    for (let s = 0; s < 3 + Math.floor(rand() * 3); s++) {
      let x = rand() * size;
      let y = y0 + rand() * plankH;
      let a = (rand() - 0.5) * 0.8 + (rand() < 0.5 ? 0 : Math.PI);
      ctx.strokeStyle = `rgba(12,10,12,${0.45 + rand() * 0.4})`;
      ctx.lineWidth = 0.8 + rand() * 1.6;
      ctx.beginPath();
      ctx.moveTo(x, y);
      const steps = 40 + Math.floor(rand() * 80);
      for (let k = 0; k < steps; k++) {
        a += (rand() - 0.5) * 0.7;
        x += Math.cos(a) * 6;
        y += Math.sin(a) * 3;
        ctx.lineTo(x, y);
      }
      ctx.stroke();
      // A grey wash beside the line, as the stain bleeds into the wood.
      ctx.strokeStyle = 'rgba(80,75,80,0.08)';
      ctx.lineWidth = 10;
      ctx.stroke();
    }

    // Knots, darker than on clean ash, with a ring round them.
    for (let k = 0; k < 1 + Math.floor(rand() * 2); k++) {
      const kx = rand() * size;
      const ky = y0 + plankH * (0.25 + rand() * 0.5);
      const r = 10 + rand() * 12;
      const knot = ctx.createRadialGradient(kx, ky, 0, kx, ky, r * 2.2);
      knot.addColorStop(0, 'rgba(35,25,20,0.8)');
      knot.addColorStop(0.4, 'rgba(70,55,45,0.45)');
      knot.addColorStop(1, 'rgba(70,55,45,0)');
      ctx.fillStyle = knot;
      ctx.fillRect(kx - r * 3, ky - r * 3, r * 6, r * 6);
      bump.fillStyle = 'rgba(70,70,70,0.6)';
      bump.beginPath();
      bump.ellipse(kx, ky, r * 1.3, r * 0.8, 0, 0, Math.PI * 2);
      bump.fill();
    }
    ctx.restore();
    bump.restore();

    // The seam between planks: dark, grimy and sunk.
    ctx.fillStyle = 'rgba(25,22,24,0.75)';
    ctx.fillRect(0, y0, size, 3);
    const grime = ctx.createLinearGradient(0, y0, 0, y0 + 16);
    grime.addColorStop(0, 'rgba(40,35,35,0.35)');
    grime.addColorStop(1, 'rgba(40,35,35,0)');
    ctx.fillStyle = grime;
    ctx.fillRect(0, y0 + 3, size, 16);
    bump.fillStyle = 'rgb(20,20,20)';
    bump.fillRect(0, y0, size, 4);
  }

  // Grime and wear: grey patches rubbed into the grain.
  for (let i = 0; i < 18; i++) {
    const x = rand() * size;
    const y = rand() * size;
    const r = 30 + rand() * 110;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, `rgba(45,40,42,${0.1 + rand() * 0.18})`);
    g.addColorStop(1, 'rgba(45,40,42,0)');
    ctx.fillStyle = g;
    ctx.fillRect(x - r, y - r, r * 2, r * 2);
  }
  // Scorches where something burnt too hot was set down, and black spatters of a spilt reagent.
  for (let i = 0; i < 4; i++) {
    const x = rand() * size;
    const y = rand() * size;
    const r = 12 + rand() * 24;
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, 'rgba(8,6,6,0.85)');
    g.addColorStop(0.5, 'rgba(40,30,25,0.5)');
    g.addColorStop(1, 'rgba(60,45,35,0)');
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.ellipse(x, y, r * (1 + rand() * 0.7), r, rand() * Math.PI, 0, Math.PI * 2);
    ctx.fill();
    bump.fillStyle = 'rgba(90,90,90,0.5)';
    bump.beginPath();
    bump.arc(x, y, r * 0.6, 0, Math.PI * 2);
    bump.fill();
  }
  for (let i = 0; i < 5; i++) {
    const x = rand() * size;
    const y = rand() * size;
    ctx.fillStyle = 'rgba(15,12,18,0.7)';
    for (let k = 0; k < 10; k++) {
      ctx.beginPath();
      ctx.arc(x + (rand() - 0.5) * 70, y + (rand() - 0.5) * 50, 1 + rand() * 5, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  // Scratches and gouges, dark in the cut with a pale burr beside; cut into the relief too.
  for (let i = 0; i < 110; i++) {
    const x = rand() * size;
    const y = rand() * size;
    // Mostly with the grain, as tools are drawn along a plank; short, now and then a long one.
    const a = rand() < 0.6 ? (rand() - 0.5) * 0.5 : rand() * Math.PI;
    const len = 6 + rand() * (rand() < 0.12 ? 70 : 24);
    const dx = Math.cos(a) * len;
    const dy = Math.sin(a) * len;
    const width = 0.6 + rand() * (rand() < 0.12 ? 2 : 0.8);
    ctx.strokeStyle = `rgba(20,16,18,${0.22 + rand() * 0.3})`;
    ctx.lineWidth = width;
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineTo(x + dx, y + dy);
    ctx.stroke();
    ctx.strokeStyle = 'rgba(255,255,250,0.35)';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(x + 1.5, y + 1.5);
    ctx.lineTo(x + dx + 1.5, y + dy + 1.5);
    ctx.stroke();
    bump.strokeStyle = 'rgb(70,70,70)';
    bump.lineWidth = width + 1;
    bump.beginPath();
    bump.moveTo(x, y);
    bump.lineTo(x + dx, y + dy);
    bump.stroke();
  }

  const map = toTexture(canvas);
  const relief = toTexture(bumpCanvas, false);
  for (const tex of [map, relief]) {
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = THREE.RepeatWrapping;
  }
  return { map, bump: relief };
};

/** Radius of the room round the table and how high its wall goes, world units. */
const ROOM = { radius: 17, height: 13, floorY: -3.2 } as const;

/** The wall behind the table, drawn per room: tent canvas, tavern planks, tower stone. */
const createRoomTexture = (room: TableMood['room']) => {
  if (room === 'tavern') {
    const wood = createTableWoodTexture();
    wood.repeat.set(6, 3);
    return wood;
  }
  const W = 1024;
  const H = 512;
  const { canvas, ctx } = makeRectCanvas(W, H);
  const rand = mulberry32(room === 'tent' ? 57 : 59);
  if (room === 'tent') {
    // Weathered canvas (owner, 2026-12-26: should read as cloth, not planks): a fine weave,
    // soft folds where it sags between the poles, stitched seams far apart, water stains low down.
    ctx.fillStyle = '#5e4a32';
    ctx.fillRect(0, 0, W, H);
    for (let y = 0; y < H; y += 3) {
      ctx.fillStyle = `rgba(0,0,0,${0.05 + rand() * 0.05})`;
      ctx.fillRect(0, y, W, 1);
    }
    for (let x = 0; x < W; x += 3) {
      ctx.fillStyle = `rgba(255,225,180,${0.03 + rand() * 0.04})`;
      ctx.fillRect(x, 0, 1, H);
    }
    for (let i = 0; i < 4000; i++) {
      ctx.fillStyle = `rgba(${rand() < 0.5 ? '0,0,0' : '255,230,190'},${0.03 + rand() * 0.05})`;
      ctx.fillRect(rand() * W, rand() * H, 1 + rand() * 3, 1);
    }
    // Folds: soft light and shade running down the cloth, irregular in width.
    let fx = 0;
    while (fx < W) {
      const fw = 60 + rand() * 120;
      const g = ctx.createLinearGradient(fx, 0, fx + fw, 0);
      g.addColorStop(0, 'rgba(0,0,0,0.28)');
      g.addColorStop(0.45, 'rgba(255,220,170,0.08)');
      g.addColorStop(1, 'rgba(0,0,0,0.28)');
      ctx.fillStyle = g;
      ctx.fillRect(fx, 0, fw, H);
      fx += fw;
    }
    // Two seams per tile, a doubled row of stitches.
    for (const x of [W * 0.25, W * 0.75]) {
      ctx.fillStyle = 'rgba(25,16,8,0.35)';
      ctx.fillRect(x, 0, 3, H);
      ctx.strokeStyle = 'rgba(200,170,120,0.3)';
      ctx.lineWidth = 1.5;
      ctx.setLineDash([5, 7]);
      for (const off of [-5, 8]) {
        ctx.beginPath();
        ctx.moveTo(x + off, 0);
        ctx.lineTo(x + off, H);
        ctx.stroke();
      }
      ctx.setLineDash([]);
    }
    const g = ctx.createLinearGradient(0, H * 0.6, 0, H);
    g.addColorStop(0, 'rgba(30,18,8,0)');
    g.addColorStop(1, 'rgba(30,18,8,0.6)');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, W, H);
  } else {
    // Dressed stone in courses, the mortar dark between.
    ctx.fillStyle = '#16161f';
    ctx.fillRect(0, 0, W, H);
    const course = 64;
    for (let row = 0; row * course < H; row++) {
      let x = row % 2 ? -60 : 0;
      while (x < W) {
        const w = 90 + rand() * 80;
        const shade = 34 + Math.floor(rand() * 16);
        ctx.fillStyle = `rgb(${shade},${shade},${shade + 12})`;
        ctx.fillRect(x + 3, row * course + 3, w - 6, course - 6);
        x += w;
      }
    }
  }
  const tex = toTexture(canvas);
  tex.wrapS = THREE.RepeatWrapping;
  tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(room === 'tent' ? 5 : 6, 2);
  return tex;
};

/** The far half of the room, its inside turned to the table; the near half would stand between it and the camera. */
const WALL_START = Math.PI / 2;
const WALL_LENGTH = Math.PI;

/** A point round the room: its angle as the wall is laid out, its distance from the room's centre. */
const roomPoint = (angle: number, r: number, y: number, centreZ: number): [number, number, number] => [
  Math.sin(angle) * r,
  y,
  centreZ + Math.cos(angle) * r,
];

/** The night beyond the tent's open entrance: dark sky, a few stars, the black line of a wood. */
const createNightOutsideTexture = () => {
  const W = 1024;
  const H = 512;
  const { canvas, ctx } = makeRectCanvas(W, H);
  const rand = mulberry32(61);
  const sky = ctx.createLinearGradient(0, 0, 0, H);
  sky.addColorStop(0, '#04060c');
  sky.addColorStop(0.75, '#0d1220');
  sky.addColorStop(1, '#1a130c');
  ctx.fillStyle = sky;
  ctx.fillRect(0, 0, W, H);
  for (let i = 0; i < 160; i++) {
    ctx.fillStyle = `rgba(220,225,255,${0.2 + rand() * 0.6})`;
    ctx.fillRect(rand() * W, rand() * H * 0.6, 1.5, 1.5);
  }
  // Treetops against the sky.
  ctx.fillStyle = '#020302';
  ctx.beginPath();
  ctx.moveTo(0, H);
  for (let x = 0; x <= W; x += 14) ctx.lineTo(x, H * 0.62 - rand() * 70 - (x % 56 === 0 ? 40 : 0));
  ctx.lineTo(W, H);
  ctx.fill();
  const tex = toTexture(canvas);
  return tex;
};

/** Logs crossed in a ring of stones, burning: tongues of flame, a glow, sparks going up. */
const Campfire = ({ position, flame, glow }: { position: [number, number, number]; flame: THREE.Texture; glow: THREE.Texture }) => {
  const tongues = useRef<THREE.Group>(null);
  const rand = useMemo(() => mulberry32(83), []);
  const logs = useMemo(() => Array.from({ length: 5 }, (_, k) => ({ yaw: (k / 5) * Math.PI * 2 + rand() * 0.4, tilt: 0.35 + rand() * 0.2 })), [rand]);
  const stones = useMemo(() => Array.from({ length: 11 }, (_, k) => ({ a: (k / 11) * Math.PI * 2, s: 0.22 + rand() * 0.12 })), [rand]);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    tongues.current?.children.forEach((c, i) => {
      const f = 1 + Math.sin(t * (7 + i) + i * 2) * 0.15 + Math.sin(t * 13.1 + i) * 0.08;
      c.scale.set((0.9 + i * 0.1) * (2 - f), (1.6 + (i % 2) * 0.5) * f, 1);
    });
  });
  return (
    <group position={position}>
      {logs.map((l, i) => (
        <mesh key={i} position={[Math.cos(l.yaw) * 0.35, 0.25, Math.sin(l.yaw) * 0.35]} rotation={[0, -l.yaw, Math.PI / 2 - l.tilt]} castShadow>
          <cylinderGeometry args={[0.09, 0.11, 1.1, 8]} />
          <meshStandardMaterial color="#2a1a0e" roughness={1} emissive="#ff5a10" emissiveIntensity={0.15} />
        </mesh>
      ))}
      {stones.map((s, i) => (
        <mesh key={i} position={[Math.cos(s.a) * 0.95, s.s * 0.4, Math.sin(s.a) * 0.95]} scale={[s.s, s.s * 0.7, s.s]}>
          <dodecahedronGeometry args={[1, 0]} />
          <meshStandardMaterial color="#3a3530" roughness={1} />
        </mesh>
      ))}
      <group ref={tongues} position={[0, 0.9, 0]}>
        {[0, 1, 2, 3].map((i) => (
          <sprite key={i} raycast={noRaycast} position={[(i - 1.5) * 0.18, (i % 2) * 0.15, 0]}>
            <spriteMaterial map={flame} color={i % 2 ? '#ffb040' : '#ff7a20'} transparent depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
          </sprite>
        ))}
      </group>
      <sprite raycast={noRaycast} position={[0, 0.8, 0]} scale={[5, 5, 1]}>
        <spriteMaterial map={glow} color="#ff7a2a" transparent opacity={0.5} depthWrite={false} blending={THREE.AdditiveBlending} toneMapped={false} />
      </sprite>
      <Sparkles raycast={noRaycast} count={24} scale={[1.6, 4, 1.6]} position={[0, 2.4, 0]} size={3} speed={1.2} color="#ffb060" />
    </group>
  );
};

const Room = ({ mood, flame, glow }: { mood: TableMood; flame: THREE.Texture; glow: THREE.Texture }) => {
  const wall = useDisposable(() => createRoomTexture(mood.room), [mood.room]);
  const night = useDisposable(createNightOutsideTexture, []);
  const centreZ = (TABLE_TOP.back + TABLE_TOP.front) / 2;
  const door = mood.entrance;
  // The wall in one piece, or in two either side of the entrance.
  const pieces: [number, number][] = door
    ? [
        [WALL_START, door.angle - door.width / 2 - WALL_START],
        [door.angle + door.width / 2, WALL_START + WALL_LENGTH - (door.angle + door.width / 2)],
      ]
    : [[WALL_START, WALL_LENGTH]];
  return (
    <>
      <group position={[0, 0, centreZ]}>
        {pieces.map(([start, length]) => (
          <mesh key={start} raycast={noRaycast} position={[0, ROOM.floorY + ROOM.height / 2, 0]}>
            <cylinderGeometry args={[ROOM.radius, ROOM.radius, ROOM.height, Math.max(4, Math.round((48 * length) / Math.PI)), 1, true, start, length]} />
            <meshStandardMaterial map={wall} side={THREE.BackSide} roughness={1} metalness={0} />
          </mesh>
        ))}
        <mesh raycast={noRaycast} rotation={[-Math.PI / 2, 0, 0]} position={[0, ROOM.floorY, 0]}>
          <circleGeometry args={[ROOM.radius, 48]} />
          <meshStandardMaterial color={mood.floor} roughness={1} />
        </mesh>
      </group>
      {door && (
        <>
          {/* The flaps, pulled back either side of the way out */}
          {[-1, 1].map((s) => {
            const a = door.angle + (s * door.width) / 2;
            const p = roomPoint(a, ROOM.radius - 0.6, ROOM.floorY + ROOM.height * 0.3, centreZ);
            return (
              <mesh key={s} raycast={noRaycast} position={p} rotation={[0, a + Math.PI + s * 0.7, s * 0.08]}>
                <planeGeometry args={[1.6, ROOM.height * 0.62]} />
                <meshStandardMaterial map={wall} side={THREE.DoubleSide} roughness={1} />
              </mesh>
            );
          })}
          {/* Outside: the ground, the night, and the fire */}
          <mesh raycast={noRaycast} rotation={[-Math.PI / 2, 0, 0]} position={roomPoint(door.angle, ROOM.radius + 5, ROOM.floorY - 0.01, centreZ)}>
            <circleGeometry args={[8, 24]} />
            <meshStandardMaterial color="#14100b" roughness={1} />
          </mesh>
          <mesh raycast={noRaycast} position={[0, ROOM.floorY + 7, centreZ]}>
            <cylinderGeometry args={[ROOM.radius + 12, ROOM.radius + 12, 16, 16, 1, true, door.angle - 0.4, 0.8]} />
            <meshBasicMaterial map={night} side={THREE.BackSide} toneMapped={false} />
          </mesh>
          <Campfire position={roomPoint(door.angle, ROOM.radius + 2.2, ROOM.floorY, centreZ)} flame={flame} glow={glow} />
        </>
      )}
    </>
  );
};

/** The fire outside the tent: a warm light from off the table, never quite steady. */
const FireLight = ({ fire }: { fire: NonNullable<TableMood['fire']> }) => {
  const light = useRef<THREE.PointLight>(null);
  useFrame(({ clock }) => {
    const t = clock.elapsedTime;
    const flick = 0.85 + Math.sin(t * 3.1) * 0.06 + Math.sin(t * 7.7) * 0.05 + Math.sin(t * 13.3) * 0.03;
    if (light.current) light.current.intensity = fire.intensity * flick;
  });
  return <pointLight ref={light} position={fire.position} color={fire.color} distance={34} decay={1.2} />;
};

interface ClassTableProps {
  classId: number;
  /** The node the quill is writing, if it is. */
  stroke: QuillStroke | null;
  /** «Облегчённая графика»: no drifting motes, no second candle. */
  lowGraphics: boolean;
}

const ClassTable = ({ classId, stroke, lowGraphics }: ClassTableProps) => {
  const mood = TABLE_MOODS[classId] ?? TABLE_MOODS[1];
  // The oak has no relief of its own; the mage's aged ash comes with a bump map.
  const { wood, woodBump } = useMemo(() => {
    const { map, bump } = mood.wood.pale ? createPaleWood() : { map: createTableWoodTexture(), bump: null };
    // The ash is drawn once across the whole top: its spalting and cuts would show a seam if tiled.
    for (const tex of [map, bump]) tex?.repeat.set(mood.wood.pale ? 1 : 1.1, mood.wood.pale ? 1 : 0.95);
    return { wood: map, woodBump: bump };
  }, [classId]);
  const flame = useMemo(createFlameTexture, []);
  const glow = useMemo(createSoftSpotTexture, []);
  useEffect(
    () => () => {
      wood.dispose();
      woodBump?.dispose();
      flame.dispose();
      glow.dispose();
    },
    [wood, woodBump, flame, glow],
  );
  const woodColour = useMemo(() => new THREE.Color().setRGB(...mood.wood.tint), [mood]);

  // What stands on the map leaves its mark there; map coordinates are from its centre.
  const marks = useMemo<MapMarks>(() => {
    const onMap = ([x, z]: TableSpot): [number, number] => [x, z - MAP_SPOT.centerZ];
    return {
      roses: [onMap(ROSE_SPOT)],
      inkSpots: [onMap(INKWELL_SPOT)],
      // A lamp drips nothing; a candle off the map drips onto the table, not the map.
      waxSpots: [...(classId === 2 || !isOnMap(lightSpotOf(classId)) ? [] : [onMap(lightSpotOf(classId))]), ...(HAS_SECOND_CANDLE.has(classId) ? [onMap(SECOND_CANDLE)] : [])],
    };
  }, [classId]);

  const width = TABLE_TOP.right - TABLE_TOP.left;
  const depth = TABLE_TOP.front - TABLE_TOP.back;

  return (
    <group>
      <ambientLight color={mood.ambient.color} intensity={mood.ambient.intensity} />
      <hemisphereLight args={[mood.hemisphere.sky, mood.hemisphere.ground, mood.hemisphere.intensity]} />
      <directionalLight position={mood.key.position} intensity={mood.key.intensity} color={mood.key.color} />
      {mood.fire && <FireLight fire={mood.fire} />}
      {/* A little of the room's light on the pile, so the books in it can be told apart */}
      <pointLight position={[STACK_SPOT[0] - 1, 3, STACK_SPOT[1] + 2]} color={mood.ambient.color} intensity={6} distance={7} decay={1.5} />

      {/* The table top, just under the map, so nothing laid on it fights with the wood */}
      <mesh
        position={[(TABLE_TOP.left + TABLE_TOP.right) / 2, -0.01 - TABLE_TOP.thickness / 2, (TABLE_TOP.back + TABLE_TOP.front) / 2]}
        receiveShadow
      >
        <boxGeometry args={[width, TABLE_TOP.thickness, depth]} />
        <meshStandardMaterial
          map={wood}
          bumpMap={woodBump}
          bumpScale={woodBump ? 1.2 : 0}
          color={woodColour}
          roughness={mood.wood.roughness}
          metalness={0.02}
        />
      </mesh>
      <Room mood={mood} flame={flame} glow={glow} />

      <TableMap width={MAP_SPOT.width} depth={MAP_SPOT.depth} centerZ={MAP_SPOT.centerZ} marks={marks} nearCurl={false} />

      <ClassCandle classId={classId} position={[lightSpotOf(classId)[0], 0, lightSpotOf(classId)[1]]} seed={1} flame={flame} glow={glow} />
      {/* Light over the middle of the map, which the candles left dim (owner, 2026-12-26) */}
      {classId === 1 && <HurricaneLamp position={[MAP_LIGHT_SPOT[0], 0, MAP_LIGHT_SPOT[1]]} seed={3} flame={flame} glow={glow} power={0.7} />}
      {classId === 3 && <MageWisp position={[0.4, 0, MAP_SPOT.centerZ + 0.6]} glow={glow} seed={4} />}
      {HAS_SECOND_CANDLE.has(classId) && !lowGraphics && (
        <ClassCandle classId={classId} position={[SECOND_CANDLE[0], 0, SECOND_CANDLE[1]]} seed={2} flame={flame} glow={glow} single />
      )}
      <Inkwell classId={classId} position={[INKWELL_SPOT[0], 0, INKWELL_SPOT[1]]} seed={1} stroke={stroke} />
      <ClassProps classId={classId} />

      {!lowGraphics && (
        <Sparkles
          raycast={noRaycast}
          count={mood.dust.count}
          scale={[width, 4, depth]}
          position={[0, 2, (TABLE_TOP.back + TABLE_TOP.front) / 2]}
          size={2.2}
          speed={mood.dust.speed}
          opacity={mood.dust.opacity}
          color={mood.dust.color}
        />
      )}
    </group>
  );
};

export default ClassTable;

/** The colour the room fades into, for the canvas background and the fog. */
export const backgroundOf = (classId: number) => (TABLE_MOODS[classId] ?? TABLE_MOODS[1]).background;
