import { DEFAULT_FORM, FORMS } from './bookParts';

/*
  One table per class. The player sits at their own class's table: the book in
  front of them lies at the origin, the others wait in a pile off to the right,
  and the class's light, candle, inkwell and keepsakes are spread round the
  rest of the table. Every spot here is in table coordinates: x to the right,
  z toward the reader, the open spread covering x ±3.2, z ±2.2.
*/

/** A spot on the table: [x, z]. */
export type TableSpot = [number, number];

/** DB class ids: 1=Warrior, 2=Rogue, 3=Mage. */
export const CLASS_BY_KEY: Record<string, number> = { warrior: 1, rogue: 2, mage: 3 };

/** «Книга воина / плута / мага». */
export const CLASS_GENITIVE: Record<number, string> = { 1: 'воина', 2: 'плута', 3: 'мага' };

/** The class's candle: off the far left corner of the open spread, lighting the pages from the side. */
export const CANDLE_SPOT: TableSpot = [-4.6, -3.0];
/** The class's inkwell: off the far right corner, matching the candle. */
export const INKWELL_SPOT: TableSpot = [3.95, -2.95];
/** The pile of the other classes' books: to the right of the book, spines toward the reader, clear of the rogue's flap that unfolds up to x = 4.7. */
export const STACK_SPOT: TableSpot = [7.1, 0.55];
/**
 * Where the celestial sphere of perks stands on each class's table (owner,
 * 2026-12-26: each table its own place). It is tall, so always toward the back
 * or a side, never in front where it would hide the books. Nothing may be
 * placed within SPHERE_ROOM of its foot.
 */
// Owner, 2026-12-26: where each class's own light stood (the light moved aside for it).
const SPHERE_SPOTS: Record<number, TableSpot> = {
  1: [-4.6, -3.0],
  2: [-5.3, -4.4],
  3: [-4.6, -3.0],
};
export const sphereSpotOf = (classId: number): TableSpot => SPHERE_SPOTS[classId] ?? SPHERE_SPOTS[1];
export const SPHERE_ROOM = 0.9;
/** The player's passport, half under the shut book so the front board comes down over it when opened. */
export const DOSSIER_SPOT = { x: -2.55, z: 0.5, yaw: 0.1 } as const;

/**
 * The world's map, laid out behind the book where nothing hides it: its near
 * edge just behind the open spread, its far edge toward the back of the table.
 */
export const MAP_SPOT = { width: 14, depth: 6.3, centerZ: -5.65 } as const;
/** The map's compass rose, in its far left corner (table coordinates). */
export const ROSE_SPOT: TableSpot = [-5.9, -7.6];

/** The table top: its edges, in table coordinates. */
export const TABLE_TOP = { left: -9.6, right: 9.6, back: -9.4, front: 4.9, thickness: 0.6 } as const;

/** What the camera keeps in shot of the table while the book lies shut, mirrored so the book stays centred. */
export const TABLE_VIEW = { halfWidth: 9.3, back: -7.6, front: 4.0 } as const;

/** Height of a class's book lying shut, with a little allowance for its fittings, for piling them up. */
const STACK_PAD = 0.05;
export const closedHeightOf = (classId: number) => {
  const form = FORMS[classId] ?? DEFAULT_FORM;
  return 2 * (form.cover + form.halfBlock) + STACK_PAD;
};

/** A book's place on the table. */
export interface BookPose {
  x: number;
  y: number;
  z: number;
  yaw: number;
}

export const FRONT_POSE: BookPose = { x: 0, y: 0, z: 0, yaw: 0 };

/** How each layer of the pile sits a little off true, so it looks set down by hand rather than arranged. */
// The lower books stick out toward the reader and to the left, so a corner of
// each cover and its spine still show under the ones on top.
const STACK_JITTER = [
  { x: -0.05, z: 0.35, yaw: 0.08 },
  { x: 0.1, z: -0.25, yaw: -0.1 },
  { x: -0.05, z: 0.05, yaw: 0.06 },
  { x: 0.08, z: -0.08, yaw: -0.05 },
];

/** Spines toward the reader: the closed book's spine is its -x side, turned to face +z. */
const SPINE_TO_READER = Math.PI / 2;

/** The pose of the book lying at `level` of the pile, given the books under it, bottom first. */
export const stackPose = (level: number, below: number[]): BookPose => {
  const j = STACK_JITTER[level % STACK_JITTER.length];
  return {
    x: STACK_SPOT[0] + j.x,
    y: below.reduce((h, id) => h + closedHeightOf(id), 0),
    z: STACK_SPOT[1] + j.z,
    yaw: SPINE_TO_READER + j.yaw,
  };
};

/** How each class's table is lit and finished. */
export interface TableMood {
  background: string;
  ambient: { color: string; intensity: number };
  hemisphere: { sky: string; ground: string; intensity: number };
  /** The steady light over the table: moonlight through a window, or the glow of a camp. */
  key: { color: string; intensity: number; position: [number, number, number] };
  /** The table's wood: a multiplier on the stained planks (above 1 lightens), and how dull it is. */
  wood: { tint: [number, number, number]; roughness: number; pale?: boolean };
  /** What stands round the table, glimpsed beyond its edges. */
  room: 'tent' | 'tavern' | 'tower';
  floor: string;
  /** Motes drifting in the air over the table. */
  dust: { color: string; count: number; speed: number; opacity: number };
  /** A restless warm light from off the table: the camp fire outside the tent. */
  fire?: { color: string; intensity: number; position: [number, number, number] };
  /**
   * An open way out of the tent: where in the wall (radians round the room, as the wall is laid
   * out) and how wide; the camp fire burns outside it. Its light is `fire`.
   */
  entrance?: { angle: number; width: number };
}

export const TABLE_MOODS: Record<number, TableMood> = {
  // A rough oak table in a field tent, warm with the fire outside.
  1: {
    background: '#0c0806',
    ambient: { color: '#ffd7b0', intensity: 0.24 },
    hemisphere: { sky: '#ffb070', ground: '#1a0e06', intensity: 0.28 },
    key: { color: '#ffcf9a', intensity: 0.35, position: [-6, 12, 6] },
    wood: { tint: [1.55, 1.3, 1.05], roughness: 0.95 },
    room: 'tent',
    floor: '#1a120b',
    dust: { color: '#ffb060', count: 60, speed: 0.35, opacity: 0.45 },
    fire: { color: '#ff8a3a', intensity: 26, position: [-11, 2.2, 4] },
  },
  // A dark table in a tavern's back room, lit by little more than its candle.
  // Owner, 2026-12-26: a tent at night, the hurricane lamp in the corner, and a camp fire outside
  // the open entrance throwing its light in across the table.
  2: {
    background: '#050605',
    ambient: { color: '#c8c0a8', intensity: 0.2 },
    hemisphere: { sky: '#7a8a70', ground: '#0a0805', intensity: 0.2 },
    key: { color: '#a8b0a0', intensity: 0.3, position: [-6, 12, 6] },
    wood: { tint: [0.72, 0.64, 0.58], roughness: 0.62 },
    room: 'tent',
    floor: '#0b0907',
    dust: { color: '#ffb060', count: 40, speed: 0.2, opacity: 0.35 },
    fire: { color: '#ff8a3a', intensity: 45, position: [13.0, 1.8, -10.7] },
    entrance: { angle: 2.15, width: 0.34 },
  },
  // Pale, near-white wood high in a tower, under cold blue light (owner, 2026-12-26: not dark oak).
  3: {
    background: '#04050c',
    ambient: { color: '#9fb4ff', intensity: 0.22 },
    hemisphere: { sky: '#6a80ff', ground: '#080614', intensity: 0.34 },
    key: { color: '#9fb8ff', intensity: 0.65, position: [-6, 12, 6] },
    wood: { tint: [0.74, 0.72, 0.72], roughness: 0.55, pale: true },
    room: 'tower',
    floor: '#07070f',
    dust: { color: '#a8c8ff', count: 80, speed: 0.25, opacity: 0.5 },
  },
};

/**
 * Development only: `?table=warrior|rogue|mage` lays another class's table, to
 * look at it without switching characters. Production builds ignore it.
 */
export const readDevTableOverride = (): number | null => {
  if (!import.meta.env.DEV) return null;
  try {
    const key = new URLSearchParams(window.location.search).get('table');
    return key ? CLASS_BY_KEY[key] ?? null : null;
  } catch {
    return null;
  }
};
